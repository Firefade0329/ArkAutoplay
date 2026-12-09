"""费用条读取器外面包的那一层（clock.guarded_costbar）。

队友真机（build-9af4f14，2026-12-09，1920×1080，界面缩放 100%）：暂停中部署，收尾时画面暗了约半秒，印章条和费用条
都读不到；恢复后两条和之前一模一样，费用尺却把“费用条从 0 变回几像素”当成走了 1 帧，程序停在“继续前游戏不在暂停”。
这里用合成画面走一遍同样的过程（数值照他的时钟记录：印章条 400 像素、费用条 5 像素）。"""
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arkautoplay import clock as C  # noqa: E402

from ark_costruler.config import resolve_profile  # noqa: E402
from ark_costruler.core.clock import OrangeClock  # noqa: E402
from ark_costruler.core.costbar import CostBarFallback  # noqa: E402
from ark_costruler.core.engine import RulerEngine  # noqa: E402
from ark_costruler.types import Frame, Rect  # noqa: E402

WHITE, BLACK = (255, 255, 255), (0, 0, 0)
ROI = Rect(x=0, y=0, width=162, height=5)


def bar_frame(white_px, t):
    """只有一条费用条的假画面：左边 white_px 个白像素。"""
    return Frame(width=162, height=5, timestamp_s=t, row_sampler=lambda _roi: [WHITE] * white_px + [BLACK] * (162 - white_px))


def steps(reader, widths):
    return [reader.observe_step(bar_frame(w, i / 60.0)).step_frames for i, w in enumerate(widths)]


class GuardedCostBar(unittest.TestCase):
    def test_vanish_and_return_unchanged_is_not_a_step(self):
        widths = [5, 5, 0, 0, 0, 5, 5]
        self.assertEqual(steps(CostBarFallback(ROI), widths), [0, 0, 0, 0, 0, 1, 0])   # 费用尺原来的读法：回来那一下算走了 1 帧
        self.assertEqual(steps(C.guarded_costbar(ROI), widths), [0, 0, 0, 0, 0, 0, 0])

    def test_everything_else_reads_the_same(self):
        for widths in ([5, 6, 8, 9],                          # 正常往前走
                       [5, 0, 0, 8, 9],                       # 消失期间真的走了：回来时更长，照原样
                       [150, 0, 3, 9],                        # 接近满的地方回零（一点费用到手），再接着涨
                       [40, 0, 0, 40, 46],                    # 长的时候消失再回来：费用尺自己就不认
                       [0, 0, 2, 4]):                         # 开局从 0 涨起来
            self.assertEqual(steps(C.guarded_costbar(ROI), widths), steps(CostBarFallback(ROI), widths), widths)

    def test_reset_forgets_the_vanish(self):
        g = C.guarded_costbar(ROI)
        steps(g, [5, 0])
        g.reset()
        self.assertEqual(steps(g, [0, 5]), steps(CostBarFallback(ROI), [0, 5]))


class HudBlinkWhilePaused(unittest.TestCase):
    """整套时钟走一遍：暂停着 → 印章条和费用条都读不到 26 次 → 原样回来。"""

    def run_clock(self, make_costbar):
        profile = resolve_profile("pc_1080p", None)
        lut, alt = RulerEngine._load_profile_luts(profile)
        seal, cost = profile.alt_ui_scale.seal_bar_roi, profile.alt_ui_scale.cost_bar_roi   # 界面缩放 100% 的那一套位置
        img = np.zeros((1080, 1920, 3), np.uint8)
        img[:, :] = (7, 16, 18)
        img[seal.y:seal.y + seal.height, seal.x:seal.x + 398] = (126, 41, 8)           # 暂停时变暗的橙色填充
        img[seal.y:seal.y + seal.height, seal.x + 398:seal.x + 401] = (127, 127, 127)   # 游标
        img[cost.y:cost.y + cost.height, cost.x:cost.x + 5] = (187, 187, 187)           # 费用条 5 像素
        dark = np.zeros_like(img)
        meta = {"in_battle": True, "is_paused": True}
        clock = OrangeClock(profile, lut=lut, alt_lut=alt, costbar=make_costbar(profile.cost_bar_roi))
        out = []
        for i, pic in enumerate([img] * 60 + [dark] * 26 + [img] * 60):
            r = clock.tick(Frame(width=1920, height=1080, timestamp_s=100.0 + i / 60.0, pixels=pic, pixel_format="rgb", metadata=dict(meta)))
            out.append((r.total_frame, r.source.value, r.note, r.selected_px, r.costbar_px))
        return out

    def test_frame_does_not_change_across_the_blink(self):
        plain = self.run_clock(lambda roi: CostBarFallback(roi, frames_per_dp=30))
        self.assertEqual(plain[59][3:], (400, 5))                                   # 消失前：印章条 400、费用条 5
        self.assertEqual(plain[70][2], "transient_full_occlusion")
        self.assertEqual(plain[-1][3:], (400, 5))                                   # 回来后一模一样
        self.assertEqual(plain[-1][0], plain[59][0] + 1)                            # 费用尺原来的读法：多数了 1 帧
        self.assertIn("costbar_assist_occlusion", [x[2] for x in plain])
        guarded = self.run_clock(lambda roi: C.guarded_costbar(roi, frames_per_dp=30))
        self.assertEqual(guarded[59], plain[59])
        self.assertEqual(guarded[-1][0], guarded[59][0])                            # 包了一层以后：帧不变
        self.assertEqual(guarded[-1][1], "orange_seal")                             # 而且回到了正常读印章条
        self.assertNotIn("costbar_assist_occlusion", [x[2] for x in guarded])


class SealClockUsesTheGuard(unittest.TestCase):
    def test_build_swaps_in_the_guarded_reader(self):
        class Backend:
            name = "dummy"

            def start(self):
                pass

            def stop(self):
                pass

        for fpd in (None, 30):
            with mock.patch("ark_costruler.capture.registry.create_backend", return_value=Backend()):
                _profile, _backend, engine = C.SealClock(profile="pc_1080p", frames_per_dp=fpd, log=lambda *_: None)._build()
            self.assertEqual(type(engine.clock.costbar).__name__, "GuardedCostBar")
            self.assertEqual(engine.clock.costbar.frames_per_dp, 30)
            self.assertEqual(engine.clock.costbar.cost_bar_roi, engine.clock.active_cost_roi)


if __name__ == "__main__":
    unittest.main()
