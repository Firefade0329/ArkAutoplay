"""接战斗中途的暂停画面，走应用实际建钟路径。后端只提供配置里登记的扫描线。"""
import base64
import gzip
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from arkautoplay.clock import SealClock
from ark_costruler.capture import registry
from ark_costruler.types import Frame, Rect


class ColdLock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "ark-dimo-costruler" / "tests" / "data"
        with gzip.open(path / "global_pc_1080p_cold_lock_scanlines.json.gz", "rt", encoding="utf-8") as f:
            cls.fx = json.load(f)
        cls.ids = {Rect(*r): str(i) for i, r in enumerate(cls.fx["rois"])}
        cls.images = {s["name"]: s["frames"][0] for s in cls.fx["segments"]}

    def read(self, kind, segment, hide=False):
        def backend(**kwargs):
            return SimpleNamespace(name=kind, start=lambda: None, rois=kwargs["rois"])

        with mock.patch.dict(registry.BACKEND_CLASSES, {kind: backend}):
            _, be, engine = SealClock(profile="pc_1080p", backend=kind)._build()
        image = self.images[segment]

        def sample(roi):
            if roi not in be.rois or (hide and roi.height == 1):
                return []
            raw = base64.b64decode(self.fx["rows"][image[self.ids[roi]]])
            return list(zip(raw[::3], raw[1::3], raw[2::3]))

        snap = engine.step_frame(Frame(width=1920, height=1080, timestamp_s=1.0, row_sampler=sample))
        return snap.adjusted_total_frame, engine.get_trace()[-1]

    def test_new_clock_on_still_image_uses_registered_rows(self):
        for kind in ("wgc", "dxgi"):
            for scene, expected in (("paused_falling_601", 601), ("paused_late_rising_446", 446),
                                    ("paused_early_rising", 739)):
                with self.subTest(backend=kind, scene=scene):
                    frame, trace = self.read(kind, scene)
                    self.assertEqual(frame, expected)
                    self.assertFalse(trace["dir_open"])
                    self.assertIsNone(trace["alt_F"])

    def test_missing_rows_leave_two_possibilities_in_trace(self):
        frame, trace = self.read("wgc", "paused_falling_601", hide=True)
        self.assertEqual(frame, 580)
        self.assertTrue(trace["dir_open"])
        self.assertEqual(trace["alt_F"], 601)
