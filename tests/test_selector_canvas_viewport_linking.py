from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMainWindow, QScrollArea

from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.application.canvas.workspace.viewport_link_controller import (CanvasViewportLinkController)
from screen_selector.selector.domain.canvas_viewport_link import (
    CanvasViewportState,
)
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import (
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager

_APP = QApplication.instance() or QApplication([])


def _pane(
    pane_id: str,
    label: str,
    *,
    read_only: bool,
) -> CanvasPaneWidget:
    view = CanvasWidgetView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    return CanvasPaneWidget(
        pane_id=pane_id,
        canvas_view=view,
        scroll_area=scroll,
        read_only=read_only,
        linked=True,
        label=label,
    )


def _linked_workspace():
    primary = _pane("primary", "View A", read_only=False)
    workspace = CanvasWorkspaceWidget(primary_pane=primary)
    hub = CanvasProjectionHub()
    hub.register_pane(
        "primary",
        primary.canvas_view,
        visibility_owner=primary,
    )

    def factory(pane_id: str, label: str) -> CanvasPaneWidget:
        pane = _pane(pane_id, label, read_only=True)
        hub.register_pane(
            pane_id,
            pane.canvas_view,
            visibility_owner=pane,
            read_only=True,
        )
        return pane

    workspace.set_pane_factory(factory)
    workspace.pane_removed.connect(hub.unregister_pane)
    workspace.set_split_vertical_layout()
    image = QImage(1000, 800, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 40, 60, 255))
    source = CanvasImageSource.from_qimage(image, source_ref="linked.png")
    hub.publish_source(
        source,
        source.context,
        source_revision=1,
        context_revision=1,
    )
    window = QMainWindow()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(900, 560)
    window.setCentralWidget(workspace)
    links = CanvasViewportLinkController(
        workspace=workspace,
        projection_hub=hub,
        parent=window,
    )
    window.show()
    _APP.processEvents()
    return window, workspace, hub, links


def _assert_centers_close(
    first: CanvasViewportState,
    second: CanvasViewportState,
    tolerance: float = 0.5,
) -> None:
    assert abs(first.center[0] - second.center[0]) <= tolerance
    assert abs(first.center[1] - second.center[1]) <= tolerance


def test_viewport_state_is_validated() -> None:
    state = CanvasViewportState(
        pane_id="primary",
        source_revision=1,
        scale=1.5,
        center=(100.0, 120.0),
        viewport_size=(400, 300),
        cursor_canvas_point=(5.0, 6.0),
        update_origin="primary",
        update_revision=2,
    )
    assert state.center == (100.0, 120.0)

    try:
        CanvasViewportState(
            pane_id="primary",
            source_revision=1,
            scale=0.0,
            center=(0.0, 0.0),
            viewport_size=(1, 1),
            update_origin="primary",
            update_revision=0,
        )
    except ValueError as exc:
        assert "scale" in str(exc)
    else:
        raise AssertionError("Invalid viewport scale was accepted")


def test_linked_panes_share_canvas_center_and_scale_without_scroll_copy() -> None:
    window, workspace, _hub, links = _linked_workspace()
    primary = workspace.primary_pane()
    replica = workspace.pane("view_b")
    workspace._content_widget.setSizes([300, 580])
    _APP.processEvents()

    state = CanvasViewportState(
        pane_id="primary",
        source_revision=1,
        scale=1.7,
        center=(420.0, 330.0),
        viewport_size=(
            primary.scroll_area.viewport().width(),
            primary.scroll_area.viewport().height(),
        ),
        update_origin="test",
        update_revision=1,
    )
    assert links.apply_state("primary", state)
    links.synchronize_from_active()
    _APP.processEvents()

    primary_state = links.state_for("primary")
    replica_state = links.state_for("view_b")
    _assert_centers_close(primary_state, replica_state)
    assert primary_state.scale == replica_state.scale == 1.7
    assert primary.scroll_area.horizontalScrollBar().value() != (
        replica.scroll_area.horizontalScrollBar().value()
    )

    window.close()


