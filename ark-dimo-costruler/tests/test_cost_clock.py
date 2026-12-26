"""The DP-bar clock for stages without the seal bar (core/cost_clock.py).

``data/cost_clock_two_battles_1080p.json.gz`` is what one recording shows (2026-12-24, CN client, 1920x1080 with a
1918 px wide window, UI 90%, 60 fps): stage 1-7 and stage 7-18 in practice mode, with Closure (DP below zero), Vulpisfoglia
(+15% natural recovery), 1x / 2x / 0.2x, pauses, the pause menu, cards dragged over the bar and DP at 99. ``runs`` holds
the looks of consecutive pictures: [pictures, hud, full, px, started, negative, button, speed, number], ``strips`` the
raw scanlines of single pictures. Independent of the bar, frames have to follow real time while the speed button and
the pause button say the game runs: 30 a second at 1x, 60 at 2x.

``data/cost_clock_live_battle_1080p.json.gz`` is stage 1-7 again (2026-12-26, same PC), recorded while the clock ran next
to the game, all of it at 1x: the clock on the live picture ended two frames ahead of the same clock on the recording.

``data/cost_clock_slow_contract_1080p.json.gz`` is H5-1 with the tag "natural DP recovery -75%" (2026-12-26, same PC): 120
frames a point, Closure below zero, Vulpisfoglia for part of it. ``frames`` holds the frame of every picture, worked out over
the whole recording at once: there a frame puts the bar at floor(progress * 168.25 - 6.58), to the pixel.
"""

from __future__ import annotations

import gzip
import json
import random
import unittest
from pathlib import Path
from statistics import median

from ark_costruler.capture.registry import cost_clock_rois
from ark_costruler.config import resolve_profile
from ark_costruler.core.clock import OrangeClock
from ark_costruler.core.cost_clock import EMPTY_LOOK, STEP, CostClock, CostLook, bar_strip, look, number_strip
from ark_costruler.types import ClockSource, Frame

DATA = Path(__file__).parent / "data" / "cost_clock_two_battles_1080p.json.gz"
LIVE = Path(__file__).parent / "data" / "cost_clock_live_battle_1080p.json.gz"
SLOW = Path(__file__).parent / "data" / "cost_clock_slow_contract_1080p.json.gz"
PROFILE = resolve_profile("pc_1080p", None)
ROI, LEAD = PROFILE.cost_bar_roi, PROFILE.cost_bar_lead_px


def load(path=DATA):
    return json.loads(gzip.decompress(path.read_bytes()))


def pictures(name):
    """[(t, look, button, speed)] of one recorded battle, 60 pictures a second."""
    battle = {**load()["battles"], **load(LIVE)["battles"], **load(SLOW)["battles"]}[name]
    t, out = battle["t0"], []
    for count, hud, full, px, started, negative, button, speed, number in battle["runs"]:
        seen = CostLook(bool(hud), bool(full), px, None if started is None else bool(started),
                        None if negative is None else bool(negative), tuple(c == "1" for c in bin(int(number, 16))[3:]) if number else ())
        for _ in range(count):
            out.append((t, seen, button, speed))
            t += 1 / 60
    return out


def replay(name, *, tell_speed=True, frames_per_dp=30):
    """Feed one battle; return (clock, [(t, frame, button, speed, exact, look)])."""
    clock, out = CostClock(ROI.width, LEAD, frames_per_dp=frames_per_dp), []
    for t, seen, button, speed in pictures(name):
        running = None if button is None else bool(button)
        frame = clock.step(seen, t, running=running, speed=speed or None if tell_speed else None)
        clock.watch_opening(1 / 60, running)
        out.append((t, frame, button, speed, clock.exact, seen))
    return clock, out


def look_times(seed, t0, t1):
    """When the clock thread looks at the screen: about 60 times a second, a little late every time, now and then a lot."""
    rnd = random.Random(seed)
    t = t0 + rnd.random() / 60
    while t < t1:
        yield t
        t += 1 / 60 + abs(rnd.gauss(0, 0.0008)) + (rnd.uniform(0.01, 0.04) if rnd.random() < 0.004 else 0.0)


def stretches(out):
    """Stretches of at least 0.3 s with the game running at one shown speed: (t0, t1, speed, frames counted)."""
    found, start = [], None
    for i, (t, _f, button, speed, _e, _s) in enumerate([*out, (0, 0, 0, 0, 0, 0)]):
        on = button == 1 and speed in (1, 2) and _f is not None
        if start is not None and (not on or out[start][3] != speed):
            a, b = out[start], out[i - 1]
            if b[0] - a[0] >= 0.3:
                found.append((a[0], b[0], a[3], b[1] - a[1]))
            start = None
        if on and start is None:
            start = i
    return found


