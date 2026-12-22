"""The NumPy paths must answer exactly like the pure-Python ones they replace."""

from __future__ import annotations

import random
import unittest

import numpy as np

from ark_costruler.capture.pc.wgc import _RoiLayout, _RoiPixels
from ark_costruler.core.color import (
    PixelStrip,
    extract_block,
    extract_row_rgb,
    is_costbar_white,
    is_orange,
    orange_mask,
    white_mask,
)
from ark_costruler.core.costbar import CostBarFallback
from ark_costruler.core.frontend import extract_runs
from ark_costruler.core.pause_button import glyph_box, glyph_rows, read_halves
from ark_costruler.types import Frame, Rect


def strip(colours) -> PixelStrip:
    return PixelStrip(np.array([(b, g, r, 255) for r, g, b in colours], dtype=np.uint8), True)


def bar_row(rng: random.Random, width: int) -> list[tuple[int, int, int]]:
    """Stretches of orange, white, dark and noise, the way the bars look with effects over them."""
    row: list[tuple[int, int, int]] = []
    while len(row) < width:
        kind = rng.choice(("orange", "dim", "white", "dark", "noise"))
        for _ in range(rng.choice((1, 2, 3, 4, 11, 12, 13, 14, 40, 90))):
            row.append(
                {
                    "orange": (252, 83, 17),
                    "dim": (126, 42, 9),
                    "white": (rng.randint(180, 255),) * 3,
                    "dark": (20, 20, 22),
                    "noise": tuple(rng.randint(0, 255) for _ in range(3)),
                }[kind]
            )
    return row[:width]


class FastPixelTests(unittest.TestCase):
    def test_colour_masks_answer_like_the_single_pixel_rules(self) -> None:
        levels = sorted({*range(0, 256, 9), 89, 90, 91, 184, 185, 186, 219, 220, 221, 255})
        colours = [(r, g, b) for r in levels for g in levels for b in levels]
        row = strip(colours)
        self.assertEqual(orange_mask(row).tolist(), [is_orange(p) for p in colours])
        self.assertEqual(white_mask(row).tolist(), [is_costbar_white(p) for p in colours])

    def test_runs_and_cost_bar_are_the_same_on_a_strip_and_on_a_list(self) -> None:
        rng = random.Random(5)
        for i in range(300):
            row = bar_row(rng, 420)
            self.assertEqual(extract_runs(strip(row)), extract_runs(row), i)
            as_array = np.array([row], dtype=np.uint8)
            roi = Rect(0, 0, 420, 1)
            fast = Frame(width=420, height=1, pixels=as_array, timestamp_s=0.0)
            slow = Frame(width=420, height=1, pixels=None, timestamp_s=0.0, row_sampler=lambda _r, row=row: row)
            bar = CostBarFallback(roi)
            self.assertIsInstance(extract_row_rgb(fast, roi), PixelStrip)
            self.assertEqual(bar._measure_white_px(fast), bar._measure_white_px(slow), i)

    def test_strip_reads_like_a_list_of_tuples(self) -> None:
        colours = [(1, 2, 3), (4, 5, 6), (7, 8, 9)]
        row = strip(colours)
        self.assertEqual((len(row), row[1], row[-1], row[1:], list(row)), (3, (4, 5, 6), (7, 8, 9), colours[1:], colours))
        self.assertEqual(row, colours)

    def test_pause_button_is_the_same_from_a_block_and_from_rows(self) -> None:
        rng = np.random.default_rng(3)
        for w, h, ui in ((1920, 1080, 0.9), (1920, 1080, 1.0), (2560, 1440, 0.9)):
            box = glyph_box(w, h, ui)
            self.assertEqual([(r.x, r.y, r.width) for r in glyph_rows(w, h, ui)],
                             [(box.x, box.y + i, box.width) for i in range(box.height)])
            for density in (0.0, 0.2, 0.5, 0.9):
                img = np.zeros((h, w, 3), dtype=np.uint8)
                lit = rng.random((box.height, box.width)) < density
                img[box.y : box.bottom, box.x : box.right][lit] = 255
                rows = Frame(width=w, height=h, pixels=None, timestamp_s=0.0,
                             row_sampler=lambda r, img=img: [tuple(p) for p in img[r.center_y, r.x : r.right].tolist()])
                self.assertEqual(read_halves(Frame(width=w, height=h, pixels=img, timestamp_s=0.0), ui), read_halves(rows, ui))


class RoiLayoutTests(unittest.TestCase):
    def test_every_row_and_block_comes_back_from_where_it_was_put(self) -> None:
        rng = random.Random(11)
        screen = np.random.default_rng(1).integers(0, 256, (300, 500, 4), dtype=np.uint8)
        for _ in range(60):
            rois = [Rect(rng.randrange(0, 200), rng.randrange(0, 280), rng.randrange(1, 300), rng.choice((1, 5))) for _ in range(6)]
            box = Rect(rng.randrange(0, 400), rng.randrange(0, 200), 60, 50)          # a glyph box, listed row by row
            rois += [Rect(box.x, y, box.width, 1) for y in range(box.y, box.bottom)]
            layout = _RoiLayout(rois)
            staging = np.zeros((layout.height, layout.width, 4), dtype=np.uint8)
            used = np.zeros((layout.height, layout.width), dtype=int)
            for b, x, y in layout.blocks:
                staging[y : y + b.height, x : x + b.width] = screen[b.y : b.bottom, b.x : b.right]
                used[y : y + b.height, x : x + b.width] += 1
            self.assertLessEqual(used.max(), 1)                                      # nothing copied over anything else
            px = _RoiPixels(layout, staging, set())
            for r in rois:
                want = [(int(p[2]), int(p[1]), int(p[0])) for p in screen[r.center_y, r.x : r.right]]
                self.assertEqual(px.row(r), want)
            self.assertTrue((px.block(box) == screen[box.y : box.bottom, box.x : box.right]).all())
            self.assertEqual(px.row(Rect(499, 299, 1, 1)), ())                       # never asked for

    def test_a_rectangle_that_failed_to_copy_reads_as_missing(self) -> None:
        a, b = Rect(0, 0, 10, 1), Rect(0, 5, 10, 1)
        layout = _RoiLayout([a, b])
        px = _RoiPixels(layout, np.zeros((layout.height, layout.width, 4), dtype=np.uint8), {a})
        self.assertEqual((px.row(a), len(px.row(b)), px.block(a)), ((), 10, None))
        self.assertIsNone(extract_block(Frame(width=20, height=20, pixels=None, timestamp_s=0.0, block_sampler=px.block), a))


if __name__ == "__main__":
    unittest.main()
