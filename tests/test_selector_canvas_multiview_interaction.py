from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.application.canvas.workspace.active_view_binding import (CanvasActiveViewBinding)
from screen_selector.selector.application.canvas.interaction.router import (CanvasInteractionRouter)
from screen_selector.selector.application.canvas.interaction.document_interaction import (CanvasPointerPhase)
from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (CanvasPixelLayer, CanvasPixelSourceResolver)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.shell.main_window_events import handle_key_press
from screen_selector.selector.ui.canvas.workspace import (
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)

_APP = QApplication.instance() or QApplication([])


class _Settings:
    def get_setting(self, key, default=None, expected_type=None):
        value = "general" if key == "selector.app_mode" else default
        return expected_type(value) if expected_type is not None else value


class _Transform:
    def __init__(self) -> None:
        self.canvas_view = None
        self.scroll_area = None
        self.pans = []

    def bind_view(self, view, scroll) -> None:
        self.canvas_view = view
        self.scroll_area = scroll

    def pan_by(self, delta) -> None:
        self.pans.append(QPointF(delta))


def _pane(pane_id: str, view=None) -> CanvasPaneWidget:
    view = view or CanvasWidgetView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    return CanvasPaneWidget(
        pane_id=pane_id,
        canvas_view=view,
        scroll_area=scroll,
        read_only=False,
        label=pane_id,
    )


def _system():
    graph = GraphManager()
    primary = _pane("primary")
    main_window = SimpleNamespace(
        settings_manager=_Settings(),
        ui_manager=SimpleNamespace(auto_finalize_if_pending=lambda: None),
        scroll_area=primary.scroll_area,
        update_status_bar=lambda _message: None,
    )
    controller = CanvasController(
        view=primary.canvas_view,
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=graph.elements,
        main_window_logic=main_window,
    )
    # No image is loaded here, so the default "current image" scope shows
    # nothing. These fixtures exercise interaction, not the display scope.
    controller.set_object_display_mode("all")
    controller.canvas_pixel_source_resolver = CanvasPixelSourceResolver(
        source_provider=lambda: controller.image_source,
        revision_provider=lambda: (
            controller.source_revision,
            controller.context_revision,
        ),
    )
    main_window.canvas_pixel_source_resolver = controller.canvas_pixel_source_resolver
    workspace = CanvasWorkspaceWidget(primary_pane=primary)
    hub = controller.projection_hub
    hub.register_pane("primary", primary.canvas_view, visibility_owner=primary)

    def factory(pane_id: str, label: str):
        pane = _pane(pane_id)
        pane.title_label.setText(label)
        return pane

    workspace.set_pane_factory(factory)
    workspace.set_pane_lifecycle(
        attach=lambda pane: hub.register_pane(
            pane.pane_id,
            pane.canvas_view,
            visibility_owner=pane,
        ),
        detach=hub.unregister_pane,
    )
    workspace.set_split_vertical_layout()
    transform = _Transform()
    binding = CanvasActiveViewBinding(
        canvas_controller=controller,
        workspace=workspace,
        main_window=main_window,
        view_transform=transform,
        projection_hub=hub,
    )
    router = CanvasInteractionRouter(
        canvas_controller=controller,
        workspace=workspace,
        active_view_binding=binding,
        main_window=main_window,
        view_transform=transform,
    )
    return main_window, controller, workspace, transform, binding, router


def _event():
    event = MagicMock()
    event.position.return_value = QPointF(7, 9)
    return event


class _PointerEvent:
    def __init__(
        self, x: float, y: float, *, pressed: bool, button=Qt.MouseButton.LeftButton
    ) -> None:
        self._position = QPointF(x, y)
        self._pressed = bool(pressed)
        self._button = button

    def position(self) -> QPointF:
        return QPointF(self._position)

    def button(self):
        return self._button

    def buttons(self):
        return (
            self._button
            if self._pressed
            else Qt.MouseButton.NoButton
        )

    def modifiers(self):
        return Qt.KeyboardModifier.NoModifier


