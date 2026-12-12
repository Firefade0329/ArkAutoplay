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

    def test_runs_the_axis_it_checked_even_if_the_file_changes_before_the_run(self):
        """Dot 2026-12-12：点“开始”时先读轴、检查、等人确认，以前真正开跑时又按路径重读一遍；这中间（确认框开着的时候）
        文件被另存成另一条合法的轴，跑的就是没检查、没确认过的那条。现在跑检查过的那一份。"""
        import tempfile
        from unittest import mock
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"没有图形界面：{e}")
        root.withdraw()
        from arkautoplay import panel as P
        from arkautoplay import winapi
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", lambda *_a: Path(d)), \
                mock.patch.object(P.Panel, "connect", lambda self: None), \
                mock.patch.object(winapi, "cursor_in_corner", lambda px=5: False), \
                mock.patch.object(winapi, "key_pressed", lambda k: False):
            axis = Path(d) / "轴.txt"
            axis.write_text("卡栏: 伊内丝\n6 部署 伊内丝 4,3 右\n", encoding="utf-8")

            def resaved(self):                                   # 检查之后、开跑之前：同一路径存成了另一条轴
                axis.write_text("卡栏: 伊内丝\n6 部署 伊内丝 4,3 上\n", encoding="utf-8")
                return True
            with mock.patch.object(P.Panel, "apply_stop_key", resaved):
                p = P.Panel(root)
                p.v_axis.set(str(axis))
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
        self.assertIn("部署 伊内丝 (4,3) 右", text)
        self.assertNotIn("部署 伊内丝 (4,3) 上", text)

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

    def test_pack_logs_button(self):
        """面板的“打包日志”（用户 2026-12-09：不敲命令也能把日志发回来）：跑一次离线演练，点按钮，得到一个 zip，
        里面有这次的日志、轴和说明；点取消不打包；还没跑过时只说一句。不弹真的对话框、不开资源管理器。"""
        import tempfile
        import zipfile
        from tkinter import simpledialog
        from unittest import mock
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"没有图形界面：{e}")
        root.withdraw()
        from arkautoplay import panel as P
        from arkautoplay import winapi
        from arkautoplay.paths import DATA

        def work(d):
            def f(*sub):
                p = Path(d).joinpath(*sub)
                p.mkdir(parents=True, exist_ok=True)
                return p
            return f
        revealed = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", work(d)), \
                mock.patch.object(P.Panel, "connect", lambda self: None), \
                mock.patch.object(P.Panel, "_reveal", staticmethod(revealed.append)), \
                mock.patch.object(winapi, "cursor_in_corner", lambda px=5: False), \
                mock.patch.object(winapi, "key_pressed", lambda k: False):
            p = P.Panel(root)

            def shown():                                                           # 日志是排队显示的：让界面转几圈再读
                for _ in range(10):
                    root.update()
                    time.sleep(0.02)
                return p.logbox.get("1.0", "end")
            with mock.patch.object(simpledialog, "askstring", return_value=""):
                self.assertIsNone(p.pack_logs())                                   # 还没跑过
            self.assertIn("还没有运行日志", shown())
            p.v_axis.set(str(DATA / "examples" / "mini.txt"))
            p.v_mode.set("dry")
            p.start()
            with mock.patch.object(simpledialog, "askstring", side_effect=AssertionError("正在跑时不该弹框")):
                self.assertIsNone(p.pack_logs())                                   # 正在跑：不打包
            t0 = time.time()
            while p.worker is not None and time.time() - t0 < 60:
                root.update()
                time.sleep(0.02)
            root.update()
            with mock.patch.object(simpledialog, "askstring", return_value=None):  # 点了取消
                self.assertIsNone(p.pack_logs())
            self.assertEqual(revealed, [])
            with mock.patch.object(simpledialog, "askstring", return_value=" 第 2 组技能没开 "):
                z = p.pack_logs()
            self.assertEqual(revealed, [z])
            with zipfile.ZipFile(z) as f:
                names = f.namelist()
                note = f.read("说明.txt").decode("utf-8")
            self.assertTrue(any(n.startswith("logs/run-") and n.endswith("-dry.txt") for n in names), names)
            self.assertIn("axis/mini.txt", names)
            self.assertIn("说明：第 2 组技能没开", note)
            self.assertIn("打好了", shown())
            p.close()


if __name__ == "__main__":
    unittest.main()
