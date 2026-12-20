"""命令行重开。只有合成画面、假时钟和记录输入。"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_checkpoints import menu, screenshot
from sim_game import VT
from arkautoplay import cli, executor, inputs, checkpoints, winapi
from arkautoplay.axis import Axis
from arkautoplay.clock import Reading
from arkautoplay.inputs import Abort


class Restart(unittest.TestCase):
    def setUp(self):
        self.t = VT()
        for m in (executor, checkpoints):
            self.enterContext(mock.patch.object(m, "time", self.t))
        from arkautoplay import restart
        self.retry = restart.perform
        self.enterContext(mock.patch.object(restart, "time", self.t))
        self.battle, self.menu = screenshot(), menu()
        self.steps = []
        self.old = 1220
        self.idle = 4
        self.new = 2
        self.t_click = None
        self.foreground = self.enterContext(mock.patch.object(winapi, "foreground", return_value=12))
        self.pid = self.enterContext(mock.patch.object(winapi, "window_pid", return_value=81))
        self.enterContext(mock.patch.object(winapi, "client_rect", return_value=(0, 0, 1920, 1080)))
        inp = mock.Mock(hwnd=12)
        inp.click.side_effect = self.click
        inp.key.side_effect = lambda k: self.steps.append(k)
        inp.stuck.return_value = []
        clock = SimpleNamespace(latest=self.latest, ui_scaler=lambda: 0.9)
        self.ex = executor.Executor(Axis([]), None, clock, inp, size=(1920, 1080), log=lambda *_: None)
        self.ex.grab_menu = lambda: self.menu if self.steps else self.battle

    def click(self, x, y):
        if self.steps:
            self.t_click = self.t.now
        self.steps.append((x, y))

    def latest(self):
        now = self.t.now
        if not self.steps:
            return Reading(self.old, True, True, "orange_seal", now)
        if self.t_click is None or now < self.t_click + self.idle:
            return Reading(None, False, False, "idle", now)
        if now < self.t_click + self.idle + 1.2:
            return Reading(0, True, True, "costbar_fallback", now)
        return Reading(self.new, False, True, "orange_seal", now)

    def test_gear_two_fresh_menu_screens_then_new_seal(self):
        self.assertEqual(self.retry(self.ex), 2)
        self.assertEqual(self.steps, [(107, 71), (960, 504)])
        self.assertGreater(self.t.now - self.t_click, 5)

    def test_confirmed_v_key_only_once(self):
        self.ex.info["menu_v"] = True
        self.retry(self.ex)
        self.assertEqual(self.steps, ["v", (960, 504)])

    def test_return_to_old_lap_never_qualifies_as_restart(self):
        self.idle = 0
        self.new = 20
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertEqual(len(self.steps), 2)

    def test_too_late_to_verify_opening(self):
        self.new = 22
        with self.assertRaises(Abort):
            self.retry(self.ex)

    def test_ambiguous_old_lap_is_not_restarted(self):
        self.old = 2401
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertFalse(self.steps)

    def test_no_click_with_unrecognised_gear_or_menu(self):
        self.ex.grab_menu = lambda: self.menu
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertFalse(self.steps)
        self.ex.grab_menu = lambda: self.battle
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertEqual(self.steps, [(107, 71)])

    def test_focus_lost_after_gear(self):
        self.ex.inp.click.side_effect = lambda *p: (self.steps.append(p), self.foreground.configure_mock(return_value=22))
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertEqual(len(self.steps), 1)

    def test_stop_while_waiting_never_starts_a_run(self):
        def stop(*p):
            self.click(*p)
            if self.t_click:
                self.ex.stop_event.set()
        self.ex.inp.click.side_effect = stop
        with self.assertRaises(Abort) as e:
            self.retry(self.ex)
        self.assertEqual(e.exception.code, "user")

    def test_interrupted_click_releases_input(self):
        self.ex.inp.click.side_effect = KeyboardInterrupt
        self.ex.inp.stuck.return_value = ["鼠标左键"]
        self.ex.inp._release.return_value = []
        with self.assertRaises(KeyboardInterrupt):
            self.retry(self.ex)
        self.ex.inp._release.assert_called_once()

    def test_recheck_before_opening_when_axis_changes(self):
        with self.assertRaises(Abort):
            self.retry(self.ex, allowed=lambda: False)
        self.assertFalse(self.steps)

    def test_restart_does_not_pollute_the_first_seal_of_new_game(self):
        self.retry(self.ex)
        self.assertFalse(self.ex._seal_seen)
        self.ex.s.again = True
        self.ex._wait_battle()
        self.assertEqual(self.ex._seal_first, self.new)

    def test_lost_new_game_cannot_arm_the_next_one(self):
        self.retry(self.ex)
        self.ex.s.again = True
        self.t_click = self.t.now
        with self.assertRaisesRegex(Abort, "开局"):
            self.ex._wait_battle()

    def test_end_to_end_dispatch_with_no_real_backend(self):
        from arkautoplay import restart
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "work_dir", return_value=Path(d)), \
                mock.patch.object(cli, "chosen_server", return_value="tc"), mock.patch("builtins.print"), \
                mock.patch.object(cli, "_find_window", return_value=12), mock.patch.object(winapi, "bring_to_front"), \
                mock.patch.object(cli, "start_stop_watcher"), mock.patch.object(restart, "perform") as do, \
                mock.patch.object(cli, "build_run", return_value=(self.ex, mock.Mock())), \
                mock.patch.object(self.ex, "run", return_value={"result": "完成"}) as run:
            self.assertEqual(cli.main(["restart", "--live"]), 0)
            run.assert_not_called()
            do.side_effect = Abort("没有确认新局")
            self.assertEqual(cli.main(["run", "x", "--live", "--restart-first"]), 1)
            run.assert_not_called()
            do.side_effect = None
            self.assertEqual(cli.main(["run", "x", "--live", "--restart-first"]), 0)
            run.assert_called_once()


class RestartArgs(unittest.TestCase):
    def test_requires_explicit_live(self):
        with mock.patch.object(cli, "_find_window") as lookup, mock.patch("builtins.print"):
            self.assertEqual(cli.main(["restart"]), 2)
            lookup.assert_not_called()

    def test_reject_conflicting_args(self):
        with mock.patch.object(cli, "cmd_run") as call, mock.patch.object(cli, "chosen_server", return_value="auto"), \
                mock.patch.object(cli, "saved_stop_key", return_value="p"):
            for flags in ([], ["--dry"], ["--live", "--from", "2"], ["--live", "--resume"], ["--live", "--clock", "http"]):
                with self.subTest(flags=flags), self.assertRaisesRegex(SystemExit, "--restart-first"):
                    cli.main(["run", "x", "--restart-first"] + flags)
                    cli.settings_from(call.call_args.args[0])
            cli.main(["run", "x", "--restart-first", "--live"])
            self.assertTrue(cli.settings_from(call.call_args.args[0]).no_skip)
