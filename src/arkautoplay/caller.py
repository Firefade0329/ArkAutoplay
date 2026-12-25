"""报轴：只读时钟，提前告诉人后面几步做什么、还有多久，不发任何输入（队友 2026-12-13 要的，替换原来的“跟看”）。

- 显示的内容只由“现在第几帧”算出来（Caller.view），所以暂停、重开、开关暂停菜单都不用特殊处理：帧对了，显示就对。
  帧准不准由 rounds.FrameTrack 管。读不准的时候不报，小窗停在最后读准的地方（变暗、不写还有多久），不拿开头几步充数；
  接回来了但没把握（可能差 40 秒的整数倍）会写明。
- 一组一局只报一次（self.called 只往前走）：时钟往回抖一两帧不会再响。读不准的时候过去了的组不补响，日志里说一句。
- 时间写成“秒:帧”，和费用尺、轴表一样；轴里写了“时间写法”（纯30帧、帧从1）就照那种写。
- 到点后那一组留在“现在”，过 NOW_FRAMES 帧才走。按游戏帧算：人暂停下来慢慢做的时候它不会跑掉。
  走了以后留在列表最上面当“做过的”，最多 DONE_ROWS 步，全灰（使用者 2026-12-22 要的）。
- 提示音（Settings.beep，面板默认开）：提前 1 秒低音一下，到点高音一下；和上一组挨得近时不响低音，免得分不清是哪一组。
"""
from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import replace

from arkautoplay import __version__
from arkautoplay import axis as AX
from arkautoplay.bar import BarTracker
from arkautoplay import stages
from arkautoplay.rounds import FrameTrack

ROWS = 7                            # 一共列几步（有哪一组比这还多，就照那一组的步数列）
NOW_FRAMES = 15                     # 到点后在“现在”留多久（游戏帧），之后算做过的
DONE_ROWS = 3                       # 列表最上面最多留几步做过的
WARN_FRAMES = 30                    # 提前多少帧响低音
WARN_GAP = 40                       # 离上一组不到这么多帧就不响低音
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


def call_items(axis, names=None, shift=0, live=False):
    """轴 → [(目标帧, [这一组每一步 {text, op, act, who, where, note, hide, auto}])]。text 是写日志的整句（和以前一样）；
    其余几样给小窗分层显示（用户 2026-12-22）：act 行为、who 对象、where 位置和方向（还有卡位），note 备注。
    报轴（live=False）不显示没备注的暂停和拿取（hide，不响提示音）；有备注的暂停把备注写在行为那一格。
    实战（live=True）暂停写“暂停 备注”；拿取写“进子弹时间”（auto：程序自己做），有备注就只写备注。
    报轴时部署、技能、撤退的备注放 memo：小窗只在快到这一步时写在第二行（用户 2026-12-22）。
    技能、撤退没写是谁时，补上那一格现在是谁：用实战那套记账（bar.BarTracker，书刀自己离场、字卡不占格、
    指挥中心撤了还在格上都算进去），记账也说不出来就不写名字。"""
    bar, out = BarTracker(axis.bar, axis.tokens, axis.steps, support=getattr(axis, "support", None)), []
    for f, steps in axis.groups():
        items = []
        for st in steps:
            note = (st.note or "").strip()
            if st.op == "pause":                          # 报轴不发输入：提示玩家自己在这一帧暂停
                if live:
                    items.append(dict(text="暂停", op="pause", act="暂停", who="", where="", note=note, hide=False, auto=False))
                else:
                    items.append(dict(text="暂停", op="pause", act=note, who="", where="", note="", hide=not note, auto=False))
                continue
            if st.op == "take":                           # 拿取：格子照原文写，卡位写“右数第N张”，名字照写
                k = st.take_kind()
                obj = cell_text(st) if k == "tile" else (f"右数第{st.slot + 1}张" if k == "slot"
                                                          else (names.display(st.card) if names else st.card))
                items.append(dict(text=f"拿取 {obj}", op="take", act=note or "进子弹时间", who="", where="", note="",
                                  hide=not live, auto=True))
                continue
            tile = (st.col, st.row)
            bar.at(f)
            card = st.card or bar.on_tile.get(tile)
            if st.op == "deploy":
                bar.deploy(st.card, tile, line=st.line, frame=f)
            elif st.op == "retreat":
                bar.retreat(tile, frame=f)
            who = (names.display(card) if names and card else card) or ""
            where = [cell_text(st), AX.DIR_CN.get(st.direction, "")]
            if st.slot is not None:
                where.append(f"右数第{st.slot + 1}张")
            where = " ".join(p for p in where if p)
            items.append(dict(text=" ".join(p for p in (OPS_CN[st.op], who, where) if p), op=st.op, act=OPS_CN[st.op],
                              who=who, where=where, note="", memo="" if live else note, hide=False, auto=False))
        out.append((f + shift, items))
    return out