def test_primary_zoom_publishes_one_complete_linked_viewport_state() -> None:
    window, workspace, _hub, links = _linked_workspace()
    primary = workspace.primary_pane()
    propagated = []
    links.state_propagated.connect(propagated.append)

    ZoomManager().apply_zoom_with_anchor(
        primary.canvas_view,
        primary.scroll_area,
        2.0,
        QPointF(180.0, 140.0),
    )
    immediate_positions = tuple(
        (
            pane.scroll_area.horizontalScrollBar().value(),
            pane.scroll_area.verticalScrollBar().value(),
        )
        for pane in workspace.panes()
    )
    _APP.processEvents()

    assert len(propagated) == 1
    assert immediate_positions == tuple(
        (
            pane.scroll_area.horizontalScrollBar().value(),
            pane.scroll_area.verticalScrollBar().value(),
        )
        for pane in workspace.panes()
    )
    primary_state = links.state_for("primary")
    replica_state = links.state_for("view_b")
    assert primary_state.scale == replica_state.scale == 2.0
    _assert_centers_close(primary_state, replica_state)
    window.close()


def test_viewport_only_replica_zoom_and_pan_propagate_back_to_primary() -> None:
    window, workspace, _hub, links = _linked_workspace()
    primary = workspace.primary_pane()
    replica = workspace.pane("view_b")
    workspace.set_activation_guard(lambda pane: not pane.read_only)
    assert workspace.active_pane() is primary

    wheel = SimpleNamespace(
        position=lambda: QPointF(180.0, 140.0),
        angleDelta=lambda: QPoint(0, 120),
    )
    replica.canvas_view.mouse_wheel_signal.emit(wheel)
    _APP.processEvents()

    primary_after_zoom = links.state_for("primary")
    replica_after_zoom = links.state_for("view_b")
    assert workspace.active_pane() is primary
    # One wheel notch is one zoom level (CANVAS_ZOOM.wheel_factor), in both panes.
    assert primary_after_zoom.scale == replica_after_zoom.scale == CANVAS_ZOOM.wheel_scale(1.0, 120)
    _assert_centers_close(primary_after_zoom, replica_after_zoom)

    before_pan = replica_after_zoom.center
    replica.canvas_view.pan_delta_signal.emit(QPointF(-60.0, -35.0))
    _APP.processEvents()

    primary_after_pan = links.state_for("primary")
    replica_after_pan = links.state_for("view_b")
    assert workspace.active_pane() is primary
    _assert_centers_close(primary_after_pan, replica_after_pan)
    assert replica_after_pan.center != before_pan
    window.close()


def test_viewport_only_replica_cursor_propagates_and_clears_on_leave() -> None:
    window, workspace, _hub, _links = _linked_workspace()
    primary = workspace.primary_pane()
    replica = workspace.pane("view_b")
    workspace.set_activation_guard(lambda pane: not pane.read_only)

    pointer = SimpleNamespace(position=lambda: QPointF(123.5, 77.25))
    replica.canvas_view.viewport_pointer_moved.emit(pointer)
    _APP.processEvents()

    assert workspace.active_pane() is primary
    assert primary.canvas_view.linked_cursor_canvas_point() == QPointF(123.5, 77.25)

    replica.canvas_view.mouse_leave_signal.emit()
    _APP.processEvents()
    assert primary.canvas_view.linked_cursor_canvas_point() is None
    window.close()


def test_viewport_only_replica_zoom_is_clamped_to_supported_maximum() -> None:
    window, workspace, _hub, _links = _linked_workspace()
    replica = workspace.pane("view_b")
    replica.canvas_view.set_scale_factor(64.0)
    wheel = SimpleNamespace(
        position=lambda: QPointF(10.0, 10.0),
        angleDelta=lambda: QPoint(0, 120),
    )

    replica.canvas_view.mouse_wheel_signal.emit(wheel)
    _APP.processEvents()

    assert replica.canvas_view.scale_factor == 64.0
    assert workspace.primary_pane().canvas_view.scale_factor == 64.0
    window.close()