def _created_geometry(controller, *, feature: bool):
    if feature:
        return next(iter(controller.features_cache.values())).geometry.geometry_v1
    return next(iter(controller.elements_cache.values())).geometry_v1


@pytest.mark.parametrize(
    ("mode", "feature", "kind"),
    [
        (InteractionMode.CREATE, False, "rect"),
        (InteractionMode.CREATE_ELLIPSE, False, "ellipse"),
        (InteractionMode.CREATE_FEATURE_REGION, True, "rect"),
        (InteractionMode.CREATE_FEATURE_ELLIPSE, True, "ellipse"),
    ],
)
def test_drag_creation_uses_left_release_endpoint_in_reverse_direction(mode, feature, kind):
    mw, controller, workspace, _transform, _binding, router = _system()
    mw.canvas_controller = controller
    mw.mark_dirty = MagicMock()
    controller.mode = mode
    view = workspace.primary_pane().canvas_view
    child = controller.feature_controller if feature else controller.element_controller
    view.mouse_press_signal.emit(
        _PointerEvent(80, 80, pressed=True, button=Qt.MouseButton.MiddleButton)
    )
    assert child.region_draft is None
    view.mouse_press_signal.emit(_PointerEvent(80, 80, pressed=True))
    view.mouse_move_signal.emit(_PointerEvent(60, 60, pressed=True))
    view.mouse_release_signal.emit(
        _PointerEvent(40, 40, pressed=False, button=Qt.MouseButton.RightButton)
    )
    assert child.region_draft is not None
    assert not controller.elements_cache and not controller.features_cache

    view.mouse_release_signal.emit(_PointerEvent(20, 30, pressed=False))

    geometry = _created_geometry(controller, feature=feature)
    assert geometry.kind.value == kind
    assert geometry.bounds.as_tuple() == (20.0, 30.0, 80.0, 80.0)
    assert child.region_draft is None
    view.mouse_press_signal.emit(_PointerEvent(90, 90, pressed=True))
    assert handle_key_press(mw, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
    ))
    assert child.region_draft is None
    assert router.gesture_owner_pane_id is None


@pytest.mark.parametrize("feature", [False, True])
def test_freehand_lasso_ignores_stationary_samples_and_keeps_release_endpoint(feature):
    mw, controller, workspace, *_ = _system()
    mw.mark_dirty = MagicMock()
    controller.mode = (
        InteractionMode.CREATE_FEATURE_LASSO if feature else InteractionMode.CREATE_LASSO
    )
    view = workspace.primary_pane().canvas_view
    view.mouse_press_signal.emit(_PointerEvent(20, 20, pressed=True))
    for x, y in [(20, 20), (70, 20), (70, 20), (70, 70), (70, 70)]:
        view.mouse_move_signal.emit(_PointerEvent(x, y, pressed=True))
    view.mouse_release_signal.emit(_PointerEvent(20, 70, pressed=False))

    geometry = _created_geometry(controller, feature=feature)
    assert geometry.points == ((20.0, 20.0), (70.0, 20.0), (70.0, 70.0), (20.0, 70.0))


@pytest.mark.parametrize("feature", [False, True])
def test_polygon_closes_at_the_clicked_position_and_requires_three_vertices(feature):
    mw, controller, workspace, *_ = _system()
    mw.mark_dirty = MagicMock()
    controller.mode = (
        InteractionMode.CREATE_FEATURE_POLYGON if feature else InteractionMode.CREATE_POLYGON
    )
    view = workspace.primary_pane().canvas_view
    child = controller.feature_controller if feature else controller.element_controller
    for x, y in [(20, 20), (80, 20)]:
        view.mouse_press_signal.emit(_PointerEvent(x, y, pressed=True))
    view.mouse_move_signal.emit(_PointerEvent(21, 21, pressed=False))
    assert not child.region_draft.close_requested
    view.mouse_press_signal.emit(_PointerEvent(80, 80, pressed=True))
    view.mouse_move_signal.emit(_PointerEvent(21, 21, pressed=False))
    assert child.region_draft.close_requested
    # The next click can arrive without a move event for its new position.
    for _ in range(2):
        view.mouse_press_signal.emit(_PointerEvent(20, 80, pressed=True))
    assert len(child.region_draft.points) == 4
    view.mouse_move_signal.emit(_PointerEvent(100, 100, pressed=False))
    view.mouse_press_signal.emit(_PointerEvent(20, 20, pressed=True))

    assert child.region_draft is None
    assert _created_geometry(controller, feature=feature).points == (
        (20.0, 20.0), (80.0, 20.0), (80.0, 80.0), (20.0, 80.0)
    )


