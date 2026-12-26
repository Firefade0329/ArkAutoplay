"""Battle clock read from the DP bar alone, for stages without the seal bar.

The client keeps one timer for natural DP: every logic frame takes 1/30 s off it, times the recovery speed, and
the bar shows the elapsed share of the period. What changes the speed, and what the recording of 2026-12-24 shows
(1080p60, UI 90%, one DP = 168.3 px):

- plain: 5.61 px a frame, 30 frames a DP, one frame more about every eleventh DP (fixed-point rounding);
- DP below zero (Closure): half speed;
- an operator on the field with "natural DP recovery +x%" (Vulpisfoglia 10/13/15%): x% faster; both multiply;
- contracts and tags leave a half, a third or a quarter of it; how much is read from the first steps of the bar;
- DP at the maximum: the bar turns grey with "MAX" on it, the timer is cleared and stands still;
- the direction wheel dims bar and number to about 60%; the pause menu hides both behind a blur.

So the clock counts steps instead of assuming a fixed 30 frames a DP: from the last position it looks for the
number of frames that lands on the position on screen. While DP is full nothing on screen counts frames; the clock
goes on with real time then and says so (``exact`` turns False). The same holds when the bar was covered for so long
that several whole turns fit what it shows afterwards.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from functools import lru_cache
from math import ceil, log

from ark_costruler.core.color import PixelStrip, extract_row_rgb
from ark_costruler.core.pause_button import ui_unit
from ark_costruler.types import Frame, Rect

STEP = 143165440 / 2**32    # share of a one-second period per logic frame (client: Q32.32, truncated 1/30)
READY = 1 - 42950 / 2**32   # the client's "timer is up" test
NEGATIVE = 0.5              # recovery speed below zero DP

# Distances from the right / bottom edge in reference units (1920x1080 canvas): the scanline through the middle of
# the DP number. (The cost icon left of it is no use as a reference: it plays an effect after every deployment.)
NUMBER_Y = 307.2
NUMBER = (112.0, 20.0)
MINUS_RUN = 26.0            # the minus sign is 31 wide; no digit has a horizontal stroke this long at mid-height
LEAD_LEFT = 13              # pixels left of the ROI that are read as well (the faint first frame of a DP)

FIT_PX = 1.9                # a frame count fits when the bar is this close to where it puts it; when two fit
TIME_COST_PX = 2.0          # (below zero a step is only 2.8 px), a frame off from real time counts like this many pixels
CLEAR_STEP_PX = 2.5         # a step this long is told by the bar alone; shorter ones (slow contracts) say nothing about speed
SLACK_PX = 0.5              # differences up to this are pixel rounding
BOOSTS = (1.0, 1.15, 1.13, 1.10)   # speeds seen in the client's data; tried when the one learned so far does not fit
BASES = (1.0, 1 / 2, 1 / 3, 1 / 4)  # recovery left by contracts and tags: none, -50%, -2/3, -75%
OPEN_SHIFT = -1.1           # in the first point the bar ends this far from where it should (-0.8 recorded, -1.4 live)
OPEN_JUMPS = 3              # the size of a frame's step is believed after this many steps ...
OPEN_PX = 60                # ... and settled when they add up to this many pixels
WALL_NOISE = 0.07           # bar against real time: a pixel and a frame may be this large a share of the stretch
WALL_FINE = 0.012           # and to tell one operator's boost from another's
RUN_FPS = 60.0              # logic frames per second at 2x
SLOW_FPS = 6.0              # and at 0.2x: a unit or card is picked up, which also hides the pause button
SAME_NUMBER = 0.12          # share of the number's scanline that may differ when a menu closes again
OPENING_STAND_S = 0.5       # a battle stands at frame 0 for longer than this while it opens (recorded: 1.55 s)
QUICKEST_RESTART_S = 3.0    # leaving a battle and starting the next one takes at least 4.5 s off the battle screen
EMPTY_BAR_S = 0.2           # an empty bar standing still this long is no battle that runs on (at most four frames look empty)


@dataclass(frozen=True, slots=True)
class CostLook:
    """What one picture shows. ``px`` is None when the bar cannot be read, ``hud`` tells whether the DP panel is there."""

    hud: bool = False
    full: bool = False               # grey bar: DP at the maximum
    px: int | None = None
    started: bool | None = None      # px == 0 only: the first frame of the DP has (True) or has not (False) been counted
    negative: bool | None = None
    number: tuple[bool, ...] = ()    # the number's scanline, to tell whether it is still the same number


EMPTY_LOOK = CostLook()


def bar_strip(roi: Rect) -> Rect:
    """The DP bar's scanline with the few pixels left of it."""
    return Rect(roi.x - LEAD_LEFT, roi.y, roi.width + LEAD_LEFT, roi.height)


