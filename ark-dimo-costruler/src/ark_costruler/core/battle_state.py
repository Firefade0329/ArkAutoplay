"""In-battle and pause state detection interfaces and empirically verified heuristics."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median

from ark_costruler.core.color import PixelStrip, extract_row_rgb, is_orange, orange_mask, row_mean_brightness
from ark_costruler.core.pause_button import ButtonState, read_pause_button
from ark_costruler.types import Frame, PixelRow, Rect

# "Running" shown for less than this is a blip: a touch tap that unpauses, selects a unit and
# pauses again within a few ms, or a frame step. The side view that follows keeps the state that
# was on screen before the blip. Nine recordings 2026-12-21 at 60 fps: 517 running stretches of
# 1..4 frames (<= 67 ms) inside pauses, none of 5..7, the next shortest 8 frames (133 ms).
# "Paused" is kept at once (ArkAutoplay, 2026-12-21): ArkAutoplay confirms a pause and selects a unit
# or picks up a card right away, so a real pause can be on screen for less than this before the side
# view hides the button; holding "running" from before it would bridge DP changes as frames and make
# ArkAutoplay press pause again in the side view, which unpauses the game.
BUTTON_STABLE_S = 0.1


@dataclass(frozen=True, slots=True)
class BattleState:
    in_battle: bool
    is_paused: bool
    # What decided is_paused: "meta", "button", "button_held", "seal_dim", "held", "pause_roi", "none".
    pause_source: str = "meta"


def _orange_reds(row: PixelRow) -> list[int]:
    """The red values of the row's orange pixels."""
    if isinstance(row, PixelStrip):
        return row.channels()[0][orange_mask(row)].tolist()
    return [p[0] for p in row if is_orange(p)]


class BattleStateDetector:
    """Determines ``in_battle`` and ``is_paused`` from a captured frame.

    Priority order for ``is_paused``:
    1. Explicit ``frame.metadata`` flags (``in_battle``, ``is_paused``) — used by synthetic
       replay and deterministic test harnesses.
    2. The top-right pause button (profiles with ``pause_button``): the only element that says
       whether the game runs. Two bars = running, triangle = paused (``core/pause_button.py``).
    3. While the button is hidden (side view: holding a card, a unit or skill selected) or
       covered, the last pause it showed, or "running" it showed for at least ``BUTTON_STABLE_S``
       (a shorter one is a blip inside a pause). Side view keeps a
       pause paused, and while running it only slows the game (bullet time), which the seal bar
       measures like any other speed.
    4. Before the button has been read this battle, or when its rows were not captured:
       the seal bar's dimming (R ≈ 252 running, ≈ 126 paused). The screen also dims in side
       view, so this cannot tell bullet time from a pause.
    5. Neither visible (button hidden before it was ever read, seal bar covered): the last
       state any of the above decided. Nothing on screen says the pause changed.
    6. Profiles without ``pause_button``: mean brightness of ``pause_indicator_roi``.
    """

    def __init__(
        self,
        *,
        battle_indicator_roi: Rect,
        pause_indicator_roi: Rect,
        seal_dim_red_threshold: float = 165.0,
        pause_luma_threshold: float = 110.0,
        pause_button: bool = False,
    ) -> None:
        self.battle_indicator_roi = battle_indicator_roi
        self.pause_indicator_roi = pause_indicator_roi
        self.seal_dim_red_threshold = seal_dim_red_threshold
        self.pause_luma_threshold = pause_luma_threshold
        self.pause_button = pause_button
        self._button_paused: bool | None = None  # state to keep while the button is not readable
        self._shown_paused: bool | None = None  # state on screen at the last readable tick
        self._shown_since_s: float = 0.0
        self._last_paused: bool | None = None
        self.last_button_area: float | None = None

    def reset(self) -> None:
        """Forget the pause state of the previous battle."""
        self._button_paused = None
        self._shown_paused = None
        self._shown_since_s = 0.0
        self._last_paused = None
        self.last_button_area = None

    def detect(
        self,
        frame: Frame,
        *,
        has_seal_candidates: bool = False,
        seal_row: PixelRow | None = None,
        ui_scaler: float = 1.0,
    ) -> BattleState:
        meta = frame.metadata
        if "in_battle" in meta and "is_paused" in meta:
            return BattleState(
                in_battle=bool(meta["in_battle"]),
                is_paused=bool(meta["is_paused"]),
            )

        in_battle = bool(meta.get("in_battle", has_seal_candidates))
        if not in_battle:
            battle_row = extract_row_rgb(frame, self.battle_indicator_roi)
            # Top-center enemy target icon has ~50 vivid orange pixels in battle vs 0 on menus.
            in_battle = len(_orange_reds(battle_row)) >= 12

        if "is_paused" in meta:
            return BattleState(in_battle=in_battle, is_paused=bool(meta["is_paused"]), pause_source="meta")

        if self.pause_button:
            button, self.last_button_area = read_pause_button(frame, ui_scaler)
            if button in (ButtonState.RUNNING, ButtonState.PAUSED):
                shown = button == ButtonState.PAUSED
                now = frame.timestamp_s
                if shown != self._shown_paused:
                    self._shown_paused, self._shown_since_s = shown, now
                # only "running" has to last: a pause the button showed is real even if it was short
                if self._button_paused is None or shown or now - self._shown_since_s >= BUTTON_STABLE_S:
                    self._button_paused = shown
                self._last_paused = shown
                return BattleState(in_battle=in_battle, is_paused=shown, pause_source="button")
            if self._button_paused is not None:
                return BattleState(in_battle=in_battle, is_paused=self._button_paused, pause_source="button_held")

        orange_reds = _orange_reds(seal_row or ())
        if orange_reds:
            # Dimmed seal bar (R=126 paused or in side view vs R=252 running)
            is_paused = float(median(orange_reds)) < self.seal_dim_red_threshold
            if self.pause_button:
                self._last_paused = is_paused
            return BattleState(in_battle=in_battle, is_paused=is_paused, pause_source="seal_dim")
        if self.pause_button:
            if self._last_paused is not None:
                return BattleState(in_battle=in_battle, is_paused=self._last_paused, pause_source="held")
            return BattleState(in_battle=in_battle, is_paused=False, pause_source="none")
        pause_row = extract_row_rgb(frame, self.pause_indicator_roi)
        is_paused = bool(pause_row) and row_mean_brightness(pause_row) < self.pause_luma_threshold
        return BattleState(in_battle=in_battle, is_paused=is_paused, pause_source="pause_roi")
