"""Stage 5: Top-level OrangeClock single-source-of-truth decision layer."""

from __future__ import annotations

from collections import deque
from dataclasses import replace

from ark_costruler.config import ProfileConfig
from ark_costruler.core.battle_state import BattleStateDetector
from ark_costruler.core.color import extract_row_rgb, is_orange
from ark_costruler.core.cost_clock import CostClock, look
from ark_costruler.core.costbar import CostBarFallback
from ark_costruler.core.direction import DirectionStateMachine
from ark_costruler.core.direction_cue import read_direction_cue
from ark_costruler.core.frontend import extract_candidates
from ark_costruler.core.fusion import DualSourceFuser
from ark_costruler.core.lut import SealBarLUT, build_nominal_lut, is_native_resolution
from ark_costruler.core.solver import MonotonicSolver
from ark_costruler.core.subpixel import CursorSubpixelTracker
from ark_costruler.types import ClockReading, ClockSource, Direction, Frame, PlatformKind, Rect


# While paused the white DP bar can only legitimately step right next to genuine motion: at the
# pause onset (a step landing, observed within 0.016 s on device) or right after a paused T-step moved
# the seal bar. A "step" after the seal has been frozen for longer comes from a card dragged over the
# bar (observed 0.97-1.89 s after pausing on device), so it must not add a frame.
PAUSED_PLATEAU_ASSIST_S = 0.25
# A pause this long often hides a regen change (speed toggle, cost skill, deployment):
# relearn the DP-bar px/frame rate afterwards instead of bridging with the old one.
RATE_FORGET_PAUSE_S = 0.5

# How long a picture that stops looking like a battle still counts as one at the empty trough (see _flash_at_trough).
# Both limits: the trough itself is 3 battle frames (0.1 s), and a fast sampler must keep some DP-bar ticks before IDLE.
FLASH_HOLD_TICKS = 6
FLASH_HOLD_S = 0.11

# Slow motion (0.2x bullet time, 1/8 speed): one seal pixel can span 2 logic frames and neither the
# cursor cue (disabled below 1440p) nor the slow DP bar may move inside it. When recent seal commits
# show a steady slow cadence, the plateau's next frame starts exactly one period after its first
# frame was seen; advance then instead of holding until the next pixel and jumping +2.
CADENCE_MIN_PERIOD_S = 0.06  # slower than ~16 logic fps: 0.2x is 0.167 s, 1X is 0.033 s
CADENCE_MIN_COMMITS = 3
CADENCE_MIN_SPAN_FRAMES = 3