def call_lines(axis, names=None, shift=0):
    """轴 → [(目标帧, [这一组每一步给人看的话])]（日志、选检查点用；所有步都在，暂停写“暂停”，拿取写“拿取 对象”）。"""
    return [(f, [x["text"] for x in items]) for f, items in call_items(axis, names, shift)]


def item(x):
    """一步：call_items 给的 dict；只有一句话（测试里直接写的）也当成一步。"""
    return x if isinstance(x, dict) else dict(text=x, op="", act=x, who="", where="", note="", hide=False, auto=False)


def shown_items(items):
    return [item(x) for x in items if not item(x).get("hide")]


class Beeper:
    """提示音放在自己的线程里响（winsound.Beep 会等它响完）。响不了就算了，不影响报轴。"""

    def __init__(self):
        self.q = queue.Queue(maxsize=2)
        self._quit = threading.Event()
        self.thread = threading.Thread(target=self._run, name="beeper", daemon=True)
        self.thread.start()

    def __call__(self, kind):
        try:
            self.q.put_nowait(kind)
        except queue.Full:
            pass

    def stop(self):
        """还没响的不响了，线程退出。"""
        self._quit.set()

    def _run(self):
        try:
            import winsound
        except ImportError:
            return
        while not self._quit.is_set():
            try:
                kind = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if self._quit.is_set():
                return
            try:
                winsound.Beep(*((1320, 160) if kind == "now" else (660, 90)))
            except (RuntimeError, OSError):
                pass


