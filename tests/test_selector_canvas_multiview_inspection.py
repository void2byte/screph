from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.application.image_analysis_controller import (
    ImageAnalysisController,
)
from screen_selector.selector.application.image_inspection_controller import (
    ImageInspectionController,
)
from screen_selector.selector.application.magnifier_overlay_provider import (
    CanvasMagnifierOverlayProvider,
)
from screen_selector.selector.application.navigator_controller import NavigatorController
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationKind,
    CanvasPresentationSampleability,
)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

_APP = QApplication.instance() or QApplication([])


def _source(width: int = 16, height: int = 12) -> CanvasImageSource:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(21, 43, 65, 255))
    return CanvasImageSource.from_qimage(image, source_ref="multiview.png")


class _Event:
    def __init__(self, x: float, y: float) -> None:
        self._position = QPointF(x, y)

    def position(self) -> QPointF:
        return QPointF(self._position)


class _NavigatorOverlay(QWidget):
    recenter_requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.source = None
        self.state = None
        self.state_updates = 0

    def set_source(self, source) -> None:
        self.source = source

    def set_viewport_state(self, state) -> None:
        self.state = state
        self.state_updates += 1


def _scroll(view: CanvasWidgetView) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidget(view)
    scroll.resize(120, 80)
    return scroll


def test_pixel_probe_uses_active_view_transform_and_reports_pane_identity() -> None:
    source = _source()
    primary = CanvasWidgetView()
    secondary = CanvasWidgetView()
    secondary.set_projection_identity("view_b", read_only=False)
    secondary.set_scale_factor(2.0)
    controller = SimpleNamespace(image_source=source)
    inspection = ImageInspectionController(
        canvas_view=primary,
        canvas_controller=controller,
    )

    inspection.bind_canvas_view(secondary, "view_b")
    inspection.handle_canvas_mouse_move(_Event(4, 6))

    probe = inspection.live_probe
    assert probe.pane_id == "view_b"
    assert (probe.x, probe.y) == (2, 3)
    assert probe.rgba == (21, 43, 65, 255)
    assert probe.sampled_layer == "material:source"
    assert probe.to_payload()["pane_id"] == "view_b"