def test_primary_a_remains_synchronized_with_every_grid_pane() -> None:
    window, workspace, _hub, links = _linked_workspace()
    workspace.set_grid_2x2_layout()
    _APP.processEvents()

    for pane in workspace.panes():
        pixmap = pane.canvas_view.base_pixmap
        assert pixmap is not None
        assert (pixmap.width(), pixmap.height()) == (1000, 800)
    assert workspace.set_pane_linked("primary", False).ok
    assert workspace.primary_pane().linked is True
    workspace.primary_pane().canvas_view.set_scale_factor(1.6)
    _APP.processEvents()
    requested = CanvasViewportState(
        pane_id="primary",
        source_revision=1,
        scale=1.6,
        center=(500.0, 400.0),
        viewport_size=(400, 300),
        update_origin="test_primary_anchor",
        update_revision=1,
    )
    assert links.apply_state("primary", requested)
    assert links.synchronize_from("primary") is not None
    _APP.processEvents()

    primary_state = links.state_for("primary")
    assert primary_state.scale == 1.6
    for pane in workspace.panes()[1:]:
        state = links.state_for(pane.pane_id)
        assert state.scale == 1.6
        _assert_centers_close(primary_state, state)
    window.close()
    window.deleteLater()
    _APP.processEvents()


def test_link_propagation_has_recursion_guard_and_stabilizes() -> None:
    window, workspace, _hub, links = _linked_workspace()
    primary = workspace.primary_pane()
    primary.canvas_view.set_scale_factor(2.0)
    _APP.processEvents()
    before = links.propagation_count

    bar = primary.scroll_area.horizontalScrollBar()
    bar.setValue(bar.value() + 25)
    _APP.processEvents()
    after = links.propagation_count
    stable_values = tuple(
        (
            pane.scroll_area.horizontalScrollBar().value(),
            pane.scroll_area.verticalScrollBar().value(),
        )
        for pane in workspace.panes()
    )
    _APP.processEvents()

    assert 1 <= after - before <= 2
    assert links.propagation_count == after
    assert stable_values == tuple(
        (
            pane.scroll_area.horizontalScrollBar().value(),
            pane.scroll_area.verticalScrollBar().value(),
        )
        for pane in workspace.panes()
    )
    window.close()


def test_unlinked_pane_retains_independent_scale_and_center() -> None:
    window, workspace, _hub, links = _linked_workspace()
    replica = workspace.pane("view_b")
    workspace.set_pane_linked("view_b", False)
    replica.canvas_view.set_scale_factor(0.8)
    replica.scroll_area.horizontalScrollBar().setValue(40)
    replica.scroll_area.verticalScrollBar().setValue(30)
    _APP.processEvents()
    before = links.state_for("view_b")

    primary = workspace.primary_pane()
    primary.canvas_view.set_scale_factor(1.9)
    primary.scroll_area.horizontalScrollBar().setValue(220)
    primary.scroll_area.verticalScrollBar().setValue(180)
    _APP.processEvents()
    after = links.state_for("view_b")

    assert after.scale == before.scale == 0.8
    _assert_centers_close(before, after)
    window.close()


def test_splitter_resize_preserves_shared_canvas_center() -> None:
    window, workspace, _hub, links = _linked_workspace()
    state = CanvasViewportState(
        pane_id="primary",
        source_revision=1,
        scale=2.0,
        center=(500.0, 400.0),
        viewport_size=(400, 400),
        update_origin="test",
        update_revision=1,
    )
    links.apply_state("primary", state)
    links.synchronize_from_active()
    before = links.state_for("primary")

    workspace._content_widget.setSizes([240, 640])
    _APP.processEvents()
    after_primary = links.state_for("primary")
    after_replica = links.state_for("view_b")

    _assert_centers_close(before, after_primary)
    _assert_centers_close(after_primary, after_replica)
    window.close()


