"""只测备用读数。把真机日志的白条长度和纯拓印条能独立读到的帧对应起来。"""
import unittest
from unittest import mock

from arkautoplay import clock as C
from ark_costruler.types import Frame, Rect


def sample(n, width):
    light, dark = (255, 255, 255), (50, 50, 50)
    return Frame(width=1920, height=1080, timestamp_s=1.0,
                 row_sampler=lambda roi: [light] * n + [dark] * (width - n))


class CostPhase(unittest.TestCase):
    def test_explicit_fpd_reaches_the_engines_fallback_only(self):
        with mock.patch("ark_costruler.capture.registry.create_backend"):
            _profile, _backend, engine = C.SealClock(profile="pc_1080p", frames_per_dp=120)._build()
        bar = engine.clock.costbar
        bar.cost_bar_roi = Rect(x=1740, y=811, width=180, height=6)
        self.assertEqual(bar.read(sample(37, 180)).estimated_subframe, 28)

    def test_visible_bar_has_faint_leading_edge(self):
        for width, y, pairs in [(180, 811, [(37, 28), (41, 31), (48, 35)]),
                                (162, 838, [(1, 5), (81, 62), (85, 65)])]:
            roi = Rect(x=1920 - width, y=y, width=width, height=6 if width == 180 else 5)
            bar = C.guarded_costbar(roi, 120)
            for px, frame in pairs:
                with self.subTest(width=width, px=px):
                    self.assertEqual(bar.read(sample(px, width)).estimated_subframe, frame)

    def test_zero_is_still_zero_and_wraps_only_once(self):
        roi = Rect(x=1740, y=811, width=180, height=6)
        bar = C.guarded_costbar(roi, 120)
        self.assertEqual([bar.read(sample(n, 180)).estimated_subframe for n in (0, 180, 0, 0, 37)],
                         [0, 120, 120, 120, 148])
        bar.reset()
        self.assertEqual(bar.read(sample(0, 180)).estimated_subframe, 0)

    def test_unknown_geometry_keeps_original_mapping(self):
        bar = C.guarded_costbar(Rect(x=1, y=0, width=180, height=1), 120)
        self.assertEqual(bar.read(sample(37, 180)).estimated_subframe, 25)

    def test_default_opening_keeps_original_mapping(self):
        bar = C.guarded_costbar(Rect(x=1740, y=811, width=180, height=6))
        self.assertEqual(bar.read(sample(37, 180)).estimated_subframe, 6)
