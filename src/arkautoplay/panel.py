"""小面板（tkinter，置顶）：时钟读数、下一步、进度、载入轴、开始 / 停止、急停键（默认 P，可改）。

三种模式：
- 报轴（默认）：人自己打，程序读游戏时钟，在游戏上面开一个小窗，提前列出后面几步做什么、还有多久（caller.py、callwin.py）。
  不发任何输入，所以急停键和鼠标甩角这时不管用，点“停止”就行。重开、开关暂停菜单都自己接上。
- 实战：会发键鼠。开始后面板变成鼠标穿透（免得拖卡划过面板被面板截走），这时只能用急停键或鼠标甩到左上角停。
  一局结束（打完、失败、重开、超帧）以后自动等下一局，开局就从第 1 组打（用户 2026-12-13 要的）。
  这时没有人点确认，所以许可管得严（Grant）：只有人点“开始”并确认才有；绑着那扇游戏窗口、那个时钟、那份轴、那套设置和
  键位，哪样变了都作废；急停、点“停止”、出错停下、进打包或选轴、等太久也作废。作废以后要打就再点“开始”。
- 离线演练：不连游戏，用模拟时钟把整条轴走一遍，看流程和每步的坐标。
"""
from __future__ import annotations

import json
import queue
from dataclasses import dataclass, replace
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from arkautoplay import axis as AX
from arkautoplay import gamesettings
from arkautoplay.caller import left_text, time_text
from arkautoplay.checkpoints import Checkpoints, DIMO, parse_groups
from arkautoplay.logtext import Detail, shown
from arkautoplay.paths import DATA, work_dir
from arkautoplay.rounds import FrameTrack

MODES = (("watch", "报轴（只提示，不发输入）"), ("live", "实战（发键鼠）"), ("dry", "离线演练（不连游戏）"))
# “暂停中直接点”（click）不再列：游戏目前不支持，暂停时点不中单位（用户 2026-12-09）。以前选过它的配置会回到默认的触摸注入；
# 哪天游戏支持了，命令行的 --select click 还留着。
SELECT_MODES = (("touch", "触摸注入（默认）"), ("mouse", "键盘+鼠标"))
WAIT_MAX_S = 600              # 实战结束后最多等这么久的下一局；再久多半是去干别的了
PACK_RUNS = 3                 # “打包日志”按钮打最近几次运行：出问题后又试过一两次也还在里面
STOP_KEY_SUGGEST = ("P", "O", "L", "K", "J", "H", "M", "N", "B", "T", "R", "U", "I", "F12")
SERVER_CHOICES = (("auto", "自动"), ("cn", "国服/B服"), ("tc", "繁中服"), ("jp", "日服"), ("kr", "韩服"), ("en", "国际服"))
# 时钟那一行后面的话：读印章条是正常的，不写；别的来源帧可能不准，说一声（来源的代号只记在日志里）
ABORT_MARK = "〔意外终止〕 "               # 意外终止以后时钟行前面的标记（用户 2026-12-16）
CLOCK_HINTS = {"costbar_fallback": "（按费用条估的）", "orange_frozen": "（印章条被挡住）"}
MENU_MODES = (("warn", "只记日志（默认）"), ("stop", "觉得不对就停"), ("off", "不截图"))   # 和命令行 --menu-check 一一对应


@dataclass
class Grant:
    """人点“实战 → 确认”给的许可：照着同样的东西，下一局可以自动开始。哪样对不上都不算数。"""
    hwnd: int
    pid: int | None
    clock: object
    axis_path: str
    sha: str
    settings: object              # 点开始时的 Settings（没被开跑时的核对改过）
    keys: dict                    # 游戏里的键位和区服（读到的）
    waiting_since: float | None = None      # 从什么时候起在等下一局；这一局还在打是 None
    attempts: int = 1
    retries: int = 0


