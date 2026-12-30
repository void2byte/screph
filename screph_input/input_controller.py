"""Unified input functions used by generated programs.

The settings menu selects the implementation, device and typing behaviour.
The same API respects live/record/disabled execution and process stop requests.
"""

import atexit
import threading

from .actuation import (
    GuiActuationError, LiveGuiActuator, create_gui_actuator, current_gui_actuator,
    common_input_actuation_config,
)
from .input_warning import InputWarning, configure_input_warning

_actuator = None
_closed = False
_lock = threading.RLock()


def _get_actuator():
    global _actuator
    scoped = current_gui_actuator()
    if scoped is not None:
        return scoped
    with _lock:
        if _closed:
            raise GuiActuationError("Input interface is closed")
        if _actuator is None:
            _actuator = create_gui_actuator(common_input_actuation_config())
        return _actuator


def prepare_mouse_tracks() -> None:
    """Initialize live trajectory data before the first command, without opening a device."""
    actuator = _get_actuator()
    if isinstance(actuator, LiveGuiActuator):
        actuator.prepare_mouse_tracks()


def close_input():
    """Stop this program's input and release held state; later calls are rejected."""
    global _closed
    scoped = current_gui_actuator()
    if scoped is not None:
        scoped.close()
        return
    with _lock:
        _closed = True
        actuator = _actuator
    if actuator is not None:
        actuator.close()


def input_safety_status():
    """Typed, read-only process safety status; never resumes input."""
    from screph_input.input_devices.emergency import input_safety_coordinator
    owner = input_safety_coordinator()
    owner.service_latch()
    return owner.status()


def describe_input_safety_dialog():
    """Expose the pending operator decision independently of native widgets."""
    from screph_input.input_devices.emergency import input_safety_coordinator
    return input_safety_coordinator().describe_dialog()


def resolve_input_safety_dialog(*, dialog_id, generation, button):
    """Operator-only explicit choice. Agent hosts must apply their review policy."""
    from screph_input.input_devices.emergency import input_safety_coordinator
    return input_safety_coordinator().resolve_dialog(
        dialog_id=dialog_id, generation=generation, button=button)


def request_input_emergency_stop(reason="operator_stop"):
    from screph_input.input_devices.emergency import input_safety_coordinator
    owner = input_safety_coordinator()
    owner.latch(reason)
    owner.service_latch()
    return owner.status()


def register_input_execution_owner(*, name, finish_callback, scope="input_execution"):
    """Trusted host registration; no PID lookup/termination belongs to input."""
    from screph_input.input_devices.emergency import input_safety_coordinator
    return input_safety_coordinator().register_execution_owner(
        name=name, finish_callback=finish_callback, scope=scope)


def _close_at_exit():
    try:
        close_input()
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Input release failed at process exit")


atexit.register(_close_at_exit)


def _warning_options(actuator, timer, ms):
    warning = InputWarning(timer, ms)
    return warning.options() if isinstance(actuator, LiveGuiActuator) else {}


def click_in_area(area, button="left", clicks=1, interval=0.0, pause_before=None, pause_after=None,
                  *, before_dispatch=None, move=True, modifiers=(),
                  input_warning_timer=None, input_warning_ms=None):
    """Click with independent 45–55 ms pauses before pressing and after release unless specified."""
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    return actuator.click_area(area, button=button, clicks=clicks, interval=interval,
                               pause_before=pause_before, pause_after=pause_after,
                               before_dispatch=before_dispatch, move=move, modifiers=modifiers, **options)


def move_to_area(area, pause_after=0.0, *, avoid=None, before_dispatch=None,
                 input_warning_timer=None, input_warning_ms=None):
    """Move into an area, preferring a point outside the supplied desktop obstacles."""
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    if avoid is not None:
        options["avoid"] = avoid
    return actuator.move_to_area(area, pause_after=pause_after,
                                before_dispatch=before_dispatch, **options)


def move_to(x, y, *, avoid=None, before_dispatch=None, input_warning_timer=None, input_warning_ms=None):
    """Move to physical desktop pixels, optionally routing around one or more areas."""
    move_to_area((x, y, 1, 1), avoid=avoid, before_dispatch=before_dispatch,
                 input_warning_timer=input_warning_timer, input_warning_ms=input_warning_ms)


def move_relative(dx, dy, *, avoid=None, input_warning_timer=None, input_warning_ms=None):
    """Move by a displacement. Obstacles use absolute physical desktop pixels."""
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    if avoid is not None:
        options["avoid"] = avoid
    return actuator.move_relative(dx, dy, **options)


def get_cursor_position():
    actuator = _get_actuator()
    if not isinstance(actuator, LiveGuiActuator):
        raise GuiActuationError("A live cursor position is unavailable in recorded/disabled execution")
    return actuator.get_cursor_position()


def type_text(text, typing_speed="medium", error_correction=None, random_pauses=None, profile=None,
              *, before_dispatch=None, input_warning_timer=None, input_warning_ms=None):
    """Type through the selected backend, checking the target before each key."""
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    return actuator.type_text(text, typing_speed=typing_speed, error_correction=error_correction,
                               random_pauses=random_pauses, profile=profile,
                               before_dispatch=before_dispatch, **options)


def set_global_typing_speed_factor(factor):
    return _get_actuator().set_typing_speed_factor(factor)


def press_hotkey(modifier, key, *, before_dispatch=None, input_warning_timer=None, input_warning_ms=None):
    """Send one physical key chord after the optional late target check."""
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    return actuator.press_hotkey(modifier, key, before_dispatch=before_dispatch, **options)


def press_key(key, delay=100, *, before_dispatch=None, input_warning_timer=None, input_warning_ms=None):
    """Send one key after preparation and the optional late target check."""
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    return actuator.press_key(key, delay, before_dispatch=before_dispatch, **options)


def drag_from_to(from_area, to_area, duration=0.5, button="left", pause_before=None, pause_after=None,
                 *, before_dispatch=None, input_warning_timer=None, input_warning_ms=None):
    """Default to independent 45–55 ms pauses before approach and after release.

    Wait 70–100 ms after each motion and after pressing, then an extra 350–500 ms before release.
    """
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    return actuator.drag_from_to(from_area, to_area, duration=duration, button=button,
                               pause_before=pause_before, pause_after=pause_after,
                               before_dispatch=before_dispatch, **options)


def scroll(amount, direction="down", x=None, y=None, pause_after=0.1, *, before_dispatch=None,
           input_warning_timer=None, input_warning_ms=None):
    actuator = _get_actuator()
    options = _warning_options(actuator, input_warning_timer, input_warning_ms)
    return actuator.scroll(amount, direction=direction, x=x, y=y, pause_after=pause_after,
                           before_dispatch=before_dispatch, **options)
