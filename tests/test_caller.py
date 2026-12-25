"""报轴（caller.py）和认“新的一局”（rounds.py）。时序照真机时钟记录（2026-12-09、12-12）里的重开、失败、开关暂停菜单写。"""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arkautoplay import axis as AX  # noqa: E402
from arkautoplay import caller as C  # noqa: E402
from arkautoplay.clock import Reading  # noqa: E402
from arkautoplay.executor import Settings  # noqa: E402
from arkautoplay.names import Names  # noqa: E402
from arkautoplay.rounds import FrameTrack, RoundWatch  # noqa: E402

HZ = 60


class Script:
    """按段造时钟读数：battle(秒, 从第几帧, 走不走)、bar(秒, 帧)（退回费用条）、out(秒)（不在战斗）。"""

    def __init__(self):
        self.t, self.rows = 100.0, []

    def _add(self, sec, f):
        for i in range(round(sec * HZ)):
            self.rows.append(f(i / HZ))
            self.t += 1 / HZ
        return self

    def battle(self, sec, start, run=True, speed=1.0):
        return self._add(sec, lambda s: Reading(int(start + (s * 30 * speed if run else 0) + 1e-6), not run, True, "orange_seal", self.t))

    def bar(self, sec, frame):
        return self._add(sec, lambda s: Reading(frame, True, True, "costbar_fallback", self.t, "seal_not_seen_yet"))

    def out(self, sec):
        return self._add(sec, lambda s: Reading(None, True, False, "idle", self.t, "out_of_battle"))

    def opening(self):
        """真的开局：第 0 帧停 1.49 秒再开始走。"""
        return self.bar(1.49, 0)


def restart(s, cost_frame=0):
    return s.bar(0.17, cost_frame).out(6.05).opening()


def menu(s, frame, sec=10.0, cost_frame=840):
    """打开暂停菜单又关掉：读回来的是除以 1200 的余数，刚回来那一下少几帧。"""
    return s.bar(0.17, cost_frame).out(sec).bar(0.16, 0).battle(0.05, frame % 1200 - 7, run=False).battle(2.0, frame % 1200, run=False)


