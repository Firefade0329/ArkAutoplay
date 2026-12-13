"""报轴：只读时钟，提前告诉人后面几步做什么、还有多久，不发任何输入（队友 2026-12-13 要的，替换原来的“跟看”）。

- 显示的内容只由“现在第几帧”算出来（Caller.view），所以暂停、重开、开关暂停菜单都不用特殊处理：帧对了，显示就对。
  帧准不准由 rounds.FrameTrack 管；读不准的时候不报，只列开头几步。
- 时间写成“秒:帧”，和费用尺、轴表一样；轴里写了“时间写法”（纯30帧、帧从1）就照那种写。
- 到点后那一组留在“现在”，过 NOW_FRAMES 帧才走。按游戏帧算：人暂停下来慢慢做的时候它不会跑掉。
- 提示音（Settings.beep，面板默认开）：提前 1 秒低音一下，到点高音一下；和上一组挨得近时不响低音，免得分不清是哪一组。
"""
from __future__ import annotations

import queue
import re
import threading
import time

from arkautoplay import __version__
from arkautoplay import axis as AX
from arkautoplay.rounds import FrameTrack

ROWS = 7                            # 一共列几步
NOW_FRAMES = 45                     # 到点后在“现在”留多久（游戏帧）
NOW_GROUPS = 2                      # “现在”最多留几组
WARN_FRAMES = 30                    # 提前多少帧响低音
WARN_GAP = 40                       # 离上一组不到这么多帧就不响低音
JOIN_UNSURE = 600                   # 半路接上时，帧数比这大就提醒可能差整圈
OPS_CN = {"deploy": "部署", "skill": "开技能", "retreat": "撤退"}


def time_text(frame, tmode=()):
    """帧 → “秒:帧”，和费用尺一样（第 10 秒有 31 帧）。"""
    f = max(0, int(frame))
    if "纯30帧" in tmode:
        sec, fr = f // 30, f % 30
    else:
        _, sec, fr = AX.frames_to_game_sec_frame_parts(f)
    return f"{sec}:{fr + (1 if '帧从1' in tmode else 0):02d}"


def left_text(n):
    """还有 n 帧 → “秒:帧”（每秒 30 帧）；过了就带加号。"""
    return ("+" if n < 0 else "") + f"{abs(n) // 30}:{abs(n) % 30:02d}"


def cell_text(st):
    """格子照轴里的原文写：D5 就是 D5，数字的加个括号。从引擎 JSON 转来的没有原文，写 (列,行)。"""
    c = re.sub(r"[\s()（）\[\]【】]", "", st.cell or "") or f"{st.col},{st.row}"
    return c.upper() if c[0].isalpha() else f"({c})"


def call_lines(axis, names=None, shift=0):
    """轴 → [(目标帧, [这一组每一步给人看的话])]。技能、撤退没写是谁时，用之前放在那一格的卡补上名字。"""
    on, out = {}, []
    for f, steps in axis.groups():
        texts = []
        for st in steps:
            tile = (st.col, st.row)
            card = st.card or on.get(tile)
            if st.op == "deploy":
                on[tile] = st.card
            elif st.op == "retreat":
                on.pop(tile, None)
            who = (names.display(card) if names and card else card) or ""
            parts = [OPS_CN[st.op], who, cell_text(st), AX.DIR_CN.get(st.direction, "")]
            if st.slot is not None:
                parts.append(f"右数第{st.slot + 1}张")
            texts.append(" ".join(p for p in parts if p))
        out.append((f + shift, texts))
    return out


class Beeper:
    """提示音放在自己的线程里响（winsound.Beep 会等它响完）。响不了就算了，不影响报轴。"""

    def __init__(self):
        self.q = queue.Queue(maxsize=2)
        threading.Thread(target=self._run, name="beeper", daemon=True).start()

    def __call__(self, kind):
        try:
            self.q.put_nowait(kind)
        except queue.Full:
            pass

    def stop(self):
        self("stop")

    def _run(self):
        try:
            import winsound
        except ImportError:
            return
        while True:
            kind = self.q.get()
            if kind == "stop":
                return
            try:
                winsound.Beep(*((1320, 160) if kind == "now" else (660, 90)))
            except (RuntimeError, OSError):
                pass


