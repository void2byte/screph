"""Read-only locators for the finite demonstration element accent catalog.

Missing, hidden, stale, foreign-window and ambiguous targets are unavailable.
Locating an accent never navigates, creates a widget or computes a CV result.
"""
from __future__ import annotations

from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import isValid

from .demo_visual_cues import VisualCue


def _member(owner, name):
    # Names here are literals in owner-specific functions, never catalog paths.
    if owner is None or isinstance(owner, QWidget) and not isValid(owner):
        return None
    return getattr(owner, name, None)


def _eligible(widget, host):
    return (isinstance(widget, QWidget) and isValid(widget)
            and (widget is host or host.isAncestorOf(widget))
            and widget.window() is host.window()
            and widget.isVisible() and widget.isVisibleTo(host)
            and not widget.visibleRegion().isEmpty())


def _named(owner, name, host):
    matches = ([owner] if owner.objectName() == name else [])
    matches += owner.findChildren(QWidget, name)
    matches = [widget for widget in matches if _eligible(widget, host)]
    return matches[0] if len(matches) == 1 else None


def _feedback_context(execution, cue):
    return _member(_member(_member(execution, "feedback_dialog"), "chat"), "context_button")


def _capture_fps(execution, cue):
    selector = _member(execution, "selector")
    capture = _member(selector, "screen_capture_widget")
    controller = _member(capture, "controller")
    view = _member(controller, "view")
    return _member(_member(view, "ui_manager"), "fps_spinbox")


def _minimum_gap(execution, cue):
    from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
    owner = _member(_member(execution, "navigation"), "host")
    if not isinstance(owner, QWidget) or not isValid(owner):
        return None
    control = owner.sequence_parameter_widget("minimum_gap")
    return control.primary_widget() if isinstance(control, NumericParamControl) else None


def _log_level(execution, cue):
    application = _member(_member(execution, "context"), "application")
    main = _member(application, "main_window")
    return _member(_member(main, "logging_settings_tab"), "root_level_combo")


def _practice_result(execution, cue):
    return _member(_member(execution, "cv_demo"), "after")


def _pipeline_title(execution, cue):
    panel = _member(execution, "panel")
    linear = _member(_member(panel, "pipeline_editor"), "linear_editor")
    steps = _member(linear, "steps_list")
    if not isinstance(steps, QWidget) or not isValid(steps) or steps.count() == 0:
        return None
    return _member(steps.itemWidget(steps.item(0)), "title_lbl")


def _has_pixels(label):
    if not isinstance(label, QLabel) or not isValid(label):
        return False
    pixmap = label.pixmap()
    return pixmap is not None and not pixmap.isNull()


def _current_preview(execution, cue):
    panel = _member(execution, "panel")
    navigation = _member(execution, "navigation")
    owned_panel = _member(navigation, "panel")
    if isinstance(owned_panel, QWidget) and isValid(owned_panel):
        panel = owned_panel
    preview = _member(panel, "preview")
    # The source action certifies acceptance, including pipeline publications
    # that deliberately have no single-method current_result_receipt.
    return preview if _has_pixels(preview) and _member(panel, "_last_result_frame") is not None else None


def _accepted_run_id(execution, cue):
    scenario = _member(execution, "scenario_id")
    if scenario in {"demo.canvas-project", "demo.guided-tour"} and cue.scene in {"GT-030", "GT-032"}:
        case = {"GT-030": "search", "GT-032": "template"}[cue.scene]
        record = (_member(execution, "cv_records") or {}).get(case, {})
        return record.get("run_id")
    if scenario in {"demo.applied-coins", "demo.applied-color"}:
        runs = _member(_member(execution, "navigation"), "runs") or {}
        return runs.get("adjusted", {}).get("run_id")
    if scenario in {"demo.cv-code-method", "demo.cv-ai-method"}:
        ids = (_member(execution, "final_evidence") or {}).get("run_ids", ())
        return ids[0] if len(ids) == 1 else None
    return None


def _saved_preview(execution, cue, kind):
    run_id = _accepted_run_id(execution, cue)
    if not isinstance(run_id, str) or not run_id.strip():
        return None
    selector = _member(execution, "selector")
    series = _member(_member(selector, "info_panel_widget"), "image_series")
    if not isinstance(series, QWidget) or not isValid(series):
        return None
    matches = []
    for tile in series.findChildren(QWidget, "InfoPanelOutputTile"):
        data = _member(tile, "_output_data") or {}
        if data.get("cv_run_id") == run_id and data.get("kind") == kind:
            preview = _member(tile, "_preview_label")
            if isinstance(preview, QLabel) and isValid(preview):
                if kind == "text" and preview.text().strip() or kind == "mask" and _has_pixels(preview):
                    matches.append(preview)
    return matches[0] if len(matches) == 1 else None


def _mask_preview(execution, cue):
    return _saved_preview(execution, cue, "mask")


def _text_preview(execution, cue):
    return _saved_preview(execution, cue, "text")


SEMANTIC_TARGETS = {
    "semantic:feedback-context-button": _feedback_context,
    "semantic:capture-fps": _capture_fps,
    "semantic:sequence-minimum-gap": _minimum_gap,
    "semantic:workspace-log-level": _log_level,
    "semantic:practice-result": _practice_result,
    "semantic:first-pipeline-step-title": _pipeline_title,
    "semantic:cv-current-preview": _current_preview,
    "semantic:roi-mask-preview": _mask_preview,
    "semantic:roi-text-preview": _text_preview,
}


def resolve_visual_target(execution, cue: VisualCue) -> QWidget | None:
    """Resolve one current, visible, unambiguous widget inside the current host."""
    host = _member(execution, "host")
    if not isinstance(host, QWidget) or not isValid(host):
        host = _member(_member(execution, "presentation"), "host")
    if not isinstance(host, QWidget) or not isValid(host) or not host.isVisible():
        return None
    try:
        owner = _named(host, cue.parent, host) if cue.parent else host
        if owner is None:
            return None
        if cue.target.startswith("semantic:"):
            resolver = SEMANTIC_TARGETS.get(cue.target)
            target = resolver(execution, cue) if resolver else None
            if not _eligible(target, host) or not (target is owner or owner.isAncestorOf(target)):
                return None
            return target
        return _named(owner, cue.target, host)
    except (AttributeError, RuntimeError, TypeError, KeyError, IndexError):
        # Owner teardown or a missing optional owner is an ordinary skip.
        return None