def test_fit_all_uses_each_viewport_size_and_stale_state_is_rejected() -> None:
    window, workspace, _hub, links = _linked_workspace()
    workspace._content_widget.setSizes([240, 640])
    _APP.processEvents()
    expected_scales = {
        pane.pane_id: min(
            max(1, pane.scroll_area.viewport().width()) / 1000,
            max(1, pane.scroll_area.viewport().height()) / 800,
        )
        for pane in workspace.panes()
    }

    links.fit_all()
    _APP.processEvents()
    primary_state = links.state_for("primary")
    replica_state = links.state_for("view_b")

    assert abs(primary_state.scale - expected_scales["primary"]) <= 1e-9
    assert abs(replica_state.scale - expected_scales["view_b"]) <= 1e-9
    for pane in workspace.panes():
        view = pane.canvas_view
        viewport = pane.scroll_area.viewport()
        assert view.sizeHint().width() <= viewport.width() + 1
        assert view.sizeHint().height() <= viewport.height() + 1

    stale = CanvasViewportState(
        pane_id="primary",
        source_revision=0,
        scale=1.0,
        center=(10.0, 10.0),
        viewport_size=(100, 100),
        update_origin="stale",
        update_revision=1,
    )
    assert links.apply_state("view_b", stale) is False
    window.close()


def test_cursor_canvas_point_is_projected_to_linked_peer() -> None:
    window, workspace, _hub, links = _linked_workspace()
    state = CanvasViewportState(
        pane_id="primary",
        source_revision=1,
        scale=1.0,
        center=(300.0, 250.0),
        viewport_size=(400, 300),
        cursor_canvas_point=(123.5, 77.25),
        update_origin="primary",
        update_revision=3,
    )

    assert links.apply_state("view_b", state)
    cursor = workspace.pane("view_b").canvas_view.linked_cursor_canvas_point()
    assert cursor == QPointF(123.5, 77.25)
    window.close()


def test_mapped_cursor_is_projected_only_inside_declared_valid_overlap() -> None:
    window, workspace, _hub, links = _linked_workspace()
    original = workspace.pane("primary").canvas_view
    stabilized = workspace.pane("view_b").canvas_view
    common = {
        "schema_version": "screph.canvas_linked_cursor_mapping.v1",
        "group_ref": "temporal:run-1:frame-4",
        "canonical_to_overlap_matrix": (
            (1.0, 0.0, 10.0),
            (0.0, 1.0, -4.0),
            (0.0, 0.0, 1.0),
        ),
        "valid_rect": {"x": 20.0, "y": 20.0, "width": 100.0, "height": 80.0},
    }
    original.presentation_frame = SimpleNamespace(
        provenance={
            "linked_cursor_mapping": {
                **common,
                "canonical_to_presentation_matrix": (
                    (1.0, 0.0, 0.0),
                    (0.0, 1.0, 0.0),
                    (0.0, 0.0, 1.0),
                ),
            }
        }
    )
    stabilized.presentation_frame = SimpleNamespace(
        provenance={
            "linked_cursor_mapping": {
                **common,
                "canonical_to_presentation_matrix": common[
                    "canonical_to_overlap_matrix"
                ],
            }
        }
    )

    inside = CanvasViewportState(
        pane_id="primary",
        source_revision=1,
        scale=1.0,
        center=(300.0, 250.0),
        viewport_size=(400, 300),
        cursor_canvas_point=(15.0, 30.0),
        update_origin="primary",
        update_revision=3,
    )
    assert links.apply_state("view_b", inside)
    assert stabilized._linked_cursor_canvas_point == QPointF(25.0, 26.0)

    outside = CanvasViewportState(
        pane_id="primary",
        source_revision=1,
        scale=1.0,
        center=(300.0, 250.0),
        viewport_size=(400, 300),
        cursor_canvas_point=(2.0, 2.0),
        update_origin="primary",
        update_revision=4,
    )
    assert links.apply_state("view_b", outside)
    assert stabilized._linked_cursor_canvas_point is None

    reverse = CanvasViewportState(
        pane_id="view_b",
        source_revision=1,
        scale=1.0,
        center=(300.0, 250.0),
        viewport_size=(400, 300),
        cursor_canvas_point=(25.0, 26.0),
        update_origin="view_b",
        update_revision=5,
    )
    assert links.apply_state("primary", reverse)
    assert original._linked_cursor_canvas_point == QPointF(15.0, 30.0)
    window.close()