class Rounds(unittest.TestCase):
    def count(self, s):
        w = RoundWatch()
        return sum(w.feed(r) for r in s.rows)

    def test_restart_is_a_new_round_once(self):
        s = restart(Script().battle(5, 4082))
        n = len(s.rows)
        s.battle(30, 0)
        self.assertEqual(self.count(s), 1)
        w = RoundWatch()
        first = next(i for i, r in enumerate(s.rows) if w.feed(r))
        self.assertLess(first, n - 0.6 * HZ)                  # 离真正开始走还有 0.6 秒以上，够程序开始跑

    def test_pause_menu_and_settlement_screens_are_not_a_new_round(self):
        for frame in (462, 3928, 1199, 2415, 4916):
            self.assertEqual(self.count(menu(Script().battle(3, frame - 90), frame)), 0, frame)
        self.assertEqual(self.count(menu(Script().battle(3, 3838), 3928, sec=76).battle(5, 328)), 0)
        # 结算、加载画面上一闪而过的假读数（电脑 4，2026-12-12 18:31）
        s = Script().battle(3, 5658).bar(0.16, 1260).battle(1.62, 1260, run=False).bar(0.17, 1260).out(58.75)
        s.bar(0.17, 0).out(0.05).battle(0.02, 749, run=False).bar(0.17, 0).out(4.27).battle(0.02, 73, run=False).bar(0.14, 0).out(5.78)
        self.assertEqual(self.count(s), 0)

    def test_the_flickering_opening_is_recognised_once_it_holds(self):
        """2026-12-12 那次（139426 秒附近）：737 闪一下，第 0 帧站 0.50 秒又断了，-46 闪一下，再站住。等站住了才认，只认一次。"""
        s = Script().battle(3, 5658).bar(0.16, 1260).battle(1.62, 1260, run=False).out(58.75).out(5.78)
        s.battle(0.02, 737, run=False).bar(0.50, 0).out(0.03).battle(0.10, -46, run=False)
        n = len(s.rows)
        s.bar(2.68, 0)
        w = RoundWatch()
        hits = [i for i, r in enumerate(s.rows) if w.feed(r)]
        self.assertEqual(len(hits), 1)
        self.assertGreater(hits[0], n + 0.7 * HZ)

    def test_only_a_steady_look_counts(self):
        """外部审计 2026-12-13 A04：读到过战斗中途的帧、读数断档、样本太少、不是费用尺说的“不在战斗”，都不算新的一局。"""
        def at(*rows):
            w = RoundWatch()
            return sum(w.feed(Reading(f, True, src not in ("idle", "error", "stale"), src, t)) for t, f, src in rows)

        def every(a, b, f, src, step=0.05):
            return [(a + i * step, f, src) for i in range(round((b - a) / step))]
        out, zero = every(0, 6, None, "idle"), every(6, 7.4, 0, "costbar_fallback")
        self.assertEqual(at(*out, *zero), 1)
        self.assertEqual(at(*out, *every(6, 7, 462, "orange_seal"), *every(7, 8.4, 0, "orange_seal")), 0)
        self.assertEqual(at((0, None, "idle"), (4, None, "idle"), (11, 0, "orange_seal"), (17, 1, "orange_seal")), 0)
        self.assertEqual(at(*out, *every(40, 41.4, 0, "orange_seal")), 0)
        for src in ("error", "stale"):
            self.assertEqual(at(*every(0, 6, None, src), *zero), 0, src)
        self.assertEqual(at(*((t, None, "orange_frozen") for t, _, _ in out), *zero), 0)      # 战斗里读不到帧
        self.assertEqual(at(*every(0, 2.9, None, "idle"), *every(2.9, 4.3, 0, "costbar_fallback")), 0)
        self.assertEqual(at(*out, *every(6, 6.75, 0, "costbar_fallback"), (6.75, 3, "orange_seal")), 0)
        self.assertEqual(at(*out, *every(6, 7.4, 3, "orange_seal")), 0)                          # 第 3 帧已经不算开局

    def test_unsure_when_the_old_battle_stopped_near_a_full_turn(self):
        def last(s):
            tr, ev = FrameTrack(), []
            for r in s.rows:
                f, e = tr.feed(r)
                ev += [(e, f, tr.sure)] if e not in ("", "lost") else []
            return ev[-1]
        for old in (1188, 1200, 1202, 2395, 3612):            # 停在 1200 的整数倍附近：关菜单读到的也是第 0 帧
            self.assertEqual(last(restart(Script().battle(3, old, run=False)))[::2], ("new", False), old)
        for old in (6, 462, 1187, 1213, 3928):
            self.assertEqual(last(restart(Script().battle(3, old, run=False)))[::2], ("new", True), old)
        # 断了半分钟回来已经不在原来的位置：可能是原来那一局接着走，也可能重开过
        self.assertEqual(last(Script().battle(3, 462, run=False).out(30).battle(2, 44, run=False)), ("back", 1244, False))
        self.assertEqual(last(menu(Script().battle(3, 3839), 3928, sec=76)), ("back", 3928, True))

    def test_frames_continue_after_the_pause_menu(self):
        for frame in (462, 3928, 1199, 2415):
            tr, got = FrameTrack(), []
            for r in menu(Script().battle(3, frame - 89), frame).battle(3, frame % 1200).rows:
                got.append(tr.feed(r))
            self.assertEqual([e for _, e in got if e], ["join", "lost", "back"], frame)
            last = [f for f, _ in got if f is not None]
            self.assertEqual(last[-1], frame + 89)
            self.assertNotIn(True, [f is not None and f > frame + 89 for f, _ in got])

    def test_without_a_seal_bar_the_clock_keeps_its_own_count(self):
        """没有印章条的关：时钟数费用条，关掉菜单自己接着数（费用尺 cost_clock 的测试），这边照它说的接，不加整圈；
        从半路才开始看的帧说明没把握；真的重开从 0 数，哪怕上一局停在哪儿。"""
        def script(*parts):
            s = Script()
            for sec, a, flaky in parts:
                if a is None:
                    s.out(sec)
                else:
                    s._add(sec, lambda x, a=a, k=flaky: Reading(int(a + x * 30 + 1e-6), False, True, "cost_bar", s.t, flaky=k))
            return s.rows
        for frame in (162, 1199, 2475):
            tr, got = FrameTrack(None), []
            for r in script((4, frame - 119, False), (10, None, 0), (8, frame, False)):
                got.append(tr.feed(r) + (tr.sure,))
            self.assertEqual([x[1:] for x in got if x[1]], [("join", True), ("lost", True), ("back", True)], frame)
            self.assertEqual(got[-1][0], frame + 239, frame)
        tr, got = FrameTrack(None), []
        for r in script((4, 7, True), (10, None, 0), (4, 12, True)):              # 都是半路接上的：和原来那一局对不上
            got.append(tr.feed(r) + (tr.sure,))
        self.assertEqual(got[-1][0], 131)
        self.assertFalse(got[-1][2])
        for old in (6, 75, 1500, 2390):
            tr, ev = FrameTrack(None), []
            s = Script()
            s._add(3, lambda x: Reading(int(old + x * 30 + 1e-6), False, True, "cost_bar", s.t))
            s.out(6)
            s._add(1.5, lambda x: Reading(0, False, True, "cost_bar", s.t))
            s._add(3, lambda x: Reading(int(x * 30 + 1e-6), False, True, "cost_bar", s.t))
            for r in s.rows:
                f, e = tr.feed(r)
                ev += [(e, tr.sure)] if e else []
            self.assertEqual((ev[-1], f), (("new", True), 89), old)

    def test_restart_counts_from_zero_whatever_the_old_frame_was(self):
        for old in (6, 75, 2390, 4916):
            tr, ev = FrameTrack(), []
            for r in restart(Script().battle(3, old - 89 if old > 89 else old, run=old > 89), 840 if old > 840 else 0).battle(3, 0).rows:
                f, e = tr.feed(r)
                ev += [e] if e else []
            self.assertEqual(ev, ["join", "lost", "new"], old)
            self.assertEqual(f, 89)

    def test_missed_opening_still_starts_over(self):
        """没看到开局（截图断了一会）：接回原来那一局要快得不可能，站稳 3 秒后当新的一局。"""
        tr, ev = FrameTrack(), []
        for r in Script().battle(3, 3000).out(5).battle(6, 200).rows:
            f, e = tr.feed(r)
            ev += [e] if e else []
        self.assertEqual(ev, ["join", "lost", "guess"])
        self.assertEqual((f, tr.sure), (379, False))