def test_pixel_probe_and_magnifier_use_exact_visible_presentation() -> None:
    source = _source()
    view = CanvasWidgetView()
    view.apply_source_projection(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    processed = source.image.copy()
    processed.fill(QColor(210, 40, 15, 255))
    frame = CanvasPresentationFrame(
        presentation_id="processed",
        kind=CanvasPresentationKind.PROCESSED_RASTER,
        source_revision=1,
        context_revision=1,
        content_revision=1,
        material_payload=processed,
        material_kind="image",
        pixel_format="rgba8",
        geometry=(source.width, source.height),
        material_revision=7,
        display_payload=processed,
        material_display_payload=processed,
        sampleability=CanvasPresentationSampleability.EXACT_IMAGE,
    )
    assert view.apply_presentation_frame(frame)
    controller = SimpleNamespace(image_source=source)
    inspection = ImageInspectionController(
        canvas_view=view,
        canvas_controller=controller,
    )
    magnifier_sources = []
    inspection.inspection_source_changed.connect(magnifier_sources.append)

    probe = inspection.inspect_image_position(QPointF(2, 3))

    assert probe.rgba == (210, 40, 15, 255)
    assert probe.sampled_layer == "material:processed"
    assert magnifier_sources[-1].image.pixelColor(2, 3).getRgb() == (
        210,
        40,
        15,
        255,
    )


def test_pixel_probe_fails_closed_for_display_only_presentation() -> None:
    source = _source()
    view = CanvasWidgetView()
    view.apply_source_projection(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    display = source.image.copy()
    frame = CanvasPresentationFrame(
        presentation_id="diff",
        kind=CanvasPresentationKind.PAIR_COMPOSITE,
        source_revision=1,
        context_revision=1,
        content_revision=1,
        material_kind="pair_composite",
        geometry=(source.width, source.height),
        display_payload=display,
        material_display_payload=display,
        sampleability=CanvasPresentationSampleability.NOT_SAMPLEABLE,
    )
    assert view.apply_presentation_frame(frame)
    inspection = ImageInspectionController(
        canvas_view=view,
        canvas_controller=SimpleNamespace(image_source=source),
    )

    probe = inspection.inspect_image_position(QPointF(2, 3))

    assert probe.rgba is None
    assert probe.sampled_layer == "material:diff"
    assert probe.error_code == "presentation_material_unavailable"


def test_magnifier_draft_overlay_rebinds_to_active_canvas_view() -> None:
    primary = CanvasWidgetView()
    secondary = CanvasWidgetView()
    primary.set_region_draft_overlay(
        {"type": "rect", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}}
    )
    secondary.set_region_draft_overlay(
        {"type": "rect", "bbox": {"x": 10, "y": 20, "w": 30, "h": 40}}
    )
    provider = CanvasMagnifierOverlayProvider(
        canvas_view=primary,
    )

    assert provider.snapshot().draft_frames == (QRectF(1, 2, 3, 4),)
    provider.bind_canvas_view(secondary)
    assert provider.snapshot().draft_frames == (QRectF(10, 20, 30, 40),)


def test_profile_samples_canonical_source_once_and_projects_shared_measurement() -> None:
    source = _source()
    primary = CanvasWidgetView()
    secondary = CanvasWidgetView()
    hub = CanvasProjectionHub()
    hub.publish_source(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    hub.register_pane("primary", primary)
    hub.register_pane("view_b", secondary)
    analysis = ImageAnalysisController(canvas_view=primary, projection_hub=hub)
    analysis.set_source(source)
    analysis.set_profile_mode(True)

    analysis.bind_canvas_view(secondary)
    assert primary.input_state().profile_line_enabled is False
    assert secondary.input_state().profile_line_enabled is True
    analysis.handle_profile_line_started(QPointF(1, 1))
    analysis.handle_profile_line_changed(QPointF(8, 1))
    analysis.handle_profile_line_finished(QPointF(8, 1))

    assert len(analysis.measurements) == 1
    assert analysis.undo_stack.count() == 1
    assert len(primary.measurement_state()[0]) == 1
    assert primary.measurement_state() == secondary.measurement_state()
    assert analysis.profile.start == QPointF(1, 1)
    assert analysis.profile.end == QPointF(8, 1)


def test_profile_and_histogram_source_use_material_not_painted_display() -> None:
    source = _source()
    view = CanvasWidgetView()
    view.apply_source_projection(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    material = source.image.copy()
    material.fill(QColor(70, 80, 90, 255))
    display = source.image.copy()
    display.fill(QColor(220, 30, 10, 255))
    frame = CanvasPresentationFrame(
        presentation_id="processed-with-display",
        kind=CanvasPresentationKind.PROCESSED_RASTER,
        source_revision=1,
        context_revision=1,
        content_revision=1,
        material_payload=material,
        material_kind="image",
        pixel_format="rgba8",
        geometry=(source.width, source.height),
        material_space="canvas_image",
        material_revision=8,
        display_payload=display,
        material_display_payload=display,
        sampleability=CanvasPresentationSampleability.EXACT_IMAGE,
        canvas_interaction_eligible=True,
    )
    assert view.apply_presentation_frame(frame)
    analysis = ImageAnalysisController(canvas_view=view)
    sources = []
    analysis.analysis_source_changed.connect(sources.append)

    analysis.set_source(source)
    analysis.handle_profile_line_started(QPointF(0, 0))
    analysis.handle_profile_line_finished(QPointF(1, 0))

    assert sources[-1].sampled_layer == "material:processed-with-display"
    assert sources[-1].source.image.pixelColor(0, 0).red() == 70
    assert analysis.profile.red == (70, 70)
    assert analysis.profile.sampled_layer == "material:processed-with-display"


def test_navigator_rebinds_without_leaving_old_view_signal_connections() -> None:
    source = _source(80, 60)
    primary = CanvasWidgetView()
    secondary = CanvasWidgetView()
    primary_scroll = _scroll(primary)
    secondary_scroll = _scroll(secondary)
    overlay = _NavigatorOverlay()
    navigator = NavigatorController(
        canvas_view=primary,
        scroll_area=primary_scroll,
        overlay=overlay,
    )
    navigator.set_source(source)
    secondary.set_scale_factor(2.0)

    navigator.bind_view(secondary, secondary_scroll)
    updates_after_bind = overlay.state_updates
    primary.set_scale_factor(3.0)

    assert navigator._canvas_view is secondary
    assert navigator._scroll_area is secondary_scroll
    assert overlay.state.scale == 2.0
    assert overlay.state_updates == updates_after_bind


def test_navigator_uses_visible_processed_raster_and_tracks_display_changes() -> None:
    source = _source(80, 60)
    view = CanvasWidgetView()
    view.apply_source_projection(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    scroll = _scroll(view)
    overlay = _NavigatorOverlay()
    navigator = NavigatorController(
        canvas_view=view,
        scroll_area=scroll,
        overlay=overlay,
    )
    navigator.set_source(source)
    assert overlay.source is source

    processed = source.image.copy()
    processed.fill(QColor(180, 30, 90, 255))
    frame = CanvasPresentationFrame(
        presentation_id="display-only",
        kind=CanvasPresentationKind.PAIR_COMPOSITE,
        source_revision=1,
        context_revision=1,
        content_revision=1,
        material_kind="pair_composite",
        geometry=(source.width, source.height),
        display_payload=processed,
        material_display_payload=processed,
        sampleability=CanvasPresentationSampleability.NOT_SAMPLEABLE,
    )

    assert view.apply_presentation_frame(frame)

    assert overlay.source is not source
    assert overlay.source.image.pixelColor(4, 5).getRgb() == (180, 30, 90, 255)
    assert overlay.state.image_size == (80, 60)


def test_named_overlay_api_is_canonical_revision_checked_and_shared() -> None:
    source = _source()
    primary = CanvasWidgetView()
    secondary = CanvasWidgetView()
    hub = CanvasProjectionHub()
    hub.publish_source(
        source,
        source.context,
        source_revision=4,
        context_revision=2,
    )
    hub.register_pane("primary", primary)
    hub.register_pane("view_b", secondary)
    payload = {"primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4}}

    assert hub.resolve_overlay_target(
        "action_cv",
        scope="canonical",
        source_revision=4,
        context_revision=2,
    ) is primary
    assert hub.publish_named_overlay(
        "action_cv",
        payload,
        scope="canonical",
        source_revision=4,
        context_revision=2,
    )
    assert primary.action_cv_candidate_overlay == payload
    assert secondary.action_cv_candidate_overlay == payload
    assert not hub.publish_named_overlay(
        "action_cv",
        {},
        scope="canonical",
        source_revision=3,
        context_revision=2,
    )
    assert not hub.publish_named_overlay(
        "action_cv",
        {},
        scope="presentation",
        source_revision=4,
        context_revision=2,
    )
    assert secondary.action_cv_candidate_overlay == payload

    secondary._projection_source_revision = -1
    replacement = {"primary_candidate_bbox": {"x": 9}}
    assert hub.publish_named_overlay(
        "action_cv",
        replacement,
        scope="canonical",
        source_revision=4,
        context_revision=2,
    )
    assert primary.action_cv_candidate_overlay == replacement
    assert secondary.action_cv_candidate_overlay == payload
    assert hub.ensure_current("view_b")
    assert secondary.action_cv_candidate_overlay == replacement


def test_presentation_scoped_overlay_can_be_cleared_from_its_owning_view() -> None:
    source = _source()
    view = CanvasWidgetView()
    hub = CanvasProjectionHub()
    hub.publish_source(
        source,
        source.context,
        source_revision=4,
        context_revision=2,
    )
    hub.register_pane("primary", view)
    view.presentation_frame = SimpleNamespace(
        presentation_id="components",
        material_revision=7,
        provenance={},
    )
    payload = {"regions": [{"evidence_id": "component-1"}]}

    assert hub.publish_named_overlay(
        "component_evidence",
        payload,
        scope="presentation",
        source_revision=4,
        context_revision=2,
        presentation_id="components",
        material_revision=7,
    )
    assert view.component_evidence_overlay == payload

    assert hub.clear_scoped_overlays_for_view(view) == 1
    assert view.component_evidence_overlay == {}
    assert hub.clear_scoped_overlays_for_view(view) == 0


def test_main_window_inspection_events_are_owned_by_router_not_primary_alias() -> None:
    source = Path("screen_selector/selector/ui/shell/main_window_setup.py").read_text(
        encoding="utf-8"
    )

    assert "canvas_subsystem = CanvasSubsystemFactory().create(" in source
    assert (
        "canvas_interaction_router = (\n"
        "        main_window.canvas_subsystem.interaction_router"
    ) in source
    assert "main_window.canvas_view.inspection_pointer_signal.connect" not in source
    assert "main_window.canvas_view.mouse_leave_signal.connect" not in source
