"""面板：隐藏窗口里载入示例轴、用“离线演练”跑完（不连游戏、不发输入）。"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class WindowTargets(unittest.TestCase):
    """只走连接和重连逻辑。不开窗口、不启动时钟，游戏列表、进程、尺寸都用假的。"""

    def setUp(self):
        from unittest import mock
        from arkautoplay import clock, panel, winapi
        p = self.p = panel.Panel.__new__(panel.Panel)
        p.picked = p.hwnd = 22
        p._picked_pid = p._connected_pid = 222
        p.grant = p.worker = None
        p.starting, p._next_follow = False, 0
        p.log, p.v_window, p._changed_game = mock.Mock(), mock.Mock(), mock.Mock()
        p._clock_stage = lambda: (False, 0.9)
        self.old = p.clock = mock.Mock(error=None)
        self.old._thread.is_alive.return_value = True
        self.new = self.enterContext(mock.patch.object(clock, "SealClock"))
        self.new.return_value.error = None
        self.new.return_value._thread.is_alive.return_value = True
        self.ids = {}
        self.enterContext(mock.patch.object(winapi, "window_pid", self.ids.get))
        self.enterContext(mock.patch.object(winapi, "client_rect", return_value=(0, 0, 1920, 1080)))
        self.enterContext(mock.patch.object(winapi, "game_windows", lambda titles, unity: list(self.ids) + ([] if unity else [99])))

    def test_losing_the_game_does_not_select_a_browser_with_the_same_title(self):
        from arkautoplay import cli
        self.p._follow_game()
        self.old.stop.assert_called_once()
        self.assertIsNone(self.p.hwnd)
        self.assertIsNone(self.p.clock)
        self.new.assert_not_called()
        with self.assertRaisesRegex(SystemExit, "没找到游戏窗口"):
            cli._find_window()
        self.ids[33] = 333
        self.p.connect()
        self.assertEqual((self.p.hwnd, cli._find_window()), (33, 33))

    def test_reused_handle_cannot_keep_the_previous_process_clock(self):
        self.ids[22] = 222
        self.p._follow_game()
        self.new.assert_not_called()
        self.p._next_follow = 0
        self.ids[22] = 333
        self.p._follow_game()
        self.old.stop.assert_called_once()
        self.p._changed_game.assert_called_once()
        self.assertEqual((self.p.hwnd, self.p._connected_pid), (22, 333))
        self.p.connect()
        self.new.assert_called_once()


class PanelDry(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from unittest import mock
        from arkautoplay import panel, winapi
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, ARK_COSTRULER_SETTINGS=str(Path(folder) / "settings.json")))
        self.enterContext(mock.patch.object(panel.Panel, "connect", lambda _: None))
        self.enterContext(mock.patch.object(winapi, "key_pressed", return_value=False))
        self.enterContext(mock.patch.object(winapi, "cursor_in_corner", return_value=False))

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
            p.dry_run()
            t0 = time.time()
            while p.worker is not None and time.time() - t0 < 60:
                root.update()
                time.sleep(0.02)
            root.update()
            text = p.logbox.get("1.0", "end")
            p.close()
            logged = next(Path(d).glob("run-*-dry.txt")).read_text(encoding="utf-8")
        self.assertIn("结果：完成", text)
        self.assertIn("] 00:14:18 - 部署 可露希尔 D4 - 上", text)
        # 用户 2026-12-16：视窗只给人看必要的；排查用的细节照样写日志文件
        for detail in ("[只演示]", "步进了", "卡：记账", "ArkAutoplay 0"):
            self.assertNotIn(detail, text)
            self.assertIn(detail, logged)
        self.assertIn("[组 3/4]\n", text)                               # 组号留着（“从第几组”接着跑要用）
        lines = [ln.split(" ", 1)[1] for ln in text.splitlines() if " " in ln]  # 去掉时间戳
        i = lines.index("  [10] 6 - 部署 伊内丝 4,3 - 右")
        self.assertEqual(lines[i + 1], "    备注：绝对帧")                    # 轴里的备注紧跟在那一步下面（用户 2026-12-16）
        self.assertIn("] 00:14:18 - 部署 可露希尔 D4 - 上", logged)

    def test_dry_run_lists_the_steps_the_live_way(self):
        """离线演练、实战时小窗照实战的写法列步骤：轴里的暂停也列出来（用户 2026-12-22）；时间跟着演练的帧走。"""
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
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", lambda *_a: Path(d)), \
                mock.patch.object(P.Panel, "connect", lambda self: None), \
                mock.patch.object(winapi, "cursor_in_corner", lambda px=5: False), \
                mock.patch.object(winapi, "key_pressed", lambda k: False):
            ax = Path(d) / "pause.txt"
            ax.write_text("卡栏: 伊内丝\n100 部署 伊内丝 D5 右\n300 暂停\n500 技能 D5\n", encoding="utf-8")
            p = P.Panel(root)
            p.v_axis.set(str(ax))
            p.check_axis()
            self.assertEqual([c[4].cget("text") for c in p.win.row_widgets[:2]], ["", ""])   # 还没刷新
            p.dry_run()
            acts, times, t0 = set(), set(), time.time()
            while p.worker is not None and time.time() - t0 < 60:
                root.update()
                acts |= {c[4].cget("text") for c in p.win.row_widgets}
                times.add(p.win.sec.cget("text"))
                time.sleep(0.02)
            root.update()
            text = p.logbox.get("1.0", "end")
            self.assertEqual(p.auto_state, "off")                       # 演练不动 Auto
            p.close()
        self.assertIn("结果：完成", text)
        self.assertTrue({"部署", "暂停", "开技能"} <= acts, acts)
        self.assertTrue(len(times) > 3, times)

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
        self.assertIn("[2] 6 - 部署 伊内丝 4,3 - 右", text)
        self.assertNotIn("部署 伊内丝 4,3 - 上", text)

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

    def test_server_box_reads_and_writes_the_rulers_record(self):
        """面板与费用尺共享区服，不把新选择重复存入 panel.json。"""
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
        G.choose_server("en")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", lambda *_a: Path(d)):
            p = P.Panel(root)
            self.assertEqual(p.v_server.get(), "国际服")                     # 费用尺里选的
            p.v_server.set("日服")
            p.choose_server()
            self.assertEqual(G.chosen_server(), "jp")                        # 写回费用尺那份
            G.choose_server("kr")                                            # 费用尺悬浮窗里改了
            self.assertEqual(p._server(), "kr")
            self.assertEqual(p.v_server.get(), "韩服")
            p._save_cfg()
            self.assertNotIn("server", json.loads((Path(d) / "panel.json").read_text(encoding="utf-8")))
            p.close()

    def test_legacy_server_survives_upgrade_until_shared_choice(self):
        import json
        import tkinter as tk
        from unittest import mock
        from arkautoplay import panel as P
        from arkautoplay import gamesettings as G
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", return_value=Path(d)):
            cfg = Path(d) / "panel.json"
            cfg.write_text('{"server":"tc"}', encoding="utf-8")
            root = tk.Tk()
            root.withdraw()
            p = P.Panel(root)
            try:
                self.assertEqual(p._server(), "tc")
                p._save_cfg()
                self.assertEqual(json.loads(cfg.read_text(encoding="utf-8"))["server"], "tc")
                G.choose_server("auto")
                self.assertEqual(p._server(), "auto")
                p._save_cfg()
                self.assertNotIn("server", json.loads(cfg.read_text(encoding="utf-8")))
            finally:
                p.close()

    def test_fast_drag_is_default_even_with_old_settings(self):
        """快速拖卡是默认（用户 2026-12-13 定）。旧版存下的 "fast_drag": false 只是那时的默认值，不照用；新的“慢速拖卡”记得住。"""
        import json
        import tempfile
        from unittest import mock
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"没有图形界面：{e}")
        root.withdraw()
        from arkautoplay import panel as P
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "work_dir", lambda *_a: Path(d)):
            cfg = Path(d) / "panel.json"
            cfg.write_text(json.dumps({"fast_drag": False}), encoding="utf-8")
            p = P.Panel(root)
            self.assertTrue(p._settings().fast_drag)
            p.v_slow.set(True)
            p._save_cfg()
            self.assertFalse(p._settings().fast_drag)
            self.assertIs(json.loads(cfg.read_text(encoding="utf-8"))["slow_drag"], True)
            p.close()
            root = tk.Tk()
            root.withdraw()
            p = P.Panel(root)
            self.assertFalse(p._settings().fast_drag)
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
    """实战一局结束后自动等下一局（用户 2026-12-13），和报轴小窗。时钟、游戏窗口、输入全是假的。
    许可管得严不严（外部审计 2026-12-13 A01–A05、A07、A12）：凡是拿不准的都不能自己开始。"""

    KEYS = {"pauseBattle": "space", "skill": "e", "retreat": "q"}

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
        import os
        self.enterContext(mock.patch.dict(os.environ, ARK_COSTRULER_SETTINGS=str(self.dir / "ruler.json")))
        self.P, self.Reading, self.mock = P, Reading, mock
        self.started, self.asked, self.front = [], [], []
        self.rep = {"result": "停止：时钟帧倒退了（3928 → 840）", "end": "battle_over"}
        self.info = {"game_settings": {"server": "测试", "keys": dict(self.KEYS)}}
        self.pid, self.fg, self.now = 500, 1, 100.0
        self.build = lambda settings, stop: None
        self.reading = lambda: Reading(None, True, False, "idle", self.now, "out_of_battle")

        def build_run(path, mode, settings, log, status, stop, **kw):
            self.build(settings, stop)
            self.started.append((mode, settings.again, settings.start_group, settings.frame_offset))
            info = dict(self.info)
            return SimpleNamespace(run=lambda: {"result": "停止：急停", "end": "user"} if stop.is_set() else dict(self.rep),
                                   clock=self.p.clock, groups=[], info=info), lambda: None
        for target, name, new in ((P, "work_dir", lambda *_a: self.dir), (P.Panel, "connect", lambda _s: None),
                                  (winapi, "cursor_in_corner", lambda px=5: False), (winapi, "key_pressed", lambda k: False),
                                  (winapi, "set_click_through", lambda *_a, **_k: True), (winapi, "bring_to_front", self.front.append),
                                  (winapi, "window_pid", lambda h: self.pid), (winapi, "foreground", lambda: self.fg),
                                  (P.messagebox, "askyesno", lambda *a, **_k: self.asked.append(a) or True),
                                  (P.messagebox, "showwarning", lambda *a, **_k: self.fail(f"不该弹框：{a}")),
                                  (cli, "build_run", build_run), (cli, "stop_key_check", lambda *_a: "")):
            m = mock.patch.object(target, name, new)
            m.start()
            self.addCleanup(m.stop)
        self.p = P.Panel(self.root)
        self.addCleanup(lambda: self.p.close())
        self.axis = self.dir / "轴.txt"
        self.axis.write_text((P.DATA / "examples" / "mini.txt").read_text(encoding="utf-8"), encoding="utf-8")
        self.p.hwnd = 1
        self.p.clock = SimpleNamespace(latest=lambda: self.reading(), error=None, stop=lambda: None)
        self.p.v_axis.set(str(self.axis))
        self.p.v_mode.set("live")

    # —— 假时钟
    def pump(self, sec, frame=None, run=False, source=None):
        """假时钟走 sec 秒，每 0.05 秒面板看一次。frame=None 是不在战斗。"""
        t0 = self.now
        while self.now - t0 < sec:
            f = None if frame is None else frame + int((self.now - t0) * 30 * run)
            src = source or ("idle" if f is None else "orange_seal")
            self.reading = lambda f=f, t=self.now, src=src: self.Reading(f, not run, src != "idle", src, t)
            self.p._watch_rounds(self.p.clock.latest())
            self.now += 0.05
        self.settle()

    def settle(self):
        t0 = time.time()
        while (self.p.worker is not None or not self.p.q.empty()) and time.time() - t0 < 5:
            self.root.update()
            time.sleep(0.01)
        self.root.update()

    def play(self, last=3928):
        """点“开始”，打一局，停在第 last 帧那里结束。"""
        self.p.track = self.P.FrameTrack()                    # 每次都当刚打开的面板，前面几局看到的不带过来
        self.pump(0.8, last)
        self.p.start()
        self.settle()
        self.pump(0.8, last)

    def restart(self):
        """真的重开：不在战斗 6 秒，第 0 帧 1.4 秒。"""
        self.pump(6)
        self.pump(1.4, 0)

    def log(self):
        return self.p.logbox.get("1.0", "end")

    # —— 正常用
    def test_optional_points_live_only_and_restart(self):
        from types import SimpleNamespace
        from arkautoplay import cli, winapi
        launches = []

        def build_run(path, mode, settings, log, status, stop, **kw):
            ex = SimpleNamespace(s=settings, clock=self.p.clock, groups=kw["axis"].groups(),
                                 size=(1920, 1080), info=dict(self.info), target_of=lambda f: f)
            launches.append(ex)
            ex.run = lambda: dict(self.rep)
            return ex, lambda: None

        with self.mock.patch.object(cli, "build_run", build_run), self.mock.patch.object(winapi, "notice", return_value=True) as toast:
            self.p.v_points.set("3,2")
            self.assertIsNone(self.p.check_axis())
            self.p.v_points.set("2，3")
            self.play()
            self.assertIn("第 3 组前", self.asked[0][1])
            self.assertEqual(launches[0].s.checkpoints, (2, 3))
            self.assertEqual(launches[0].checkpoints.until, 439)
            self.assertFalse(launches[0].checkpoints.allowed())  # 已进入等下一局
            self.p.panel_hwnd = 42
            launches[0].checkpoints.notify("第 2 组")
            self.p._poll()
            toast.assert_called_once_with(42, "第 2 组")
            self.p._clear_notice()
            self.restart()
            self.assertEqual(len(launches), 2)
            self.assertEqual(launches[1].checkpoints.detail["attempt"], 2)
            self.assertEqual(len(self.asked), 1)
            self.p.v_points.set("")
            self.assertIsNone(self.p.grant)
            self.p.v_points.set("1")
            self.p.v_axis.set(str(self.axis))
            self.assertEqual(self.p.v_points.get(), "")

    def test_points_are_ignored_in_watch_and_dry(self):
        self.p.v_points.set("99,1")
        for mode in ("watch", "dry"):
            self.p.v_mode.set(mode)
            self.assertIsNotNone(self.p.check_axis())
            self.assertFalse(self.p._settings().checkpoints)

    def test_pick_points_by_action_and_clear(self):
        import tkinter as tk
        from tkinter import ttk
        self.p.v_points.set("3")
        for clear in (False, True):
            with self.mock.patch.object(tk.Toplevel, "grab_set"):
                self.p.pick_points()
            win, = (w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == "涤墨 · 实战检查点")
            win.withdraw()
            children = [w for f in win.winfo_children() for w in f.winfo_children()]
            box, = (w for w in children if isinstance(w, tk.Listbox))
            buttons = {w.cget("text"): w for w in children if isinstance(w, ttk.Button)}
            self.assertEqual(box.size(), 4)
            self.assertIn("指挥中心", box.get(2))  # 同帧两步共用一个选项
            if clear:
                buttons["清空"].invoke()
            else:
                self.assertEqual(box.curselection(), (2,))
                box.selection_set(1)
            buttons["确定"].invoke()
            self.assertEqual(self.p.v_points.get(), "" if clear else "2，3")
            self.assertFalse(self.started)

    def test_restart_starts_the_next_round_by_itself(self):
        self.p.v_from.set("5")
        self.play()
        self.assertIn("在等下一局", self.p.v_auto.get())
        self.assertEqual((len(self.asked), len(self.front)), (1, 1))
        self.pump(6)
        self.assertEqual(len(self.started), 1)                # 加载时不开始
        self.pump(1.4, 0)
        self.assertEqual([x[:3] for x in self.started], [("live", False, 4), ("live", True, 0)])   # 从第 1 组，不再问、不切窗口
        self.assertEqual((len(self.asked), len(self.front), self.p.v_from.get()), (1, 1, "1"))
        for end in ("done", "late", "missed"):                # 打完了、超帧停下、这一局没赶上：接着等
            self.rep = {"result": "x", "end": end}
            n = len(self.started)
            for _ in range(2):
                self.pump(0.8, 3000)
                self.restart()
            self.assertEqual(len(self.started), n + 2, end)

    def test_grant_expires_on_the_poll_that_recognizes_a_restart(self):
        self.play()
        self.pump(6)
        self.pump(0.75, 0)
        self.assertEqual(len(self.started), 1)
        self.p.grant.waiting_since -= self.P.WAIT_MAX_S + 1
        self.now += 0.1
        self.reading = lambda: self.Reading(0, True, True, "orange_seal", self.now)
        self.p._poll()
        self.assertEqual(len(self.started), 1)
        self.assertIsNone(self.p.grant)

    def test_closing_the_pause_menu_does_not_start(self):
        self.play()
        self.pump(76)
        self.pump(0.17, 0)
        self.pump(5, 328, run=True)                           # 3928 除以 1200 的余数
        self.assertEqual(len(self.started), 1)
        self.assertIsNotNone(self.p.grant)                    # 还在等真的下一局
        self.restart()
        self.assertEqual(len(self.started), 2)

    # —— A01：急停不会在交接的时候丢掉
    def test_a_stop_at_any_moment_of_the_handover_sticks(self):
        hooks = {"收尾前": lambda hit: hit(), "画小窗时": lambda hit: self.mock.patch.object(self.p.win, "show", lambda *_a: hit()),
                 "写许可那行时": lambda hit: self.mock.patch.object(self.p.v_auto, "set", lambda *_a: hit()), "收尾后": None}
        for name, hook in hooks.items():
            self.p.start()
            armed = []

            def hit():
                if self.p.worker is None or name == "收尾前":   # 这一局的线程已经交出去了
                    armed.append(self.p._armed())
                    self.p.hotkey.event.set()                 # 急停看门做的就是这一下
            cm = hook(hit) if hook is not None else None
            if cm is None:
                self.settle()
                if hook is None:
                    hit()
            else:
                with cm:
                    self.settle()
            self.assertTrue(armed and all(armed[:1]), (name, armed))   # 交接的时候急停一直开着，没有空当
            self.restart()
            self.assertIsNone(self.p.grant, name)
            self.assertEqual(len(self.started), 1, name)
            self.assertTrue(self.p.stop_event.is_set(), name)  # 信号留着，人再点“开始”才清
            self.started.clear()
            self.assertFalse(self.p._armed(), name)
        self.p.start()
        self.assertFalse(self.p.stop_event.is_set())
        self.settle()

    def test_a_stop_while_the_next_round_is_starting_is_not_lost(self):
        armed = []

        def build(settings, stop):
            if settings.again:
                armed.append(self.p._armed())
                stop.set()
        self.build = build
        self.play()
        self.restart()
        self.assertEqual(armed, [True])
        self.assertIn("结果：停止：急停", self.log())
        self.assertIsNone(self.p.grant)

    # —— A02：不该续的结束方式
    def test_only_known_endings_wait_for_the_next_round(self):
        for end in ("user", "focus", "input", "step", "crash", "", None):
            self.rep = {"result": "停止：x", "end": end}
            self.play()
            self.assertIsNone(self.p.grant, end)
            self.restart()
            self.assertEqual(len(self.started), 1, end)
            self.assertIn("没开", self.p.v_auto.get())
            self.started.clear()
        self.rep = {"result": "停止：时钟帧倒退了", "end": "battle_over", "info": {"stuck_inputs": ["space"]}}
        self.play()
        self.assertIsNone(self.p.grant)

    # —— A03：换了窗口、时钟
    def test_switching_game_while_the_confirmation_is_open_does_not_launch(self):
        for attr in ("pid", "hwnd"):
            self.p.hwnd, self.pid = 1, 500
            target = self if attr == "pid" else self.p
            with self.mock.patch.object(self.P.messagebox, "askyesno",
                                        lambda *_: setattr(target, attr, 777) or True):
                self.play()
            self.assertEqual(self.started, [], attr)
            self.assertIsNone(self.p.grant)
            self.assertEqual(self.front, [])
            self.assertIn("确认期间游戏窗口变了", self.log())

    def test_another_window_or_clock_needs_a_new_start(self):
        def swap_clock():
            from types import SimpleNamespace
            self.p._changed_game()
            self.p.clock = SimpleNamespace(latest=lambda: self.reading(), error=None, stop=lambda: None)
        for name, change in (("进程换了", lambda: setattr(self, "pid", 501)), ("重新连过时钟", swap_clock),
                             ("开局时不在前台", lambda: setattr(self, "fg", 99))):
            self.pid, self.fg = 500, 1
            self.play()
            change()
            self.restart()
            self.assertEqual(len(self.started), 1, name)
            self.assertIsNone(self.p.grant, name)
            self.started.clear()

    # —— A04：拿不准是不是新的一局
    def test_unsure_openings_do_not_start(self):
        for last in (1200, 1202, 2395):                       # 停在整圈附近：关掉暂停菜单读到的也是第 0 帧
            self.play(last)
            self.restart()
            self.assertEqual(len(self.started), 1, last)
            self.assertIn("分不清", self.log())
            self.started.clear()
        for name, src in (("截图出错", "error"), ("读数过期", "stale")):
            self.play()
            self.pump(6, None, source=src)
            self.pump(1.4, 0)
            self.assertEqual(len(self.started), 1, name)
            self.started.clear()

    def test_resume_on_the_first_two_frames_is_ambiguous(self):
        for last in (0, 1, 2):
            with self.subTest(last=last):
                self.started.clear()
                self.play(last)
                self.pump(5)
                self.pump(0.15, 0, source="costbar_fallback")
                self.pump(1, last)
                self.assertEqual(len(self.started), 1)
                self.assertIsNone(self.p.grant)

    def test_false_frames_on_the_result_screen_do_not_cancel(self):
        self.play(3000)
        self.pump(5, 1260)                                    # 结算画面上假的帧停得久：不是开局，也不拿它取消
        self.assertIsNotNone(self.p.grant)
        self.restart()
        self.assertEqual(len(self.started), 2)

    # —— A05：照着什么打变了，或者人去干别的了
    def test_changing_anything_cancels(self):
        from tkinter import filedialog, simpledialog
        p = self.p

        def key():
            p.v_stop.set("K")
            p.apply_stop_key()
            p.v_stop.set("P")
            p.apply_stop_key()

        def flip():
            p.v_mode.set("watch")
            p.v_mode.set("live")
        for name, change in (("偏移", lambda: p.v_offset.set("1")), ("轴", lambda: p.v_axis.set(str(self.axis))), ("模式来回切", flip),
                             ("急停键", key), ("简易模式", lambda: p.v_simple.set(False)), ("停止", p.stop), ("打包", p.pack_logs),
                             ("选轴", p.pick_axis)):
            p.v_offset.set("0")
            self.play()
            self.assertIsNotNone(p.grant, name)
            with self.mock.patch.object(simpledialog, "askstring", return_value=None), \
                    self.mock.patch.object(filedialog, "askopenfilename", return_value=""):
                change()
            self.assertIsNone(p.grant, name)
            self.restart()
            self.assertEqual(len(self.started), 1, name)
            self.started.clear()

    def test_restart_permission_is_checked_again_before_clicking_centre(self):
        from arkautoplay import restart, winapi
        from arkautoplay.inputs import Abort
        self.info["window"] = [1920, 1080]
        self.play()
        self.p.grant.waiting_since = None
        self.p.ex.log = lambda *_: None
        size = [1920, 1080]
        original = self.axis.read_text(encoding="utf-8")
        with self.mock.patch.object(winapi, "client_rect", lambda h: (0, 0, *size)):
            for end, change in (("key_restart", lambda: size.__setitem__(0, 1600)),
                                ("life_restart", lambda: self.axis.write_text(original + "\n", encoding="utf-8"))):
                size[0] = 1920
                def click(ex, allowed, why):
                    self.assertTrue(allowed())
                    change()                                  # 齿轮点完，等菜单时改了窗口大小或轴
                    if not allowed():
                        raise Abort("许可失效", "step")
                with self.subTest(end=end), self.mock.patch.object(restart, "key_restart", click):
                    rep = self.p._key_restart({"end": end, "info": self.p.ex.info})
                    self.assertEqual(rep["end"], "step")

    def test_edited_axis_needs_a_new_start(self):
        self.play()
        self.axis.write_text(self.axis.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.restart()
        self.assertEqual(len(self.started), 1)
        self.assertIn("轴文件改过了", self.log())

    def test_waiting_has_a_limit_and_the_line_says_what_will_happen(self):
        self.p.v_offset.set("-2")
        self.play()
        line = self.p.v_auto.get()
        for x in ("在等下一局", "轴.txt", "偏移 -2", "按 P", "去打别的关之前一定要停"):
            self.assertIn(x, line)
        self.p.check_axis()                                   # 点“检查”会改“下一步”那行，许可那行不动
        self.assertEqual(self.p.v_auto.get(), line)
        self.p.grant.waiting_since -= self.P.WAIT_MAX_S + 1
        self.p._poll()
        self.assertIsNone(self.p.grant)

    # —— A07：键位
    def test_new_server_in_external_ruler_revokes_restart(self):
        self.play()
        self.P.gamesettings.choose_server("jp")
        self.restart()
        self.assertIsNone(self.p.grant)
        self.assertEqual(len(self.started), 1)
        self.assertIn("区服", self.log())

    def test_requested_restart_is_not_a_failure_dialog(self):
        self.rep = {"result": "停止：已点重新开始", "end": "battle_over",
                    "info": {"checkpoints": {"loss_at": 660}, "key_restart": {"clicked": True}}}
        self.play()
        self.assertFalse(self.p.aborted)
        self.assertNotIn("要把这次的日志发回来", self.log())
        self.assertIsNotNone(self.p.grant)

    def test_default_key_fallback_is_not_restart_permission(self):
        from arkautoplay import cli, gamesettings as G
        g = G._blank("cn", "测试")                 # 区服存在，没读到按键设置，三键用默认
        for partial in (False, True):
            if partial:
                g["source"]["pauseBattle"] = "游戏"
                g["keys_from_game"] = True
            self.info = {}
            cli._apply_game_keys(self.p._settings(), g, lambda *_: None, self.info)
            self.play()
            self.assertIsNone(self.p.grant)
            self.assertIn("没读到", self.p.v_auto.get())

    def test_keys_must_be_the_ones_the_player_confirmed(self):
        self.info = {}                                        # 没读到游戏设置、用的默认键：这一局照打，不自动接下一局
        self.play()
        self.assertIsNone(self.p.grant)
        self.info = {"game_settings": {"server": "测试", "keys": dict(self.KEYS)}}
        self.started.clear()
        self.play()
        self.info = {"game_settings": {"server": "测试", "keys": {**self.KEYS, "pauseBattle": "x"}}}
        self.restart()
        self.assertIsNone(self.p.grant)
        self.assertIsNone(self.p.worker)
        self.assertIn("键位和确认的时候不一样", self.log())

    # —— A12：启动失败
    def test_a_failed_start_cancels_and_the_panel_keeps_refreshing(self):
        self.play()
        with self.mock.patch.object(self.P, "work_dir", side_effect=OSError("只读")):
            self.restart()
        self.assertIsNone(self.p.grant)
        self.assertIn("日志文件建不了", self.log())
        self.play()
        self.root.after_cancel(self.p._after[1])             # 手动调用 poll 前撤掉真定时器，否则模拟的返回值会覆盖它的编号
        with self.mock.patch.object(self.p, "_poll", side_effect=RuntimeError("坏了")), \
                self.mock.patch.object(self.p.root, "after", return_value="x") as after:
            self.p.poll()
            self.p.poll()
        self.assertEqual(after.call_count, 2)
        self.assertIsNone(self.p.grant)
        self.p._after[1] = self.root.after(50, self.p.poll)
        pending = self.root.tk.splitlist(self.root.tk.call("after", "info"))
        polls = [key for key in pending if self.root.tk.call("after", "info", key)[0].endswith("poll")]
        self.assertEqual(polls, [self.p._after[1]])
        self.settle()
        self.assertEqual(self.log().count("面板刷新出错：RuntimeError"), 1)

    def test_broken_axis_is_logged_not_a_dialog(self):
        self.play()
        self.axis.write_text("关卡: level_crisis_v2_05-01\n5 跳舞 D5\n", encoding="utf-8")
        self.restart()
        self.assertEqual(len(self.started), 1)
        self.assertIn("轴读不了", self.log())

    def test_a_stop_tells_how_to_send_the_logs_back(self):
        """用户 2026-12-16：视窗日志精简了，停下时结果和“怎么把日志发回来”的指引还是要在视窗里。"""
        self.play()
        self.assertIn("结果：停止：时钟帧倒退了", self.log())
        self.assertIn("“打包日志”", self.log())

    def test_auto_button_shows_how_the_agent_stopped(self):
        """用户 2026-12-22：Auto 青色在打 / 在等下一局；琥珀色是程序先暂停了游戏（恢复运行就变回）；红底会等下一局的
        （超帧、开始晚了，下一局开始变回青色）；红底不打了的（亮到再点 Auto）；人自己停的熄灭。状态行写原因。"""
        self.play()
        self.assertEqual((self.p.auto_state, self.p.msg), ("on", None))
        self.rep = {"result": "停止：超了 4 帧（上限 3），这组不做，停下（游戏留在暂停）", "end": "late"}
        self.restart()
        self.pump(0.8, 3000)
        self.assertEqual(self.p.auto_state, "red")
        self.assertIn("超 4 帧，等下一局", self.p.msg[1])
        self.rep = {"result": "停止：x", "end": "battle_over"}
        self.restart()
        self.assertEqual((self.p.auto_state, self.p.msg), ("on", None))   # 新的一局开始：变回青色
        self.pump(0.8, 3000)
        self.restart()
        self.p._on_status({"state": "核对时钟", "warn": "时钟跳了，暂停核对"})
        self.assertEqual(self.p.msg, ("warn", "时钟跳了，暂停核对"))
        for end, why in (("focus", "游戏不在前台，已停止"), ("input", "输入被系统拒绝"), ("step", "第 1 组找不到卡")):
            self.rep = {"result": "出错停下（游戏留在暂停）：卡栏上找不到 伊内丝" if end == "step" else "停止：x", "end": end}
            self.play()
            self.assertEqual(self.p.auto_state, "error", end)
            self.assertEqual(self.p.msg, ("error", why))
            self.restart()
            self.assertEqual(self.p.auto_state, "error", end)          # 不打了：一直亮着
            self.started.clear()
        self.rep = {"result": "停止：急停", "end": "user"}
        self.play()
        self.assertEqual((self.p.auto_state, self.p.msg), ("off", None))
        self.rep = {"result": "停止：x", "end": "battle_over"}
        self.play()
        self.p.auto()                                                   # 在等下一局时点 Auto：停
        self.assertIsNone(self.p.grant)
        self.assertEqual(self.p.auto_state, "off")

    def test_warning_line_and_window(self):
        from arkautoplay import window as W
        self.assertEqual(W.message_text("warn", "时钟跳了，暂停核对"), "时钟跳了，暂停核对\n（可以主动继续游戏，将继续代理）")
        self.assertEqual(W.message_text("error", "一二三四五六七八九十一二三四五六七八"), "一二三四五六七八九十一二三四五六…")
        self.p._set_auto("red", "开始晚了，等下一局")
        self.p._poll()
        self.root.update()
        self.assertEqual(self.p.win.auto.cget("text"), "Auto")                # 字固定写 Auto，只换颜色（用户 2026-12-22）
        self.assertEqual(self.p.win.auto.cget("bg"), W.RED)
        self.assertEqual(self.p.win.msg_text.cget("text"), "开始晚了，等下一局")
        self.p._set_auto("on")
        self.p._poll()
        self.assertEqual(self.p.win.msg_kind, "info")                         # Auto 开着：一直写怎么停（用户 2026-12-22）
        self.assertEqual(self.p.win.msg_text.cget("text"), "离开鼠标键盘，P：终止代理")
        self.p.worker = object()                                                 # 停在轴里写了备注的暂停：状态行写备注（用户 2026-12-22）
        self.p.status = {"player_pause": True, "pause_note": "等狗进圈再放"}
        self.p._poll()
        self.assertEqual(self.p.win.msg_kind, "pause")
        self.assertEqual(self.p.win.msg_text.cget("text"), "等狗进圈再放\n（可以主动继续游戏，将继续代理）")
        self.p.status = {"player_pause": True, "pause_note": ""}
        self.p._poll()
        self.assertEqual(self.p.win.msg_kind, "info")
        self.p.worker = None
        self.p._set_auto("off")
        self.p._poll()
        self.assertIsNone(self.p.win.msg_kind)

    def test_axis_check_shows_only_what_failed(self):
        """用户 2026-12-16：载入轴时提示不进视窗；没过关只列没过关的原因，过关了报一句读到了什么。"""
        self.axis.write_text("卡栏: 伊内丝\n6 部署 伊内丝 4,3 右\n10 撤退 5,5\n", encoding="utf-8")   # 撤退空格子：只是提示
        self.p.check_axis()
        self.settle()
        self.assertNotIn("提示：", self.log())
        self.assertIn("轴 轴.txt：2 步 / 2 组", self.log())
        self.p.logbox.delete("1.0", "end")
        self.axis.write_text("卡栏: 伊内丝\n6 部署 伊内丝 4,3 右  # 【待改】\n10 撤退 5,5\n", encoding="utf-8")
        self.p.check_axis()
        self.settle()
        self.assertIn("问题：", self.log())
        self.assertNotIn("提示：", self.log())
        self.assertNotIn("轴 轴.txt：", self.log())

    def test_watch_runs_without_pressing_anything(self):
        """用户 2026-12-22：程序一开默认就是报轴，载入了轴就一直报，不用点开始；不发输入，急停不管。
        时间写成“06 s 20”，圆点照读数来源上色，列表能折叠，表头写文件名和组数。"""
        from arkautoplay import window as W
        self.p.v_beep.set(False)
        self.p.check_axis()
        self.assertIsNotNone(self.p.watch)
        self.assertFalse(self.p._armed())
        self.reading = lambda: self.Reading(200, True, True, "orange_seal", time.perf_counter())
        t0 = time.time()
        while self.p.watch.round == 0 and time.time() - t0 < 5:      # 刚连上要看稳一会儿才认（rounds.FrameTrack）
            self.p._poll()
            time.sleep(0.05)
        w = self.p.win
        self.assertEqual((w.sec.cget("text"), w.frm.cget("text"), w.count.cget("text"), w.name.cget("text")), ("06", "20", "2/4", "轴.txt"))
        self.assertEqual(w.dot.itemcget(w._dot, "fill"), W.CYAN)
        self.assertEqual([c[4].cget("text") for c in w.row_widgets[:5]], ["部署", "开技能", "部署", "部署", "开技能"])
        self.assertEqual([c[4].cget("fg") == W.PAST for c in w.row_widgets[:3]], [True, False, False])   # 第一行是做过的，灰
        self.reading = lambda: self.Reading(200, True, True, "orange_seal", time.perf_counter(), flaky=True)
        self.p._poll()
        self.assertEqual(w.dot.itemcget(w._dot, "fill"), W.RED)
        self.p.root.update()
        tall = self.p.root.winfo_reqheight()
        self.p.toggle_list()
        self.p._poll()
        self.p.root.update()
        self.assertEqual(w.body_kind, "hidden")
        self.assertLess(self.p.root.winfo_reqheight(), tall - 40)                 # 列表收起，小窗跟着变短（用户 2026-12-22）
        self.assertFalse(self.started)
        self.p.v_axis.set(str(self.dir / "没有.txt"))
        self.p.check_axis()
        self.p.toggle_list()
        self.p._poll()
        self.assertEqual(w.body_kind, "errors")
        self.p.v_axis.set("")
        self.p.axis, self.p.axis_errs = None, []
        self.p._poll()
        self.assertEqual((w.body_kind, w.name.cget("text")), ("empty", "未载入轴表"))

    def test_nothing_is_redrawn_when_nothing_changed(self):
        """小窗每 0.05 秒刷一次。没变的也重画的话，实战时多占一成多的核，和执行线程抢。"""
        import tkinter as tk
        self.p.check_axis()
        v = {"auto": "on", "msg": ("info", "怎么停"), "name": "轴.txt", "path": "轴.txt", "body": "rows", "sec": "06", "fr": "20",
             "rows": self.p.lister.view(200)[0]}
        self.p.win.show(v)
        self.root.update()
        self.p.win.show(v)                                     # 小窗摆好以后折行宽度可能还变一次
        calls, real = [], tk.Misc.configure
        with self.mock.patch.object(tk.Misc, "configure", lambda w, *a, **k: calls.append(w) or real(w, *a, **k)):
            self.p.win.show(v)
            self.assertLessEqual(len(calls), 1)
            self.p.win.show(dict(v, fr="21", rows=self.p.lister.view(201)[0]))
        self.assertEqual(self.p.win.frm.cget("text"), "21")
        self.assertIn(self.p.win.frm, calls)

    def test_an_axis_with_many_problems_does_not_blow_up_the_window(self):
        self.axis.write_text("卡栏: 伊内丝\n" + "".join(f"{100 + 40 * i} 部署 没有这个人{i} D5 右\n" for i in range(60)), encoding="utf-8")
        self.assertIsNone(self.p.check_axis())
        self.p._poll()
        self.root.update()
        self.assertEqual(len(self.p.axis_errs), self.P.ERRS_SHOWN + 1)
        self.assertIn("看日志", self.p.axis_errs[-1])
        self.assertGreaterEqual(self.log().count("问题："), 60)                 # 日志里是全的
        self.assertLess(self.root.winfo_reqheight(), self.root.winfo_screenheight())

    def test_window_from_a_gone_screen_comes_back(self):
        """上次的位置在屏幕外（拔了副屏、换了分辨率）：夹回来。小窗没有任务栏图标，在屏幕外就再也找不到了。"""
        r = self.root
        for pos in ([-5000, 99999], [99999, -5000]):
            self.p.win.put(pos)
            r.update()
            x, y = self.p.win.pos()
            self.assertTrue(r.winfo_vrootx() <= x < r.winfo_vrootx() + r.winfo_vrootwidth() - 50, (pos, x))
            self.assertTrue(r.winfo_vrooty() <= y < r.winfo_vrooty() + r.winfo_vrootheight() - 50, (pos, y))

    def test_font_size_follows_the_screen(self):
        from types import SimpleNamespace
        from arkautoplay import window as W
        self.assertEqual([W.screen_px(SimpleNamespace(winfo_screenheight=lambda h=h: h)) for h in (768, 1080, 1440, 2160)],
                         [14, 15, 20, 30])

    def test_game_opened_later_is_found(self):
        """默认就在报轴，没有“开始”可点：先开程序后开游戏、游戏重开、游戏关了都自己跟上；窗口没变、只是网页就不动；等下一局时不动。"""
        from arkautoplay import winapi
        calls, game = [], [None]
        with self.mock.patch.object(self.P.Panel, "connect", lambda _s: calls.append(game[0])), \
                self.mock.patch.object(winapi, "find_game_window", lambda unity=False: game[0]):
            def look():
                self.p._next_follow = 0.0
                self.p._follow_game()
            self.p.hwnd = None
            look()
            self.assertEqual(calls, [])                          # 游戏没开
            game[0] = 7
            look()
            self.assertEqual(calls, [7])
            self.p.hwnd = 7
            look()
            game[0] = None                                       # 找不到 Unity 窗口，可连着的窗口还在（比如网页）：不动
            look()
            self.assertEqual(calls, [7])
            self.pid = None                                      # 窗口没了
            look()
            self.assertEqual(calls, [7, None])
            self.pid, self.p.hwnd = 500, 1
            self.play()
            self.assertIsNotNone(self.p.grant)
            n, game[0] = len(calls), 9
            look()
            self.assertEqual(len(calls), n)                      # 等下一局：换了窗口由许可那边的核对管

    def test_picking_one_of_several_games(self):
        """多开：选单里列出每个游戏窗口，选了就用它、切到前面；它关了就回到自动。正在打的时候不换。"""
        from arkautoplay import winapi
        alive, connected, front = {11, 22}, [], []
        with self.mock.patch.object(self.P.Panel, "connect", lambda s: connected.append(s._find_game())), \
                self.mock.patch.object(winapi, "game_windows", lambda unity=False: sorted(alive)), \
                self.mock.patch.object(winapi, "find_game_window", lambda unity=False: min(alive)), \
                self.mock.patch.object(winapi, "client_rect", lambda h: (0, 0, 1920, 1080)), \
                self.mock.patch.object(winapi, "window_title", lambda h: "明日方舟"), \
                self.mock.patch.object(winapi, "window_pid", lambda h: h if h in alive else None), \
                self.mock.patch.object(winapi, "bring_to_front", front.append):
            self.assertEqual(self.p._find_game(), 11)
            self.assertEqual(list(self.p._windows()), ["1：明日方舟 1920×1080", "2：明日方舟 1920×1080"])
            self.p.v_window.set("2：明日方舟 1920×1080")
            self.p.choose_window()
            self.assertEqual((connected, front, self.p.picked), ([22], [22], 22))
            self.p.worker = object()                             # 正在打：不换，选单上写回原来选的
            self.p.v_window.set("1：明日方舟 1920×1080")
            self.p.choose_window()
            self.p.worker = None
            self.assertEqual((self.p.picked, self.p.v_window.get()), (22, "2：明日方舟 1920×1080"))
            alive.discard(22)
            self.assertEqual((self.p._find_game(), self.p.v_window.get()), (11, self.P.AUTO_WINDOW))
            self.p.v_window.set("1：明日方舟 1920×1080")
            self.p.choose_window()
            self.p.v_window.set(self.P.AUTO_WINDOW)
            self.p.choose_window()
            self.assertIsNone(self.p.picked)

    def test_window_number_refers_to_the_list_that_was_opened(self):
        """同名同尺寸多开，下拉框展开后第一个窗口关掉，第二项仍应选中原来的第二个。"""
        from arkautoplay import winapi
        alive, front = {11: 111, 22: 222, 33: 333}, []
        with self.mock.patch.object(winapi, "game_windows", lambda unity=False: sorted(alive)), \
                self.mock.patch.object(winapi, "find_game_window", lambda unity=False: min(alive)), \
                self.mock.patch.object(winapi, "client_rect", lambda h: (0, 0, 1920, 1080)), \
                self.mock.patch.object(winapi, "window_title", lambda h: "明日方舟"), \
                self.mock.patch.object(winapi, "window_pid", alive.get), \
                self.mock.patch.object(winapi, "bring_to_front", front.append):
            second = list(self.p._windows())[1]
            del alive[11]
            self.p.v_window.set(second)
            self.p.choose_window()
            self.assertEqual((front, self.p._find_game()), ([22], 22))
            alive[22] = 444                              # 同一个窗口句柄被新进程重用
            self.p._find_game()
            self.assertIsNone(self.p.picked)
            second = list(self.p._windows())[1]
            alive[33] = 555
            self.p.v_window.set(second)
            self.p.choose_window()
            self.assertEqual(front, [22])                # 没切到已被替换的那个游戏

    def test_switching_games_does_not_add_the_previous_windows_laps(self):
        self.p.check_axis()
        self.p.v_beep.set(False)

        def feed(t, f):
            return self.p.watch.feed(self.Reading(f, True, True, "orange_seal", t))[0]

        feed(100, 1210)
        self.assertEqual(feed(101, 1210), 1210)
        self.p._changed_game()
        feed(102, 20)
        feed(102.1, 20)
        self.assertEqual(feed(103, 20), 20)

    def test_the_clock_is_told_which_stage_the_axis_is_for(self):
        """换成别的关的轴：时钟不看印章条、照游戏设置里的界面缩放读，读不到用选单里填的；换回涤墨照旧。"""
        from arkautoplay import cli
        told, ui = [], [1.0]
        self.p.clock.set_stage = lambda *a: told.append(a)
        with self.mock.patch.object(cli, "game_ui", lambda *_a: ui[0]):
            text = self.axis.read_text(encoding="utf-8")
            self.p.check_axis()
            self.assertEqual((told[-1], self.p.track.cycle), ((True, None), 1200))
            self.axis.write_text("关卡: LS-4\n卡栏: 桃金娘\n5s00 部署 桃金娘 4,2 右\n", encoding="utf-8")
            self.assertIsNotNone(self.p.check_axis(), self.p.axis_errs)
            self.assertEqual((told[-1], self.p.track.cycle, self.p.watch.track.cycle), ((False, 1.0), None, None))
            ui[0] = None
            self.p.v_ui.set("90")
            self.assertEqual(told[-1], (False, 0.9))
            self.axis.write_text(text, encoding="utf-8")
            self.p.check_axis()
            self.assertEqual((told[-1], self.p.track.cycle), ((True, None), 1200))
        self.p._poll()
        self.assertIn("这一关没有印章条", self.log())

    def test_server_selection_updates_the_cost_clock_after_saving(self):
        from arkautoplay import cli
        told = []
        self.p.clock.set_stage = lambda *a: told.append(a)
        self.axis.write_text("关卡: 1-7\n90 暂停\n卡栏: 桃金娘\n", encoding="utf-8")
        with self.mock.patch.object(cli, "game_ui", lambda h, sid: 1.0 if sid == "jp" else 0.9):
            self.assertIsNotNone(self.p.check_axis(), self.p.axis_errs)
            self.assertEqual(told[-1], (False, 0.9))
            self.p.v_server.set(self.p._server_label("jp"))
            self.p.choose_server()
            self.assertEqual(told[-1], (False, 1.0))

    def test_cost_clock_dot_distinguishes_read_covered_and_estimated(self):
        from arkautoplay import window as W
        for source, flaky, color in (("cost_bar", False, W.CYAN), ("cost_covered", False, W.AMBER),
                                     ("cost_bar", True, W.RED), ("cost_covered", True, W.RED)):
            r = self.Reading(200, True, True, source, time.perf_counter(), flaky=flaky)
            self.assertEqual(self.p._view(r)["dot"], color, source)

    def test_stale_clock_is_not_shown_as_reliable(self):
        """截图停更（游戏最小化了）时时钟还给旧帧：圆点灰，列表不写还有多久，不能标成可靠的青色。"""
        from arkautoplay import window as W
        self.p.check_axis()
        for i in range(20):
            r = self.Reading(200, True, True, "orange_seal", time.perf_counter())
            v = self.p._view(r)
            time.sleep(0.05)
        self.assertEqual((v["dot"], v["sec"]), (W.CYAN, "06"))
        time.sleep(1.1)
        v = self.p._view(r)                                    # 还是上一次那张
        self.assertEqual((v["dot"], v.get("sec")), (W.GREY, None))
        self.assertEqual({x["left"] for x in v["rows"]}, {""})

    def test_auto_stops_a_run_that_can_still_be_clicked(self):
        """离线演练在跑，或者实战时鼠标穿透没设成：点得到 Auto 就该停得下来。"""
        for mode in ("dry", "live"):
            self.p.stop_event.clear()
            self.p.worker, self.p.mode = object(), mode
            self.p.auto()
            self.assertTrue(self.p.stop_event.is_set(), mode)
            self.p.worker = None
        self.assertFalse(self.started)

    def test_question_closes_the_menu_and_tells_the_timer_shift(self):
        """确认框锁不住选单（另一块窗口）：先收起，免得框还开着又从选单里开了离线演练。调过时差的，确认框里写出来。"""
        shown = []
        self.p.clock.timer_shift = lambda: -90
        with self.mock.patch.object(self.P.messagebox, "askyesno", lambda *a, **_k: shown.append((self.p.menu.shown, a[1])) or False):
            self.p.menu.show(True)
            self.p.auto()
        self.assertEqual(shown[0][0], False)
        self.assertIn("时差调过 -90 帧", shown[0][1])
        self.assertFalse(self.started)

    def test_watch_log_is_made_only_when_there_is_something_to_say(self):
        for i in range(4):
            self.p.v_offset.set(str(i))
        self.p.check_axis()
        self.assertEqual(list(self.dir.glob("run-*-watch.txt")), [])
        self.p.watch.log("从 6:20 开始报")
        f, = self.dir.glob("run-*-watch.txt")
        text = f.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("ArkAutoplay ") and "轴.txt" in text.splitlines()[0], text)
        self.assertIn("从 6:20 开始报", text)

    def test_live_makes_the_window_click_through_and_back(self):
        from arkautoplay import winapi
        calls = []
        with self.mock.patch.object(winapi, "set_click_through", lambda h, on, **_k: calls.append(on) or True):
            self.p.menu.show(True)
            self.play()
        self.assertEqual(calls, [True, False])
        self.assertFalse(self.p.menu.shown)                             # 实战中选单收起

    def test_delete_bound_to_a_menu_key_does_not_restart(self):
        from arkautoplay import cli, gamesettings as G
        g = G._blank("cn", "测试")
        g.update(source={k: "游戏" for k in g["keys"]}, keys_from_game=True,
                 all_keys=G.all_key_names('{"normalBattle":{"battleLeftPopup":{"keyId":"keyDelete"}}}'))
        self.assertIn("delete", g["all_keys"].values())
        cli._apply_game_keys(self.p._settings(), g, lambda *_: None, self.info)
        self.play()
        self.assertIsNotNone(self.p.grant)
        self.assertIsNone(getattr(self.p.ex, "restart_event", None))
        self.assertIn("不会重开", self.log())

    def test_delete_gives_the_round_up_and_the_next_one_starts_by_itself(self):
        """打到一半按 Delete：重开点到了就等新的一局、自动从第 1 组打；没点成就标红，要人再点 Auto。"""
        from types import SimpleNamespace
        from arkautoplay import cli, restart
        from arkautoplay.inputs import Abort
        p = self.p

        def build_run(path, mode, settings, log, status, stop, **kw):
            self.started.append(mode)
            ex = SimpleNamespace(clock=p.clock, groups=[], info=dict(self.info), restart_event=None, log=log, idx=0)

            def run():
                if len(self.started) > 1:
                    return dict(self.rep)
                while p.grant is None:                        # 许可是开始以后才给的
                    time.sleep(0.005)
                self.assertIn("Delete：自动重启战斗", p._stop_hint())
                p._restart_pressed()
                self.assertTrue(ex.restart_event.is_set())
                return {"result": "停止：按了 Delete：重开这一关", "end": "key_restart", "info": ex.info}
            ex.run = run
            return ex, lambda: None

        def click(ex, allowed, why):
            self.assertTrue(allowed())
            self.assertNotIn("Delete", p._stop_hint())        # 已经在重开了，再按不算
            ex.info["key_restart"] = {"clicked": True}

        def fail(ex, allowed, why):
            raise Abort("右上角暂停键认不出来", "step")
        for effect, state, starts in ((click, "warn", 2), (fail, "error", 1)):
            with self.subTest(state), self.mock.patch.object(cli, "build_run", build_run), \
                    self.mock.patch.object(restart, "key_restart", effect):
                self.started.clear()
                self.play()
                self.assertEqual((p.auto_state, p.grant is not None), (state, state == "warn"))
                self.restart()
                self.assertEqual(len(self.started), starts)

    def test_timer_shift_is_taken_off_when_telling_a_new_round(self):
        """时差调整过（费用尺的计时平移）：认重开时先扣掉，不然开局的第 0 帧读成第 50 帧，就认不出新的一局。"""
        self.play()
        self.pump(6)
        t0 = self.now
        while self.now - t0 < 1.4:
            self.reading = lambda t=self.now: self.Reading(50, True, True, "orange_seal", t, shift=50)
            self.p._watch_rounds(self.p.clock.latest())
            self.now += 0.05
        self.settle()
        self.assertEqual(len(self.started), 2)

    def test_touching_the_timer_while_waiting_needs_a_new_start(self):
        """等下一局时调了时差：下一局会照调过的时间打，和改别的设置一样，要人再点一次 Auto。"""
        done = []
        for name, press in (("shift", lambda: self.p.shift_timer(5)), ("reset", self.p.reset_timer), ("undo", self.p.undo_timer)):
            with self.subTest(name):
                ck = self.p.clock
                ck.adjust_timer = lambda n: done.append(n)
                ck.reset_timer, ck.undo_reset_timer = lambda: done.append("reset"), lambda: done.append("undo") or True
                self.started.clear()
                self.play()
                self.assertIsNotNone(self.p.grant)
                press()
                self.assertIsNone(self.p.grant)
                self.restart()
                self.assertEqual(len(self.started), 1)
        self.assertEqual(done, [5, "reset", "undo"])

    def test_state_icon_comes_from_the_clock(self):
        """右上角几倍速、是不是侧视，时钟的截图里都有：不再另开线程截整幅图。"""
        p = self.p
        for speed, paused, moving, want in ((1, False, True, "x1"), (2, False, True, "x2"), ("hidden", True, True, "bullet"),
                                            ("hidden", True, False, "pause"), (1, True, False, "pause"),
                                            ("unknown", False, True, "run"), (None, False, True, "run")):
            with self.subTest(speed=speed, paused=paused, moving=moving):
                p._moved = (100, time.perf_counter() if moving else 0.0)
                r = self.Reading(100, paused, True, "orange_seal", self.now, speed=speed)
                self.assertEqual(p._state_icon(r, 100), want)
        import threading
        self.assertFalse([t.name for t in threading.enumerate() if t.name == "speed-look"])

    def test_menu_opens_on_the_side_that_has_room(self):
        self.root.deiconify()
        try:
            root, menu = self.root, self.p.menu
            right = root.winfo_vrootx() + root.winfo_vrootwidth()
            for x, side in ((root.winfo_vrootx() + 40, "right"), (right - root.winfo_reqwidth() - 6, "left")):
                with self.subTest(side):
                    root.geometry(f"+{x}+60")
                    root.update()
                    menu.show(True)
                    root.update()
                    mx, w = menu.win.winfo_rootx(), menu.win.winfo_width()
                    self.assertEqual("right" if mx > root.winfo_rootx() else "left", side)
                    self.assertGreaterEqual(mx, root.winfo_vrootx())
                    self.assertLessEqual(mx + w, right)
                    menu.show(False)
        finally:
            self.root.withdraw()

    def test_a_still_picture_is_not_drawn_again(self):
        """游戏停着时每次刷新的内容都一样：一个控件都不动。换了一点就要画。"""
        self.p.check_axis()
        r = self.Reading(100, True, True, "orange_seal", time.perf_counter(), speed=1)
        self.p._moved = (100, 0.0)
        win = self.p.win
        win.show(self.p._view(r))
        with self.mock.patch.object(type(win), "_body") as body:
            for _ in range(5):
                win.show(self.p._view(r))
            self.assertEqual(body.call_count, 0)
            win.show(self.p._view(self.P.replace(r, frame=101)))
            self.assertEqual(body.call_count, 1)


if __name__ == "__main__":
    unittest.main()