AXIS = """关卡: level_crisis_v2_05-01
卡栏: 伊内丝 可露希尔
召唤: 指挥中心=可露希尔:1
3s00 部署 伊内丝 D5 右
9s12 技能 D5
10s30 部署 可露希尔 3,3 上
同帧 部署 指挥中心 G4
21s02 撤退 G4
"""


class Calls(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        p = Path(self.d.name) / "轴.txt"
        p.write_text(AXIS, encoding="utf-8")
        self.names = Names.default()
        self.ax = AX.load(p, self.names)
        self.logs, self.beeps = [], []

    def caller(self, **kw):
        return C.Caller(self.ax, None, Settings(**kw), self.names, log=self.logs.append, beep=self.beeps.append)

    def test_words_are_the_axis_own(self):
        self.assertEqual(C.call_lines(self.ax, self.names), [
            (90, ["部署 伊内丝 D5 右"]), (282, ["开技能 伊内丝 D5"]),                # 技能没写是谁：用部署在那一格的补上
            (330, ["部署 可露希尔 (3,3) 上", "部署 指挥中心 G4"]), (633, ["撤退 指挥中心 G4"])])

    def test_time_like_the_ruler(self):
        self.assertEqual([C.time_text(f) for f in (0, 90, 299, 330, 331, 2755)], ["0:00", "3:00", "9:29", "10:30", "11:00", "91:24"])
        self.assertEqual(C.time_text(331, ("纯30帧",)), "11:01")
        self.assertEqual(C.time_text(90, ("帧从1",)), "3:01")
        self.assertEqual([C.left_text(n) for n in (194, 30, 0, -20)], ["6:14", "1:00", "0:00", "+0:20"])
        for f in range(0, 4000, 7):                           # 显示的时间写回轴里就是同一帧
            self.assertEqual(AX.parse_time(C.time_text(f), None, ()), f)

    def test_view(self):
        c = self.caller()
        rows, idx = c.view(None)
        self.assertEqual((idx, [r["left"] for r in rows]), (0, [""] * 5))
        rows, idx = c.view(310)
        self.assertEqual([(r["kind"], r["at"], r["left"]) for r in rows],
                         [("done", "3:00", ""), ("done", "9:12", ""), ("soon", "10:30", "0:20"), ("soon", "10:30", "0:20"),
                          ("next", "21:02", "10:23")])
        self.assertEqual(idx, 2)
        rows, idx = c.view(331)
        self.assertEqual([r["left"] for r in rows], ["", "", "现在", "现在", "10:02"])
        rows, idx = c.view(9999)                              # 全做完：只留最后三步做过的（使用者 2026-12-22）
        self.assertEqual((idx, [r["kind"] for r in rows], rows[-1]["at"]), (4, ["done"] * 3, "21:02"))
        self.assertEqual(self.caller(frame_offset=-2).view(None)[0][0]["at"], "2:28")

    def feed(self, c, s):
        for r in s.rows:
            out = c.feed(r)
        return out

    def test_each_group_is_called_once_per_round_and_restarts_from_the_top(self):
        c = self.caller()
        s = Script().out(4).opening().battle(12, 0).battle(5, 360, run=False)          # 人暂停着不重复报
        restart(menu(s, 360)).battle(4, 0)
        self.feed(c, s)
        self.assertEqual([(r["round"], r["group"]) for r in c.report], [(1, 1), (1, 2), (1, 3), (2, 1)])
        self.assertTrue(all(0 <= r["seen_at"] - r["target"] <= 1 for r in c.report), c.report)
        self.assertEqual(sum("新的一局" in x for x in self.logs), 2)
        # 第 3 组（330）离第 2 组（282）48 帧：有低音；每组到点一声高音
        self.assertEqual(self.beeps, ["soon", "now", "soon", "now", "soon", "now", "soon", "now"])

    def test_no_low_beep_when_groups_are_close(self):
        c = self.caller()
        c.groups = [(60, ["甲"]), (80, ["乙"]), (81, ["丙"])]
        self.feed(c, Script().out(4).opening().battle(4, 0))
        self.assertEqual(self.beeps, ["soon", "now", "now", "now"])

    def test_a_clock_that_slips_back_does_not_call_twice(self):
        """外部审计 2026-12-13 A08：读到 60 又退回 59 再到 60，只报一次。"""
        for back in (1, 2, 5):
            c, self.beeps[:] = self.caller(), []
            c.groups = [(60, ["甲"])]
            self.feed(c, Script().out(4).opening().battle(2.1, 0).battle(0.1, 60 - back, run=False).battle(3, 60 - back))
            self.assertEqual(([g["target"] for g in c.report], self.beeps), ([60], ["soon", "now"]), back)

    def test_groups_passed_while_the_clock_was_unreadable_are_mentioned(self):
        c = self.caller()
        c.groups = [(60, ["甲"]), (70, ["乙"]), (200, ["丙"])]
        s = Script().out(4).opening().battle(1.9, 0)
        s._add(1.5, lambda _s: Reading(None, False, True, "orange_seal", s.t))
        self.feed(c, s.battle(2, 102))
        self.assertEqual(c.report, [])
        self.assertTrue(any("过去了 2 组，没有提示：1、2" in x for x in self.logs), self.logs)

    def test_a_short_blink_at_the_moment_of_a_group_still_calls_it(self):
        c = self.caller()
        c.groups = [(60, ["甲"])]
        s = Script().out(4).opening().battle(1.9, 0)
        s._add(0.2, lambda _s: Reading(None, False, True, "orange_seal", s.t))
        self.feed(c, s.battle(1, 63))
        self.assertEqual(([g["target"] for g in c.report], self.beeps[-1]), ([60], "now"))

    def test_lost_clock_keeps_the_place_instead_of_the_first_steps(self):
        c = self.caller()
        self.feed(c, Script().out(4).opening().battle(10, 0))
        rows, idx = c.view(None)
        far = [r for r in rows if r["kind"] != "done"]
        self.assertEqual((idx, far[0]["at"], {r["kind"] for r in far}, {r["left"] for r in rows}), (2, "10:30", {"far"}, {""}))

    def test_every_step_of_a_big_group_is_listed(self):
        """外部审计 2026-12-13 A09：同一帧 8 步以前只列 7 步；六步接着两步时，正该做的那两步被截掉。"""
        steps = "".join(f"60 技能 {i},3\n" for i in range(8))
        c = self.caller_for("卡栏: 伊内丝\n" + steps)
        self.assertEqual(c.rows, 8 + C.DONE_ROWS)                          # 加上最上面做过的几步（使用者 2026-12-22）
        self.assertEqual(len(c.view(60)[0]), 8)
        c = self.caller_for("卡栏: 伊内丝\n" + "".join(f"60 技能 {i},3\n" for i in range(6)) + "62 技能 8,3\n62 技能 9,3\n")
        self.assertEqual([r["text"] for r in c.view(62)[0]][-2:], ["开技能 (8,3)", "开技能 (9,3)"])

    def caller_for(self, text, **kw):
        p = Path(self.d.name) / "另一条.txt"
        p.write_text(text, encoding="utf-8")
        return C.Caller(AX.load(p, self.names), None, Settings(**kw), self.names, log=self.logs.append)

    def test_names_follow_the_same_bookkeeping_as_live(self):
        """外部审计 2026-12-13 A15：书刀挖完自己走、指挥中心撤了还在格上，和实战的记账一样。"""
        c = self.caller_for("卡栏: 伊内丝 可露希尔 书刀\n召唤: 指挥中心=可露希尔:1 书刀=关卡:1 财字=关卡:0\n"
                            "10 部署 伊内丝 D5 右\n20 部署 书刀 D5\n400 技能 D5\n410 部署 指挥中心 G4\n420 撤退 G4\n430 技能 G4\n")
        said = [x["text"] for _, texts in c.groups for x in texts]
        self.assertEqual((said[2], said[-1]), ("开技能 伊内丝 D5", "开技能 指挥中心 G4"))

    def test_pause_and_take_in_watch_and_live(self):
        """用户 2026-12-22：报轴不列没备注的暂停和拿取（到点也不响），有备注的暂停把备注写在行为那一格；
        实战列“暂停 备注”，拿取写“进子弹时间”（程序自己做），有备注只写备注。行为、对象、位置分开给小窗上色。"""
        text = ("卡栏: 伊内丝 可露希尔\n60 部署 伊内丝 D5 右\n100 拿取 卡位2\n105 部署 可露希尔 E3 上\n200 暂停\n"
                "300 暂停  # 看一眼血量\n310 拿取 D5  # 等蓝门\n320 技能 D5\n")
        watch = self.caller_for(text)
        live = C.Caller(watch.axis, None, Settings(), self.names, log=self.logs.append, live=True)
        acts = lambda c: [(t, [(x["act"], x["hide"]) for x in items]) for t, items in c.groups]   # noqa: E731
        self.assertEqual(acts(watch), [(60, [("部署", False)]), (100, [("进子弹时间", True)]), (105, [("部署", False)]),
                                       (200, [("", True)]), (300, [("看一眼血量", False)]), (310, [("等蓝门", True)]),
                                       (320, [("开技能", False)])])
        self.assertEqual(acts(live), [(60, [("部署", False)]), (100, [("进子弹时间", False)]), (105, [("部署", False)]),
                                      (200, [("暂停", False)]), (300, [("暂停", False)]), (310, [("等蓝门", False)]),
                                      (320, [("开技能", False)])])
        d = live.groups[0][1][0]
        self.assertEqual((d["op"], d["who"], d["where"]), ("deploy", "伊内丝", "D5 右"))
        self.assertEqual(live.groups[4][1][0]["note"], "看一眼血量")
        self.assertTrue(live.groups[1][1][0]["auto"])
        self.assertEqual([r["act"] for r in watch.view(None)[0]], ["部署", "部署", "看一眼血量", "开技能"])
        self.assertEqual(len(live.view(None)[0]), 7)
        # 日志照旧是整句；报轴不显示的组到点不响
        self.assertEqual(C.call_lines(watch.axis, self.names)[1], (100, ["拿取 右数第2张"]))
        watch.beep = self.beeps.append
        self.feed(watch, Script().out(4).opening().battle(12, 0))
        self.assertEqual([g["group"] for g in watch.report], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(self.beeps.count("now"), 4)

    def test_upcoming_group_and_its_note(self):
        """用户 2026-12-22：报轴时部署 / 技能 / 撤退的备注放 memo（快到时写第二行），实战不放；
        接下来那一组（跳过报轴不显示的组）和正在“现在”的那几步标 up。"""
        text = ("卡栏: 伊内丝 可露希尔\n60 部署 伊内丝 D5 右  # 先放\n100 拿取 卡位2\n105 部署 可露希尔 E3 上  # 等狗\n"
                "105 技能 D5\n320 技能 D5\n")
        watch = self.caller_for(text)
        live = C.Caller(watch.axis, None, Settings(), self.names, log=self.logs.append, live=True)
        self.assertEqual(watch.groups[0][1][0]["memo"], "先放")
        self.assertEqual(live.groups[0][1][0]["memo"], "")
        rows, _ = watch.view(80)                          # 60 那组已过（不在“现在”），100 那组报轴不显示
        self.assertEqual([(r["at"], r["act"], r["up"]) for r in rows if r["kind"] not in ("now", "done")],
                         [(watch.time(105), "部署", True), (watch.time(105), "开技能", True), (watch.time(320), "开技能", False)])
        rows, _ = watch.view(62)
        self.assertEqual([(r["act"], r["kind"] == "now", r["up"]) for r in rows if r["kind"] != "done"][:3],
                         [("部署", True, True), ("部署", False, True), ("开技能", False, True)])   # 正在“现在”的和接下来那一组

    def test_timer_shift_does_not_look_like_a_new_round(self):
        """时差调整（费用尺的计时平移）：报轴按平移后的帧报，认新的一局按没平移的帧（用户 2026-12-22）。"""
        c = self.caller()
        s = Script().out(4).opening().battle(3, 0)
        rows = [r if r.frame is None else Reading(r.frame + 50, r.paused, r.in_battle, r.source, r.t, shift=50) for r in s.rows]
        for r in rows:
            frame, _, _ = c.feed(r)
        self.assertEqual(c.round, 1)
        self.assertEqual(frame, rows[-1].frame)
        self.assertEqual([g["group"] for g in c.report], [1])        # 第 1 组 90：平移后 3 秒就到了

    def test_from_group_and_count(self):
        """外部审计 2026-12-13 A13：命令行 --from 2 --count 1 报的是第 2 组，报完就结束。"""
        c = self.caller(start_group=1)
        rows = iter(Script().out(4).opening().battle(20, 0).rows)
        c.clock = SimpleNamespace(latest=lambda: next(rows), error=None)
        with mock.patch.object(C.time, "sleep", lambda _s: None):
            rep = c.run(count=1)
        self.assertEqual((rep["result"], [g["group"] for g in rep["groups"]], rep["first_group"]), ("完成", [2], 2))
        with self.assertRaises(SystemExit):
            self.caller(start_group=9)

    def test_beeper_stops_even_when_the_queue_is_full(self):
        import types
        busy, go, played = threading.Event(), threading.Event(), []

        def beep(freq, _ms):
            played.append(freq)
            busy.set()
            go.wait(2)
        with mock.patch.dict(sys.modules, winsound=types.SimpleNamespace(Beep=beep)):
            b = C.Beeper()
            b("now")
            self.assertTrue(busy.wait(2))
            b("now")
            b("soon")
            b.stop()
            go.set()
            b.thread.join(2)
        self.assertFalse(b.thread.is_alive())
        self.assertEqual(len(played), 1)                      # 停了以后，排着的不再响

    def test_joining_midway_without_a_seal_bar(self):
        """没有印章条的关没有“整圈”可说：半路打开小窗报轴，说一句没把握，不能报错。"""
        c = self.caller_for("关卡: 1-7\n卡栏: 桃金娘\n5s00 部署 桃金娘 A1 右\n")
        for i in range(200):
            c.feed(Reading(12 + i // 2, False, True, "cost_bar", i / 60, "joined_midway", flaky=True))
        self.assertEqual(sum("没把握" in str(x) for x in self.logs), 1, self.logs)

    def test_joining_midway_does_not_replay_the_past(self):
        c = self.caller()
        self.feed(c, Script().battle(3, 700))
        self.assertEqual(c.report, [])
        self.assertTrue(any("40 秒的整数倍" in x for x in self.logs), self.logs)
        self.assertFalse(c.track.sure)

    def test_repeated_sample_expires_without_replaying_calls(self):
        c, shown = self.caller(), []
        rows = Script().battle(1, 80, run=False)
        frozen = rows.rows[-1]
        rows.t += 2
        rows.battle(1, 100, run=False)
        stream = iter([(r, r.t) for r in rows.rows[:HZ]] + [(frozen, frozen.t + 1.5)]
                      + [(r, r.t) for r in rows.rows[HZ:]])
        now = [0]

        def latest():
            r, now[0] = next(stream)
            if r == rows.rows[-1]:
                c.stop_event.set()
            return r

        c.clock, c.status_cb = SimpleNamespace(latest=latest), shown.append
        with mock.patch.object(C.time, "sleep"), mock.patch.object(C.time, "monotonic", lambda: now[0]):
            c.run()
        self.assertEqual(shown[HZ - 1]["frame"], 80)
        self.assertIsNone(shown[HZ]["frame"])
        self.assertIn("读不准", shown[HZ]["state"])
        self.assertEqual(shown[-1]["frame"], 100)
        self.assertNotIn("now", self.beeps)

    def test_run_until_stopped_sends_nothing(self):
        rows = iter(Script().out(4).opening().battle(4, 0).rows)
        stop, shown = threading.Event(), []

        def latest():
            r = next(rows, None)
            if r is None:
                stop.set()
                return last[0]
            last[0] = r
            return r
        last = [None]
        out = Path(self.d.name) / "r.json"
        c = C.Caller(self.ax, SimpleNamespace(latest=latest, error=None), Settings(), self.names, log=self.logs.append,
                     status=shown.append, stop_event=stop, report_path=out)
        with mock.patch.object(C.time, "sleep", lambda _s: None):
            rep = c.run()
        self.assertEqual((rep["result"], [g["group"] for g in rep["groups"]]), ("停止报轴", [1]))
        self.assertTrue(out.exists())
        self.assertEqual(shown[0]["state"], "等开局")
        self.assertEqual((shown[-1]["state"], shown[-1]["time"], shown[-1]["next"]), ("报轴", "3:29", "开技能 伊内丝 D5"))


if __name__ == "__main__":
    unittest.main()