class RecordedBattles(unittest.TestCase):
    def test_frames_follow_real_time_wherever_the_buttons_show_it(self):
        for name, least in (("1-7", 40), ("7-18", 50), ("1-7 again", 40)):
            _clock, out = replay(name)
            found = stretches(out)
            self.assertGreaterEqual(len(found), least, name)
            off = [(round(a, 2), round(b, 2), v, n, round((b - a) * 30 * v, 1)) for a, b, v, n in found if abs(n - (b - a) * 30 * v) > 1.6]
            self.assertEqual(off, [], name)

    def test_no_frame_is_slipped_at_1x(self):
        """Against real time the count may not shift by a frame anywhere inside a stretch at 1x (two pictures a frame).
        At 2x a recording at 60 fps cannot show this: pictures repeat and skip by themselves."""
        for name, least in (("1-7", 1200), ("7-18", 2000), ("1-7 again", 3400)):
            out, i, seen, bad = replay(name)[1], 0, 0, []
            while i < len(out):
                j = i
                while j < len(out) and out[j][2] == 1 and out[j][3] == 1 and not out[j][5].full:
                    j += 1
                moves = [(out[k][0], out[k][1]) for k in range(i + 1, j) if out[k][1] != out[k - 1][1]]
                if len(moves) >= 8:
                    seen += len(moves)
                    late = [f - 30 * t for t, f in moves]
                    slip = median(late[-4:]) - median(late[:4])
                    if abs(slip) > 0.6:
                        bad.append((round(out[i][0], 2), round(out[j - 1][0], 2), round(slip, 2)))
                i = max(j, i + 1)
            self.assertEqual(bad, [], name)
            self.assertGreater(seen, least, name)

    def test_looking_off_the_beat_of_the_pictures_counts_the_same(self):
        """The recording has two pictures a frame, evenly; live the clock looks a little earlier or later each time. DP coming
        back from below zero just as a point fills shows nothing of the step: the live clock counted 2 frames for 1 there."""
        for name, last in (("1-7 again", 3682), ("1-7", 3227), ("7-18", 4340)):
            shown = pictures(name)
            stop = next((i for i, x in enumerate(shown) if x[1].full), len(shown))
            for seed in range(1, 6):
                clock, i = CostClock(ROI.width, LEAD), 0
                for t in look_times(seed, shown[0][0], shown[stop - 1][0] + 1 / 60):
                    while i + 1 < stop and shown[i + 1][0] + 0.003 <= t:
                        i += 1
                    clock.step(shown[i][1], t, running=None if shown[i][2] is None else bool(shown[i][2]), speed=shown[i][3] or None)
                self.assertLessEqual(last - 1, clock.frame, (name, seed))
                self.assertLessEqual(clock.frame, last, (name, seed))

    def test_every_frame_is_exact_until_dp_is_full(self):
        for name, at_full in (("1-7", 3227), ("7-18", 4340)):
            _clock, out = replay(name)
            first = next(i for i, o in enumerate(out) if o[5].full)
            self.assertTrue(all(o[4] for o in out[:first]), name)
            self.assertIs(_clock.joined, False, name)        # the opening was seen
            self.assertEqual(out[first][1], at_full, name)
            self.assertFalse(any(o[4] for o in out[first:]), name)

    def test_the_count_never_goes_back_and_never_leaps(self):
        for name in ("1-7", "7-18"):
            seq = [o[1] for o in replay(name)[1] if o[1] is not None]
            self.assertEqual([(a, b) for a, b in zip(seq, seq[1:]) if not 0 <= b - a <= 5], [], name)

    def test_the_pause_menu_costs_no_frames(self):
        _clock, out = replay("1-7")                          # menus at 183.7..187.6 (paused) and 198.6..200.4 (running)
        at = lambda t: min(out, key=lambda o: abs(o[0] - t))[1]  # noqa: E731
        self.assertLessEqual(at(187.6) - at(183.6), 3)
        self.assertLessEqual(at(200.4) - at(198.6), 3)

    def test_what_single_pictures_show(self):
        width = load()["number_width"]
        self.assertEqual(width, number_strip(1920, 1080, 0.9).width)
        for item in load()["strips"]:
            rows = {bar_strip(ROI): item["bar"], number_strip(1920, 1080, 0.9): item["number"]}
            frame = Frame(1920, 1080, 0.0, row_sampler=lambda r, rows=rows: [(v, v, v) for v in rows.get(r, [])])
            seen = look(frame, ROI, 0.9)
            self.assertEqual([seen.hud, seen.full, seen.px, seen.negative], item["look"], item["t"])


class Game:
    """The client's own DP timer and bar (BattleCostManager.UpdateCost, UICostPanel): integers, Q32.32."""

    PERIOD, DT, READY = 2**32, 143165440, 42950

    def __init__(self, width=ROI.width, lead=LEAD, period_s=1.0):
        self.width, self.lead, self.period = width, lead, int(self.PERIOD * period_s)
        self.left, self.frame, self.boost, self.cost = self.period, 0, 1.0, 10

    def tick(self):
        self.frame += 1
        self.left -= int(self.DT * self.boost * (0.5 if self.cost < 0 else 1.0))
        if self.left <= self.READY:
            self.left += self.period
            self.cost += 1

    def look(self):
        p = 1 - self.left / self.period
        px = max(0, min(self.width, round(p * (self.width + self.lead) - self.lead)))
        filled = p * (self.width + self.lead)
        started = None if px or 1.5 < filled < 3.5 else filled >= 3.5
        return CostLook(True, False, px, started, self.cost < 0, tuple(bool(self.cost + 8 >> i & 1) for i in range(7)))


