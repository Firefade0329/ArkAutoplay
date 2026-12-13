"""小面板（tkinter，置顶）：时钟读数、下一步、进度、载入轴、开始 / 停止、急停键（默认 P，可改）。

三种模式：
- 报轴（默认）：人自己打，程序读游戏时钟，在游戏上面开一个小窗，提前列出后面几步做什么、还有多久（caller.py、callwin.py）。
  不发任何输入，所以急停键和鼠标甩角这时不管用，点“停止”就行。重开、开关暂停菜单都自己接上。
- 实战：会发键鼠。开始后面板变成鼠标穿透（免得拖卡划过面板被面板截走），这时只能用急停键或鼠标甩到左上角停。
  一局结束（打完、失败、重开、中途停下）以后自动等下一局，开局就从第 1 组打（self.next_live；用户 2026-12-13 要的）。
  按急停、点“停止”、换模式就不等了。等的时候面板和平时一样能点，不发任何输入。
- 离线演练：不连游戏，用模拟时钟把整条轴走一遍，看流程和每步的坐标。
"""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from arkautoplay import axis as AX
from arkautoplay.caller import left_text, time_text
from arkautoplay.paths import DATA, work_dir
from arkautoplay.rounds import RoundWatch

MODES = (("watch", "报轴（只提示，不发输入）"), ("live", "实战（发键鼠）"), ("dry", "离线演练（不连游戏）"))
# “暂停中直接点”（click）不再列：游戏目前不支持，暂停时点不中单位（用户 2026-12-09）。以前选过它的配置会回到默认的触摸注入；
# 哪天游戏支持了，命令行的 --select click 还留着。
SELECT_MODES = (("touch", "触摸注入（默认）"), ("mouse", "键盘+鼠标"))
PACK_RUNS = 3                 # “打包日志”按钮打最近几次运行：出问题后又试过一两次也还在里面
STOP_KEY_SUGGEST = ("P", "O", "L", "K", "J", "H", "M", "N", "B", "T", "R", "U", "I", "F12")
SERVER_CHOICES = (("auto", "自动"), ("cn", "国服/B服"), ("tc", "繁中服"), ("jp", "日服"), ("kr", "韩服"), ("en", "国际服"))
MENU_MODES = (("warn", "只记日志（默认）"), ("stop", "觉得不对就停"), ("off", "不截图"))   # 和命令行 --menu-check 一一对应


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
        self.status = {}
        self.hotkey = None
        self.axis = None
        self.panel_hwnd = None
        self.mode = ""                                        # 正在跑（或上一次跑）的是哪种模式
        self.next_live = False                                # 实战结束了，在等下一局
        self.rounds = RoundWatch()                            # 一直看着时钟，认新的一局
        self.callwin = None
        self.call_pos = cfg.get("call_pos")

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
        self.v_fast = tk.BooleanVar(value=cfg.get("fast_drag", False))
        self.v_from = tk.StringVar(value="1")
        self.v_beep = tk.BooleanVar(value=cfg.get("beep", True))
        sel = cfg.get("select")
        self.v_select = tk.StringVar(value=sel if sel in [t for _, t in SELECT_MODES] else SELECT_MODES[0][1])
        self.stop_key = str(cfg.get("stop_key") or "p").strip().lower()
        self.v_stop = tk.StringVar(value=self.stop_key.upper())
        srv = cfg.get("server")
        self.v_server = tk.StringVar(value=next((t for k, t in SERVER_CHOICES if k == srv), SERVER_CHOICES[0][1]))
        mc = cfg.get("menu_check")
        self.v_menu_check = tk.StringVar(value=next((t for k, t in MENU_MODES if k == mc), MENU_MODES[0][1]))
        self.v_hot = tk.StringVar(value="")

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
        ttk.Checkbutton(r, text="报轴提示音", variable=self.v_beep).pack(side="left", padx=(6, 0))

        r = ttk.Frame(f)
        r.grid(row=5, column=0, columnspan=4, sticky="w", pady=2)
        ttk.Label(r, text="界面缩放").pack(side="left")
        ttk.Combobox(r, textvariable=self.v_ui, values=("90", "100"), width=4).pack(side="left", padx=(2, 8))
        ttk.Label(r, text="偏移(帧)").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_offset, from_=-30, to=30, width=4).pack(side="left", padx=(2, 8))
        ttk.Label(r, text="提前(帧)").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_lead, from_=2, to=60, width=4).pack(side="left", padx=(2, 2))
        ttk.Checkbutton(r, text="自动调", variable=self.v_auto_lead).pack(side="left", padx=(0, 8))
        ttk.Label(r, text="从第几组").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_from, from_=1, to=9999, width=5).pack(side="left", padx=(2, 8))
        ttk.Checkbutton(r, text="拖卡时自动标定侧视", variable=self.v_auto_side).pack(side="left")
        ttk.Checkbutton(r, text="存排查截图", variable=self.v_shots).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(r, text="快速拖卡", variable=self.v_fast).pack(side="left", padx=(8, 0))

        r = ttk.Frame(f)
        r.grid(row=9, column=0, columnspan=4, sticky="w", pady=2)
        ttk.Label(r, text="技能 / 撤退前选中单位：").pack(side="left")
        ttk.Combobox(r, textvariable=self.v_select, values=[t for _, t in SELECT_MODES], width=16, state="readonly").pack(side="left")
        ttk.Label(r, text="  急停键：").pack(side="left")
        cb = ttk.Combobox(r, textvariable=self.v_stop, values=STOP_KEY_SUGGEST, width=5)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda _e: self.apply_stop_key())
        cb.bind("<FocusOut>", lambda _e: self.apply_stop_key())
        cb.bind("<Return>", lambda _e: self.apply_stop_key())
        ttk.Checkbutton(r, text="简易模式（照轴执行，每步要写卡位）", variable=self.v_simple).pack(side="left", padx=(10, 0))

        r = ttk.Frame(f)
        r.grid(row=10, column=0, columnspan=4, sticky="w", pady=2)
        ttk.Label(r, text="区服（读游戏按键用）：").pack(side="left")
        ttk.Combobox(r, textvariable=self.v_server, values=[t for _, t in SERVER_CHOICES], width=9, state="readonly").pack(side="left")
        ttk.Label(r, text="  单位菜单截图核对：").pack(side="left")
        ttk.Combobox(r, textvariable=self.v_menu_check, values=[t for _, t in MENU_MODES], width=14, state="readonly").pack(side="left")

        r = ttk.Frame(f)
        r.grid(row=6, column=0, columnspan=4, sticky="we", pady=(4, 4))
        self.b_start = ttk.Button(r, text="开始", command=self.start)
        self.b_start.pack(side="left")
        ttk.Button(r, text="停止", command=self.stop).pack(side="left", padx=4)
        ttk.Button(r, text="连接游戏", command=self.connect).pack(side="left", padx=4)
        ttk.Button(r, text="截图", command=self.shot).pack(side="left", padx=4)
        ttk.Button(r, text="标定侧视", command=self.calib).pack(side="left", padx=4)
        ttk.Button(r, text="格子图", command=self.grid_map).pack(side="left", padx=4)
        ttk.Button(r, text="打包日志", command=self.pack_logs).pack(side="left", padx=4)
        ttk.Label(f, textvariable=self.v_hot, foreground="#a33").grid(row=7, column=0, columnspan=4, sticky="w")

        self.logbox = ScrolledText(f, height=12, width=64, font=("Consolas", 9))
        self.logbox.grid(row=8, column=0, columnspan=4, sticky="nsew")
        f.rowconfigure(8, weight=1)
        f.columnconfigure(0, weight=1)

        root.protocol("WM_DELETE_WINDOW", self.close)
        self._start_hotkey()
        self.log(f"界面缩放填游戏“设置→界面缩放”里的数（PC 默认 90）。先用“报轴”对时，再用“实战”。说明见 README（一页）和 docs 文件夹。")
        root.after(300, self.connect)
        root.after(50, self.poll)

    # —— 杂项 ——
    def _load_cfg(self):
        try:
            return json.loads(self.cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_cfg(self):
        d = {"axis": self.v_axis.get(), "ui": self._num(self.v_ui, 90), "offset": self._num(self.v_offset, 0),
             "lead_frames": self._num(self.v_lead, 3), "auto_lead": bool(self.v_auto_lead.get()), "auto_side": bool(self.v_auto_side.get()), "select": self.v_select.get(),
             "save_shots": bool(self.v_shots.get()), "fast_drag": bool(self.v_fast.get()), "simple": bool(self.v_simple.get()),
             "stop_key": self.stop_key, "server": self._server(), "menu_check": self._menu_mode(),
             "beep": bool(self.v_beep.get()), "call_pos": self.call_pos}
        try:
            self.cfg_path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _menu_mode(self):
        return next((k for k, t in MENU_MODES if t == self.v_menu_check.get()), "warn")

    def _server(self):
        return next((k for k, t in SERVER_CHOICES if t == self.v_server.get()), "auto")

    @staticmethod
    def _num(var, default):
        try:
            return int(float(var.get()))
        except ValueError:
            return default

    def log(self, s):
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
        """急停什么时候管用：实战、离线演练在跑，或者在等下一局。报轴不发输入，不管（人自己打的时候鼠标会到处跑）。"""
        return (self.worker is not None and self.mode != "watch") or self.next_live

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

    def poll(self):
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
        except queue.Empty:
            pass
        ck = self.ex.clock if (self.ex is not None and self.worker is not None) else self.clock
        if ck is not None:
            r = ck.latest()
            if self.clock is not None:
                self._watch_rounds(self.clock.latest())
            if r.frame is not None:
                st = "暂停" if r.paused else ("运行" if r.paused is False else "")
                self.v_clock.set(f"第 {r.frame} 帧  {AX.fmt_time(r.frame)}  {st}  [{r.source}]")
            else:
                self.v_clock.set(f"时钟：{'不在战斗' if not r.in_battle else '读不到'}  [{r.source}] {r.note[:40]}")
            self._show_next(r.frame)
        if self.stop_event.is_set() and self.worker is None:
            self._stop_waiting("停了")
            self.stop_event.clear()
        self.root.after(50, self.poll)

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
            self.v_prog.set(f"进度 {s.get('idx', 0) + 1}/{s.get('total', 0)} 组" + (f"   步进间隔 {s['gap']} 毫秒" if "gap" in s else ""))

    # —— 实战：一局结束后等下一局 ——
    def _watch_rounds(self, r):
        """每次刷新都喂时钟读数；等下一局时认到新的一局就自动开始（认法和依据见 rounds.py）。"""
        new = self.rounds.feed(r)
        if not self.next_live:
            return
        if self.v_mode.get() != "live":
            self._stop_waiting("换了模式")
        elif new and self.worker is None and not self.stop_event.is_set():
            self.log("新的一局开始了，自动从第 1 组打")
            self.start(again=True)
            self.next_live = False                            # 启动完才清：启动的那一会儿急停也要管用（_armed）

    def _wait_next(self, rep):
        """实战这一局结束了：能接着等下一局就等。急停、点了停止、系统拒绝输入、键没松开、程序出错的，不等。"""
        result = str(rep.get("result") or "")
        if (self.mode != "live" or self.stop_event.is_set() or (rep.get("info") or {}).get("stuck_inputs")
                or not result.startswith(("完成", "停止", "出错停下（"))):
            return
        self.next_live = True
        self.v_next.set(f"在等下一局：重开以后自动从第 1 组打。不想打了按 {self.stop_key.upper()} 或点“停止”")
        self.log(f"在等下一局：开局就自动从第 1 组打，轴文件改了也会重新读。不想打了按 {self.stop_key.upper()} 或点“停止”")

    def _stop_waiting(self, why):
        if self.next_live:
            self.next_live = False
            self.v_next.set("下一步：—")
            self.log(f"{why}，不再自动接下一局。要打就再点“开始”")

    # —— 轴 ——
    def pick_axis(self):
        from arkautoplay.paths import FROZEN
        start_dir = Path(sys.executable).resolve().parent / "examples" if FROZEN else DATA / "examples"
        cur = self.v_axis.get().strip()
        if cur and Path(cur).parent.is_dir():
            start_dir = Path(cur).parent
        p = filedialog.askopenfilename(title="选轴文件", initialdir=str(start_dir),
                                       filetypes=(("轴", "*.txt *.csv *.tsv *.json"), ("全部", "*.*")))
        if p:
            self.v_axis.set(p)
            self.check_axis()

    def check_axis(self):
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
        errs, warns = check_axis(ax, stage, names, simple=bool(self.v_simple.get()))
        self.log(f"轴 {Path(p).name}：{len(ax.steps)} 步 / {len(ax.groups())} 组，卡栏 {' '.join(names.display(c) for c in ax.bar)}")
        for w in warns[:20]:
            self.log("提示：" + w)
        if len(warns) > 20:
            self.log(f"……还有 {len(warns) - 20} 条提示（命令行 check 能看全）")
        for e in errs:
            self.log("问题：" + e)
        if not errs and ax.groups():
            f, steps = ax.groups()[0]
            self.v_next.set(f"下一步：第 {f} 帧 " + "；".join(s.text(names) for s in steps))
        self.axis = ax if not errs else None
        return self.axis

    # —— 运行 ——
    def _refuse(self, msg, again):
        """开始不了。自动接上时不弹框（人在打游戏，弹框会抢走键盘），写进日志。"""
        if again:
            self.log("没能自动接上：" + msg)
        else:
            messagebox.showwarning("ArkAutoplay", msg)

    def start(self, again=False):
        """again：面板认到新的一局自动开始的（_watch_rounds）：不问、不切窗口、从第 1 组开始。"""
        if self.worker is not None:
            self.log("已经在跑了")
            return
        if not again:
            self.next_live = False
        checked = self.check_axis()                           # 这一下读到、检查过的轴就是要跑的那份：下面不再重读文件
        if checked is None:
            self._refuse("轴没载入或有问题，看日志", again)
            return
        if not self.apply_stop_key():
            self._refuse("急停键不能用，看日志", again)
            return
        mode = self.v_mode.get()
        if mode != "dry":
            self.connect()                               # 每次都核对：游戏重开、时钟坏了会重新连（审计 F10）
            if self.hwnd is None or self.clock is None:
                self._refuse("没找到游戏窗口", again)
                return
        if mode == "live" and (self.hotkey is None or not self.hotkey.thread.is_alive()):
            self._refuse("急停看门没在运行（看面板上的红字），不能用实战：实战开始后面板点不动，"
                         "没有急停就停不下来。重开面板再试", again)
            return
        if mode == "live" and not again:
            if not messagebox.askyesno("ArkAutoplay 实战", "要开始对游戏发键鼠了。\n\n"
                                       f"· 开始后面板鼠标穿透（点不动），停止只能按 {self.stop_key.upper()}，或把鼠标甩到屏幕左上角；\n"
                                       "· 游戏会被切到前台，别再点别的窗口（游戏不在前台就会自动停）；\n"
                                       "· 可以在编队界面或战斗开始前点开始，它会等战斗开始；\n"
                                       f"· 这一局结束以后会自动等下一局，重开就从第 1 组打。不想再打了按 {self.stop_key.upper()} 或点“停止”"
                                       "（去打别的关之前一定要停）。\n\n继续？"):
                return
        if again:
            self.v_from.set("1")
        from arkautoplay.cli import build_run
        from arkautoplay.executor import Settings
        s = Settings(ui_percent=self._num(self.v_ui, 90), lead=self._num(self.v_lead, 3), frame_offset=self._num(self.v_offset, 0),
                     auto_lead=bool(self.v_auto_lead.get()),
                     auto_side=bool(self.v_auto_side.get()), start_group=max(0, self._num(self.v_from, 1) - 1),
                     save_shots=bool(self.v_shots.get()), fast_drag=bool(self.v_fast.get()),
                     select_mode=next((k for k, t in SELECT_MODES if t == self.v_select.get()), "touch"),
                     stop_key=self.stop_key, server=self._server(),
                     menu_check=self._menu_mode(), again=again, beep=bool(self.v_beep.get()))
        if self.v_simple.get():                               # 简易模式：提前量不自动调、不截图核对、超帧照做（executor.simple_mode）
            from arkautoplay.executor import simple_mode
            simple_mode(s)
        self._save_cfg()
        if not again:                                         # 自动接上时不清：这时按下的急停要算数，跑起来第一件事就是停
            self.stop_event.clear()
        logs = work_dir("logs")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.logfile = (logs / f"run-{stamp}-{mode}.txt").open("w", encoding="utf-8")
        self.report_path = logs / f"run-{stamp}-{mode}.json"

        def runlog(msg):
            self.log(msg)
            try:
                self.logfile.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
                self.logfile.flush()
            except (OSError, ValueError):
                pass

        from arkautoplay import build_label
        runlog(f"ArkAutoplay {build_label()}")                # 每次运行的日志开头都写是哪一版（命令行那边也写）
        try:
            self.ex, self.cleanup = build_run(self.v_axis.get().strip(), mode, s, runlog, self._on_status, self.stop_event,
                                              clock=self.clock if mode != "dry" else None, hwnd=self.hwnd,
                                              report_path=self.report_path, axis=checked)
        except (SystemExit, Exception) as e:  # noqa: BLE001
            runlog(f"开始不了：{e}")                           # 也写进日志文件：打包发回来时能看到为什么没开跑
            self.logfile.close()
            return
        runlog({"dry": "离线演练开始（模拟时钟）", "watch": "报轴开始：不发任何输入，重开会自己接上，点“停止”结束",
                "live": "实战开始"}[mode])
        self.mode, self.status = mode, {}
        if mode == "watch":
            self._open_callwin()
        if mode == "live":
            from arkautoplay import winapi
            ph = self._panel_hwnd()
            if ph:
                winapi.set_click_through(ph, True)
            if not again:
                winapi.bring_to_front(self.hwnd)
        self.b_start.state(["disabled"])
        self.worker = threading.Thread(target=self._work, name="executor", daemon=True)
        self.worker.start()

    def _open_callwin(self):
        from arkautoplay import winapi
        from arkautoplay.callwin import CallWindow
        try:
            rect = winapi.client_rect(self.hwnd)
        except OSError:
            rect = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.callwin = CallWindow(self.root, [x for _, texts in self.ex.groups for x in texts], rect, self.call_pos)
        self.log("报轴小窗开了：不在战斗时可以用鼠标拖到顺眼的地方（会记住），战斗里鼠标能穿过去")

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
        except Exception as e:  # noqa: BLE001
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
        if rep.get("result") != "完成" and self.mode != "watch" and not closing:
            self.log("要把这次的日志发回来：点上面的“打包日志”，把生成的 zip 发过来就行")
        self.worker = None
        self.b_start.state(["!disabled"])
        if not closing:
            self._wait_next(rep)
            self.stop_event.clear()

    def stop(self):
        self.stop_event.set()
        self.log("停止")

    # —— 工具按钮 ——
    def pack_logs(self):
        """一键打包日志（用户 2026-12-09：没有电脑基础的队友不用敲命令）。和命令行 pack-logs --count 3 一样：
        最近 PACK_RUNS 次运行的日志、截图、轴打成一个 zip（本机路径照样换掉），打完在资源管理器里指给人看。"""
        from tkinter import simpledialog
        from arkautoplay import feedback
        if self.worker is not None:
            self.log("正在跑，等这次结束（或者先停止）再打包")
            return None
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
