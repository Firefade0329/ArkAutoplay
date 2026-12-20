"""纯画面和假输入。测试不接游戏、不读真实按键。"""
import unittest
import time
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arkautoplay.checkpoints import Checkpoints, DIMO, LifeProbe, parse_groups, gear_visible, restart_visible
from arkautoplay.axis import Axis, Step
from arkautoplay.clock import Reading, SealClock
from arkautoplay.executor import Executor, Settings
from arkautoplay.inputs import Abort, NullInput
from ark_costruler.config import resolve_profile
from ark_costruler.types import Frame


def screenshot(value=3, w=1920, ui=90):
    """手绘笔画和齿轮，按参考画布缩放。"""
    img = np.full((w * 9 // 16, w, 3), 34, np.uint8)
    k = w / 1920 * ui / 100
    y, x = np.ogrid[:img.shape[0], :w]
    ring = ((x / k - 119) / 32) ** 2 + ((y / k - 79) / 29) ** 2
    img[(ring > 0.25) & (ring < 1)] = 153
    def line(left, top, right, bottom):
        img[round(top*k):round(bottom*k), w//2+round(left*k):w//2+round(right*k)] = (235, 110, 112)
    if value == 3:
        line(183, 34, 187, 57)
        for t in [34, 44, 55]:
            line(172, t, 185, t+4)
        line(170, 35, 174, 41)
        line(170, 51, 174, 56)
    elif value == 1:
        line(179, 33, 183, 59)
        line(175, 38, 182, 41)
    elif value == 2:
        line(172, 33, 185, 37)
        line(170, 36, 174, 41)
        line(183, 36, 187, 44)
        line(176, 43, 183, 48)
        line(170, 48, 176, 57)
        line(170, 55, 187, 59)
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
                    probe = LifeProbe(w, w*9//16, ui)
                    for n in (1, 2, 3, None):
                        img = screenshot(n, w, ui)
                        self.assertEqual(probe.read(img), n)
                        self.assertTrue(gear_visible(img, ui))
                        self.assertFalse(restart_visible(img, ui))
                        frame = Frame(width=w, height=img.shape[0], timestamp_s=1., row_sampler=lambda r:
                                      img[r.center_y, r.x:r.right].tolist())
                        self.assertEqual(probe.sample(frame), n)
                    img = menu(w, ui)
                    self.assertTrue(restart_visible(img, ui))
                    self.assertFalse(gear_visible(img, ui))
                    self.assertIsNone(probe.read(img))
                    img[:, w//2-90:w//2+90] = 0
                    self.assertFalse(restart_visible(img, ui))

    def test_invalid_pixels_never_authorize_a_click(self):
        for color in (0, 255, (240, 80, 80)):
            img = np.full((1080, 1920, 3), color, np.uint8)
            self.assertIsNone(LifeProbe(1920, 1080, 90).read(img))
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
        self.guard.observe(self.read(3, 20))

    def read(self, life, f=40):
        return Reading(f, False, True, "orange_seal", time.perf_counter(), life=life)

    def latest(self):
        if self.clicks and self.idle:
            return Reading(None, True, False, "idle", time.perf_counter())
        return self.read(1)

    def grab(self):
        return self.menu if self.clicks else self.battle

    def test_only_two_clicks_then_end_and_wait_for_new_game(self):
        # 从真实执行器等待处触发，重开后的读数不会被旧局继续使用。
        self.guard.stop()
        self.ex.checkpoints = Checkpoints(self.ex, lambda: self.allowed, self.logs.append, 1)
        seq = iter(((3, 20), (3, 21), (1, 40), (1, 41)))
        self.clock.latest = lambda: self.latest() if self.clicks else self.read(*next(seq))
        self.ex._wait_battle = lambda: 20
        self.ex._evidence = lambda _: {}
        rep = self.ex.run()
        self.assertEqual(rep["end"], "battle_over")
        self.assertEqual(rep["info"]["checkpoints"]["full_at"], 21)
        self.assertTrue(rep["info"]["checkpoints"]["restart_clicked"])
        self.assertEqual(self.clicks, [(107, 71), (960, 504)])
        self.assertEqual(self.input.records, [])
        self.assertIsNone(self.clock.life_probe)

    def test_pending_pause_takes_priority_even_before_last_checkpoint(self):
        # 下一组目标 98，提前 3 帧在 95 按暂停，最后检查点却在 198。
        self.ex.grab = mock.Mock(return_value=None)
        self.guard.allowed = mock.Mock(return_value=True)
        self.ex._read = mock.Mock(side_effect=[self.read(1, f) for f in (83, 94, 95, 96)])
        self.assertEqual(self.ex._wait_until(95), 95)
        self.assertEqual(self.ex._wait_until(95), 96)
        self.ex.grab.assert_not_called()
        self.guard.allowed.assert_not_called()
        self.assertFalse(self.clicks)

    def test_old_sample_does_not_leave_room_for_a_screenshot(self):
        # 读数尚未过期，但 0.1 秒内游戏可能已经向前走了好几帧。
        older = Reading(80, False, True, "orange_seal", time.perf_counter() - 0.1, life=1)
        self.ex._read = mock.Mock(side_effect=[older, self.read(1, 95)])
        self.ex.grab = mock.Mock(return_value=None)
        self.assertEqual(self.ex._wait_until(95), 95)
        self.ex.grab.assert_not_called()

    def test_review_can_start_early_but_must_not_click_if_the_pause_is_due(self):
        self.ex.grab = mock.Mock(side_effect=self.grab)
        self.ex._read = mock.Mock(side_effect=[self.read(1, f) for f in (72, 94, 95)])
        self.assertEqual(self.ex._wait_until(95), 95)
        self.ex.grab.assert_called_once()
        self.assertFalse(self.clicks)

    def test_occlusion_retries_slow_down_and_resume_after_the_group(self):
        self.ex.grab = mock.Mock(return_value=None)
        frames = iter([(0, 30), (0.25, 38), (0.5, 45), (0.75, 53), (1, 60), (1.5, 75),
                       (2.17, 95), (2.4, 102), (5.5, 195)])

        def read():
            elapsed, f = next(frames)
            clock.perf_counter.return_value = 100 + elapsed
            return Reading(f, False, True, "orange_seal", 100 + elapsed, life=1)

        self.ex._read = read
        with mock.patch("arkautoplay.checkpoints.time") as clock:
            self.assertEqual(self.ex._wait_until(95), 95)
            self.assertEqual(self.ex.grab.call_count, 3)
            self.assertEqual(self.ex._wait_until(195), 195)
            self.assertEqual(self.ex.grab.call_count, 4)
        self.assertFalse(self.clicks)

    def test_retry_delay_is_bounded_and_only_applies_to_the_same_loss_and_group(self):
        self.ex.grab = mock.Mock(return_value=None)
        with mock.patch("arkautoplay.checkpoints.time") as clock:
            def see(t, life=2, trigger=150):
                clock.perf_counter.return_value = 100 + t
                r = Reading(30 + int(30 * t), False, True, "orange_seal", 100 + t, life=life)
                self.guard.observe(r, trigger=trigger)

            for t in (0, 0.25, 0.75, 1.75, 2.75):
                see(t)
            self.assertEqual(self.ex.grab.call_count, 5)
            see(2.875, 1)  # 即使耐久变了，仍遵守 0.25 秒的最小间隔
            self.assertEqual(self.ex.grab.call_count, 5)
            see(3, 1)
            see(3.25, 1)
            self.assertEqual(self.ex.grab.call_count, 7)
            see(3.5, 1, trigger=195)
            self.assertEqual(self.ex.grab.call_count, 8)

    def test_full_life_can_still_be_observed_right_before_a_pause(self):
        self.guard.full_at = None
        self.ex.grab = mock.Mock(return_value=None)
        self.ex._read = mock.Mock(side_effect=[self.read(3, 94), self.read(1, 95)])
        self.assertEqual(self.ex._wait_until(95), 95)
        self.assertEqual(self.guard.full_at, 94)
        self.ex.grab.assert_not_called()

    def test_full_life_breaks_the_previous_occlusion_streak(self):
        self.ex.grab = mock.Mock(return_value=None)
        with mock.patch("arkautoplay.checkpoints.time") as clock:
            for i, life in enumerate((1, 1, 1, 1, 3, 1)):
                t = 100 + 0.25 * i
                clock.perf_counter.return_value = t
                self.guard.observe(Reading(30 + i * 7, False, True, "orange_seal", t, life=life))
        self.assertEqual(self.ex.grab.call_count, 4)

    def test_no_click_when_ambiguous_or_no_permission(self):
        for r in [self.read(None), self.read(1, 198), self.read(1, 201),
                  Reading(45, False, True, "orange_frozen", time.perf_counter(), life=1),
                  Reading(45, False, True, "costbar_fallback", time.perf_counter(), life=1),
                  Reading(45, False, True, "orange_seal", time.perf_counter()-5, life=1),
                  Reading(45, True, True, "orange_seal", time.perf_counter(), life=1)]:
            self.guard.observe(r)
        self.allowed = False
        self.guard.observe(self.read(1))
        self.allowed = True
        self.guard.next_review = 0
        self.battle = screenshot(3)
        self.guard.observe(self.read(1))
        self.assertEqual(self.clicks, [])

    def test_race_to_last_checkpoint_and_same_image_not_a_restart(self):
        self.clock.latest = lambda: self.read(1, 198)
        self.guard.observe(self.read(1, 197))
        self.assertFalse(self.clicks)
        self.guard.next_review = 0
        held = Reading(None, True, False, "idle", time.perf_counter())
        self.clock.latest = lambda: held if self.clicks else self.read(1)
        self.ex.grab = mock.Mock(side_effect=[self.battle, self.menu, self.menu, None])
        with self.assertRaises(Abort):
            self.guard.observe(self.read(1))
        self.assertEqual(self.clicks, [(107, 71)])

    def test_missing_baseline_and_resume_after_last(self):
        guard = Checkpoints(self.ex, lambda: True, self.logs.append, 1)
        guard.start(0)
        guard.observe(self.read(1))
        guard.stop()
        guard.start(2)
        guard.observe(self.read(3, 25))
        guard.observe(self.read(1))
        self.assertFalse(self.clicks)
        self.assertIsNone(self.clock.life_probe)

    def test_notifications_do_not_pause_or_take_control(self):
        self.guard.reached(1, 98)
        self.assertIsNotNone(self.clock.life_probe)
        self.guard.reached(2, 198)
        self.guard.observe(self.read(1, 196))  # 末点之后的旧样本
        self.guard.reached(3, 298)
        self.assertEqual(len(self.logs), 2)
        self.assertIn("第 2 局", self.logs[0])
        self.assertIn("不再主动重开", self.logs[1])
        self.assertIsNone(self.clock.life_probe)
        self.assertFalse(self.clicks or self.input.records)

    def test_unconfirmed_menu_stops_after_gear(self):
        self.menu = np.zeros_like(self.menu)
        with self.assertRaises(Abort) as result:
            self.guard.observe(self.read(1))
        self.assertEqual(result.exception.code, "step")
        self.assertEqual(self.clicks, [(107, 71)])

    def test_menu_that_takes_two_seconds_still_gets_confirmed(self):
        """真机 2026-12-20：按 V 后菜单 1～2 秒才出来，原来 1.8 秒就放弃了。"""
        from arkautoplay.checkpoints import click_restart
        t0 = time.perf_counter()
        late = lambda: time.perf_counter() - t0 >= 2.2
        self.ex.grab_menu = lambda: self.menu if late() else self.battle
        self.clock.latest = lambda: (Reading(None, True, False, "idle", time.perf_counter()) if late() else self.read(1))
        click_restart(self.ex, 90, (1920, 1080), lambda: True)
        self.assertEqual(self.clicks, [(960, 504)])
        self.assertGreaterEqual(self.ex.info["restart_menu"]["confirmed_s"], 2.2)

    def test_unconfirmed_menu_records_what_was_seen(self):
        from arkautoplay.checkpoints import click_restart
        logs = []
        self.ex.log = logs.append
        self.ex.grab_menu = lambda: self.menu
        self.clock.latest = lambda: self.read(1)               # 菜单认出来了，可时钟一直说在战斗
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

    def test_restart_never_uses_cached_fallback(self):
        self.ex.grab_menu = mock.Mock(side_effect=[self.menu, None, np.zeros((2, 2, 3))])
        with self.assertRaises(Abort) as result:
            self.guard.observe(self.read(1))
        self.assertNotEqual(result.exception.code, "battle_over")
        self.assertEqual(self.clicks, [(107, 71)])

    def test_stale_menu_or_no_idle_is_not_permission(self):
        self.idle = False
        def grab():
            if len(self.clicks) and self.ex.grab.call_count > 3:
                return None
            return self.grab()
        self.ex.grab = mock.Mock(side_effect=grab)
        with self.assertRaises(Abort):
            self.guard.observe(self.read(1))
        self.assertEqual(self.clicks, [(107, 71)])

    def test_stop_even_between_two_matching_screens(self):
        def grab():
            if self.ex.grab.call_count == 3:
                self.ex.stop_event.set()
            return self.grab()
        self.ex.grab = mock.Mock(side_effect=grab)
        with self.assertRaises(Abort) as result:
            self.guard.observe(self.read(1))
        self.assertEqual(result.exception.code, "user")
        self.assertEqual(self.clicks, [(107, 71)])

    def test_no_restart_after_revocation_before_menu(self):
        def lose_grant(*args):
            self.clicks.append(args)
            self.allowed = False
        self.input.click = lose_grant
        with self.assertRaises(Abort):
            self.guard.observe(self.read(1))
        self.assertEqual(len(self.clicks), 1)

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
            observed.append(ck.latest().life)
            ck._stop.set()
            return snap
        engine.step_frame.side_effect = step
        engine.tick.side_effect = done
        backend.grab_frame.return_value = Frame(width=1920, height=1080, timestamp_s=1.0, pixel_format="rgb", pixels=self.battle)
        ck._build = lambda: (resolve_profile("pc_1080p", None), backend, engine)
        ck._run()
        self.assertEqual(observed, [1])
        self.assertIsNone(ck.latest().life)
        self.assertEqual(backend.rois, (probe.rows[0],))
        backend.grab_frame.assert_called_once()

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
