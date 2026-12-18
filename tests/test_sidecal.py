"""侧视自动标定：合成画面上把位姿找回来。"""
import os as _os, tempfile as _tf; _os.environ["ARK_COSTRULER_SETTINGS"] = _os.path.join(_tf.mkdtemp(prefix="arkautoplay-tests-"), "settings.json")  # noqa: E401,E702  不碰这台电脑真的费用尺设置（区服）
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arkautoplay import camera as CAM  # noqa: E402
from arkautoplay import sidecal as SC  # noqa: E402
from arkautoplay import vision as V  # noqa: E402
from arkautoplay.hud import Hud  # noqa: E402
from arkautoplay.paths import stage_file  # noqa: E402

GREEN = (28, 49, 19)


def render(stage, w, h, pose, tiles, shrink=0.88):
    """把可部署格画成暗绿四边形（缩一圈留缝，真画面里格子之间有边线）。"""
    img = np.full((h, w, 3), 40, np.uint8)
    pr = CAM.Projector(stage, w, h, pose)
    quads = []
    for t in tiles:
        c = np.array(pr.corners(*t))
        quads.append(c.mean(axis=0) + (c - c.mean(axis=0)) * shrink)
    img[V.fill_quads((h, w), quads)] = GREEN
    return img


class SideCalTest(unittest.TestCase):
    def setUp(self):
        self.stage = CAM.Stage.load(stage_file("level_crisis_v2_05-01"))

    def check(self, w, h, truth, occupied, panel=True):
        tiles = sorted(self.stage.deploy_tiles("RANGED") - set(occupied))
        img = render(self.stage, w, h, truth, tiles)
        hud = Hud(w, h, 90)
        if panel:
            img[:, :int(640 * hud.s)] = 90           # 左侧干员面板遮住一部分
        res = SC.auto_calibrate(img, self.stage, hud, "RANGED", occupied)
        self.assertTrue(res["ok"], res)
        est = CAM.Projector(self.stage, w, h, res["pose"])
        tru = CAM.Projector(self.stage, w, h, truth)
        build = self.stage.deploy_tiles("ALL")
        errs = [np.hypot(*(np.array(est.tile(c, r)) - np.array(tru.tile(c, r)))) for c, r in build]
        cs = np.array(tru.corners(6, 4))
        tile_w = float(np.hypot(*(cs[1] - cs[0])))
        return float(np.max(errs)) / tile_w, res

    def test_recover_shifted_side_pose(self):
        g = CAM.side_pose_guesses(self.stage, 1920, 1080)[0]
        truth = CAM.Pose(g.x - 1.1, g.y + 0.6, g.z + 1.3, g.yaw - 6.0, -30.0, 0.0)
        err, res = self.check(1920, 1080, truth, occupied=[(3, 3), (2, 4)])
        self.assertLess(err, 0.3, (err, res))

    def test_recover_at_720p(self):
        g = CAM.side_pose_guesses(self.stage, 1280, 720)[1]
        truth = CAM.Pose(g.x + 0.4, g.y - 0.3, g.z + 0.8, g.yaw + 3.0, -31.0, 0.0)
        err, res = self.check(1280, 720, truth, occupied=[(9, 3)])
        self.assertLess(err, 0.3, (err, res))

    def test_manual_pairs(self):
        w, h = 1920, 1080
        g = CAM.side_pose_guesses(self.stage, w, h)[0]
        truth = CAM.Pose(g.x - 0.8, g.y + 0.2, g.z + 1.0, g.yaw - 4.0, -30.0, 0.0)
        pr = CAM.Projector(self.stage, w, h, truth)
        pairs = [((c, r), pr.tile(c, r)) for c, r in ((3, 2), (9, 5), (6, 4), (2, 5), (10, 5))]
        pose, res = SC.manual_calibrate(self.stage, w, h, pairs)
        self.assertLess(float(np.max(res)), 1.0)


if __name__ == "__main__":
    unittest.main()
