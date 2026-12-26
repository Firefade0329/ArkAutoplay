"""命令行分段执行，沿用整局模拟的游戏和输入。不碰真实窗口和设置。"""
import json
import random
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_game as sim  # noqa: E402
from arkautoplay import axis, cli, executor, feedback, inputs, winapi  # noqa: E402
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
        self.save = self.folder / "checkpoint.json"
        self.enterContext(mock.patch.object(cli, "chosen_server", return_value="auto"))

    def play(self, count=None, prepare=None, pid=56, **options):
        names = Names.default()
        ax = axis.load(self.path, names)
        with mock.patch.object(executor, "time", self.vt), mock.patch.object(inputs, "time", self.vt), \
                mock.patch.object(winapi, "window_pid", return_value=pid), mock.patch.object(winapi, "foreground", return_value=123), \
                mock.patch.object(winapi, "client_rect", return_value=(0, 0, 1920, 1080)):
            self.ex = executor.Executor(ax, cli.load_stage(ax.level_id), self.game, sim.SimInput(self.game),
                                        settings=executor.Settings(**options), names=names,
                                        log=self.logs.append, size=(1920, 1080))
            self.ex.inp.hwnd = 123
            self.ex.resume_file = self.save
            if prepare:
                prepare(self.ex)
            return self.ex.run(count=count)

    def test_resume_requires_live_from_and_seal(self):
        with mock.patch.object(cli, "cmd_run") as run, mock.patch.object(cli, "work_dir", return_value=self.folder):
            for args in (["--dry", "--from", "2"], ["--live"], ["--live", "--from", "1"],
                         ["--live", "--from", "2", "--clock", "http"]):
                with self.subTest(args=args), self.assertRaisesRegex(SystemExit, "--resume"):
                    cli.main(["run", "x", "--resume", *args])
                    cli.settings_from(run.call_args.args[0])
            cli.main(["run", "x", "--live", "--from", "3", "--resume"])
            self.assertTrue(cli.settings_from(run.call_args.args[0]).resume)

    def test_only_the_seal_bar_stage_can_be_resumed(self):
        """别的关时钟要从开局数起，程序退出就断了：不写存档、不说能续跑，--resume 直接拒绝（Dot 2026-12-25）。"""
        def start(level, *args):
            ex = SimpleNamespace(axis=SimpleNamespace(level_id=level), info={}, s=None, resume_file=None, inp=mock.Mock(),
                                 run=lambda count=None: {"result": "完成"})
            logs, stop = [], mock.Mock()
            with mock.patch.object(cli, "build_run", return_value=(ex, lambda: None)), mock.patch.object(cli, "_find_window", return_value=1), \
                    mock.patch.object(cli, "work_dir", return_value=self.folder), mock.patch.object(cli, "start_stop_watcher"), \
                    mock.patch.object(winapi, "bring_to_front"), mock.patch.object(cli, "cmd_run") as run:
                cli.main(["run", "x", "--live", *args])
                a = run.call_args.args[0]
                a.session = None
                cli._run_body(a, "live", logs.append, mock.Mock(), self.folder / "r.json", stop)
            return ex.resume_file, "".join(map(str, logs))
        for args in (["--stop-at", "2"], ["--exit-at-pause"], ["--from", "2", "--resume"]):
            self.assertEqual(start("level_crisis_v2_05-01", *args)[0], self.folder / "checkpoint.json")
        for args in (["--stop-at", "2"], ["--exit-at-pause"]):
            file, text = start("level_main_01-07", *args)
            self.assertIsNone(file)
            self.assertIn("不能用 --resume", text)
        self.assertNotIn("--resume", start("level_main_01-07")[1])
        with self.assertRaisesRegex(SystemExit, "只能用在涤墨"):
            start("level_main_01-07", "--from", "2", "--resume")

    def test_a_stop_without_a_save_does_not_promise_one(self):
        def live(ex):
            ex.resume_file, ex.info["mode"] = None, "live"
        rep = self.play(stop_at=2, prepare=live)
        self.assertEqual(rep["end"], "checkpoint", rep["result"])
        self.assertIn("不能续跑", rep["result"])
        self.assertNotIn("--resume", rep["result"])
        self.assertFalse(self.save.exists())

    def test_joined_in_the_middle_without_a_seal_bar_does_nothing(self):
        """费用条每格一样：半路接上时读数总在头 30 帧，不能当成刚开局。"""
        latest = self.game.latest
        self.game.latest = lambda: replace(latest(), source="cost_bar", note="joined_midway", flaky=True)
        rep = self.play(count=1)
        self.assertEqual((rep["end"], rep["groups"]), ("missed", []), rep["result"])
        self.assertIn("半路接上", rep["result"])

    def test_wait_for_an_empty_cost_bar_to_be_identified_before_locking(self):
        # 启动时正好在一费开头，画面卡住约 0.25 秒，比运行中锁定读数的 0.1 秒长。
        latest = self.game.latest
        start = self.game.t0 + 1.3

        def read():
            r = latest()
            if r.frame is None:
                return r
            joined = r.t >= start
            return replace(r, paused=False if not joined else r.paused, source="cost_bar", flaky=joined,
                           note="joined_midway" if joined else "checking_opening")

        self.game.latest = read
        rep = self.play(count=1)
        self.assertEqual((rep["end"], rep["groups"]), ("missed", []), rep["result"])
        self.assertEqual(len(self.game.hist), 1)

    def test_frames_taken_from_real_time_are_said_once(self):
        latest = self.game.latest

        def read():
            r = latest()
            return replace(r, source="cost_bar", note="estimated", flaky=True) if r.frame and r.frame > 40 else replace(r, source="cost_bar")
        self.game.latest = read
        rep = self.play(count=1)
        self.assertEqual(rep["result"], "完成")
        self.assertEqual(sum("按时间推的" in str(x) for x in self.logs), 1)
        self.assertTrue(any("回费速度" in str(x) for x in self.logs))
        self.assertFalse(any("整格费用（30 帧）" in str(x) for x in self.logs))
        self.assertEqual(rep["info"]["estimated_at"], 41)

    def test_an_operator_that_speeds_up_a_slow_contract_is_said_once(self):
        latest = self.game.latest

        def read():
            r = latest()
            return replace(r, source="cost_bar", note="estimated_boost", flaky=True) if r.frame and r.frame > 40 else replace(r, source="cost_bar")
        self.game.latest = read
        rep = self.play(count=1)
        self.assertEqual((rep["result"], rep["info"]["boost_at"]), ("完成", 41))
        self.assertEqual(sum("忍冬加速" in str(x) for x in self.logs), 1)
        self.assertNotIn("estimated_at", rep["info"])

    def test_stop_then_resume_does_the_untouched_group_once(self):
        first = self.play(stop_at=2)
        self.assertEqual(first["end"], "checkpoint")
        rep = self.play(start_group=1, resume=True, exit_at_pause=True)
        self.assertEqual(rep["end"], "checkpoint", rep["result"])
        self.assertEqual([g["group"] for g in rep["groups"]], [2])
        self.assertEqual(len(rep["groups"][0]["steps"]), 2)
        last = self.play(start_group=2, resume=True)
        self.assertEqual(last["result"], "完成")
        self.assertEqual([g["group"] for g in last["groups"]], [3, 4, 5])
        self.assertFalse(self.save.exists())

    def wrap(self, frames):
        latest = self.game.latest

        def read():
            r = latest()
            return replace(r, frame=r.frame - frames) if r.frame is not None else r
        self.game.latest = read

    def test_two_resumes_keep_original_offset_and_absolute_frame(self):
        self.path.write_text("卡栏: 伊内丝\n偏移: 2\n90 部署 伊内丝 D5 右\n2395 暂停\n"
                             "2409 技能 D5\n4090 暂停\n4300 技能 D5\n", encoding="utf-8")
        first = self.play(exit_at_pause=True, frame_offset=3)
        self.assertEqual(first["info"]["checkpoint"]["frame"], 2400)
        self.wrap(2400)
        mid = self.play(start_group=2, resume=True, exit_at_pause=True, frame_offset=3)
        self.assertEqual(mid["end"], "checkpoint", mid["result"])
        self.assertEqual(mid["info"]["clock_wrap_shift"], 2400)
        self.assertEqual(mid["settings"]["frame_offset"], 3)
        self.assertEqual(mid["groups"][0]["target"], 14)
        self.assertGreater(mid["groups"][0]["steps_taken"], 0)
        self.assertEqual(mid["info"]["checkpoint"]["frame"], self.game.latest().frame + 2400)
        self.wrap(1200)
        last = self.play(start_group=4, resume=True, frame_offset=3)
        self.assertEqual(last["result"], "完成", last["result"])
        self.assertEqual(last["info"]["clock_wrap_shift"], 3600)
        self.assertIn(int(self.game._frame_at(self.vt.now)[0]), range(4305, 4308))

    def test_far_target_resumes_from_exact_cycle_boundary(self):
        self.path.write_text("卡栏: 伊内丝\n90 部署 伊内丝 D5 右\n2400 暂停\n2700 技能 D5\n", encoding="utf-8")
        first = self.play(exit_at_pause=True)
        self.assertEqual(first["info"]["checkpoint"]["frame"], 2400)
        self.wrap(2400)
        last = self.play(start_group=2, resume=True)
        self.assertEqual(last["result"], "完成")
        self.assertIn(int(self.game._frame_at(self.vt.now)[0]), range(2700, 2703))

    def test_resume_allows_only_the_configured_lateness(self):
        self.play(stop_at=2)
        d = json.loads(self.save.read_text(encoding="utf-8"))
        d["frame"] += 1
        self.save.write_text(json.dumps(d), encoding="utf-8")
        self.wrap(-1)
        self.refused(start=1, max_late=0)
        rep = self.play(start_group=1, max_late=1, resume=True, exit_at_pause=True)
        self.assertEqual(rep["end"], "checkpoint", rep["result"])
        self.assertEqual(rep["groups"][0]["at"], 283)

    def test_templates_pose_and_ledger_survive(self):
        template = np.tile([1 / 16, -1 / 16], 128)

        def prepare(ex):
            ex.learned = True
            ex.cards.cw, ex.cards.cw_full, ex.cards.n_learned = 160.1, True, 2
            ex.cards.templates = {ex.axis.bar[0]: template}
            ex.side_pose = executor.CAM.side_pose_guesses(ex.stage, *ex.size)[0]
            ex.side_accepted = True

        self.play(exit_at_pause=True, prepare=prepare)
        pose = self.ex.side_pose
        rep = self.play(start_group=2, resume=True, count=1)
        self.assertEqual(rep["result"], "完成")
        self.assertEqual(self.ex.side_pose, pose)
        self.assertTrue(self.ex.learned and self.ex.side_accepted)
        self.assertEqual(self.ex.bar.deployed, set(self.ex.axis.bar))
        np.testing.assert_allclose(self.ex.cards.templates[self.ex.axis.bar[0]], template)

    def refused(self, start=2, **options):
        history = list(self.game.hist)
        rep = self.play(start_group=start, resume=True, **options)
        self.assertTrue(rep["result"].startswith("停止"), rep["result"])
        self.assertFalse(self.ex.inp.records)
        self.assertEqual(self.game.hist, history)
        self.assertFalse(rep["groups"])

    def test_missing_corrupt_or_mismatched_save_never_sends_input(self):
        self.play(exit_at_pause=True)
        data = json.loads(self.save.read_text(encoding="utf-8"))
        self.refused(start=3)
        self.refused(pid=57)
        self.refused(frame_offset=1)
        self.refused(ui_percent=100)
        self.refused(server="jp")
        self.refused(simple=True)
        for bad in ("{", "[]", "{}", "null", json.dumps(dict(data, frame="282")),
                    json.dumps(dict(data, frame=2682)), json.dumps(dict(data, side_pose={"x": 1})),
                    json.dumps(dict(data, cards={"templates": {"x": [0]}}))):
            self.save.write_text(bad, encoding="utf-8")
            self.refused()
        self.save.unlink()
        self.refused()

    def test_same_path_changed_axis_rejected(self):
        self.play(exit_at_pause=True)
        content = self.path.read_text(encoding="utf-8")
        self.path.write_text(content + "# 另一份\n", encoding="utf-8")
        self.refused()

    def test_replaced_while_waiting_for_focus_is_left_alone(self):
        self.play(exit_at_pause=True)

        def changed(_trigger):
            self.save.write_text("其他文件", encoding="utf-8")

        with mock.patch.object(executor.Executor, "_wait_foreground", side_effect=changed):
            self.refused()
        self.assertEqual(self.save.read_text(encoding="utf-8"), "其他文件")

    def test_lost_pause_at_last_check(self):
        self.play(exit_at_pause=True)
        real = self.game.latest

        def moved(_trigger):
            self.game.latest = lambda: replace(real(), paused=False)

        with mock.patch.object(executor.Executor, "_wait_foreground", side_effect=moved):
            self.refused()
        self.assertTrue(self.save.is_file())

    def test_feedback_does_not_include_saved_cards(self):
        logs = self.folder / "logs"
        logs.mkdir()
        path = logs / "run-20261209-123456-live.json"

        def prepare(ex):
            ex.report_path = path
            ex.learned = True
            ex.cards.cw, ex.cards.n_learned = 160.1, 2
            ex.cards.templates = {ex.axis.bar[0]: np.tile([1 / 16, -1 / 16], 128)}

        self.play(exit_at_pause=True, prepare=prepare)
        self.assertIn('"templates"', self.save.read_text(encoding="utf-8"))
        with zipfile.ZipFile(feedback.pack(self.folder)["zip"]) as z:
            self.assertIn("logs/" + path.name, z.namelist())
            self.assertFalse(any(n.endswith("checkpoint.json") for n in z.namelist()))
            self.assertFalse(any(b'"templates"' in z.read(n) for n in z.namelist()))

    def test_unrelated_work_file_is_never_overwritten(self):
        self.save.write_text("原文件", encoding="utf-8")
        rep = self.play(exit_at_pause=True)
        self.assertNotEqual(rep["end"], "checkpoint")
        self.assertEqual(self.save.read_text(encoding="utf-8"), "原文件")

    def test_clock_must_confirm_pause_at_same_seal_frame(self):
        self.play(exit_at_pause=True)
        real = self.game.latest
        for change in (dict(paused=False), dict(source="costbar_fallback"), dict(source="orange_frozen"),
                       dict(frame=real().frame + 1), dict(in_battle=False, frame=None, source="idle")):
            with self.subTest(change=change):
                self.game.latest = lambda: replace(real(), **change)
                self.refused()

    def test_save_failure_is_not_exit_three(self):
        self.save.mkdir()
        rep = self.play(exit_at_pause=True)
        self.assertNotEqual(rep["end"], "checkpoint")
        self.assertIn("存档", rep["result"])
        self.assertTrue(self.game.latest().paused)

    def test_without_resume_never_uses_save(self):
        self.path.write_text("卡栏: 伊内丝\n90 部署 伊内丝 D5 右\n2600 暂停\n2700 技能 D5\n", encoding="utf-8")
        self.play(exit_at_pause=True)
        self.wrap(2400)
        rep = self.play(start_group=2)
        self.assertIn("1200 帧的整数倍", rep["result"])
        self.assertTrue(self.save.exists())

    def test_a_missed_deployment_is_never_taken_as_done(self):
        self.vt.sleep(8)
        rep = self.play()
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
