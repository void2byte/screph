"""A plain pointer move publishes a render projection only when hover changed."""

from types import SimpleNamespace

from PySide6.QtCore import QPointF, Qt

from screen_selector.selector.ui.canvas.interaction import events


class _Event:
    def __init__(self, x, y):
        self._point = QPointF(x, y)

    def modifiers(self):
        return Qt.KeyboardModifier.NoModifier

    def buttons(self):
        return Qt.MouseButton.NoButton

    def position(self):
        return self._point


def _controller(monkeypatch, hovered):
    """Only the tail of ``handle_mouse_move`` is real; its gesture branches are idle."""
    renderer = SimpleNamespace(hovered_edge_id=None, hovered_mid_edge_id=None)
    controller = SimpleNamespace(
        view=SimpleNamespace(map_widget_to_canvas=lambda point: point, edge_renderer=renderer),
        hover_element_id=None, hover_feature_id=None, _universal_resize_hover=None,
        _universal_creation_mode=None, _selection_translation=None,
        feature_controller=None, element_controller=None,
        edge_controller=SimpleNamespace(is_dragging_edge=False, temp_connection_possible=False),
        main_window_logic=SimpleNamespace(cv_panel=None, cv_panel_widget=None),
        updates=0,
    )
    controller.update_view = lambda: setattr(controller, "updates", controller.updates + 1)
    monkeypatch.setattr(events, "uses_resize_handles", lambda _controller: False)
    monkeypatch.setattr(events, "effective_mode", lambda _controller: events.InteractionMode.SELECT)
    monkeypatch.setattr(events, "_update_hover_cursor", lambda *_args: None)
    monkeypatch.setattr(events, "_update_selection_auto_pan", lambda *_args: None)
    monkeypatch.setattr(
        "screen_selector.selector.ui.canvas.interaction.frames.drag.promote_selection_drag",
        lambda *_args: False)
    monkeypatch.setattr(
        "screen_selector.selector.ui.canvas.interaction.frames.translation.update_selection_translation",
        lambda *_args: False)

    def element_hover(target, event):
        target.hover_element_id = hovered(event.position())

    def edge_hover(target, event):
        target.view.edge_renderer.hovered_edge_id = "edge" if event.position().x() >= 300 else None

    monkeypatch.setattr(events, "_update_element_hover", element_hover)
    monkeypatch.setattr(events, "_update_edge_hover", edge_hover)
    return controller


def test_pointer_move_inside_the_same_frame_does_not_rebuild_the_projection(monkeypatch):
    controller = _controller(
        monkeypatch, lambda point: "a" if point.x() < 100 else ("b" if point.x() < 200 else None))

    events.handle_mouse_move(controller, _Event(10, 10))
    assert controller.updates == 1  # entered frame "a"
    for x in (11, 12, 40, 99):
        events.handle_mouse_move(controller, _Event(x, 10))
    assert controller.updates == 1  # still the same frame

    events.handle_mouse_move(controller, _Event(150, 10))
    assert controller.updates == 2  # another frame
    events.handle_mouse_move(controller, _Event(250, 10))
    assert controller.updates == 3  # left every frame
    events.handle_mouse_move(controller, _Event(260, 10))
    assert controller.updates == 3  # empty area stays empty


def test_pointer_move_onto_a_relation_still_publishes(monkeypatch):
    controller = _controller(monkeypatch, lambda _point: None)

    events.handle_mouse_move(controller, _Event(250, 10))
    assert controller.updates == 0
    events.handle_mouse_move(controller, _Event(310, 10))
    assert controller.updates == 1  # a relation became hovered
    events.handle_mouse_move(controller, _Event(320, 10))
    assert controller.updates == 1
    events.handle_mouse_move(controller, _Event(250, 10))
    assert controller.updates == 2
