"""Read the top-right pause button (toggle_pause) to tell whether the game is paused.

The button shows two bars while the game runs and a triangle while it is paused. The glyph is
counted as bright pixels (all channels above ``GLYPH_BRIGHT``) inside its box; counts are
normalised to a 1280x720 screen so one set of ranges serves every resolution and UI scale:

- each half of the box is read on its own (``read_halves``): a running half holds one bar, the
  paused triangle points right, so its left half is wide and thins out at the top and bottom
  and its right half is only the tip. A touch mark, a cursor or an effect over one half leaves
  the other half readable.
- side view (holding a card, a unit selected, a skill pending) hides the button: both halves ~0.
- the switch between glyphs reads as neither for a frame or two.

Geometry follows the client's UI prefab: reference canvas 1920x1080, scaled by height when the
screen is 16:9 or wider and by width otherwise, then by the in-game UI scale (PC 90% / 100%);
the box is given as distances from the top-right corner in reference units.
"""

from __future__ import annotations

from enum import Enum
from functools import lru_cache

from ark_costruler.core.color import extract_block, extract_row_rgb
from ark_costruler.types import Frame, Rect

REF_W, REF_H = 1920.0, 1080.0
# toggle_pause glyph box: (left edge from the right, top, right edge from the right, bottom), reference units.
GLYPH_BOX_REF = (138.0, 57.0, 75.0, 103.5)
GLYPH_BRIGHT = 180
# Per half of the box (left / right of its centre column), (area range, outer-row fraction range):
# area is the half's bright pixels normalised to 720p; the outer fraction is the share of them in the
# top and bottom quarter of the rows. A running bar fills its rows evenly; the paused triangle
# points right, so its left half thins out at the top and bottom and its right half is only a tip.
# Nine Global 1920x1080 UI 90% recordings 2026-12-21 (205,152 frames), min..max:
#   running  left 311..331 / 0.433..0.440   right 309..331 / 0.430..0.439
#   paused   left 274..303 / 0.212..0.263   right 106..161 / 0.000..0.332 (99.9%: <= 123 / 0.000)
RUNNING_HALF = ((280.0, 370.0), (0.38, 0.50))
PAUSED_LEFT = ((240.0, 340.0), (0.15, 0.33))
PAUSED_RIGHT = ((80.0, 180.0), (0.0, 0.10))


class ButtonState(Enum):
    RUNNING = "running"
    PAUSED = "paused"
    OTHER = "other"  # hidden (side view) or covered: says nothing about pause


def ui_unit(width: int, height: int, ui_scaler: float) -> float:
    """Pixels per reference unit for an element that scales with the in-game UI scale."""
    ref = height / REF_H if width / max(1, height) >= REF_W / REF_H else width / REF_W
    return ref * ui_scaler


@lru_cache(maxsize=16)
def glyph_rows(width: int, height: int, ui_scaler: float) -> tuple[Rect, ...]:
    """One 1-px-tall Rect per scanline of the glyph box (ROI-only backends copy each Rect's centre row)."""
    k = ui_unit(width, height, ui_scaler)
    left, top, right, bottom = GLYPH_BOX_REF
    x0, x1 = int(width - left * k), int(width - right * k)
    y0, y1 = int(top * k), int(bottom * k)
    return tuple(Rect(x0, y, x1 - x0, 1) for y in range(y0, y1))


@lru_cache(maxsize=16)
def glyph_box(width: int, height: int, ui_scaler: float) -> Rect:
    """The box ``glyph_rows`` lists row by row."""
    rows = glyph_rows(width, height, ui_scaler)
    if not rows:
        return Rect(0, 0, 0, 0)
    return Rect(rows[0].x, rows[0].y, rows[0].width, len(rows))


def _within(v: float, lo_hi: tuple[float, float]) -> bool:
    return lo_hi[0] <= v <= lo_hi[1]


def _half_state(area: float, outer: float, paused_shape) -> ButtonState:
    if _within(area, RUNNING_HALF[0]) and _within(outer, RUNNING_HALF[1]):
        return ButtonState.RUNNING
    if _within(area, paused_shape[0]) and _within(outer, paused_shape[1]):
        return ButtonState.PAUSED
    return ButtonState.OTHER


def read_halves(frame: Frame, ui_scaler: float) -> tuple[ButtonState, ButtonState, float] | None:
    """(left half state, right half state, whole normalised area); None when the rows were not captured."""
    box = glyph_box(frame.width, frame.height, ui_scaler)
    if box.height <= 0:
        return None
    n = box.height
    q = n // 4
    half = box.width // 2
    counts = [[0, 0], [0, 0]]  # [side][all, outer]
    block = extract_block(frame, box)
    if block is not None and block.shape[:2] == (n, box.width):
        lit = block[..., :3].min(axis=2) > GLYPH_BRIGHT
        for side, part in ((0, lit[:, :half]), (1, lit[:, box.width - half:])):
            per_row = part.sum(axis=1)
            counts[side][0] = int(per_row.sum())
            counts[side][1] = int(per_row[:q].sum() + per_row[n - q:].sum())
    else:
        for i, rect in enumerate(glyph_rows(frame.width, frame.height, ui_scaler)):
            row = extract_row_rgb(frame, rect)
            if len(row) != rect.width:
                return None
            outer = i < q or i >= n - q
            for side, part in ((0, row[:half]), (1, row[rect.width - half:])):
                c = sum(1 for p in part if min(p[0], p[1], p[2]) > GLYPH_BRIGHT)
                counts[side][0] += c
                if outer:
                    counts[side][1] += c
    norm = (ui_unit(frame.width, frame.height, ui_scaler) * 1.5) ** 2
    states = []
    for side, shape in ((0, PAUSED_LEFT), (1, PAUSED_RIGHT)):
        total, outer = counts[side]
        states.append(_half_state(total / norm, outer / total if total else 0.0, shape))
    whole = (counts[0][0] + counts[1][0]) / norm
    return states[0], states[1], whole


def read_pause_button(frame: Frame, ui_scaler: float) -> tuple[ButtonState | None, float | None]:
    """Return (state, normalised area); state None when the glyph rows were not captured.

    Each half is read on its own, so a touch mark, a cursor or an effect over one half still
    leaves the other: the left half decides, the right half when the left reads neither glyph,
    and two halves that disagree say nothing.
    """
    got = read_halves(frame, ui_scaler)
    if got is None:
        return None, None
    left, right, whole = got
    if left is not ButtonState.OTHER:
        if right is not ButtonState.OTHER and right is not left:
            return ButtonState.OTHER, whole
        return left, whole
    return right, whole
