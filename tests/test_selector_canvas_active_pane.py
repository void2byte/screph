from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.application.canvas.workspace.active_view_binding import (CanvasActiveViewBinding)
from screen_selector.selector.application.canvas.interaction.router import (CanvasInteractionRouter)
from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import (
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)

_APP = QApplication.instance() or QApplication([])


class _Controller:
    def __init__(self, view, hub) -> None:
        self.primary_view = view
        self.view = view
        self.projection_hub = hub
        self.element_controller = SimpleNamespace(view=view, is_moving_element=False)
        self.edge_controller = SimpleNamespace(view=view, is_dragging_edge=False)
        self.feature_controller = SimpleNamespace(view=view, is_moving_feature=False)
        self.interaction_context = None
        self.external_routing = False
        self.calls: list[tuple[str, object]] = []
        self.finalize_calls: list[str] = []
        self.document_recipient = None

    def begin_document_gesture(self, recipient) -> None:
        self.document_recipient = recipient

    def end_document_gesture(self) -> None:
        self.document_recipient = None

    def set_external_interaction_routing(self, enabled: bool) -> None:
        self.external_routing = bool(enabled)

    def activate_interaction_view(self, context) -> bool:
        self.view = context.view
        self.interaction_context = context
        self.element_controller.view = context.view
        self.edge_controller.view = context.view
        self.feature_controller.view = context.view
        return True

    def finalize_interaction_for_view_switch(self, *, trigger: str) -> bool:
        self.finalize_calls.append(trigger)
        self.element_controller.is_moving_element = False
        return True

    def handle_mouse_press(self, event) -> None:
        self.calls.append(("press", event))

    def handle_mouse_move(self, event) -> None:
        self.calls.append(("move", event))

    def handle_mouse_release(self, event) -> None:
        self.calls.append(("release", event))

    def handle_mouse_wheel(self, event) -> None:
        self.calls.append(("wheel", event))

    def handle_mouse_double_click(self, event) -> None:
        self.calls.append(("double", event))


class _Transform:
    def __init__(self) -> None:
        self.canvas_view = None
        self.scroll_area = None
        self.pans = []

    def bind_view(self, view, scroll) -> None:
        self.canvas_view = view
        self.scroll_area = scroll

    def pan_by(self, delta) -> None:
        self.pans.append(delta)


def _pane(pane_id: str, *, read_only: bool = False) -> CanvasPaneWidget:
    view = CanvasWidgetView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    return CanvasPaneWidget(
        pane_id=pane_id,
        canvas_view=view,
        scroll_area=scroll,
        read_only=read_only,
        label=pane_id,
    )


def _system():
    primary = _pane("primary")
    workspace = CanvasWorkspaceWidget(primary_pane=primary)
    hub = CanvasProjectionHub()
    hub.publish_source(
        None,
        CanvasImageContext.empty(),
        source_revision=0,
        context_revision=0,
    )
    hub.register_pane("primary", primary.canvas_view, visibility_owner=primary)

    def factory(pane_id: str, label: str) -> CanvasPaneWidget:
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
    controller = _Controller(primary.canvas_view, hub)
    transform = _Transform()
    main_window = SimpleNamespace()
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
    return workspace, hub, controller, transform, main_window, binding, router


def _event(x: float = 10.0, y: float = 8.0):
    event = MagicMock()
    event.position.return_value = QPointF(x, y)
    event.button.return_value = Qt.MouseButton.LeftButton
    event.buttons.return_value = Qt.MouseButton.LeftButton
    event.modifiers.return_value = Qt.KeyboardModifier.NoModifier
    return event


def test_pointer_press_binds_one_controller_and_all_interaction_dependencies() -> None:
    workspace, _hub, controller, transform, main_window, binding, router = _system()
    secondary = workspace.pane("view_b")
    event = _event()

    secondary.canvas_view.mouse_press_signal.emit(event)
    secondary.canvas_view.mouse_release_signal.emit(event)

    assert router.active_pane_id == "view_b"
    assert router.gesture_owner_pane_id is None
    assert binding.context.view is secondary.canvas_view
    assert controller.view is secondary.canvas_view
    assert controller.primary_view is workspace.primary_pane().canvas_view
    assert controller.element_controller.view is secondary.canvas_view
    assert controller.edge_controller.view is secondary.canvas_view
    assert controller.feature_controller.view is secondary.canvas_view
    assert transform.canvas_view is secondary.canvas_view
    assert transform.scroll_area is secondary.scroll_area
    assert main_window.active_canvas_view is secondary.canvas_view
    assert [name for name, _event in controller.calls] == ["press", "release"]
    assert controller.external_routing is True


def test_active_view_dependents_are_registered_explicitly_and_bound_immediately() -> None:
    workspace, _hub, _controller, _transform, _main_window, binding, _router = _system()
    observed: list[tuple[str, object]] = []

    binder = lambda context: observed.append((context.pane_id, context.view))
    binding.register_dependent("inspection", binder)

    assert binding.dependent_names == ("inspection",)
    assert observed == [("primary", workspace.primary_pane().canvas_view)]

    assert binding.activate("view_b", reason="test")
    assert observed[-1] == ("view_b", workspace.pane("view_b").canvas_view)
    binding.register_dependent("inspection", binder)
    assert len(observed) == 2
    with pytest.raises(ValueError, match="already registered"):
        binding.register_dependent("inspection", lambda _context: None)
    assert binding.unregister_dependent("inspection")
    assert not binding.unregister_dependent("inspection")