class OrangeClock:
    """Single-chokepoint master clock orchestrating Stages 1 through 5 (Technical Report §2.5).

    Rules:
    - ``master = resolution_is_native() and in_battle() and seen_valid_fill_this_battle()``
    - If not ``master``: fall back to DP cost bar (never upscale non-native resolutions).
    - If ``master`` and current frame is completely occluded (empty candidates): freeze
      (``ORANGE_FROZEN``) and keep ``latest_frame`` rather than flickering to DP cost bar.
    """

    def __init__(
        self,
        profile: ProfileConfig,
        *,
        lut: SealBarLUT | None = None,
        alt_lut: SealBarLUT | None = None,
        costbar: CostBarFallback | None = None,
        battle_detector: BattleStateDetector | None = None,
        sampling_hz: float | None = None,
    ) -> None:
        self.profile = profile
        self._primary_lut = lut or build_nominal_lut(
            full_px=profile.lut.native_full_px,
            period_frames=profile.lut.period_frames,
            rise_frames=profile.lut.rise_frames,
            peak_frames=profile.lut.peak_frames,
            bar_width=profile.lut.nominal_bar_width,
            bar_offset=profile.lut.nominal_bar_offset,
            scan_pad=profile.solver.scan_pad,
            entry_offset=profile.lut.entry_offset,
            native_width=profile.native_resolution.width,
            native_height=profile.native_resolution.height,
            profile=profile.name,
        )
        self._alt_lut: SealBarLUT | None = None
        if profile.alt_ui_scale is not None:
            alt = profile.alt_ui_scale
            self._alt_lut = alt_lut or build_nominal_lut(
                full_px=alt.native_full_px,
                period_frames=profile.lut.period_frames,
                rise_frames=profile.lut.rise_frames,
                peak_frames=profile.lut.peak_frames,
                bar_width=alt.nominal_bar_width,
                bar_offset=alt.nominal_bar_offset,
                scan_pad=profile.solver.scan_pad,
                entry_offset=profile.lut.entry_offset,
                native_width=profile.native_resolution.width,
                native_height=profile.native_resolution.height,
                profile=f"{profile.name}_ui{int(round(alt.ui_scaler * 100))}",
            )
        self.lut = self._primary_lut
        self._active_ui_scale_is_alt: bool = False
        self._alt_switch_hits: int = 0
        self.seal_bar: bool = True  # False: the stage has no seal bar (use_costbar_only)
        self.cost: CostClock | None = None  # counts the frames then
        self.cost_frames_per_dp: int | None = None  # None: that clock finds out at the opening of every battle
        self.game_speed: int | None = None  # 1 / 2 as last read by the caller; only used while DP is full
        self.active_seal_roi: Rect = profile.seal_bar_roi
        self.active_cost_roi: Rect = profile.cost_bar_roi
        self.fsm = DirectionStateMachine(
            armed_threshold_px=profile.solver.armed_threshold_px,
            fall_drop_px=profile.solver.fall_drop_px,
            near_empty_px=profile.solver.near_empty_px,
        )
        self.solver = MonotonicSolver(
            self.lut,
            self.fsm,
            confirm_advance=profile.solver.confirm_advance,
        )
        self.costbar = costbar or CostBarFallback(profile.cost_bar_roi)
        self.costbar.lead_px = profile.cost_bar_lead_px
        self.fuser = DualSourceFuser()
        if profile.platform == PlatformKind.EMULATOR and profile.is_1440p:
            subpixel_mode = "emulator_2k_glow"
        elif profile.platform == PlatformKind.PC and profile.is_1440p:
            subpixel_mode = "pc_1440p_cursor_width"
        else:
            subpixel_mode = "disabled"
        self._primary_subpixel_enabled: bool = subpixel_mode != "disabled"
        self.cursor_subpixel = CursorSubpixelTracker(
            profile.seal_bar_roi,
            enabled=self._primary_subpixel_enabled,
            mode=subpixel_mode,
        )
        self.battle_detector = battle_detector or BattleStateDetector(
            battle_indicator_roi=profile.battle_indicator_roi,
            pause_indicator_roi=profile.pause_indicator_roi,
            pause_button=profile.pause_button,
        )
        self.pause_source: str = "meta"
        self._configured_hz = sampling_hz or profile.capture.target_hz

        self.latest_frame: int | None = None
        self._seen_valid_fill_this_battle: bool = False
        self._was_in_battle: bool = False
        self._last_timestamp_s: float | None = None
        # Wall time of in-battle ticks that never reached the solver (debounced HUD flashes);
        # handed to the next solver.observe so its time-since-sync stays true wall time.
        self._solver_unseen_s: float = 0.0
        self._last_master_frame: int | None = None
        self._secondary_assist_frames: int = 0
        self._plateau_assist_frames: int = 0
        self._flaky: bool = False
        self._out_of_battle_ticks: int = 0
        self._out_of_battle_s: float = 0.0
        self._paused_run_s: float = 0.0
        self._last_commit_ts: float | None = None
        self._last_cb_step_ts: float | None = None
        self._tick_paused: bool = False
        self._cb_disturbed_in_pause: bool = False
        self._paused_wrap: tuple[int, int] | None = None  # (frame after the wrap step, px before it)
        self._cadence: deque[tuple[float, int]] = deque(maxlen=6)
        self._cost_gone_s: float = 0.0  # how long the DP panel was gone before it came back
        self._cost_back_s: float = 0.0

    def reset_battle(self) -> None:
        """Reset per-battle timing state while keeping the active LUT."""
        self.solver.reset()
        self.costbar.reset()
        self.fuser.reset()
        self.cursor_subpixel.reset()
        reset_detector = getattr(self.battle_detector, "reset", None)
        if reset_detector is not None:
            reset_detector()
        self.latest_frame = None
        self.cost = None
        self._seen_valid_fill_this_battle = False
        self._was_in_battle = False
        self._last_timestamp_s = None
        self._solver_unseen_s = 0.0
        self._last_master_frame = None
        self._secondary_assist_frames = 0
        self._plateau_assist_frames = 0
        self._flaky = False
        self._alt_switch_hits = 0
        self._out_of_battle_ticks = 0
        self._out_of_battle_s = 0.0
        self._paused_run_s = 0.0
        self._last_commit_ts = None
        self._last_cb_step_ts = None
        self._tick_paused = False
        self._cb_disturbed_in_pause = False
        self._paused_wrap = None
        self._cadence.clear()

    @property
    def active_ui_scaler(self) -> float:
        """In-game UI scale of the active layout (sizes the pause button)."""
        alt = self.profile.alt_ui_scale
        if self._active_ui_scale_is_alt and alt is not None:
            return alt.ui_scaler
        return self.profile.capture.ui_scaler

    def _apply_ui_scale(self, use_alt: bool) -> None:
        """Hot-switch between primary (e.g. 90%) and alternate (e.g. 100%) in-game UI scale."""
        alt = self.profile.alt_ui_scale
        if use_alt and alt is not None and self._alt_lut is not None:
            self._active_ui_scale_is_alt = True
            self.active_seal_roi = alt.seal_bar_roi
            self.active_cost_roi = alt.cost_bar_roi
            self.costbar.lead_px = alt.cost_bar_lead_px
            self.lut = self._alt_lut
            self.fsm.armed_threshold_px = alt.armed_threshold_px
            self.fsm.fall_drop_px = alt.fall_drop_px
            self.fsm.near_empty_px = alt.near_empty_px
        else:
            self._active_ui_scale_is_alt = False
            self.active_seal_roi = self.profile.seal_bar_roi
            self.active_cost_roi = self.profile.cost_bar_roi
            self.costbar.lead_px = self.profile.cost_bar_lead_px
            self.lut = self._primary_lut
            self.fsm.armed_threshold_px = self.profile.solver.armed_threshold_px
            self.fsm.fall_drop_px = self.profile.solver.fall_drop_px
            self.fsm.near_empty_px = self.profile.solver.near_empty_px
        self.costbar.cost_bar_roi = self.active_cost_roi
        self.costbar.reset()
        self.solver.update_lut(self.lut)
        self.solver.reset()
        self.cursor_subpixel.seal_bar_roi = self.active_seal_roi
        self.cursor_subpixel.enabled = (not self._active_ui_scale_is_alt) and self._primary_subpixel_enabled
        self.cursor_subpixel.reset()
        self._alt_switch_hits = 0

    def use_costbar_only(self, on: bool, ui_scaler: float | None = None) -> None:
        """Tell the clock whether the stage lacks the seal bar (every stage but the 涤墨 one).

        With ``on`` the seal row is never looked at: scenery at the same height can be orange (an LS-4 lamp was
        locked onto for whole battles). The seal bar is also what reveals the in-game UI scale, so the caller has
        to say it; ``None`` keeps the current layout.
        """
        if on and ui_scaler is not None and self.profile.alt_ui_scale is not None:
            alt = abs(ui_scaler - self.profile.alt_ui_scale.ui_scaler) < abs(ui_scaler - self.profile.capture.ui_scaler)
            if alt != self._active_ui_scale_is_alt:
                self._apply_ui_scale(alt)
                self.reset_battle()
        if on == self.seal_bar:
            self.seal_bar = not on
            self.reset_battle()

    def _tick_cost(self, frame: Frame, dt_s: float) -> ClockReading:
        """One picture on a stage without the seal bar: battle or not, paused or not, and the DP-bar clock.

        The pause menu hides the DP panel and reads as "out of battle", as it does with the seal bar. The count is
        kept over it: it goes on when the panel comes back with the same bar and the same number.
        """
        seen = look(frame, self.active_cost_roi, self.active_ui_scaler)
        state = self.battle_detector.detect(frame, has_seal_candidates=seen.hud, ui_scaler=self.active_ui_scaler)
        if self.cost is None and state.in_battle and not seen.hud and self.profile.alt_ui_scale is not None:
            # in battle, but no DP panel where this layout has it: is it where the other UI scale has it?
            alt = not self._active_ui_scale_is_alt
            layout = self.profile.alt_ui_scale if alt else self.profile
            scale = self.profile.alt_ui_scale.ui_scaler if alt else self.profile.capture.ui_scaler
            other = look(frame, layout.cost_bar_roi, scale)
            self._alt_switch_hits = self._alt_switch_hits + 1 if other.hud and other.px is not None else 0
            if self._alt_switch_hits >= 3:
                self._apply_ui_scale(alt)
                seen = other
        self.pause_source = getattr(state, "pause_source", "meta")
        running = None if self.pause_source in ("button_held", "held", "none") else not state.is_paused
        if seen.hud or (state.in_battle and running is not None and self._was_in_battle):
            self._out_of_battle_s = 0.0
        else:
            self._out_of_battle_s += dt_s
            if not self._was_in_battle or self._out_of_battle_s >= 0.30:
                self._was_in_battle, self._cost_back_s = False, 0.0
                self._cost_gone_s = self._out_of_battle_s
                return ClockReading(None, ClockSource.IDLE, is_paused=state.is_paused, note="out_of_battle")
        if self.cost is not None and not self._was_in_battle:
            goes_on = self.cost.goes_on(seen, self._cost_gone_s, self._cost_back_s)
            # A visible number alone does not show how long the bar has stood empty.
            self._cost_back_s = self._cost_back_s + dt_s if seen.px is not None or seen.full else 0.0
            if goes_on is None:
                return ClockReading(None, ClockSource.IDLE, is_paused=state.is_paused, note="dp_panel_returning")
            if goes_on:
                seen = replace(seen, started=None)  # still fading in
            else:
                self.cost.reset()
        if self.cost is None:
            self.cost = CostClock(self.active_cost_roi.width, self.costbar.lead_px, frames_per_dp=self.cost_frames_per_dp)
        self._was_in_battle = True
        cost = self.cost
        self.latest_frame = cost.step(seen, frame.timestamp_s, running=running, speed=self.game_speed)
        cost.watch_opening(dt_s, running)
        return ClockReading(
            total_frame=self.latest_frame,
            source=ClockSource.COST_COVERED if cost.covered else ClockSource.COST_BAR,
            is_paused=state.is_paused,
            in_battle=True,
            is_flaky=not cost.exact,
            costbar_px=seen.px,
            note="checking_opening" if cost.joined is None else "joined_midway" if cost.joined
            else "dp_full" if cost.full else "" if cost.exact
            else "estimated_since_dp_full" if cost.was_full else "estimated_boost" if cost.blurred else "estimated",
        )

    def install_lut(self, lut: SealBarLUT) -> None:
        """Hot-swap LUT (e.g. immediately after on-device self-calibration)."""
        if self._active_ui_scale_is_alt and self.profile.alt_ui_scale is not None:
            self._alt_lut = lut
        else:
            self._primary_lut = lut
        self.lut = lut
        self.solver.update_lut(lut)

    def _cadence_period_s(self, hz: float) -> float | None:
        """Logic-frame period from recent running seal commits, if steady and slow enough."""
        if len(self._cadence) < CADENCE_MIN_COMMITS:
            return None
        t0, f0 = self._cadence[0]
        t1, f1 = self._cadence[-1]
        span = f1 - f0
        if span < CADENCE_MIN_SPAN_FRAMES or t1 <= t0:
            return None
        period = (t1 - t0) / span
        if period < CADENCE_MIN_PERIOD_S:
            return None
        tol = max(0.2 * period, 0.6 / max(hz, 1.0))
        if any(abs(t - (t0 + (f - f0) * period)) > tol for t, f in self._cadence):
            return None
        return period

    def _hint_tracking(self, timestamp_s: float) -> bool:
        """The DP bar has a learned rate and stepped within 0.3 s: latest_frame is a live bridge."""
        if self._last_cb_step_ts is None or timestamp_s - self._last_cb_step_ts > 0.3:
            return False
        return self.costbar.mean_px_per_frame is not None or self.costbar.estimated_px_per_frame is not None

    def _paused_occlusion_step_ok(self, cb, is_paused: bool) -> bool:
        """A DP-bar step may bridge a hidden seal bar while paused only at the pause onset.

        Step mode (T-step / 逐帧) advances one game frame and re-pauses within the same capture
        tick, so the pause flag and the step arrive together. Later in a pause the bar does not
        move; a change then is a card or effect over it. A wrap counts only from (almost) full.
        """
        if not is_paused:
            return True
        # observe_step has already rejected wraps from short bars.
        return cb.step_frames == 1 and self._paused_run_s <= PAUSED_PLATEAU_ASSIST_S

    def _bridge_occlusion(self, cb, is_paused: bool) -> None:
        self.latest_frame += cb.step_frames
        self._secondary_assist_frames += cb.step_frames
        self._flaky = True
        if is_paused and cb.wrapped and cb.prev_px is not None:
            self._paused_wrap = (self.latest_frame, cb.prev_px)

    def _retract_paused_wrap(self, cb) -> bool:
        """Undo a pause-onset wrap frame if the bar comes back as long as before (it had flashed out)."""
        if self._paused_wrap is None or cb is None or cb.total_px <= 0 or not self._tick_paused:
            return False
        frame_after, px_before = self._paused_wrap
        if self.latest_frame != frame_after:
            self._paused_wrap = None
            return False
        if cb.white_px < px_before - max(6, int(0.05 * cb.total_px)):
            return False
        self._paused_wrap = None
        self.latest_frame -= 1
        self._secondary_assist_frames = max(0, self._secondary_assist_frames - 1)
        self.costbar._dp_wraps = max(0, self.costbar._dp_wraps - 1)
        return True

    def _note_cb_step(self, cb, timestamp_s: float) -> None:
        if cb is not None and self._tick_paused and cb.total_px > 0 and cb.delta_px < 0 and not cb.wrapped:
            # The bar cannot shrink in a pause except by being covered (card drag, menu):
            # stop trusting its steps until the game runs again.
            self._cb_disturbed_in_pause = True
        if cb is not None and cb.step_frames > 0:
            self._last_cb_step_ts = timestamp_s

    def _estimate_hz_and_dt(self, timestamp_s: float) -> tuple[float, float]:
        if self._last_timestamp_s is None:
            self._last_timestamp_s = timestamp_s
            return self._configured_hz, 0.0
        dt = timestamp_s - self._last_timestamp_s
        self._last_timestamp_s = timestamp_s
        if dt <= 1e-4:
            return self._configured_hz, 0.0
        if dt > 1.0:
            return self._configured_hz, min(dt, 10.0)
        return 1.0 / dt, dt

    @property
    def wants_direction_cue(self) -> bool:
        """Whether the next tick reads the bar's look: before the first lock, or while its branch is unproven.

        Backends that copy single scanlines may leave the cue rows out while this is False.
        """
        return self.seal_bar and (self.solver.current_total_frame is None or self.solver.direction_open)

    def _direction_hint(self, frame: Frame) -> Direction | None:
        """Rising/falling from the bar's look, read only while the anchor's branch is unproven."""
        if not self.wants_direction_cue:
            return None
        alt = self.profile.alt_ui_scale
        cfg = alt.direction_cue if (self._active_ui_scale_is_alt and alt is not None) else self.profile.direction_cue
        return read_direction_cue(frame, self.active_seal_roi, cfg)

    def _take_solver_dt(self, dt_s: float) -> float:
        """This tick's dt plus any in-battle time the solver did not observe."""
        total = dt_s + self._solver_unseen_s
        self._solver_unseen_s = 0.0
        return total

    def tick(self, frame: Frame) -> ClockReading:
        reading = self._tick(frame)
        if self.solver.direction_open and reading.source in (ClockSource.ORANGE_SEAL, ClockSource.ORANGE_FROZEN):
            offset = self.solver.open_falling_offset()
            reading = replace(
                reading,
                direction_open=True,
                alt_total_frame=(
                    reading.total_frame + offset
                    if reading.total_frame is not None and offset is not None
                    else None
                ),
            )
        return reading

    def _flash_at_trough(self) -> bool:
        """First half of the out-of-battle debounce, with the seal bar about to be (or being) empty anyway: keep riding it.

        The leak flash tints the enemy icon red. When that hits the empty trough (battle frame 660, 1860, ...) the DP-bar
        estimate used to come out for those ticks (660 -> 165 on a real PC, 2026-12-24) and callers took it for a new battle.
        Only at the trough: on loading screens between battles the seal can lock onto garbage, and the DP bar taking over
        is what gets rid of it. A genuine exit still reads the DP bar in the second half and goes IDLE at the same tick.
        """
        if self.latest_frame is None or self._out_of_battle_ticks > FLASH_HOLD_TICKS or self._out_of_battle_s > FLASH_HOLD_S:
            return False
        return (self.latest_frame + self.lut.entry_offset + 6) % self.lut.period_frames <= 9

    def _tick(self, frame: Frame) -> ClockReading:
        """Advance the clock by one captured frame and return the authoritative reading."""
        hz, dt_s = self._estimate_hz_and_dt(frame.timestamp_s)
        native_ok = (
            is_native_resolution(frame.resolution)
            and frame.resolution == self.profile.native_resolution
        )
        if native_ok and not self.seal_bar:
            return self._tick_cost(frame, dt_s)
        seal_ok = native_ok

        candidates: list[int] = []
        seal_row = []
        if seal_ok:
            seal_row = extract_row_rgb(frame, self.active_seal_roi)
            candidates = extract_candidates(
                seal_row,
                fill_gap_tol=self.profile.solver.fill_gap_tol,
                scan_pad=self.profile.solver.scan_pad,
                max_candidates=self.profile.solver.max_candidates,
            )
            # Before locking onto a battle, check the alternate UI scale track (e.g. PC 100% vs 90%)
            # whenever the active track has no orange bar. Require a genuine left-anchored orange bar
            # (>= 6 orange pixels in x=0..23 and candidate >= 20px) for 2 consecutive ticks.
            if not candidates and not self._seen_valid_fill_this_battle and self.profile.alt_ui_scale is not None:
                other_use_alt = not self._active_ui_scale_is_alt
                other_roi = (
                    self.profile.alt_ui_scale.seal_bar_roi
                    if other_use_alt
                    else self.profile.seal_bar_roi
                )
                other_row = extract_row_rgb(frame, other_roi)
                other_cands = extract_candidates(
                    other_row,
                    fill_gap_tol=self.profile.solver.fill_gap_tol,
                    scan_pad=self.profile.solver.scan_pad,
                    max_candidates=self.profile.solver.max_candidates,
                )
                left_orange = sum(1 for px in other_row[:24] if is_orange(px))
                if other_cands and max(other_cands) >= 20 and left_orange >= 6:
                    self._alt_switch_hits += 1
                    if self._alt_switch_hits >= 2:
                        self._apply_ui_scale(other_use_alt)
                        seal_row = other_row
                        candidates = other_cands
                else:
                    self._alt_switch_hits = 0
            elif candidates:
                self._alt_switch_hits = 0

        state = self.battle_detector.detect(
            frame,
            has_seal_candidates=bool(candidates),
            seal_row=seal_row,
            ui_scaler=self.active_ui_scaler,
        )
        self.pause_source = getattr(state, "pause_source", "meta")

        # Automatically reset state when leaving battle.
        # For live pixel-heuristic detection (no explicit metadata["in_battle"]), debounce
        # transient out_of_battle flickers (e.g. a 1-frame VFX flash over battle_indicator_roi
        # coinciding with the 3-frame empty trough at oc=0..2) so they never wipe the battle clock.
        if not state.in_battle:
            explicit_out = "in_battle" in frame.metadata
            if self._was_in_battle and not explicit_out:
                self._out_of_battle_ticks += 1
                self._out_of_battle_s += dt_s
                if self._out_of_battle_s < 0.30 and self._out_of_battle_ticks < 12:
                    state_in_battle = True
                else:
                    state_in_battle = False
            else:
                state_in_battle = False
            if not state_in_battle:
                if self._was_in_battle:
                    self.reset_battle()
                return ClockReading(
                    total_frame=None,
                    source=ClockSource.IDLE,
                    in_battle=False,
                    is_paused=state.is_paused,
                    note="out_of_battle",
                )
        else:
            self._out_of_battle_ticks = 0
            self._out_of_battle_s = 0.0

        self._was_in_battle = True
        if state.is_paused:
            self._tick_paused = True
            was = self._paused_run_s
            self._paused_run_s += max(0.0, dt_s)
            if was <= RATE_FORGET_PAUSE_S < self._paused_run_s:
                self.costbar.forget_rate()
            self._cadence.clear()
        else:
            self._paused_run_s = 0.0
            self._tick_paused = False
            self._cb_disturbed_in_pause = False
            self._paused_wrap = None

        if candidates:
            self._seen_valid_fill_this_battle = True

        master = seal_ok and self._seen_valid_fill_this_battle and (state.in_battle or self._flash_at_trough())
        if not master:
            if self._seen_valid_fill_this_battle:
                self._solver_unseen_s += max(0.0, dt_s)
            cb = self.costbar.read(frame)
            self.latest_frame = cb.estimated_subframe
            reason = "seal_not_seen_yet" if native_ok else "non_native_resolution"
            return ClockReading(
                total_frame=self.latest_frame,
                source=ClockSource.COSTBAR_FALLBACK,
                in_battle=True,
                is_paused=state.is_paused,
                note=reason,
            )

        if not candidates:
            # Handle natural empty trough at end of FALLING seamlessly;
            # observe the bottom-right white DP bar first so a 33ms T-step pulse that
            # already re-paused can still advance smoothly across the 3-frame empty trough.
            cb = self.costbar.observe_step(frame, is_paused=state.is_paused)
            self._note_cb_step(cb, frame.timestamp_s)
            step = self.solver.observe(
                (),
                is_paused=state.is_paused,
                hz=hz,
                allow_paused_trough_step=(cb.step_frames > 0),
                hint_frame=self.latest_frame,
                dt_s=self._take_solver_dt(dt_s),
                hint_tracking=self._hint_tracking(frame.timestamp_s),
            )
            if step.committed and step.total_frame is not None and not step.frozen:
                self._last_master_frame = step.total_frame
                self.latest_frame = step.total_frame
                self._secondary_assist_frames = 0
                self._plateau_assist_frames = 0
                self._flaky = False

            source = ClockSource.ORANGE_FROZEN if step.frozen else ClockSource.ORANGE_SEAL
            note = "transient_full_occlusion" if step.frozen else step.note

            if not step.committed and self.latest_frame is not None and cb.step_frames > 0:
                if not step.frozen:
                    # Natural 1-3 frame empty trough (1x, 0.2x, or paused T-step):
                    # cap trough assist at 2 frames beyond oc=0 (oc=1, 2) until raw=1 (oc=3).
                    if self._secondary_assist_frames < 2:
                        step_add = min(cb.step_frames, 2 - self._secondary_assist_frames)
                        self.latest_frame += step_add
                        self._secondary_assist_frames += step_add
                        note = "costbar_assist_trough"
                elif self._paused_occlusion_step_ok(cb, state.is_paused):
                    self._bridge_occlusion(cb, state.is_paused)
                    note = "costbar_assist_occlusion"
            elif step.frozen and state.is_paused and self._retract_paused_wrap(cb):
                note = "costbar_wrap_retracted"

            return ClockReading(
                total_frame=self.latest_frame,
                source=source,
                oc=step.oc,
                cycle=step.cycle,
                direction=step.direction,
                is_paused=state.is_paused,
                in_battle=True,
                is_flaky=self._flaky,
                candidates_px=(),
                selected_px=step.selected_px,
                net_advance=step.net_advance,
                ticks_since_sync=step.ticks_since_sync,
                costbar_px=cb.white_px if cb.total_px > 0 else None,
                fusion_used=self._secondary_assist_frames > 0,
                note=note,
            )

        # Check if we are near the natural falling trough while paused so a 33ms T-step
        # can still advance smoothly across the trough even when far-right static candidates exist.
        near_trough_paused = (
            state.is_paused
            and self.solver.current_total_frame is not None
            and (
                (
                    self.solver.fsm.direction == Direction.FALLING
                    and self.solver.fsm.last_fill_px is not None
                    and self.solver.fsm.last_fill_px <= self.solver.fsm.near_empty_px
                )
                or (
                    self.solver.fsm.direction == Direction.RISING
                    and self.solver._anchor_oc == 0
                    and self.solver.fsm.last_fill_px == 0
                )
            )
        )
        paused_motion_ok = state.is_paused and not near_trough_paused and self.costbar.moved_since_last(frame)
        cb_pre = self.costbar.observe_step(frame, is_paused=True) if near_trough_paused else None
        self._note_cb_step(cb_pre, frame.timestamp_s)
        if cb_pre is not None:
            paused_motion_ok = cb_pre.step_frames > 0
        step = self.solver.observe(
            candidates,
            is_paused=state.is_paused,
            hz=hz,
            allow_paused_trough_step=(cb_pre is not None and cb_pre.step_frames > 0),
            hint_frame=self.latest_frame,
            dt_s=self._take_solver_dt(dt_s),
            hint_tracking=self._hint_tracking(frame.timestamp_s),
            paused_motion_ok=paused_motion_ok,
            direction_hint=self._direction_hint(frame),
        )
        if (
            step.note == "initial_lock"
            and step.oc is not None
            and step.cycle == 0
            and step.oc == self.lut.entry_offset - 1
            and step.selected_px is not None
            and self.lut.rising_plateau_span(step.selected_px) >= 2
        ):
            # Battle entry (e.g. oc=540, raw=523, fill=525) sits on the second frame of the
            # (entry_offset-1, entry_offset) plateau; anchor cleanly at exact total_frame=0.
            # A fresh stage starts rising at entry: no falling branch to keep open.
            self.solver.close_direction()
            self.solver._anchor_oc = self.lut.entry_offset
            self.solver._anchor_frame = 0
            self._last_master_frame = 0
            self.latest_frame = 0
            self._secondary_assist_frames = 0
            self._plateau_assist_frames = 0
            self._flaky = False
            cb_init = self.costbar.observe_step(frame, is_paused=state.is_paused)
            return ClockReading(
                total_frame=0,
                source=ClockSource.ORANGE_SEAL,
                oc=self.lut.entry_offset,
                cycle=0,
                direction=step.direction,
                is_paused=state.is_paused,
                in_battle=True,
                candidates_px=tuple(candidates),
                selected_px=step.selected_px,
                net_advance=step.net_advance,
                ticks_since_sync=step.ticks_since_sync,
                costbar_px=cb_init.white_px if cb_init.total_px > 0 else None,
                note="initial_lock",
            )
        if (
            step.note == "initial_lock"
            and step.oc is not None
            and step.cycle == 0
            and step.oc < self.lut.entry_offset - 60
        ):
            # Attached mid-battle after the first cycle wrap (fresh stages always start at entry_offset)
            self.solver.fsm.cycle = 1
            step_total = self.lut.period_frames + step.oc - self.lut.entry_offset
            self.solver._anchor_frame = step_total
            self._last_master_frame = step_total
            self.latest_frame = step_total
            self._secondary_assist_frames = 0
            self._plateau_assist_frames = 0
            cb_mid = self.costbar.observe_step(frame, is_paused=state.is_paused)
            return ClockReading(
                total_frame=self.latest_frame,
                source=ClockSource.ORANGE_SEAL,
                oc=step.oc,
                cycle=1,
                direction=step.direction,
                is_paused=state.is_paused,
                in_battle=True,
                candidates_px=tuple(candidates),
                selected_px=step.selected_px,
                net_advance=step.net_advance,
                ticks_since_sync=step.ticks_since_sync,
                costbar_px=cb_mid.white_px if cb_mid.total_px > 0 else None,
                note="initial_lock_midbattle_cycle1",
            )

        note = step.note
        costbar_px: int | None = None
        if step.committed and step.total_frame is not None and not step.frozen:
            # Master orange seal bar is reliable again: verify & overwrite latest_frame!
            master_delta = (
                max(0, step.total_frame - self._last_master_frame)
                if self._last_master_frame is not None
                else 0
            )
            self._last_master_frame = step.total_frame
            if self.latest_frame is None or step.total_frame >= self.latest_frame:
                self.latest_frame = step.total_frame
            elif self.latest_frame - step.total_frame > 2:
                # Significant secondary drift over a long occlusion: force-correct to master truth
                self.latest_frame = step.total_frame
            self._flaky = False
            self._secondary_assist_frames = 0
            self._plateau_assist_frames = 0
            self._last_commit_ts = frame.timestamp_s
            if state.is_paused or step.note != "synced_advance" or step.direction == Direction.FALLING:
                self._cadence.clear()
            else:
                self._cadence.append((frame.timestamp_s, step.total_frame))
            if cb_pre is not None:
                cb_step = cb_pre
            else:
                cb_step = self.costbar.observe_step(frame, master_committed_delta=master_delta, is_paused=state.is_paused)
                self._note_cb_step(cb_step, frame.timestamp_s)
            costbar_px = cb_step.white_px if cb_step.total_px > 0 else None
            # Seed cursor sub-pixel phase immediately on landing at any rising plateau pixel
            if (
                step.selected_px is not None
                and step.direction != Direction.FALLING
                and self.lut.rising_plateau_span(step.selected_px) >= 2
            ):
                raw_right = max(0, step.selected_px - self.profile.solver.scan_pad)
                self.cursor_subpixel.observe_plateau(frame, raw_right, seal_row=seal_row)
            else:
                self.cursor_subpixel.reset()
        else:
            cb = cb_pre if cb_pre is not None else self.costbar.observe_step(frame, is_paused=state.is_paused)
            self._note_cb_step(cb, frame.timestamp_s)
            costbar_px = cb.white_px if cb.total_px > 0 else None
            if self.latest_frame is not None:
                if step.frozen:
                    if cb.step_frames > 0 and self._paused_occlusion_step_ok(cb, state.is_paused):
                        # Master occluded or reanchor_pending without strong lock: bridge with white DP bar & mark Flaky.
                        # A pending re-anchor says nothing about whether the game runs, so it gets the same
                        # pause gate: late in a pause a DP change is a deploy/refund or an effect, not a frame.
                        self._bridge_occlusion(cb, state.is_paused)
                        note = "costbar_assist_occlusion"
                    elif state.is_paused and self._retract_paused_wrap(cb):
                        note = "costbar_wrap_retracted"
                elif step.note == "falling_trough_hold":
                    if cb.step_frames > 0 and self._secondary_assist_frames < 2:
                        step_add = min(cb.step_frames, 2 - self._secondary_assist_frames)
                        self.latest_frame += step_add
                        self._secondary_assist_frames += step_add
                        note = "costbar_assist_trough"
                elif step.note in ("unpaused_zero_delta_hold", "synced_overshoot_hold", "paused_hold"):
                    plateau_span = (
                        self.lut.rising_plateau_span(step.selected_px)
                        if (step.selected_px is not None and step.direction != Direction.FALLING)
                        else 1
                    )
                    if plateau_span >= 2 and self._plateau_assist_frames < (plateau_span - 1):
                        raw_right = max(0, (step.selected_px or 0) - self.profile.solver.scan_pad)
                        sp = self.cursor_subpixel.observe_plateau(frame, raw_right, seal_row=seal_row)
                        if sp.shifted_right:
                            # Seal-bar own cursor sub-pixel cue (Emulator 2K glow or PC 1440p 3->4px width):
                            # resolves rising plateaus even under 99 full DP, DP wraps, or 1/8 speed.
                            self.latest_frame += 1
                            self._secondary_assist_frames += 1
                            self._plateau_assist_frames += 1
                            note = "cursor_subpixel_plateau"
                        elif cb.step_frames > 0 and (
                            not state.is_paused
                            or self._paused_run_s <= PAUSED_PLATEAU_ASSIST_S
                            or (cb.step_frames == 1 and not self._cb_disturbed_in_pause)
                            or (
                                self._last_commit_ts is not None
                                and frame.timestamp_s - self._last_commit_ts <= PAUSED_PLATEAU_ASSIST_S
                            )
                        ):
                            # Fallback to white DP bar when cursor cue is occluded or unsupported
                            self.latest_frame += 1
                            self._secondary_assist_frames += 1
                            self._plateau_assist_frames += 1
                            note = "costbar_assist_plateau"
                        elif (
                            not state.is_paused
                            and step.note in ("unpaused_zero_delta_hold", "synced_overshoot_hold")
                            and self._cadence
                        ):
                            period = self._cadence_period_s(hz)
                            t_commit, f_commit = self._cadence[-1]
                            due = t_commit + (self._plateau_assist_frames + 1) * period if period else None
                            if (
                                due is not None
                                and f_commit == self._last_master_frame
                                and frame.timestamp_s + 1e-6 >= due
                            ):
                                self.latest_frame += 1
                                self._secondary_assist_frames += 1
                                self._plateau_assist_frames += 1
                                note = "cadence_plateau"
                    elif (
                        cb.step_frames > 0
                        and not state.is_paused
                        and step.selected_px is not None
                        and step.selected_px >= self.lut.full_px - 1
                        and (plateau_span == 1 or step.selected_px == self.lut.full_px)
                    ):
                        peak_cap = max(1, self.lut.rise_pixel_span(self.lut.full_px))
                        if self._secondary_assist_frames < peak_cap:
                            step_add = min(cb.step_frames, peak_cap - self._secondary_assist_frames)
                            self.latest_frame += step_add
                            self._secondary_assist_frames += step_add
                            note = "costbar_assist_peak"

        source = ClockSource.ORANGE_FROZEN if step.frozen else ClockSource.ORANGE_SEAL
        fused_oc = (
            (step.oc + self._plateau_assist_frames) % self.lut.period_frames
            if step.oc is not None
            else None
        )
        return ClockReading(
            total_frame=self.latest_frame,
            source=source,
            oc=fused_oc,
            cycle=step.cycle,
            direction=step.direction,
            is_paused=state.is_paused,
            in_battle=True,
            is_flaky=self._flaky,
            candidates_px=tuple(candidates),
            selected_px=step.selected_px,
            net_advance=step.net_advance,
            ticks_since_sync=step.ticks_since_sync,
            subframe_offset=self._plateau_assist_frames,
            costbar_px=costbar_px,
            fusion_used=self._secondary_assist_frames > 0,
            note=note,
        )