class ClientRules(unittest.TestCase):
    def follow(self, game, frames, *, pictures=2, clock=None, t=0.0, events=None):
        clock = clock or CostClock(game.width, game.lead)
        wrong = []
        for _ in range(frames):
            for _k in range(pictures):
                t += 1 / 60
                got = clock.step(game.look(), t, running=True)
                if got != game.frame:
                    wrong.append((game.frame, got))
            if events and game.frame in events:
                events[game.frame](game)
            game.tick()
        return clock, wrong, t

    def test_plain_recovery_including_the_long_eleventh_point(self):
        clock, wrong, _ = self.follow(Game(), 1500)
        self.assertEqual((wrong, clock.exact), ([], True))

    def test_every_layout(self):
        for name in ("pc_1080p", "pc_1440p"):
            p = resolve_profile(name, None)
            for roi, lead in ((p.cost_bar_roi, p.cost_bar_lead_px), (p.alt_ui_scale.cost_bar_roi, p.alt_ui_scale.cost_bar_lead_px)):
                self.assertEqual(self.follow(Game(roi.width, lead), 700)[1], [], (name, roi))

    def test_below_zero_and_faster_recovery_multiply(self):
        """The count is right within one frame while a change of speed is being learned, and exact afterwards."""
        def deploy(boost, cost):
            def f(g):
                g.boost, g.cost = boost, cost
            return f
        for boost in (1.10, 1.13, 1.15):
            events = {97: deploy(boost, 5), 400: deploy(boost, -4), 900: deploy(1.0, -2), 1300: deploy(1.0, 20)}
            clock, wrong, _ = self.follow(Game(), 1800, events=events)
            self.assertEqual([w for w in wrong if abs(w[0] - w[1]) > 1], [], boost)
            self.assertLess(len(wrong), 40, boost)
            self.assertEqual(self.follow(Game(), 0, clock=clock)[1], [])
            self.assertEqual([w for w in wrong if w[0] > 1320], [], boost)

    def test_a_contract_with_a_quarter_of_the_recovery(self):
        """120 frames a point, 1.4 px a frame (0.7 below zero): single frames blur, but nothing adds up."""
        def cost(value):
            return lambda g: setattr(g, "cost", value)
        for pictures in (1, 2, 3, 4):                        # 2x, 1x, and a game that lags: real time must not add frames
            clock = CostClock(ROI.width, LEAD, frames_per_dp=120)
            clock, wrong, _ = self.follow(Game(period_s=4.0), 1500, pictures=pictures, clock=clock, events={300: cost(-3), 700: cost(5)})
            # the first frames of a point (4, below zero 9) show nothing; what was guessed there is made up for right after
            self.assertLess(sum(abs(a - b) > 3 for a, b in wrong), 60, pictures)
            self.assertLessEqual(max(abs(a - b) for a, b in wrong), 7, pictures)
            self.assertEqual((clock.boost, clock.exact), (1.0, True), pictures)

    def test_a_bar_a_hair_behind_after_a_long_pause_is_not_a_whole_turn(self):
        """Paused in the first frames of a point, a unit picked up for seconds (no pause button, bar covered), then the bar
        reads one frame less than counted: that is no turn of 29 frames (a recording at 0.25x recovery, 2026-12-18)."""
        for frames_per_dp, period, into in ((30, 1.0, 1), (120, 4.0, 5)):
            game = Game(period_s=period)
            clock, _, t = self.follow(game, frames_per_dp + into, clock=CostClock(ROI.width, LEAD, frames_per_dp=frames_per_dp))
            at = clock.step(game.look(), t, running=False)
            self.assertEqual(at, frames_per_dp + into)
            covered, behind = (CostLook(True, False, px, started, False, (True,)) for px, started in ((None, None), (0, False)))
            for i in range(1200):
                t += 1 / 60
                clock.step(covered if i < 1100 else behind, t, running=None)
            self.assertLessEqual(clock.frame - at, 1, frames_per_dp)
            self.assertTrue(clock.exact)

    def test_frame_steps_out_of_a_pause_are_seen_one_by_one(self):
        """Also the first two frames of a point, which show no bright pixel: the faint ones left of the bar tell them apart."""
        for cost, boost in ((10, 1.0), (-3, 1.0), (10, 1.15), (-3, 1.15)):
            game, clock, t = Game(), CostClock(ROI.width, LEAD), 0.0
            game.boost, game.cost = boost, cost
            clock.step(game.look(), t, running=False)
            clock.boost = boost
            for _ in range(150):
                game.tick()
                if cost < 0:
                    game.cost = cost
                t += 0.02
                clock.step(game.look(), t, running=True)     # the one picture in between
                for _k in range(6):
                    t += 1 / 60
                    clock.step(game.look(), t, running=False)
                self.assertLessEqual(abs(clock.frame - game.frame), 0 if game.look().px or game.look().started is not None else 1, (cost, boost, game.frame))

    def test_units_deployed_in_a_pause_add_no_frames(self):
        """The way the axis runner plays: pause, pick up a card (bar covered), DP goes below zero, go on; looked at off the beat."""
        for boost in (1.0, 1.15):
            wrong = []
            for seed in range(8):
                rnd = random.Random(seed)
                game, clock = Game(), CostClock(ROI.width, LEAD)
                due, pause, phase, last = 100, 0.0, 0.0, 0.0
                for t in look_times(seed, 0.0, 45.0):
                    if t > 1.6 and pause <= 0:
                        phase += (t - last) * 30
                    pause -= t - last
                    last = t
                    while phase >= 1 and pause <= 0:
                        phase -= 1
                        game.tick()
                        if game.frame == due:
                            due, pause = due + rnd.randint(60, 160), 1.0
                    if 0.2 < pause < 0.5:                    # the card is over the bar
                        clock.step(CostLook(True, False, None, None, game.cost < 0, ()), t, running=None)
                        continue
                    if 0 < pause <= 0.2 and game.cost >= 0:
                        game.cost, game.boost = game.cost - 20, boost
                    clock.step(game.look(), t, running=pause <= 0 if t > 1.6 else None)
                wrong.append(clock.frame - game.frame)
            self.assertEqual(wrong, [0] * 8, boost)

    def test_an_opening_that_fades_in_is_still_the_opening(self):
        """While the screen fades in, the faint pixels left of the bar say neither yes nor no for a few pictures (recorded
        2026-12-26, 0.2 s in). No time goes by before the pause button is there: that is still frame 0 of a battle seen whole."""
        for at in (6, 12, 30, 60):
            game, clock, got = Game(), CostClock(ROI.width, LEAD), []
            unsure = CostLook(True, False, 0, None, False, game.look().number)
            for i in range(93):                              # 1.55 s at frame 0, no pause button yet
                got.append(clock.step(unsure if at <= i < at + 4 else game.look(), i / 60, running=None))
                clock.watch_opening(1 / 60, None)
            self.assertEqual(set(got), {0}, at)
            for i in range(93, 213):
                game.tick() if i % 2 else None
                running = True if game.frame > 1 else None
                got.append(clock.step(game.look(), i / 60, running=running))
                clock.watch_opening(1 / 60, running)
            self.assertEqual((got[-1], game.frame, clock.exact, clock.joined), (60, 60, True, False), at)

    def test_a_covered_bar_is_counted_over(self):
        """Covered for more than a turn, only real time says how many turns it were: right, but no longer sure."""
        for gap, sure in ((3, True), (20, True), (47, False), (95, False)):
            game = Game()
            clock, _, t = self.follow(game, 200)
            for _ in range(gap):
                for _k in range(2):
                    t += 1 / 60
                    clock.step(CostLook(True, False, None, None, False, ()), t, running=True)
                    self.assertTrue(clock.covered)
                game.tick()
            _, wrong, _ = self.follow(game, 60, clock=clock, t=t)
            self.assertEqual((wrong, clock.exact), ([], sure), gap)

    def test_a_game_that_hung_behind_a_covered_bar_is_not_called_exact(self):
        game = Game()
        clock, _, t = self.follow(game, 200)
        for i in range(120):                                 # two seconds, the game hangs in the second one
            t += 1 / 60
            clock.step(CostLook(True, False, None, None, False, ()), t, running=True)
            if i < 60 and i % 2:
                game.tick()
        clock.step(game.look(), t + 1 / 60, running=True)
        self.assertNotEqual(clock.frame, game.frame)         # nothing on screen tells: a whole turn too many
        self.assertFalse(clock.exact)

    def test_full_dp_goes_on_with_real_time_and_says_so(self):
        game = Game()
        clock, _, t = self.follow(game, 200)
        full = CostLook(True, True, None, None, False, (True,))
        for _ in range(300):
            t += 1 / 60
            clock.step(full, t, running=True, speed=2)
        self.assertFalse(clock.exact)
        self.assertTrue(clock.full)
        self.assertAlmostEqual(clock.frame, 200 + 300, delta=30)
        at = clock.frame
        for _ in range(60):
            t += 1 / 60
            clock.step(full, t, running=False)
        self.assertEqual(clock.frame, at)
        spent = Game()
        for _ in range(40):
            t += 1 / 30
            clock.step(spent.look(), t, running=True)
            spent.tick()
        self.assertAlmostEqual(clock.frame, at + 39, delta=1)