def test_dependent_switch_failure_is_diagnostic_without_losing_interaction_owner() -> None:
    workspace, _hub, controller, _transform, _main_window, binding, _router = _system()
    failures = []
    binding.dependent_failed.connect(
        lambda name, pane_id, code: failures.append((name, pane_id, code))
    )

    def bind_inspection(context) -> None:
        if context.pane_id == "view_b":
            raise RuntimeError("inspection adapter failed")

    binding.register_dependent("inspection", bind_inspection)

    assert binding.activate("view_b", reason="test")
    assert binding.active_pane_id == "view_b"
    assert controller.view is workspace.pane("view_b").canvas_view
    assert failures == [("inspection", "view_b", "active_view_bind_failed")]


def test_interaction_session_is_the_only_activation_guard_owner() -> None:
    workspace, _hub, _controller, _transform, _mw, _binding, router = _system()

    assert workspace.activation_guard_owner is router.interaction_session
    with pytest.raises(RuntimeError, match="already has an owner"):
        workspace.set_activation_guard(lambda _pane: True)


def test_read_only_stale_and_unmapped_panes_cannot_become_edit_owner() -> None:
    workspace, _hub, controller, _transform, _mw, _binding, router = _system()
    secondary = workspace.pane("view_b")
    event = _event()

    secondary.canvas_view.projection_read_only = True
    secondary.canvas_view.mouse_press_signal.emit(event)
    assert router.active_pane_id == "primary"
    assert controller.calls == []

    secondary.canvas_view.projection_read_only = False
    secondary.canvas_view._projection_source_revision = -1
    secondary.canvas_view.mouse_press_signal.emit(event)
    assert router.active_pane_id == "primary"
    assert controller.calls == []

    secondary.canvas_view._projection_source_revision = 0
    original_mapper = secondary.canvas_view.map_widget_to_canvas
    secondary.canvas_view.map_widget_to_canvas = None
    secondary.canvas_view.mouse_press_signal.emit(event)
    assert router.active_pane_id == "primary"
    assert controller.calls == []
    secondary.canvas_view.map_widget_to_canvas = original_mapper


def test_active_pane_falls_back_to_primary_when_frame_becomes_stale() -> None:
    workspace, _hub, controller, _transform, _mw, binding, router = _system()
    secondary = workspace.pane("view_b")
    assert workspace.activate_pane("view_b").ok
    assert router.active_pane_id == "view_b"
    secondary.set_presentation_status(
        SimpleNamespace(
            stale=True,
            canvas_read_only=True,
            unmapped=False,
        )
    )

    assert binding.ensure_active_pane_compatible(
        reason="test_frame_became_stale"
    )

    assert workspace.active_pane() is workspace.primary_pane()
    assert router.active_pane_id == "primary"
    assert binding.context.view is workspace.primary_pane().canvas_view
    assert controller.view is workspace.primary_pane().canvas_view


def test_workspace_switch_finalizes_foreign_gesture_before_rebinding() -> None:
    workspace, _hub, controller, _transform, _mw, _binding, router = _system()
    primary = workspace.primary_pane()
    primary.canvas_view.mouse_press_signal.emit(_event())
    controller.element_controller.is_moving_element = True

    assert workspace.activate_pane("view_b").ok

    assert controller.finalize_calls == ["workspace_active_pane_changed"]
    assert router.active_pane_id == "view_b"
    assert router.gesture_owner_pane_id is None
    assert router.switch_state == "idle"


def test_focus_loss_cancels_owner_and_cross_pane_events_never_mix() -> None:
    workspace, _hub, controller, _transform, _mw, _binding, router = _system()
    primary = workspace.primary_pane()
    secondary = workspace.pane("view_b")
    press = _event()
    foreign = _event(20, 20)

    primary.canvas_view.mouse_press_signal.emit(press)
    secondary.canvas_view.mouse_move_signal.emit(foreign)
    secondary.canvas_view.mouse_release_signal.emit(foreign)
    assert [name for name, _event in controller.calls] == ["press"]

    primary.canvas_view.interaction_focus_lost.emit()
    assert controller.finalize_calls == ["canvas_focus_lost"]
    assert router.gesture_owner_pane_id is None


def test_only_active_pane_leave_clears_frame_hover() -> None:
    workspace, _hub, controller, _transform, _main_window, _binding, router = _system()
    controller.clear_pointer_hover = MagicMock()
    assert workspace.activate_pane("view_b").ok
    workspace.primary_pane().canvas_view.mouse_leave_signal.emit()
    controller.clear_pointer_hover.assert_not_called()
    workspace.pane("view_b").canvas_view.mouse_leave_signal.emit()
    controller.clear_pointer_hover.assert_called_once_with()


def test_hover_from_inactive_pane_is_mapped_without_changing_active_owner() -> None:
    workspace, _hub, controller, _transform, _mw, _binding, router = _system()
    secondary = workspace.pane("view_b")
    secondary.canvas_view.set_scale_factor(2.0)

    secondary.canvas_view.mouse_move_signal.emit(_event(20, 12))

    assert router.active_pane_id == "primary"
    name, mapped = controller.calls[-1]
    assert name == "move"
    assert mapped.position() == QPointF(10, 6)


def test_temporal_overlay_click_is_routed_from_the_owning_pane() -> None:
    workspace, _hub, _controller, _transform, _mw, _binding, router = _system()
    secondary = workspace.pane("view_b")
    clicks = []
    router.temporal_overlay_clicked.connect(
        lambda track_id, payload, pane_id: clicks.append(
            (track_id, payload, pane_id)
        )
    )

    secondary.canvas_view.temporal_overlay_clicked.emit(
        "track-7", {"kind": "accepted_markup"}
    )

    assert router.active_pane_id == "view_b"
    assert clicks == [("track-7", {"kind": "accepted_markup"}, "view_b")]
