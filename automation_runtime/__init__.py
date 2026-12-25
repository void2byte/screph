"""Screph automation libraries for generated scripts and programs.

Screph prepares visual context and a user task for a coding agent. The resulting
program calls these recognition, wait, input, and telemetry APIs when executed.
Input uses the Screph Input Emulation Library (screph_input) through a unified
API. The user chooses its implementation in the settings menu. Screen and window
capture uses the Screph Capture Library (screph_capture). Automation Manager is a
supporting script launcher and observer.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    "physical_coordinates": ("screph_input.input_devices.windows_coordinates", "physical_coordinates"),
    "match_template_image": (".image_matching", "match_template_image"),
    "ProjectCVError": (".project_cv", "ProjectCVError"),
    "ProjectCVObservation": (".project_cv", "ProjectCVObservation"),
    "evaluate_project_cv": (".project_cv", "evaluate_project_cv"),
    "replay_project_cv_sequence": (".project_cv", "replay_project_cv_sequence"),
    "ActionStatus": (".manager_gui.gui_automation.verification", "ActionStatus"),
    "ActionResult": (".manager_gui.gui_automation.verification", "ActionResult"),
    "run_verified_action": (".manager_gui.gui_automation.verification", "run_verified_action"),
    "wait_click_and_verify_image": (".manager_gui.gui_automation.verification", "wait_click_and_verify_image"),
    "move_relative": ("screph_input.input_controller", "move_relative"),
    "close_input": ("screph_input.input_controller", "close_input"),
    "input_safety_status": ("screph_input.input_controller", "input_safety_status"),
    "configure_input_warning": ("screph_input.input_warning", "configure_input_warning"),
    "InputEmergencyStopped": ("screph_input.input_devices.emergency", "InputEmergencyStopped"),
    "InputMotionInterrupted": ("screph_input.input_devices.pause", "InputMotionInterrupted"),
    "InputSafetyStatus": ("screph_input.input_devices.emergency", "InputSafetyStatus"),
    "describe_input_safety_dialog": ("screph_input.input_controller", "describe_input_safety_dialog"),
    "resolve_input_safety_dialog": ("screph_input.input_controller", "resolve_input_safety_dialog"),
    "request_input_emergency_stop": ("screph_input.input_controller", "request_input_emergency_stop"),
    "register_input_execution_owner": ("screph_input.input_controller", "register_input_execution_owner"),
    "ActuationMode": (
        "screph_input.actuation",
        "ActuationMode",
    ),
    "DisabledGuiActuator": (
        "screph_input.actuation",
        "DisabledGuiActuator",
    ),
    "InputTargetChanged": (
        "screph_input.input_devices.errors",
        "InputTargetChanged",
    ),
    "GuiActuationDisabled": (
        "screph_input.actuation",
        "GuiActuationDisabled",
    ),
    "GuiActuationError": (
        "screph_input.actuation",
        "GuiActuationError",
    ),
    "GuiActuationRecord": (
        "screph_input.actuation",
        "GuiActuationRecord",
    ),
    "LiveGuiActuator": (
        "screph_input.actuation",
        "LiveGuiActuator",
    ),
    "RecordingGuiActuator": (
        "screph_input.actuation",
        "RecordingGuiActuator",
    ),
    "create_gui_actuator": (
        "screph_input.actuation",
        "create_gui_actuator",
    ),
    "GuiActuationPreflight": (
        "screph_input.preflight",
        "GuiActuationPreflight",
    ),
    "preflight_gui_actuation": (
        "screph_input.preflight",
        "preflight_gui_actuation",
    ),
    "GuiBotController": (".manager_gui.gui_automation.core", "GuiBotController"),
    "GuiAutomationCancelled": (
        "screph_input.session",
        "GuiAutomationCancelled",
    ),
    "GuiAutomationSession": (
        "screph_input.session",
        "GuiAutomationSession",
    ),
    "GuiFramePacket": (
        "screph_input.session",
        "GuiFramePacket",
    ),
    "GUI_EVENT_VERSION": (
        ".manager_gui.gui_automation.events",
        "GUI_EVENT_VERSION",
    ),
    "GuiRuntimeEventEnvelope": (
        ".manager_gui.gui_automation.events",
        "GuiRuntimeEventEnvelope",
    ),
    "GuiRuntimeEventError": (
        ".manager_gui.gui_automation.events",
        "GuiRuntimeEventError",
    ),
    "GuiProjectDocument": (
        ".manager_gui.gui_automation.project_validation",
        "GuiProjectDocument",
    ),
    "GuiProjectIssue": (
        ".manager_gui.gui_automation.project_validation",
        "GuiProjectIssue",
    ),
    "GuiProjectValidationError": (
        ".manager_gui.gui_automation.project_validation",
        "GuiProjectValidationError",
    ),
    "GuiProjectValidationReport": (
        ".manager_gui.gui_automation.project_validation",
        "GuiProjectValidationReport",
    ),
    "GuiTemplateAsset": (
        ".manager_gui.gui_automation.project_validation",
        "GuiTemplateAsset",
    ),
    "read_gui_project_document": (
        ".manager_gui.gui_automation.project_validation",
        "read_gui_project_document",
    ),
    "validate_gui_project_document": (
        ".manager_gui.gui_automation.project_validation",
        "validate_gui_project_document",
    ),
    "GuiElement": (".manager_gui.gui_automation.projects", "GuiElement"),
    "open_project_window_binding": (".manager_gui.gui_automation.window_binding", "open_project_window_binding"),
    "retry_project_window_cleanup": (".manager_gui.gui_automation.window_binding", "retry_project_window_cleanup"),
    "load_project": (".manager_gui.gui_automation.core", "load_project"),
    "load_project_elements": (
        ".manager_gui.gui_automation.projects",
        "load_project_elements",
    ),
    "validate_project": (".manager_gui.gui_automation.projects", "validate_project"),
    "get_am_parameters": (
        ".manager_gui.gui_automation.projects",
        "get_am_parameters",
    ),
    "get_default_controller": (
        ".manager_gui.gui_automation.core",
        "get_default_controller",
    ),
    "close_default_controller": (
        ".manager_gui.gui_automation.core",
        "close_default_controller",
    ),
    "find_image_on_screen": (
        ".manager_gui.gui_automation.core",
        "find_image_on_screen",
    ),
    "wait_for_image_on_screen": (
        ".manager_gui.gui_automation.core",
        "wait_for_image_on_screen",
    ),
    "click_image_on_screen": (
        ".manager_gui.gui_automation.core",
        "click_image_on_screen",
    ),
    "move_to_image_on_screen": (
        ".manager_gui.gui_automation.core",
        "move_to_image_on_screen",
    ),
    "find_text_on_screen": (
        ".manager_gui.gui_automation.core",
        "find_text_on_screen",
    ),
    "wait_for_text_on_screen": (
        ".manager_gui.gui_automation.core",
        "wait_for_text_on_screen",
    ),
    "click_text_on_screen": (
        ".manager_gui.gui_automation.core",
        "click_text_on_screen",
    ),
    "move_to_text_on_screen": (
        ".manager_gui.gui_automation.core",
        "move_to_text_on_screen",
    ),
    "emit_screen": (".manager_gui.gui_automation.core", "emit_screen"),
    "emit_template": (".manager_gui.gui_automation.core", "emit_template"),
    "emit_match": (".manager_gui.gui_automation.core", "emit_match"),
    "emit_progress": (".manager_gui.gui_automation.core", "emit_progress"),
    "emit_step": (".manager_gui.gui_automation.core", "emit_step"),
    "wait_and_click_image": (
        ".manager_gui.gui_automation.core",
        "wait_and_click_image",
    ),
    "wait_and_click_text": (
        ".manager_gui.gui_automation.core",
        "wait_and_click_text",
    ),
    "wait_for_text_change": (
        ".manager_gui.gui_automation.core",
        "wait_for_text_change",
    ),
    "wait_until_gone_image": (
        ".manager_gui.gui_automation.core",
        "wait_until_gone_image",
    ),
    "ensure_text_contains": (
        ".manager_gui.gui_automation.core",
        "ensure_text_contains",
    ),
    "find_all_images": (".manager_gui.gui_automation.core", "find_all_images"),
    "wait_for_any_image": (
        ".manager_gui.gui_automation.core",
        "wait_for_any_image",
    ),
    "wait_for_all_images": (
        ".manager_gui.gui_automation.core",
        "wait_for_all_images",
    ),
    "wait_until_each_seen": (
        ".manager_gui.gui_automation.core",
        "wait_until_each_seen",
    ),
    "wait_for_all_current": (
        ".manager_gui.gui_automation.core",
        "wait_for_all_current",
    ),
    "wait_for_all_images_current": (
        ".manager_gui.gui_automation.core",
        "wait_for_all_images_current",
    ),
    "double_click_image": (
        ".manager_gui.gui_automation.core",
        "double_click_image",
    ),
    "right_click_image": (
        ".manager_gui.gui_automation.core",
        "right_click_image",
    ),
    "click_in_area": (
        "screph_input.input_controller",
        "click_in_area",
    ),
    "move_to_area": (
        "screph_input.input_controller",
        "move_to_area",
    ),
    "move_to": (
        "screph_input.input_controller",
        "move_to",
    ),
    "get_cursor_position": (
        "screph_input.input_controller",
        "get_cursor_position",
    ),
    "type_text": (
        "screph_input.input_controller",
        "type_text",
    ),
    "press_hotkey": (
        "screph_input.input_controller",
        "press_hotkey",
    ),
    "press_key": (
        "screph_input.input_controller",
        "press_key",
    ),
    "drag_from_to": (
        "screph_input.input_controller",
        "drag_from_to",
    ),
    "scroll": (
        "screph_input.input_controller",
        "scroll",
    ),
    "retry": (".manager_gui.gui_automation.utils", "retry"),
    "take_screenshot": (".manager_gui.gui_automation.utils", "take_screenshot"),
    "enable_action_logging": (
        ".manager_gui.gui_automation.utils",
        "enable_action_logging",
    ),
    "disable_action_logging": (
        ".manager_gui.gui_automation.utils",
        "disable_action_logging",
    ),
    "log_action": (".manager_gui.gui_automation.utils", "log_action"),
    "ScreenCaptureProtocol": (
        "screph_input.protocols",
        "ScreenCaptureProtocol",
    ),
    "TemplateMatchProtocol": (
        "screph_input.protocols",
        "TemplateMatchProtocol",
    ),
    "RecordedScreenCapture": (
        ".manager_gui.gui_automation.recorded_capture",
        "RecordedScreenCapture",
    ),
    "RecordedCaptureError": (
        ".manager_gui.gui_automation.recorded_capture",
        "RecordedCaptureError",
    ),
    "RecordedCaptureStatus": (
        ".manager_gui.gui_automation.recorded_capture",
        "RecordedCaptureStatus",
    ),
    "RecordedSourceState": (
        ".manager_gui.gui_automation.recorded_capture",
        "RecordedSourceState",
    ),
    "create_screen_capture": (
        ".manager_gui.gui_automation.recorded_capture",
        "create_screen_capture",
    ),
}

__all__ = [
    "physical_coordinates",
    "ProjectCVError",
    "ProjectCVObservation",
    "evaluate_project_cv",
    "match_template_image",
    "replay_project_cv_sequence",
    "ActionStatus",
    "ActionResult",
    "run_verified_action",
    "wait_click_and_verify_image",
    "move_relative",
    "close_input",
    "input_safety_status",
    "configure_input_warning",
    "InputEmergencyStopped",
    "InputMotionInterrupted",
    "InputSafetyStatus",
    "describe_input_safety_dialog",
    "resolve_input_safety_dialog",
    "request_input_emergency_stop",
    "register_input_execution_owner",
    "ActuationMode",
    "DisabledGuiActuator",
    "InputTargetChanged",
    "GuiActuationDisabled",
    "GuiActuationError",
    "GuiActuationRecord",
    "LiveGuiActuator",
    "RecordingGuiActuator",
    "create_gui_actuator",
    "GuiActuationPreflight",
    "preflight_gui_actuation",
    "GuiBotController",
    "GuiAutomationCancelled",
    "GuiAutomationSession",
    "GuiFramePacket",
    "GUI_EVENT_VERSION",
    "GuiRuntimeEventEnvelope",
    "GuiRuntimeEventError",
    "GuiProjectDocument",
    "GuiProjectIssue",
    "GuiProjectValidationError",
    "GuiProjectValidationReport",
    "GuiTemplateAsset",
    "read_gui_project_document",
    "validate_gui_project_document",
    "GuiElement",
    "open_project_window_binding",
    "retry_project_window_cleanup",
    "load_project",
    "load_project_elements",
    "validate_project",
    "get_am_parameters",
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
    "click_in_area",
    "move_to_area",
    "move_to",
    "get_cursor_position",
    "type_text",
    "press_hotkey",
    "press_key",
    "drag_from_to",
    "scroll",
    "emit_screen",
    "emit_template",
    "emit_match",
    "emit_progress",
    "emit_step",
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
    "retry",
    "take_screenshot",
    "enable_action_logging",
    "disable_action_logging",
    "log_action",
    "ScreenCaptureProtocol",
    "TemplateMatchProtocol",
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
    if module_name == ".manager_gui.gui_automation.utils":
        import automation_runtime.manager_gui.gui_automation.utils as module
    else:
        module = import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
