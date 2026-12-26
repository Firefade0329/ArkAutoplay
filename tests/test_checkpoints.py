"""纯画面和假输入。测试不接游戏、不读真实按键。"""
import unittest
import threading
import time
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arkautoplay.checkpoints import Checkpoints, DIMO, LossBadge, click_restart, parse_groups, gear_visible, restart_visible
from arkautoplay.axis import Axis, Step
from arkautoplay.clock import Reading, SealClock
from arkautoplay.executor import Executor, Settings
from arkautoplay.inputs import Abort, NullInput
from ark_costruler.config import resolve_profile
from ark_costruler.types import Frame


def screenshot(lost=0, w=1920, ui=90, h=None):
    """手绘齿轮；lost 不是 0 就画上掉耐久的红标（盾牌和数字用白块代替），按参考画布缩放。"""
    h = h or w * 9 // 16
    img = np.full((h, w, 3), 34, np.uint8)
    k = min(w / 1920, h / 1080) * ui / 100                    # 比 16:9 宽的按高度缩放，窄的按宽度
    y, x = np.ogrid[:img.shape[0], :w]
    ring = ((x / k - 119) / 32) ** 2 + ((y / k - 79) / 29) ** 2
    img[(ring > 0.25) & (ring < 1)] = 153
    if lost:
        def box(left, top, right, bottom, col):
            img[round(top*k):round(bottom*k), w//2+round(left*k):w//2+round(right*k)] = col
        box(277, 21, 372, 43.4, (100, 17, 18))                # 真画面上边这一道是半透明的，不是一刀切（1440p 录像量的）
        box(277, 22.6, 372, 43.4, (164, 0, 0))
        box(286, 24, 302, 39, 255)
        box(331, 30, 338, 33, 255)
        box(344, 25, 344 + 4 * lost, 38, 255)
    return img


def menu(w=1920, ui=90):
    img = np.full((w * 9 // 16, w, 3), 26, np.uint8)
    k = w / 1920 * ui / 100
    def light(l, t, r, b):
        img[img.shape[0]//2+round(t*k):img.shape[0]//2+round(b*k), w//2+round(l*k):w//2+round(r*k)] = 222
    for x in (-130, 130):
        light(x-2, -115, x+2, 100)
    light(-344, -80, -302, -1)
    light(-315, -54, -270, -29)
    light(246, -110, 282, -5)
    light(-55, -88, 15, -70)
    light(-60, -70, -41, -11)
    light(-34, -9, 12, 8)
    light(25, -60, 52, -32)
    return img


class CheckpointVision(unittest.TestCase):
    def test_groups(self):
        self.assertEqual(parse_groups(" 3，5  11 ", 11), (3, 5, 11))
        self.assertEqual(parse_groups("", 5), ())
        for value in ["0", "-1", "4,2", "3 3", "6", "2a", "1.2", ",", "2:04"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_groups(value, 5)

    def test_hud_and_menu_are_distinct(self):
        for w in (1920, 2560):
            for ui in (90, 100):
                with self.subTest(w=w, ui=ui):
                    for n in (0, 1, 2):
                        probe = LossBadge(w, w*9//16, ui)
                        img = screenshot(n, w, ui)
                        self.assertEqual(probe.read(img), n > 0)
                        self.assertTrue(gear_visible(img, ui))
                        self.assertFalse(restart_visible(img, ui))
                        frame = Frame(width=w, height=img.shape[0], timestamp_s=1., row_sampler=lambda r:
                                      img[r.center_y, r.x:r.right].tolist())
                        self.assertEqual(probe.sample(frame), n > 0)
                        self.assertFalse(probe.lost)          # 一张不算，连着两张才算
                        probe.sample(frame)
                        self.assertEqual(probe.lost, n > 0)
                    img = menu(w, ui)
                    self.assertTrue(restart_visible(img, ui))
                    self.assertFalse(gear_visible(img, ui))
                    self.assertFalse(probe.read(img))
                    img[:, w//2-90:w//2+90] = 0
                    self.assertFalse(restart_visible(img, ui))

    def test_badge_is_remembered_but_one_odd_frame_is_not(self):
        probe = LossBadge(1920, 1080, 90)
        def see(img):
            probe.sample(Frame(width=1920, height=1080, timestamp_s=1., row_sampler=lambda r: img[r.center_y, r.x:r.right].tolist()))
        good, bad = screenshot(0), screenshot(1)
        for img in (bad, good, bad, good):
            see(img)
        self.assertFalse(probe.lost)
        for img in (bad, bad, good, good):                    # 看到过就算
            see(img)
        self.assertTrue(probe.lost)

    def test_the_same_picture_does_not_count_twice(self):
        """游戏没画新的时，WGC 给的还是上一张：一张认错的画面看几次都只算一张（Dot 2026-12-25）。"""
        img = screenshot(1)
        frame = Frame(width=1920, height=1080, timestamp_s=1., row_sampler=lambda r: img[r.center_y, r.x:r.right].tolist())
        probe = LossBadge(1920, 1080, 90)
        self.assertEqual([probe.sample(frame, 5.0) for _ in range(4)], [True] * 4)
        self.assertFalse(probe.lost)
        probe.sample(frame, 5.1)                              # 又画了一张，还是像
        self.assertTrue(probe.lost)
        for none in (None, 0.0):                              # 说不出画面时刻的后端（BitBlt）：每次都是新截的
            probe = LossBadge(1920, 1080, 90)
            probe.sample(frame, none)
            probe.sample(frame, none)
            self.assertTrue(probe.lost)

    def test_badge_position_follows_the_screen_shape(self):
        for w, h in ((2560, 1080), (3440, 1440), (1920, 1200), (1600, 1200), (1280, 720)):
            for ui in (90, 100):
                with self.subTest(w=w, h=h, ui=ui):
                    probe = LossBadge(w, h, ui)
                    self.assertTrue(probe.read(screenshot(1, w, ui, h)))
                    self.assertFalse(probe.read(screenshot(0, w, ui, h)))

    def test_only_the_badge_counts(self):
        probe = LossBadge(1920, 1080, 90)
        img = screenshot(0)
        img[:63, 700:1195] = (120, 30, 30)                    # 掉耐久那一下上方整条闪红，红标还没出来
        self.assertFalse(probe.read(img))
        img = screenshot(1)
        img[:80] = (164, 0, 0)                                # 整片一样红
        self.assertFalse(probe.read(img))
        img = screenshot(0)
        img[19:39, 1209:1296] = (164, 0, 0)                   # 位置、颜色都对，没有白色的盾牌和数字
        self.assertFalse(probe.read(img))
        for col in ((235, 110, 112), (255, 60, 0), (110, 0, 0)):
            img = screenshot(1)
            img[(img == (164, 0, 0)).all(axis=2)] = col
            self.assertFalse(probe.read(img))
        self.assertFalse(probe.read(None))
        self.assertFalse(probe.read(screenshot(1, 2560)))     # 画面大小变了

    def test_invalid_pixels_never_authorize_a_click(self):
        for color in (0, 255, (240, 80, 80)):
            img = np.full((1080, 1920, 3), color, np.uint8)
            self.assertFalse(LossBadge(1920, 1080, 90).read(img))
            self.assertFalse(gear_visible(img, 90))
            self.assertFalse(restart_visible(img, 90))


class GuardFlow(unittest.TestCase):
    def setUp(self):
        self.input = NullInput()
        self.clicks = []
        self.input.click = lambda x, y: self.clicks.append((x, y))
        self.menu = menu()
        self.battle = screenshot(1)
        self.idle = True
        self.clock = SimpleNamespace(latest=self.latest)
        self.ax = Axis([Step(f, "skill", 3, 4) for f in (100, 200, 300)], level_id=DIMO)
        self.ex = Executor(self.ax, None, self.clock, self.input, self.grab,
                           Settings(checkpoints=(1, 2), frame_offset=-2), size=(1920, 1080), log=lambda _: None)
        self.logs = []
        self.allowed = True
        self.guard = Checkpoints(self.ex, lambda: self.allowed, self.logs.append, 2)
        self.ex.checkpoints = self.guard
        self.guard.start(0)

    def read(self, f=40):
        return Reading(f, False, True, "orange_seal", time.perf_counter())

    def latest(self):
        if self.clicks and self.idle:
            return Reading(None, True, False, "idle", time.perf_counter())
        return self.read()

    def grab(self):
        return self.menu if self.clicks else self.battle

    def lose(self):
        self.guard.probe.lost = True

    def run_with(self, read):
        """从执行器的入口跑，第 20 帧开局；停下时不存证据。"""
        self.guard.stop()
        self.guard = self.ex.checkpoints = Checkpoints(self.ex, lambda: self.allowed, self.logs.append, 1)
        self.clock.latest = read
        def opened():
            self.ex._armed = True                             # 真的 _wait_battle 锁定时钟以后也这样
            return 20
        self.ex._wait_battle = opened
        self.ex._evidence = lambda _: {}
        return self.ex.run()

    def test_loss_stops_the_run_at_once(self):
        n = [20]
        def read():
            n[0] += 1
            if n[0] == 40:
                self.lose()
            return self.read(min(n[0], 60))
        rep = self.run_with(read)
        self.assertEqual(rep["end"], "life_restart")
        self.assertIn(rep["info"]["checkpoints"]["loss_at"], (40, 41, 42))
        self.assertFalse(self.clicks or self.input.records)   # 这里只停下，点“重新开始”是面板接着做的
        self.assertIsNone(self.clock.life_probe)

    def test_clock_slip_in_the_loss_flash_is_a_restart(self):
        """真机 2026-12-24：第 660 帧掉耐久，闪红那一张时钟错读成 165，以前当成“这一局没了”。红标晚几张画面才看得出。"""
        t = []
        def read():
            t.append(time.perf_counter())
            if len(t) > 8:
                threading.Timer(0.05, self.lose).start() if len(t) == 9 else None
                return self.read(5)
            return self.read(20 + len(t))
        self.assertEqual(self.run_with(read)["end"], "life_restart")

    def test_clock_going_back_without_a_badge_is_still_a_new_round(self):
        n = [0]
        def read():
            n[0] += 1
            return self.read(20 + n[0] if n[0] < 9 else 5)
        t0 = time.perf_counter()
        self.assertEqual(self.run_with(read)["end"], "battle_over")
        self.assertLess(time.perf_counter() - t0, 3)

    def test_no_permission_no_restart(self):
        self.allowed = False
        self.lose()
        self.ex._check_stop()
        self.assertIsNone(self.guard.probe)                   # 只说一次
        self.assertNotIn("loss_at", self.guard.detail)

    def test_stop_key_wins_over_loss(self):
        self.lose()
        self.ex.stop_event.set()
        with self.assertRaises(Abort) as result:
            self.ex._check_stop()
        self.assertEqual(result.exception.code, "user")
        self.assertIsNone(self.guard.explains())

    def test_same_reading_twice_is_not_a_menu(self):
        held = Reading(None, True, False, "idle", time.perf_counter())
        self.clock.latest = lambda: held
        self.ex.grab = mock.Mock(side_effect=[self.menu, self.menu, None])
        with self.assertRaises(Abort):
            self.press_restart()
        self.assertFalse(self.clicks)

    def press_restart(self):
        click_restart(self.ex, 90, (1920, 1080), lambda: self.allowed)

    def test_start_after_the_last_checkpoint_does_not_watch(self):
        self.guard.stop()
        self.guard.start(2)
        self.assertIsNone(self.clock.life_probe)
        self.guard.check()

    def test_badge_first_seen_at_the_last_target_does_not_throw_away_the_run(self):
        # 第 2 组的轴帧 200，偏移 -2。步进已经到 198，执行器还在确认暂停、没发出到点通知。
        self.assertEqual(self.guard.until, 198)
        self.clock.latest = lambda: self.read(198)
        self.lose()
        self.ex._check_stop()
        self.assertNotIn("loss_at", self.guard.detail)
        self.guard.reached(2, 198)
        self.assertEqual(len(self.logs), 1)

    def test_badge_before_target_still_counts_if_the_executor_reads_it_late(self):
        frame = Frame(width=1920, height=1080, timestamp_s=1.0, pixel_format="rgb", pixels=self.battle)
        self.guard.probe.sample(frame, 1.0, 197)
        self.guard.probe.sample(frame, 1.1, 198)
        self.clock.latest = lambda: self.read(199)
        with self.assertRaises(Abort) as result:
            self.ex._check_stop()
        self.assertEqual((result.exception.code, self.guard.detail["loss_at"]), ("life_restart", 197))

    def test_reached_does_not_drop_an_already_confirmed_earlier_loss(self):
        self.lose()
        self.guard.probe.first_frame = 197
        with self.assertRaises(Abort) as result:
            self.guard.reached(2, 198)
        self.assertEqual(result.exception.code, "life_restart")
        self.assertEqual(self.logs, [])

    def test_notifications_do_not_pause_or_take_control(self):
        self.guard.reached(1, 98)
        self.assertIsNotNone(self.clock.life_probe)
        self.guard.reached(2, 198)
        self.ex._check_stop()                                 # 末点以后不再看
        self.guard.reached(3, 298)
        self.assertEqual(len(self.logs), 2)
        self.assertIn("第 2 局", self.logs[0])
        self.assertIn("不再主动重开", self.logs[1])
        self.assertIsNone(self.clock.life_probe)
        self.assertFalse(self.clicks or self.input.records)

    def test_unconfirmed_menu_is_not_clicked(self):
        self.menu = np.zeros_like(self.menu)
        self.clicks.append("gear")
        with self.assertRaises(Abort) as result:
            self.press_restart()
        self.assertEqual(result.exception.code, "step")
        self.assertEqual(self.clicks, ["gear"])

    def test_menu_that_takes_two_seconds_still_gets_confirmed(self):
        """真机 2026-12-20：按 V 后菜单 1～2 秒才出来，原来 1.8 秒就放弃了。"""
        t0 = time.perf_counter()
        late = lambda: time.perf_counter() - t0 >= 2.2
        self.ex.grab_menu = lambda: self.menu if late() else self.battle
        self.clock.latest = lambda: (Reading(None, True, False, "idle", time.perf_counter()) if late() else self.read())
        click_restart(self.ex, 90, (1920, 1080), lambda: True)
        self.assertEqual(self.clicks, [(960, 504)])
        self.assertGreaterEqual(self.ex.info["restart_menu"]["confirmed_s"], 2.2)

    def test_unconfirmed_menu_records_what_was_seen(self):
        logs = []
        self.ex.log = logs.append
        self.ex.grab_menu = lambda: self.menu
        self.clock.latest = self.read                          # 菜单认出来了，可时钟一直说在战斗
        saved = []
        self.ex._save = lambda img, tag: saved.append(tag)
        with self.assertRaises(Abort):
            click_restart(self.ex, 90, (1920, 1080), lambda: True)
        rec = self.ex.info["restart_menu"]
        self.assertEqual(rec["why"], "超时")
        self.assertGreater(rec["shots"], 10)
        self.assertEqual(rec["menu"], rec["shots"])
        self.assertEqual(rec["battle"], rec["shots"])
        self.assertIs(rec["last"]["menu"], True)               # numpy 的真假写进明细会变成文字
        self.assertEqual(saved, ["restart_menu"])
        self.assertFalse(self.clicks)
        self.assertTrue(any("没确认重开菜单" in str(x) and "时钟说在战斗" in str(x) for x in logs))

    def test_cached_wgc_menu_is_not_two_new_screens(self):
        from arkautoplay.capture import Grabber
        from ark_costruler.capture.pc.wgc import WgcCaptureBackend
        g = Grabber()
        g.mode = "wgc"
        b = g.backend = WgcCaptureBackend(full_frame=True)
        b._frame_pool = object()
        b._window = SimpleNamespace(hwnd=1)
        b._api = {"user32": SimpleNamespace(IsWindow=lambda _: True, IsIconic=lambda _: False)}
        b._cached_full_pixels = self.menu
        b._cached_size = (1920, 1080)
        b._drain_latest_wgc_frame = lambda **kw: None
        with mock.patch("arkautoplay.capture.time.sleep"):
            self.assertTrue(restart_visible(g.grab(), 90))
            self.assertIsNone(g.grab_fresh())

    def test_the_picture_time_belongs_to_the_pixels(self):
        """新画面来了、像素没读成：给的还是上一张，画面时刻也得是上一张的，不然旧画面会当成新的（Dot 2026-12-25）。"""
        import ctypes

        from ark_costruler.capture.pc import wgc
        roi = resolve_profile("pc_1080p", None).cost_bar_roi
        b = wgc.WgcCaptureBackend(rois=(roi,))
        b._frame_pool, b._window, b._pool_size = object(), SimpleNamespace(hwnd=1), (1920, 1080)

        class Size(ctypes.Structure):
            _fields_ = [("Width", ctypes.c_int32), ("Height", ctypes.c_int32)]
        b._api = {"user32": SimpleNamespace(IsWindow=lambda _: True, IsIconic=lambda _: False), "SizeInt32": Size,
                  "IID_Closable": None, "IID_DxgiAccess": None, "IID_ID3D11Texture2D": ctypes.c_int(0), "GUID": ctypes.c_int}

        def method(_ptr, index, *_types):
            def call(*args):
                out = args[-1]._obj
                if index == 8:
                    out.Width, out.Height = 1920, 1080
                else:
                    out.value = 1
                return 0
            return call
        news, pixels = [], []
        b._drain_latest_wgc_frame = lambda **kw: news.pop(0)
        b._picture_time = lambda f: float(f.value)
        b._get_client_offset_and_size = lambda *_: (0, 0, 1920, 1080)
        b._read_blocks = lambda *_: pixels.pop(0)
        old, new = {roi: [(1, 1, 1)]}, {roi: [(2, 2, 2)]}
        news += [ctypes.c_void_p(5), ctypes.c_void_p(6), None, ctypes.c_void_p(7)]
        pixels += [old, None, new]
        got = []
        with mock.patch.object(wgc, "_com_method", method), mock.patch.object(wgc, "_com_release"), \
                mock.patch.object(wgc, "_winrt_close"), mock.patch.object(wgc, "_com_qi", lambda *_: (0, ctypes.c_void_p(1))):
            for _ in range(4):
                f = b.grab_frame()
                got.append((f and f.row_sampler(roi)[0][0], b.last_new_s))
        self.assertEqual(got, [(1, 5.0), (None, 5.0), (1, 5.0), (2, 7.0)])

    def test_restart_never_uses_cached_fallback(self):
        self.clicks.append("gear")
        self.ex.grab_menu = mock.Mock(side_effect=[self.menu, None, np.zeros((2, 2, 3))])
        with self.assertRaises(Abort) as result:
            self.press_restart()
        self.assertNotEqual(result.exception.code, "battle_over")
        self.assertEqual(self.clicks, ["gear"])

    def test_stale_menu_or_no_idle_is_not_permission(self):
        self.idle = False
        self.clicks.append("gear")
        self.ex.grab = mock.Mock(side_effect=[self.menu, self.menu, self.menu, None])
        with self.assertRaises(Abort):
            self.press_restart()
        self.assertEqual(self.clicks, ["gear"])

    def test_stop_even_between_two_matching_screens(self):
        self.clicks.append("gear")
        def grab():
            if self.ex.grab.call_count == 2:
                self.ex.stop_event.set()
            return self.menu
        self.ex.grab = mock.Mock(side_effect=grab)
        with self.assertRaises(Abort) as result:
            self.press_restart()
        self.assertEqual(result.exception.code, "user")
        self.assertEqual(self.clicks, ["gear"])

    def test_no_restart_after_revocation_before_menu(self):
        self.clicks.append("gear")
        self.allowed = False
        with self.assertRaises(Abort):
            self.press_restart()
        self.assertEqual(self.clicks, ["gear"])

    def test_clock_uses_same_capture_and_removes_rows(self):
        probe = self.guard.probe
        ck = SealClock(log=lambda _: None, hz=1000)
        ck.life_probe = probe
        backend = mock.Mock(rois=(probe.rows[0],))
        engine = mock.Mock()
        snap = SimpleNamespace(reading=SimpleNamespace(source="orange_seal", in_battle=True, is_paused=False, note=""),
                               adjusted_total_frame=50)
        def step(frame):
            ck.life_probe = None
            return snap
        observed = []
        def done():
            observed.append(ck.latest().lost)
            ck._stop.set()
            return snap
        engine.step_frame.side_effect = step
        engine.tick.side_effect = done
        backend.grab_frame.return_value = Frame(width=1920, height=1080, timestamp_s=1.0, pixel_format="rgb", pixels=self.battle)
        engine.clock.cost = None
        ck._build = lambda: (resolve_profile("pc_1080p", None), backend, engine)
        ck._run()
        self.assertEqual(observed, [True])
        self.assertEqual(probe.first_frame, 50)
        self.assertIsNone(ck.latest().lost)
        self.assertEqual(backend.rois, (probe.rows[0],))
        backend.grab_frame.assert_called_once()

    def test_the_clock_says_which_picture_it_is(self):
        for step, lost in ((0.0, False), (0.02, True)):
            self.guard._watch()
            probe = self.guard.probe
            ck = SealClock(log=lambda _: None, hz=1000)
            ck.life_probe = probe
            backend = mock.Mock(rois=(probe.rows[0],), last_new_s=5.0)
            left = [6]

            def grab():
                backend.last_new_s += step
                left[0] -= 1
                if not left[0]:
                    ck._stop.set()
                return Frame(width=1920, height=1080, timestamp_s=1.0, pixel_format="rgb", pixels=self.battle)
            backend.grab_frame.side_effect = grab
            engine = mock.Mock()
            engine.step_frame.return_value = SimpleNamespace(adjusted_total_frame=50, reading=SimpleNamespace(
                source="orange_seal", in_battle=False, is_paused=False, note=""))
            engine.clock.cost = None
            ck._build = lambda: (resolve_profile("pc_1080p", None), backend, engine)
            ck._run()
            self.assertEqual((ck.error, probe.lost), (None, lost))

    @unittest.skipUnless(sys.platform == "win32", "Windows 通知区")
    def test_notification_requests_no_focus_and_removes_icon(self):
        import ctypes
        from arkautoplay import winapi
        shell, user = mock.Mock(), mock.Mock()
        user.LoadIconW.return_value = 7
        calls = []
        def send(op, ptr):
            d = ptr._obj
            calls.append((op, d.hwnd, d.flags, d.info))
            return 1
        shell.Shell_NotifyIconW.side_effect = send
        with mock.patch.object(winapi, "user32", user), mock.patch.object(ctypes, "WinDLL", return_value=shell):
            self.assertTrue(winapi.notice(42, "已到检查点"))
            self.assertTrue(winapi.notice(42, ""))
        self.assertEqual(calls, [(0, 42, 6, ""), (1, 42, 80, "已到检查点"), (2, 42, 0, "")])
        user.SetForegroundWindow.assert_not_called()