class SlowContracts(unittest.TestCase):
    """Contracts and tags that slow natural recovery down: 60, 90 or 120 frames a point, found out by the clock itself."""

    def recording(self, frames_per_dp=None):
        clock, out = replay("H5-1", frames_per_dp=frames_per_dp)
        truth = [f for n, f in load(SLOW)["battles"]["H5-1"]["frames"] for _ in range(n)]
        self.assertEqual(len(out), len(truth))
        return clock, [(want, got[1] - want, got[4]) for want, got in zip(truth, out)]

    def test_the_recorded_contract_with_closure_below_zero(self):
        clock, off = self.recording()
        self.assertEqual(clock.frames_per_dp, 120)
        before = [(want, d, exact) for want, d, exact in off if 10 <= want < 420]      # known from frame 9; Vulpisfoglia comes at 425
        self.assertGreater(sum(abs(d) <= 1 for _, d, _ in before) / len(before), 0.98)
        self.assertLessEqual(max(abs(d) for _, d, _ in before), 2)
        self.assertTrue(all(exact for *_, exact in before))

    def test_a_faster_recovery_on_top_of_it_is_noticed_and_said(self):
        clock, off = self.recording()
        self.assertLessEqual(max(abs(d) for want, d, _ in off if want >= 10), 12)      # was 160 at the end
        self.assertEqual((clock.boost, clock.blurred, clock.exact), (1.0, True, False))   # she left at frame 1768
        gone = [d for want, d, _ in off if want > 1850]
        self.assertLessEqual(max(gone) - min(gone), 4)                                 # nothing adds up without her

    def boosted(self, boost, *, slow_motion=False):
        """A quarter of the recovery with a boost from frame 60 on, at 1x; (clock, the boosts it went through)."""
        game, clock, t, went = Game(period_s=4.0), CostClock(ROI.width, LEAD, frames_per_dp=None), 0.0, []
        while game.frame < 1500:
            crawl = slow_motion and game.frame > 700 and game.frame % 50 < 3    # a unit is clicked: the button still shows
            for _ in range(10 if crawl else 2):
                t += 1 / 60
                clock.step(game.look(), t, running=True, speed=1)
                if not went or went[-1] != clock.boost:
                    went.append(clock.boost)
            game.tick()
            if game.frame == 60:
                game.boost = boost
        return clock, went

    def test_which_boost_it_is(self):
        for boost in (1.10, 1.13, 1.15):
            self.assertEqual(self.boosted(boost)[0].boost, boost)

    def test_slow_motion_is_not_taken_for_an_operator_that_left(self):
        self.assertEqual(self.boosted(1.15, slow_motion=True)[1][-1], 1.15)
        self.assertNotIn(1.0, self.boosted(1.15, slow_motion=True)[1][1:])

    def test_battles_without_a_contract_are_counted_as_before(self):
        for name in (*load()["battles"], *load(LIVE)["battles"]):
            clock, found = replay(name, frames_per_dp=None)
            self.assertEqual(clock.frames_per_dp, 30, name)
            self.assertEqual([r[1] for r in found], [r[1] for r in replay(name)[1]], name)

    def play(self, period_s, speed, seed, *, step_from=None, hitch=None, looks=1.0):
        """An opening looked at 57 times a second, off the beat. (clock, [(frame, counted)])"""
        rnd, game = random.Random(seed), Game(period_s=period_s)
        clock, t, out = CostClock(ROI.width, LEAD, frames_per_dp=None), 0.0, []

        def see(running):
            out.append((game.frame, clock.step(game.look(), t, running=running, speed=speed if running is not None else None)))
            clock.watch_opening(1 / 60, running)

        for _ in range(90):
            t += 1 / 60
            see(None)
        button, due = t + rnd.uniform(1, 3) / 30 / speed, t
        while game.frame < 240:
            t += rnd.uniform(0.0155, 0.0185) * looks
            if step_from is not None and game.frame >= step_from:
                step_from = None
                for _ in range(5):                           # paused, one frame at a time
                    for _ in range(6):
                        t += 1 / 60
                        see(False)
                    game.tick()
                due = t + 1 / 30 / speed
            if hitch and game.frame >= hitch[0]:
                due, hitch = due + hitch[1], None
            while due <= t:
                game.tick()
                due += 1 / 30 / speed
            see(True if t >= button else None)
        return clock, out

    def test_every_recovery_speed_is_found_at_the_opening(self):
        for period_s, want in ((1.0, 30), (2.0, 60), (3.0, 90), (4.0, 120)):
            for speed in (1, 2):
                for how in ({}, {"step_from": 3}, {"step_from": 7}, {"hitch": (4, 0.3)}, {"hitch": (10, 0.1)}, {"looks": 2.0}):
                    for seed in range(4):
                        clock, out = self.play(period_s, speed, seed, **how)
                        self.assertEqual(clock.frames_per_dp, want, (speed, how, seed))
                        self.assertLessEqual(max(abs(a - b) for a, b in out if a >= 24), 2, (want, speed, how, seed))

    def test_two_logic_frames_per_render_at_double_speed(self):
        """A 30 Hz game at 2x renders two steps together. Capture still samples the screen at 60 Hz."""
        for period in (2, 3, 4, 1):
            game, clock = Game(period_s=period), CostClock(ROI.width, LEAD, frames_per_dp=None)
            for i in range(200):
                for j in range(2):
                    got = clock.step(game.look(), (2 * i + j) / 60, running=True, speed=2)
                if i == 40:
                    self.assertEqual(clock.frames_per_dp, period * 30)
                if i >= 40 and 5 < game.look().px < 155:
                    self.assertLessEqual(abs(game.frame - got), 2, (period, game.frame, got))
                game.tick()
                game.tick()

    def test_three_copies_of_a_render_do_not_shorten_the_opening(self):
        # Still 30 renders and 60 looks per second. A look close to the next render can fall on either side.
        for period in (4, 3, 2, 1):
            game, clock = Game(period_s=period), CostClock(ROI.width, LEAD, frames_per_dp=None)
            i = 0
            for copies in (2, 2, 2, 1, 3) * 16:
                for _ in range(copies):
                    got = clock.step(game.look(), i / 60, running=True, speed=2)
                    i += 1
                game.tick()
                game.tick()
            self.assertEqual(clock.frames_per_dp, period * 30)
            self.assertAlmostEqual(got, game.frame - 2, delta=2)

    def test_an_old_picture_seen_again_does_not_make_a_plain_stage_slow(self):
        # 2x at 144 fps: a look just before the next render gets the old picture again; three looks later it has caught up.
        for late in range(1, 9):
            game, clock, went = Game(), CostClock(ROI.width, LEAD, frames_per_dp=None), []
            for i in range(120):
                went.append(clock.step(game.look(), i / 60, running=True, speed=2))
                self.assertLessEqual(abs(went[-1] - game.frame), 1, (late, went))
                for _ in range(0 if i == late else 2 if i == late + 3 else 1):
                    game.tick()
            self.assertEqual((went, clock.frames_per_dp), (sorted(went), 30), late)

    def test_two_frame_render_jitter_is_not_a_recovery_boost(self):
        game, clock = Game(period_s=4), CostClock(ROI.width, LEAD, frames_per_dp=120)
        for i in range(600):
            t = i / 59                               # capture and render clocks drift through each other
            while game.frame < int(t * 30) * 2:
                game.tick()
            got = clock.step(game.look(), t, running=True, speed=2)
            self.assertEqual(clock.boost, 1.0, game.frame)
        self.assertLessEqual(abs(got - game.frame), 2)
        game.boost = 1.10
        for i in range(600, 960):
            t = i / 59
            while game.frame < int(t * 30) * 2:
                game.tick()
            clock.step(game.look(), t, running=True, speed=2)
        self.assertEqual(clock.boost, 1.10)

    def test_early_debt_does_not_restart_the_count_when_the_debt_is_paid(self):
        """A deployment in the opening pause can put DP below zero before three jumps have been seen."""
        for period in (4, 3, 2, 1):
            for speed in (1, 2):
                game, clock = Game(period_s=period), CostClock(ROI.width, LEAD, frames_per_dp=None)
                t, prev = 0.0, 0
                for _ in range(90):
                    t += 1 / 60
                    clock.step(game.look(), t, running=None)
                for f in range(620):
                    if f == 6:
                        for i in range(60):
                            if i == 30:
                                game.cost = -2
                            t += 1 / 60
                            clock.step(game.look(), t, running=False, speed=speed)
                    for _ in range(2 // speed):
                        t += 1 / 60
                        got = clock.step(game.look(), t, running=True, speed=speed)
                        self.assertGreaterEqual(got, prev - 1, (period, speed, f))
                        prev = got
                    if f == 80:
                        self.assertEqual(clock.frames_per_dp, period * 30, (period, speed))
                    if f > 80 and 6 <= game.look().px <= 155:
                        self.assertLessEqual(abs(f - got), 3, (period, speed, f))
                    game.tick()
                self.assertGreaterEqual(game.cost, 0)

    def test_the_next_battle_is_looked_at_anew(self):
        clock, _ = self.play(4.0, 1, 0)
        clock.reset()
        self.assertIsNone(clock.frames_per_dp)
        game, t = Game(), 100.0
        for i in range(400):
            t += 1 / 60
            got = clock.step(game.look(), t, running=None if i < 90 else True)
            self.assertEqual(got, game.frame)
            if i >= 90 and i % 2:
                game.tick()
        self.assertEqual(clock.frames_per_dp, 30)


class WholeClock(unittest.TestCase):
    """OrangeClock told that the stage has no seal bar: battle on and off, menu, new battle."""

    def setUp(self):
        self.clock, self.t = OrangeClock(PROFILE), 0.0
        self.clock.use_costbar_only(True, 0.9)

    def show(self, seen, seconds, *, battle=True, paused=False, tick=None):
        """``seen``: a CostLook or a function that gives one; ``tick``: called for every second picture (1x)."""
        out = []
        import ark_costruler.core.clock as module
        real = module.look
        try:
            for i in range(round(seconds * 60)):
                self.t += 1 / 60
                module.look = lambda *_a: seen() if callable(seen) else seen
                out.append(self.clock.tick(Frame(1920, 1080, self.t, metadata={"in_battle": battle, "is_paused": paused})))
                if tick and i % 2:
                    tick()
        finally:
            module.look = real
        return out

    def opening(self, game):
        self.show(EMPTY_LOOK, 6.0, battle=False)
        return self.show(game.look, 1.5)

    def test_opening_running_and_covered(self):
        game = Game()
        got = self.opening(game)
        self.assertEqual({(r.total_frame, r.source, r.is_flaky) for r in got}, {(0, ClockSource.COST_BAR, False)})
        got = self.show(game.look, 4, tick=game.tick)
        self.assertEqual((got[-1].total_frame, got[-1].source, got[-1].in_battle), (119, ClockSource.COST_BAR, True))
        got = self.show(CostLook(True, False, None, None, False, ()), 0.2)
        self.assertEqual({(r.total_frame, r.source) for r in got}, {(119, ClockSource.COST_COVERED)})

    def test_a_slow_contract_needs_no_setting(self):
        game = Game(period_s=4.0)
        self.opening(game)
        got = self.show(game.look, 20, tick=game.tick)
        self.assertEqual((self.clock.cost.frames_per_dp, got[-1].is_flaky), (120, False))
        self.assertLessEqual(abs(got[-1].total_frame - game.frame), 1)

    def test_digits_can_come_back_before_the_bar_is_visible(self):
        for gap in (1.5, 5.0):
            self.setUp()
            game = Game()
            self.opening(game)
            self.show(game.look, 3.3, tick=game.tick)
            self.show(EMPTY_LOOK, gap, battle=False)
            covered = CostLook(True, False, None, None, False, game.look().number)
            self.show(covered, 0.6, paused=True)
            back = self.show(game.look, 0.4, paused=True)
            self.assertEqual(back[-1].total_frame, game.frame, gap)
            self.assertNotEqual(back[-1].note, "joined_midway")
            self.show(EMPTY_LOOK, 5, battle=False)
            self.show(covered, 0.6)
            new = self.show(Game().look, 1.5)
            self.assertEqual(new[-1].total_frame, 0)
            self.assertGreaterEqual(sum(r.total_frame == 0 for r in new) / 60, 1.25)

    def test_covered_after_a_menu_does_not_count_as_standing_at_zero(self):
        game = Game()
        self.opening(game)
        self.show(game.look, 4, tick=game.tick)
        self.show(EMPTY_LOOK, 5, battle=False)
        self.show(CostLook(True, number=game.look().number), 0.6, paused=True)
        self.assertEqual(game.look().px, 0)
        back = self.show(game.look, 0.4, tick=game.tick)
        self.assertEqual(back[-1].total_frame, game.frame - 1)

    def test_the_old_paused_frame_is_not_republished_as_the_menu_fades(self):
        # 1-7: the digits reappeared one picture before the bar, which had moved from 940 to 943.
        game = Game()
        self.opening(game)
        self.show(game.look, 941 / 30, tick=game.tick)
        self.assertEqual(self.clock.latest_frame, 940)
        self.show(EMPTY_LOOK, 1.25, battle=False)
        game.tick()
        game.tick()
        first = self.show(CostLook(True, number=game.look().number), 1 / 60, paused=True)[0]
        self.assertEqual((first.total_frame, first.in_battle), (None, False))
        back = self.show(game.look, 1 / 60, paused=True)[0]
        self.assertEqual(back.total_frame, 943)

    def test_reaching_max_as_a_short_menu_closes(self):
        game = Game()
        self.opening(game)
        self.show(game.look, 4, tick=game.tick)
        self.show(EMPTY_LOOK, 1.5, battle=False)
        full = self.show(CostLook(True, full=True), 0.6, paused=True)
        self.assertEqual((full[-1].total_frame, full[-1].note), (120, "dp_full"))

    def test_time_in_a_menu_at_max_dp_is_not_playing_time(self):
        full = CostLook(True, True, None, None, False, (True,))
        for speed in (1, 2):
            self.setUp()
            game = Game()
            self.opening(game)
            self.show(game.look, 3, tick=game.tick)
            self.clock.game_speed = speed
            before = self.show(full, 1)[-1].total_frame
            self.assertEqual(self.show(EMPTY_LOOK, 4, battle=False)[-1].source, ClockSource.IDLE)
            after = self.show(full, 1)
            self.assertEqual(after[0].total_frame, before)
            self.assertAlmostEqual(after[-1].total_frame, before + 30 * speed, delta=1)
            self.assertTrue(after[-1].is_flaky)

    def test_debt_repaid_while_the_menu_fades_in_is_the_same_battle(self):
        for period in (1, 2, 3, 4):
            for gap in (1.5, 5.0):
                self.setUp()
                game = Game(period_s=period)
                self.opening(game)
                self.show(game.look, period, tick=game.tick)
                game.cost = -1
                self.show(game.look, 2 * period - 2 / 30, tick=game.tick)
                self.assertEqual(game.cost, -1)
                self.show(EMPTY_LOOK, gap, battle=False)
                for _ in range(4):                       # the last point came in during the fade
                    game.tick()
                self.assertEqual(game.cost, 0)
                back = self.show(game.look, 1, tick=game.tick)
                self.assertAlmostEqual(back[-1].total_frame, game.frame - 1, delta=1)
                self.assertNotEqual(back[-1].note, "joined_midway")

    def test_real_restart_from_debt_near_the_end_of_a_point(self):
        game = Game()
        self.opening(game)
        self.show(game.look, 1, tick=game.tick)
        game.cost = -1
        self.show(game.look, 1.9, tick=game.tick)
        fresh = self.opening(Game())
        self.assertGreaterEqual(sum(r.total_frame == 0 for r in fresh) / 60, 1.25)

    def test_a_menu_keeps_the_count_and_a_new_battle_starts_over(self):
        for run in (100, 119, 120, 121, 135, 148, 500):      # wherever in the point the menu opens
            self.setUp()
            game = Game()
            self.opening(game)
            self.show(game.look, run / 30, tick=game.tick)
            before = self.clock.latest_frame
            self.assertEqual(before, game.frame - 1, run)
            gone = self.show(EMPTY_LOOK, 5, battle=False)
            self.assertEqual(gone[-1].source, ClockSource.IDLE)
            self.assertIsNone(gone[-1].total_frame)
            back = self.show(game.look, 2, tick=game.tick)
            self.assertEqual(back[-1].total_frame, game.frame - 1, run)
            self.assertFalse(back[-1].is_flaky, run)
            fresh = Game()
            got = self.opening(fresh)
            self.assertEqual(got[-1].total_frame, 0, run)
            # callers wait for 0.8 s of frame 0 and then have to be ready before the first frame (0.1 s to spare on 2026-12-26)
            self.assertGreaterEqual(sum(r.total_frame == 0 for r in got) / 60, 1.25, run)
            got = self.show(fresh.look, 3, tick=fresh.tick)
            self.assertEqual((got[-1].total_frame, got[-1].is_flaky), (89, False), run)

    def test_joining_in_the_middle_is_marked(self):
        game = Game()
        for _ in range(140):
            game.tick()
        got = self.show(game.look, 1, tick=game.tick)
        self.assertEqual({(r.is_flaky, r.note) for r in got}, {(True, "joined_midway")})

    def test_a_short_stall_at_zero_is_not_yet_a_confirmed_opening(self):
        game = Game()
        self.show(EMPTY_LOOK, 1.0, battle=False)
        self.t += 0.8                                        # no pictures: not time seen at zero
        waiting = self.show(game.look, 0.25)
        self.assertEqual({r.note for r in waiting}, {"checking_opening"})
        moving = self.show(game.look, 0.1, tick=game.tick)
        self.assertEqual(moving[-1].note, "joined_midway")
        fresh = self.opening(Game())
        self.assertEqual((fresh[0].note, fresh[-1].note), ("checking_opening", ""))

    def test_time_with_no_view_of_the_empty_bar_is_not_an_opening(self):
        for covered in (True, False):
            self.setUp()
            game = Game()
            self.show(game.look, 0.1)
            if covered:
                self.show(CostLook(True), 0.6)
            else:
                self.t += 0.6
            back = self.show(game.look, 0.2, tick=game.tick)
            self.assertEqual(back[-1].note, "joined_midway", covered)

    def test_joining_on_an_empty_bar_is_no_opening(self):
        for paused in (False, True):
            self.setUp()
            game = Game()
            while game.cost < 14 or game.look().px:
                game.tick()
            if paused:
                got = self.show(game.look, 3, paused=True)
                self.assertEqual({(r.is_flaky, r.note) for r in got}, {(True, "joined_midway")})
            got = self.show(game.look, 1, tick=game.tick)
            self.assertEqual((got[-1].is_flaky, got[-1].note), (True, "joined_midway"), paused)
            fresh = Game()                                   # the next battle is seen from its beginning again
            self.opening(fresh)
            got = self.show(fresh.look, 1, tick=fresh.tick)
            self.assertEqual((got[-1].total_frame, got[-1].is_flaky, got[-1].note), (29, False, ""), paused)

    def test_seal_stages_do_not_look_at_it(self):
        self.clock.use_costbar_only(False)
        self.assertEqual(self.show(Game().look, 0.1)[-1].source, ClockSource.COSTBAR_FALLBACK)

    def test_rows_for_the_capture_backend(self):
        rows = cost_clock_rois(PROFILE)
        self.assertEqual(rows[:2], [bar_strip(ROI), number_strip(1920, 1080, 0.9)])
        self.assertEqual(len(rows), 4)
        for r in rows:
            self.assertTrue(0 <= r.x and r.right <= 1920 and 0 <= r.y and r.bottom <= 1080, r)
        self.assertAlmostEqual(STEP * 30, 1.0, places=5)


if __name__ == "__main__":
    unittest.main()
