"""游戏设置（注册表里的 PlayerPrefs）解析：按键 keyId → 键名、帧率。用样例文本，不读本机注册表。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arkautoplay import gamesettings as G  # noqa: E402
from arkautoplay import winapi  # noqa: E402


class Parse(unittest.TestCase):
    def test_keys(self):
        text = ('{"pauseBattle":{"keyId":"keySpace"},"releaseSkill":{"keyId":"alphaE"},"retreatChar":{"keyId":"alphaQ"},'
                '"changeSpeed":{"keyId":""},"homeKey":{"keyId":"keyTab"},"x":{"keyId":"mouseLeft"}}')
        k = G.parse_keys(text)
        self.assertEqual(k["pauseBattle"], "space")
        self.assertEqual(k["releaseSkill"], "e")
        self.assertEqual(k["retreatChar"], "q")
        self.assertEqual(k["changeSpeed"], "")                  # 游戏里清空了
        self.assertIsNone(k["x"])                               # 鼠标键认不出
        for name in ("space", "e", "q", "tab"):
            self.assertIn(name, winapi.VK)

    def test_key_names(self):
        self.assertEqual(G.key_name("keyF5"), "f5")
        self.assertEqual(G.key_name("alpha3"), "3")
        self.assertEqual(G.key_name("keypad3"), "num3")
        self.assertEqual(G.key_name("keyEsc"), "esc")
        self.assertIsNone(G.key_name("mouse0"))
        for n in ("f5", "3", "num3", "esc"):
            self.assertIn(n, winapi.VK)

    def test_touch_struct_layout(self):
        import ctypes
        T, P = winapi.POINTER_TOUCH_INFO, winapi.POINTER_INFO
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(T), 144)
            self.assertEqual((P.pointerFlags.offset, P.ptPixelLocation.offset), (12, 32))
            self.assertEqual((T.touchMask.offset, T.rcContact.offset, T.orientation.offset, T.pressure.offset), (100, 104, 136, 140))

    def test_fps(self):
        self.assertEqual(G.parse_fps('{"fpsStrategy":2,"enableVSync":0}'), (120, False))
        self.assertEqual(G.parse_fps('{"fpsStrategy":1,"enableVSync":1}'), (60, True))
        self.assertEqual(G.parse_fps('{"fpsStrategy":0}'), (30, False))

    def test_nested_sections(self):
        """真机注册表里按键是按玩法分节嵌套的（normalBattle、arkvent、autoChess…），每一节的键都要读到。"""
        text = ('{"default":{},"normalBattle":{"changeSpeed":{"keyId":"alphaF"},"pauseBattle":{"keyId":"keySpace"},'
                '"battleLeftPopup":{"keyId":"alphaV"}},"normalFunc":{"homeKey":{"keyId":"keyTab"}},'
                '"arkvent":{"arkventMoveForward":{"keyId":"alphaW"},"arkventSwitchSpeed":{"keyId":"keyShift"}}}')
        k = G.parse_keys(text)
        self.assertEqual((k["changeSpeed"], k["pauseBattle"], k["battleLeftPopup"], k["homeKey"], k["arkventMoveForward"]),
                         ("f", "space", "v", "tab", "w"))


class UiScale(unittest.TestCase):
    def test_ui_scale_is_read_from_the_same_setting(self):
        from arkautoplay.gamesettings import parse_ui
        for text, want in (('{"fpsStrategy": 2, "uiScaler": 0.0}', 0.9), ('{"uiScaler":1.0}', 1.0), ('{"uiScaler": 0.5}', 0.95),
                           ('{"fpsStrategy": 2}', None), ("", None), (None, None)):
            self.assertEqual(parse_ui(text), want, text)


class StopKey(unittest.TestCase):
    def setUp(self):
        from arkautoplay.executor import Settings
        self.s = Settings()
        self.game = {"pauseBattle": "space", "releaseSkill": "e", "retreatChar": "q", "changeSpeed": "f",
                     "battleLeftPopup": "v", "homeKey": "tab", "arkventMoveForward": "w"}

    def problem(self, key):
        from arkautoplay.cli import stop_key_problem
        return stop_key_problem(key, self.s, self.game)

    def test_allowed(self):
        for k in ("p", "P", " p ", "k", "f12", "F8", "7", "pause"):
            self.assertIsNone(self.problem(k), k)

    def test_collisions(self):
        for k in ("e", "q", "space", "f", "v", "tab", "w"):          # 游戏绑的键
            self.assertIsNotNone(self.problem(k), k)
        self.s.skill_key = "r"                                       # 程序要按的键（这里假装技能改成了 R）
        self.assertIn("程序自己要按", self.problem("r"))

    def test_run_refuses_colliding_stop_key(self):
        from unittest import mock
        from arkautoplay import cli
        g = {"server": "测试", "keys": {"pauseBattle": "space", "releaseSkill": "e", "retreatChar": "q", "changeSpeed": "f"},
             "keys_from_game": True, "all_keys": {"homeKey": "tab", "someOtherMode": "p"}, "fps": 120, "vsync": False, "notes": []}
        with mock.patch.object(G, "read", lambda hwnd=None, server="auto": g):
            self.s.stop_key = "p"
            with self.assertRaises(SystemExit) as cm:
                cli.apply_game_settings(self.s, None, lambda *_: None)
            self.assertIn("someOtherMode", str(cm.exception))
            self.s.stop_key = " K "
            cli.apply_game_settings(self.s, None, lambda *_: None)
            self.assertEqual(self.s.stop_key, "k")

    def test_bad_names(self):
        for k in ("", "esc", "enter", "lshift", "ctrl", "zz", "f13", "鼠标"):
            self.assertIsNotNone(self.problem(k), k)


class Watcher(unittest.TestCase):
    """急停看门：只在 armed 时管；急停键只在 focus 的窗口在前台时算；鼠标甩到左上角不看前台。"""

    def check(self, pressed=False, corner=False, fg=1, armed=True, focus=(1, 2)):
        import threading
        from unittest import mock
        w = winapi.StopWatcher(threading.Event(), key="p", armed=lambda: armed, focus=(lambda: set(focus)) if focus else None)
        with mock.patch.object(winapi, "key_pressed", lambda name: pressed and name == "p"), \
                mock.patch.object(winapi, "cursor_in_corner", lambda px=5: corner), \
                mock.patch.object(winapi, "foreground", lambda: fg):
            return w.check()

    def test_rules(self):
        self.assertEqual(self.check(), "")
        self.assertIn("P", self.check(pressed=True))
        self.assertEqual(self.check(pressed=True, fg=99), "")                 # 别的窗口在前台：打字不算
        self.assertIn("左上角", self.check(corner=True, fg=99))
        self.assertEqual(self.check(pressed=True, corner=True, armed=False), "")  # 面板空闲：都不管
        self.assertIn("P", self.check(pressed=True, fg=99, focus=None))       # 不限前台

    def test_unknown_key_is_harmless(self):
        self.assertFalse(winapi.key_pressed("not-a-key"))

    def test_watcher_only_reads_keyboard(self):
        """看门线程只读键盘状态，绝不发键：把发送函数换成会报错的，check 照样能跑完。"""
        import threading
        from unittest import mock

        def boom(*_a, **_k):
            raise AssertionError("急停看门发了输入")
        w = winapi.StopWatcher(threading.Event(), key="p")
        with mock.patch.object(winapi, "key_down", boom), mock.patch.object(winapi, "key_up", boom), \
                mock.patch.object(winapi, "_send", boom), mock.patch.object(winapi, "cursor_in_corner", lambda px=5: False):
            w.check()


class NoShadowing(unittest.TestCase):
    def test_no_duplicate_top_level_names(self):
        """同一个模块里两个顶层函数 / 类同名时，后一个会悄悄覆盖前一个（856e33f 的急停键就是这么坏的）。"""
        import ast
        src = Path(__file__).resolve().parents[1] / "src" / "arkautoplay"
        bad = []
        for p in sorted(src.glob("*.py")):
            seen = {}
            for node in ast.parse(p.read_text(encoding="utf-8")).body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    if node.name in seen:
                        bad.append(f"{p.name}: {node.name}（第 {seen[node.name]} 行和第 {node.lineno} 行）")
                    seen[node.name] = node.lineno
        self.assertEqual(bad, [])


class ServerFromTheRuler(unittest.TestCase):
    """区服只记一份，记在费用尺那里（用户 2026-12-18）：面板“区服”读写的、命令行跑的，都是费用尺 settings.json 里那一份。"""

    def setUp(self):
        import os
        import tempfile
        from unittest import mock
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        self.enterContext(mock.patch.dict(os.environ, ARK_COSTRULER_SETTINGS=str(self.path)))

    def test_not_chosen_is_auto(self):
        self.assertEqual(G.chosen_server(), "auto")
        self.path.write_text("not json", encoding="utf-8")
        self.assertEqual(G.chosen_server(), "auto")

    def test_chosen_in_the_ruler_is_used(self):
        import json
        for sid in G.SERVER_IDS:
            G.choose_server(sid)
            self.assertEqual(G.chosen_server(), sid)
            self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["server"], sid)   # 写的就是费用尺那份
        G.choose_server("auto")
        self.assertEqual(G.chosen_server(), "auto")
        self.assertIsNone(json.loads(self.path.read_text(encoding="utf-8"))["server"])

    def test_cli_server_overrides_only_one_run(self):
        from unittest import mock
        from arkautoplay import cli
        G.choose_server("jp")
        with mock.patch.object(cli, "cmd_run") as run, mock.patch.object(cli, "work_dir", return_value=self.path.parent):
            cli.main(["run", "test.txt", "--dry", "--server", "tc"])
            self.assertEqual(cli.settings_from(run.call_args.args[0]).server, "tc")
            cli.main(["run", "test.txt", "--dry"])
            self.assertEqual(cli.settings_from(run.call_args.args[0]).server, "jp")
        self.assertEqual(G.chosen_server(), "jp")

    def test_every_server_here_can_be_chosen_in_the_ruler(self):
        from ark_costruler.server import SERVER_IDS
        self.assertEqual(set(G.SERVER_IDS), set(SERVER_IDS))

    def test_window_of_another_server_is_warned_about(self):
        from unittest import mock
        with mock.patch.object(winapi, "window_title", return_value="アークナイツ"):
            self.assertIn("日服", G.window_server_warning("en", 1))
            self.assertIsNone(G.window_server_warning("jp", 1))
        with mock.patch.object(winapi, "window_title", return_value="明日方舟"):
            self.assertIsNone(G.window_server_warning("en", 1))           # 认不出是哪个区服：不说
        self.assertIsNone(G.window_server_warning("en", None))


if __name__ == "__main__":
    unittest.main()
