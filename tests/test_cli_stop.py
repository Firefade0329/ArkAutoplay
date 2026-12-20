"""命令行停止文件只发急停信号，不能删文件或影响键鼠急停。"""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from arkautoplay import cli


class StopFile(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.file = self.root / "STOP"
        self.enterContext(mock.patch.object(cli, "chosen_server", return_value="auto"))

    def test_existing_file_blocks_start_and_is_never_removed(self):
        self.file.write_text("保留", encoding="utf-8")
        with mock.patch.object(cli, "work_dir", return_value=self.root), mock.patch.object(cli, "build_run") as build, \
                mock.patch("builtins.print"), self.assertRaisesRegex(SystemExit, "停止文件"):
            cli.main(["run", "x.txt", "--dry", "--stop-file"])
        build.assert_not_called()
        self.assertEqual(self.file.read_text(encoding="utf-8"), "保留")

    def test_stop_during_run_goes_through_cleanup(self):
        stop_file = self.root / "自己指定的文件"
        done = mock.Mock()

        def build(axis, mode, settings, log, status, stop, *args, **kwargs):
            def run(count):
                self.assertFalse(stop.is_set())
                stop_file.touch()
                self.assertTrue(stop.wait(2))
                return {"result": "停止", "end": "user"}
            return mock.Mock(run=run), done

        with mock.patch.object(cli, "work_dir", return_value=self.root), mock.patch.object(cli, "build_run", build), \
                mock.patch("builtins.print"):
            self.assertEqual(cli.main(["run", "x.txt", "--dry", "--stop-file", str(stop_file)]), 1)
        done.assert_called_once()
        self.assertTrue(stop_file.is_file())
        self.assertIn("停止文件", next(self.root.glob("run-*.txt")).read_text(encoding="utf-8"))

    def test_stat_error_does_not_allow_start(self):
        with mock.patch.object(Path, "lstat", side_effect=PermissionError()), self.assertRaisesRegex(SystemExit, "停止文件"):
            cli.watch_stop_file(self.file, threading.Event(), lambda _: None)

    def test_no_flag_ignores_stop_file(self):
        self.file.touch()
        with mock.patch.object(cli, "work_dir", return_value=self.root), mock.patch("builtins.print"), \
                mock.patch.object(cli, "build_run", return_value=(mock.Mock(run=lambda count: {"result": "完成"}), lambda: None)):
            self.assertEqual(cli.main(["run", "x.txt", "--dry"]), 0)
