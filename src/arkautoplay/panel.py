"""小窗（tkinter，置顶，无边框；画法在 window.py）：程序一开就只有这一块（用户 2026-12-22 改版）。

- 报轴（默认，不用点开始）：载入了轴就一直报。人自己打，程序读游戏时钟，列出后面几步做什么、还有多久（caller.py）。
  不发任何输入，所以急停键和鼠标甩角这时不管用。重开、开关暂停菜单都自己接上。
- 实战（点 Auto）：会发键鼠。开始后小窗变成鼠标穿透（免得拖卡划过时被小窗截走），选单收起，这时只能用急停键或鼠标甩到左上角停。
  一局结束（打完、失败、重开、超帧）以后自动等下一局，开局就从第 1 组打（用户 2026-12-13 要的）。
  这时没有人点确认，所以许可管得严（Grant）：只有人点 Auto 并确认才有；绑着那扇游戏窗口、那个时钟、那份轴、那套设置和
  键位，哪样变了都作废；急停、出错停下、进打包或选轴、等太久也作废。作废以后要打就再点 Auto。
  Auto 的颜色：青色在打或在等下一局；琥珀色是程序先暂停了游戏在核对（游戏恢复运行就变回来）；红底是停下了，
  状态行写原因（会等下一局的，下一局开始变回青色；不打了的，亮到再点 Auto）；灰色是没开或人自己停的。
- 离线演练（选单“除错”）：不连游戏，用模拟时钟把整条轴走一遍，看流程和每步的坐标。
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
from arkautoplay import gamesettings, stages
from arkautoplay.caller import left_text, time_text
from arkautoplay.checkpoints import Checkpoints, DIMO, parse_groups
from arkautoplay.logtext import Detail, shown
from arkautoplay.paths import DATA, work_dir
from arkautoplay.rounds import CYCLE, FrameTrack

# “暂停中直接点”（click）不再列：游戏目前不支持，暂停时点不中单位（用户 2026-12-09）。以前选过它的配置会回到默认的触摸注入；
# 哪天游戏支持了，命令行的 --select click 还留着。
SELECT_MODES = (("touch", "触摸注入（默认）"), ("mouse", "键盘+鼠标"))
WAIT_MAX_S = 600              # 实战结束后最多等这么久的下一局；再久多半是去干别的了
PACK_RUNS = 3                 # “打包日志”按钮打最近几次运行：出问题后又试过一两次也还在里面（报轴的不算，feedback._latest）
FOLLOW_S = 2.0                # 没在实战时，每隔这么久看一眼游戏窗口换了没有（先开程序后开游戏、游戏重开）
ERRS_SHOWN = 6                # 轴有问题时小窗里最多列几条，多了把小窗撑到屏幕外；全的在日志里
STALE_S = 1.0                 # 时钟这么久没有新读数（游戏最小化了之类）：当读不到
STOP_KEY_SUGGEST = ("P", "O", "L", "K", "J", "H", "M", "N", "B", "T", "R", "U", "I", "F12")
SERVER_CHOICES = (("auto", "自动"), ("cn", "国服/B服"), ("tc", "繁中服"), ("jp", "日服"), ("kr", "韩服"), ("en", "国际服"))
MENU_MODES = (("warn", "只记日志（默认）"), ("stop", "觉得不对就停"), ("off", "不截图"))   # 和命令行 --menu-check 一一对应
AUTO_WINDOW = "自动"          # 选单“游戏窗口”没选时：只开着一个游戏就用它，开着几个用找到的第一个
TRANSPARENCY = (0, 10, 15, 20, 30, 40, 50, 60)   # 选单“游戏”里小窗透明度能选的（%）。15 就是原来的 0.85（用户 2026-12-23 要能调）
RESTART_KEY = "delete"        # Auto 实战里按这个键：停下、暂停、点齿轮、点“重新开始”，新的一局照常接上（用户 2026-12-23）


def _restarting(rep):
    """这一局是不是程序点了“重新开始”才结束的：key 是按 Delete，life 是掉耐久，不是给空串。"""
    if rep.get("end") != "battle_over":
        return ""
    info = rep.get("info") or {}
    if not (info.get("key_restart") or {}).get("clicked"):
        return ""
    return "life" if "loss_at" in (info.get("checkpoints") or {}) else "key"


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
        from arkautoplay import window as W
        self.W = W
        root.title(f"ArkAutoplay {build_label()}")
        self.cfg_path = work_dir() / "panel.json"
        cfg = self._load_cfg()
        self.q = queue.Queue()
        self.stop_event = threading.Event()
        self.restart_event = threading.Event()                # 实战里按 Delete：停下、重开这一关（用户 2026-12-23；restart.key_restart）
        self.hwnd = None
        self._connected_pid = None                            # 当前时钟连的是哪个进程，自动选窗也要记
        self.picked = None                                    # 开着几个游戏时人选的窗口；None 是自动
        self._picked_pid = None
        self._window_choices = {}
        self.clock = None
        self.ex = None
        self.worker = None
        self.aborted = False                                  # 上一次实战 / 演练没打完就停了：提醒把日志发回来
        self.status = {}
        self.hotkey = None
        self.axis = None
        self.axis_errs = []                                   # 载入失败时列表里列的问题
        self.panel_hwnd = None
        self.mode = ""                                        # 正在跑（或上一次跑）的是哪种模式
        self.grant = None                                     # 自动接下一局的许可（Grant）；None 是没有
        self.starting = False                                 # 正在启动实战：这一会儿急停也要管用
        self.track = FrameTrack()                             # 一直看着时钟，认新的一局
        self._poll_said = ""
        self.call_pos = cfg.get("call_pos")
        self.notice_timer = None
        self.watch = None                                     # 报轴（caller.Caller）：没在实战、演练时一直报（用户 2026-12-22：默认就是报轴）
        self.watch_log = None
        self.lister = None                                    # 实战、演练时列步骤用的（Caller live=True，只用 view）
        self.beeper = None
        self.auto_state = "off"                               # Auto 按钮：off / on / warn / red / error（用户 2026-12-22）
        self.msg = None                                       # 状态行 (种类, 原因)；None 不显示
        self.collapsed = False                                # 列表折叠：每次开程序都是展开的
        self._next_follow = 0.0
        self._moved = (None, 0.0)                             # 最近一次帧变了的 (帧, 时刻)：分子弹时间和暂停
        self.v_points = tk.StringVar(value="")  # 主动重开不跨文件或面板会话记住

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
        clear = cfg.get("transparency", 15)
        self.v_clear = tk.StringVar(value=f"{clear if clear in TRANSPARENCY else 15}%")
        sel = cfg.get("select")
        self.v_select = tk.StringVar(value=sel if sel in [t for _, t in SELECT_MODES] else SELECT_MODES[0][1])
        self.stop_key = str(cfg.get("stop_key") or "p").strip().lower()
        self.v_stop = tk.StringVar(value=self.stop_key.upper())
        self._legacy_server = cfg.get("server") if gamesettings.shared_server() is None else None
        self.v_window = tk.StringVar(value=AUTO_WINDOW)
        self.v_server = tk.StringVar(value=self._server_label(gamesettings.chosen_server(self._legacy_server)))
        mc = cfg.get("menu_check")
        self.v_menu_check = tk.StringVar(value=next((t for k, t in MENU_MODES if k == mc), MENU_MODES[0][1]))
        self.v_hot = tk.StringVar(value="")
        self.v_auto = tk.StringVar(value="")                  # 重开自动接上的说明：鼠标停在 Auto 上显示
        self.v_smart = tk.BooleanVar(value=cfg.get("smart_speed", False))
        self.v_speed_up = tk.StringVar(value=str(cfg.get("speed_up", 60)))
        self.v_speed_back = tk.StringVar(value=str(cfg.get("speed_back", 45)))
        self.v_speed_note = tk.StringVar(value="")

        # 日志：小窗上不放，选单“除错”里点“看日志”才出来（结果、问题照样写；跑的时候也写日志文件）
        self.logwin = tk.Toplevel(root)
        self.logwin.withdraw()
        self.logwin.title("ArkAutoplay 日志")
        self.logwin.protocol("WM_DELETE_WINDOW", self.logwin.withdraw)
        self.logbox = ScrolledText(self.logwin, height=24, width=96, font=("Consolas", 9))
        self.logbox.pack(fill="both", expand=True)

        W.dark_style(root)
        self.win = W.MiniWindow(root, {"auto": self.auto, "menu": self.toggle_menu, "pick": self.pick_axis,
                                       "reload": self.reload_axis, "toggle_list": self.toggle_list, "close": self.close,
                                       "auto_tip": self.v_auto.get}, px=W.screen_px(root))
        self.win.on_moved = self._moved_window
        self.menu = W.Menu(root, f"ArkAutoplay {build_label()}", px=self.win.px)
        self._build_menu()
        self.win.put(self.call_pos if isinstance(self.call_pos, list) and len(self.call_pos) == 2 else (40, 180))

        # 改了会影响怎么打的设置，许可就作废（急停键在 apply_stop_key 里管；“从第几组”不影响下一局，总是从第 1 组）
        for v in (self.v_mode, self.v_axis, self.v_ui, self.v_offset, self.v_lead, self.v_auto_lead, self.v_simple, self.v_auto_side,
                  self.v_shots, self.v_slow, self.v_select, self.v_server, self.v_menu_check, self.v_points,
                  self.v_smart, self.v_speed_up, self.v_speed_back):
            v.trace_add("write", lambda *_a: self._revoke("改了设置"))
        self.v_axis.trace_add("write", lambda *_a: self.v_points.set(""))
        self.v_ui.trace_add("write", lambda *_a: self._tell_clock())
        for v in (self.v_offset, self.v_beep):                # 报轴的偏移、提示音改了：报轴重新照新的来
            v.trace_add("write", lambda *_a: self._new_watch())
        self.v_smart.trace_add("write", lambda *_a: self._show_speed_note())
        self.v_clear.trace_add("write", lambda *_a: self._apply_alpha(save=True))   # 只管小窗好不好看，不影响怎么打，许可不作废
        self._apply_alpha()
        self._show_speed_note()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._start_hotkey()
        self._show_auto()
        if self.v_axis.get().strip() and Path(self.v_axis.get().strip()).is_file():   # 记住上次用的轴，开程序就载入（用户 2026-12-22）
            self.check_axis()
        self._after = [root.after(300, self.connect), root.after(50, self.poll)]

    # —— 选单 ——
    def _build_menu(self):
        """选单六区（用户 2026-12-22 定）：执行、游戏、时差调整、实战代理、安全、除错。默认只展开执行、时差调整。"""
        m = self.menu
        b = m.section("执行", opened=True)
        r = m.row(b)
        m.label(r, "从第几组")
        m.spin(r, self.v_from, 1, 9999, width=5)

        b = m.section("游戏")
        r = m.row(b)
        m.label(r, "游戏窗口")
        cb = m.combo(r, self.v_window, [AUTO_WINDOW], width=28)
        cb.configure(postcommand=lambda cb=cb: cb.configure(values=[AUTO_WINDOW, *self._windows()]))
        cb.bind("<<ComboboxSelected>>", lambda _e: self.choose_window())
        r = m.row(b)
        m.label(r, "区服")
        cb = m.combo(r, self.v_server, [t for _, t in SERVER_CHOICES], width=8)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.choose_server())
        m.label(r, "  界面缩放")
        m.combo(r, self.v_ui, ("90", "100"), width=4, readonly=False)
        r = m.row(b)
        m.check(r, "报轴提示音", self.v_beep)
        m.label(r, "  小窗透明度")
        m.combo(r, self.v_clear, [f"{v}%" for v in TRANSPARENCY], width=4)

        b = m.section("时差调整", opened=True)
        r = m.row(b)
        self.m_sec = m.label(r, "--", fg=self.W.WHITE)
        self._arrows(r, 30)
        m.label(r, " s ")
        self.m_fr = m.label(r, "--", fg=self.W.CYAN)
        self._arrows(r, 1)
        m.label(r, "   ")
        m.button(r, self.W.GLYPHS["zero"][0 if self.win.icons else 1], self.reset_timer, tip="归零：现在这一刻算第 0 帧")
        self.b_undo = m.button(r, self.W.GLYPHS["undo"][0 if self.win.icons else 1], self.undo_timer, tip="复原：回到归零以前")
        if self.win.icons:
            for w in (r.winfo_children()[-2], r.winfo_children()[-1]):
                w.configure(font=(self.win.icons, 10))
        r = m.row(b)
        m.label(r, "只改读到的时间，不改轴；实战也照改过的时间打", small=True, fg=self.W.DIM)

        b = m.section("实战代理")
        r = m.row(b)
        m.label(r, "偏移")
        m.spin(r, self.v_offset, -30, 30)
        m.label(r, "帧    提前")
        m.spin(r, self.v_lead, 2, 60)
        m.label(r, "帧")
        m.check(r, "自动适应", self.v_auto_lead)
        r = m.row(b)
        m.check(r, "智能倍速：离下一次暂停多于", self.v_smart)
        m.spin(r, self.v_speed_up, 45, 900)
        m.label(r, "帧切 2X，剩")
        m.spin(r, self.v_speed_back, 30, 600)
        m.label(r, "帧切回")
        r = m.row(b, pady=0)
        tk.Label(r, textvariable=self.v_speed_note, bg=self.W.BG, fg=self.W.RED_TEXT, font=m.f_small, wraplength=420,
                 justify="left").pack(side="left")
        r = m.row(b)
        m.check(r, "慢速拖卡", self.v_slow)
        m.check(r, "自动标定侧视", self.v_auto_side)
        m.check(r, "简易模式（每步要写卡位）", self.v_simple)
        r = m.row(b)
        m.label(r, "技能 / 撤退前选中单位")
        m.combo(r, self.v_select, [t for _, t in SELECT_MODES], width=15)
        r = m.row(b)
        m.label(r, "掉耐久重开 · 检查点")
        m.entry(r, self.v_points, width=10)
        m.button(r, "从轴选", self.pick_points)
        m.button(r, "清空", lambda: self.v_points.set(""))

        b = m.section("安全")
        r = m.row(b)
        m.label(r, "急停键")
        cb = m.combo(r, self.v_stop, STOP_KEY_SUGGEST, width=5, readonly=False)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.apply_stop_key())
        cb.bind("<FocusOut>", lambda _e: self.apply_stop_key())
        cb.bind("<Return>", lambda _e: self.apply_stop_key())
        m.label(r, "或鼠标甩到左上角")
        r = m.row(b, pady=0)
        tk.Label(r, textvariable=self.v_hot, bg=self.W.BG, fg=self.W.DIM, font=m.f_small, wraplength=420,
                 justify="left").pack(side="left")

        b = m.section("除错")
        r = m.row(b)
        for text, cmd in (("连接游戏", self.connect), ("截图", self.shot), ("格子图", self.grid_map)):
            m.button(r, text, cmd)
        r = m.row(b)
        for text, cmd in (("标定侧视", self.calib), ("离线演练", self.dry_run), ("打包日志", self.pack_logs)):
            m.button(r, text, cmd)
        r = m.row(b)
        m.check(r, "存排查截图", self.v_shots)
        m.label(r, "选单核对")
        m.combo(r, self.v_menu_check, [t for _, t in MENU_MODES], width=13)
        r = m.row(b)
        m.button(r, "看日志", self.show_log)
        m.button(r, "关闭程序", self.close)

    def _arrows(self, parent, frames):
        """时差调整的上下键：秒的一下是 30 帧，帧的一下是 1 帧。"""
        box = tk.Frame(parent, bg=self.W.BG)
        box.pack(side="left", padx=(2, 0))
        for text, d in (("▲", frames), ("▼", -frames)):
            b = tk.Label(box, text=text, bg=self.W.BG, fg=self.W.GREY, font=(self.W.FAMILY, 7), cursor="hand2", pady=0)
            b.pack()
            b.bind("<Button-1>", lambda _e, d=d: self.shift_timer(d))

    def _summaries(self):
        """收起时标题右边写这一区现在的设置。"""
        m, sm = self.menu, []
        m.summary("执行", f"从第 {self.v_from.get()} 组")
        m.summary("游戏", f"{self.v_server.get()} · {self.v_ui.get()}% · 提示音{'开' if self.v_beep.get() else '关'}"
                        f" · 透明 {self.v_clear.get()}")
        shift = self._shift()
        m.summary("时差调整", "没调" if not shift else f"{'+' if shift > 0 else ''}{shift} 帧")
        sm.append(f"偏移 {self.v_offset.get()}")
        sm.append(f"提前 {self.v_lead.get()}" + ("自动" if self.v_auto_lead.get() else ""))
        if self.v_smart.get():
            sm.append("智能倍速")
        if self.v_points.get().strip():
            sm.append("掉耐久重开")
        for v, text in ((self.v_slow, "慢拖"), (self.v_simple, "简易")):
            if v.get():
                sm.append(text)
        m.summary("实战代理", " · ".join(sm))
        m.summary("安全", f"急停 {self.stop_key.upper()}")
        dbg = [t for v, t in ((self.v_shots, "存截图"),) if v.get()]
        if self._menu_mode() != MENU_MODES[0][0]:
            dbg.append(self.v_menu_check.get())
        m.summary("除错", " · ".join(dbg))

    def toggle_menu(self):
        if self.worker is not None and self.mode == "live":
            return
        self.menu.show(not self.menu.shown)

    def toggle_list(self):
        self.collapsed = not self.collapsed

    def _moved_window(self):
        self.call_pos = self.win.pos()
        self.menu.place()

    def show_log(self):
        self.logwin.deiconify()
        self.logwin.lift()
        self.logbox.see("end")

    def _show_speed_note(self):
        # 智能倍速开着时一直提醒：停下以后游戏可能还在 2X（用户 2026-12-22）
        self.v_speed_note.set("智能倍速只在实战里切。急停、出错停下、手动操作、画面被挡住以后，游戏可能还在 2X，"
                              "接手前看一眼右上角；打的时候别自己切倍速" if self.v_smart.get() else "")

    # —— 时差调整：费用尺自己的计时平移（clock.SealClock）——
    def _shift(self):
        get = getattr(self.clock, "timer_shift", None)
        try:
            return int(get()) if get else 0
        except Exception:  # noqa: BLE001
            return 0

    def _timer_ok(self):
        if self.worker is not None and self.mode != "watch":
            self.log("正在跑，时差先不改")
            return False
        if getattr(self.clock, "adjust_timer", None) is None:
            self.log("还没连上游戏的时钟，调不了时差")
            return False
        return True

    def shift_timer(self, frames):
        if self._timer_ok():
            self._revoke("调了时差")                          # 和别的设置一样：下一局会照调过的时间打，要人再确认一次
            self.clock.adjust_timer(frames)

    def reset_timer(self):
        if self._timer_ok():
            self._revoke("调了时差")
            self.clock.reset_timer()
            self.log("时差：现在这一刻算第 0 帧（点“复原”回到以前）")

    def undo_timer(self):
        if self._timer_ok():
            self._revoke("调了时差")
            if not self.clock.undo_reset_timer():
                self.log("没有可以复原的归零")

    # —— 杂项 ——
    def _load_cfg(self):
        try:
            return json.loads(self.cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _clear(self):
        """选单里选的小窗透明度（%）；不是能选的就当默认 15。"""
        try:
            v = int(self.v_clear.get().rstrip("%"))
        except ValueError:
            return 15
        return v if v in TRANSPARENCY else 15

    def _alpha(self):
        return 1 - self._clear() / 100

    def _apply_alpha(self, save=False):
        """改了透明度马上生效、记住。实战时选单收着改不了，穿透时照这个透明度（set_click_through）。"""
        try:
            self.root.attributes("-alpha", self._alpha())
        except tk.TclError:
            pass
        if save:
            self._save_cfg()

    def _save_cfg(self):
        d = {"axis": self.v_axis.get(), "ui": self._num(self.v_ui, 90), "offset": self._num(self.v_offset, 0),
             "lead_frames": self._num(self.v_lead, 3), "auto_lead": bool(self.v_auto_lead.get()), "auto_side": bool(self.v_auto_side.get()), "select": self.v_select.get(),
             "save_shots": bool(self.v_shots.get()), "slow_drag": bool(self.v_slow.get()), "simple": bool(self.v_simple.get()),
             "stop_key": self.stop_key, "menu_check": self._menu_mode(),
             "beep": bool(self.v_beep.get()), "call_pos": self.call_pos, "smart_speed": bool(self.v_smart.get()),
             "speed_up": self._num(self.v_speed_up, 60), "speed_back": self._num(self.v_speed_back, 45),
             "transparency": self._clear()}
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
            self._tell_clock()
        return sid

    @staticmethod
    def _server_label(sid):
        return next((t for k, t in SERVER_CHOICES if k == sid), SERVER_CHOICES[0][1])

    def _windows(self):
        """展开时记下每一项对应的窗口。选中时别重新编号，期间可能有同名窗口开关。"""
        from arkautoplay import winapi
        out = {}
        for i, h in enumerate(winapi.game_windows(unity=True), 1):
            try:
                w, hgt = winapi.client_rect(h)[2:]
            except OSError:
                continue
            pid = winapi.window_pid(h)
            if pid is not None:
                out[f"{i}：{winapi.window_title(h)} {w}×{hgt}"] = (h, pid)
        self._window_choices = out
        self.v_window.set(next((k for k, v in out.items() if v == (self.picked, self._picked_pid)), AUTO_WINDOW))
        return out

    def choose_window(self):
        """开着几个游戏时选用哪一个：选了就把那个窗口切到前面，看得见是不是它。只管这次打开程序。"""
        from arkautoplay import winapi
        if self.worker is not None:
            self.log("正在跑，打完再换窗口")
            self._windows()
            return
        choice = self.v_window.get()
        h, pid = self._window_choices.get(choice, (None, None))
        if choice != AUTO_WINDOW and (h is None or winapi.window_pid(h) != pid):
            self.log("选的游戏窗口已经关了，请重新选")
            self._windows()
            return
        self.picked, self._picked_pid = h, pid
        if self.picked is not None:
            winapi.bring_to_front(self.picked)
        self.connect()

    def _find_game(self):
        """人选了窗口就用它；它关了，或者没选，就自动找。"""
        from arkautoplay import winapi
        if self.picked is not None:
            if winapi.window_pid(self.picked) == self._picked_pid:
                return self.picked
            self.picked = self._picked_pid = None
            self.v_window.set(AUTO_WINDOW)
        return winapi.find_game_window(unity=True)            # 和下拉框一样，只连游戏，不选标题里有游戏名的网页

    def _clock_stage(self):
        """现在这条轴的关卡该怎么读钟：(有没有印章条, 界面缩放)。没载入轴当涤墨。涤墨的界面缩放由时钟自己认；
        别的关先看游戏设置，读不到才用选单里填的。"""
        if stages.has_seal_bar(self.axis.level_id if self.axis is not None else DIMO):
            return True, None
        from arkautoplay.cli import game_ui
        from arkautoplay.hud import ui_factor
        return False, game_ui(self.hwnd, gamesettings.chosen_server(self._legacy_server)) or ui_factor(self.v_ui.get())

    def _tell_clock(self):
        tell = getattr(self.clock, "set_stage", None)
        if tell is not None:
            tell(*self._clock_stage())
        cycle = stages.clock_cycle(self.axis.level_id if self.axis is not None else DIMO)
        if cycle != self.track.cycle:
            self.track = FrameTrack(cycle)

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
        self._tell_clock()                                    # 选单变量先变，写完共享设置再读这个区服的界面缩放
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
                                      focus=lambda: {self.hwnd, self.panel_hwnd},
                                      hot=[(RESTART_KEY, self._restart_armed, self._restart_pressed)])
            self.hotkey.start()
            self._show_hot()
        except Exception as e:  # noqa: BLE001
            self.v_hot.set(f"急停不可用：{e}（不要用实战）")
            self.hotkey = None

    def _restart_armed(self):
        """Delete 什么时候管用：只在 Auto 实战这一局正在打、手里有自动接下一局的许可时（重开以后要靠它接上）。
        报轴、演练、等下一局的时候都不管（报轴不发输入，用户 2026-12-23）。"""
        ex = self.ex
        return (self.worker is not None and self.mode == "live" and self.grant is not None
                and ex is not None and getattr(ex, "restart_event", None) is self.restart_event)

    def _stop_hint(self):
        """Auto 开着时状态行一直写的那句（用户 2026-12-23 定的字）。Delete 这时按了没用（在等下一局、键被占用）就不写它。"""
        hint = f"离开鼠标键盘，{self.stop_key.upper()}：终止代理"
        return hint + (f"，{RESTART_KEY.capitalize()}：自动重启战斗" if self._restart_armed() else "")

    def _restart_pressed(self):
        if not self.restart_event.is_set():
            self.restart_event.set()
            self.log(f"按了 {RESTART_KEY.capitalize()}：停下，重开这一关")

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
        hwnd = self._find_game()
        if not hwnd:
            if self.worker is None and self.hwnd is not None:   # 游戏关了：旧窗口和时钟作废（审计 F10）
                if self.clock is not None:
                    self.clock.stop()
                self._changed_game()
                self.hwnd, self.clock = None, None
            return
        alive = self.clock is not None and self.clock.error is None and self.clock._thread is not None and self.clock._thread.is_alive()
        pid = winapi.window_pid(hwnd)
        if hwnd == self.hwnd and pid == self._connected_pid and alive:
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
        self.hwnd, self._connected_pid = hwnd, pid
        self.log(f"找到游戏窗口：画面 {w}×{h}")
        seal_bar, ui = self._clock_stage()
        self.clock = SealClock(hwnd=hwnd, log=self.log, seal_bar=seal_bar, ui=ui)
        self.clock.start()

    def _changed_game(self):
        """换了游戏窗口或者时钟：以前看到的都不算数，许可作废。"""
        self._connected_pid = None
        self.track = FrameTrack(self.track.cycle)
        self._revoke("换了游戏窗口或者时钟重新连过")
        if self.watch is not None:
            self._new_watch()                                 # 报轴另记圈数和报过的组，不能从上一个窗口接着算

    def _follow_game(self):
        """默认就在报轴，没有“开始”可点：先开程序后开游戏、游戏重开过，都要自己连上。窗口没变就什么都不做（时钟坏了也不在这里反复重连）。
        实战、演练在跑和等下一局时不看：那时换了窗口许可就该作废，由原来的核对管。"""
        now = time.monotonic()
        if self.worker is not None or self.grant is not None or self.starting or now < self._next_follow:
            return
        self._next_follow = now + FOLLOW_S
        from arkautoplay import winapi
        game = self._find_game()
        pid = winapi.window_pid(self.hwnd) if self.hwnd is not None else None
        gone = self.hwnd is not None and (pid is None or self._connected_pid not in (None, pid))
        if gone or (game is not None and game != self.hwnd):
            self.connect()

    def poll(self):
        """每 0.05 秒刷新一次，实战时 0.1 秒（小窗只是给人看一眼，别和执行线程抢）。出了没料到的错：许可作废、说一句，接着刷新（停了刷新，面板就不动了；外部审计 2026-12-13 A12）。"""
        try:
            self._poll()
        except Exception as e:  # noqa: BLE001
            self._revoke("面板刷新出错")
            said = f"{type(e).__name__}: {e}"
            if said != self._poll_said:
                self._poll_said = said
                self.log(f"面板刷新出错：{said}")
        finally:
            self._after[1] = self.root.after(100 if self.worker is not None and self.mode == "live" else 50, self.poll)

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
        r = None
        ck = self.ex.clock if (self.ex is not None and self.worker is not None) else self.clock
        if ck is not None:
            r = ck.latest()
            if self.clock is not None:
                self._watch_rounds(self.clock.latest())
        if self.stop_event.is_set():                          # 急停信号只在人再点“开始”时才清（start）：许可跟着作废，不会停一下又接着打
            self._revoke("停了")
        self._warn_done(r)
        self.win.show(self._view(r))
        if self.menu.shown:                                   # 选单收着时看不见，不用刷
            self._summaries()
            self._sync_timer_box()
        self._follow_game()

    def _view(self, r):
        """这一刻小窗该显示什么（window.MiniWindow.show）。报轴时喂 self.watch（认重开、到点响），实战、演练时只照帧列步骤。"""
        W = self.W
        msg = self.msg
        note = self.status.get("pause_note") if self.worker is not None and self.status.get("player_pause") else ""
        if msg is None and note:                              # 停在轴里写了备注的暂停：状态行写备注，第二行写可以主动继续（用户 2026-12-22）
            msg = ("pause", note)
        if msg is None and self.auto_state == "on":           # Auto 开着：状态行一直写怎么停（用户 2026-12-22）
            msg = ("info", self._stop_hint())
        v = {"auto": self.auto_state, "msg": msg, "collapsed": self.collapsed, "path": self.v_axis.get().strip(),
             "name": Path(self.v_axis.get().strip()).name if self.v_axis.get().strip() else ""}
        running = self.worker is not None
        if r is not None and r.frame is not None and time.perf_counter() - r.t > STALE_S:
            r = replace(r, frame=None, source="stale")        # 截图停更时 latest 还给旧帧：当读不到，不能标成可靠的青色
        frame = r.frame if r is not None else None
        if r is not None and r.frame is not None and frame != self._moved[0]:
            self._moved = (r.frame, time.perf_counter())
        rows, idx = [], None
        if self.watch is not None and not running and self.grant is None and r is not None:
            if self.beeper is not None or not self.v_beep.get():
                self.watch.beep = self.beeper if self.v_beep.get() else None
            f, rows, idx = self.watch.feed(r)
            frame = f if f is not None else frame
            idx = self.watch.first + idx
        elif self.lister is not None:
            if running and self.status.get("frame") is not None and self.mode == "dry":
                frame = self.status.get("frame")
            rows, idx = self.lister.view(frame)
            if running and self.status.get("idx") is not None:
                idx = self.status["idx"]
        # 圆点：读数可信度（费用尺徽章的颜色）
        if r is None or r.frame is None or frame is None:
            v["dot"] = W.GREY
        elif getattr(r, "flaky", False):
            v["dot"] = W.RED
        else:
            v["dot"] = W.DOT_COLORS.get(r.source, W.GREY)
        if frame is not None:
            sec, fr = time_text(frame, self.axis.tmode if self.axis else ()).split(":")
            v["sec"], v["fr"] = f"{int(sec):02d}", fr
        v["icon"] = self._state_icon(r, frame)
        if self.axis is not None:
            total = len(self.axis.groups())
            v["count"] = f"{min((idx or 0), total - 1) + 1}/{total}" if total else ""
            v["body"], v["rows"] = "rows", rows
        elif self.axis_errs:
            v["body"], v["errors"] = "errors", self.axis_errs
        else:
            v["body"] = "empty"
        return v

    def _state_icon(self, r, frame):
        """运行状态图标（用户 2026-12-22）：暂停 / 1X / 2X / 认不出倍速 / 子弹时间（侧视、时钟在走）。
        倍速、侧视只看右上角倍速键：时钟的每张截图里都带着（Reading.speed），报轴、实战一样用。"""
        if r is None or frame is None or not r.in_battle:
            return ""
        moving = time.perf_counter() - self._moved[1] < 0.35
        ex = self.ex if (self.worker is not None and self.mode == "live") else None
        if moving and (r.speed == "hidden" or ex is not None and getattr(ex, "_slow", False)):
            return "bullet"
        if r.paused:
            return "pause"
        return {1: "x1", 2: "x2"}.get(r.speed if r.speed is not None else getattr(ex, "speed_now", None), "run")

    def _sync_timer_box(self):
        """选单“时差调整”那一行跟着现在的时间走。"""
        if not self.menu.shown:
            return
        r = self.clock.latest() if self.clock is not None else None
        if r is not None and r.frame is not None:
            sec, fr = time_text(r.frame, self.axis.tmode if self.axis else ()).split(":")
            self.m_sec.configure(text=f"{int(sec):02d}")
            self.m_fr.configure(text=fr)
        else:
            self.m_sec.configure(text="--")
            self.m_fr.configure(text="--")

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

    # —— Auto 按钮、状态行（用户 2026-12-22）——
    def _set_auto(self, state, msg=None):
        """state：off 熄灭 / on 青色 / warn 琥珀 / red 红底（这一局停了、会等下一局）/ error 红底（不打了，亮到再点 Auto）。"""
        self.auto_state = state
        self.msg = (state, msg) if msg and state in ("warn", "red", "error") else None

    def _warn_done(self, r):
        """Warning：游戏一恢复运行（程序自己继续或玩家继续）就变回 Auto。"""
        if self.auto_state == "warn" and self.worker is not None and self.mode == "live":
            if self.status.get("state") != "核对时钟" and r is not None and r.paused is False:
                self._set_auto("on")

    @staticmethod
    def _why(rep, ex=None):
        """停下的原因 → 状态行的几个字。"""
        import re
        end, res = rep.get("end"), str(rep.get("result") or "")
        n = (getattr(ex, "idx", None) or 0) + 1
        if end == "late":
            m = re.search(r"超了 (\d+) 帧", res)
            return f"第 {n} 组超 {m.group(1) if m else '?'} 帧，等下一局"
        if end == "missed":
            return "开始晚了，等下一局"
        if end == "focus":
            return "游戏不在前台，已停止"
        if end == "input":
            return "输入被系统拒绝"
        if "卡栏上找不到" in res:
            return f"第 {n} 组找不到卡"
        if end in ("", None) and "时钟" in res:
            return "时钟读数不可信"
        return re.sub(r"^(停止|出错停下|中断)(（[^）]*）)?：", "", res)

    def auto(self):
        """Auto：等于以前选“实战”再点“开始”（照旧先跳确认框）。在跑、在等下一局时再点是停止（实战时小窗本来点不到；
        点得到说明鼠标穿透没设成，或者在离线演练，都该停得下来）。"""
        if self.worker is not None or self.grant is not None:
            self.stop()
            return
        self.v_mode.set("live")
        self.start()

    def dry_run(self):
        """除错 → 离线演练：不连游戏，用模拟时钟把整条轴走一遍。"""
        if self.worker is not None:
            self.log("已经在跑了")
            return
        self.v_mode.set("dry")
        self.start()

    def _show_auto(self, why=""):
        """重开自动接上现在会不会自动打、照什么打、怎么停（鼠标停在 Auto 上显示）。"""
        g, key = self.grant, self.stop_key.upper()
        if g is None:
            self.v_auto.set("实战重开自动接上：没开" + (f"（{why}）。要打就点 Auto" if why else "。点 Auto 开始实战"))
            return
        doing = "在等下一局，开局就从第 1 组打" if g.waiting_since is not None else "开着，这一局结束后等下一局"
        self.v_auto.set(f"实战重开自动接上：{doing}。轴 {Path(g.axis_path).name}，偏移 {g.settings.frame_offset}。"
                        f"不打了：游戏或小窗在前台时按 {key}，或把鼠标甩到左上角；去打别的关之前一定要停")

    def _revoke(self, why, error=False):
        """许可作废：不再自动开始。要打就人再点 Auto。error：不是人自己改的、停的（窗口变了、轴读不了之类），Auto 标红。"""
        if self.grant is None:
            return
        self.grant = None
        self._show_auto(why)
        if error:
            self._set_auto("error", why)
        elif self.auto_state != "error":
            self._set_auto("off")
        self.log(f"{why}：不再自动接下一局。要打就再点 Auto")

    def _watch_rounds(self, r):
        """每次刷新都喂时钟读数；在等下一局时认到新的一局就自动开始（认法和依据见 rounds.py）。
        认新的一局看的是没平移的帧（时差调整不算，用户 2026-12-22）。"""
        from arkautoplay.clock import raw_frame
        if r.frame is not None and getattr(r, "shift", 0):
            r = replace(r, frame=raw_frame(r))
        _, event = self.track.feed(r)
        g = self.grant
        if event != "new" or g is None or g.waiting_since is None or self.worker is not None:
            return
        if not self.track.sure:
            self._revoke("像是新的一局，可" + ("上一局停在 40 秒的整数倍附近" if self.track.cycle == CYCLE else "上一局还停在开局")
                         + "，分不清是不是关了暂停菜单", error=True)
            return
        why = self._not_same(g)
        if why:
            self._revoke(why, error=why != "停了")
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
        if g.waiting_since is None:                          # 正在重开。等新局时由 _next_round 核对要跑的那份轴
            import hashlib
            try:
                size = self.ex.info.get("window")
                if size and winapi.client_rect(g.hwnd)[2:] != tuple(size):
                    return "游戏画面大小变了"
                if hashlib.sha256(Path(g.axis_path).read_bytes()).hexdigest() != g.sha:
                    return "轴文件改过了"
            except OSError:
                return "无法核对游戏窗口或轴文件"
        return ""

    def _next_round(self, g):
        try:
            ax = AX.load(g.axis_path)
        except (AX.AxisError, OSError) as e:
            self._revoke(f"轴读不了（{e}）", error=True)
            return
        if ax.sha256 != g.sha:
            self._revoke("轴文件改过了，点 Auto 用新的", error=True)
            return
        self.v_from.set("1")
        why = self._launch("live", replace(g.settings, start_group=0, again=True), ax, g.axis_path, keys=g.keys)
        if why:
            self._revoke("没能自动接上：" + why, error=True)
        elif self.grant is not None:
            self.grant.waiting_since = None
            self._set_auto("on")                              # 新的一局开始：红底、Warning 都变回青色 Auto
            self._show_auto()

    def _after_round(self, rep):
        """实战这一局结束了：只有“打完了、这一局没了、超帧、晚了”（executor.GO_ON）才接着等下一局，别的都要人看一眼再开始。"""
        from arkautoplay.executor import GO_ON
        if self.mode != "live":
            return
        end = rep.get("end")
        user = self.stop_event.is_set() or end == "user"
        restarting = _restarting(rep)
        if self.grant is None:                                # 没给许可（没读到键位之类）：这一局停了就是停了
            quiet = user or end in ("done", "battle_over")
            self._set_auto("off" if quiet else "error", None if quiet else self._why(rep, self.ex))
            return
        if user:
            self._revoke("停了")
            self._set_auto("off")
        elif end not in GO_ON or (rep.get("info") or {}).get("stuck_inputs"):
            why = "按键可能没松开" if end in GO_ON else self._why(rep, self.ex)
            self._revoke("这一局是出错停下的")
            self._set_auto("error", why)
        else:
            if end in ("late", "missed"):
                self._set_auto("red", self._why(rep, self.ex))
            elif restarting:
                self._set_auto("warn", "按了 Delete，重开中" if restarting == "key" else "掉耐久，重开中")
            else:
                self._set_auto("on")
            if self.grant.settings.checkpoints:
                if restarting == "life":
                    self.grant.retries += 1
                self.log(f"本次已开始 {self.grant.attempts} 局，因掉耐久点过 {self.grant.retries} 次重开")
            self.grant.waiting_since = time.monotonic()
            self._show_auto()
            self.log(f"在等下一局：开局就自动从第 1 组打。不想打了按 {self.stop_key.upper()}，或把鼠标甩到左上角")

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
            self.axis, self.axis_errs = None, [f"轴读不了：{e}"]
            self._tell_clock()
            self._new_watch()
            return None
        errs, _ = check_axis(ax, stage, names, simple=bool(self.v_simple.get()))
        # 提示（warns）不进视窗（用户 2026-12-16：一条轴能刷出二三十条，队友看不过来）；开跑时写进日志文件，命令行 check 能看全。
        # 没过关只列原因，过关了报一句读到了什么。
        for e in errs:
            self.log("问题：" + e)
        if not errs:
            self.log(f"轴 {Path(p).name}：{len(ax.steps)} 步 / {len(ax.groups())} 组，卡栏 {' '.join(names.display(c) for c in ax.bar)}")
            if not stages.has_seal_bar(ax.level_id):
                self.log("注意：这一关没有印章条，时钟数的是费用条。费用满 99 以后没有东西能数帧，那之后的时间是推的，可能差几帧；"
                         "涤墨以外的关真机上只试过 1-7 和 7-18")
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
        self.axis, self.axis_errs = (ax if not errs else None), ["问题：" + e for e in errs[:ERRS_SHOWN]]
        if len(errs) > ERRS_SHOWN:
            self.axis_errs.append(f"……一共 {len(errs)} 条，全的看日志（选单“除错 → 看日志”）")
        self._tell_clock()
        self._new_watch()
        return self.axis

    def reload_axis(self):
        """列表表头“更新轴表”：重新读同一份文件。"""
        if self.worker is not None and self.mode != "watch":
            self.log("正在跑，打完再更新轴表")
            return
        if self.v_axis.get().strip():
            self._revoke("更新了轴表")
            self.check_axis()

    def _new_watch(self):
        """照现在的轴、偏移、提示音重开报轴（默认就是报轴，用户 2026-12-22）；轴没载入或有问题就不报。
        实战、演练时列步骤用的 lister（暂停、拿取照实战的写法）一起换。"""
        from arkautoplay.caller import Beeper, Caller
        from arkautoplay.names import Names
        if self.watch is not None:
            self._close_watch()
        if self.axis is None:
            self.watch = self.lister = None
            return
        s = self._settings()
        s.start_group = 0
        from arkautoplay import build_label
        axis_name, stamp = Path(self.v_axis.get().strip()).name, time.strftime('%Y%m%d-%H%M%S')
        if self.beeper is None:
            try:
                self.beeper = Beeper()
            except Exception:  # noqa: BLE001
                self.beeper = None
        opened = []                                           # 有话要写才建日志文件：光开着、改偏移不留一堆空的

        def wlog(msg):
            self.log(msg)
            if not opened:
                opened.append(True)
                try:
                    self.watch_log = (work_dir("logs") / f"run-{stamp}-watch.txt").open("w", encoding="utf-8")
                    self.watch_log.write(f"ArkAutoplay {build_label()}，报轴 {axis_name}，偏移 {s.frame_offset}\n")
                except OSError:
                    self.watch_log = None
            if self.watch_log is not None:
                try:
                    self.watch_log.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
                    self.watch_log.flush()
                except (OSError, ValueError):
                    pass
        names = Names.default()
        self.watch = Caller(self.axis, None, s, names, log=wlog, beep=self.beeper if s.beep else None)
        self.lister = Caller(self.axis, None, s, names, log=lambda _m: None, live=True)
        n = max(self.watch.rows, self.lister.rows)
        samples = [(x["act"], x["who"], " ".join(y for y in (x["where"], x["note"]) if y))
                   for c in (self.watch, self.lister) for _, items in c.groups for x in items if isinstance(x, dict)]
        self.win.set_rows(n, samples)

    def _close_watch(self):
        if self.watch_log is not None:
            try:
                self.watch_log.close()
            except OSError:
                pass
            self.watch_log = None
        self.watch = None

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
        self._revoke("重新点了开始")
        mode = self.v_mode.get()
        checked = self.check_axis()                           # 这一下读到、检查过的轴就是要跑的那份：下面不再重读文件
        if checked is None:
            messagebox.showwarning("ArkAutoplay", "轴没载入或有问题，看小窗的列表；列表里没写问题就看日志（选单“除错 → 看日志”）")
            return
        if mode == "watch":                                   # 报轴不用点开始：载入了轴就一直在报（用户 2026-12-22）
            return
        if not self.apply_stop_key():
            messagebox.showwarning("ArkAutoplay", "急停键不能用，看日志")
            return
        if mode != "dry":
            self.connect()                               # 每次都核对：游戏重开、时钟坏了会重新连（审计 F10）
            if self.hwnd is None or self.clock is None:
                messagebox.showwarning("ArkAutoplay", "没找到游戏窗口")
                return
        if mode == "live" and (self.hotkey is None or not self.hotkey.thread.is_alive()):
            messagebox.showwarning("ArkAutoplay", "急停看门没在运行（选单“安全”里有红字），不能用实战：实战开始后小窗点不动，"
                                   "没有急停就停不下来。重开程序再试")
            return
        s = self._settings()
        path = self.v_axis.get().strip()
        if mode == "live":
            s.checkpoints = parse_groups(self.v_points.get(), len(checked.groups()))
            notice = ""
            if s.checkpoints:
                notice += f"· 掉耐久重开：第 {s.checkpoints[-1]} 组前一掉耐久就自动重开，请留人看护\n"
            from arkautoplay.executor import speed_problem
            problem = speed_problem(s)
            if problem:
                messagebox.showwarning("ArkAutoplay", problem)
                return
            if s.smart_speed:
                notice += "· 智能倍速：停下后游戏可能还在 2X\n"
            if self._shift():
                notice += f"· 时差调过 {self._shift():+d} 帧，照调过的时间打\n"
            self.menu.show(False)                             # 确认框只锁得住小窗，锁不住选单：开着的话框还没关就能点离线演练、改设置
            key = self.stop_key.upper()
            from arkautoplay import winapi
            target = self.hwnd, winapi.window_pid(self.hwnd)
            # 用户 2026-12-22 定的精简版；“可以在编队界面点开始”写在使用手册里
            if not messagebox.askyesno("ArkAutoplay 实战", "开始对游戏发键鼠。\n\n"
                                       "· 先把小窗放到不挡画面的地方，开始后就不能移动、调整\n"
                                       f"· 停止：按 {key}，或把鼠标甩到左上角\n"
                                       "· 别点别的窗口，游戏不在前台会自动停\n"
                                       "· 打完会自动接下一局，换关前先停\n" + notice + "\n继续？"):
                return
            # 确认框打开时 Tk 仍可能轮询并跟到另一个游戏，窗口也可能被关掉后重用。
            if self.hwnd is None or (self.hwnd, winapi.window_pid(self.hwnd)) != target:
                why = "确认期间游戏窗口变了，请核对后再点 Auto"
                self.log(why)
                self._set_auto("error", why)
                return
        self.stop_event.clear()                               # 急停信号只在这里清：人刚刚点了“开始”
        self.starting = mode == "live"
        try:
            why = self._launch(mode, replace(s), checked, path)
            if why:
                self.log("没开始：" + why)
                if mode == "live":
                    self._set_auto("error", why)
                return
            if mode == "live":
                self._set_auto("on")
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
        if not g or any((g.get("source") or {}).get(f) == "默认" for _, f in gamesettings.USED):
            return None                                       # 没读到也有一份填好默认值的设置，不能据此自动重开
        return {"server": g.get("server"), "keys": g.get("keys")}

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
                if self._keys_of(ex) is None or winapi.window_pid(self.hwnd) is None or not ax.sha256:
                    raise SystemExit("不能确认游戏窗口、键位或轴，无法开启掉耐久重开")
                if ex.size not in ((1920, 1080), (2560, 1440)) or s.ui_percent not in (90, 100):
                    raise SystemExit("掉耐久重开只支持 1080p 或 1440p，界面缩放 90 或 100")

                def allowed():
                    g = self.grant
                    return (self.ex is ex and g is not None and g.waiting_since is None
                            and g.sha == ax.sha256 and not self._not_same(g))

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
        self.restart_event.clear()
        if mode == "live":
            busy = {k for k in ((self._keys_of(ex) or {}).get("keys") or {}).values() if isinstance(k, str)}
            if ex.info.get("delete_bound") or RESTART_KEY in busy | {s.stop_key.lower(), s.pause_key, s.unpause_key, s.skill_key, s.retreat_key}:
                runlog(f"{RESTART_KEY.capitalize()} 是急停键或游戏里用到的键：这一局按 {RESTART_KEY.capitalize()} 不会重开")
            else:
                ex.restart_event = self.restart_event
        runlog({"dry": "离线演练开始（模拟时钟）", "watch": "报轴开始：不发任何输入，重开会自己接上，点“停止”结束",
                "live": "实战开始" + ("（重开自动接上）" if s.again else "")}[mode])
        self.mode, self.status = mode, {}
        if mode == "live":
            from arkautoplay import winapi
            self.menu.show(False)                             # 实战中选单收起、小窗鼠标穿透（用户 2026-12-22）
            ph = self._panel_hwnd()
            if ph and not winapi.set_click_through(ph, True, alpha=self._alpha(), alpha_off=self._alpha()):
                self.log("注意：小窗没能变成鼠标穿透，别让它挡在战场或卡栏上面")
            if not s.again:
                winapi.bring_to_front(self.hwnd)
        self.worker = threading.Thread(target=self._work, name="executor", daemon=True)
        self.aborted = False
        self.worker.start()
        return ""

    def _on_status(self, d):
        self.status = d
        if d.get("warn") and self.mode == "live":             # 执行器自己先暂停了游戏（时钟倒退、跳了）：Auto 变琥珀色
            self._set_auto("warn", d["warn"])

    def _work(self):
        try:
            rep = self.ex.run()
            if rep.get("end") in ("key_restart", "life_restart"):
                rep = self._key_restart(rep)
        except BaseException as e:  # noqa: BLE001              # 什么错都要报给面板，不然它一直以为还在跑
            rep = {"result": f"程序出错：{type(e).__name__}: {e}"}
        self.q.put(("done", rep))

    def _key_restart(self, rep):
        """按 Delete 或掉耐久停下以后（还在执行器线程里）：暂停、点齿轮、点“重新开始”（restart.key_restart）。
        点到了就当这一局没了（battle_over），面板照常等新的一局、从第 1 组打；中途停下就当出错，要人再点 Auto。"""
        from arkautoplay import restart
        from arkautoplay.inputs import Abort
        ex = self.ex
        why = "掉耐久" if rep.get("end") == "life_restart" else "按了 Delete"
        # 从这里起再按 Delete 不算（_restart_armed）：等菜单那 2.5 秒看着没反应，人很容易再按一下，那样会把重开半路作废、菜单留着
        ex.restart_event = None
        self.restart_event.clear()
        g = self.grant
        try:
            restart.key_restart(ex, lambda: g is not None and self.grant is g and self.ex is ex and not self._not_same(g), why)
            rep.update(end="battle_over", result=f"{why}，重开：已点“重新开始”，等新的一局")
        except (Abort, OSError) as e:
            # 暂停确认也会读到时钟倒退、抛 battle_over。这时尚未点完重开，不能拿它续局。
            code = e.code if isinstance(e, Abort) else "input"
            rep.update(end=code if code in ("user", "focus", "input") else "step", result=f"{why}，重开没做完：{e}")
            ex.log(rep["result"])
        rep.setdefault("info", {})["key_restart"] = ex.info.get("key_restart")
        return rep

    def _finished(self, rep, closing=False):
        """后台线程跑完（或关面板时）收尾。closing=True：面板要关了，线程可能还没真正退出，急停信号保持着不清。"""
        from arkautoplay.executor import save_report
        try:
            self.cleanup()
        except Exception:  # noqa: BLE001
            pass
        ph = self._panel_hwnd()
        if ph:
            try:
                from arkautoplay import winapi
                winapi.set_click_through(ph, False, alpha=self._alpha(), alpha_off=self._alpha())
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
        restarting = _restarting(rep)
        self.aborted = rep.get("result") != "完成" and self.mode != "watch" and not closing and not restarting
        if self.aborted:
            self.log("要把这次的日志发回来：点选单“除错”里的“打包日志”，把生成的 zip 发过来就行")
        self.worker = None
        if not closing:
            self._after_round(rep)

    def stop(self):
        self.stop_event.set()
        self.log("停止")
        self._revoke("停了")
        if self.worker is None:
            self._set_auto("off")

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
        self.call_pos = self.win.pos()
        if self.watch is not None:
            self.watch._save("停止报轴")
            self._close_watch()
        if self.beeper is not None:
            self.beeper.stop()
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
