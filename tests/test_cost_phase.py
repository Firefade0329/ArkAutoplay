"""只测备用读数：白条左端那段淡色渐变由费用尺补（费用尺 42d8c74，原来是 clock.guarded_costbar 在这边补）。

数值照原来 guarded_costbar 的测试：真机日志的白条长度和纯印章条能独立读到的帧对应起来。
"""
import unittest
from unittest import mock

from arkautoplay import clock as C
from ark_costruler.core.costbar import CostBarFallback
from ark_costruler.types import Frame, Rect


def sample(n, width, height=1080):
    light, dark = (255, 255, 255), (50, 50, 50)
    return Frame(width=height * 16 // 9, height=height, timestamp_s=1.0,
                 row_sampler=lambda roi: [light] * n + [dark] * (width - n))


def build(fpd, ui100=False):
    """照实战的路子建时钟，返回时钟里的备用读取器（界面 100% 时切到费用尺的 alt_ui_scale）。"""
    with mock.patch("ark_costruler.capture.registry.create_backend"):
        _profile, _backend, engine = C.SealClock(profile="pc_1080p", frames_per_dp=fpd, log=lambda *_: None)._build()
    if ui100:
        engine.clock._apply_ui_scale(True)
    return engine.clock.costbar


class CostPhase(unittest.TestCase):
    def test_uses_the_rulers_own_reader(self):
        self.assertIs(type(build(120)), CostBarFallback)
        self.assertIs(type(build(None)), CostBarFallback)

    def test_visible_bar_has_faint_leading_edge(self):
        for ui100, width, pairs in [(True, 180, [(37, 28), (41, 31), (48, 35)]),
                                    (False, 162, [(1, 5), (81, 62), (85, 65)])]:
            bar = build(120, ui100)
            self.assertEqual(bar.cost_bar_roi.width, width)
            for px, frame in pairs:
                with self.subTest(width=width, px=px):
                    bar.reset()
                    self.assertEqual(bar.read(sample(px, width)).estimated_subframe, frame)

    def test_zero_is_still_zero_and_wraps_only_once(self):
        bar = build(120, ui100=True)
        self.assertEqual([bar.read(sample(n, 180)).estimated_subframe for n in (0, 180, 0, 0, 37)],
                         [0, 120, 120, 120, 148])
        bar.reset()
        self.assertEqual(bar.read(sample(0, 180)).estimated_subframe, 0)

    def test_default_fpd_also_counts_the_lead(self):
        # 不给 --fpd 时每费按 30 帧；42d8c74 以后默认也补左端（以前 guarded_costbar 只在给了 --fpd 时补，读 6）
        self.assertEqual(build(None, ui100=True).read(sample(37, 180)).estimated_subframe, 7)

    def test_unknown_geometry_keeps_original_mapping(self):
        bar = CostBarFallback(Rect(x=1, y=0, width=180, height=1), frames_per_dp=120)
        self.assertEqual(bar.read(sample(37, 180)).estimated_subframe, 25)

    def test_1440p_changes_scale_without_double_counting(self):
        with mock.patch("ark_costruler.capture.registry.create_backend"):
            _, _, engine = C.SealClock(profile="pc_1440p", frames_per_dp=120)._build()
        for alt, width, lead in ((False, 217, 7.4), (True, 241, 8.3), (False, 217, 7.4)):
            engine.clock._apply_ui_scale(alt)
            bar = engine.clock.costbar
            self.assertEqual((bar.cost_bar_roi.width, bar.lead_px), (width, lead))
            self.assertEqual(bar.read(sample(1, width, 1440)).estimated_subframe, 4)


if __name__ == "__main__":
    unittest.main()
