"""Pause state from the top-right pause button (stdlib only)."""

from __future__ import annotations

import base64
import gzip
import json
import unittest
from pathlib import Path

from ark_costruler.config import resolve_profile
from ark_costruler.core.battle_state import BattleStateDetector
from ark_costruler.core.pause_button import ButtonState, glyph_rows, read_pause_button, ui_unit
from ark_costruler.types import Frame, Rect

DATA = Path(__file__).parent / "data"
PROFILE = resolve_profile("pc_1080p")
SEAL_ROW_Y = PROFILE.seal_bar_roi.center_y
RUNNING_SEAL = (252, 83, 17)
DIMMED_SEAL = (126, 41, 8)


def _glyphs() -> dict[str, list[list[tuple[int, int, int]]]]:
    with gzip.open(DATA / "pause_button_glyphs_1080p.json.gz", "rt", encoding="utf-8") as fh:
        fx = json.load(fh)
    x, y, w, h = fx["box"]
    out = {}
    for name, f in fx["frames"].items():
        raw = base64.b64decode(f["rgb"])
        out[name] = [[tuple(raw[(r * w + c) * 3:(r * w + c) * 3 + 3]) for c in range(w)] for r in range(h)]
    return out


GLYPHS = _glyphs()
BOX_X, BOX_Y = 1795, 51


def frame(
    glyph: str | None,
    seal: tuple[int, int, int] | None,
    *,
    capture_button: bool = True,
    t: float = 0.0,
    cover: tuple[int, int] | None = None,
) -> Frame:
    """A 1920x1080 frame: the recorded glyph box, a seal bar of one colour, black elsewhere.

    ``cover``: box columns [a, b) painted white over the glyph (a touch mark or a cursor).
    """
    rows = GLYPHS[glyph] if glyph else None
    if rows and cover:
        rows = [[(255, 255, 255) if cover[0] <= c < cover[1] and 8 <= r < 34 else px for c, px in enumerate(line)]
                for r, line in enumerate(rows)]

    def sampler(roi: Rect):
        y = roi.center_y
        if BOX_Y <= y < BOX_Y + 42 and roi.x >= BOX_X - 200:
            if not capture_button:
                return []
            line = rows[y - BOX_Y] if rows else [(0, 0, 0)] * 57
            return [line[x - BOX_X] if BOX_X <= x < BOX_X + 57 else (0, 0, 0) for x in range(roi.x, roi.right)]
        if y == SEAL_ROW_Y and seal is not None:
            return [seal if x < 900 else (20, 20, 20) for x in range(roi.x, roi.right)]
        return [(0, 0, 0)] * roi.width

    return Frame(width=1920, height=1080, timestamp_s=t, row_sampler=sampler, metadata={"in_battle": True})


class Geometry(unittest.TestCase):
    def test_box_follows_frame_size_and_ui_scale(self) -> None:
        rows = glyph_rows(1920, 1080, 0.9)
        self.assertEqual((rows[0].x, rows[0].y, rows[0].width, len(rows)), (1795, 51, 57, 42))
        big = glyph_rows(2560, 1440, 0.9)
        self.assertEqual((big[0].x, big[0].y, big[0].width, len(big)), (2394, 68, 76, 56))
        # narrower than 16:9 scales by width: 1600x1200 -> 1600/1920
        self.assertAlmostEqual(ui_unit(1600, 1200, 1.0), 1600 / 1920)
        self.assertAlmostEqual(ui_unit(2560, 1080, 0.9), 0.9)  # 21:9 scales by height


