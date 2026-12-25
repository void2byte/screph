"""Read-only checks of the standard Screph composition."""

from __future__ import annotations

from typing import Any
from screen_selector.local_state_schema import SELECTOR_CAPTURE_MIN_HEIGHT

from .context import ScenarioContext


def _startup(context: ScenarioContext) -> dict[str, Any]:
    application = context.application
    if application.main_window is None or application.tray_app is None:
        raise RuntimeError("Application.run() did not compose main window and tray")
    if application.voice_session_runtime is None:
        raise RuntimeError("Application voice runtime is absent")
    return {
        "management_window_class": type(application.main_window).__name__,
        "tray_class": type(application.tray_app).__name__,
        "settings_class": type(application.settings_manager).__name__,
        "voice_runtime_class": type(application.voice_session_runtime).__name__,
    }



def _voice_runtime(context: ScenarioContext) -> dict[str, Any]:
    runtime = context.application.voice_session_runtime
    if runtime is None or runtime.settings_adapter is None:
        raise RuntimeError("ScrephVoiceSessionRuntime is not fully composed")
    snapshot = runtime.settings_adapter.capture_snapshot()
    if snapshot is None:
        raise RuntimeError("Voice settings adapter returned no snapshot")
    return {
        "runtime_class": type(runtime).__name__,
        "settings_adapter_class": type(runtime.settings_adapter).__name__,
        "settings_snapshot_class": type(snapshot).__name__,
        "microphone_accessed": False,
    }



def _selector_canvas(context: ScenarioContext) -> dict[str, Any]:
    selector = context.ensure_selector()
    required = (
        "canvas_workspace",
        "canvas_controller",
        "selection_manager",
        "tools_panel",
        "cv_panel_widget",
        "learning_workspace",
    )
    missing = [name for name in required if getattr(selector, name, None) is None]
    if missing:
        raise RuntimeError("Selector composition is incomplete: " + ", ".join(missing))
    if selector.centralWidget() is not selector.canvas_workspace:
        raise RuntimeError("Selector central Canvas was replaced")
    capture_dock = getattr(selector, "capture_dock", None)
    if capture_dock is None or not capture_dock.isVisible():
        raise RuntimeError("Selector capture dock is not visible after startup")
    # The dock has no explicit minimum: the main window stops shrinking it at the
    # minimum of its content.
    floor = max(capture_dock.minimumHeight(), capture_dock.minimumSizeHint().height())
    if floor < SELECTOR_CAPTURE_MIN_HEIGHT:
        raise RuntimeError("Selector capture dock can collapse below its working floor")
    if capture_dock.height() < SELECTOR_CAPTURE_MIN_HEIGHT:
        raise RuntimeError("Selector capture dock restored as an undiscoverable strip")
    return {
        "selector_class": type(selector).__name__,
        "central_canvas_class": type(selector.canvas_workspace).__name__,
        "required_components": list(required),
        "capture_dock_height": capture_dock.height(),
        "capture_dock_minimum_height": floor,
    }



def _annotation_tools(context: ScenarioContext) -> dict[str, Any]:
    selector = context.ensure_selector()
    coordinator = selector.learning_workspace
    names = [
        action.objectName()
        for action in coordinator._canvas_annotation_action_group.actions()
    ]
    expected = {
        "learningCanvasDetectionSelectAction",
        "learningCanvasDetectionRectangleAction",
        "learningCanvasSegmentationSelectAction",
        "learningCanvasSegmentationPolygonAction",
        "learningCanvasSegmentationBrushAddAction",
        "learningCanvasSegmentationBrushEraseAction",
        "learningCanvasSegmentationPromptPositiveAction",
        "learningCanvasSegmentationPromptNegativeAction",
        "learningCanvasSegmentationPromptBoxAction",
    }
    missing = sorted(expected.difference(names))
    if missing:
        raise RuntimeError("ML Canvas actions are missing: " + ", ".join(missing))
    if selector.centralWidget() is not context.central_canvas:
        raise RuntimeError("Annotation tools replaced the central Canvas")
    return {"action_count": len(names), "actions": names}



def _roi_workspace(context: ScenarioContext) -> dict[str, Any]:
    selector = context.ensure_selector()
    router = getattr(selector, "canvas_roi_source_router", None)
    controller = getattr(selector, "image_analysis_controller", None)
    widget = getattr(selector, "image_analysis_widget", None)
    panel = getattr(selector, "cv_panel_widget", None)
    if any(item is None for item in (router, controller, widget, panel)):
        raise RuntimeError("Canvas → processing-panel composition is incomplete")
    if getattr(panel, "roi_source_router", None) is not router:
        raise RuntimeError("Main processing panel is not bound to CanvasRoiSourceRouter")
    descriptor = router.refresh()
    return {
        "router_class": type(router).__name__,
        "analysis_controller_class": type(controller).__name__,
        "analysis_widget_class": type(widget).__name__,
        "source_available": bool(descriptor.available),
        "source_code": str(descriptor.code),
        "no_synthetic_roi_created": True,
    }

