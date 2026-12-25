"""GUI automation library implementation consumed by generated programs.

Public recognition and input APIs are exposed through ``automation_runtime``.
The caller's program owns action decisions and execution; Selector/CV authoring
and code generation do not dispatch input. The user settings menu selects
the input implementation behind the common API used by the coding agent.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str | None]] = {
    "ActionStatus": (".verification", "ActionStatus"),
    "ActionResult": (".verification", "ActionResult"),
    "run_verified_action": (".verification", "run_verified_action"),
    "wait_click_and_verify_image": (".verification", "wait_click_and_verify_image"),
    "move_relative": ("screph_input.input_controller", "move_relative"),
    "close_input": ("screph_input.input_controller", "close_input"),
    "projects": (".projects", None),
    "ActuationMode": ("screph_input.actuation", "ActuationMode"),
    "DisabledGuiActuator": ("screph_input.actuation", "DisabledGuiActuator"),
    "GuiActuationDisabled": ("screph_input.actuation", "GuiActuationDisabled"),
    "GuiActuationError": ("screph_input.actuation", "GuiActuationError"),
    "GuiActuationRecord": ("screph_input.actuation", "GuiActuationRecord"),
    "LiveGuiActuator": ("screph_input.actuation", "LiveGuiActuator"),
    "RecordingGuiActuator": ("screph_input.actuation", "RecordingGuiActuator"),
    "create_gui_actuator": ("screph_input.actuation", "create_gui_actuator"),
    "GuiActuationPreflight": ("screph_input.preflight", "GuiActuationPreflight"),
    "preflight_gui_actuation": (
        "screph_input.preflight",
        "preflight_gui_actuation",
    ),
    "GUI_BACKEND_QUALIFICATION_SCHEMA": (
        "screph_input.backend_qualification",
        "GUI_BACKEND_QUALIFICATION_SCHEMA",
    ),
    "GuiBackendQualificationIssue": (
        "screph_input.backend_qualification",
        "GuiBackendQualificationIssue",
    ),
    "GuiBackendQualificationReport": (
        "screph_input.backend_qualification",
        "GuiBackendQualificationReport",
    ),
    "qualify_gui_input_backend": (
        "screph_input.backend_qualification",
        "qualify_gui_input_backend",
    ),
    "qualify_gui_input_backends": (
        "screph_input.backend_qualification",
        "qualify_gui_input_backends",
    ),
    "GUI_INPUT_BACKEND_PROFILES": (
        "screph_input.backend_profiles",
        "GUI_INPUT_BACKEND_PROFILES",
    ),
    "GuiInputBackendProfile": (
        "screph_input.backend_profiles",
        "GuiInputBackendProfile",
    ),
    "get_gui_input_backend_profile": (
        "screph_input.backend_profiles",
        "get_gui_input_backend_profile",
    ),
    "GuiBotController": (".core", "GuiBotController"),
    "GuiAutomationCancelled": ("screph_input.session", "GuiAutomationCancelled"),
    "GuiAutomationSession": ("screph_input.session", "GuiAutomationSession"),
    "GuiFramePacket": ("screph_input.session", "GuiFramePacket"),
    "GUI_EVENT_VERSION": (".events", "GUI_EVENT_VERSION"),
    "GuiRuntimeEventEnvelope": (
        ".events",
        "GuiRuntimeEventEnvelope",
    ),
    "GuiRuntimeEventError": (".events", "GuiRuntimeEventError"),
    "GuiControlStateError": (
        "screph_input.control_state",
        "GuiControlStateError",
    ),
    "GuiControlStateReader": (
        "screph_input.control_state",
        "GuiControlStateReader",
    ),
    "GuiInputControlState": (
        "screph_input.control_state",
        "GuiInputControlState",
    ),
    "GuiProjectDocument": (".project_validation", "GuiProjectDocument"),
    "GuiProjectIssue": (".project_validation", "GuiProjectIssue"),
    "GuiProjectValidationError": (
        ".project_validation",
        "GuiProjectValidationError",
    ),
    "GuiProjectValidationReport": (
        ".project_validation",
        "GuiProjectValidationReport",
    ),
    "GuiTemplateAsset": (".project_validation", "GuiTemplateAsset"),
    "read_gui_project_document": (
        ".project_validation",
        "read_gui_project_document",
    ),
    "validate_gui_project_document": (
        ".project_validation",
        "validate_gui_project_document",
    ),
    "get_default_controller": (".core", "get_default_controller"),
    "close_default_controller": (".core", "close_default_controller"),
    "find_image_on_screen": (".core", "find_image_on_screen"),
    "wait_for_image_on_screen": (".core", "wait_for_image_on_screen"),
    "click_image_on_screen": (".core", "click_image_on_screen"),
    "move_to_image_on_screen": (".core", "move_to_image_on_screen"),
    "find_text_on_screen": (".core", "find_text_on_screen"),
    "wait_for_text_on_screen": (".core", "wait_for_text_on_screen"),
    "click_text_on_screen": (".core", "click_text_on_screen"),
    "move_to_text_on_screen": (".core", "move_to_text_on_screen"),
    "type_text_humanlike": (".core", "type_text_humanlike"),
    "press_hotkey": (".core", "press_hotkey"),
    "press_key": (".core", "press_key"),
    "set_global_typing_speed_factor": (".core", "set_global_typing_speed_factor"),
    "wait_and_click_image": (".core", "wait_and_click_image"),
    "wait_and_click_text": (".core", "wait_and_click_text"),
    "wait_for_text_change": (".core", "wait_for_text_change"),
    "wait_until_gone_image": (".core", "wait_until_gone_image"),
    "ensure_text_contains": (".core", "ensure_text_contains"),
    "find_all_images": (".core", "find_all_images"),
    "wait_for_any_image": (".core", "wait_for_any_image"),
    "wait_for_all_images": (".core", "wait_for_all_images"),
    "wait_until_each_seen": (".core", "wait_until_each_seen"),
    "wait_for_all_current": (".core", "wait_for_all_current"),
    "wait_for_all_images_current": (
        ".core",
        "wait_for_all_images_current",
    ),
    "double_click_image": (".core", "double_click_image"),
    "right_click_image": (".core", "right_click_image"),
    "GuiElement": (".projects", "GuiElement"),
    "open_project_window_binding": (".window_binding", "open_project_window_binding"),
    "retry_project_window_cleanup": (".window_binding", "retry_project_window_cleanup"),
    "load_project": (".core", "load_project"),
    "load_project_elements": (".projects", "load_project_elements"),
    "validate_project": (".projects", "validate_project"),
    "retry": (".utils", "retry"),
    "take_screenshot": (".utils", "take_screenshot"),
    "enable_action_logging": (".utils", "enable_action_logging"),
    "disable_action_logging": (".utils", "disable_action_logging"),
    "log_action": (".utils", "log_action"),
    "ScreenCaptureProtocol": ("screph_input.protocols", "ScreenCaptureProtocol"),
    "TemplateRecognizerProtocol": ("screph_input.protocols", "TemplateRecognizerProtocol"),
    "TemplateMatchProtocol": ("screph_input.protocols", "TemplateMatchProtocol"),
    "TextRecognizerProtocol": ("screph_input.protocols", "TextRecognizerProtocol"),
    "InputEmulatorProtocol": ("screph_input.protocols", "InputEmulatorProtocol"),
    "RecordedScreenCapture": (".recorded_capture", "RecordedScreenCapture"),
    "RecordedCaptureError": (".recorded_capture", "RecordedCaptureError"),
    "RecordedCaptureStatus": (".recorded_capture", "RecordedCaptureStatus"),
    "RecordedSourceState": (".recorded_capture", "RecordedSourceState"),
    "create_screen_capture": (".recorded_capture", "create_screen_capture"),
}

__all__ = [
    "ActionStatus",
    "ActionResult",
    "run_verified_action",
    "wait_click_and_verify_image",
    "move_relative",
    "close_input",
    "ActuationMode",
    "DisabledGuiActuator",
    "GuiActuationDisabled",
    "GuiActuationError",
    "GuiActuationRecord",
    "LiveGuiActuator",
    "RecordingGuiActuator",
    "create_gui_actuator",
    "GuiActuationPreflight",
    "preflight_gui_actuation",
    "GUI_BACKEND_QUALIFICATION_SCHEMA",
    "GuiBackendQualificationIssue",
    "GuiBackendQualificationReport",
    "qualify_gui_input_backend",
    "qualify_gui_input_backends",
    "GUI_INPUT_BACKEND_PROFILES",
    "GuiInputBackendProfile",
    "get_gui_input_backend_profile",
    "GuiBotController",
    "GuiAutomationCancelled",
    "GuiAutomationSession",
    "GuiFramePacket",
    "GUI_EVENT_VERSION",
    "GuiRuntimeEventEnvelope",
    "GuiRuntimeEventError",
    "GuiControlStateError",
    "GuiControlStateReader",
    "GuiInputControlState",
    "GuiProjectDocument",
    "GuiProjectIssue",
    "GuiProjectValidationError",
    "GuiProjectValidationReport",
    "GuiTemplateAsset",
    "read_gui_project_document",
    "validate_gui_project_document",
    "get_default_controller",
    "close_default_controller",
    "find_image_on_screen",
    "wait_for_image_on_screen",
    "click_image_on_screen",
    "move_to_image_on_screen",
    "find_all_images",
    "find_text_on_screen",
    "wait_for_text_on_screen",
    "click_text_on_screen",
    "move_to_text_on_screen",
    "type_text_humanlike",
    "press_hotkey",
    "press_key",
    "set_global_typing_speed_factor",
    "wait_and_click_image",
    "wait_and_click_text",
    "wait_for_text_change",
    "wait_until_gone_image",
    "ensure_text_contains",
    "wait_for_any_image",
    "wait_for_all_images",
    "wait_until_each_seen",
    "wait_for_all_current",
    "wait_for_all_images_current",
    "double_click_image",
    "right_click_image",
    "GuiElement",
    "open_project_window_binding",
    "retry_project_window_cleanup",
    "load_project",
    "load_project_elements",
    "validate_project",
    "retry",
    "take_screenshot",
    "enable_action_logging",
    "disable_action_logging",
    "log_action",
    "ScreenCaptureProtocol",
    "TemplateRecognizerProtocol",
    "TemplateMatchProtocol",
    "TextRecognizerProtocol",
    "InputEmulatorProtocol",
    "RecordedScreenCapture",
    "RecordedCaptureError",
    "RecordedCaptureStatus",
    "RecordedSourceState",
    "create_screen_capture",
]


def __getattr__(name: str) -> Any:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(name) from exc
    if module_name == ".utils":
        import automation_runtime.manager_gui.gui_automation.utils as module
    else:
        module = import_module(module_name, __name__)
    value = module if attr_name is None else getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__) | {"projects"})
