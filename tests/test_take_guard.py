"""拿取和轴内暂停的边界。只用假时钟、记录输入和合成图。"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arkautoplay import axis, executor, vision
from arkautoplay.cli import load_stage
from arkautoplay.clock import FakeClock, Reading
from arkautoplay.hud import Hud
from arkautoplay.inputs import Abort, NullInput
from arkautoplay.names import Names


class TakeGuard(unittest.TestCase):
    def setUp(self):
        names = Names.default()
        ax = axis.load_text("a.txt", names, data="卡栏: 伊内丝\n40 拿取 卡位13\n".encode())
        ck = FakeClock(start_frame=40, paused=True)
        self.ex = executor.Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), lambda: None,
                                    executor.Settings(hold_wait_ms=0), names, lambda s: None, size=(1920, 1080))
        self.ex._cur = 40
        self.ex._sleep = lambda ms: None
        self.step = ax.steps[0]

    def test_missing_image_cannot_pick_a_card(self):
        for slot in (12, 0, None):
            with self.subTest(slot=slot):
                self.step.slot = slot
                if slot is None:
                    self.step.card = self.ex.axis.bar[0]
                with self.assertRaises(executor.StepError):
                    self.ex._take(self.step, {})
                self.assertFalse(self.ex.inp.records)

    def test_written_deploy_slot_outside_even_without_image(self):
        self.step.op = "deploy"
        with self.assertRaisesRegex(executor.StepError, "画面外"):
            self.ex._written_slot(self.step, None)
        self.step.slot = 0
        self.assertEqual(self.ex._written_slot(self.step, None)[:2], (0, None))

    def test_missing_release_picture_is_not_confirmation(self):
        self.ex.grab = mock.Mock(side_effect=[np.zeros((1080, 1920, 3), np.uint8), None])
        with self.assertRaises(executor.StepError):
            self.ex._release_take(40)
        self.assertEqual(self.ex.grab.call_count, 2)
        self.ex.grab = None                       # 纯离线演练不依赖截图
        self.assertEqual(self.ex._release_take(40), 40)

    def test_a_tap_on_a_card_is_held(self):
        """按下和松开挨着发会落在同一个渲染帧里（60 帧一帧 17 毫秒）：拿起、放下都要按住一会儿。"""
        at = []
        down, up = self.ex.inp.down, self.ex.inp.up
        self.ex.inp.down = lambda *a, **k: (at.append(("down", time.perf_counter())), down(*a, **k))
        self.ex.inp.up = lambda *a, **k: (at.append(("up", time.perf_counter())), up(*a, **k))
        self.ex.grab = None
        self.ex._written_slot = lambda st, img: (0, None, "轴里写的")
        self.ex._take(self.step, {})                           # 拿起
        self.ex._release_take(40)                              # 放下
        self.assertEqual([k for k, _ in at], ["down", "up"] * 2)
        for (_, a), (_, b) in zip(at[::2], at[1::2]):
            self.assertGreaterEqual(b - a, 0.035)

    def test_second_tap_rechecks_pause(self):
        self.ex._take_card_at = (1840, 997)
        self.ex.grab = lambda: np.zeros((1080, 1920, 3), np.uint8)

        def still_holding():
            self.ex.clock.toggle_pause()
            return True

        self.ex._side_view = still_holding
        with self.assertRaises(Abort):
            self.ex._release_take(40)
        self.assertEqual(self.ex.inp.records.count(("down", 1840, 997)), 1)

    def test_release_checks_old_position_before_click(self):
        for img in (None, np.zeros((720, 1280, 3), np.uint8)):
            with self.subTest(missing=img is None):
                self.ex.inp.records.clear()
                self.ex._take_card_at = (1840, 997)
                self.ex.grab = mock.Mock(return_value=img)
                with self.assertRaises(executor.StepError):
                    self.ex._release_take(40)
                self.assertFalse(self.ex.inp.records)

    def test_wait_player_ignores_drift_and_bad_readings(self):
        self.ex._src0 = "orange_seal"
        t = time.perf_counter()
        self.ex._read = mock.Mock(side_effect=[
            Reading(41, True, True, "orange_seal", t),
            Reading(42, False, True, "orange_frozen", t),
            Reading(43, False, True, "costbar_fallback", t),
            Reading(44, False, False, "idle", t),
            Reading(45, False, True, "orange_seal", t - 1),
            Reading(46, False, True, "orange_seal", t),
        ])
        self.assertEqual(self.ex._wait_player(40)["resumed_frame"], 46)
        self.assertFalse(self.ex.inp.records)

    def test_pause_take_needs_continuous_new_samples(self):
        # 40 帧的第一张图重复了 0.6 秒，随后断流。下一张新图已经是 41。
        self.ex._gate = mock.Mock()
        now = [0.0]
        def read():
            t = now[0]
            if t < 0.8:
                return Reading(40, True, True, "orange_seal", min(t, 0.1))
            if t < 1.0:
                return Reading(None, None, False, "idle", t)
            return Reading(41, True, True, "orange_seal", t)
        self.ex._read = read
        with mock.patch.object(executor, "time") as clock:
            clock.perf_counter.side_effect = lambda: now[0]
            clock.sleep.side_effect = lambda dt: now.__setitem__(0, now[0] + dt)
            self.assertEqual(self.ex._pause_take(), 41)
        self.assertGreaterEqual(now[0], 1.6)

    def test_speed_icon_scales_once(self):
        for w, h in ((1920, 1080), (2560, 1440)):
            hud = Hud(w, h, 90)
            x, y = map(round, hud.speed_button)
            img = np.zeros((h, w, 3), np.uint8)
            side = round(14 * hud.s)
            img[y:y + side, x:x + side] = 255
            self.assertTrue(vision.speed_shown(img, hud)[0])
            img.fill(0)
            x += round(46 * hud.s)
            img[y:y + 60, x:x + 10] = 255       # 在参考范围外的白色特效
            self.assertFalse(vision.speed_shown(img, hud)[0])
