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
            # 这份真机扫描线是 2026-12-20 截的，没有后来登记的暂停键各行（费用尺 478fb57）：当没截到，费用尺退回印章条变暗
            if roi not in be.rois or roi not in self.ids or (hide and roi.height == 1):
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

    def grabs(self, scene, hide=False, gone=()):
        """照真的截图线程跑 6 张图，返回每次截了几行。gone 里的那几张不在战斗中。"""
        be = SimpleNamespace(name="wgc", start=lambda: None, stop=lambda: None)
        n, image = [], self.images[scene]

        def grab():
            rois, i = be.rois, len(n)
            n.append(len(rois))
            if i == 5:
                ck._stop.set()

            def sample(roi):
                if roi not in rois or roi not in self.ids or i in gone or (hide and roi.height == 1):
                    return []
                raw = base64.b64decode(self.fx["rows"][image[self.ids[roi]]])
                return list(zip(raw[::3], raw[1::3], raw[2::3]))
            return Frame(width=1920, height=1080, timestamp_s=1 + i, row_sampler=sample)

        def backend(**kwargs):
            be.rois, be.grab_frame = kwargs["rois"], grab
            return be
        ck = SealClock(profile="pc_1080p", backend="wgc", hz=1000, log=lambda *_: None)
        with mock.patch.dict(registry.BACKEND_CLASSES, {"wgc": backend}):
            ck._run()
        self.assertIsNone(ck.error)
        return n

    def test_direction_rows_are_dropped_once_the_direction_is_known(self):
        """多截那几行会让一部分截图慢好几毫秒，认准以后整局都不该再截。"""
        # 暂停键图示框每一行一直截（费用尺 478fb57，UI 90% 和 100% 共 88 行；PR #4，2026-12-21：准确度优先于截图快慢）
        full, few = 14 + 88, 6 + 88
        self.assertEqual(self.grabs("paused_falling_601"), [full] + [few] * 5)
        self.assertEqual(self.grabs("paused_falling_601", hide=True), [full] * 6)      # 看不清的时候接着看

    def test_direction_rows_come_back_for_the_next_battle(self):
        n = self.grabs("paused_falling_601", gone=(2, 3, 4))
        self.assertEqual((n[0], n[1], n[-1]), (14 + 88, 6 + 88, 14 + 88), n)

    def test_missing_rows_leave_two_possibilities_in_trace(self):
        frame, trace = self.read("wgc", "paused_falling_601", hide=True)
        self.assertEqual(frame, 580)
        self.assertTrue(trace["dir_open"])
        self.assertEqual(trace["alt_F"], 601)
