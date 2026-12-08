"""面板：隐藏窗口里载入示例轴、用“离线演练”跑完（不连游戏、不发输入）。"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class PanelDry(unittest.TestCase):
    def test_dry_run_through_panel(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"没有图形界面：{e}")
        root.withdraw()
        import tempfile
        from unittest import mock
        from arkautoplay import panel as P
        from arkautoplay import winapi
        from arkautoplay.paths import DATA
        # 和本机隔开（第四轮审计 F09）：日志和配置写临时目录；不找游戏窗口；急停看门不看真鼠标、真键盘
        # （鼠标正好在左上角或锁屏时会误报急停）
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", lambda *_a: Path(d)), \
                mock.patch.object(P.Panel, "connect", lambda self: None), \
                mock.patch.object(winapi, "cursor_in_corner", lambda px=5: False), \
                mock.patch.object(winapi, "key_pressed", lambda k: False):
            p = P.Panel(root)
            p.v_axis.set(str(DATA / "examples" / "mini.txt"))
            p.v_mode.set("dry")
            p.start()
            t0 = time.time()
            while p.worker is not None and time.time() - t0 < 60:
                root.update()
                time.sleep(0.02)
            root.update()
            text = p.logbox.get("1.0", "end")
            p.close()
        self.assertIn("结果：完成", text)
        self.assertIn("部署 可露希尔 (3,3) 上", text)

    def test_stop_key_field(self):
        """面板改急停键：游戏的键（E）不收、退回原来的；K 能用，看门线程换上并记进配置。配置写到临时目录。"""
        import json
        import tempfile
        from unittest import mock
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"没有图形界面：{e}")
        root.withdraw()
        from arkautoplay import gamesettings as G
        from arkautoplay import panel as P
        g = {"id": "cn", "server": "测试", "keys": dict(G.DEFAULT_KEYS), "source": {}, "keys_from_game": True,
             "all_keys": {"homeKey": "tab"}, "fps": 120, "vsync": False, "notes": [], "ambiguous": None}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", lambda *_a: Path(d)), \
                mock.patch.object(G, "read", lambda hwnd=None, server="auto": g):
            p = P.Panel(root)
            self.assertEqual((p.stop_key, p.hotkey.key), ("p", "p"))
            p.v_stop.set("E")
            self.assertFalse(p.apply_stop_key())
            self.assertEqual((p.v_stop.get(), p.hotkey.key), ("P", "p"))
            p.v_stop.set("k")
            self.assertTrue(p.apply_stop_key())
            self.assertEqual((p.v_stop.get(), p.hotkey.key), ("K", "k"))
            self.assertEqual(json.loads((Path(d) / "panel.json").read_text(encoding="utf-8"))["stop_key"], "k")
            p.close()


if __name__ == "__main__":
    unittest.main()
