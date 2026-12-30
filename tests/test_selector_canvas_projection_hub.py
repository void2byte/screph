from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationKind,
)
from screen_selector.selector.domain.canvas_render_snapshot import (
    CanvasRenderSnapshot,
)
from screen_selector.selector.domain.canvas_projection_state import (
    CanvasViewProjectionState,
)
from screen_selector.selector.domain.canvas_layers import (
    CanvasLayerState,
    default_canvas_layer_stack,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.rendering import (projection_builder as canvas_rendering)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

_APP = QApplication.instance() or QApplication([])


def test_application_projection_services_use_public_view_identity_contract() -> None:
    paths = (
        "screen_selector/selector/application/canvas/projection/hub.py",
        "screen_selector/selector/application/canvas/workspace/active_view_binding.py",
    )

    for path in paths:
        source = Path(path).read_text(encoding="utf-8")
        assert "_projection_source_revision" not in source
        assert "_projection_context_revision" not in source


def _source(width: int = 64, height: int = 48) -> CanvasImageSource:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(12, 34, 56, 255))
    return CanvasImageSource.from_qimage(image, source_ref="projection.png")


def _snapshot(
    *,
    source_revision: int = 1,
    context_revision: int = 1,
    render_revision: int = 1,
    element: object | None = None,
) -> CanvasRenderSnapshot:
    return CanvasRenderSnapshot(
        source_revision=source_revision,
        context_revision=context_revision,
        render_revision=render_revision,
        elements={"element": element or object()},
        edges=(object(),),
        features={"feature": object()},
        feature_statuses={"feature": {"state": "valid"}},
        feature_semantics={"feature": {"label": "edge"}},
        view_options={"pixel_grid_enabled": False},
    )


def test_render_snapshot_freezes_containers_but_shares_domain_objects() -> None:
    element = object()
    source_elements = {"element": element}
    snapshot = CanvasRenderSnapshot(
        source_revision=1,
        context_revision=2,
        render_revision=3,
        elements=source_elements,
        edges=[element],
        feature_statuses={"feature": {"state": "valid"}},
    )
    source_elements["later"] = object()

    assert snapshot.elements == {"element": element}
    assert snapshot.elements["element"] is element
    assert snapshot.edges == (element,)
    with pytest.raises(TypeError):
        snapshot.elements["other"] = object()
    with pytest.raises(TypeError):
        snapshot.feature_statuses["feature"]["state"] = "rejected"


