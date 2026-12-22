"""代理只接收本机测试指令。所有执行都用记录函数，禁止真实输入。"""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from arkautoplay import cli, winapi


class Agent(unittest.TestCase):
    def setUp(self):
        from arkautoplay import agent
        self.agent = agent
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = Path(d.name) / "agent"
        self.axes = self.folder / "axes"
        self.axes.mkdir(parents=True)
        self.axis = self.axes / "轴.txt"
        self.axis.write_text("卡栏: 伊内丝\n6 暂停\n", encoding="utf-8")
        self.stop = threading.Event()
        self.calls = []
        self.enterContext(mock.patch.object(winapi, "window_pid", return_value=34))
        self.enterContext(mock.patch("builtins.print"))
        self.session = agent.Session(self.folder, 12, self.stop)
        self.run = {"do": "run", "axis": "轴.txt"}

    def put(self, name, cmd):
        p = self.folder / ("cmd-" + name + ".json")
        p.write_text(json.dumps(cmd, ensure_ascii=False), encoding="utf-8")
        return p

    def request(self, cmd, code=0):
        def fake(argv):
            self.calls.append(argv)
            return code
        self.put("1", cmd)
        return self.session.handle(fake)

    def test_run_flags_and_exit_code(self):
        self.assertEqual(self.request(dict(self.run, resume=True, **{"from": 3}, stop_at=6, slow_drag=True), 3), 3)
        argv, = self.calls
        for word in ("--live", "--resume", "--from", "3", "--stop-at", "6", "--slow-drag"):
            self.assertIn(word, argv)
        self.assertTrue((self.folder / "cmd-1.done").is_file())
        events = (self.folder / "events.jsonl").read_text(encoding="utf-8")
        self.assertEqual(json.loads(events.splitlines()[-1])["exit"], 3)
        self.assertNotIn(str(self.folder), events)

    def test_restart_from_start(self):
        self.request(dict(self.run, restart=True, exit_at_pause=True))
        self.assertIn("--restart-first", self.calls[0])
        self.assertIn("--exit-at-pause", self.calls[0])

    def test_smart_speed(self):
        self.request(dict(self.run, smart_speed=True, speed_up=90, speed_back=50))
        argv = self.calls[0]
        self.assertIn("--smart-speed", argv)
        self.assertEqual(argv[argv.index("--speed-up") + 1], "90")
        self.assertEqual(argv[argv.index("--speed-back") + 1], "50")
        for cmd in (dict(self.run, smart_speed=1), dict(self.run, speed_up=90), dict(self.run, smart_speed=True, speed_back="50"),
                    dict(self.run, smart_speed=True, speed_up=True), dict(self.run, smart_speed=True, speed_up=0)):
            with self.subTest(cmd=cmd), self.assertRaises(ValueError):
                self.session.argv(cmd, "abc")

    def test_fixed_commands(self):
        for i, cmd in enumerate([{"do":"shot"}, {"do":"clock","seconds":3}, {"do":"restart"}, self.run]):
            self.put(str(i), cmd)
            self.assertEqual(self.session.handle(lambda args: self.calls.append(args) or 0), 0)
        self.assertEqual([a[0] for a in self.calls], ["shot", "clock", "restart", "run"])

    def test_no_silent_parameters_or_paths(self):
        for cmd in (dict(self.run, axis="../轴.txt"), dict(self.run, axis="轴.txt:abc"), dict(self.run, resume=True),
                    dict(self.run, restart=True, **{"from": 2}), dict(self.run, stop_at=True),
                    dict(self.run, **{"from": 2}), dict(self.run, offset=1), {"do":"restart","key":"esc"},
                    {"do":"clock","seconds":60}, {"do":"shot","out":"x.png"}, {"do":"other"}, []):
            with self.subTest(cmd=cmd), self.assertRaises(ValueError):
                self.session.argv(cmd, "abc")

    def test_replaced_or_new_axis(self):
        self.axis.write_text("另一份", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.session.argv(self.run, "a")
        self.axis.with_name("新轴.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.session.argv(dict(self.run, axis="新轴.txt"), "a")

    def test_links_rejected(self):
        os.link(self.axis, self.folder / "link.txt")
        with self.assertRaises(ValueError):
            self.session.argv(self.run, "a")

    def test_start_with_unfinished_request_or_quit_refused(self):
        runner = mock.Mock()
        for name in ("cmd-01.json", "QUIT"):
            p = self.folder / name
            p.touch()
            self.assertNotEqual(self.session.serve(runner), 0)
            self.assertTrue(p.exists())
            p.unlink()
        runner.assert_not_called()

    def test_stop_or_error_disarms_entire_queue(self):
        for code in (1, 3):
            self.calls.clear()
            def runner(argv):
                self.calls.append(argv)
                self.put("later", self.run)
                return code
            with mock.patch.object(self.stop, "wait", side_effect=lambda _: self.put("next"+str(code), self.run) and False):
                self.assertEqual(self.session.serve(runner), code)
            self.assertEqual(len(self.calls), 1)
            self.assertTrue((self.folder / "cmd-later.json").exists())
            (self.folder / "cmd-later.json").unlink()

    def test_no_two_simultaneous_commands(self):
        runner = mock.Mock()
        self.put("first", self.run)
        self.put("later", self.run)
        self.assertNotEqual(self.session.handle(runner), 0)
        runner.assert_not_called()

    def test_rejected_reuse_or_stop(self):
        out = self.folder / "out-1.txt"
        out.write_text("原文", encoding="utf-8")
        self.assertNotEqual(self.request(self.run), 0)
        self.assertFalse(self.calls)
        self.assertEqual(out.read_text(encoding="utf-8"), "原文")

    def test_lost_window_or_stop_never_launches(self):
        runner = mock.Mock()
        self.put("x", self.run)
        with mock.patch.object(winapi, "window_pid", return_value=56):
            self.assertNotEqual(self.session.handle(runner), 0)
        self.stop.set()
        self.assertNotEqual(self.session.handle(runner), 0)
        runner.assert_not_called()

    def test_privilege_and_live_guards_precede_window_or_files(self):
        with mock.patch("builtins.print"), mock.patch.object(cli,"_find_window") as find, \
                mock.patch.object(self.agent, "elevated", return_value=True), mock.patch.object(cli, "work_dir") as work:
            self.assertEqual(cli.main(["agent"]), 2)
            self.assertEqual(cli.main(["agent", "--live"]), 2)
            find.assert_not_called()
            work.assert_not_called()

    def test_dispatch_binds_axis_and_stop_to_one_session(self):
        self.session.controls = ("tc", "p")
        self.session.game_settings = {"keys": {"pauseBattle": "space"}}
        ex = mock.Mock(info={"game_settings": self.session.game_settings})
        ex.run.return_value = {"result": "完成"}
        with mock.patch.object(cli, "work_dir", return_value=self.folder.parent), \
                mock.patch.object(cli, "saved_stop_key", return_value="p"), \
                mock.patch.object(cli, "chosen_server", return_value="tc"), \
                mock.patch.object(cli, "_find_window", side_effect=AssertionError("必须复用已核对的窗口")), \
                mock.patch.object(winapi, "bring_to_front"), mock.patch.object(cli, "start_stop_watcher") as watcher, \
                mock.patch.object(cli, "build_run", return_value=(ex, mock.Mock())) as build:
            argv = self.session.argv(self.run, "1")
            self.assertEqual(cli.main(argv, session=self.session), 0)
            self.assertIs(build.call_args.args[5], self.stop)
            self.assertEqual(build.call_args.kwargs["axis"].sha256, self.session.known[self.axis.name])
            watcher.assert_not_called()
            self.axis.write_text("卡栏: 伊内丝\n8 暂停\n", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "轴已改变"):
                cli.main(argv, session=self.session)
            ex.run.assert_called_once()

    def test_abort_signal_is_shared_during_serve(self):
        self.enterContext(mock.patch.object(self.agent, "elevated", return_value=False))
        self.enterContext(mock.patch.object(cli, "_find_window", return_value=12))
        self.enterContext(mock.patch.object(cli, "work_dir", return_value=self.folder))
        self.enterContext(mock.patch.object(cli, "chosen_server", return_value="tc"))
        self.enterContext(mock.patch.object(cli, "saved_stop_key", return_value="p"))
        self.enterContext(mock.patch.object(cli, "apply_game_settings",
                                           side_effect=lambda s, h, log, info: info.update(game_settings={"keys": {}})))
        watcher = self.enterContext(mock.patch.object(cli, "start_stop_watcher"))

        def stop_active(session, runner):
            self.assertIs(session.stop, watcher.call_args.args[0])
            (self.folder / "QUIT").touch()
            self.assertTrue(session.stop.wait(2))
            return 1
        with mock.patch.object(self.agent.Session, "serve", stop_active):
            self.assertEqual(cli.main(["agent", "--live"]), 1)
        watcher.return_value.stop.assert_called_once()
        self.assertTrue((self.folder / "QUIT").is_file())
