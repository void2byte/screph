"""GUI-local actuation boundary with safe replay defaults."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

import os
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence, Tuple

from screph_input.input_devices.mouse_operations import InputArea, move_target_point, parse_area, parse_avoid_areas
from .input_warning import InputWarning

Area = Tuple[int, int, int, int] | dict[str, Any] | InputArea
Avoid = Area | Sequence[Area] | None


class ActuationMode(str, Enum):
    DISABLED = "disabled"
    RECORD = "record"
    LIVE = "live"


_SCOPED_ACTUATOR = ContextVar("screph_input_actuator", default=None)


def current_gui_actuator():
    return _SCOPED_ACTUATOR.get()


@contextmanager
def gui_actuator_scope(actuator):
    """Bind common input helpers to the controller executing a callback."""
    token = _SCOPED_ACTUATOR.set(actuator)
    try:
        yield
    finally:
        _SCOPED_ACTUATOR.reset(token)


class GuiActuationError(RuntimeError):
    """Base error for GUI actuation configuration or execution."""


class GuiActuationDisabled(GuiActuationError):
    """A side effect was requested while actuation is disabled."""


class GuiActuator(Protocol):
    mode: ActuationMode

    def click_area(
        self,
        area: Area,
        *,
        button: str,
        clicks: int,
        interval: float,
        pause_before: float | None,
        pause_after: float | None,
        before_dispatch: Callable[[], None] | None = None,
        move: bool = True,
        modifiers: tuple[str, ...] = (),
    ) -> Tuple[int, int]: ...

    def move_to_area(
        self,
        area: Area,
        *,
        pause_after: float,
        avoid: Avoid = None,
        before_dispatch: Callable[[], None] | None = None,
    ) -> Tuple[int, int]: ...

    def type_text(
        self,
        text: str,
        *,
        typing_speed: str,
        error_correction: bool,
        random_pauses: bool,
        before_dispatch: Callable[[], None] | None = None,
    ) -> None: ...

    def press_hotkey(self, modifier: Any, key: str, *,
                     before_dispatch: Callable[[], None] | None = None) -> bool: ...

    def press_key(self, key: str, delay: int, *,
                  before_dispatch: Callable[[], None] | None = None) -> None: ...

    def set_typing_speed_factor(self, factor: float) -> None: ...

    def scroll(self, amount: int, *, before_dispatch: Callable[[], None] | None = None, **kwargs) -> None: ...

    def drag_from_to(self, from_area: Area, to_area: Area, *,
                     before_dispatch: Callable[[], None] | None = None, **kwargs): ...

    def move_relative(self, dx: int, dy: int, *, avoid: Avoid = None) -> None: ...

    def enable_cursor_takeover(self, enabled: bool = True, *, pause_on_focus_loss: bool = False) -> None: ...

    def wait_for_resume(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class GuiActuationRecord:
    sequence: int
    action: str
    payload: Mapping[str, Any]
    recorded_at_ns: int


def _area_center(area: Area) -> Tuple[int, int]:
    return parse_area(area).representative_point()


class DisabledGuiActuator:
    mode = ActuationMode.DISABLED

    @staticmethod
    def _reject(action: str):
        raise GuiActuationDisabled(
            f"GUI actuation '{action}' is disabled for this automation session"
        )

    def click_area(self, area: Area, **kwargs) -> Tuple[int, int]:
        return self._reject("click")

    def move_to_area(self, area: Area, *, avoid: Avoid = None,
                     before_dispatch: Callable[[], None] | None = None, **kwargs) -> Tuple[int, int]:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        return self._reject("move")

    def type_text(self, text: str, *, before_dispatch: Callable[[], None] | None = None, **kwargs) -> None:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        self._reject("type_text")

    def press_hotkey(self, modifier: Any, key: str, *,
                     before_dispatch: Callable[[], None] | None = None) -> bool:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        return self._reject("press_hotkey")

    def press_key(self, key: str, delay: int, *,
                  before_dispatch: Callable[[], None] | None = None) -> None:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        self._reject("press_key")

    def set_typing_speed_factor(self, factor: float) -> None:
        self._reject("set_typing_speed_factor")

    def scroll(self, amount: int, *, before_dispatch: Callable[[], None] | None = None, **kwargs) -> None:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        self._reject("scroll")

    def drag_from_to(self, from_area: Area, to_area: Area, *,
                     before_dispatch: Callable[[], None] | None = None, **kwargs):
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        return self._reject("drag")

    def move_relative(self, dx: int, dy: int, *, avoid: Avoid = None) -> None:
        self._reject("move_relative")

    def enable_cursor_takeover(self, enabled: bool = True, *, pause_on_focus_loss: bool = False) -> None:
        if type(enabled) is not bool or type(pause_on_focus_loss) is not bool:
            raise TypeError("Takeover options must be bool")

    def wait_for_resume(self) -> None:
        self._reject("wait_for_resume")

    def close(self) -> None:
        return None


class RecordingGuiActuator:
    mode = ActuationMode.RECORD

    def __init__(self):
        self._records: list[GuiActuationRecord] = []
        self._lock = threading.RLock()
        self._closed = False

    @property
    def records(self) -> tuple[GuiActuationRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def _record(self, action: str, payload: Mapping[str, Any], *,
                before_dispatch: Callable[[], None] | None = None) -> None:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        with self._lock:
            if self._closed:
                raise GuiActuationError("recording GUI actuator is closed")
            if before_dispatch is not None:
                before_dispatch()
                if self._closed:
                    raise GuiActuationError("recording GUI actuator is closed")
            self._records.append(
                GuiActuationRecord(
                    sequence=len(self._records) + 1,
                    action=action,
                    payload=dict(payload),
                    recorded_at_ns=time.monotonic_ns(),
                )
            )

    def click_area(
        self,
        area: Area,
        *,
        button: str,
        clicks: int,
        interval: float,
        pause_before: float | None,
        pause_after: float | None,
        before_dispatch: Callable[[], None] | None = None,
        move: bool = True,
        modifiers: tuple[str, ...] = (),
    ) -> Tuple[int, int]:
        from screph_input.input_devices.capabilities import click_modifiers
        modifiers = click_modifiers(modifiers)
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        area = parse_area(area)
        if type(move) is not bool or (not move and area.bounds[2:] != (1, 1)):
            raise ValueError("A stationary click requires an exact 1x1 target and boolean move")
        point = _area_center(area)
        with self._lock:
            if self._closed:
                raise GuiActuationError("recording GUI actuator is closed")
            # Recording has no device preparation or individual native presses.
            # Validate once, immediately before publishing the synthetic action.
            if before_dispatch is not None:
                before_dispatch()
            self._record(
                "click",
                {
                    "area": area.to_spec(),
                    "point": point,
                    "button": button,
                    "clicks": int(clicks),
                    "interval": float(interval),
                    "move": move,
                    "modifiers": modifiers,
                },
            )
        return point

    def move_to_area(
        self,
        area: Area,
        *,
        pause_after: float,
        avoid: Avoid = None,
        before_dispatch: Callable[[], None] | None = None,
    ) -> Tuple[int, int]:
        area = parse_area(area)
        obstacles = parse_avoid_areas(avoid)
        point = move_target_point(area, obstacles, recording=True)
        payload = {"area": area.to_spec(), "point": point}
        if obstacles:
            payload["avoid"] = tuple(item.to_spec() for item in obstacles)
        self._record("move", payload, before_dispatch=before_dispatch)
        return point

    def type_text(
        self,
        text: str,
        *,
        typing_speed: str,
        error_correction: bool | None,
        random_pauses: bool | None,
        profile: str | None = None,
        before_dispatch: Callable[[], None] | None = None,
    ) -> None:
        self._record(
            "type_text",
            {
                "text": text,
                "typing_speed": typing_speed,
                "error_correction": error_correction,
                "random_pauses": random_pauses,
                "profile": profile,
            },
            before_dispatch=before_dispatch,
        )

    def press_hotkey(self, modifier: Any, key: str, *,
                     before_dispatch: Callable[[], None] | None = None) -> bool:
        self._record(
            "press_hotkey",
            {"modifier": modifier, "key": key},
            before_dispatch=before_dispatch,
        )
        return False

    def press_key(self, key: str, delay: int, *,
                  before_dispatch: Callable[[], None] | None = None) -> None:
        self._record("press_key", {"key": key, "delay": int(delay)},
                     before_dispatch=before_dispatch)

    def set_typing_speed_factor(self, factor: float) -> None:
        self._record("set_typing_speed_factor", {"factor": float(factor)})

    def scroll(self, amount: int, *, before_dispatch: Callable[[], None] | None = None, **kwargs) -> None:
        self._record("scroll", {"amount": amount, **kwargs}, before_dispatch=before_dispatch)

    def drag_from_to(self, from_area: Area, to_area: Area, *,
                     before_dispatch: Callable[[], None] | None = None, **kwargs):
        if "progress" in kwargs:
            raise ValueError("PointerProgress is only available to a live actuator")
        from_area, to_area = parse_area(from_area), parse_area(to_area)
        self._record("drag", {"from_area": from_area.to_spec(), "to_area": to_area.to_spec(), **kwargs},
                     before_dispatch=before_dispatch)
        return _area_center(from_area), _area_center(to_area)

    def move_relative(self, dx: int, dy: int, *, avoid: Avoid = None) -> None:
        obstacles = parse_avoid_areas(avoid)
        payload = {"dx": dx, "dy": dy}
        if obstacles:
            payload["avoid"] = tuple(item.to_spec() for item in obstacles)
        self._record("move_relative", payload)

    def enable_cursor_takeover(self, enabled: bool = True, *, pause_on_focus_loss: bool = False) -> None:
        if type(enabled) is not bool or type(pause_on_focus_loss) is not bool:
            raise TypeError("Takeover options must be bool")

    def wait_for_resume(self) -> None:
        return None

    def close(self) -> None:
        with self._lock:
            self._closed = True


class LiveGuiActuator:
    mode = ActuationMode.LIVE

    def __init__(self, config: Optional[Mapping[str, Any]] = None):
        self._api = None
        self._closed = False
        self._config = dict(config or {})
        self._focus_resume_policy = _configured_focus_policy(self._config)
        if isinstance(self._config.get("allowed_input_backends"), (list, tuple)):
            self._config["allowed_input_backends"] = tuple(self._config["allowed_input_backends"])
        self._lifecycle_lock = threading.RLock()
        from .input_devices.track_preparation import start_track_preparation
        self._track_preparation = start_track_preparation()

    def _preflight(self, settings):
        from .preflight import preflight_gui_actuation
        config = {**self._config, "actuation_mode": "live"}
        report = preflight_gui_actuation(config, _settings=settings)
        if not report.ready:
            detail = report.detail
            if report.repair_hint:
                detail = f"{detail}. {report.repair_hint}"
            raise GuiActuationError(f"live GUI actuation preflight failed: {detail}")

    def _input_api(self):
        with self._lifecycle_lock:
            if self._closed:
                raise GuiActuationError("live GUI actuator is closed")
            if self._api is None:
                from screph_input.input_devices.actions import InputActions
                self._api = InputActions(preflight=self._preflight, focus_resume_policy=self._focus_resume_policy,
                                         track_preparation=self._track_preparation,
                                         **_configured_warning(self._config).options())
                self._track_preparation = None
            return self._api

    def _call(self, operation, *args, **kwargs):
        from screph_input.input_devices.errors import InputCancelled
        from .session import GuiAutomationCancelled
        try:
            return operation(*args, **kwargs)
        except InputCancelled as exc:
            raise GuiAutomationCancelled(str(exc)) from exc

    def click_area(
        self, area: Area, *, before_dispatch: Callable[[], None] | None = None, **kwargs,
    ) -> Tuple[int, int]:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        return self._call(self._input_api().click_in_area, area,
                          before_dispatch=before_dispatch, **kwargs)

    def move_to_area(self, area: Area, *, avoid: Avoid = None,
                     before_dispatch: Callable[[], None] | None = None, **kwargs) -> Tuple[int, int]:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        if avoid is not None:
            kwargs["avoid"] = avoid
        return self._call(self._input_api().move_to_area, area, before_dispatch=before_dispatch, **kwargs)

    def type_text(self, text: str, *, before_dispatch: Callable[[], None] | None = None, **kwargs) -> None:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        self._call(self._input_api().type_text, text=text, before_dispatch=before_dispatch, **kwargs)

    def press_hotkey(self, modifier: Any, key: str, *,
                     before_dispatch: Callable[[], None] | None = None,
                     input_warning_timer=None, input_warning_ms=None) -> bool:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        return self._call(self._input_api().press_hotkey, modifier, key, before_dispatch=before_dispatch,
                          **InputWarning(input_warning_timer, input_warning_ms).options())

    def press_key(self, key: str, delay: int, *,
                  before_dispatch: Callable[[], None] | None = None,
                  input_warning_timer=None, input_warning_ms=None) -> None:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        self._call(self._input_api().press_key, key, delay, before_dispatch=before_dispatch,
                   **InputWarning(input_warning_timer, input_warning_ms).options())

    def set_typing_speed_factor(self, factor: float) -> None:
        self._call(self._input_api().set_global_typing_speed_factor, factor)

    def scroll(self, amount: int, *, before_dispatch: Callable[[], None] | None = None, **kwargs) -> None:
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        self._call(self._input_api().scroll, amount, before_dispatch=before_dispatch, **kwargs)

    def drag_from_to(self, from_area: Area, to_area: Area, *,
                     before_dispatch: Callable[[], None] | None = None, **kwargs):
        if before_dispatch is not None and not callable(before_dispatch):
            raise TypeError("before_dispatch must be callable or None")
        return self._call(self._input_api().drag_from_to, from_area, to_area,
                          before_dispatch=before_dispatch, **kwargs)

    def move_relative(self, dx: int, dy: int, *, avoid: Avoid = None,
                      input_warning_timer=None, input_warning_ms=None) -> None:
        options = InputWarning(input_warning_timer, input_warning_ms).options()
        if avoid is not None:
            options["avoid"] = avoid
        self._call(self._input_api().move_relative, dx, dy, **options)

    def get_cursor_position(self):
        return self._call(self._input_api().get_cursor_position)

    def prepare_admission(self, *, deadline: float, input_warning_timer=None, input_warning_ms=None) -> int:
        """Pin the native admission before taking a frame. Return the effective duration in ms."""
        return self._call(self._input_api().prepare_admission, deadline=deadline,
                          **InputWarning(input_warning_timer, input_warning_ms).options())

    def prepare_mouse_tracks(self) -> None:
        """Wait for the live session's data only, without arming or opening input."""
        self._call(self._input_api().prepare_mouse_tracks)

    def enable_cursor_takeover(self, enabled: bool = True, *, pause_on_focus_loss: bool = False) -> None:
        """Opt into process-wide idle pointer pause; no device is opened here."""
        if type(enabled) is not bool or type(pause_on_focus_loss) is not bool:
            raise TypeError("Takeover options must be bool")
        self._call(self._input_api().enable_cursor_takeover, enabled,pause_on_focus_loss=pause_on_focus_loss)

    def wait_for_resume(self) -> None:
        self._call(self._input_api().wait_for_resume)

    def close(self) -> None:
        with self._lifecycle_lock:
            self._closed = True
            api = self._api
            if self._track_preparation is not None:
                self._track_preparation.cancel()
                self._track_preparation = None
        if api is not None:
            api.close()

    def input_safety_status(self):
        """Observe the shared latch without opening a device or resuming input."""
        from .input_controller import input_safety_status
        return input_safety_status()

    def emergency_stop(self, reason="operator_stop"):
        from .input_controller import request_input_emergency_stop
        return request_input_emergency_stop(reason)


