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


class NextRound(unittest.TestCase):
    """实战一局结束后自动等下一局（用户 2026-12-13），和报轴小窗。时钟、游戏窗口、输入全是假的。"""

    def setUp(self):
        import tempfile
        from types import SimpleNamespace
        from unittest import mock
        try:
            import tkinter as tk
            self.root = tk.Tk()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"没有图形界面：{e}")
        self.root.withdraw()
        from arkautoplay import cli, winapi
        from arkautoplay import panel as P
        from arkautoplay.clock import Reading
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.started, self.asked, self.front = [], [], []
        self.result = {"result": "停止：时钟帧倒退了（3928 → 840）"}
        self.now = 100.0
        self.reading = lambda: Reading(None, True, False, "idle", self.now, "out_of_battle")

        def build_run(path, mode, settings, log, status, stop, **kw):
            self.started.append((mode, settings.again, settings.start_group, kw["axis"].source))
            return SimpleNamespace(run=lambda: dict(self.result), clock=self.p.clock, groups=[]), lambda: None
        for target, name, new in ((P, "work_dir", lambda *_a: self.dir), (P.Panel, "connect", lambda _s: None),
                                  (winapi, "cursor_in_corner", lambda px=5: False), (winapi, "key_pressed", lambda k: False),
                                  (winapi, "set_click_through", lambda *_a, **_k: None), (winapi, "bring_to_front", self.front.append),
                                  (P.messagebox, "askyesno", lambda *a, **_k: self.asked.append(a) or True),
                                  (P.messagebox, "showwarning", lambda *a, **_k: self.fail(f"不该弹框：{a}")),
                                  (cli, "build_run", build_run), (cli, "stop_key_check", lambda *_a: "")):
            m = mock.patch.object(target, name, new)
            m.start()
            self.addCleanup(m.stop)
        self.p = P.Panel(self.root)
        self.addCleanup(self.close)
        self.p.hwnd = 1
        self.p.clock = SimpleNamespace(latest=lambda: self.reading(), error=None, stop=lambda: None)
        self.p.v_axis.set(str(P.DATA / "examples" / "mini.txt"))
        self.p.v_mode.set("live")
        self.Reading = Reading

    def close(self):
        self.p.close()

    def pump(self, sec, frame=None, run=False, note=""):
        """假时钟走 sec 秒，每 0.05 秒面板刷新一次。frame=None 是不在战斗。"""
        t0 = self.now
        while self.now - t0 < sec:
            f = None if frame is None else frame + int((self.now - t0) * 30 * run)
            self.reading = lambda f=f, t=self.now: self.Reading(f, not run, f is not None, "idle" if f is None else "orange_seal", t, note)
            self.p._watch_rounds(self.p.clock.latest())
            self.now += 0.05
        self.settle()

    def settle(self):
        t0 = time.time()
        while (self.p.worker is not None or not self.p.q.empty()) and time.time() - t0 < 5:
            self.root.update()
            time.sleep(0.01)
        self.root.update()

    def log(self):
        return self.p.logbox.get("1.0", "end")

    def test_restart_starts_the_next_round_by_itself(self):
        self.p.v_from.set("5")
        self.p.start()
        self.settle()
        self.assertTrue(self.p.next_live)
        self.assertEqual((len(self.asked), len(self.front)), (1, 1))
        self.pump(6)
        self.assertEqual(len(self.started), 1)                # 加载时不开始
        self.pump(1.4, 0)
        self.assertEqual([x[:3] for x in self.started], [("live", False, 4), ("live", True, 0)])   # 从第 1 组，不再问、不切窗口
        self.assertEqual((len(self.asked), len(self.front), self.p.v_from.get()), (1, 1, "1"))
        self.result = {"result": "完成"}                       # 打完了也接着等
        for _ in range(2):
            self.pump(6)
            self.pump(1.4, 0)
        self.assertEqual(len(self.started), 4)

    def test_closing_the_pause_menu_does_not_start(self):
        self.p.start()
        self.settle()
        self.pump(76)
        self.pump(0.17, 0)
        self.pump(5, 328, run=True)                           # 3928 除以 1200 的余数
        self.assertEqual(len(self.started), 1)
        self.assertTrue(self.p.next_live)                     # 还在等真的下一局

    def test_stop_key_button_and_mode_switch_cancel_waiting(self):
        for how in ("stop", "mode"):
            self.p.v_mode.set("live")
            self.p.start()
            self.settle()
            n = len(self.started)
            self.assertTrue(self.p._armed())                  # 等的时候急停键也管用
            if how == "stop":
                self.p.stop()                                 # 急停键、鼠标甩角走的也是 stop_event
                self.p.poll()
            else:
                self.p.v_mode.set("watch")
            self.pump(6)
            self.pump(1.4, 0)
            self.assertFalse(self.p.next_live, how)
            self.assertEqual(len(self.started), n, how)
            self.assertFalse(self.p._armed())

    def test_stop_key_pressed_while_the_next_round_is_starting_is_not_lost(self):
        from unittest import mock
        from arkautoplay import cli
        stops = []

        def build_run(path, mode, settings, log, status, stop, **kw):
            stops.append(self.p._armed())
            if settings.again:
                self.p.stop_event.set()                       # 正在启动时按下急停
            from types import SimpleNamespace
            return SimpleNamespace(run=lambda: {"result": "停止：急停" if stop.is_set() else "完成"}, clock=self.p.clock, groups=[]), lambda: None
        with mock.patch.object(cli, "build_run", build_run):
            self.p.start()
            self.settle()
            self.pump(6)
            self.pump(1.4, 0)
        self.assertEqual(stops, [False, True])                # 自动接上时，启动的过程里急停一直开着
        self.assertFalse(self.p.next_live)
        self.assertIn("结果：停止：急停", self.log())
        self.p.start()                                        # 认到新的一局的那一刻急停已经按下：不开始
        self.settle()
        n = len(self.started)
        self.pump(6)
        self.p.stop_event.set()
        self.p.rounds._ready, self.p.rounds._zero = True, self.now - 1
        self.p._watch_rounds(self.Reading(0, True, True, "orange_seal", self.now))
        self.assertEqual(len(self.started), n)

    def test_no_next_round_after_an_emergency_stop_or_input_trouble(self):
        for rep in ({"result": "出错停下：系统拒绝了输入（x）。游戏停没停"}, {"result": "程序出错：KeyError"},
                    {"result": "停止：时钟帧倒退了", "info": {"stuck_inputs": ["space"]}}):
            self.result = rep
            self.p.start()
            self.settle()
            self.assertFalse(self.p.next_live, rep)
        self.p.mode, self.p.next_live = "live", False
        self.p.stop_event.set()
        self.p._wait_next({"result": "停止：急停（P 键 / 鼠标甩到左上角 / 停止按钮）"})
        self.assertFalse(self.p.next_live)

    def test_broken_axis_between_rounds_is_logged_not_a_dialog(self):
        self.p.start()
        self.settle()
        bad = self.dir / "坏轴.txt"
        bad.write_text("关卡: level_crisis_v2_05-01\n5 跳舞 D5\n", encoding="utf-8")
        self.p.v_axis.set(str(bad))
        self.pump(6)
        self.pump(1.4, 0)
        self.assertEqual(len(self.started), 1)
        self.assertIn("没能自动接上", self.log())

    def test_call_window_follows_the_run(self):
        from arkautoplay import caller, cli, winapi
        from arkautoplay.executor import Settings
        from arkautoplay.names import Names
        from unittest import mock
        seen = []

        def build_run(path, mode, settings, log, status, stop, **kw):
            c = caller.Caller(kw["axis"], self.p.clock, settings, Names.default(), log=log, status=status, stop_event=stop)
            seen.append((mode, settings.beep))
            return c, lambda: None
        self.p.v_mode.set("watch")
        self.p.v_beep.set(False)
        with mock.patch.object(cli, "build_run", build_run), mock.patch.object(winapi, "client_rect", lambda h: (0, 0, 1920, 1080)):
            self.p.start()
            self.assertEqual(seen, [("watch", False)])
            self.assertFalse(self.p._armed())                 # 报轴不发输入：人自己打，鼠标到了左上角不能停掉它
            win = self.p.callwin

            def until(cond):
                t0 = time.time()
                while not cond() and time.time() - t0 < 5:
                    self.now += 0.05
                    self.root.update()
                    time.sleep(0.02)
                self.assertTrue(cond())
            until(lambda: win.head.cget("text") == "等开局")
            self.assertFalse(win.locked)                      # 不在战斗：能拖
            self.reading = lambda: self.Reading(200, True, True, "orange_seal", self.now)
            until(lambda: win.head.cget("text") == "6:20")
            self.assertTrue(win.locked)                       # 在战斗：鼠标穿透
            win.win.geometry("+60+70")
            self.root.update()
            self.p.stop()
            self.settle()
        self.assertIsNone(self.p.callwin)
        self.assertEqual(self.p.call_pos, [60, 70])
        self.assertFalse(self.p.next_live)


if __name__ == "__main__":
    unittest.main()
