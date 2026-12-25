"""Qt-independent local input state machine for one Canvas view."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math


class CanvasPointerButton(str, Enum):
    NONE = "none"
    LEFT = "left"
    MIDDLE = "middle"
    OTHER = "other"


class CanvasInputGesture(str, Enum):
    IDLE = "idle"
    PANNING = "panning"
    PROFILE_LINE = "profile_line"


class CanvasInputAction(str, Enum):
    FORWARD = "forward"
    READ_ONLY_BLOCKED = "read_only_blocked"
    COMPONENT_OVERLAY_CLICKED = "component_overlay_clicked"
    TEMPORAL_OVERLAY_CLICKED = "temporal_overlay_clicked"
    PAN_STARTED = "pan_started"
    PAN_MOVED = "pan_moved"
    PAN_FINISHED = "pan_finished"
    PROFILE_STARTED = "profile_started"
    PROFILE_CHANGED = "profile_changed"
    PROFILE_FINISHED = "profile_finished"
    SPACE_PAN_ARMED = "space_pan_armed"
    SPACE_PAN_DISARMED = "space_pan_disarmed"
    FOCUS_RESET = "focus_reset"


class CanvasInputCursor(str, Enum):
    DEFAULT = "default"
    OPEN_HAND = "open_hand"
    CLOSED_HAND = "closed_hand"
    CROSSHAIR = "crosshair"


@dataclass(frozen=True, slots=True)
class CanvasInputPoint:
    x: float
    y: float

    def __post_init__(self) -> None:
        x = float(self.x)
        y = float(self.y)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("Canvas input coordinates must be finite.")
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)

    def delta_from(self, previous: "CanvasInputPoint") -> "CanvasInputPoint":
        return CanvasInputPoint(self.x - previous.x, self.y - previous.y)


CanvasInputLine = tuple[CanvasInputPoint, CanvasInputPoint]


@dataclass(frozen=True, slots=True)
class CanvasInputTransition:
    action: CanvasInputAction
    handled: bool
    cursor: CanvasInputCursor
    pan_delta: CanvasInputPoint | None = None
    profile_point: CanvasInputPoint | None = None
    profile_line: CanvasInputLine | None = None


@dataclass(frozen=True, slots=True)
class CanvasInputStateSnapshot:
    gesture: CanvasInputGesture
    space_pan_active: bool
    profile_line_enabled: bool
    profile_line: CanvasInputLine | None

    @property
    def is_panning(self) -> bool:
        return self.gesture is CanvasInputGesture.PANNING

    @property
    def is_profile_dragging(self) -> bool:
        return self.gesture is CanvasInputGesture.PROFILE_LINE


class CanvasInputStateMachine:
    """Own mutually exclusive local pan/profile gesture transitions.

    Tool gestures continue to be routed by ``CanvasInteractionSession``.  This
    state machine owns only view-local pointer behavior and deliberately has no
    dependency on Qt widgets or events.
    """

    def __init__(self) -> None:
        self._gesture = CanvasInputGesture.IDLE
        self._space_pan_active = False
        self._profile_line_enabled = False
        self._pan_start: CanvasInputPoint | None = None
        self._profile_line: CanvasInputLine | None = None

    def snapshot(self) -> CanvasInputStateSnapshot:
        return CanvasInputStateSnapshot(
            gesture=self._gesture,
            space_pan_active=self._space_pan_active,
            profile_line_enabled=self._profile_line_enabled,
            profile_line=self._profile_line,
        )

    def set_profile_line_mode(self, enabled: bool) -> CanvasInputCursor:
        self._profile_line_enabled = bool(enabled)
        if self._gesture is CanvasInputGesture.PROFILE_LINE:
            self._gesture = CanvasInputGesture.IDLE
        return self._idle_cursor()

    def set_profile_line(self, line: CanvasInputLine | None) -> None:
        if line is None:
            self._profile_line = None
            return
        if len(line) != 2:
            raise ValueError("A Canvas profile line requires exactly two points.")
        start, end = line
        if not isinstance(start, CanvasInputPoint) or not isinstance(
            end,
            CanvasInputPoint,
        ):
            raise TypeError("Canvas profile lines require CanvasInputPoint values.")
        self._profile_line = (start, end)

    def press(
        self,
        *,
        button: CanvasPointerButton,
        global_point: CanvasInputPoint,
        canvas_point: CanvasInputPoint,
        read_only: bool,
        component_overlay_hit: bool = False,
        temporal_overlay_hit: bool = False,
        on_margin: bool = False,
    ) -> CanvasInputTransition:
        # ``on_margin``: the press landed on the empty field around the
        # image. No tool starts there, so the left button drags the view.
        if button is CanvasPointerButton.MIDDLE or (
            button is CanvasPointerButton.LEFT
            and (self._space_pan_active or on_margin)
        ):
            self._gesture = CanvasInputGesture.PANNING
            self._pan_start = global_point
            return self._transition(
                CanvasInputAction.PAN_STARTED,
                handled=True,
                cursor=CanvasInputCursor.CLOSED_HAND,
            )
        if button is CanvasPointerButton.LEFT and component_overlay_hit:
            return self._transition(
                CanvasInputAction.COMPONENT_OVERLAY_CLICKED,
                handled=True,
            )
        if read_only:
            return self._transition(
                CanvasInputAction.READ_ONLY_BLOCKED,
                handled=True,
            )
        if button is CanvasPointerButton.LEFT and self._profile_line_enabled:
            self._gesture = CanvasInputGesture.PROFILE_LINE
            self._profile_line = (canvas_point, canvas_point)
            return self._transition(
                CanvasInputAction.PROFILE_STARTED,
                handled=True,
                profile_point=canvas_point,
                profile_line=self._profile_line,
            )
        if button is CanvasPointerButton.LEFT and temporal_overlay_hit:
            return self._transition(
                CanvasInputAction.TEMPORAL_OVERLAY_CLICKED,
                handled=True,
            )
        return self._transition(CanvasInputAction.FORWARD, handled=False)

    def move(
        self,
        *,
        global_point: CanvasInputPoint,
        canvas_point: CanvasInputPoint,
        read_only: bool,
    ) -> CanvasInputTransition:
        if self._gesture is CanvasInputGesture.PANNING:
            previous = self._pan_start or global_point
            delta = global_point.delta_from(previous)
            self._pan_start = global_point
            return self._transition(
                CanvasInputAction.PAN_MOVED,
                handled=True,
                cursor=CanvasInputCursor.CLOSED_HAND,
                pan_delta=delta,
            )
        if read_only:
            return self._transition(
                CanvasInputAction.READ_ONLY_BLOCKED,
                handled=True,
            )
        if self._gesture is CanvasInputGesture.PROFILE_LINE:
            start = (
                self._profile_line[0]
                if self._profile_line is not None
                else canvas_point
            )
            self._profile_line = (start, canvas_point)
            return self._transition(
                CanvasInputAction.PROFILE_CHANGED,
                handled=True,
                profile_point=canvas_point,
                profile_line=self._profile_line,
            )
        return self._transition(CanvasInputAction.FORWARD, handled=False)

    def release(
        self,
        *,
        button: CanvasPointerButton,
        canvas_point: CanvasInputPoint,
        read_only: bool,
    ) -> CanvasInputTransition:
        if self._gesture is CanvasInputGesture.PANNING:
            self._gesture = CanvasInputGesture.IDLE
            self._pan_start = None
            return self._transition(
                CanvasInputAction.PAN_FINISHED,
                handled=True,
            )
        if read_only:
            return self._transition(
                CanvasInputAction.READ_ONLY_BLOCKED,
                handled=True,
            )
        if (
            self._gesture is CanvasInputGesture.PROFILE_LINE
            and button is CanvasPointerButton.LEFT
        ):
            start = (
                self._profile_line[0]
                if self._profile_line is not None
                else canvas_point
            )
            self._profile_line = (start, canvas_point)
            self._gesture = CanvasInputGesture.IDLE
            return self._transition(
                CanvasInputAction.PROFILE_FINISHED,
                handled=True,
                profile_point=canvas_point,
                profile_line=self._profile_line,
            )
        return self._transition(CanvasInputAction.FORWARD, handled=False)

    def press_space(self, *, auto_repeat: bool) -> CanvasInputTransition:
        if auto_repeat:
            return self._transition(CanvasInputAction.FORWARD, handled=False)
        self._space_pan_active = True
        return self._transition(
            CanvasInputAction.SPACE_PAN_ARMED,
            handled=True,
            cursor=(
                CanvasInputCursor.CLOSED_HAND
                if self._gesture is CanvasInputGesture.PANNING
                else CanvasInputCursor.OPEN_HAND
            ),
        )

    def release_space(self, *, auto_repeat: bool) -> CanvasInputTransition:
        if auto_repeat:
            return self._transition(CanvasInputAction.FORWARD, handled=False)
        self._space_pan_active = False
        return self._transition(
            CanvasInputAction.SPACE_PAN_DISARMED,
            handled=True,
        )

    def focus_lost(self) -> CanvasInputTransition:
        self._gesture = CanvasInputGesture.IDLE
        self._space_pan_active = False
        self._pan_start = None
        return self._transition(
            CanvasInputAction.FOCUS_RESET,
            handled=True,
        )

    def double_click(self, *, read_only: bool) -> CanvasInputTransition:
        if read_only:
            return self._transition(
                CanvasInputAction.READ_ONLY_BLOCKED,
                handled=True,
            )
        return self._transition(CanvasInputAction.FORWARD, handled=False)

    def _transition(
        self,
        action: CanvasInputAction,
        *,
        handled: bool,
        cursor: CanvasInputCursor | None = None,
        pan_delta: CanvasInputPoint | None = None,
        profile_point: CanvasInputPoint | None = None,
        profile_line: CanvasInputLine | None = None,
    ) -> CanvasInputTransition:
        return CanvasInputTransition(
            action=action,
            handled=bool(handled),
            cursor=cursor or self._active_cursor(),
            pan_delta=pan_delta,
            profile_point=profile_point,
            profile_line=profile_line,
        )

    def _active_cursor(self) -> CanvasInputCursor:
        if self._gesture is CanvasInputGesture.PANNING:
            return CanvasInputCursor.CLOSED_HAND
        return self._idle_cursor()

    def _idle_cursor(self) -> CanvasInputCursor:
        if self._profile_line_enabled:
            return CanvasInputCursor.CROSSHAIR
        if self._space_pan_active:
            return CanvasInputCursor.OPEN_HAND
        return CanvasInputCursor.DEFAULT
