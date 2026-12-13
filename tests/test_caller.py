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
        self.assertLess(first, n - 0.9 * HZ)                  # 离真正开始走还有 0.9 秒以上，够程序开始跑

    def test_pause_menu_and_settlement_screens_are_not_a_new_round(self):
        for frame in (462, 3928, 1199, 2415, 4916):
            self.assertEqual(self.count(menu(Script().battle(3, frame - 90), frame)), 0, frame)
        self.assertEqual(self.count(menu(Script().battle(3, 3838), 3928, sec=76).battle(5, 328)), 0)
        # 结算、加载画面上一闪而过的假读数（电脑 4，2026-12-12 18:31）
        s = Script().battle(3, 5658).bar(0.16, 1260).battle(1.62, 1260, run=False).bar(0.17, 1260).out(58.75)
        s.bar(0.17, 0).out(0.05).battle(0.02, 749, run=False).bar(0.17, 0).out(4.27).battle(0.02, 73, run=False).bar(0.14, 0).out(5.78)
        self.assertEqual(self.count(s), 0)

    def test_frames_continue_after_the_pause_menu(self):
        for frame in (462, 3928, 1199, 2415):
            tr, got = FrameTrack(), []
            for r in menu(Script().battle(3, frame - 89), frame).battle(3, frame % 1200).rows:
                got.append(tr.feed(r))
            self.assertEqual([e for _, e in got if e], ["join", "lost", "back"], frame)
            last = [f for f, _ in got if f is not None]
            self.assertEqual(last[-1], frame + 89)
            self.assertNotIn(True, [f is not None and f > frame + 89 for f, _ in got])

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
        self.assertEqual(ev, ["join", "lost", "new"])
        self.assertEqual(f, 379)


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
                         [("now", "9:12", "+0:28"), ("soon", "10:30", "0:20"), ("soon", "10:30", "0:20"), ("next", "21:02", "10:23")])
        self.assertEqual(idx, 2)
        rows, idx = c.view(331)
        self.assertEqual([r["left"] for r in rows], ["现在", "现在", "10:02"])
        self.assertEqual(c.view(9999), ([], 4))
        self.assertEqual(self.caller(frame_offset=-2).view(None)[0][0]["at"], "2:28")

    def feed(self, c, s):
        for r in s.rows:
            out = c.feed(r)
        return out

    def test_each_group_is_called_once_per_round_and_restarts_from_the_top(self):
        c = self.caller()
        s = Script().out(2).opening().battle(12, 0).battle(5, 360, run=False)          # 人暂停着不重复报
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
        self.feed(c, Script().out(2).opening().battle(4, 0))
        self.assertEqual(self.beeps, ["soon", "now", "now", "now"])

    def test_joining_midway_does_not_replay_the_past(self):
        c = self.caller()
        self.feed(c, Script().battle(3, 700))
        self.assertEqual(c.report, [])
        self.assertTrue(any("40 秒的整数倍" in x for x in self.logs), self.logs)

    def test_run_until_stopped_sends_nothing(self):
        rows = iter(Script().out(2).opening().battle(4, 0).rows)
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