class RecordedGlyphs(unittest.TestCase):
    """Glyph boxes from the Global 1080p UI 90% recording 2026-12-21 17-17-22."""

    def test_states(self) -> None:
        want = {
            "running": ButtonState.RUNNING,
            "paused": ButtonState.PAUSED,
            "side_view_paused": ButtonState.OTHER,
            "transition": ButtonState.OTHER,
        }
        for name, state in want.items():
            got, area = read_pause_button(frame(name, None), 0.9)
            self.assertEqual(got, state, f"{name}: area {area}")

    def test_one_covered_half_leaves_the_other(self) -> None:
        # A touch mark or cursor over one half: the other half still tells the glyph.
        for name, state in (("running", ButtonState.RUNNING), ("paused", ButtonState.PAUSED)):
            for cover in ((4, 26), (31, 53)):
                got, area = read_pause_button(frame(name, None, cover=cover), 0.9)
                self.assertEqual(got, state, f"{name} covered {cover}: area {area}")
        got, _ = read_pause_button(frame("paused", None, cover=(4, 53)), 0.9)
        self.assertEqual(got, ButtonState.OTHER)

    def test_uncaptured_rows_give_no_reading(self) -> None:
        self.assertEqual(read_pause_button(frame("paused", None, capture_button=False), 0.9), (None, None))


class DetectorUsesTheButton(unittest.TestCase):
    def detector(self) -> BattleStateDetector:
        return BattleStateDetector(
            battle_indicator_roi=PROFILE.battle_indicator_roi,
            pause_indicator_roi=PROFILE.pause_indicator_roi,
            pause_button=True,
        )

    def detect(self, det: BattleStateDetector, f: Frame):
        seal_row = f.row_sampler(PROFILE.seal_bar_roi)
        return det.detect(f, has_seal_candidates=True, seal_row=seal_row, ui_scaler=0.9)

    def test_button_beats_seal_dimming(self) -> None:
        det = self.detector()
        st = self.detect(det, frame("running", DIMMED_SEAL))
        self.assertEqual((st.is_paused, st.pause_source), (False, "button"))
        st = self.detect(det, frame("paused", RUNNING_SEAL))
        self.assertEqual((st.is_paused, st.pause_source), (True, "button"))

    def test_side_view_during_a_pause_stays_paused(self) -> None:
        # Deploying or using a skill while paused: the button disappears; the game stays paused
        # even if the seal bar reads bright (an effect over it).
        det = self.detector()
        self.detect(det, frame("paused", DIMMED_SEAL))
        for seal in (DIMMED_SEAL, RUNNING_SEAL, None):
            st = self.detect(det, frame("side_view_paused", seal))
            self.assertEqual((st.is_paused, st.pause_source), (True, "button_held"))

    def test_side_view_while_running_is_bullet_time_not_a_pause(self) -> None:
        # The screen dims in side view, but the game only slows down.
        det = self.detector()
        self.detect(det, frame("running", RUNNING_SEAL))
        st = self.detect(det, frame("side_view_paused", DIMMED_SEAL))
        self.assertEqual((st.is_paused, st.pause_source), (False, "button_held"))
        st = self.detect(det, frame("transition", DIMMED_SEAL))
        self.assertFalse(st.is_paused)

    def test_a_blip_of_running_before_the_side_view_is_not_kept(self) -> None:
        # Touch selection while paused: unpause, tap the unit, pause, all within a few ms. A capture
        # that catches the running glyph for a tick must not make the side view after it "running".
        det = self.detector()
        for i in range(30):
            self.detect(det, frame("paused", DIMMED_SEAL, t=i / 60))
        st = self.detect(det, frame("running", RUNNING_SEAL, t=0.5))
        self.assertEqual((st.is_paused, st.pause_source), (False, "button"))  # on screen it ran
        for i in range(1, 30):
            st = self.detect(det, frame("side_view_paused", DIMMED_SEAL, t=0.5 + i / 60))
            self.assertEqual((st.is_paused, st.pause_source), (True, "button_held"))

    def test_a_real_unpause_before_the_side_view_is_kept(self) -> None:
        det = self.detector()
        self.detect(det, frame("paused", DIMMED_SEAL, t=0.0))
        for i in range(12):  # running for 0.2 s, then a card is picked up: bullet time
            self.detect(det, frame("running", RUNNING_SEAL, t=1.0 + i / 60))
        st = self.detect(det, frame("side_view_paused", DIMMED_SEAL, t=1.25))
        self.assertEqual((st.is_paused, st.pause_source), (False, "button_held"))

    def test_a_short_real_pause_before_the_side_view_is_kept(self) -> None:
        # ArkAutoplay pauses, confirms the pause and selects a unit (or picks up a card) at once: the
        # triangle can be on screen for less than BUTTON_STABLE_S before the side view hides it. Only a
        # "running" can be a blip; the game did pause, so the side view stays paused. Real-machine clock
        # traces (2026-12-09..18): the first paused stretch before the first step / selection blip was
        # 0.087..0.2 s in most pauses.
        for blip in (False, True):
            det = self.detector()
            for i in range(60):
                self.detect(det, frame("running", RUNNING_SEAL, t=i / 60))
            t = 1.0
            for i in range(3):  # paused for 50 ms
                st = self.detect(det, frame("paused", DIMMED_SEAL, t=t + i / 60))
                self.assertEqual((st.is_paused, st.pause_source), (True, "button"))
            if blip:  # touch selection: unpause, tap the unit, pause again
                self.detect(det, frame("running", RUNNING_SEAL, t=t + 3 / 60))
            for i in range(4, 30):
                st = self.detect(det, frame("side_view_paused", DIMMED_SEAL, t=t + i / 60))
                self.assertEqual((st.is_paused, st.pause_source), (True, "button_held"), f"blip {blip}, tick {i}")

    def test_falls_back_to_seal_dimming_until_the_button_is_read(self) -> None:
        det = self.detector()
        st = self.detect(det, frame("side_view_paused", DIMMED_SEAL))
        self.assertEqual((st.is_paused, st.pause_source), (True, "seal_dim"))
        st = self.detect(det, frame(None, RUNNING_SEAL, capture_button=False))
        self.assertEqual((st.is_paused, st.pause_source), (False, "seal_dim"))
        # Neither the button nor the seal bar visible: keep what was last decided.
        self.detect(det, frame("side_view_paused", DIMMED_SEAL))
        st = self.detect(det, frame("side_view_paused", None))
        self.assertEqual((st.is_paused, st.pause_source), (True, "held"))
        self.detect(det, frame("paused", DIMMED_SEAL))
        det.reset()  # new battle: the old button state is gone
        st = self.detect(det, frame("side_view_paused", RUNNING_SEAL))
        self.assertEqual((st.is_paused, st.pause_source), (False, "seal_dim"))


