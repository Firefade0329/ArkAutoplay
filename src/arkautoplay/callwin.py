"""报轴小窗：没有边框、半透明、一直在最上面的一块字，列出现在和后面几步（内容来自 caller.Caller 的 status）。

开始报第一局以前可以用鼠标拖动换位置，位置由面板记住。之后鼠标一直穿透（暂停菜单、结算画面上也是，挡不住点按钮）：
战斗里时钟偶尔会读不到，不能一读不到就把鼠标截走（外部审计 2026-12-13 A10）。要再挪就停止、重新开始报轴。
游戏截图用的是 PrintWindow（只截游戏自己的窗口），这块字盖在印章条上也不影响时钟。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

BG = "#10151c"
COLORS = {"now": "#ffd84a", "soon": "#ff9a3c", "next": "#e8edf2", "far": "#8c98a5"}
ALPHA = 0.85
FAMILY = "Microsoft YaHei UI"


class CallWindow:
    def __init__(self, root, texts, rect, pos=None, rows=7):
        """texts：轴里所有要显示的话（量最宽的一句，窗口定宽，跑的时候不会一跳一跳）。
        rect：游戏画面在屏幕上的 (x, y, 宽, 高)，定字号和默认位置；pos：上次放的位置；rows：列几行。"""
        x, y, _, h = rect
        px = max(14, round(h / 72))                           # 1080p 是 15，1440p 是 20
        self.win = w = tk.Toplevel(root)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=BG)
        big, row = tkfont.Font(w, family=FAMILY, size=-round(px * 1.35), weight="bold"), tkfont.Font(w, family=FAMILY, size=-px)
        bold = tkfont.Font(w, family=FAMILY, size=-px, weight="bold")
        self.fonts = (row, bold, big)
        self.head = tk.Label(w, bg=BG, fg=COLORS["next"], font=big, anchor="w")
        self.side = tk.Label(w, bg=BG, fg=COLORS["far"], font=row, anchor="e")
        self.head.grid(row=0, column=0, columnspan=3, sticky="w", padx=(8, 4), pady=(4, 2))   # 都横跨三列：字长了不会把下面的列撑歪
        self.side.grid(row=0, column=0, columnspan=3, sticky="e", padx=(4, 8), pady=(4, 2))
        self.rows = []
        for i in range(rows):
            cells = [tk.Label(w, bg=BG, font=row, anchor="e"), tk.Label(w, bg=BG, font=row, anchor="e"),
                     tk.Label(w, bg=BG, font=row, anchor="w")]
            for c, lab in enumerate(cells):
                lab.grid(row=i + 1, column=c, sticky="we", padx=(8 if c == 0 else 4, 8 if c == 2 else 4), pady=0)
            self.rows.append(cells)
        for c, (samples, pad) in enumerate(((["888:88"], 16), (["+88:88"], 12), ([*texts, "开技能 可露希尔 E3"], 16))):
            w.columnconfigure(c, minsize=max(bold.measure(t) for t in samples) + pad)     # minsize 是连边距一起算的
        for child in (w, self.head, self.side, *(lab for cells in self.rows for lab in cells)):
            child.bind("<Button-1>", self._grab)
            child.bind("<B1-Motion>", self._drag)
        self._at = (0, 0)
        self.locked, self.failed = None, False
        self.show({})
        w.update_idletasks()
        size = (w.winfo_reqwidth(), w.winfo_reqheight())
        px0, py0 = self._inside(pos, size) if pos else (x + 8, y + round(h * 0.17))           # 默认在左边、设置按钮下面
        w.geometry(f"{size[0]}x{size[1]}+{px0}+{py0}")
        w.deiconify()
        self.lock(False)

    def _inside(self, pos, size):
        """上次的位置夹回屏幕里（换过分辨率、拔过副屏）：整块都要看得见。"""
        w = self.win
        x0, y0, vw, vh = w.winfo_vrootx(), w.winfo_vrooty(), w.winfo_vrootwidth(), w.winfo_vrootheight()
        return (min(max(int(pos[0]), x0), max(x0, x0 + vw - size[0])), min(max(int(pos[1]), y0), max(y0, y0 + vh - size[1])))

    def _grab(self, e):
        self._at = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())

    def _drag(self, e):
        self.win.geometry(f"+{e.x_root - self._at[0]}+{e.y_root - self._at[1]}")

    def pos(self):
        return [self.win.winfo_x(), self.win.winfo_y()]

    def lock(self, on):
        """on：鼠标穿透。只在变的时候动窗口样式；没设成就下次刷新再试，self.failed 给面板看。"""
        if on == self.locked:
            return
        try:
            from arkautoplay import winapi
            ok = winapi.set_click_through(int(self.win.wm_frame(), 16), on, alpha=ALPHA, alpha_off=ALPHA)
        except Exception:  # noqa: BLE001
            ok = False
        self.failed = not ok
        if ok:
            self.locked = on

    def show(self, st):
        rows, frame = st.get("rows") or [], st.get("frame")
        unsure = frame is not None and not st.get("sure", True)
        self.head.configure(text=(st.get("time") or st.get("state") or "等开局") + (" ？" if unsure else ""),
                            fg=COLORS["soon" if unsure or (frame is None and st.get("started")) else "next"])
        n = st.get("total") or 0
        tail = "时间没把握" if unsure else "最后一组已到点" if st.get("done") else (f"组 {st.get('idx', 0) + 1}/{n}" if n else "")
        self.side.configure(text=tail + ("  暂停" if frame is not None and st.get("paused") else ""))
        for i, cells in enumerate(self.rows):
            r = rows[i] if i < len(rows) else None
            kind = r["kind"] if r else "far"
            if kind == "next" and i >= 4:
                kind = "far"                                  # 远一点的几步颜色淡一些
            f = self.fonts[1] if kind in ("now", "soon") else self.fonts[0]
            for c, (lab, text) in enumerate(zip(cells, (r["at"], r["left"], r["text"]) if r else ("", "", ""))):
                lab.configure(text=text, fg=COLORS["far" if c == 0 else kind], font=f)     # 轴上的时间暗一些，突出“还有多久”
        self.lock(bool(st.get("started")))

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
