"""整局模拟（sim_game.py）：真的执行器按各台电脑真机量出来的延迟把轴从头打到尾。2026-12-13 用它查出 a1998a5 的三处毛病，留着当回归。"""
import sys
import tempfile
import unittest
from pathlib import Path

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
        """第三台电脑松开键才停：默认按久了会一步走两帧，第一局里就要改短，记住以后和以前一样。"""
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