class Caller:
    """和 Executor 一样给面板、命令行用：run() 一直跑到停止，status 回调送显示内容，返回明细。"""

    def __init__(self, axis, clock, settings, names, log=print, status=None, stop_event=None, report_path=None, info=None,
                 beep=None, live=False):
        """live：给实战时的小窗列步骤用（暂停、拿取照实战的写法，call_items），只用 view，不 run。"""
        self.axis, self.clock, self.s, self.names, self.log = axis, clock, settings, names, log
        self.status_cb = status
        self.stop_event = stop_event or threading.Event()
        self.report_path = report_path
        self.info = dict(info or {})
        self.beep = beep
        self.groups = call_items(axis, names, axis.offset + settings.frame_offset, live=live)
        self.total, self.first = len(self.groups), settings.start_group       # first：前面几组不报（命令行 --from），组号照原来的
        if not 0 <= self.first < max(1, self.total):
            raise SystemExit(f"轴只有 {self.total} 组，没有第 {self.first + 1} 组")
        self.groups = self.groups[self.first:]
        self.rows = max([ROWS] + [len(shown_items(items)) for _, items in self.groups]) + DONE_ROWS
        self.track = FrameTrack(stages.clock_cycle(axis.level_id))
        self.shift = 0                                        # 费用尺的计时平移（时差调整）：认新的一局时先扣掉（用户 2026-12-22）
        self.round = 0
        self.called = self.warned = -1                        # 这一局报到第几组、预告到第几组（只往前走，新的一局才清）
        self.report = []
        self.t_start = time.time()

    def time(self, frame):
        return time_text(frame, self.axis.tmode)

    def view(self, frame):
        """这一帧该显示什么：rows 每行一步 {kind, at, left, text, up}，kind 是 done（做过的，最多 DONE_ROWS 步）/
        now（到点不到 NOW_FRAMES 帧）/ soon（1 秒内）/ next；frame 是 None（等开局、读不准）时后面的是 far。
        up：接下来要做的那一组（还没到点、离得最近、有要显示的步），和正在“现在”的那几步（用户 2026-12-22）；
        idx 是接下来那一组的序号（从 0 数，全过了等于组数）。frame 是 None 时从最后读准的地方列起，不写还有多久。"""
        known = frame if frame is not None else (self.track.frame + self.shift if self.round and self.track.frame is not None else None)
        idx = 0 if known is None else sum(1 for t, _ in self.groups if t <= known)
        past = [(t, x) for t, texts in self.groups[:idx] for x in shown_items(texts)]
        now = [(t, x) for t, x in past if frame is not None and frame - t < NOW_FRAMES]
        done = past[:len(past) - len(now)][-DONE_ROWS:]
        rows = [dict(x, kind="done", at=self.time(t), left="", up=False) for t, x in done]
        rows += [dict(x, kind="now", at=self.time(t), left="现在", up=True) for t, x in now]
        first = frame is not None
        for t, texts in self.groups[idx:]:
            if len(rows) >= self.rows:
                break
            n = None if frame is None else t - frame
            kind = ("far" if known is not None else "next") if n is None else "soon" if n <= WARN_FRAMES else "next"
            shown = shown_items(texts)
            rows += [dict(x, kind=kind, at=self.time(t), left="" if n is None else left_text(n), up=first) for x in shown]
            first = first and not shown
        return rows[:self.rows], idx

    def _say(self, event, frame):
        unsure = "" if self.track.sure else "。**没把握**：" + (
            f"时间可能差 {self.track.cycle // 30} 秒的整数倍，和费用尺对一下；不对就从下一局开始看" if self.track.cycle else
            "这一关的时间要从开局一直数下来，半路接上、数漏了都不准；从下一局开始看")
        if event in ("new", "guess"):
            self.round += 1
            self.log(f"新的一局（这次开始报轴以来第 {self.round} 局），从第 {self.first + 1} 组报起{unsure}")
        elif event == "back":
            self.log(f"时钟接回来了：{self.time(frame)}{unsure}")
        elif event == "join":
            self.round += 1
            self.log(f"从 {self.time(frame)} 开始报{unsure}")

    def feed(self, r):
        """处理一个读数，返回 (帧, 显示的行, 序号)。"""
        self.shift = getattr(r, "shift", 0) or 0
        if r.frame is not None and self.shift:                # 认新的一局看的是没平移的帧，报轴用平移后的帧
            r = replace(r, frame=r.frame - self.shift)
        frame, event = self.track.feed(r)
        if frame is not None:
            frame += self.shift
        if event:
            self._say(event, frame)
        if event in ("new", "guess"):
            self.called = self.warned = -1
        if event in ("back", "join", "guess"):                       # 已经过了的不补响；读不准的时候过去的，说一句
            past = [i for i, (t, _) in enumerate(self.groups) if i > self.called and t <= frame]
            if past:
                if event == "back":
                    self.log(f"时钟读不准的时候过去了 {len(past)} 组，没有提示：{'、'.join(str(self.first + i + 1) for i in past)}")
                self.called = past[-1]
        if frame is not None:
            for i, (t, texts) in enumerate(self.groups):
                if i <= self.called:
                    continue
                quiet = not shown_items(texts)                # 小窗上不显示的组（没备注的暂停、拿取）：不响（用户 2026-12-22）
                if t <= frame:
                    words = "；".join(item(x)["text"] for x in texts)
                    self.log(f"[报轴] [组 {self.first + i + 1}/{self.total}] {self.time(t)}（时钟读到 {self.time(frame)}）：{words}")
                    self.report.append({"round": self.round, "group": self.first + i + 1, "target": t, "seen_at": frame})
                    self.called = i
                    if not quiet:
                        self._beep("now")
                elif t - WARN_FRAMES > frame:
                    break
                elif i > self.warned:
                    self.warned = i
                    if not quiet and (i == 0 or t - self.groups[i - 1][0] >= WARN_GAP):
                        self._beep("soon")
        return (frame, *self.view(frame))

    def _beep(self, kind):
        if self.beep is not None:
            self.beep(kind)

    def run(self, count=None):
        """一直报到停止（重开会接着报）。count：只报几组，报完就结束。返回明细。"""
        if count:
            self.groups = self.groups[:count]
        result = "停止报轴"
        last_t = None
        updated = None
        try:
            while not self.stop_event.is_set():
                if getattr(self.clock, "error", None):
                    result = f"停止：{self.clock.error}"
                    self.log(result)
                    break
                r = self.clock.latest()
                if r.t != last_t:
                    last_t, updated = r.t, time.monotonic()
                elif r.frame is not None and updated is not None and time.monotonic() - updated > self.s.stale_s:
                    # 截图停更时 latest 仍会返回旧帧。失读只报一次，恢复后按断档处理。
                    updated = None
                    r = replace(r, frame=None, source="stale")
                else:
                    time.sleep(0.01)
                    continue
                self._show(*self.feed(r), r)
                if count and self.called >= len(self.groups) - 1:
                    result = "完成"
                    break
                time.sleep(0.01)
        finally:
            self._save(result)
        return self._report(result)

    def _show(self, frame, rows, idx, r):
        if self.status_cb is None:
            return
        n = len(self.groups)
        state = "报轴" if frame is not None else ("时钟读不准，先暂停核对" if r.in_battle else "等时钟" if self.round else "等开局")
        self.status_cb(dict(state=state, frame=frame, time=self.time(frame) if frame is not None else "", paused=r.paused,
                            sure=self.track.sure, started=self.round > 0, stale=r.source == "stale",
                            rows=rows, idx=self.first + min(idx, n - 1), total=self.total, done=frame is not None and idx >= n,
                            target=self.groups[idx][0] if idx < n else None,
                            next="；".join(item(x)["text"] for x in self.groups[idx][1]) if idx < n else "最后一组也到点了"))

    def _report(self, result):
        from arkautoplay import build_label
        return {"version": __version__, "build": build_label(), "result": result, "seconds": round(time.time() - self.t_start, 1),
                "axis": self.axis.source, "axis_sha256": getattr(self.axis, "sha256", "") or None, "watch": True,
                "rounds": self.round, "first_group": self.first + 1, "offset": self.axis.offset + self.s.frame_offset,
                "time_mode": list(self.axis.tmode), "info": self.info, "groups": self.report}

    def _save(self, result):
        if self.report_path is None:
            return
        from arkautoplay.executor import save_report
        try:
            save_report(self.report_path, self._report(result))
        except OSError:
            pass
