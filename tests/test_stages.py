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
        c, lead = ((self.prof.cost_bar_roi, 6.3) if ui < 0.95 else (self.prof.alt_ui_scale.cost_bar_roi, 7.0))
        n = max(0, round((frame % 30) / 30 * (c.width + lead) - lead))
        img[c.y:c.y + c.height, c.x:c.x + n] = 255
        return Frame(width=1920, height=1080, timestamp_s=10 + frame / 30, pixels=img, pixel_format="rgb")

    def read(self, ck, frames, **kw):
        return [(r.total_frame, r.source.value) for r in (ck.tick(self.picture(f, **kw)) for f in frames)]

    def test_an_orange_lamp_is_not_the_seal_bar(self):
        got = self.read(self.clock(), range(0, 70))
        self.assertTrue(got[-1][1].startswith("orange"))                          # 不告诉它：灯当成印章条，帧不走
        self.assertEqual(len({f for f, _ in got[40:]}), 1)
        ck = self.clock()
        ck.use_costbar_only(True, 0.9)
        got = self.read(ck, range(0, 400))
        self.assertEqual({s for _, s in got}, {"costbar_fallback"})
        late = [want - f for want, (f, _) in enumerate(got)]
        self.assertEqual(sorted(set(late)), [0, 1])                               # 每费刚归零那一帧条太短、看不见，晚 1 帧
        self.assertEqual([i for i, d in enumerate(late) if d], [i for i in range(400) if i % 30 == 1])
        self.assertFalse(ck.wants_direction_cue)                                  # 印章条的取样行也不用截

    def test_the_ui_scale_has_to_be_told(self):
        for told, ok in ((1.0, True), (0.9, False)):
            ck = self.clock()
            ck.use_costbar_only(True, told)
            got = self.read(ck, range(0, 100), ui=1.0)
            self.assertEqual(got[-1][0] == 99, ok, told)
        ck.use_costbar_only(True, 1.0)                                            # 后来改对了：从那时起重新数
        self.assertEqual(self.read(ck, range(120, 151), ui=1.0)[-1][0], 30)

    def test_back_to_a_dimo_axis_the_seal_bar_is_read_again(self):
        ck = self.clock()
        ck.use_costbar_only(True, 1.0)
        self.read(ck, range(0, 40), lamp=False)
        ck.use_costbar_only(False)
        self.assertTrue(self.read(ck, range(40, 60))[-1][1].startswith("orange"))


if __name__ == "__main__":
    unittest.main()