class Panel:
    def __init__(self, root):
        self.root = root
        from arkautoplay import build_label
        root.title(f"ArkAutoplay {build_label()}")
        root.attributes("-topmost", True)
        root.resizable(True, True)
        self.cfg_path = work_dir() / "panel.json"
        cfg = self._load_cfg()
        self.q = queue.Queue()
        self.stop_event = threading.Event()
        self.hwnd = None
        self.clock = None
        self.ex = None
        self.worker = None
        self.aborted = False                                  # 上一次实战 / 演练没打完就停了：时钟行标〔意外终止〕，到下一次开跑为止
        self.status = {}
        self.hotkey = None
        self.axis = None
        self.panel_hwnd = None
        self.mode = ""                                        # 正在跑（或上一次跑）的是哪种模式
        self.grant = None                                     # 自动接下一局的许可（Grant）；None 是没有
        self.starting = False                                 # 正在启动实战：这一会儿急停也要管用
        self.track = FrameTrack()                             # 一直看着时钟，认新的一局
        self._poll_said = ""
        self.callwin = None
        self.call_pos = cfg.get("call_pos")
        self.notice_timer = None
        self.v_points = tk.StringVar(value="")  # 主动重开不跨文件或面板会话记住

        f = ttk.Frame(root, padding=6)
        f.pack(fill="both", expand=True)
        self.v_clock = tk.StringVar(value="时钟：未连接")
        self.v_next = tk.StringVar(value="下一步：—")
        self.v_prog = tk.StringVar(value="")
        self.v_axis = tk.StringVar(value=cfg.get("axis", ""))
        self.v_mode = tk.StringVar(value="watch")
        self.v_ui = tk.StringVar(value=str(cfg.get("ui", 90)))
        self.v_offset = tk.StringVar(value=str(cfg.get("offset", 0)))
        # 旧版存的 "lead"（默认 20）、"lead_start"（默认 6，中间一版 2）不再读：默认值按真机数据改成 3 以后，
        # 以前自动存下的数不该接着用；换了名字，之后自己填的数照常记住
        self.v_lead = tk.StringVar(value=str(cfg.get("lead_frames", 3)))
        self.v_simple = tk.BooleanVar(value=cfg.get("simple", False))
        self.v_auto_lead = tk.BooleanVar(value=cfg.get("auto_lead", True))
        self.v_auto_side = tk.BooleanVar(value=cfg.get("auto_side", True))
        self.v_shots = tk.BooleanVar(value=cfg.get("save_shots", False))
        # 快速拖卡是默认。旧版存的 "fast_drag" 不再读：那时默认是关，存下的“关”不代表他要慢拖
        self.v_slow = tk.BooleanVar(value=cfg.get("slow_drag", False))
        self.v_from = tk.StringVar(value="1")
        self.v_beep = tk.BooleanVar(value=cfg.get("beep", True))
        sel = cfg.get("select")
        self.v_select = tk.StringVar(value=sel if sel in [t for _, t in SELECT_MODES] else SELECT_MODES[0][1])
        self.stop_key = str(cfg.get("stop_key") or "p").strip().lower()
        self.v_stop = tk.StringVar(value=self.stop_key.upper())
        self._legacy_server = cfg.get("server") if gamesettings.shared_server() is None else None
        self.v_server = tk.StringVar(value=self._server_label(gamesettings.chosen_server(self._legacy_server)))
        mc = cfg.get("menu_check")
        self.v_menu_check = tk.StringVar(value=next((t for k, t in MENU_MODES if k == mc), MENU_MODES[0][1]))
        self.v_hot = tk.StringVar(value="")
        self.v_auto = tk.StringVar(value="")
        self.v_smart = tk.BooleanVar(value=cfg.get("smart_speed", False))
        self.v_speed_up = tk.StringVar(value=str(cfg.get("speed_up", 60)))
        self.v_speed_back = tk.StringVar(value=str(cfg.get("speed_back", 45)))
        self.v_speed_note = tk.StringVar(value="")

        ttk.Label(f, textvariable=self.v_clock, font=("Microsoft YaHei UI", 15, "bold")).grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(f, textvariable=self.v_next, font=("Microsoft YaHei UI", 11), wraplength=460).grid(row=1, column=0, columnspan=4, sticky="w")
        ttk.Label(f, textvariable=self.v_prog).grid(row=2, column=0, columnspan=4, sticky="w")

        r = ttk.Frame(f)
        r.grid(row=3, column=0, columnspan=4, sticky="we", pady=(6, 2))
        ttk.Button(r, text="载入轴", command=self.pick_axis).pack(side="left")
        ttk.Entry(r, textvariable=self.v_axis, width=36).pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(r, text="检查", command=self.check_axis).pack(side="left")

        r = ttk.Frame(f)
        r.grid(row=4, column=0, columnspan=4, sticky="w", pady=2)
        for key, label in MODES:
            ttk.Radiobutton(r, text=label, value=key, variable=self.v_mode).pack(side="left", padx=(0, 6))

        # 主界面只放每台电脑、每条轴要填的几样：真机日志 52 次实战里常按自己情况填的是界面缩放、区服、偏移；“从第几组”是接着打用的。
        # 别的收在“更多设置”里，默认不展开（用户 2026-12-13 要面板干净些）；不删，比如有一位队友选中单位只用“键盘+鼠标”
        r = ttk.Frame(f)
        r.grid(row=5, column=0, columnspan=4, sticky="w", pady=2)
        ttk.Label(r, text="界面缩放").pack(side="left")
        ttk.Combobox(r, textvariable=self.v_ui, values=("90", "100"), width=4).pack(side="left", padx=(2, 10))
        ttk.Label(r, text="区服").pack(side="left")
        cb = ttk.Combobox(r, textvariable=self.v_server, values=[t for _, t in SERVER_CHOICES], width=8, state="readonly")
        cb.pack(side="left", padx=(2, 10))
        cb.bind("<<ComboboxSelected>>", lambda _e: self.choose_server())
        ttk.Label(r, text="偏移(帧)").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_offset, from_=-30, to=30, width=4).pack(side="left", padx=(2, 10))
        ttk.Label(r, text="从第几组").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_from, from_=1, to=9999, width=5).pack(side="left", padx=(2, 0))

        r = ttk.Frame(f)
        r.grid(row=6, column=0, columnspan=4, sticky="we", pady=(4, 4))
        self.b_start = ttk.Button(r, text="开始", command=self.start)
        self.b_start.pack(side="left")
        ttk.Button(r, text="停止", command=self.stop).pack(side="left", padx=4)
        ttk.Button(r, text="打包日志", command=self.pack_logs).pack(side="left", padx=4)
        self.b_more = ttk.Button(r, text="更多设置 ▾", command=self.toggle_more)
        self.b_more.pack(side="right")

        self.more = ttk.LabelFrame(f, text="更多设置（平时不用动）", padding=4)
        self.more.grid(row=7, column=0, columnspan=4, sticky="we", pady=(0, 4))
        r = ttk.Frame(self.more)
        r.pack(anchor="w", pady=1)
        ttk.Label(r, text="提前(帧)").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_lead, from_=2, to=60, width=4).pack(side="left", padx=(2, 2))
        ttk.Checkbutton(r, text="自动调", variable=self.v_auto_lead).pack(side="left", padx=(0, 10))
        ttk.Label(r, text="急停键").pack(side="left")
        cb = ttk.Combobox(r, textvariable=self.v_stop, values=STOP_KEY_SUGGEST, width=5)
        cb.pack(side="left", padx=(2, 10))
        cb.bind("<<ComboboxSelected>>", lambda _e: self.apply_stop_key())
        cb.bind("<FocusOut>", lambda _e: self.apply_stop_key())
        cb.bind("<Return>", lambda _e: self.apply_stop_key())
        ttk.Checkbutton(r, text="报轴提示音", variable=self.v_beep).pack(side="left")
        r = ttk.Frame(self.more)
        r.pack(anchor="w", pady=1)
        ttk.Checkbutton(r, text="慢速拖卡", variable=self.v_slow).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(r, text="拖卡时自动标定侧视", variable=self.v_auto_side).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(r, text="存排查截图", variable=self.v_shots).pack(side="left")
        ttk.Checkbutton(self.more, text="简易模式（照轴执行，每步要写卡位）", variable=self.v_simple).pack(anchor="w", pady=1)
        r = ttk.Frame(self.more)
        r.pack(anchor="w", pady=1)
        ttk.Label(r, text="技能 / 撤退前选中单位").pack(side="left")
        ttk.Combobox(r, textvariable=self.v_select, values=[t for _, t in SELECT_MODES], width=15, state="readonly").pack(side="left", padx=(2, 0))
        r = ttk.Frame(self.more)
        r.pack(anchor="w", pady=1)
        ttk.Label(r, text="单位菜单截图核对").pack(side="left")
        ttk.Combobox(r, textvariable=self.v_menu_check, values=[t for _, t in MENU_MODES], width=15, state="readonly").pack(side="left", padx=(2, 0))
        r = ttk.Frame(self.more)
        r.pack(anchor="w", pady=1)
        ttk.Checkbutton(r, text="智能倍速（实战）：离下一次暂停多于", variable=self.v_smart).pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_speed_up, from_=45, to=900, width=4).pack(side="left", padx=2)
        ttk.Label(r, text="帧切 2X，剩").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_speed_back, from_=30, to=600, width=4).pack(side="left", padx=2)
        ttk.Label(r, text="帧切回 1X").pack(side="left")
        r = ttk.Frame(self.more)
        r.pack(anchor="w", pady=1)
        ttk.Label(r, text="掉耐久重开 · 检查点").pack(side="left")
        ttk.Entry(r, textvariable=self.v_points, width=12).pack(side="left", padx=3)
        ttk.Button(r, text="从轴选", command=self.pick_points).pack(side="left")
        ttk.Label(r, text="（组号，留空关闭）").pack(side="left")
        r = ttk.Frame(self.more)
        r.pack(anchor="w", pady=(3, 1))
        for text, cmd in (("连接游戏", self.connect), ("截图", self.shot), ("标定侧视", self.calib), ("格子图", self.grid_map)):
            ttk.Button(r, text=text, command=cmd).pack(side="left", padx=(0, 4))
        self.more.grid_remove()

        r = ttk.Frame(f)
        r.grid(row=8, column=0, columnspan=4, sticky="w")
        self.l_changed = ttk.Label(r, foreground="#a60", wraplength=530)
        ttk.Label(r, textvariable=self.v_hot, foreground="#a33", wraplength=530).pack(anchor="w")
        ttk.Label(r, textvariable=self.v_speed_note, foreground="#a33", wraplength=530).pack(anchor="w")
        ttk.Label(r, textvariable=self.v_auto, foreground="#06c", wraplength=530).pack(anchor="w")

        self.logbox = ScrolledText(f, height=12, width=64, font=("Consolas", 9))
        self.logbox.grid(row=9, column=0, columnspan=4, sticky="nsew")
        f.rowconfigure(9, weight=1)
        f.columnconfigure(0, weight=1)

        # 改了会影响怎么打的设置，许可就作废（急停键在 apply_stop_key 里管；“从第几组”不影响下一局，总是从第 1 组）
        for v in (self.v_mode, self.v_axis, self.v_ui, self.v_offset, self.v_lead, self.v_auto_lead, self.v_simple, self.v_auto_side,
                  self.v_shots, self.v_slow, self.v_select, self.v_server, self.v_menu_check, self.v_points,
                  self.v_smart, self.v_speed_up, self.v_speed_back):
            v.trace_add("write", lambda *_a: self._revoke("改了设置"))
        self.v_axis.trace_add("write", lambda *_a: self.v_points.set(""))
        for v in (self.v_lead, self.v_auto_lead, self.v_stop, self.v_beep, self.v_slow, self.v_auto_side, self.v_shots, self.v_simple,
                  self.v_select, self.v_menu_check, self.v_points, self.v_mode, self.v_smart, self.v_speed_up, self.v_speed_back):
            v.trace_add("write", lambda *_a: self._show_changed())
        self._show_changed()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._start_hotkey()
        self.log(f"界面缩放填游戏“设置→界面缩放”里的数（PC 默认 90）。先用“报轴”对时，再用“实战”。说明见 README（一页）和 docs 文件夹。")
        self._show_auto()
        self._after = [root.after(300, self.connect), root.after(50, self.poll)]

    # —— 更多设置 ——
    def toggle_more(self):
        """展开 / 收起“更多设置”。每次打开面板都是收着的。"""
        opened = bool(self.more.grid_info())
        if opened:
            self.more.grid_remove()
        else:
            self.more.grid()
        self.b_more.configure(text="更多设置 ▾" if opened else "收起 ▴")

    def _changed(self):
        """“更多设置”里哪几样和默认不一样。收着的时候也要看得见，不然忘了改过什么。"""
        out = []
        if self.v_mode.get() == "live" and self.v_points.get().strip():
            out.append("掉耐久重开，检查点 " + self.v_points.get().strip())
        if self.v_smart.get():
            out.append(f"智能倍速（多于 {self._num(self.v_speed_up, 60)} 帧切 2X，剩 {self._num(self.v_speed_back, 45)} 帧切回）")
        lead = self._num(self.v_lead, 3)
        if lead != 3:
            out.append(f"提前 {lead} 帧")
        for v, default, text in ((self.v_auto_lead, True, "提前量不自动调"), (self.v_beep, True, "报轴不响"), (self.v_slow, False, "慢速拖卡"),
                                 (self.v_auto_side, True, "不自动标定侧视"), (self.v_shots, False, "存排查截图"), (self.v_simple, False, "简易模式")):
            if bool(v.get()) != default:
                out.append(text)
        if self.v_stop.get().strip().lower() != "p":
            out.append(f"急停键 {self.v_stop.get().strip().upper()}")
        if self.v_select.get() != SELECT_MODES[0][1]:
            out.append(f"选中单位用{self.v_select.get()}")
        if self._menu_mode() != MENU_MODES[0][0]:
            out.append(f"菜单截图{self.v_menu_check.get()}")
        return out

    def _show_changed(self):
        # 智能倍速开着时一直提醒：停下以后游戏可能还在 2X（用户 2026-12-22）
        self.v_speed_note.set("智能倍速开着（只在实战里切）：急停、出错停下、手动操作、画面被挡住以后，游戏可能还在 2X，"
                              "接手前看一眼右上角；从 1X 开局，打的时候别自己切倍速" if self.v_smart.get() else "")
        out = self._changed()
        if out:
            self.l_changed.configure(text="更多设置里改过：" + "、".join(out))
            self.l_changed.pack(anchor="w", before=self.l_changed.master.winfo_children()[1])
        else:
            self.l_changed.pack_forget()

    # —— 杂项 ——
    def _load_cfg(self):
        try:
            return json.loads(self.cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_cfg(self):
        d = {"axis": self.v_axis.get(), "ui": self._num(self.v_ui, 90), "offset": self._num(self.v_offset, 0),
             "lead_frames": self._num(self.v_lead, 3), "auto_lead": bool(self.v_auto_lead.get()), "auto_side": bool(self.v_auto_side.get()), "select": self.v_select.get(),
             "save_shots": bool(self.v_shots.get()), "slow_drag": bool(self.v_slow.get()), "simple": bool(self.v_simple.get()),
             "stop_key": self.stop_key, "menu_check": self._menu_mode(),
             "beep": bool(self.v_beep.get()), "call_pos": self.call_pos, "smart_speed": bool(self.v_smart.get()),
             "speed_up": self._num(self.v_speed_up, 60), "speed_back": self._num(self.v_speed_back, 45)}
        if gamesettings.shared_server() is not None:
            self._legacy_server = None
        if self._legacy_server in gamesettings.SERVER_IDS:
            d["server"] = self._legacy_server
        try:
            self.cfg_path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _menu_mode(self):
        return next((k for k, t in MENU_MODES if t == self.v_menu_check.get()), "warn")

    def _server(self):
        """区服：每次都读费用尺记的那一份（费用尺悬浮窗里改了也跟着变），顺手把面板上显示的对齐。"""
        sid = gamesettings.chosen_server(self._legacy_server)
        if self.v_server.get() != self._server_label(sid):
            self.v_server.set(self._server_label(sid))
        return sid

    @staticmethod
    def _server_label(sid):
        return next((t for k, t in SERVER_CHOICES if k == sid), SERVER_CHOICES[0][1])

    def choose_server(self):
        """面板上选了区服：记到费用尺那里（只记这一份，用户 2026-12-18）。"""
        sid = next((k for k, t in SERVER_CHOICES if t == self.v_server.get()), "auto")
        try:
            gamesettings.choose_server(sid)
            self._legacy_server = None
        except Exception as e:  # noqa: BLE001
            self.log(f"区服没记下来（{type(e).__name__}: {e}）")
            self._server()
            return
        self._revoke("改了区服")
        self.log(f"区服：{self.v_server.get()}（和费用尺记的是同一份）")

    @staticmethod
    def _num(var, default):
        try:
            return int(float(var.get()))
        except ValueError:
            return default

    def log(self, s):
        s = shown(s)                                              # 排查用的（Detail）不进视窗，只写日志文件（runlog）
        if s is not None:
            self.q.put(("log", f"{time.strftime('%H:%M:%S')} {s}"))

    def _start_hotkey(self):
        """急停看门：只在“开始”以后管用（空闲时按了也不算、不刷日志）；急停键只在游戏或面板在前台时算数。
        armed / focus 在看门线程里调用，所以只读普通属性，不碰 tkinter。"""
        try:
            from arkautoplay.winapi import StopWatcher
            self.hotkey = StopWatcher(self.stop_event, key=self.stop_key, log=self.log,
                                      armed=self._armed,
                                      focus=lambda: {self.hwnd, self.panel_hwnd})
            self.hotkey.start()
            self._show_hot()
        except Exception as e:  # noqa: BLE001
            self.v_hot.set(f"急停不可用：{e}（不要用实战）")
            self.hotkey = None

    def _armed(self):
        """急停什么时候管用：实战、离线演练在跑，正在启动实战，或者手里有自动接下一局的许可（从点“开始”到作废一直算，
        一局收尾、等下一局、下一局启动，中间没有空当）。报轴不发输入，不管（人自己打的时候鼠标会到处跑）。"""
        return (self.worker is not None and self.mode != "watch") or self.starting or self.grant is not None

    def _show_hot(self):
        self.v_hot.set(f"急停（实战用）：游戏在前台时按 {self.stop_key.upper()}，或把鼠标甩到主屏幕左上角。点“开始”以后才管用")

    def apply_stop_key(self):
        """急停键改了：核对（不能和游戏的键、程序要按的键撞），能用就换上并记住；不能用就退回原来的键。返回能不能用。"""
        k = self.v_stop.get().strip().lower()
        if k == self.stop_key:
            self.v_stop.set(k.upper())
            return True
        if self.worker is not None:
            self.log("正在跑，急停键先不改（停下以后再改）")
            self.v_stop.set(self.stop_key.upper())
            return False
        from arkautoplay.cli import stop_key_check
        problem = stop_key_check(k, self.hwnd, self._server())
        if problem:
            self.log(problem)
            self.v_stop.set(self.stop_key.upper())
            return False
        self._revoke("改了急停键")
        self.stop_key = k
        self.v_stop.set(k.upper())
        if self.hotkey is not None:
            self.hotkey.key = k
        self._show_hot()
        self._save_cfg()
        self.log(f"急停键改成 {k.upper()}（命令行不加 --stop-key 时也用它）")
        return True

    def _panel_hwnd(self):
        try:
            return int(self.root.wm_frame(), 16)
        except (ValueError, tk.TclError):
            return None

    # —— 游戏连接与时钟 ——
    def connect(self):
        try:
            from arkautoplay import winapi
            from arkautoplay.clock import SealClock
        except Exception as e:  # noqa: BLE001
            self.log(f"连接失败：{e}")
            return
        hwnd = winapi.find_game_window()
        if not hwnd:
            self.v_clock.set("时钟：没找到游戏窗口")
            if self.worker is None and self.hwnd is not None:   # 游戏关了：旧窗口和时钟作废（审计 F10）
                if self.clock is not None:
                    self.clock.stop()
                self._changed_game()
                self.hwnd, self.clock = None, None
            return
        alive = self.clock is not None and self.clock.error is None and self.clock._thread is not None and self.clock._thread.is_alive()
        if hwnd == self.hwnd and alive:
            return
        if self.worker is not None:
            self.log("正在跑，不重连时钟")
            return
        if self.clock is not None:
            if self.clock.error:
                self.log(f"时钟坏了（{self.clock.error}），重新连接")
            self.clock.stop()
        self._changed_game()
        try:
            _, _, w, h = winapi.client_rect(hwnd)
        except OSError as e:
            self.log(f"连接失败：{e}")
            self.hwnd, self.clock = None, None
            return
        self.hwnd = hwnd
        self.log(f"找到游戏窗口：画面 {w}×{h}")
        self.clock = SealClock(hwnd=hwnd, log=self.log)
        self.clock.start()

    def _changed_game(self):
        """换了游戏窗口或者时钟：以前看到的都不算数，许可作废。"""
        self.track = FrameTrack()
        self._revoke("换了游戏窗口或者时钟重新连过")

    def poll(self):
        """每 0.05 秒刷新一次。出了没料到的错：许可作废、说一句，接着刷新（停了刷新，面板就不动了；外部审计 2026-12-13 A12）。"""
        try:
            self._poll()
        except Exception as e:  # noqa: BLE001
            self._revoke("面板刷新出错")
            said = f"{type(e).__name__}: {e}"
            if said != self._poll_said:
                self._poll_said = said
                self.log(f"面板刷新出错：{said}")
        finally:
            self._after[1] = self.root.after(50, self.poll)

    def _poll(self):
        if self.panel_hwnd is None:                    # 在主线程里取面板窗口句柄，给急停看门线程用
            self.panel_hwnd = self._panel_hwnd()
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.logbox.insert("end", val + "\n")
                    if int(self.logbox.index("end-1c").split(".")[0]) > 600:
                        self.logbox.delete("1.0", "100.0")
                    self.logbox.see("end")
                elif kind == "done":
                    self._finished(val)
                elif kind == "checkpoint" and not self.stop_event.is_set():
                    self._notice(val)
        except queue.Empty:
            pass
        g = self.grant
        if g is not None and g.waiting_since is not None and time.monotonic() - g.waiting_since >= WAIT_MAX_S:
            self._revoke(f"等了 {WAIT_MAX_S // 60} 分钟没等到下一局")
        ck = self.ex.clock if (self.ex is not None and self.worker is not None) else self.clock
        if ck is not None:
            r = ck.latest()
            if self.clock is not None:
                self._watch_rounds(self.clock.latest())
            if self.worker is not None and self.mode == "watch" and self.status.get("stale"):
                self.v_clock.set("时钟：读不到，截图没有更新")
            elif r.frame is not None:
                st = "暂停" if r.paused else ("运行" if r.paused is False else "")
                if self.worker is not None and self.status.get("player_pause"):   # 玩家自己暂停的、轴里的“暂停”（用户 2026-12-16）
                    st = "〔主动暂停〕"
                self.v_clock.set(f"第 {r.frame} 帧  {AX.fmt_time(r.frame)}  {st}  {CLOCK_HINTS.get(r.source, '')}".rstrip())
            else:
                self.v_clock.set("时钟：不在战斗" if not r.in_battle and r.source != "error" else f"时钟：读不到  {r.note[:40]}")
            self._show_next(r.frame)
        if self.aborted and self.worker is None and not self.v_clock.get().startswith(ABORT_MARK):
            self.v_clock.set(ABORT_MARK + self.v_clock.get())   # 意外终止：顶上标出来，到下一次开跑为止（用户 2026-12-16）
        if self.stop_event.is_set():                          # 急停信号只在人再点“开始”时才清（start）：许可跟着作废，不会停一下又接着打
            self._revoke("停了")

    def _notice(self, text):
        from arkautoplay import winapi
        try:
            if self.notice_timer is not None:
                self.root.after_cancel(self.notice_timer)
            if not self.panel_hwnd or not winapi.notice(self.panel_hwnd, text):
                self.log("Windows 通知未发出，请看日志")
            self.notice_timer = self.root.after(15000, self._clear_notice)
        except Exception as e:
            self.log(f"Windows 通知不可用（{e}），继续执行")

    def _clear_notice(self):
        from arkautoplay import winapi
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
            self.notice_timer = None
            if self.panel_hwnd:
                try:
                    winapi.notice(self.panel_hwnd, "")
                except OSError:
                    pass

    def _show_next(self, frame):
        s = self.status
        if self.worker is not None and s:
            if self.callwin is not None and "rows" in s:
                self.callwin.show(s)
                frame = s.get("frame")                        # 报轴自己会把关菜单后少算的圈数补回来
            nxt = s.get("next") or s.get("doing") or ""
            tgt = s.get("target")
            left = f"，还有 {left_text(tgt - frame)}" if (tgt is not None and frame is not None and tgt >= frame) else ""
            at = f"{time_text(tgt, self.axis.tmode if self.axis else ())}（第 {tgt} 帧） " if tgt is not None else ""
            self.v_next.set(f"[{s.get('state', '')}] 下一步：" + at + nxt + left)
            self.v_prog.set(f"进度 {s.get('idx', 0) + 1}/{s.get('total', 0)} 组")

    # —— 实战：一局结束后等下一局 ——
    def _show_auto(self, why=""):
        """“重开自动接上”那一行：现在会不会自动打、照什么打、怎么停。一直显示着，不会被别的提示盖掉。"""
        g, key = self.grant, self.stop_key.upper()
        if g is None:
            self.v_auto.set("实战重开自动接上：没开" + (f"（{why}）。要打就点“开始”" if why else ""))
            return
        doing = "在等下一局，开局就从第 1 组打" if g.waiting_since is not None else "开着，这一局结束后等下一局"
        self.v_auto.set(f"实战重开自动接上：{doing}。轴 {Path(g.axis_path).name}，偏移 {g.settings.frame_offset}。"
                        f"不打了：游戏或面板在前台时按 {key}，或点“停止”；去打别的关之前一定要停")

    def _revoke(self, why):
        """许可作废：不再自动开始。要打就人再点“开始”。"""
        if self.grant is None:
            return
        waiting = self.grant.waiting_since is not None
        self.grant = None
        self._show_auto(why)
        if waiting:
            self.v_next.set("下一步：—")
        self.log(f"{why}：不再自动接下一局。要打就再点“开始”")

    def _watch_rounds(self, r):
        """每次刷新都喂时钟读数；在等下一局时认到新的一局就自动开始（认法和依据见 rounds.py）。"""
        _, event = self.track.feed(r)
        g = self.grant
        if event != "new" or g is None or g.waiting_since is None or self.worker is not None:
            return
        if not self.track.sure:
            self._revoke("像是新的一局，可上一局停在 40 秒的整数倍附近，分不清是不是关了暂停菜单")
            return
        why = self._not_same(g)
        if why:
            self._revoke(why)
            return
        self.log("新的一局开始了，自动从第 1 组打")
        self._next_round(g)

    def _not_same(self, g):
        """和人确认的时候比，有没有哪样变了；没有给空串。"""
        from arkautoplay import winapi
        if self.stop_event.is_set():
            return "停了"
        if self.hotkey is None or not self.hotkey.thread.is_alive():
            return "急停看门没在运行"
        if g.settings.server != gamesettings.chosen_server(self._legacy_server):
            return "费用尺的区服变了，请核对键位"
        if g.clock is not self.clock or g.hwnd != self.hwnd or winapi.window_pid(g.hwnd) != g.pid:
            return "游戏窗口变了"
        if winapi.foreground() != g.hwnd:
            return "开局的时候游戏不在前台"
        return ""

    def _next_round(self, g):
        try:
            ax = AX.load(g.axis_path)
        except (AX.AxisError, OSError) as e:
            self._revoke(f"轴读不了（{e}）")
            return
        if ax.sha256 != g.sha:
            self._revoke("轴文件改过了，点“开始”用新的")
            return
        self.v_from.set("1")
        why = self._launch("live", replace(g.settings, start_group=0, again=True), ax, g.axis_path, keys=g.keys)
        if why:
            self._revoke("没能自动接上：" + why)
        elif self.grant is not None:
            self.grant.waiting_since = None
            self._show_auto()

    def _after_round(self, rep):
        """实战这一局结束了：只有“打完了、这一局没了、超帧、晚了”（executor.GO_ON）才接着等下一局，别的都要人看一眼再开始。"""
        from arkautoplay.executor import GO_ON
        if self.grant is None:
            return
        if self.stop_event.is_set():
            self._revoke("停了")
        elif rep.get("end") not in GO_ON or (rep.get("info") or {}).get("stuck_inputs"):
            self._revoke("这一局是出错停下的")
        else:
            if self.grant.settings.checkpoints:
                detail = (rep.get("info") or {}).get("checkpoints") or {}
                if detail.get("restart_clicked"):
                    self.grant.retries += 1
                self.log(f"本次已开始 {self.grant.attempts} 局，因掉耐久点过 {self.grant.retries} 次重开")
            self.grant.waiting_since = time.monotonic()
            self._show_auto()
            self.v_next.set("在等下一局")
            self.log(f"在等下一局：开局就自动从第 1 组打。不想打了按 {self.stop_key.upper()} 或点“停止”")

    # —— 轴 ——
    def pick_axis(self):
        from arkautoplay.paths import FROZEN
        start_dir = Path(sys.executable).resolve().parent / "examples" if FROZEN else DATA / "examples"
        cur = self.v_axis.get().strip()
        if cur and Path(cur).parent.is_dir():
            start_dir = Path(cur).parent
        self._revoke("去选轴了")
        p = filedialog.askopenfilename(title="选轴文件", initialdir=str(start_dir),
                                       filetypes=(("轴", "*.txt *.csv *.tsv *.json"), ("全部", "*.*")))
        if p:
            self.v_axis.set(p)
            self.check_axis()

    def pick_points(self):
        """直接按操作选，避免队友手工数同帧分组。"""
        from arkautoplay.caller import call_lines
        from arkautoplay.names import Names
        if self.worker is not None:
            self.log("运行结束后再选检查点")
            return
        self._revoke("去选检查点了")
        ax = self.check_axis(check_points=False)
        if not ax or not ax.groups() or ax.level_id != DIMO:
            self.log("请先载入一份检查能过的涤墨轴")
            return
        lines = call_lines(ax, Names.default(), ax.offset + self._num(self.v_offset, 0))
        win = tk.Toplevel(self.root)
        win.title("涤墨 · 实战检查点")
        win.transient(self.root)
        ttk.Label(win, text="单击选择或取消，可选多个。到点通知，最后一个点后不再主动重开。").pack(padx=10, pady=8)
        box = ttk.Frame(win)
        box.pack(fill="both", expand=True, padx=10)
        items = tk.Listbox(box, selectmode="multiple", exportselection=False, width=68, height=min(15, len(lines)))
        scroll = ttk.Scrollbar(box, command=items.yview)
        items.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        items.pack(fill="both", expand=True)
        for i, (f, steps) in enumerate(lines, 1):
            items.insert("end", f"第 {i} 组    {time_text(f, ax.tmode)}    " + "；".join(steps))
        try:
            for i in parse_groups(self.v_points.get(), len(lines)):
                items.selection_set(i-1)
        except ValueError:
            pass  # 允许直接重选，放弃无法解析的旧文本

        def apply():
            self.v_points.set("，".join(str(i+1) for i in items.curselection()))
            win.destroy()

        bar = ttk.Frame(win, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="清空", command=lambda: items.selection_clear(0, "end")).pack(side="left")
        ttk.Button(bar, text="确定", command=apply).pack(side="right")
        ttk.Button(bar, text="取消", command=win.destroy).pack(side="right", padx=6)
        win.grab_set()

    def check_axis(self, check_points=True):
        from arkautoplay.cli import check_axis, load_stage
        from arkautoplay.names import Names
        p = self.v_axis.get().strip()
        if not p:
            return None
        try:
            names = Names.default()
            ax = AX.load(p, names)
            stage = load_stage(ax.level_id)
        except (AX.AxisError, OSError, SystemExit) as e:
            self.log(f"轴读不了：{e}")
            return None
        errs, _ = check_axis(ax, stage, names, simple=bool(self.v_simple.get()))
        # 提示（warns）不进视窗（用户 2026-12-16：一条轴能刷出二三十条，队友看不过来）；开跑时写进日志文件，命令行 check 能看全。
        # 没过关只列原因，过关了报一句读到了什么。
        for e in errs:
            self.log("问题：" + e)
        if not errs:
            self.log(f"轴 {Path(p).name}：{len(ax.steps)} 步 / {len(ax.groups())} 组，卡栏 {' '.join(names.display(c) for c in ax.bar)}")
        if not errs and ax.groups():
            if check_points and self.v_mode.get() == "live" and self.v_points.get().strip():
                groups = ax.groups()
                try:
                    points = parse_groups(self.v_points.get(), len(groups))
                    if ax.level_id != DIMO:
                        raise ValueError("只支持涤墨")
                except ValueError as e:
                    self.log(f"检查点有问题：{e}")
                    return None
                shift = ax.offset + self._num(self.v_offset, 0)
                self.log("检查点：" + "，".join(f"第 {i} 组 {time_text(groups[i-1][0] + shift, ax.tmode)}" for i in points))
            f, steps = ax.groups()[0]
            self.v_next.set(f"下一步：第 {f} 帧 " + "；".join(s.text(names) for s in steps))
        self.axis = ax if not errs else None
        return self.axis

    # —— 运行 ——
    def _settings(self):
        """面板上填的 → Settings。"""
        from arkautoplay.executor import Settings, simple_mode
        s = Settings(ui_percent=self._num(self.v_ui, 90), lead=self._num(self.v_lead, 3), frame_offset=self._num(self.v_offset, 0),
                     auto_lead=bool(self.v_auto_lead.get()),
                     auto_side=bool(self.v_auto_side.get()), start_group=max(0, self._num(self.v_from, 1) - 1),
                     save_shots=bool(self.v_shots.get()), fast_drag=not self.v_slow.get(),
                     select_mode=next((k for k, t in SELECT_MODES if t == self.v_select.get()), "touch"),
                     stop_key=self.stop_key, server=self._server(),
                     menu_check=self._menu_mode(), beep=bool(self.v_beep.get()),
                     smart_speed=bool(self.v_smart.get()) and self.v_mode.get() == "live",
                     speed_up_frames=self._num(self.v_speed_up, 60), speed_back_frames=self._num(self.v_speed_back, 45))
        if self.v_simple.get():                               # 简易模式：提前量不自动调、不截图核对、超帧照做（executor.simple_mode）
            simple_mode(s)
        return s

    def start(self):
        if self.worker is not None:
            self.log("已经在跑了")
            return
        self._revoke("重新点了“开始”")
        checked = self.check_axis()                           # 这一下读到、检查过的轴就是要跑的那份：下面不再重读文件
        if checked is None:
            messagebox.showwarning("ArkAutoplay", "轴没载入或有问题，看日志")
            return
        if not self.apply_stop_key():
            messagebox.showwarning("ArkAutoplay", "急停键不能用，看日志")
            return
        mode = self.v_mode.get()
        if mode != "dry":
            self.connect()                               # 每次都核对：游戏重开、时钟坏了会重新连（审计 F10）
            if self.hwnd is None or self.clock is None:
                messagebox.showwarning("ArkAutoplay", "没找到游戏窗口")
                return
        if mode == "live" and (self.hotkey is None or not self.hotkey.thread.is_alive()):
            messagebox.showwarning("ArkAutoplay", "急停看门没在运行（看面板上的红字），不能用实战：实战开始后面板点不动，"
                                   "没有急停就停不下来。重开面板再试")
            return
        s = self._settings()
        if mode == "watch" and s.start_group:
            self.log("报轴每一局都从头报，不看“从第几组”")
            s.start_group = 0
        path = self.v_axis.get().strip()
        if mode == "live":
            s.checkpoints = parse_groups(self.v_points.get(), len(checked.groups()))
            notice = ""
            if s.checkpoints:
                notice = (f"【涤墨自动重开试用】第 {s.checkpoints[-1]} 组前，耐久从 3 掉到 1 或 2 会自动点重新开始。"
                          "到检查点只提醒，照轴继续。开了最后防线、摸轴想保留漏怪局请取消并清空检查点。请留人看护。\n\n")
            from arkautoplay.executor import speed_problem
            problem = speed_problem(s)
            if problem:
                messagebox.showwarning("ArkAutoplay", problem)
                return
            if s.smart_speed:
                notice += (f"【智能倍速】离下一次暂停多于 {s.speed_up_frames} 帧按游戏的倍速键切 2X，剩 {s.speed_back_frames} 帧切回 1X。"
                           "请从 1X 开局，打的时候别自己切倍速；停下以后游戏可能还在 2X，接手前看一眼右上角。\n\n")
            if not messagebox.askyesno("ArkAutoplay 实战", "要开始对游戏发键鼠了。\n\n" + notice +
                                       f"· 开始后面板鼠标穿透（点不动），停止只能按 {self.stop_key.upper()}，或把鼠标甩到主屏幕左上角；\n"
                                       "· 游戏会被切到前台，别再点别的窗口（游戏不在前台就会自动停）；\n"
                                       "· 可以在编队界面或战斗开始前点开始，它会等战斗开始；\n"
                                       f"· 这一局打完、失败、重开或者超帧停下以后，它会等下一局，认出开局就从第 1 组打。程序认不出你进的是哪一关，"
                                       f"去打别的关之前一定要停：按 {self.stop_key.upper()}（游戏或面板在前台时）或点“停止”。\n\n继续？"):
                return
        self.stop_event.clear()                               # 急停信号只在这里清：人刚刚点了“开始”
        self.starting = mode == "live"
        try:
            why = self._launch(mode, replace(s), checked, path)
            if why:
                self.log("没开始：" + why)
                return
            if mode == "live":
                self._give_grant(path, checked, s)
        finally:
            self.starting = False

    def _give_grant(self, path, ax, s):
        """实战开始了：给自动接下一局的许可。键位没读到（用的默认键）、认不出窗口是谁的，就不给。"""
        from arkautoplay import winapi
        keys = self._keys_of(self.ex)
        pid = winapi.window_pid(self.hwnd)
        if keys is None or pid is None or not ax.sha256:
            self._show_auto("没读到游戏自己的键位设置" if keys is None else "认不出游戏窗口")
            return
        self.grant = Grant(self.hwnd, pid, self.clock, path, ax.sha256, s, keys)
        self._show_auto()

    @staticmethod
    def _keys_of(ex):
        g = (getattr(ex, "info", None) or {}).get("game_settings")
        return {"server": g.get("server"), "keys": g.get("keys")} if g else None

    def _launch(self, mode, s, ax, path, keys=None):
        """开始跑（人点的和自动接上的都走这里）。成了给空串，没成给原因。keys：自动接上时游戏键位要和人确认那时候一样。"""
        from arkautoplay import build_label
        from arkautoplay.cli import build_run
        self._save_cfg()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            logs = work_dir("logs")
            logfile = (logs / f"run-{stamp}-{mode}.txt").open("w", encoding="utf-8")
        except OSError as e:
            return f"日志文件建不了（{e}）"
        report_path = logs / f"run-{stamp}-{mode}.json"

        def runlog(msg):
            self.log(msg)
            try:
                logfile.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
                logfile.flush()
            except (OSError, ValueError):
                pass

        runlog(Detail(f"ArkAutoplay {build_label()}"))             # 每次运行的日志开头都写是哪一版（命令行那边也写）
        cleanup = None
        try:
            ex, cleanup = build_run(path, mode, s, runlog, self._on_status, self.stop_event,
                                    clock=self.clock if mode != "dry" else None, hwnd=self.hwnd,
                                    report_path=report_path, axis=ax)
            if mode == "live" and s.server != gamesettings.chosen_server(self._legacy_server):
                raise SystemExit("确认后区服变了，请核对键位再开始")
            if keys is not None and self._keys_of(ex) != keys:
                raise SystemExit("游戏里的键位和确认的时候不一样了")
            if mode == "live" and s.checkpoints:
                from arkautoplay import winapi
                import hashlib
                if self._keys_of(ex) is None or winapi.window_pid(self.hwnd) is None or not ax.sha256:
                    raise SystemExit("不能确认游戏窗口、键位或轴，无法开启掉耐久重开")
                if ex.size not in ((1920, 1080), (2560, 1440)) or s.ui_percent not in (90, 100):
                    raise SystemExit("掉耐久重开只支持 1080p 或 1440p，界面缩放 90 或 100")

                def allowed():
                    g = self.grant
                    if self.ex is not ex or g is None or g.waiting_since is not None or self._not_same(g):
                        return False
                    try:
                        return g.sha == ax.sha256 == hashlib.sha256(Path(path).read_bytes()).hexdigest()
                    except OSError:
                        return False

                if s.again:
                    self.grant.attempts += 1
                attempt = self.grant.attempts if s.again else 1
                ex.checkpoints = Checkpoints(ex, allowed, lambda msg: self.q.put(("checkpoint", msg)), attempt)
        except (SystemExit, Exception) as e:  # noqa: BLE001
            if cleanup is not None:
                cleanup()
            runlog(f"开始不了：{e}")                           # 也写进日志文件：打包发回来时能看到为什么没开跑
            logfile.close()
            return str(e) or type(e).__name__
        self.ex, self.cleanup, self.logfile, self.report_path = ex, cleanup, logfile, report_path
        runlog({"dry": "离线演练开始（模拟时钟）", "watch": "报轴开始：不发任何输入，重开会自己接上，点“停止”结束",
                "live": "实战开始" + ("（重开自动接上）" if s.again else "")}[mode])
        self.mode, self.status = mode, {}
        if mode == "watch":
            self._open_callwin()
        if mode == "live":
            from arkautoplay import winapi
            ph = self._panel_hwnd()
            if ph and not winapi.set_click_through(ph, True):
                self.log("注意：面板没能变成鼠标穿透，别让它挡在战场或卡栏上面")
            if not s.again:
                winapi.bring_to_front(self.hwnd)
        self.b_start.state(["disabled"])
        self.worker = threading.Thread(target=self._work, name="executor", daemon=True)
        self.aborted = False
        self.worker.start()
        return ""

    def _open_callwin(self):
        from arkautoplay import winapi
        from arkautoplay.callwin import CallWindow
        try:
            rect = winapi.client_rect(self.hwnd)
        except OSError:
            rect = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        try:
            self.callwin = CallWindow(self.root, [x for _, texts in self.ex.groups for x in texts], rect, self.call_pos, rows=self.ex.rows)
        except Exception as e:  # noqa: BLE001                 # 小窗开不了也照样报（面板上和日志里都有）
            self.log(f"报轴小窗开不了（{type(e).__name__}: {e}），看面板上的“下一步”")
            return
        self.log("报轴小窗开了：第一局开始以前可以用鼠标拖到顺眼的地方（会记住），之后鼠标能穿过去")

    def _close_callwin(self):
        if self.callwin is not None:
            self.call_pos = self.callwin.pos()
            self.callwin.close()
            self.callwin = None

    def _on_status(self, d):
        self.status = d

    def _work(self):
        try:
            rep = self.ex.run()
        except BaseException as e:  # noqa: BLE001              # 什么错都要报给面板，不然它一直以为还在跑
            rep = {"result": f"程序出错：{type(e).__name__}: {e}"}
        self.q.put(("done", rep))

    def _finished(self, rep, closing=False):
        """后台线程跑完（或关面板时）收尾。closing=True：面板要关了，线程可能还没真正退出，急停信号保持着不清。"""
        from arkautoplay.executor import save_report
        self._close_callwin()
        try:
            self.cleanup()
        except Exception:  # noqa: BLE001
            pass
        ph = self._panel_hwnd()
        if ph:
            try:
                from arkautoplay import winapi
                winapi.set_click_through(ph, False)
            except Exception:  # noqa: BLE001
                pass
        try:
            if set(rep) == {"result"}:                        # 没正常收尾，只有一句结果：明细里已经写下的留着（审计 C09）
                from arkautoplay.executor import save_result
                save_result(self.report_path, rep["result"])
            else:
                save_report(self.report_path, rep)
            self.logfile.write(f"结果：{rep.get('result')}\n")
            self.logfile.close()
        except (OSError, ValueError):
            pass
        self.log(f"结果：{rep.get('result')}（日志在 {self.report_path.parent}）")
        restarting = rep.get("end") == "battle_over" and (rep.get("info") or {}).get("checkpoints", {}).get("restart_clicked")
        self.aborted = rep.get("result") != "完成" and self.mode != "watch" and not closing and not restarting
        if self.aborted:
            self.log("要把这次的日志发回来：点上面的“打包日志”，把生成的 zip 发过来就行")
        self.worker = None
        self.b_start.state(["!disabled"])
        if not closing:
            self._after_round(rep)

    def stop(self):
        self.stop_event.set()
        self.log("停止")
        self._revoke("停了")

    # —— 工具按钮 ——
    def pack_logs(self):
        """一键打包日志（用户 2026-12-09：没有电脑基础的队友不用敲命令）。和命令行 pack-logs --count 3 一样：
        最近 PACK_RUNS 次运行的日志、截图、轴打成一个 zip（本机路径照样换掉），打完在资源管理器里指给人看。"""
        from tkinter import simpledialog
        from arkautoplay import feedback
        if self.worker is not None:
            self.log("正在跑，等这次结束（或者先停止）再打包")
            return None
        self._revoke("去打包日志了")                          # 弹框开着的时候面板还在刷新，不能这时候自己开打
        note = simpledialog.askstring("打包日志", "一句话说明，可以不填直接点确定：\n问题出在第几组、游戏里实际看到了什么", parent=self.root)
        if note is None:                                      # 点了取消
            return None
        try:
            res = feedback.pack(work_dir(), count=PACK_RUNS, label=note.strip())
        except FileNotFoundError:
            self.log("没打包：还没有运行日志。先跑一次（实战、报轴、离线演练都会写日志）")
            return None
        except OSError as e:
            self.log(f"打包出错：{e}")
            return None
        mb = res["zip"].stat().st_size / 1_000_000
        self.log(f"打好了：{res['zip']}（{mb:.1f} MB，最近 {len(res['runs'])} 次运行：{'、'.join(res['runs'])}）。"
                 "把这个 zip 发回来就行；里面文本文件的本机路径已经换掉了")
        self._reveal(res["zip"])
        return res["zip"]

    @staticmethod
    def _reveal(path):
        """在资源管理器里打开所在文件夹并选中这个文件。打不开不要紧，路径已经写在日志里。"""
        try:
            import subprocess
            subprocess.Popen(["explorer", f"/select,{path}"])
        except OSError:
            pass

    def shot(self, tag="shot"):
        self.connect()
        if self.hwnd is None:
            return None
        from arkautoplay import imgio
        from arkautoplay.capture import Grabber
        g = Grabber(self.hwnd).start()
        img = g.grab()
        g.stop()
        if img is None:
            self.log("没截到图")
            return None
        p = work_dir("shots") / time.strftime(f"{tag}_%H%M%S.png")
        imgio.write_png(img, p)
        self.log(f"截图 {img.shape[1]}×{img.shape[0]} → {p}")
        return img, p

    def calib(self):
        self.log("3 秒后截图：现在去游戏里暂停，按住一张卡往上拖一点不松手（能放的格亮绿），等截完再松")
        self.root.after(3000, self._calib_do)

    def _calib_do(self):
        res = self.shot(tag="calib")
        if res is None:
            return
        img, p = res
        from arkautoplay import camera as CAM
        from arkautoplay import draw, imgio, sidecal
        from arkautoplay.cli import load_stage, side_pose_file
        from arkautoplay.hud import Hud
        stage = load_stage(self.axis.level_id if self.axis else "level_crisis_v2_05-01")
        h, w = img.shape[:2]
        best = None
        score = lambda r: r.get("recall", 0) - 0.15 * (1 - r.get("precision", 0))  # noqa: E731
        for pos in ("MELEE", "RANGED", "ALL"):                # 拖的是能放任何格的卡（棋子等）时绿格是 ALL（审计 F10）
            r = sidecal.auto_calibrate(img, stage, Hud(w, h, self._num(self.v_ui, 90)), pos)
            if "pose" in r and (best is None or score(r) > score(best[1])):
                best = (pos, r)
        if best is None:
            self.log("标定失败：截图里没认出绿格")
            return
        pos, r = best
        out = p.with_name(p.stem + "_grid.png")
        imgio.write_png(draw.grid_overlay(img.copy(), stage, r["pose"]), out)
        d = sidecal.pose_shift_tiles(stage, w, h, r["pose"], CAM.side_pose_guesses(stage, w, h)[0])
        if r["ok"] and d > 0.6:
            self.log(f"侧视标定的结果和默认侧视模型差 {d:.2f} 格，太大，不存。看叠格线图 {out}；多半是截图时没按住卡")
        elif r["ok"]:
            CAM.save_pose(side_pose_file(), stage, w, h, r["pose"], how=f"面板标定 {p.name}", recall=r["recall"])
            from arkautoplay.cli import forget_session_side
            forget_session_side()                             # 下一局用刚标定的这份，不用前几局自动标定留下的
            self.log(f"侧视标定成功（按{ {'MELEE': '近战', 'RANGED': '远程'}.get(pos, '近战远程都能放的') }位，绿格覆盖 {r['recall']:.0%}），存好了。叠格线图 {out}")
        else:
            self.log(f"侧视标定没过：{r.get('why')}。叠格线图 {out}")

    def grid_map(self):
        from arkautoplay import draw, imgio
        from arkautoplay.cli import load_stage
        stage = load_stage(self.axis.level_id if self.axis else "level_crisis_v2_05-01")
        p = work_dir("out") / f"map_{stage.level_id}.png"
        imgio.write_png(draw.map_png(stage), p)
        self.log(f"格子图 {p}")
        try:
            import os
            os.startfile(p)                                      # noqa: S606（用系统看图软件打开）
        except OSError:
            pass

    def close(self):
        self.stop_event.set()
        self._clear_notice()
        self.grant = None
        for a in self._after:
            try:
                self.root.after_cancel(a)
            except (tk.TclError, ValueError):
                pass
        if self.worker is not None:
            self.worker.join(timeout=5)
            try:                                                  # 运行中关窗口：结果写进明细和日志
                while True:
                    kind, val = self.q.get_nowait()
                    if kind == "done":
                        self._finished(val, closing=True)
            except queue.Empty:
                pass
            if self.worker is not None:                           # 5 秒还没停：急停信号一直留着，线程再发输入也会被拦住
                self._finished({"result": "面板关闭时还没停下", "groups": getattr(self.ex, "report", [])}, closing=True)
        if self.clock is not None:
            self.clock.stop()
        if self.hotkey is not None:
            self.hotkey.stop()
        self._save_cfg()
        self.root.destroy()


def main():
    import sys
    import traceback
    if sys.stdout is None or sys.stderr is None:                   # 没有黑框的 exe：输出写到文件
        f = (work_dir("logs") / "panel-console.txt").open("a", encoding="utf-8")
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f
    try:
        import ctypes
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        pass
    root = tk.Tk()
    p = Panel(root)
    root.report_callback_exception = lambda *exc: p.log("出错：" + "".join(traceback.format_exception(*exc))[-800:])
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
