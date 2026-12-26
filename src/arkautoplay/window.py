"""小窗（用户 2026-12-22 改版）：程序一开就只有这一块，没有边框、一直在最上面。panel.Panel 管逻辑，这里只管画。

从上往下：
- 状态行：只在出状况时出现（Warning / 红底 Auto / Error），平时不占位置；
- 时间行：圆点（读数可信度，颜色照费用尺的徽章）、“00 s 12”、运行状态图标（暂停 / 1X / 2X / 认不出倍速 / 子弹时间）、
  Auto 按钮、“⋯”（往右展开选单）；
- 列表表头：折叠箭头、轴文件名、更新轴表、选择其他轴表、组数“1/90”；
- 列表：没载入轴是“载入轴表”按钮，载入失败列问题，载入了照现在的帧列步骤（行为、对象、位置分层上色）。
选单是另一块无边框窗口，贴在小窗右边，分几区，每区可以收起，收起时标题右边写这一区现在的设置。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

BG = "#10151c"                  # 和以前报轴小窗一样的底色、透明度（用户 2026-12-22 喜欢那个半透明）
HEAD_BG = "#161d26"
NOW_BG = "#1b2430"
BORDER = "#2a3340"
WHITE = "#eef6fb"
GREY = "#94a3b8"
DIM = "#7d8794"
PAST = "#4b5563"
CYAN = "#36c5f0"
AMBER = "#ffb020"
RED = "#ff3b30"
RED_TEXT = "#ff6b5e"
PAUSE_ACT = "#c9d2dc"
FAMILY = "Microsoft YaHei UI"
ALPHA = 0.85
UP_TIME = "#ffd166"                                         # 接下来那一组的剩余时间（用户 2026-12-22 要醒目）
ACT_COLORS = {"deploy": CYAN, "skill": AMBER, "retreat": RED_TEXT, "pause": PAUSE_ACT, "take": DIM, "": WHITE}
# 圆点：读数来源 → 颜色（费用尺悬浮窗徽章框的颜色；不稳 flaky 优先标红）
DOT_COLORS = {"orange_seal": CYAN, "cost_bar": CYAN, "orange_frozen": AMBER, "cost_covered": AMBER,
              "costbar_fallback": AMBER, "fake": CYAN}
# Auto 按钮：状态 → (字, 字色, 底色, 框色)。字固定写 Auto，只换颜色（用户 2026-12-22）；红底的两种靠状态行分：
# red 会等下一局，error 不打了
AUTO_LOOK = {"off": ("Auto", GREY, BG, "#4a5563"), "on": ("Auto", BG, CYAN, CYAN), "warn": ("Auto", BG, AMBER, AMBER),
             "red": ("Auto", "#ffffff", RED, RED), "error": ("Auto", "#ffffff", RED, RED)}
MSG_COLORS = {"warn": AMBER, "red": RED_TEXT, "error": RED_TEXT, "info": GREY, "pause": PAUSE_ACT}
MSG_MAX = 16                    # 状态行原因最多几个字，多了截掉加“…”（Warning 固定的开头不算）
WARN_HEAD = "（可以主动继续游戏，将继续代理）"     # 用户 2026-12-22


def icon_font(root):
    """Windows 自带的图标字体（Segoe Fluent Icons / Segoe MDL2 Assets）；都没有给 None，用普通字符代替。"""
    try:
        have = set(tkfont.families(root))
    except tk.TclError:
        return None
    return next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in have), None)


GLYPHS = {"reload": ("\ue72c", "↻"), "folder": ("\ue838", "…"), "zero": ("\ue917", "0"), "undo": ("\ue7a7", "↶"),
          "down": ("\ue70d", "v"), "right": ("\ue76c", ">"), "close": ("\ue711", "×")}


def screen_px(root):
    """字号的底数：1080p 的屏幕 15，1440p 20，4K 30（和以前报轴小窗照游戏画面定字号的比例一样）。"""
    return max(14, round(root.winfo_screenheight() / 72))


def glyph(icons, kind):
    """图标字体里的字；没有图标字体时用后备字。"""
    return GLYPHS[kind][0 if icons else 1]


def cut(text, n=MSG_MAX):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n] + "…"


def message_text(kind, text):
    """状态行的字：Warning 第二行固定一句“可以主动继续游戏”，原因截到 MSG_MAX 个字；info（Auto 开着时怎么停）不截。"""
    if kind == "info":
        return text
    if kind == "pause":                                       # 轴里暂停写的备注：不截，长了折行；第二行同 Warning
        return " ".join(str(text).split()) + "\n" + WARN_HEAD
    return cut(text) + ("\n" + WARN_HEAD if kind == "warn" else "")      # 固定放第二行（用户 2026-12-22）


class Tip:
    """鼠标停在控件上 0.4 秒显示一行说明。text 可以是函数（每次显示时取）。"""

    def __init__(self, widget, text):
        self.w, self.text, self.tip, self.job = widget, text, None, None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")

    def _enter(self, _e):
        self.job = self.w.after(400, self._show)

    def _show(self):
        text = self.text() if callable(self.text) else self.text
        if not text:
            return
        self.tip = t = tk.Toplevel(self.w)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        tk.Label(t, text=text, bg="#202a35", fg=WHITE, font=(FAMILY, 9), padx=6, pady=3, wraplength=420, justify="left").pack()
        t.geometry(f"+{self.w.winfo_rootx()}+{self.w.winfo_rooty() + self.w.winfo_height() + 4}")

    def _leave(self, _e):
        if self.job is not None:
            self.w.after_cancel(self.job)
            self.job = None
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


def draw_state(cv, kind, size, color=WHITE):
    """运行状态图标：pause 两条直杠；x1 一个实心三角；x2 两个相连实心三角（照游戏倍速键）；
    run 认不出倍速，偏灰的实心三角；bullet 子弹时间（侧视、时钟在走）：空心三角，左边三条渐短的灰线；"" 不画。"""
    cv.delete("all")
    s = size
    if kind == "pause":
        w = s * 0.18
        cv.create_rectangle(s * 0.25, s * 0.18, s * 0.25 + w, s * 0.82, fill=color, outline="")
        cv.create_rectangle(s * 0.57, s * 0.18, s * 0.57 + w, s * 0.82, fill=color, outline="")
    elif kind in ("x1", "run"):
        cv.create_polygon(s * 0.28, s * 0.18, s * 0.82, s * 0.5, s * 0.28, s * 0.82, fill=color if kind == "x1" else DIM, outline="")
    elif kind == "x2":
        cv.create_polygon(s * 0.1, s * 0.22, s * 0.5, s * 0.5, s * 0.1, s * 0.78, fill=color, outline="")
        cv.create_polygon(s * 0.48, s * 0.22, s * 0.9, s * 0.5, s * 0.48, s * 0.78, fill=color, outline="")
    elif kind == "bullet":
        cv.create_polygon(s * 0.42, s * 0.2, s * 0.9, s * 0.5, s * 0.42, s * 0.8, fill="", outline=color, width=max(1, s / 12))
        for i, y in enumerate((0.34, 0.5, 0.66)):
            x0 = s * (0.06 + 0.08 * abs(i - 1))
            cv.create_line(x0, s * y, s * 0.34, s * y, fill=DIM, width=max(1, s / 14))


def draw_badge(cv, kind, size):
    """状态行开头的小图标：warn 三角叹号；red 圆形叹号；error 圆形叉；info 不画。"""
    cv.delete("all")
    if kind == "info":
        return
    s, c = size, MSG_COLORS.get(kind, GREY)
    if kind == "pause":                                       # 两条竖杠
        cv.create_rectangle(s * 0.26, s * 0.2, s * 0.42, s * 0.8, fill=c, outline="")
        cv.create_rectangle(s * 0.58, s * 0.2, s * 0.74, s * 0.8, fill=c, outline="")
        return
    if kind == "warn":
        cv.create_polygon(s * 0.5, s * 0.08, s * 0.95, s * 0.9, s * 0.05, s * 0.9, fill="", outline=c, width=1.2)
    else:
        cv.create_oval(s * 0.08, s * 0.08, s * 0.92, s * 0.92, outline=c, width=1.2)
    if kind == "error":
        cv.create_line(s * 0.34, s * 0.34, s * 0.66, s * 0.66, fill=c, width=1.4)
        cv.create_line(s * 0.66, s * 0.34, s * 0.34, s * 0.66, fill=c, width=1.4)
    else:
        top = 0.36 if kind == "warn" else 0.26
        cv.create_line(s * 0.5, s * top, s * 0.5, s * 0.62, fill=c, width=1.4)
        cv.create_line(s * 0.5, s * 0.7, s * 0.5, s * 0.76, fill=c, width=1.4)


def put(widget, **kw):
    """只改变了的那几样：小窗每 0.05 秒刷一次，没变的也照改一遍的话，实战时要多占一成多的核（和执行线程抢）。
    同一样东西只能都走这里改，不然记着的和实际的对不上。"""
    old = widget.__dict__.setdefault("_put", {})
    new = {k: v for k, v in kw.items() if old.get(k) != v}
    if new:
        widget.configure(**new)
        old.update(new)


def link(widget, cmd, fg=None, hover=WHITE):
    """把一个 Label 当按钮用：点了执行 cmd，鼠标移上去变色。"""
    base = fg or widget.cget("fg")
    widget.configure(cursor="hand2")
    widget.bind("<Button-1>", lambda _e: cmd())
    widget.bind("<Enter>", lambda _e: widget.configure(fg=hover), add="+")
    widget.bind("<Leave>", lambda _e: widget.configure(fg=base), add="+")
    return widget


class MiniWindow:
    """小窗本体，画在 root 上（root 就是这块小窗）。cb：panel 给的回调 auto / menu / pick / reload / toggle_list。"""

    def __init__(self, root, cb, px=15, rows=7):
        self.root, self.cb, self.px = root, cb, px            # px：字号的底数，screen_px 照屏幕高度给
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", ALPHA)
        except tk.TclError:
            pass
        root.configure(bg=BORDER)
        self.icons = icon_font(root)
        self.text_w = px * 12                                 # 列表文字那一格多宽，set_rows 量
        self.f_time = tkfont.Font(root, family=FAMILY, size=-round(px * 1.5), weight="bold")
        self.f_unit = tkfont.Font(root, family=FAMILY, size=-round(px * 0.85))
        self.f_row = tkfont.Font(root, family=FAMILY, size=-round(px * 0.9))
        self.f_act = tkfont.Font(root, family=FAMILY, size=-round(px * 0.95), weight="bold")
        self.f_small = tkfont.Font(root, family=FAMILY, size=-round(px * 0.78))
        self.f_up = tkfont.Font(root, family=FAMILY, size=-round(px * 0.9), weight="bold")
        self.f_btn = tkfont.Font(root, family=FAMILY, size=-round(px * 0.8), weight="bold")
        self.f_msg = tkfont.Font(root, family=FAMILY, size=-max(11, round(px * 0.75)))
        self.f_icon = tkfont.Font(root, family=self.icons, size=-round(px * 0.95)) if self.icons else self.f_row
        self.box = box = tk.Frame(root, bg=BG)
        box.pack(fill="both", expand=True, padx=1, pady=1)

        # 状态行（平时不占位置）
        self.msg = tk.Frame(box, bg=BG)
        bs = round(px * 0.85)
        self.msg_icon = tk.Canvas(self.msg, width=bs, height=bs, bg=BG, highlightthickness=0)
        self.msg_icon.pack(side="left", padx=(10, 4), anchor="n", pady=(3, 0))
        self.msg_text = tk.Label(self.msg, bg=BG, font=self.f_msg, anchor="w")
        self.msg_text.pack(side="left", fill="x")
        self.msg_kind = None

        # 时间行
        self.trow = tr = tk.Frame(box, bg=BG)
        tr.pack(fill="x", padx=12, pady=(8, 8))
        ds = round(px * 0.65)
        self.dot = tk.Canvas(tr, width=ds, height=ds, bg=BG, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 8))
        self._dot = self.dot.create_oval(1, 1, ds - 1, ds - 1, fill=GREY, outline="")
        self._dot_fill = GREY
        self.sec = tk.Label(tr, text="--", bg=BG, fg=WHITE, font=self.f_time)
        self.unit = tk.Label(tr, text="s", bg=BG, fg=GREY, font=self.f_unit)
        self.frm = tk.Label(tr, text="--", bg=BG, fg=CYAN, font=self.f_time)
        self.sec.pack(side="left")
        self.unit.pack(side="left", padx=4, pady=(round(px * 0.5), 0))
        self.frm.pack(side="left")
        f_x = tkfont.Font(root, family=self.icons, size=-round(px * 0.62)) if self.icons else self.f_small
        self.b_close = link(tk.Label(tr, text=glyph(self.icons, "close"), bg=BG, fg=DIM, font=f_x, padx=2),
                          lambda: cb["close"](), hover=RED_TEXT)
        self.b_close.pack(side="right", padx=(8, 0))
        Tip(self.b_close, "关闭程序")
        self.more = link(tk.Label(tr, text="⋯", bg=BG, fg=GREY, font=self.f_row, padx=2), lambda: cb["menu"]())
        self.more.pack(side="right")
        self.auto = tk.Label(tr, text="Auto", font=self.f_btn, padx=9, pady=0, cursor="hand2", highlightthickness=1, bd=0)
        self.auto.pack(side="right", padx=(10, 8))
        self.auto.bind("<Button-1>", lambda _e: cb["auto"]())
        self.auto_tip = Tip(self.auto, lambda: cb["auto_tip"]())
        self.ss = round(px * 1.25)
        self.state = tk.Canvas(tr, width=self.ss, height=self.ss, bg=BG, highlightthickness=0)
        self.state.pack(side="right")
        self._state = None
        self._auto = None

        # 列表表头
        self.head = hd = tk.Frame(box, bg=HEAD_BG)
        hd.pack(fill="x")
        self.f_chev = tkfont.Font(root, family=self.icons, size=-round(px * 0.68)) if self.icons else self.f_small
        self.chev = link(tk.Label(hd, text=glyph(self.icons, "down"), bg=HEAD_BG, fg=GREY, font=self.f_chev, padx=10),
                         lambda: cb["toggle_list"]())
        self.chev.pack(side="left")
        self.name = tk.Label(hd, text="未载入轴表", bg=HEAD_BG, fg=WHITE, font=self.f_small, anchor="w")
        self.name.pack(side="left", fill="x", expand=True, pady=4)
        self.count = tk.Label(hd, text="", bg=HEAD_BG, fg=GREY, font=self.f_small, padx=10)
        self.count.pack(side="right")
        self.b_pick = self._icon_button(hd, "folder", "选择其他轴表", lambda: cb["pick"]())
        self.b_reload = self._icon_button(hd, "reload", "更新轴表（重新读同一份文件）", lambda: cb["reload"]())
        self.b_pick.pack(side="right", padx=(2, 0))
        self.b_reload.pack(side="right", padx=(2, 2))

        # 列表
        self.body = tk.Frame(box, bg=BG)
        self.body.pack(fill="both", expand=True, pady=(4, 8))
        self.head = hd
        self.keep = tk.Frame(box, bg=BG, height=1)           # 收起时撑住宽度，免得小窗一下变窄
        self.load_btn = tk.Label(self.body, text="载入轴表", bg=HEAD_BG, fg=CYAN, font=self.f_row, padx=14, pady=4, cursor="hand2",
                                 highlightthickness=1, highlightbackground=BORDER)
        self.load_btn.bind("<Button-1>", lambda _e: cb["pick"]())
        self.problems = tk.Label(self.body, bg=BG, fg=RED_TEXT, font=self.f_small, justify="left", anchor="w")
        self.rows_box = tk.Frame(self.body, bg=BG)
        self.row_widgets = []
        self.n_rows = 0
        self._shown = None                                    # 上一次画的是什么（show）
        self.set_rows(rows, [])
        self.body_kind = None
        self.collapsed = False

        self._at = None
        for w in (box, tr, self.sec, self.unit, self.frm, self.dot, hd, self.name, self.msg, self.msg_text, self.body):
            self.draggable(w)
        self.on_moved = None

    # —— 小零件 ——
    def _icon_button(self, parent, kind, tip, cmd):
        b = link(tk.Label(parent, text=glyph(self.icons, kind), bg=parent.cget("bg"), fg=GREY, font=self.f_icon, padx=3), cmd)
        Tip(b, tip)
        return b

    def draggable(self, w):
        w.bind("<Button-1>", self._grab, add="+")
        w.bind("<B1-Motion>", self._drag, add="+")
        w.bind("<ButtonRelease-1>", self._drop, add="+")

    def _grab(self, e):
        self._at = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _drag(self, e):
        if self._at is not None:
            self.root.geometry(f"+{e.x_root - self._at[0]}+{e.y_root - self._at[1]}")
            if self.on_moved:
                self.on_moved()

    def _drop(self, _e):
        self._at = None

    def pos(self):
        return [self.root.winfo_x(), self.root.winfo_y()]

    def put(self, pos):
        """放到上次的位置，夹回屏幕里（换过分辨率、拔过副屏）：小窗没有任务栏图标，跑到屏幕外就再也找不到了。"""
        r = self.root
        r.update_idletasks()
        x0, y0 = r.winfo_vrootx(), r.winfo_vrooty()
        x = min(max(int(pos[0]), x0), max(x0, x0 + r.winfo_vrootwidth() - r.winfo_reqwidth()))
        y = min(max(int(pos[1]), y0), max(y0, y0 + r.winfo_vrootheight() - r.winfo_reqheight()))
        r.geometry(f"+{x}+{y}")

    # —— 画 ——
    def set_rows(self, n, samples):
        """列表定几行、多宽（量最宽的一句：跑的时候窗口不会一跳一跳）。"""
        for cells in self.row_widgets:
            for w in cells:
                w.destroy()
        self.row_widgets, self.n_rows, self._shown = [], n, None
        cap = self.f_act.measure("开技能") + self.f_row.measure(" 凯尔希·思衡托 ") + self.f_small.measure("E3 右 右数第10张")
        width = min(cap, max([self.f_act.measure("开技能") + self.f_row.measure(" 可露希尔 ") + self.f_small.measure("E3 右")]
                             + [self.f_act.measure(a) + self.f_row.measure(f" {b} ") + self.f_small.measure(c) for a, b, c in samples]))
        self.text_w = width                                   # 备注长了在这一格里折行，不把小窗撑宽（用户 2026-12-22）
        self.rows_box.columnconfigure(0, minsize=self.f_row.measure("888:88") + 18)
        self.rows_box.columnconfigure(1, minsize=self.f_row.measure("+88:88") + 12)
        self.rows_box.columnconfigure(2, minsize=width + 14)
        for i in range(n):
            line = tk.Frame(self.rows_box, bg=BG)
            line.grid(row=i, column=0, columnspan=3, sticky="nsew")
            at = tk.Label(self.rows_box, bg=BG, font=self.f_row, anchor="e")
            left = tk.Label(self.rows_box, bg=BG, font=self.f_row, anchor="e")
            txt = tk.Frame(self.rows_box, bg=BG)
            top = tk.Frame(txt, bg=BG)
            top.pack(side="top", anchor="w")
            act = tk.Label(top, bg=BG, font=self.f_act)
            who = tk.Label(top, bg=BG, font=self.f_row)
            where = tk.Label(top, bg=BG, font=self.f_small)
            for w in (act, who, where):
                w.pack(side="left", padx=(0, 4))
            memo = tk.Label(txt, bg=BG, fg=DIM, font=self.f_small, anchor="w", justify="left")   # 快到时的备注（第二行）
            at.grid(row=i, column=0, sticky="e", padx=(12, 4), pady=1)
            left.grid(row=i, column=1, sticky="e", padx=(4, 4), pady=1)
            txt.grid(row=i, column=2, sticky="w", padx=(8, 10), pady=1)
            for w in (line, at, left, txt, top, act, who, where, memo):
                self.draggable(w)
            self.row_widgets.append((line, at, left, txt, act, who, where, top, memo))

    def show(self, v):
        """v：panel 算好的这一刻该显示什么（键见 Panel._view）。和上一次一模一样（游戏停着、没在打）就不画。"""
        now = (v, self.trow.winfo_width(), self.root.winfo_width())      # 宽度也算：刚摆好的时候折行的位置会变
        if now == self._shown:
            return
        self._shown = now
        self._message(v.get("msg"))
        if v.get("dot", GREY) != self._dot_fill:
            self._dot_fill = v.get("dot", GREY)
            self.dot.itemconfigure(self._dot, fill=self._dot_fill)
        put(self.sec, text=v.get("sec", "--"))
        put(self.frm, text=v.get("fr", "--"))
        if v.get("icon") != self._state:
            self._state = v.get("icon")
            draw_state(self.state, self._state or "", self.ss)
        look = AUTO_LOOK[v.get("auto", "off")]
        if look != self._auto:
            self._auto = look
            text, fg, bg, border = look
            self.auto.configure(text=text, fg=fg, bg=bg, highlightbackground=border, highlightcolor=border)
        put(self.name, text=v.get("name") or "未载入轴表")
        put(self.count, text=v.get("count", ""))
        put(self.chev, text=glyph(self.icons, "right" if v.get("collapsed") else "down"))
        self.b_reload.configure(fg=GREY if v.get("path") else PAST)      # 鼠标移上去、移开也改它的颜色，不能走 put
        self._body(v)

    def _message(self, m):
        kind, text = m or (None, "")
        if not kind:
            if self.msg_kind is not None:
                self.msg.pack_forget()
                self.msg_kind = None
            return
        width = max(200, self.trow.winfo_width() - round(self.px * 1.5))     # 长了折行，不撑宽小窗
        put(self.msg_text, text=message_text(kind, text), fg=MSG_COLORS[kind], wraplength=width, justify="left")
        if kind != self.msg_kind:
            draw_badge(self.msg_icon, kind, round(self.px * 0.85))
            if self.msg_kind is None:
                self.msg.pack(fill="x", before=self.trow, pady=(5, 0))
            self.msg_kind = kind

    def _body(self, v):
        kind = "hidden" if v.get("collapsed") else v.get("body", "empty")
        if kind != self.body_kind:
            for w in (self.load_btn, self.problems, self.rows_box):
                w.pack_forget()
            if kind == "hidden":                              # 列表收起：整块拿掉，小窗跟着变短（框里没东西时 Tk 不会自己缩）
                self.keep.configure(width=self.root.winfo_width())
                self.body.pack_forget()
                self.keep.pack(fill="x", after=self.head)
            elif self.body_kind == "hidden" or not self.body.winfo_manager():
                self.keep.pack_forget()
                self.body.pack(fill="both", expand=True, pady=(4, 8), after=self.head)
            if kind == "empty":
                self.load_btn.pack(pady=10)
            elif kind == "errors":
                self.problems.pack(fill="x", padx=10, pady=4)
            elif kind == "rows":
                self.rows_box.pack(fill="x")
            self.body_kind = kind
        if kind == "errors":
            self.problems.configure(text="\n".join(v.get("errors") or ["轴读不了"]), wraplength=max(260, self.root.winfo_width() - 24))
        if kind == "rows":
            rows = v.get("rows") or []
            for i, cells in enumerate(self.row_widgets):
                self._row(cells, rows[i] if i < len(rows) else None)

    def _row(self, cells, r):
        line, at, left, txt, act, who, where, top, memo = cells
        if r is None:
            for w in (line, at, left, txt, top, act, who, where, memo):
                put(w, bg=BG)
            for w in (at, left, act, who, where):
                put(w, text="")
            self._memo(memo, "")
            return
        kind = r.get("kind")
        past = kind == "done"                                 # 做过的：全灰
        current = kind == "now"
        bg = NOW_BG if current else BG
        far = kind == "far"
        tcol = PAST if past else (WHITE if current else (PAST if far else DIM))
        for w in (line, at, left, txt, top, act, who, where, memo):
            put(w, bg=bg)
        up = r.get("up") and not past
        put(at, text=r.get("at", ""), fg=tcol)
        put(left, text=r.get("left", ""), fg=UP_TIME if up else tcol, font=self.f_up if up else self.f_row)   # 接下来那一组：剩余时间醒目
        a = r.get("act") or r.get("text", "")
        acol = PAST if past else (DIM if r.get("auto") else ACT_COLORS.get(r.get("op", ""), WHITE))
        afont = self.f_small if r.get("auto") else self.f_act
        who_t = r.get("who", "")
        put(act, text=a, fg=acol, font=afont, wraplength=self.text_w, justify="left")
        put(who, text=who_t, fg=PAST if past else WHITE)
        where_t = " ".join(x for x in (r.get("where", ""), r.get("note", "")) if x)
        key = (a, afont is self.f_small, who_t, where_t, self.text_w)
        if where.__dict__.get("_key") != key:                 # 量字宽要问 Tk，字没变就不重量
            where._key = key
            rest = self.text_w - afont.measure(a) - (self.f_row.measure(who_t) if who_t else 0) - 12
            put(where, text=where_t, wraplength=max(self.f_small.measure("八个字的一段备注"), rest), justify="left")
        put(where, text=where_t, fg=PAST if past else DIM)
        self._memo(memo, r.get("memo", "") if up else "")

    def _memo(self, memo, text):
        if memo.__dict__.get("_text", "") == text:
            return
        memo._text = text
        memo.configure(text=text, wraplength=self.text_w)
        if text:
            memo.pack(side="top", anchor="w")
        else:
            memo.pack_forget()


class Menu:
    """往小窗右边展开的选单（无边框窗口）。section() 加一区，返回放控件的框；summary() 改收起时标题右边的字。"""

    def __init__(self, root, title, px=15):
        self.root = root
        self.win = w = tk.Toplevel(root)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=BORDER)
        self.px = px
        self.f_head = tkfont.Font(w, family=FAMILY, size=-round(px * 0.9), weight="bold")
        self.f = tkfont.Font(w, family=FAMILY, size=-round(px * 0.82))
        self.f_small = tkfont.Font(w, family=FAMILY, size=-round(px * 0.72))
        self.box = tk.Frame(w, bg=BG)
        self.box.pack(fill="both", expand=True, padx=1, pady=1)
        self.icons = icon_font(w)
        top = tk.Frame(self.box, bg=HEAD_BG)
        top.pack(fill="x")
        tk.Label(top, text=title, bg=HEAD_BG, fg=GREY, font=self.f_small, anchor="w", padx=10, pady=4,
                 wraplength=round(px * 24), justify="left").pack(side="left", fill="x", expand=True)
        f_x = tkfont.Font(w, family=self.icons, size=-round(px * 0.55)) if self.icons else self.f_small
        x = link(tk.Label(top, text=glyph(self.icons, "close"), bg=HEAD_BG, fg=DIM, font=f_x, padx=8), lambda: self.show(False))
        x.pack(side="right")
        Tip(x, "收起选单")
        self.f_chev = tkfont.Font(w, family=self.icons, size=-round(px * 0.6)) if self.icons else self.f
        self.sections = {}
        self.shown = False

    def section(self, name, opened=False):
        head = tk.Frame(self.box, bg=BG, cursor="hand2")
        head.pack(fill="x", pady=(4, 0))
        arrow = tk.Label(head, text=glyph(self.icons, "down" if opened else "right"), bg=BG, fg=GREY, font=self.f_chev, padx=8)
        arrow.pack(side="left")
        title = tk.Label(head, text=name, bg=BG, fg=WHITE, font=self.f_head)
        title.pack(side="left")
        summ = tk.Label(head, text="", bg=BG, fg=DIM, font=self.f_small, padx=10)
        summ.pack(side="right")
        body = tk.Frame(self.box, bg=BG)
        if opened:
            body.pack(fill="x", padx=(26, 10), pady=(2, 4), after=head)
        sec = {"head": head, "arrow": arrow, "summary": summ, "body": body, "open": opened}
        self.sections[name] = sec
        for x in (head, arrow, title, summ):
            x.bind("<Button-1>", lambda _e, n=name: self.toggle(n))
        return body

    def toggle(self, name):
        sec = self.sections[name]
        sec["open"] = not sec["open"]
        sec["arrow"].configure(text=glyph(self.icons, "down" if sec["open"] else "right"))
        if sec["open"]:
            sec["body"].pack(fill="x", padx=(26, 10), pady=(2, 4), after=sec["head"])
            sec["summary"].pack_forget()
        else:
            sec["body"].pack_forget()
            sec["summary"].pack(side="right")
        self.place()

    def summary(self, name, text):
        self.sections[name]["summary"].configure(text=text)

    def place(self):
        if not self.shown:
            return
        r, w = self.root, self.win
        w.update_idletasks()
        x0, y0 = r.winfo_vrootx(), r.winfo_vrooty()
        x = r.winfo_rootx() + r.winfo_width() + 4
        if x + w.winfo_reqwidth() > x0 + r.winfo_vrootwidth():               # 小窗靠着屏幕右边：选单放到左边，不然点不到
            x = max(x0, r.winfo_rootx() - w.winfo_reqwidth() - 4)
        y = min(r.winfo_rooty(), max(y0, y0 + r.winfo_vrootheight() - w.winfo_reqheight()))
        w.geometry(f"+{x}+{y}")

    def show(self, on):
        self.shown = on
        if on:
            self.win.deiconify()
            self.place()
            self.win.lift()
        else:
            self.win.withdraw()

    # —— 深色的小控件 ——
    def row(self, parent, pady=2):
        r = tk.Frame(parent, bg=BG)
        r.pack(fill="x", anchor="w", pady=pady)
        return r

    def label(self, parent, text, fg=GREY, small=False, **kw):
        lab = tk.Label(parent, text=text, bg=BG, fg=fg, font=self.f_small if small else self.f, **kw)
        lab.pack(side="left")
        return lab

    def check(self, parent, text, var):
        c = tk.Checkbutton(parent, text=text, variable=var, bg=BG, fg=WHITE, activebackground=BG, activeforeground=WHITE,
                           selectcolor=HEAD_BG, font=self.f, highlightthickness=0, bd=0)
        c.pack(side="left", padx=(0, 8))
        return c

    def spin(self, parent, var, lo, hi, width=4):
        s = tk.Spinbox(parent, textvariable=var, from_=lo, to=hi, width=width, bg=HEAD_BG, fg=WHITE, buttonbackground=HEAD_BG,
                       insertbackground=WHITE, relief="flat", font=self.f, highlightthickness=1, highlightbackground=BORDER)
        s.pack(side="left", padx=3)
        s.bind("<Button-1>", lambda _e: s.focus_force(), add="+")
        return s

    def entry(self, parent, var, width=12):
        e = tk.Entry(parent, textvariable=var, width=width, bg=HEAD_BG, fg=WHITE, insertbackground=WHITE, relief="flat",
                     font=self.f, highlightthickness=1, highlightbackground=BORDER)
        e.pack(side="left", padx=3)
        e.bind("<Button-1>", lambda _e: e.focus_force(), add="+")
        return e

    def combo(self, parent, var, values, width=8, readonly=True):
        c = ttk.Combobox(parent, textvariable=var, values=values, width=width, state="readonly" if readonly else "normal",
                         style="Dark.TCombobox", font=self.f)
        c.pack(side="left", padx=3)
        c.bind("<Button-1>", lambda _e: c.focus_force(), add="+")
        return c

    def button(self, parent, text, cmd, tip=None, icon=False):
        b = tk.Label(parent, text=text, bg=HEAD_BG, fg=WHITE, font=self.f, padx=8, pady=2, cursor="hand2",
                     highlightthickness=1, highlightbackground=BORDER)
        b.pack(side="left", padx=(0, 5))
        b.bind("<Button-1>", lambda _e: cmd())
        b.bind("<Enter>", lambda _e: b.configure(fg=CYAN), add="+")
        b.bind("<Leave>", lambda _e: b.configure(fg=WHITE), add="+")
        if tip:
            Tip(b, tip)
        return b


def dark_style(root):
    """ttk 的下拉框在深底上的样子（clam 主题才改得动颜色）。"""
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        return
    st.configure("Dark.TCombobox", fieldbackground=HEAD_BG, background=HEAD_BG, foreground=WHITE, arrowcolor=GREY,
                 bordercolor=BORDER, lightcolor=HEAD_BG, darkcolor=HEAD_BG, selectbackground=HEAD_BG, selectforeground=WHITE)
    st.map("Dark.TCombobox", fieldbackground=[("readonly", HEAD_BG)], foreground=[("readonly", WHITE)])
    root.option_add("*TCombobox*Listbox.background", HEAD_BG)
    root.option_add("*TCombobox*Listbox.foreground", WHITE)
    root.option_add("*TCombobox*Listbox.selectBackground", "#24303d")
