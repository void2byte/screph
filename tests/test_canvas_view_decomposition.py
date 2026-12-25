import ast
from pathlib import Path


WIDGET_PATH = Path(
    "screen_selector/selector/ui/canvas/widgets/canvas.py"
)


def _widget_class() -> ast.ClassDef:
    tree = ast.parse(WIDGET_PATH.read_text(encoding="utf-8"))
    return next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "CanvasWidgetView"
    )


def _method(name: str) -> ast.FunctionDef:
    return next(
        node
        for node in _widget_class().body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def test_widget_has_no_duplicate_extracted_owner_fields() -> None:
    forbidden = {
        "_is_panning",
        "_pan_start_pos",
        "_space_pan_active",
        "_profile_line_mode",
        "_profile_line_dragging",
        "_profile_line",
        "base_image",
        "display_pixmap",
        "display_image",
        "display_transform_active",
        "image_context",
        "presentation_frame",
        "presentation_id",
        "presentation_material_payload",
        "presentation_display_payload",
        "presentation_display_mode",
        "cv_overlay_image",
        "action_cv_candidate_overlay",
        "temporal_cv_overlay",
        "component_evidence_overlay",
        "agent_preview_overlay",
        "active_segment_line",
        "_selection_locator_element_id",
        "_selection_locator_elapsed",
        "_selection_locator_timer",
    }
    stored_attributes = {
        node.attr
        for node in ast.walk(_widget_class())
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)
    }
    assert not forbidden.intersection(stored_attributes)


def test_qt_event_methods_are_thin_input_adapter_delegates() -> None:
    for name in (
        "mousePressEvent",
        "mouseMoveEvent",
        "mouseReleaseEvent",
        "focusOutEvent",
        "keyPressEvent",
        "keyReleaseEvent",
        "mouseDoubleClickEvent",
    ):
        method = _method(name)
        source = ast.unparse(method)
        assert "self._input_adapter" in source, name
        assert len(method.body) <= 2, name


def test_raster_and_render_consumers_use_public_view_contracts() -> None:
    viewport_source = Path(
        "screen_selector/selector/application/canvas/workspace/viewport_link_controller.py"
    ).read_text(encoding="utf-8")
    zoom_source = Path(
        "screen_selector/selector/ui/zoom/zoom_manager.py"
    ).read_text(encoding="utf-8")
    rendering_source = Path(
        "screen_selector/selector/ui/canvas/rendering/projection_builder.py"
    ).read_text(encoding="utf-8")

    assert "base_pixmap" not in viewport_source
    assert "base_pixmap" not in zoom_source
    assert 'getattr(view, "_profile_line"' not in rendering_source
    assert 'getattr(view, "_measurements"' not in rendering_source
    assert 'getattr(view, "_selected_measurement_id"' not in rendering_source
    assert "view.profile_line()" in rendering_source
    assert "view.measurement_state()" in rendering_source


def test_widget_routes_view_aid_hit_testing_through_registry() -> None:
    input_source = Path(
        "screen_selector/selector/ui/canvas/interaction/input_adapter.py"
    ).read_text(encoding="utf-8")
    assert "view_aid_region_at" in input_source
    assert "host.component_evidence_overlay," not in input_source
    assert "host.temporal_cv_overlay," not in input_source
