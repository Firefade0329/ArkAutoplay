"""整局模拟（sim_game.py）：真的执行器按各台电脑真机量出来的延迟把轴从头打到尾。2026-12-13 用它查出 a1998a5 的三处毛病，留着当回归。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_game as S  # noqa: E402


def long_axis():
    """50 来组，离上一组 1～200 帧都有（真机的轴就是这样：紧挨着的、隔十帧的、隔好几秒的）。"""
    lines, f = ["卡栏: 伊内丝 望", "90 部署 伊内丝 D5 右", "282 技能 D5", "428 部署 望 E4 上"], 428
    for i, gap in enumerate([194, 11, 1, 217, 37, 37, 310, 98, 2, 4, 149, 9, 10, 125, 141] * 3):
        f += gap
        lines.append(f"{f} 技能 {'D5' if i % 2 else 'E4'}")
    return "\n".join(lines) + "\n"


class ClockStepsBack(S.Game):
    """到第 fix 帧以前多读 back 帧，从第 fix 帧起改正回来。程序说在等人以后 1.5 秒，有人按一下暂停键。"""
    fix, back, wait_from = 0, 3, None

    def latest(self):
        if self.wait_from is not None and self.vt.now - self.wait_from > 1.5:
            self.wait_from = None
            self.toggle(self.vt.now)
        r = super().latest()
        if r.frame is not None and self.fix - 60 <= r.frame < self.fix and not hasattr(r, "moved"):
            r.frame += self.back
            r.moved = True
        return r


class WholeRuns(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.axis = Path(d.name) / "长轴.txt"
        self.axis.write_text(long_axis(), encoding="utf-8")

    def play(self, path, m, seed, lags=None):
        rep, ex, logs = S.one(path, m, seed, lags)
        self.assertEqual(rep["result"], "完成", (rep["result"], logs[-6:]))
        self.assertEqual(rep["wrong"], [], "程序以为停住的帧和游戏真停住的不一样")
        self.assertFalse([x for x in logs if "补按" in x])
        return [g["at"] - g["target"] for g in rep["groups"]], ex, logs

    def test_every_computer_finishes(self):
        """每台电脑连打 3 局，记住的提前量带到下一局。特别慢的那台第一局可能在第 1 组就超（还没学到），第二局起都要打完。"""
        for name, m in S.MACHINES.items():
            for deaf in (False, True):                         # 开局动画里游戏理不理按键：不知道，两种都要能过
                lags = None
                for seed in (1, 2, 3):
                    with self.subTest(name=name, deaf=deaf, seed=seed):
                        if lags is None and name.startswith("极端"):
                            lags = S.one(self.axis, dict(m, deaf=deaf), seed)[1]._lags
                            continue
                        late, ex, _ = self.play(self.axis, dict(m, deaf=deaf), seed, lags)
                        lags = ex._lags
                        self.assertLessEqual(max(late), 2)
                        if name.startswith("1-2-4"):
                            self.assertEqual(set(late), {0})

    def test_every_computer_finishes_without_a_seal_bar_too(self):
        """没有印章条的关：时钟数费用条，从第 0 帧起就读得准。停着的时候拿卡划过费用条，那一会儿读不到（cost_covered，帧停着）。"""
        def covered(g, _opening, at, _t):
            return "cost_covered" if g._frame_at(at)[1] and int(at * 10) % 10 < 3 else "cost_bar"
        for hide in (False, True):
            with mock.patch.object(S.Game, "_source", covered if hide else S.Game._source):
                for name, m in S.MACHINES.items():
                    lags = None
                    for seed in (1, 2):
                        with self.subTest(name=name, hide=hide, seed=seed):
                            if lags is None and name.startswith("极端"):
                                lags = S.one(self.axis, dict(m, cost=True), seed)[1]._lags
                                continue
                            late, ex, _ = self.play(self.axis, dict(m, cost=True), seed, lags)
                            lags = ex._lags
                            self.assertLessEqual(max(late), 2)
                            self.assertEqual(ex.info["clock_source"][:5], "cost_")

    def test_step_back_right_before_a_group_does_not_wait_for_the_player(self):
        """时钟改正读数、停住时离下一组已经很近：再按继续就会走过头，直接步进过去。离得远的自动继续，都不等人（用户 2026-12-22）。"""
        wait = S.E.Executor._wait_player

        def wait_player(ex, at):
            ex.clock.wait_from = ex.clock.vt.now
            return wait(ex, at)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "倒退.txt"
            p.write_text("卡栏: 伊内丝 望\n200 部署 伊内丝 D5 右\n400 部署 望 E4 上\n520 技能 D5\n", encoding="utf-8")
            with mock.patch.object(S, "Game", ClockStepsBack), mock.patch.object(S.E.Executor, "_wait_player", wait_player):
                for name, m in S.MACHINES.items():
                    if name.startswith("极端"):
                        continue
                    for left in (7, 8, 60):
                        for seed in range(1, 13):
                            with self.subTest(name=name, left=left, seed=seed), mock.patch.object(ClockStepsBack, "fix", 400 - left):
                                late, ex, logs = self.play(p, m, seed, [5 if m["speed"] == 2 else 3] * 5)
                                self.assertLessEqual(max(late), 2)
                                self.assertFalse(any("玩家继续了" in str(x) for x in logs))
                                went_on = any("自动继续" in str(x) for x in logs)
                                self.assertEqual(went_on, left == 60 and bool(ex.info.get("clock_back_pauses")))

    def test_first_step_right_after_the_opening(self):
        """第一步在第 6 帧的轴（真机 2026-12-09 有一条）：开局动画里时钟读“第 0 帧、暂停”，不能当成停着就去步进。"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "开局.txt"
            p.write_text("卡栏: 伊内丝 望\n6 部署 伊内丝 D5 右\n120 部署 望 E4 上\n", encoding="utf-8")
            for name, m in S.MACHINES.items():
                for deaf in (False, True):
                    for lags in (None, [4, 5, 5, 6, 5]):       # 记住的提前量比 6 还大也一样
                        with self.subTest(name=name, deaf=deaf, lags=lags):
                            late, _, _ = self.play(p, dict(m, deaf=deaf), 3, lags)
                            if name.startswith("1-2-4"):       # 别的几台按键本来就会晚到，第 1 组准不准不在这里查
                                self.assertEqual(late[0], 0)

    def rounds(self, m, n):
        """同一台电脑连打 n 局，记住的东西带到下一局。"""
        lags = hold = None
        for seed in range(1, n + 1):
            rep, ex, logs = S.one(self.axis, m, seed, lags, hold)
            lags, hold = ex._lags, ex.hold_new or hold
            yield rep, ex, logs, hold

    def test_120_that_really_draws_60_loses_no_round(self):
        """设 120、游戏其实 60 帧（日服国际服、或区服选错，真机 2026-12-18）：以前暂停键漏一次这一局就停。第一局就要打得完。"""
        for rep, ex, logs, _ in self.rounds(S.WRONG_SETTINGS, 8):
            self.assertEqual((rep["result"], ex.clock.lost, rep["wrong"]), ("完成", 0, []), logs[-3:])

    def test_the_computer_that_stops_on_release_settles_on_a_short_press(self):
        """假设松开键才停，默认按久了会一步走两帧，第一局里就要改短，记住以后和以前一样。"""
        kinds = []
        for rep, ex, logs, hold in self.rounds(S.ON_RELEASE, 5):
            self.assertEqual((rep["result"], rep["wrong"]), ("完成", []), logs[-3:])
            self.assertLessEqual(max(g["at"] - g["target"] for g in rep["groups"]), 1)
            kinds.append((ex.hold, hold))
        self.assertEqual(kinds, [(15.5, "short")] * 5)

    def test_double_speed_is_known_from_the_first_group(self):
        m = next(v for k, v in S.MACHINES.items() if v["speed"] == 2)
        _, ex, logs = self.play(self.axis, m, 1)
        i = next(k for k, x in enumerate(logs) if "按二倍速算" in x)
        self.assertLess(i, next(k for k, x in enumerate(logs) if "[组 1/" in x and "步（" in x))


if __name__ == "__main__":
    unittest.main()
