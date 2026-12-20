"""命令行分段执行，沿用整局模拟的游戏和输入。不碰真实窗口和设置。"""
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_game as sim  # noqa: E402
from arkautoplay import axis, cli, executor, inputs  # noqa: E402
from arkautoplay.names import Names  # noqa: E402


class RunPoints(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = Path(d.name)
        self.path = self.folder / "轴.txt"
        self.path.write_text("卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n282 技能 D5\n同帧 暂停\n"
                             "428 部署 望 E4 上\n622 技能 E4\n700 暂停\n", encoding="utf-8")
        self.vt = sim.VT()
        self.game = sim.Game(self.vt, sim.MACHINES["1-2-4 普通 120 帧"], random.Random(1))
        self.logs = []

    def play(self, count=None, **options):
        names = Names.default()
        ax = axis.load(self.path, names)
        with mock.patch.object(executor, "time", self.vt), mock.patch.object(inputs, "time", self.vt):
            self.ex = executor.Executor(ax, cli.load_stage(ax.level_id), self.game, sim.SimInput(self.game),
                                        settings=executor.Settings(**options), names=names,
                                        log=self.logs.append, size=(1920, 1080))
            return self.ex.run(count=count)

    def test_no_skip_never_replays_a_missed_deployment(self):
        self.vt.sleep(8)
        rep = self.play(no_skip=True)
        self.assertEqual(rep["end"], "missed")
        self.assertEqual(rep["groups"], [])
        self.assertEqual(self.ex.bar.deployed, set())

    def test_stop_before_group(self):
        rep = self.play(stop_at=2)
        self.assertEqual(rep["end"], "checkpoint", rep["result"])
        self.assertEqual(rep["info"]["checkpoint"]["next_group"], 2)
        self.assertEqual(rep["groups"][-1]["steps"], [])
        self.assertTrue(rep["groups"][-1]["checkpoint"])
        self.assertTrue(self.game.latest().paused)

    def test_pause_after_all_steps_including_count_boundary(self):
        rep = self.play(exit_at_pause=True, count=2)
        self.assertEqual(rep["end"], "checkpoint", rep["result"])
        cp = rep["info"]["checkpoint"]
        self.assertEqual(cp["next_group"], 3)
        self.assertEqual(len(rep["groups"][-1]["steps"]), 2)
        self.assertTrue(self.game.latest().paused)
        self.assertEqual(self.game.latest().frame, cp["frame"])

    def test_missed_stop_is_not_silently_ignored(self):
        self.vt.sleep(14)
        rep = self.play(stop_at=2)
        self.assertEqual(rep["end"], "missed")
        self.assertFalse(rep["groups"])

    def test_last_pause_finishes_normally(self):
        self.path.write_text("90 暂停\n", encoding="utf-8")
        rep = self.play(exit_at_pause=True)
        self.assertEqual(rep["end"], "done")
        self.assertNotIn("checkpoint", rep["info"])

    def dry(self, *args):
        with mock.patch.object(cli, "work_dir", return_value=self.folder), mock.patch("builtins.print"):
            return cli.main(["run", str(self.path), "--dry", *args])

    def test_invalid_group_rejected_before_running(self):
        for opts in [("--stop-at", "1"), ("--stop-at", "2", "--from", "2"), ("--stop-at", "6"),
                     ("--stop-at", "4", "--count", "3"), ("--from", "0", "--stop-at", "2")]:
            with self.subTest(opts=opts), mock.patch.object(executor.Executor, "run") as run, \
                    self.assertRaisesRegex(SystemExit, "组"):
                self.dry(*opts)
            run.assert_not_called()

    def test_dry_checkpoint_exit_code(self):
        self.path.write_text("卡栏: 伊内丝\n6 暂停\n90 暂停\n", encoding="utf-8")
        self.assertEqual(self.dry("--exit-at-pause", "--no-skip", "--speed", "1"), 3)
        self.assertFalse((self.folder / "checkpoint.json").exists())