def test_projection_hub_fans_one_snapshot_to_primary_and_replica() -> None:
    hub = CanvasProjectionHub()
    primary = CanvasWidgetView()
    replica = CanvasWidgetView()
    source = _source()
    element = object()
    hub.register_pane("primary", primary, read_only=False)
    hub.register_pane("view_b", replica, read_only=True)

    assert hub.publish_source(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    snapshot = _snapshot(element=element)
    assert hub.publish(snapshot)

    assert primary.base_image is source.image
    assert replica.base_image is source.image
    assert primary.elements_to_draw["element"] is element
    assert replica.elements_to_draw["element"] is element
    assert primary.elements_to_draw is snapshot.elements
    assert replica.elements_to_draw is snapshot.elements
    assert primary._projection_render_revision == 1
    assert replica._projection_render_revision == 1
    assert replica.projection_read_only is True
    assert replica.pixel_grid_enabled is False


def test_projection_hub_rejects_stale_source_and_render_revisions() -> None:
    hub = CanvasProjectionHub()
    view = CanvasWidgetView()
    source = _source()
    hub.register_pane("primary", view)
    assert hub.publish_source(
        source,
        source.context,
        source_revision=4,
        context_revision=2,
    )
    assert hub.publish(
        _snapshot(source_revision=4, context_revision=2, render_revision=7)
    )

    assert not hub.publish_source(
        source,
        source.context,
        source_revision=3,
        context_revision=99,
    )
    assert not hub.publish(
        _snapshot(source_revision=4, context_revision=2, render_revision=7)
    )
    assert not hub.publish(
        _snapshot(source_revision=3, context_revision=2, render_revision=8)
    )
    assert view._projection_render_revision == 7


def test_hidden_pane_replays_current_projection_and_keeps_its_presentation() -> None:
    hub = CanvasProjectionHub()
    source = _source()
    assert hub.publish_source(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    snapshot = _snapshot(render_revision=5)
    assert hub.publish(snapshot)

    owner = QWidget()
    owner.hide()
    view = CanvasWidgetView()
    hub.register_pane(
        "view_b",
        view,
        visibility_owner=owner,
        read_only=True,
    )
    assert view.projection_state().render_revision == -1

    owner.show()
    assert hub.ensure_current("view_b")
    assert view.base_image is source.image
    assert view.elements_to_draw is snapshot.elements

    display = source.image.copy()
    display.fill(QColor(200, 10, 10, 255))
    frame = CanvasPresentationFrame(
        presentation_id="display-b",
        kind=CanvasPresentationKind.DISPLAY_TRANSFORM,
        source_revision=1,
        context_revision=1,
        content_revision=1,
        geometry=(source.width, source.height),
        material_payload=source.image,
        material_kind="image",
        pixel_format="rgba8",
        display_payload=display,
    )
    assert view.apply_presentation_frame(frame)
    assert view.display_transform_active

    owner.hide()
    latest = _snapshot(render_revision=6)
    assert hub.publish(latest)
    assert view.projection_state().render_revision == 5
    owner.show()
    assert hub.ensure_current("view_b")
    assert view.projection_state().render_revision == 6
    assert view.base_image is source.image
    assert view.elements_to_draw is latest.elements
    assert view.current_presentation_frame() is frame
    assert view.display_transform_active
    assert view.display_pixmap.toImage().pixelColor(0, 0) == display.pixelColor(0, 0)


def test_lifecycle_can_initialize_hidden_pane_before_external_attachment() -> None:
    hub = CanvasProjectionHub()
    source = _source()
    assert hub.publish_source(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    snapshot = _snapshot(render_revision=5)
    assert hub.publish(snapshot)
    owner = QWidget()
    owner.hide()
    view = CanvasWidgetView()

    hub.register_pane(
        "view_b",
        view,
        visibility_owner=owner,
        initialize_hidden=True,
    )

    assert view.projection_state().source_revision == 1
    assert view.projection_state().context_revision == 1
    assert view.projection_state().render_revision == 5
    assert hub.pane_is_interaction_compatible("view_b")

    # A presentation attachment may retain an overlay replay for the still
    # hidden pane.  Showing it must not resend and reject render revision 5.
    hub.mark_dirty("view_b")
    owner.show()
    assert hub.ensure_current("view_b")
    assert view.projection_state().render_revision == 5
    assert hub._panes["view_b"].dirty is False


def test_hidden_initialization_failure_rolls_back_new_registration() -> None:
    class _RejectingView:
        def set_projection_identity(self, *_args, **_kwargs):
            pass

        def set_projection_hub(self, _hub):
            pass

        def apply_source_projection(self, *_args, **_kwargs):
            return False

        def projection_state(self):
            return None

    hub = CanvasProjectionHub()
    owner = QWidget()
    owner.hide()

    with pytest.raises(RuntimeError, match="could not initialize"):
        hub.register_pane(
            "view_b",
            _RejectingView(),
            visibility_owner=owner,
            initialize_hidden=True,
        )

    assert "view_b" not in hub.pane_ids()


def test_overlay_and_layer_publications_are_shared_without_document_copy() -> None:
    hub = CanvasProjectionHub()
    primary = CanvasWidgetView()
    replica = CanvasWidgetView()
    hub.register_pane("primary", primary)
    hub.register_pane("view_b", replica, read_only=True)
    source = _source()
    hub.publish_source(source, source.context, source_revision=1, context_revision=1)

    primary.set_action_cv_candidate_overlay({"bbox": {"x": 3}})
    primary.set_temporal_cv_overlay({"regions": [{"track_id": "t1"}]})
    primary.set_agent_preview_overlay({"points": [(1, 2)]})
    primary.set_pixel_grid_enabled(False)
    stack = default_canvas_layer_stack().replace_state(
        CanvasLayerState(layer_id="features", visible=False, opacity=0.4)
    )
    hub.publish_layer_stack(stack)

    assert replica.action_cv_candidate_overlay == {"bbox": {"x": 3}}
    assert replica.temporal_cv_overlay == {"regions": [{"track_id": "t1"}]}
    assert replica.agent_preview_overlay == {"points": [(1, 2)]}
    assert replica.pixel_grid_enabled is False
    assert replica.canvas_layer_states["features"].visible is False
    assert replica.canvas_layer_states["features"].opacity == 0.4


def test_source_revision_change_clears_source_bound_overlays_in_every_pane() -> None:
    hub = CanvasProjectionHub()
    primary = CanvasWidgetView()
    replica = CanvasWidgetView()
    hub.register_pane("primary", primary)
    hub.register_pane("view_b", replica, read_only=True)
    first = _source()
    hub.publish_source(first, first.context, source_revision=1, context_revision=1)

    primary.set_cv_overlay(64, 48, None, None, None)
    primary.set_action_cv_candidate_overlay({"bbox": {"x": 3}})
    primary.set_temporal_cv_overlay({"regions": [{"track_id": "t1"}]})
    primary.set_component_evidence_overlay({"regions": [{"evidence_id": "e1"}]})
    primary.set_agent_preview_overlay({"points": [(1, 2)]})
    primary.set_active_segment_line(QPointF(1, 2), QPointF(3, 4))

    second = _source(width=80, height=60)
    hub.publish_source(second, second.context, source_revision=2, context_revision=2)

    for view in (primary, replica):
        assert view.cv_overlay_image is None
        assert view.action_cv_candidate_overlay == {}
        assert view.temporal_cv_overlay == {}
        assert view.component_evidence_overlay == {}
        assert view.agent_preview_overlay == {}
        assert view.active_segment_line is None


def test_unregistering_replica_keeps_current_document_projection() -> None:
    hub = CanvasProjectionHub()
    primary = CanvasWidgetView()
    replica = CanvasWidgetView()
    source = _source()
    element = object()
    hub.register_pane("primary", primary)
    hub.register_pane("view_b", replica, read_only=True)
    hub.publish_source(source, source.context, source_revision=1, context_revision=1)
    snapshot = _snapshot(render_revision=4, element=element)
    hub.publish(snapshot)

    removed = hub.unregister_pane("view_b")

    assert removed is replica
    assert hub.pane_ids() == ("primary",)
    assert hub.current_snapshot is snapshot
    assert hub.source_revision == 1
    assert primary.elements_to_draw["element"] is element


def test_ensure_current_reports_view_projection_rejection_and_keeps_dirty() -> None:
    class _RejectingView:
        projection_read_only = False
        pane_id = ""
        _projection_source_revision = -1
        _projection_context_revision = -1

        def set_projection_identity(self, _pane_id, *, read_only):
            self.pane_id = str(_pane_id)
            self.projection_read_only = read_only

        def set_projection_hub(self, _hub):
            pass

        def apply_source_projection(self, *_args, **_kwargs):
            return False

        def map_widget_to_canvas(self, point):
            return point

        def projection_state(self):
            return CanvasViewProjectionState(
                pane_id=self.pane_id,
                read_only=self.projection_read_only,
                source_revision=self._projection_source_revision,
                context_revision=self._projection_context_revision,
                render_revision=-1,
            )

    hub = CanvasProjectionHub()
    view = _RejectingView()
    hub.register_pane("primary", view)
    source = _source()

    assert hub.publish_source(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )

    assert hub.ensure_current("primary") is False
    assert hub._panes["primary"].dirty is True
    assert hub.pane_is_interaction_compatible("primary") is False


def test_controller_update_builds_snapshot_once_and_only_publishes(monkeypatch) -> None:
    snapshot = _snapshot(render_revision=9)
    calls = []

    def build(controller, *, render_revision):
        calls.append((controller, render_revision))
        return snapshot

    class _Hub:
        def __init__(self):
            self.snapshots = []

        def publish(self, value):
            self.snapshots.append(value)
            return True

    hub = _Hub()
    controller = SimpleNamespace(
        _render_revision=8,
        projection_hub=hub,
        view=SimpleNamespace(),
    )
    monkeypatch.setattr(canvas_rendering, "build_canvas_render_snapshot", build)

    canvas_rendering.update_view(controller)

    assert calls == [(controller, 9)]
    assert hub.snapshots == [snapshot]
    assert controller._render_revision == 9


def test_real_canvas_controller_projects_source_and_document_to_replica() -> None:
    class _Settings:
        def get_setting(self, key, default=None, expected_type=None):
            value = "general" if key == "selector.app_mode" else default
            return expected_type(value) if expected_type is not None else value

    main_window = SimpleNamespace(
        settings_manager=_Settings(),
        ui_manager=SimpleNamespace(auto_finalize_if_pending=lambda: None),
    )
    graph = GraphManager()
    element = ScreenElement(2, 3, 12, 13, id="1", uuid_val="element-1")
    graph.add_element(element)
    primary = CanvasWidgetView()
    controller = CanvasController(
        view=primary,
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=graph.elements,
        main_window_logic=main_window,
    )
    replica = CanvasWidgetView()
    controller.projection_hub.register_pane(
        "view_b",
        replica,
        read_only=True,
    )
    source = _source()

    controller.set_object_display_mode("all")
    controller.set_base_image(QPixmap.fromImage(source.image))

    snapshot = controller.projection_hub.current_snapshot
    assert snapshot is not None
    assert snapshot.source_revision == controller.source_revision == 1
    assert snapshot.context_revision == controller.context_revision
    assert primary.base_pixmap.size() == source.to_pixmap().size()
    assert replica.base_pixmap.size() == source.to_pixmap().size()
    assert primary.elements_to_draw["1"] is element
    assert replica.elements_to_draw["1"] is element
    assert primary.elements_to_draw is replica.elements_to_draw
    controller.set_selection_subject(SelectionSubject.element("1"))
    controller.set_selection_set(element_ids=["1"], reason="test")
    controller.last_roi_element_id = "1"

    # Source affinity is now an explicit Canvas display mode for every source.
    controller.set_object_display_mode("current_image")

    controller.data_manager.get_current_capture_context = lambda: {
        "source_image_ref": "capture:stale"
    }
    learning_image = QImage(40, 30, QImage.Format.Format_RGBA8888)
    learning_image.fill(QColor(80, 90, 100, 255))
    learning_context = CanvasImageContext.from_image_size(
        width=40,
        height=30,
        capture_context={
            "source_image_ref": "datasets/demo/media/sample-1.png",
            "source_image_sha256": "sha256:" + "1" * 64,
            "source_mode": "learning",
            "dataset_id": "dataset:demo",
            "sample_id": "sample:1",
        },
    )
    learning_source = CanvasImageSource.from_qimage(
        learning_image,
        context=learning_context,
        source_ref="datasets/demo/media/sample-1.png",
    )

    controller.set_image_source(learning_source)

    assert controller.image_source is learning_source
    assert controller.image_context is learning_context
    assert controller.image_context.source_image_ref == (
        "datasets/demo/media/sample-1.png"
    )
    assert controller.projection_hub.current_source is learning_source
    assert controller.projection_hub.current_source_context is learning_context
    assert primary.base_pixmap.size() == learning_source.to_pixmap().size()
    assert replica.base_pixmap.size() == learning_source.to_pixmap().size()
    assert controller.projection_hub.current_snapshot.elements == {}
    assert graph.elements["1"] is element
    assert controller.selection_subject == SelectionSubject.none()
    assert controller.selection_set == ()
    assert controller.last_roi_element_id is None

    element.properties["geometry_source_revision"] = "1" * 64
    controller.update_view()
    assert controller.projection_hub.current_snapshot.elements["1"] is element

    added = ScreenElement(20, 20, 30, 30, id="2", uuid_val="element-2")
    added.properties["geometry_source_revision"] = "sha256:" + "1" * 64
    graph.add_element(added)
    controller.update_view()

    assert primary.elements_to_draw["2"] is added
    assert replica.elements_to_draw["2"] is added
    assert controller.projection_hub.current_snapshot.render_revision == (
        controller._render_revision
    )
    assert {
        "visible_maps",
        "edge_collection",
        "edge_layout",
        "feature_status",
        "feature_semantics",
        "feature_derivation",
        "snapshot_build",
        "snapshot_publish",
        "frame_total",
        "pane_apply",
    }.issubset(controller.render_metrics.profile())