def _parse_bool(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _configured_focus_policy(config):
    from screph_input.input_devices.pause import validate_focus_resume_policy
    return validate_focus_resume_policy(config.get('focus_resume_policy', os.getenv('AM_FOCUS_RESUME_POLICY', 'auto')))


def _configured_warning(config):
    return InputWarning(config.get("input_warning_timer"), config.get("input_warning_ms"))


def create_gui_actuator(
    config: Optional[Mapping[str, Any]] = None,
    *, input_warning_timer: bool | None = None, input_warning_ms: int | None = None,
) -> GuiActuator:
    config = {**(config or {}), **InputWarning(input_warning_timer, input_warning_ms).options()}
    _configured_warning(config)
    _configured_focus_policy(config)
    requested = (
        config.get("actuation_mode")
        or os.getenv("AM_ACTUATION_MODE")
        or ActuationMode.DISABLED.value
    )
    try:
        mode = ActuationMode(str(requested).strip().lower())
    except ValueError as exc:
        raise GuiActuationError(f"unknown GUI actuation mode: {requested!r}") from exc

    if mode is ActuationMode.LIVE:
        live_approved = _parse_bool(
            config.get("allow_live_actuation")
            if "allow_live_actuation" in config
            else os.getenv("AM_ALLOW_LIVE_ACTUATION")
        )
        if not live_approved:
            raise GuiActuationError(
                "live GUI actuation requires " "allow_live_actuation=true"
            )

    if mode is ActuationMode.DISABLED:
        return DisabledGuiActuator()
    if mode is ActuationMode.RECORD:
        return RecordingGuiActuator()
    return LiveGuiActuator(config)


def common_input_actuation_config(
    config: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Resolve execution mode for the common API used by final programs.

    Explicit run configuration wins. Calls in a normal program are live;
    recorded capture defaults to disabled input. Device selection is internal
    and comes from the input settings menu.
    """

    resolved = dict(config or {})
    resolved['focus_resume_policy'] = _configured_focus_policy(resolved)
    if resolved.get("actuation_mode") or os.getenv("AM_ACTUATION_MODE"):
        return resolved
    recorded_source = bool(
        resolved.get("recorded_capture_path") or os.getenv("AM_RECORDING_PATH")
    )
    if recorded_source:
        resolved["actuation_mode"] = ActuationMode.DISABLED.value
    else:
        resolved["actuation_mode"] = ActuationMode.LIVE.value
        resolved["allow_live_actuation"] = True
    return resolved
