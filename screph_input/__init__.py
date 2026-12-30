"""Screph Input Emulation Library: keyboard/mouse for programs without Qt.

The program selects an implementation (Arduino HID or serial, FakerInput,
PS/2 filter, VHF, Linux uinput) in the settings store and calls the unified
API; the library never switches backends by itself. Preflight qualifies the
chosen backend, the safety presentation supervises live input, recorded mouse
tracks pace the pointer. Settings and personal tracks live under the data
directory (``paths.data_dir``); firmware, driver packages and the bundled
track set ship inside the package. Submodules load lazily.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str | None]] = {
    # unified API
    "input_controller": (".input_controller", None),
    "configure_input_warning": (".input_warning", "configure_input_warning"),
    "InputWarning": (".input_warning", "InputWarning"),
    "click_in_area": (".input_controller", "click_in_area"),
    "drag_from_to": (".input_controller", "drag_from_to"),
    "get_cursor_position": (".input_controller", "get_cursor_position"),
    "move_relative": (".input_controller", "move_relative"),
    "move_to": (".input_controller", "move_to"),
    "move_to_area": (".input_controller", "move_to_area"),
    "press_hotkey": (".input_controller", "press_hotkey"),
    "press_key": (".input_controller", "press_key"),
    "scroll": (".input_controller", "scroll"),
    "type_text": (".input_controller", "type_text"),
    "close_input": (".input_controller", "close_input"),
    "prepare_mouse_tracks": (".input_controller", "prepare_mouse_tracks"),
    "input_safety_status": (".input_controller", "input_safety_status"),
    "describe_input_safety_dialog": (".input_controller", "describe_input_safety_dialog"),
    "resolve_input_safety_dialog": (".input_controller", "resolve_input_safety_dialog"),
    "request_input_emergency_stop": (".input_controller", "request_input_emergency_stop"),
    "register_input_execution_owner": (".input_controller", "register_input_execution_owner"),
    # devices and errors
    "InputActions": (".input_devices.actions", "InputActions"),
    "InputArea": (".input_devices.mouse_operations", "InputArea"),
    "parse_area": (".input_devices.mouse_operations", "parse_area"),
    "InputEmulationError": (".input_devices.wrapper", "InputEmulationError"),
    "InputEmulatorWrapper": (".input_devices.wrapper", "InputEmulatorWrapper"),
    "InputEmergencyStopped": (".input_devices.emergency", "InputEmergencyStopped"),
    "InputSafetyStatus": (".input_devices.emergency", "InputSafetyStatus"),
    "InputMotionInterrupted": (".input_devices.pause", "InputMotionInterrupted"),
    "InputTargetChanged": (".input_devices.errors", "InputTargetChanged"),
    "physical_coordinates": (".input_devices.windows_coordinates", "physical_coordinates"),
    # backends, settings, preflight
    "configure_process_backend": (".backend_selection", "configure_process_backend"),
    "process_backend": (".backend_selection", "process_backend"),
    "configure_timeout_profile": (".timeout_profile", "configure_timeout_profile"),
    "load_input_emulation_settings": (".settings", "load_input_emulation_settings"),
    "save_input_emulation_settings": (".settings", "save_input_emulation_settings"),
    "InputEmulationSettingsError": (".settings", "InputEmulationSettingsError"),
    "register_settings_history": (".settings", "register_settings_history"),
    "GUI_INPUT_BACKEND_IDS": (".backend_profiles", "GUI_INPUT_BACKEND_IDS"),
    "get_gui_input_backend_profile": (".backend_profiles", "get_gui_input_backend_profile"),
    "qualify_gui_input_backend": (".backend_qualification", "qualify_gui_input_backend"),
    "preflight_gui_actuation": (".preflight", "preflight_gui_actuation"),
    "GuiActuationPreflight": (".preflight", "GuiActuationPreflight"),
    # actuation and sessions
    "ActuationMode": (".actuation", "ActuationMode"),
    "create_gui_actuator": (".actuation", "create_gui_actuator"),
    "GuiActuationError": (".actuation", "GuiActuationError"),
    "GuiActuationDisabled": (".actuation", "GuiActuationDisabled"),
    "GuiAutomationSession": (".session", "GuiAutomationSession"),
    "GuiAutomationCancelled": (".session", "GuiAutomationCancelled"),
    "SupervisedInputPresentation": (".safety_presentation", "SupervisedInputPresentation"),
}

__all__ = sorted(_EXPORTS)
__version__ = "0.1.0"


def __getattr__(name: str) -> Any:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(name) from exc
    module = import_module(module_name, __name__)
    value = module if attr_name is None else getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
