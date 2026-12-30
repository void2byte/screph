import ast
from pathlib import Path

import pytest

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application.canvas.projection.hub import CanvasProjectionHub
from screen_selector.selector.domain.display_transform import (
    DisplayTransform,
    RAW_DISPLAY_TRANSFORM,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from tests.canvas_analysis_stand import AnalysisCanvas


ROOT = Path(__file__).resolve().parents[1]
SELECTOR_ROOT = ROOT / "screen_selector" / "selector"


def _source(ref="first"):
    image = QImage(8, 8, QImage.Format.Format_RGBA8888)
    image.fill(QColor(10, 20, 30))
    return CanvasImageSource.from_qimage(image, source_ref=ref)


def test_selector_has_no_global_display_publication():
    forbidden = {
        "publish_display_image",
        "_publish_legacy_display_image",
        "claim_legacy_display_owner",
        "apply_shared_display_image",
    }
    violations = []
    for path in SELECTOR_ROOT.rglob("*.py"):
        source = path.read_text(encoding="utf-8-sig")
        if not any(name in source for name in forbidden):
            continue
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in forbidden:
                violations.append(str(path.relative_to(ROOT)))
            if isinstance(node, ast.Attribute) and node.attr in forbidden:
                violations.append(str(path.relative_to(ROOT)))
    assert violations == []


def test_projection_hub_rejects_competing_presentation_owners():
    hub = CanvasProjectionHub()
    owner = object()
    hub.claim_presentation_display_owner(owner)
    hub.claim_presentation_display_owner(owner)
    with pytest.raises(RuntimeError, match="another owner"):
        hub.claim_presentation_display_owner(object())


def test_source_navigation_does_not_restore_levels_or_create_presentations(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    analysis, presentations = canvas.analysis, canvas.presentations
    gray = DisplayTransform(channel="gray")
    analysis.apply_display_transform(gray)
    display_id = presentations.assignment("primary")
    assert display_id != "source"
    assert presentations.assign("primary", "source").ok
    assert analysis.display_state == RAW_DISPLAY_TRANSFORM
    canvas.set_source(_source("second"))
    assert presentations.assignment("primary") == "source"
    assert {spec.presentation_id for spec in presentations.specs()} == {"source", display_id}
    assert not canvas.primary.display_transform_active
    assert presentations.assign("primary", display_id).ok
    assert analysis.display_state == gray
    canvas.set_source(_source("third"))
    assert presentations.assignment("primary") == display_id
    assert analysis.display_state == gray
    assert canvas.primary.display_transform_active


@pytest.mark.parametrize("change", ["pane", "assignment", "source"])
def test_pending_levels_cannot_follow_another_target(qtbot, change):
    canvas = AnalysisCanvas(qtbot, _source())
    analysis, presentations = canvas.analysis, canvas.presentations
    assert canvas.workspace.set_split_vertical_layout().ok
    analysis.apply_display_transform(DisplayTransform(channel="gray"))
    display_id = presentations.assignment("primary")
    analysis.request_display_transform(DisplayTransform(channel="red"))
    if change == "pane":
        assert canvas.workspace.activate_pane("view_b").ok
        analysis.bind_canvas_view(canvas.workspace.active_pane().canvas_view, "view_b")
    elif change == "assignment":
        assert presentations.assign("primary", "source").ok
    else:
        canvas.set_source(_source("second"))

    qtbot.wait(80)
    assert presentations.assignment("view_b") == "source"
    assert presentations.assignment("primary") == ("source" if change == "assignment" else display_id)
    assert presentations.spec(display_id).display_options["channel"] == "gray"
    assert len(presentations.specs()) == 2


def test_pending_levels_survive_rebinding_the_same_pane(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    analysis = canvas.analysis
    gray = DisplayTransform(channel="gray")
    analysis.request_display_transform(gray)
    analysis.bind_canvas_view(canvas.primary, "primary")
    qtbot.waitUntil(lambda: analysis.display_state == gray)
    assert canvas.primary.display_transform_active


def test_last_levels_request_is_validated_once_by_presentation_owner(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    analysis = canvas.analysis
    with qtbot.waitSignal(analysis.error_occurred):
        analysis.request_display_transform(DisplayTransform(channel="red"))
        analysis.request_display_transform(DisplayTransform(low=100, high=80))
    assert canvas.presentations.assignment("primary") == "source"
    assert analysis.display_state == RAW_DISPLAY_TRANSFORM
    assert len(canvas.presentations.specs()) == 1


def test_external_update_to_assigned_presentation_refreshes_levels(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    canvas.analysis.apply_display_transform(DisplayTransform(channel="gray"))
    display_id = canvas.presentations.assignment("primary")
    updated = DisplayTransform(channel="blue", high=180)
    changes = []
    canvas.analysis.display_state_changed.connect(changes.append)
    assert canvas.presentations.set_display_transform_for_pane("primary", updated).ok
    assert canvas.presentations.assignment("primary") == display_id
    assert changes == [updated]


def test_clearing_source_clears_profile_measurements_and_undo(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    analysis = canvas.analysis
    analysis.set_profile_mode(True)
    analysis.handle_profile_line_started(QPointF(0, 0))
    analysis.handle_profile_line_finished(QPointF(2, 0))
    assert analysis.measurements and analysis.undo_stack.canUndo()
    analysis.handle_profile_line_started(QPointF(0, 1))
    canvas.set_source(None)
    assert not canvas.primary.input_state().profile_line_enabled
    assert not analysis.profile_gesture_active
    assert analysis.profile is None
    assert not analysis.undo_stack.canUndo()
    assert not analysis.measurements
    assert not canvas.primary.measurement_state()[0]


def test_canvas_pixel_consumers_use_the_shared_layer_resolver_contract():
    consumers = (
        SELECTOR_ROOT / "application" / "image_inspection_controller.py",
        SELECTOR_ROOT / "application" / "image_analysis_controller.py",
        SELECTOR_ROOT / "application" / "navigator_controller.py",
        SELECTOR_ROOT / "application/canvas/presentations/roi_source_router.py",
        ROOT / "screen_selector" / "cv" / "inspection" / "adapters.py",
    )
    missing = []
    for path in consumers:
        source = path.read_text(encoding="utf-8-sig")
        if "CanvasPixelSourceResolver" not in source:
            missing.append(str(path.relative_to(ROOT)))
    assert missing == []
