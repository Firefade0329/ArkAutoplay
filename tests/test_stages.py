"""涤墨以外的关：找得到地图数据，时钟不去看印章条、照告诉它的界面缩放读费用条。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arkautoplay import axis as AX  # noqa: E402
from arkautoplay import stages  # noqa: E402
from arkautoplay.paths import DATA, setup_ruler_path  # noqa: E402

setup_ruler_path()


class StageData(unittest.TestCase):
    def test_the_pack_agrees_with_our_own_dimo_map(self):
        """涤墨在两份数据里都有：我们自己的是从客户端读、对着录像核过的，压缩包那份要逐格一样，别的关才信得过。"""
        ours = json.loads((DATA / "stages" / f"{stages.DIMO}.json").read_text(encoding="utf-8"))
        w, h, camera, cells = stages._pack()["maps"][stages._pack()["levels"][stages.DIMO]]
        self.assertEqual((w, h, camera), (ours["width"], ours["height"], ours["camera_world"]))
        at = {(i % w, h - 1 - i // w): int(c) for i, c in enumerate(cells)}
        self.assertEqual({t for t, c in at.items() if c >= 4}, {tuple(t) for t in ours["highland"]})
        for bit, kind in ((1, "MELEE"), (2, "RANGED")):
            self.assertEqual({t for t, c in at.items() if c & bit}, {tuple(t) for t in ours["buildable"][kind]})

    def test_a_stage_is_found_by_its_code_or_its_id(self):
        for name in ("LS-4", "ls-4", "level_weekly_killcost_4", "wk_kc_4"):
            self.assertEqual(stages.resolve(name), "level_weekly_killcost_4", name)
        for name in ("1-7", "main_01-07", "level_main_01-07"):
            self.assertEqual(stages.resolve(name), "level_main_01-07", name)
        self.assertEqual(stages.resolve(stages.DIMO), stages.DIMO)
        for name, one in (("TN-1", "level_bossrush1_01"), ("10-7", "level_main_10-06")):
            with self.assertRaisesRegex(ValueError, one):                         # 同一个号有几张不同的图：不猜，列出来让人写清楚
                stages.resolve(name)
            self.assertEqual(stages.resolve(one), one)
        with self.assertRaisesRegex(ValueError, "没有关卡“没这关”"):
            stages.resolve("没这关")

    def test_ls4_matches_the_recording(self):
        """LS-4 的真实画面（2026-12-22 录像）上叠过格线：右边单独一块高台是 (7,3)、(7,4)，下面一排高台从 (3,1) 到 (7,1)。"""
        d = stages.load("LS-4")
        self.assertEqual((d["width"], d["height"]), (9, 7))
        ranged = {tuple(t) for t in d["buildable"]["RANGED"]}
        self.assertLessEqual({(7, 3), (7, 4), (3, 1), (7, 1)}, ranged)
        self.assertIn((4, 2), {tuple(t) for t in d["buildable"]["MELEE"]})
        self.assertNotIn((4, 2), ranged)

    def test_every_stage_loads(self):
        for level, i in stages._pack()["levels"].items():
            w, h, camera, cells = stages._pack()["maps"][i]
            self.assertEqual((len(cells), len(camera)), (w * h, 3), level)
        for v in stages._pack()["keys"].values():
            for level in v if isinstance(v, list) else [v]:
                self.assertIn(level, stages._pack()["levels"])

    def load(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "轴.txt"
            p.write_text(text, encoding="utf-8")
            return AX.load(p)

    def test_an_axis_names_its_stage(self):
        text = "关卡: {}\n卡栏: 桃金娘\n格子写法: 从上数\n5s00 部署 桃金娘 A1 右\n"
        ax = self.load(text.format("LS-4"))
        self.assertEqual((ax.level_id, (ax.steps[0].col, ax.steps[0].row)), ("level_weekly_killcost_4", (0, 6)))   # 这关 7 行
        self.assertEqual(self.load(text.replace("关卡: {}\n", "")).level_id, stages.DIMO)
        with self.assertRaisesRegex(AX.AxisError, "没有关卡"):
            self.load(text.format("不存在-9"))

    def test_only_dimo_has_the_seal_bar(self):
        self.assertTrue(stages.has_seal_bar(stages.DIMO))
        for level in ("level_weekly_killcost_4", "level_main_01-07", "level_crisis_v2_04-01", "", None):
            self.assertFalse(stages.has_seal_bar(level), level)

    def test_our_local_map_keeps_the_same_clock_for_every_spelling(self):
        for name in (stages.DIMO.upper(), stages.DIMO):
            ax = self.load(f"关卡: {name}\n90 暂停\n")
            self.assertEqual(ax.level_id, stages.DIMO)
            self.assertEqual(stages.clock_cycle(ax.level_id), 1200)
        with self.assertRaisesRegex(ValueError, "没有关卡"):
            stages.resolve("./" + stages.DIMO)

    def test_counting_rows_from_top_uses_the_final_map_height(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from arkautoplay import cli
        text = "格子写法: 从上数\n卡栏: 桃金娘\n90 拿取 B4\n120 部署 桃金娘 B4 右\n130 暂停\n"
        with tempfile.TemporaryDirectory() as d:
            src, dest = Path(d) / "in.txt", Path(d) / "out.txt"
            src.write_text(text, encoding="utf-8")
            with redirect_stdout(StringIO()):
                cli.main(["convert", str(src), "--level", "1-7", "-o", str(dest)])
            for ax in (AX.load(dest), self.load(text + "关卡: 1-7\n"), self.load("关卡: 1-7\n" + text)):
                self.assertEqual(ax.level_id, "level_main_01-07")
                self.assertEqual([s.row for s in ax.steps], [5, 5, None])   # 全图 7 行，B 从上数第 2 行
            self.assertEqual(self.load(text.replace("从上数", "默认") + "关卡: 1-7\n").steps[1].row, 1)


class CostBarOnly(unittest.TestCase):
    """真的费用尺时钟，画面是画出来的：上方一盏和印章条一样高的橙色灯（LS-4 录像里就有），右下角费用条每秒走满一次。"""

    def clock(self):
        from ark_costruler.config import resolve_profile
        from ark_costruler.core.clock import OrangeClock
        from ark_costruler.core.costbar import CostBarFallback
        self.prof = resolve_profile("pc_1080p", None)
        return OrangeClock(self.prof, costbar=CostBarFallback(self.prof.cost_bar_roi, frames_per_dp=30))

    def picture(self, frame, ui=0.9, lamp=True):
        from ark_costruler.types import Frame
        img = np.full((1080, 1920, 3), 30, np.uint8)
        b = self.prof.battle_indicator_roi
        img[b.y:b.y + b.height, b.x:b.x + 60] = (252, 120, 20)                    # 敌人图标：在战斗
        if lamp:
            for s in (self.prof.seal_bar_roi, self.prof.alt_ui_scale.seal_bar_roi):
                img[s.y - 2:s.y + s.height + 2, s.x:s.x + 420] = (252, 83, 17)
        from ark_costruler.core.cost_clock import number_strip
        c, lead = ((self.prof.cost_bar_roi, 6.3) if ui < 0.95 else (self.prof.alt_ui_scale.cost_bar_roi, 7.0))
        n = max(0, round((frame % 30) / 30 * (c.width + lead) - lead))
        img[c.y:c.y + c.height, c.x:c.x + n] = 255
        if frame % 30:
            img[c.y:c.y + c.height, c.x - 7:c.x] = 70                             # 条左边那几个淡的像素
        d = number_strip(1920, 1080, ui)
        for i in range(7):                                                        # 费用数字：每一费不一样的几道竖线
            if (frame // 30 + 8) >> i & 1:
                img[d.y - 12:d.y + 12, d.x + 10 + 9 * i:d.x + 14 + 9 * i] = 255
        return Frame(width=1920, height=1080, timestamp_s=10 + frame / 30, pixels=img, pixel_format="rgb")

    def read(self, ck, frames, **kw):
        return [(r.total_frame, r.source.value) for r in (ck.tick(self.picture(f, **kw)) for f in frames)]

    def test_an_orange_lamp_is_not_the_seal_bar(self):
        got = self.read(self.clock(), range(0, 70))
        self.assertTrue(got[-1][1].startswith("orange"))                          # 不告诉它：灯当成印章条，帧不走
        self.assertEqual(len({f for f, _ in got[40:]}), 1)
        ck = self.clock()
        ck.use_costbar_only(True, 0.9)
        got = self.read(ck, range(0, 330))                                     # 画面照整 30 帧一费画；第 11 费多一帧在费用尺的测试里
        self.assertEqual({s for _, s in got}, {"cost_bar"})
        self.assertEqual([f for f, _ in got], list(range(330)))
        self.assertFalse(ck.wants_direction_cue)                                  # 印章条的取样行也不用截

    def test_a_wrong_ui_scale_is_noticed(self):
        """设置里的界面缩放读不到、填错了：开局第 0 帧要站一秒多，这时换到另一种，不耽误数帧。"""
        for told in (1.0, 0.9):
            for ui in (1.0, 0.9):
                ck = self.clock()
                ck.use_costbar_only(True, told)
                got = self.read(ck, [0] * 5 + list(range(1, 100)), ui=ui)
                self.assertEqual((got[-1], ck.active_ui_scaler), ((99, "cost_bar"), ui), told)

    def test_a_window_whose_frame_eats_two_columns(self):
        """1920 宽的屏幕上开窗口，画面只有 1918 宽（用户的电脑，2026-12-24）：界面贴着边画，费用条照样读得准；涤墨照旧当成分辨率不对。"""
        from types import SimpleNamespace

        from ark_costruler.capture.registry import cost_clock_rois
        from ark_costruler.core.color import extract_block

        from arkautoplay.clock import NearNative, near_native
        self.assertEqual([near_native(*s) for s in ((1920, 1080), (1918, 1080), (2558, 1440), (1600, 900), (1920, 1200))],
                         [(1920, 1080), (1920, 1080), (2560, 1440), None, None])
        ck, at = self.clock(), [0]

        def grab():
            f = self.picture(at[0])
            f.pixels = np.delete(f.pixels, (600, 1300), axis=1)                   # 中间的往左 1 个像素，右边的 2 个
            f.width = 1918
            return f
        back = NearNative(SimpleNamespace(grab_frame=grab, rois=(), name="x"), (1918, 1080), (1920, 1080))
        ck.use_costbar_only(True, 0.9)
        back.on, got = True, []
        back.rois = rows = tuple(cost_clock_rois(self.prof))
        self.assertEqual([(a.x - b.x, a.y - b.y) for a, b in zip(rows, back.rois)], [(2, 0)] * len(rows))
        for at[0] in range(200):
            r = ck.tick(back.grab_frame())
            got.append((r.total_frame, r.source.value))
        self.assertEqual(got, [(i, "cost_bar") for i in range(200)])
        box = self.prof.battle_indicator_roi
        self.assertTrue((extract_block(back.grab_frame(), box) == extract_block(self.picture(199), box)).all())
        back.on = False
        self.assertEqual((back.grab_frame().width, back.name), (1918, "x"))
        back.rois = rows
        self.assertEqual(back.rois, rows)

    def test_back_to_a_dimo_axis_the_seal_bar_is_read_again(self):
        ck = self.clock()
        ck.use_costbar_only(True, 1.0)
        self.read(ck, range(0, 40), lamp=False)
        ck.use_costbar_only(False)
        self.assertTrue(self.read(ck, range(40, 60))[-1][1].startswith("orange"))


class Overlay(unittest.TestCase):
    def test_tiles_outside_the_picture_do_not_paint_it_over(self):
        """1-7 最下面一行伸到画面外：以前画面外的点从另一头切，下半截涂成一片紫（2026-12-26）。"""
        from arkautoplay import draw
        from arkautoplay.cli import load_stage
        img = np.zeros((1080, 1920, 3), np.uint8)
        draw.grid_overlay(img, load_stage("1-7"), labels=False)
        lit = (img.max(axis=2) > 0).mean()
        self.assertGreater(lit, 0.005)
        self.assertLess(lit, 0.03)


if __name__ == "__main__":
    unittest.main()