class Caller:
    """和 Executor 一样给面板、命令行用：run() 一直跑到停止，status 回调送显示内容，返回明细。"""

    def __init__(self, axis, clock, settings, names, log=print, status=None, stop_event=None, report_path=None, info=None,
                 beep=None):
        self.axis, self.clock, self.s, self.names, self.log = axis, clock, settings, names, log
        self.status_cb = status
        self.stop_event = stop_event or threading.Event()
        self.report_path = report_path
        self.info = dict(info or {})
        self.beep = beep
        self.groups = call_lines(axis, names, axis.offset + settings.frame_offset)
        self.track = FrameTrack()
        self.round = 0
        self.seen = None                                      # 上一次的帧：这之后到点的才报
        self.report = []
        self.t_start = time.time()

    def time(self, frame):
        return time_text(frame, self.axis.tmode)

    def view(self, frame):
        """这一帧该显示什么：rows 每行一步 {kind, at, left, text}，kind 是 now（到点了）/ soon（1 秒内）/ next；
        idx 是接下来那一组的序号（从 0 数，全过了等于组数）。frame 是 None（等开局、读不准）时只列开头几步，不写还有多久。"""
        idx = 0 if frame is None else sum(1 for t, _ in self.groups if t <= frame)
        rows = []
        if frame is not None:
            for t, texts in self.groups[max(0, idx - NOW_GROUPS):idx]:
                if frame - t < NOW_FRAMES:
                    rows += [dict(kind="now", at=self.time(t), left="现在" if frame - t < 15 else left_text(t - frame), text=x)
                             for x in texts]
        for t, texts in self.groups[idx:]:
            if len(rows) >= ROWS:
                break
            n = None if frame is None else t - frame
            rows += [dict(kind="soon" if n is not None and n <= WARN_FRAMES else "next", at=self.time(t),
                          left="" if n is None else left_text(n), text=x) for x in texts]
        return rows[:ROWS], idx

    def _say(self, event, frame):
        if event == "new":
            self.round += 1
            self.log(f"新的一局（这次开始报轴以来第 {self.round} 局），从第 1 组报起")
        elif event == "back":
            self.log(f"时钟接回来了：{self.time(frame)}")
        elif event == "join":
            self.round += 1
            self.log(f"从 {self.time(frame)} 开始报" + ("。要是开局以后才打开的面板，时间可能差 40 秒的整数倍，"
                     "和费用尺对一下；不对就从下一局开始看" if frame > JOIN_UNSURE else ""))

    def feed(self, r):
        """处理一个读数，返回 (帧, 显示的行, 序号)。"""
        frame, event = self.track.feed(r)
        if event:
            self._say(event, frame)
            # 新的一局从头报；接回来、半路接上：已经过了的不补报
            self.seen = -1 if event == "new" else frame
        if frame is not None and self.seen is not None:
            for i, (t, texts) in enumerate(self.groups):
                if self.seen < t <= frame:
                    self.log(f"[报轴] [组 {i + 1}/{len(self.groups)}] {self.time(t)}（时钟读到 {self.time(frame)}）：{'；'.join(texts)}")
                    self.report.append({"round": self.round, "group": i + 1, "target": t, "seen_at": frame})
                    self._beep("now")
                elif self.seen < t - WARN_FRAMES <= frame and (i == 0 or t - self.groups[i - 1][0] >= WARN_GAP):
                    self._beep("soon")
            self.seen = frame
        return (frame, *self.view(frame))

    def _beep(self, kind):
        if self.beep is not None:
            self.beep(kind)

    def run(self, count=None):
        """count：只报前几组。返回明细。"""
        if count:
            self.groups = self.groups[:count]
        result = "停止报轴"
        last_t = None
        try:
            while not self.stop_event.is_set():
                if getattr(self.clock, "error", None):
                    result = f"停止：{self.clock.error}"
                    self.log(result)
                    break
                r = self.clock.latest()
                if r.t != last_t:
                    last_t = r.t
                    self._show(*self.feed(r), r)
                time.sleep(0.01)
        finally:
            self._save(result)
        return self._report(result)

    def _show(self, frame, rows, idx, r):
        if self.status_cb is None:
            return
        n = len(self.groups)
        state = "报轴" if frame is not None else ("时钟读不准，稍等" if r.in_battle else "等开局")
        self.status_cb(dict(state=state, frame=frame, time=self.time(frame) if frame is not None else "", paused=r.paused,
                            rows=rows, idx=min(idx, n - 1), total=n, done=frame is not None and idx >= n,
                            target=self.groups[idx][0] if idx < n else None,
                            next="；".join(self.groups[idx][1]) if idx < n else "轴报完了"))

    def _report(self, result):
        from arkautoplay import build_label
        return {"version": __version__, "build": build_label(), "result": result, "seconds": round(time.time() - self.t_start, 1),
                "axis": self.axis.source, "axis_sha256": getattr(self.axis, "sha256", "") or None, "watch": True,
                "rounds": self.round, "info": self.info, "groups": self.report}

    def _save(self, result):
        if self.report_path is None:
            return
        from arkautoplay.executor import save_report
        try:
            save_report(self.report_path, self._report(result))
        except OSError:
            pass