@lru_cache(maxsize=16)
def number_strip(width: int, height: int, ui_scaler: float) -> Rect:
    """The scanline through the DP number."""
    k = ui_unit(width, height, ui_scaler)
    x0 = int(width - NUMBER[0] * k)
    return Rect(x0, int(height - NUMBER_Y * k), int(width - NUMBER[1] * k) - x0, 1)


def cost_rois(roi: Rect, width: int, height: int, ui_scaler: float) -> tuple[Rect, Rect]:
    """Scanlines a ROI-only capture backend has to copy for this clock."""
    return bar_strip(roi), number_strip(width, height, ui_scaler)


def _grey(row) -> list[int]:
    """Per pixel the darkest channel: white and grey UI keep their value, coloured scenery goes dark."""
    if isinstance(row, PixelStrip):
        r, g, b = row.channels()
        return [min(p) for p in zip(r.tolist(), g.tolist(), b.tolist())]
    return [min(p) for p in row]


def _median(values):
    s = sorted(values)
    return s[len(s) // 2] if s else 0


def look(frame: Frame, roi: Rect, ui_scaler: float) -> CostLook:
    """Read the DP panel of one picture."""
    strip = number_strip(frame.width, frame.height, ui_scaler)
    row = _grey(extract_row_rgb(frame, strip))
    if len(row) < strip.width:
        return CostLook()
    white = max(row)                                         # how bright white is in this picture (the wheel dims it)
    if (white < 130 or sum(v < 0.45 * white for v in row) < len(row) // 4 or sum(v > 0.93 * white for v in row) < 3
            or max(abs(a - b) for a, b in zip(row, row[4:])) < 0.5 * white):
        return CostLook()                                    # no crisp white digits on a dark panel: a menu is over it
    number = tuple(v > 0.6 * white for v in row)
    run = best = 0
    for on in number:
        run = run + 1 if on else 0
        best = max(best, run)
    px, full, started = _bar(_grey(extract_row_rgb(frame, bar_strip(roi))), white)
    return CostLook(True, full, px, started, best >= MINUS_RUN * ui_unit(frame.width, frame.height, ui_scaler), number)


def _bar(row, white) -> tuple[int | None, bool, bool | None]:
    """(px, full, started) of the bar strip. The bar has to look like one: bright and even, then dark and even."""
    if len(row) <= LEAD_LEFT:
        return None, False, None
    bar, n = row[LEAD_LEFT:], len(row) - LEAD_LEFT
    head = _median(bar[:3])
    if 0.45 * white <= head <= 0.70 * white:
        # grey from end to end (the word MAX in the middle is brighter): DP is full
        ends = bar[1: n // 4] + bar[-n // 4: -2]
        return None, max(ends) - min(ends) <= 0.12 * white, None
    cut = 0.72 * white
    px = next((i for i, v in enumerate(bar) if v < cut), n)
    rest = bar[px + 1: -1]
    if px >= n - 3:
        return px, False, None
    # what follows the bar is the dark track: no bright pixels and no hard edges (a card or an effect has them)
    if max(rest) > 0.62 * white or max((abs(a - b) for a, b in zip(rest, rest[1:])), default=0) > 0.10 * white:
        return None, False, None
    if px:                                                   # the very first pixel is half faint in some layouts
        return (px, False, None) if min(bar[1:px], default=white) >= 0.85 * white else (None, False, None)
    # nothing bright yet: the first frame of a DP only lights up the faint pixels left of the bar
    beside, faint = sum(row[:4]) / 4, sum(row[LEAD_LEFT - 6: LEAD_LEFT - 3]) / 3
    edge = faint - (0.807 * beside + 13.0)
    return 0, False, None if abs(edge) < 3.0 or beside > 0.75 * white else edge > 0


class CostClock:
    """Counts logic frames from the DP bar. ``step`` takes one look; ``frame`` is the count since the battle began."""

    def __init__(self, width: int, lead: float, *, frames_per_dp: int | None = 30) -> None:
        """``frames_per_dp``: None finds out from the first half second of every battle (30, 60, 90 or 120)."""
        self.width, self.lead = width, float(lead)
        self.find_base = frames_per_dp is None
        self.base = 30.0 / max(1, frames_per_dp or 30)
        self.shift = 0.0                                     # how far this window's bar sits from where it should
        self.reset()

    def reset(self) -> None:
        if self.find_base:
            self.base = 1.0
        self.frame: int | None = None
        self.exact = True                                    # False: some frames were taken from real time
        self.blurred = False                                 # an operator's boost came on top of a slow contract
        self.covered = False                                 # the bar could not be read just now
        self.full = self.was_full = False
        self.p = 0.0                                         # elapsed share of the period
        self.boost = 1.0                                     # recovery speed from operators, learned from the steps
        self.negative = False
        self.from_start = False
        self.joined: bool | None = None                      # True: not seen from its beginning (None: cannot say yet)
        self._stood: float | None = None                     # time since the first picture at frame 0
        self._number: tuple[bool, ...] = ()
        self._due = self._most = 0.0                         # frames since the last one counted: by real time, at most
        self._rate = 0.0                                     # frames a second at the last look
        self._hidden = True                                  # the bar was empty in the last picture
        self._shown = False                                  # what the pause button showed last (not running before it is there)
        self._misfit = 0
        self._learn = 0
        self._trail: deque[tuple[int, float]] = deque(maxlen=240)   # (frame, bar position) within one turn
        self._pace: deque[tuple[float, int]] = deque(maxlen=90)
        self._fps = 30.0
        self._t: float | None = None                         # time of the last look
        self._opening = self.find_base                       # still finding out how fast DP recovers here
        self._jumps = [0, 0.0]                               # steps of the bar seen while finding out: pixels, frames
        self._debt_at: float | None = None                   # position before the opening deployment, in pixels
        self._debt_time = 0.0                                # time at half recovery, in logic frames
        self._last: tuple[float, int] | None = None          # (time, px) of the look before
        self._wall: deque[tuple[float, float]] = deque(maxlen=400)   # (time, bar) of a stretch at a known speed
        self._laps = 0
        self._wall_key = None

    @property
    def frames_per_dp(self) -> int | None:
        """Plain recovery here: 30, or 60, 90, 120 where a contract slows it down. None: not known yet."""
        return None if self.frame is None or self._opening else int(round(30 / self.base))

    # -- geometry
    def _px(self, p: float) -> float:
        return p * (self.width + self.lead) - self.lead + self.shift

    def _off(self, p: float, seen: CostLook) -> float:
        """How many pixels the picture differs from progress ``p``; signed, 0 where it cannot be told."""
        at = self._px(p)
        if seen.px == 0:
            fill = at + self.lead - self.shift               # pixels filled, the faint ones left of the ROI included
            if seen.started and fill < 1.0 or seen.started is False and 5.0 < fill < self.width / 2:
                return 9.0
            if at > self.width - 1.5:                        # full and empty are neighbours
                return 0.0
            return min(0.0, 1.0 - at)
        if seen.px >= self.width - 1:
            if at < 1.0 - self.lead / 2:
                return 0.0
            return max(0.0, seen.px - 1.0 - at)
        return seen.px - at

    def _step_px(self, negative) -> float:
        return STEP * self.base * self._pace_of(negative) * (self.width + self.lead)

    def _pace_of(self, negative) -> float:
        return self.boost * (NEGATIVE if negative else 1.0)

    @staticmethod
    def _forward(p: float, rate: float) -> tuple[float, int]:
        p += rate
        return (p - 1.0, 1) if p >= READY else (p, 0)

    def _walk(self, frames: int, old: int, negative: bool):
        """Progress after ``frames`` frames, the first ``old`` of them still at the previous sign of the DP."""
        p, laps = self.p, 0
        for i in range(frames):
            sign = self.negative if i < old else negative
            p, lap = self._forward(p, STEP * self.base * self._pace_of(sign))
            laps += lap
        return p, laps

    # -- one picture
    def step(self, seen: CostLook, t: float, *, running: bool | None, speed: int | None = None) -> int | None:
        """``running``: what the pause button shows; None while it is hidden (unit or card picked up, menu).
        ``speed``: 1 or 2 when the caller can read the speed button; only needed while DP is full."""
        dt, self._t = 0.0 if self._t is None else max(0.0, t - self._t), t
        if self.frame is None:
            return self._start(seen)
        if running is not None:
            self._shown = running
        rate = 0.0
        if running or running is None and seen.hud:          # with the DP panel gone as well it is a menu: time stands still
            self._most += min(dt, 1.0) * (RUN_FPS if running else SLOW_FPS) * 1.25
            if self._shown:                                  # picked up in a pause or still opening: no time goes by
                rate = self._fps if running else SLOW_FPS
        self._due += min(dt, 1.0) * (self._rate + rate) / 2  # the speed changed somewhere between the two pictures
        self._rate = rate
        if not seen.hud or (seen.px is None and not seen.full):
            self.covered = True
            return self.frame
        if seen.full:
            return self._at_max(dt, running, speed, seen)
        if self.full:                                        # DP was spent: the timer starts again from nothing
            self._leave_max()
        self._number = seen.number
        negative = self.negative if seen.negative is None else seen.negative
        if self._opening:
            self._find_base(seen, negative, t, speed, running)
        most = min(2 + ceil(self._most), 400)
        found = self._count(seen, negative, most)
        if found is None and most <= 8:
            learned = self.boost
            for self.boost in BOOSTS:                        # an operator that changes the speed came or went
                found = self._count(seen, negative, most)
                if found is not None:
                    break
            self.boost = learned
        if found is None:
            self._misfit += 1
            self.covered = True
            if self._misfit < 12:
                return self.frame
            found = self._relock(seen, negative)
        self._take(*found, seen, negative)
        if running:
            self._pace.append((t, self.frame))
            while t - self._pace[0][0] > 0.6:
                self._pace.popleft()
            (t0, f0), (t1, f1) = self._pace[0], self._pace[-1]
            if t1 - t0 > 0.2:
                self._fps = 60.0 if (f1 - f0) / (t1 - t0) > 45.0 else 30.0
            self._against_the_wall(seen, t, speed)
        else:
            self._pace.clear()
            if running is False:
                self._due = 0.0                              # a single step out of a pause owes nothing to the one before
        return self.frame

    def _find_base(self, seen: CostLook, negative: bool, t: float, speed: int | None, running: bool | None) -> None:
        """The opening: how far does one frame move the bar? Until some jumps are seen it counts as plain recovery."""
        # A deployment before the first few jumps can put DP below zero. Waiting for it to go positive again
        # would set the frame from the bar after several turns, losing all the turns already counted.
        if negative != (self._debt_at is not None):
            if not negative and self._jumps[1] >= OPEN_JUMPS:
                self._opening = False                         # debt paid unusually early: keep the rate just learned
                return
            self._debt_at = (seen.px + self.lead - OPEN_SHIFT if seen.px else self.lead / 2) if negative else None
            self._last = None
            self._jumps = [0, 0.0]
            self._debt_time = 0.0
        whole = seen.px and seen.px < self.width - 4
        # A 30 Hz game at 2x shows two frames at once. Measure from the first copy of the picture, not the
        # duplicate just before the next jump. Do not count time spent paused, in slow motion or in a hitch.
        if self._last and whole and running and self._last[1] == seen.px and (negative or speed == 2):
            return
        last, self._last = self._last, (t, seen.px) if whole else None
        if last is None or not whole or t - last[0] > 0.1:
            return
        elapsed = (t - last[0]) * 30.0 * (speed or 1)
        if seen.px <= last[1]:
            return
        jumps = self._jumps
        jumps[0] += (seen.px - last[1]) * (2 if negative else 1)
        jumps[1] += 1 if negative else max(1.0, elapsed)
        if negative:
            self._debt_time += elapsed if running else 1
        if jumps[1] < OPEN_JUMPS:
            return
        full = STEP * (self.width + self.lead)
        # At 2x a half-pixel of rounding in the first few jumps can make us overcount and then jump backwards.
        distance = jumps[0] + (SLACK_PX if speed == 2 or negative else 0)
        # Below zero even a whole frame can be invisible (0.7 px at 120 frames per DP). Include the time
        # between jumps, allowing one render of uncertainty at the endpoints.
        frames = max(jumps[1], self._debt_time - (speed or 1))

        def nearest(n):
            return min(BASES, key=lambda b: abs(log(distance / n / (full * b))))

        base = nearest(frames)
        # Between two renders a look can catch the old picture once more: at 2x that is a frame too many, and three jumps
        # of plain recovery look slowed down. A stage that really is slow is still slow with that frame taken off.
        if speed == 2 and not negative and self.base == 1.0 and base < 1.0 and nearest(frames - 1) == 1.0:
            base = 1.0
        # Rounded endpoints can differ by one pixel. Below zero one step can also round away entirely.
        # Changing back and forth on that evidence would make the clock go backwards in a running battle.
        expected = full * self.base * max(jumps[1], self._debt_time)
        if base > self.base and jumps[0] <= expected + (2 * (1 + SLACK_PX) if negative else 1):
            base = self.base
        if base != self.base:
            self.base, self.shift, self._learn = base, OPEN_SHIFT, 0
            progress = seen.px + self.lead - OPEN_SHIFT
            steps = 2 * progress - self._debt_at if negative else progress
            if negative and self._debt_at < self.lead:
                self.exact = False                           # change of sign before the first readable position
            self.frame = int(round(steps / (full * base)))
            self.p = progress / (self.width + self.lead) if negative else self.frame * STEP * base
            self._due, self._most, self._misfit = 0.0, 0.0, 0
            self._hidden = False
            self._trail.clear()
        self._opening = jumps[0] < OPEN_PX

    def _start(self, seen: CostLook) -> int | None:
        if not seen.hud or seen.px is None:
            self.covered = True
            return None
        self.covered = False
        self.negative = bool(seen.negative)
        self._number = seen.number
        self.from_start = seen.px == 0
        self.exact = self.from_start
        self.p = 0.0 if seen.px == 0 else max(0.0, (seen.px + self.lead) / (self.width + self.lead))
        self.frame = int(round(self.p / (STEP * self.base * self._pace_of(self.negative))))
        return self.frame

    def watch_opening(self, dt: float, running: bool | None) -> None:
        """Was the empty bar the count started from the beginning of the battle? There it stands for more than a second
        (without a pause button); in the middle of a battle it is just the first frame or two of a DP."""
        if self.joined is not None or self.frame is None:
            return
        if self.frame != 0 or running is False:
            self.joined, self.exact = True, False
        elif self.covered:
            self._stood = None
        else:
            self._stood = 0.0 if self._stood is None or dt >= OPENING_STAND_S else self._stood + dt
            if self._stood >= OPENING_STAND_S:
                self.joined = False

    def _count(self, seen: CostLook, negative: bool, most: int):
        """The frame count that puts the bar where the picture has it: (frames, progress, laps), or None."""
        best, fits = None, []
        step = self._step_px(negative)
        cost = TIME_COST_PX if step >= CLEAR_STEP_PX else 0.05 * step
        turn = 1.0 / (STEP * self.base * self._pace_of(negative))
        furthest = self._due + 0.75 * turn                   # nearly a whole turn is a step back
        fit = FIT_PX + (1.5 if self._hidden else 0.0)        # the first frames of a DP cannot be told apart
        for n in range(most + 1):
            splits = range(n + 1) if negative != self.negative and n <= 6 else ()
            for old in splits or (0,):
                p, laps = self._walk(n, old, negative)
                off = abs(self._off(p, seen))
                if off > fit or n > furthest:
                    continue
                # once whole turns are possible several counts fit exactly: then real time decides alone
                late = abs(n - self._due)
                rank = off + cost * min(late, 3.0) + 0.1 * (0 < n and bool(splits) and old < n) if most <= 8 else late + 0.1 * off
                if best is None or rank < best[0]:
                    best = rank, (n, p, laps)
                fits.append(n)
        if best is None:
            return None
        if any(abs(n - best[1][0]) > turn / 2 for n in fits):
            self.exact = False                               # covered for so long that only real time tells the turns apart
        return best[1]

    def _relock(self, seen: CostLook, negative: bool):
        """The bar has been readable for a while but not where any count puts it: go by real time, then follow it."""
        p = 0.0 if seen.px == 0 else min(0.999, max(0.0, (seen.px - self.shift + self.lead) / (self.width + self.lead)))
        rate = STEP * self.base * self._pace_of(negative)
        turn = 1.0 / rate
        first = ((p - self.p) % 1.0) / rate
        n = max(0, int(round(first + turn * round((self._due - first) / turn))))   # 0: the bar is a hair behind the count
        self.exact = self.exact and n == 0
        self._trail.clear()
        return n, p, 0

    def _take(self, n: int, p: float, laps: int, seen: CostLook, negative: bool) -> None:
        off = self._off(p, seen)
        if self.from_start and self._learn < 24 and n and 4 <= seen.px <= self.width - 4:
            self._learn += 1                                 # the first second: speed is known, the rest is the window
            self.shift = max(-2.0, min(2.0, self.shift + off / self._learn))
            off = 0.0
        if abs(off) > SLACK_PX:
            p += (off - (SLACK_PX if off > 0 else -SLACK_PX)) / (self.width + self.lead)
            p = max(0.0, p)
        if negative != self.negative or n > 8:
            self._trail.clear()                              # another speed, or a stretch nobody saw
        self.frame += n
        self._laps += laps
        self.p, self.negative = p, negative
        self._hidden = seen.px == 0
        self.covered, self._misfit, self._most = False, 0, 0.0
        # less than a frame is left over; compared with whole counts that is half a frame below to half a frame above
        self._due = max(-0.5, min(0.5, self._due - n))
        if n and 4 <= (seen.px or 0) <= self.width - 4 and self._step_px(False) / self.boost >= CLEAR_STEP_PX:
            self._learn_boost(seen)

    def _learn_boost(self, seen: CostLook) -> None:
        """Recovery speed from how far the bar went over the last frames of the same turn."""
        at = (seen.px - self.shift + self.lead) / (self.width + self.lead)
        if self._trail and at < self._trail[-1][1]:
            self._trail.clear()
        self._trail.append((self.frame, at))
        f1, p1 = self._trail[-1]
        unit = STEP * self.base * (NEGATIVE if self.negative else 1.0)

        def speed(points):
            f0, p0 = points
            return (p1 - p0) / ((f1 - f0) * unit)

        near = next((x for x in reversed(self._trail) if f1 - x[0] >= 7 and p1 - x[1] >= 0.22), None)
        if near is None:
            return
        now = speed(near)
        if abs(now - self.boost) > 0.055 * self.boost:
            while self._trail[0] != near:                    # the speed changed: forget what came before
                self._trail.popleft()
            self.boost = now
        elif p1 - self._trail[0][1] >= 0.4:
            whole = speed(self._trail[0])
            known = min(BOOSTS, key=lambda v: abs(v - whole))
            self.boost = known if abs(known - whole) < 0.012 * known else whole

    def _against_the_wall(self, seen: CostLook, t: float, speed: int | None) -> None:
        """Slow contracts: a frame moves the bar by a pixel or two, so the bar alone cannot tell more frames from longer
        ones. Real time can, over a straight stretch at a known speed. It takes a second or so to notice that an operator
        that speeds recovery up came or went; the few frames that costs are not made up for."""
        wall, key = self._wall, (speed, self.negative)
        if not speed or self._step_px(False) / self.boost >= CLEAR_STEP_PX:
            wall.clear()
            return
        if not 4 <= seen.px <= self.width - 4:
            return                                           # between two points the bar hides a few frames
        at = seen.px + self._laps * (self.width + self.lead)
        if wall and (key != self._wall_key or at < wall[-1][1] or t - wall[-1][0] > 0.5):
            wall.clear()
        self._wall_key = key
        wall.append((t, at))
        fps = 30.0 * speed
        unit = STEP * self.base * (NEGATIVE if self.negative else 1.0) * (self.width + self.lead) * fps

        def noise(x):
            # At 2x a single 30 Hz render can span two logic frames. A shorter stretch can look like a +10% boost.
            return 1 / max(1.0, at - x[1]) + speed / max(1.0, (t - x[0]) * fps)

        near = next((x for x in reversed(wall) if noise(x) <= WALL_NOISE), None)
        for start, room in ((near, WALL_NOISE + 0.01), (wall[0] if noise(wall[0]) <= WALL_FINE else None, 0.008)):
            if start is None:
                continue
            t0, x0 = start
            pace = (at - x0) / (t - t0)                      # pixels a second
            known = min(BOOSTS, key=lambda v: abs(v - pace / unit))
            if known == self.boost or abs(pace / unit / self.boost - 1) < room or abs(pace / unit - known) > 0.05:
                continue
            if any(abs(x0 + pace * (a - t0) - b) > 2.0 for a, b in wall if a >= t0):
                continue                                     # not straight: slow motion or a hitch in between
            self.boost = known
            self.blurred, self.exact = True, False           # noticed a moment late
            wall.clear()
            return

    # -- DP at the maximum
    def _at_max(self, dt: float, running: bool | None, speed: int | None, seen: CostLook) -> int:
        self._number = seen.number
        if not self.full:
            self.full = self.was_full = True
            self.exact = False
            rate = STEP * self.base * self._pace_of(self.negative)
            left = ceil((READY - self.p) / rate)             # the last point came in by itself, unless a skill gave it
            self._gap = left if left <= self._due + 2 else self._due
            self._full_from = self.frame
        elif running or running is None:
            if self._shown:
                self._gap += min(dt, 1.0) * ((30.0 * speed if speed else self._fps) if running else SLOW_FPS)
        self.covered, self._due, self._most, self._misfit = True, 0.0, 0.0, 0
        self.p, self.negative = 0.0, False
        self.frame = self._full_from + int(round(self._gap))
        return self.frame

    def _leave_max(self) -> None:
        self.full, self.p, self.negative = False, 0.0, False
        self._trail.clear()
        self._pace.clear()

    # -- the panel was gone (pause menu, loading) and is back
    def goes_on(self, seen: CostLook, gone_s: float, back_s: float) -> bool | None:
        """Is this still the battle that was counted before? None: cannot say yet.

        The game already runs again while the panel fades in, so the bar may be a few frames further. A new battle
        stands at an empty bar for more than a second, and it cannot begin less than ``QUICKEST_RESTART_S`` after
        the last one was on screen.
        """
        self._t = None                                       # even at MAX the first look back must not include menu time
        quick = gone_s < QUICKEST_RESTART_S
        if seen.px is None and not seen.full:
            return None                                      # digits alone cannot confirm the frame or a new battle
        if seen.px == 0 and not quick and back_s >= EMPTY_BAR_S:
            return False                                     # callers need what is left of the opening
        repaid = self.negative and seen.negative is False
        if seen.px is None or (seen.negative and not self.negative) or self.full:
            if seen.full and (self.full or quick):
                return True
            return None if back_s < 0.5 else quick and self.full
        bare = replace(seen, started=None)
        ahead = 10 + int(back_s * RUN_FPS * 1.25)
        # A sign change from -1 to 0 is possible during the fade. The steps up to the wrap still count at
        # half speed. Confirm the position on the far side before committing them, just as for an ordinary wrap.
        debt, start = 0, self.p
        if repaid:
            step = STEP * self.base * self._pace_of(True)
            debt = max(1, ceil((READY - self.p - SLACK_PX / (self.width + self.lead)) / step))
            start = max(0.0, self.p + debt * step - 1.0)
        p, wrapped = start, repaid
        step = STEP * self.base * self._pace_of(self.negative and not repaid)
        for n in range(ahead + 1 - debt):
            if n:
                p, lap = self._forward(p, step)
                wrapped = wrapped or lap
            if abs(self._off(p, bare)) <= FIT_PX and (quick or (seen.px >= 4 if wrapped else self._same_number(seen))):
                if repaid:
                    self._take(debt, start, 1, CostLook(True, px=0), False)
                self._due = self._most = float(n)
                return True
        if seen.px == 0 and not quick and not wrapped:
            return False
        return None if back_s < 0.5 else False

    def _same_number(self, seen: CostLook) -> bool:
        a, b = self._number, seen.number
        return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= SAME_NUMBER * max(1, len(a))