class DeployInPauseRecording(unittest.TestCase):
    """Global 1080p UI 90% recording 2026-12-21 17-17-22, vf 7600..7799: paused, a deploy's side view
    hides the pause button and the seal bar (vf 7709..7759), unpause at vf 7763. Reading pause from
    the seal bar's dimming, the hidden stretch looked "not paused" and the DP bar bridged +1."""

    def test_frame_holds_through_the_side_view(self) -> None:
        try:
            from test_replay_regressions import replay_scanlines
        except ImportError:  # run as tests.test_pause_button
            from tests.test_replay_regressions import replay_scanlines

        out = replay_scanlines(DATA / "global_pc_1080p_side_view_pause_scanlines.json.gz", "side_view_in_pause")
        held = out[7708].total_frame
        self.assertIsNotNone(held)
        for vf in range(7700, 7763):
            self.assertTrue(out[vf].is_paused, f"vf {vf} not paused")
            self.assertEqual(out[vf].total_frame, held, f"vf {vf} moved during the pause")
        self.assertFalse(out[7765].is_paused)
        self.assertEqual(out[7765].total_frame, held + 1)


class RoiOnlyBackendsCaptureTheButton(unittest.TestCase):
    def test_registry_lists_every_glyph_row(self) -> None:
        from ark_costruler.capture import registry

        rows = registry._pause_button_rois(PROFILE)
        want = set(glyph_rows(1920, 1080, 0.9)) | set(glyph_rows(1920, 1080, 1.0))
        self.assertEqual(set(rows), want)
        self.assertEqual(registry._pause_button_rois(resolve_profile("emulator_1080p")), [])


if __name__ == "__main__":
    unittest.main()