@pytest.mark.parametrize("feature", [False, True])
def test_polygon_keyboard_repairs_invalid_draft_and_cancels_without_deleting_objects(feature):
    from screen_selector.selector.actions import MainWindowActionHandler

    mw, controller, workspace, _transform, _binding, router = _system()
    mw.canvas_controller = controller
    mw.mark_dirty = MagicMock()
    controller.mode = (
        InteractionMode.CREATE_FEATURE_POLYGON if feature else InteractionMode.CREATE_POLYGON
    )
    child = controller.feature_controller if feature else controller.element_controller
    view = workspace.primary_pane().canvas_view
    existing = ScreenElement(100, 100, 130, 130, id="1", uuid_val="existing")
    controller.graph_manager.add_element(existing)
    controller.set_selection_subject(SelectionSubject.element(existing.id))

    def key(value):
        assert handle_key_press(mw, QKeyEvent(
            QEvent.Type.KeyPress, value, Qt.KeyboardModifier.NoModifier
        ))

    for x, y in [(20, 20), (80, 80), (20, 80), (80, 20)]:
        view.mouse_press_signal.emit(_PointerEvent(x, y, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(x, y, pressed=False))
    draft = child.region_draft
    assert not controller.apply_region_draft()
    assert child.region_draft is draft
    assert router.gesture_kind == "region_draft"
    key(Qt.Key.Key_Backspace)
    assert child.region_draft.points == draft.points[:-1]
    key(Qt.Key.Key_Return)
    assert child.region_draft is None
    assert router.gesture_owner_pane_id is None
    assert len(controller.elements_cache) + len(controller.features_cache) == 2
    assert controller.elements_cache[existing.id] is existing

    view.mouse_press_signal.emit(_PointerEvent(20, 20, pressed=True))
    key(Qt.Key.Key_Return)
    assert child.region_draft is not None  # Too few vertices remain editable.
    MainWindowActionHandler.handle_delete_selected_element(SimpleNamespace(main_window_ref=mw))
    assert child.region_draft is None
    view.mouse_press_signal.emit(_PointerEvent(20, 20, pressed=True))
    key(Qt.Key.Key_Escape)
    assert child.region_draft is None
    assert len(controller.elements_cache) + len(controller.features_cache) == 2
    assert router.gesture_owner_pane_id is None

    view.mouse_press_signal.emit(_PointerEvent(20, 20, pressed=True))
    finished = MagicMock()
    child.interaction_gesture_finished.connect(finished)
    controller._context_revision += 1
    assert not controller.apply_region_draft()
    assert child.region_draft is None
    assert router.gesture_owner_pane_id is None
    finished.assert_called_once_with("region_draft")


class _DocumentTool:
    def __init__(self, *, accepts: bool = True) -> None:
        self.accepts = accepts
        self.events = []
        self.cancel_reasons: list[str] = []

    def try_begin_canvas_pointer(self, _event) -> bool:
        return self.accepts

    def handle_canvas_pointer_event(self, event) -> None:
        self.events.append(event)

    def cancel_canvas_interaction(self, reason: str) -> bool:
        self.cancel_reasons.append(str(reason))
        return True


def test_router_replaces_legacy_direct_connection_without_duplicate_command() -> None:
    _mw, controller, workspace, _transform, _binding, _router = _system()
    controller.handle_mouse_press = MagicMock()
    event = _event()

    workspace.primary_pane().canvas_view.mouse_press_signal.emit(event)

    controller.handle_mouse_press.assert_called_once_with(event)


def test_document_tool_receives_canonical_events_on_the_same_canvas() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    secondary = workspace.pane("view_b")
    secondary.canvas_view.set_scale_factor(2.0)
    tool = _DocumentTool()
    controller.handle_mouse_press = MagicMock()
    controller.set_document_tool_handler(tool)
    native = _PointerEvent(18, 14, pressed=True)

    secondary.canvas_view.mouse_press_signal.emit(native)
    secondary.canvas_view.mouse_move_signal.emit(native)
    secondary.canvas_view.mouse_release_signal.emit(
        _PointerEvent(18, 14, pressed=False)
    )

    assert [event.phase for event in tool.events] == [
        CanvasPointerPhase.PRESS,
        CanvasPointerPhase.MOVE,
        CanvasPointerPhase.RELEASE,
    ]
    assert all(event.pane_id == "view_b" for event in tool.events)
    assert all(event.canvas_position == (9.0, 7.0) for event in tool.events)
    assert router.gesture_owner_pane_id is None
    controller.handle_mouse_press.assert_not_called()


def test_rejected_document_tool_falls_through_to_selector() -> None:
    _mw, controller, workspace, _transform, _binding, _router = _system()
    tool = _DocumentTool(accepts=False)
    controller.set_document_tool_handler(tool)
    controller.handle_mouse_press = MagicMock()

    event = _PointerEvent(5, 6, pressed=True)
    workspace.primary_pane().canvas_view.mouse_press_signal.emit(event)

    controller.handle_mouse_press.assert_called_once_with(event)
    assert tool.events == []


def test_document_tool_recipient_is_frozen_until_release() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    tool = _DocumentTool()
    controller.set_document_tool_handler(tool)
    view = workspace.primary_pane().canvas_view

    view.mouse_press_signal.emit(_PointerEvent(5, 6, pressed=True))
    tool.accepts = False
    view.mouse_move_signal.emit(_PointerEvent(8, 9, pressed=True))
    view.mouse_release_signal.emit(_PointerEvent(8, 9, pressed=False))

    assert [event.phase for event in tool.events] == [
        CanvasPointerPhase.PRESS,
        CanvasPointerPhase.MOVE,
        CanvasPointerPhase.RELEASE,
    ]
    assert router.gesture_owner_pane_id is None


def test_switching_document_tool_cancels_the_active_recipient() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    tool = _DocumentTool()
    other = _DocumentTool()
    controller.set_document_tool_handler(tool)
    workspace.primary_pane().canvas_view.mouse_press_signal.emit(
        _PointerEvent(5, 6, pressed=True)
    )

    controller.set_document_tool_handler(other)

    assert tool.cancel_reasons == ["document_tool_changed"]
    assert controller.document_tool_handler is other
    assert router.gesture_owner_pane_id is None


def test_mode_switch_clears_polygon_vertex_and_shared_segment_overlay() -> None:
    _mw, controller, workspace, _transform, _binding, _router = _system()
    primary = workspace.primary_pane().canvas_view
    secondary = workspace.pane("view_b").canvas_view
    controller.element_controller.active_vertex_index = 2
    primary.set_active_segment_line(QPointF(1, 2), QPointF(8, 9))
    assert secondary.active_segment_line is not None

    controller.set_mode("MOVE")

    assert controller.element_controller.active_vertex_index is None
    assert primary.active_segment_line is None
    assert secondary.active_segment_line is None


def test_geometry_confirmation_focus_does_not_cancel_its_own_gesture() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    controller.finalize_interaction_for_view_switch = MagicMock(return_value=True)
    workspace.primary_pane().canvas_view.mouse_press_signal.emit(_PointerEvent(7, 9, pressed=True))
    controller._finalizing_geometry_edit = True
    router._on_focus_lost("primary")
    assert router.gesture_owner_pane_id == "primary"
    controller.finalize_interaction_for_view_switch.assert_not_called()
    controller._finalizing_geometry_edit = False
    router._on_focus_lost("primary")
    controller.finalize_interaction_for_view_switch.assert_called_once()
    assert router.gesture_owner_pane_id is None


def test_failed_finalize_blocks_pane_switch_and_preserves_gesture_owner() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    controller.handle_mouse_press = MagicMock()
    controller.finalize_interaction_for_view_switch = MagicMock(return_value=False)
    workspace.primary_pane().canvas_view.mouse_press_signal.emit(_event())

    result = workspace.activate_pane("view_b")
    assert not result.ok
    assert result.primary_issue.code == "canvas_workspace_activation_rejected"

    assert router.active_pane_id == "primary"
    assert router.gesture_owner_pane_id == "primary"
    assert router.switch_state == "blocked"
    controller.finalize_interaction_for_view_switch.assert_called_once()


def test_finalizer_exception_blocks_switch_without_sticking_in_finalizing() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    controller.handle_mouse_press = MagicMock()
    controller.finalize_interaction_for_view_switch = MagicMock(
        side_effect=RuntimeError("finalizer failed")
    )
    workspace.primary_pane().canvas_view.mouse_press_signal.emit(_event())

    result = workspace.activate_pane("view_b")
    assert not result.ok
    assert result.primary_issue.code == "canvas_workspace_activation_rejected"

    assert router.active_pane_id == "primary"
    assert router.gesture_owner_pane_id == "primary"
    assert router.switch_state == "blocked"


def test_pointer_handler_exception_releases_nonpersistent_lease() -> None:
    _mw, controller, _workspace, _transform, _binding, router = _system()
    controller.handle_mouse_press = MagicMock(
        side_effect=RuntimeError("pointer handler failed")
    )

    with pytest.raises(RuntimeError, match="pointer handler failed"):
        router._route_press("primary", _event())

    assert router.gesture_owner_pane_id is None
    assert router.switch_state == "idle"


def test_missing_profile_consumer_does_not_leave_ghost_lease() -> None:
    _mw, _controller, _workspace, _transform, _binding, router = _system()

    router._route_profile_started("primary", QPointF(2, 3))

    assert router.gesture_owner_pane_id is None
    assert router.switch_state == "idle"


def test_profile_finish_exception_still_releases_lease() -> None:
    main_window, _controller, _workspace, _transform, _binding, router = _system()
    main_window.image_analysis_controller = SimpleNamespace(
        handle_profile_line_started=lambda _position: None,
        handle_profile_line_finished=lambda _position: (_ for _ in ()).throw(
            RuntimeError("profile finish failed")
        ),
    )
    router._route_profile_started("primary", QPointF(2, 3))
    assert router.gesture_kind == "profile"

    with pytest.raises(RuntimeError, match="profile finish failed"):
        router._route_profile_finished("primary", QPointF(4, 5))

    assert router.gesture_owner_pane_id is None
    assert router.switch_state == "idle"


def test_wheel_pan_and_navigation_follow_active_pane_not_primary_alias() -> None:
    main_window, controller, workspace, transform, _binding, _router = _system()
    secondary = workspace.pane("view_b")
    wheel = _event()
    controller.handle_mouse_wheel = MagicMock()

    secondary.canvas_view.mouse_wheel_signal.emit(wheel)
    secondary.canvas_view.pan_delta_signal.emit(QPointF(4, -3))

    assert main_window.active_canvas_view is secondary.canvas_view
    assert main_window.active_scroll_area is secondary.scroll_area
    assert transform.canvas_view is secondary.canvas_view
    assert transform.scroll_area is secondary.scroll_area
    assert transform.pans == [QPointF(4, -3)]
    controller.handle_mouse_wheel.assert_called_once_with(wheel)
    assert controller.canvas_view is workspace.primary_pane().canvas_view

    controller.selection_navigation.navigate_to_element = MagicMock(return_value=False)
    controller._navigate_selection_locator_into_view("element-1")
    assert (
        controller.selection_navigation.navigate_to_element.call_args.kwargs[
            "scroll_area"
        ]
        is secondary.scroll_area
    )


def test_interaction_revision_changes_only_when_active_pane_changes() -> None:
    _mw, _controller, workspace, _transform, binding, router = _system()
    initial = router.interaction_revision

    assert binding.activate("primary", reason="same_pane")
    assert router.interaction_revision == initial
    assert binding.activate("view_b", reason="test")
    assert router.interaction_revision == initial + 1
    assert workspace.active_pane().pane_id == "view_b"


def test_active_pane_cannot_close_when_its_gesture_cannot_finalize() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    secondary = workspace.pane("view_b")
    controller.handle_mouse_press = MagicMock()
    secondary.canvas_view.mouse_press_signal.emit(_event())
    controller.finalize_interaction_for_view_switch = MagicMock(return_value=False)

    result = workspace.close_pane("view_b")
    assert not result.ok
    assert result.primary_issue.code == "canvas_workspace_pane_close_rejected"
    assert workspace.pane("view_b") is secondary
    assert router.active_pane_id == "view_b"
    assert router.gesture_owner_pane_id == "view_b"


def test_move_from_secondary_updates_one_canonical_object_in_every_projection() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    element = ScreenElement(2, 3, 12, 13, id="1", uuid_val="element-1")
    controller.graph_manager.add_element(element)
    controller.mode = InteractionMode.MOVE
    controller.update_view()
    primary = workspace.primary_pane().canvas_view
    secondary = workspace.pane("view_b").canvas_view

    secondary.mouse_press_signal.emit(_PointerEvent(5, 6, pressed=True))
    secondary.mouse_move_signal.emit(_PointerEvent(15, 16, pressed=True))
    secondary.mouse_release_signal.emit(_PointerEvent(15, 16, pressed=False))

    assert (element.x1, element.y1, element.x2, element.y2) == (12, 13, 22, 23)
    assert primary.elements_to_draw["1"] is element
    assert secondary.elements_to_draw["1"] is element
    assert element.geometry_revision == 1
    assert controller._geometry_edit_manager.session is None
    assert router.gesture_owner_pane_id is None


def test_polygon_uses_typed_lease_and_preserves_points_between_clicks() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    controller.mode = InteractionMode.CREATE_POLYGON
    primary = workspace.primary_pane().canvas_view

    primary.mouse_press_signal.emit(_PointerEvent(5, 6, pressed=True))
    primary.mouse_release_signal.emit(_PointerEvent(5, 6, pressed=False))

    assert router.gesture_owner_pane_id == "primary"
    assert router.gesture_kind == "region_draft"
    assert controller.element_controller.is_creating_polygon is True
    assert len(controller.element_controller.region_draft.points) == 1

    primary.mouse_press_signal.emit(_PointerEvent(15, 16, pressed=True))
    primary.mouse_release_signal.emit(_PointerEvent(15, 16, pressed=False))

    assert router.gesture_kind == "region_draft"
    assert len(controller.element_controller.region_draft.points) == 2

    assert workspace.activate_pane("view_b").ok
    assert router.gesture_owner_pane_id is None
    assert controller.element_controller.is_creating_polygon is False
    assert controller.element_controller.region_draft is None


def test_magnetic_lasso_keeps_typed_lease_and_rejects_stale_pixels() -> None:
    _mw, controller, workspace, _transform, _binding, router = _system()
    image = QImage(40, 30, QImage.Format.Format_RGBA8888)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.fillRect(10, 0, 30, 30, QColor("black"))
    painter.end()
    controller.set_base_image(QPixmap.fromImage(image))
    controller.mode = InteractionMode.CREATE_MAGNETIC_LASSO
    primary = workspace.primary_pane().canvas_view

    primary.mouse_press_signal.emit(_PointerEvent(5, 6, pressed=True))
    primary.mouse_release_signal.emit(_PointerEvent(5, 6, pressed=False))

    session = controller.element_controller.magnetic_lasso_session
    assert router.gesture_owner_pane_id == "primary"
    assert router.gesture_kind == "magnetic_lasso"
    assert session is not None
    assert session.input_token.layer is CanvasPixelLayer.MATERIAL

    changed = QImage(40, 30, QImage.Format.Format_RGBA8888)
    changed.fill(QColor("black"))
    controller.set_base_image(QPixmap.fromImage(changed))
    primary.mouse_press_signal.emit(_PointerEvent(15, 16, pressed=True))

    assert controller.element_controller.magnetic_lasso_session is None
    assert controller.element_controller.is_creating_lasso is False
    assert router.gesture_owner_pane_id is None


@pytest.mark.parametrize(
    ("mode", "child_name"),
    [
        (InteractionMode.CREATE_MAGNETIC_LASSO, "element_controller"),
        (InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO, "feature_controller"),
    ],
)
def test_magnetic_lasso_width_keys_preserve_draft_and_failed_preview_blocks_apply(
    mode, child_name
):
    _mw, controller, workspace, _transform, _binding, router = _system()
    _mw.mark_dirty = MagicMock()
    _mw.update_status_bar = MagicMock()
    image = QImage(180, 140, QImage.Format.Format_RGBA8888)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillRect(30, 20, 110, 100, QColor("white"))
    painter.end()
    controller.set_base_image(QPixmap.fromImage(image))
    controller.mode = mode
    view = workspace.primary_pane().canvas_view
    child = getattr(controller, child_name)

    view.mouse_press_signal.emit(_PointerEvent(29, 30, pressed=True))
    view.mouse_release_signal.emit(_PointerEvent(29, 30, pressed=False))
    view.mouse_press_signal.emit(_PointerEvent(29, 90, pressed=True))
    view.mouse_release_signal.emit(_PointerEvent(29, 90, pressed=False))
    session = child.magnetic_lasso_session
    draft = child.region_draft
    anchors = list(session.anchor_points)
    configured_options = controller.magnetic_lasso_options()

    key = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_BracketRight,
        Qt.KeyboardModifier.NoModifier,
    )
    assert controller.handle_magnetic_lasso_key_event(key)
    assert child.magnetic_lasso_session is session
    assert session.anchor_points == anchors
    assert session.detection_radius == configured_options.width + 1
    assert child.region_draft.draft_id == draft.draft_id
    assert child.region_draft.context.owner == draft.context.owner
    assert child.region_draft.context.options["width"] == session.detection_radius
    assert controller.magnetic_lasso_options() == configured_options
    assert router.gesture_kind == "magnetic_lasso"

    view.mouse_move_signal.emit(_PointerEvent(0, 139, pressed=False))
    assert session.last_unavailable is not None
    assert not controller.apply_region_draft()
    unavailable_status = _mw.update_status_bar.call_args
    assert child.magnetic_lasso_session is session
    assert child.region_draft is not None
    assert controller.graph_manager.elements == {}
    assert controller.features_cache == {}

    for x, y in [
        (40, 119), (130, 119), (139, 100), (139, 30), (130, 19), (40, 19), (29, 30)
    ]:
        view.mouse_press_signal.emit(_PointerEvent(x, y, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(x, y, pressed=False))
    assert session.last_unavailable is None
    assert _mw.update_status_bar.call_args != unavailable_status
    assert session.close_requested
    closed_points = child.region_draft.points
    view.mouse_move_signal.emit(_PointerEvent(0, 139, pressed=False))
    assert child.region_draft.points == closed_points
    assert controller.apply_region_draft()
    assert child.magnetic_lasso_session is None
    created = list(controller.graph_manager.elements.values()) + list(
        controller.features_cache.values()
    )
    assert len(created) == 1
    geometry = (
        created[0].geometry_v1
        if mode == InteractionMode.CREATE_MAGNETIC_LASSO
        else created[0].geometry.geometry_v1
    )
    assert geometry.kind.value == "polygon"
    assert router.gesture_owner_pane_id is None
