"""The frame hint is background-free and lives only while the pointer is over its Canvas."""

from PySide6.QtCore import Qt

from screen_selector.selector.domain.selection_subject import SelectionSubject
from test_canvas_interaction_gestures import use_tool
from test_canvas_select_drag import scene  # noqa: F401 - pytest fixture
from test_selector_canvas_selection_area_multi_selection import (
    _mouse_move,
    _mouse_press,
    _mouse_release,
)


def test_frame_hint_hides_when_pointer_leaves_and_returns_on_reentry(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    view.resize(900, 600)
    view.show()
    # The pointer HUD replaces a status-free frame hint by design; turn it off
    # to observe the frame hint itself.
    view.set_cursor_hints_enabled(False)
    hint = view.frame_action_hint

    # Select the frame, then rest the pointer on empty Canvas: the hint falls
    # back to the selection, which is the case that used to outlive the pointer.
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_release(_mouse_release(25, 25))
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    canvas.handle_mouse_move(_mouse_move(300, 300))
    canvas.update_view()
    assert canvas.hover_element_id is None
    assert not hint.isHidden()
    assert hint.text()
    assert not hint.autoFillBackground()
    assert hint.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    view.mouse_leave_signal.emit()
    assert hint.isHidden()
    # A later projection pass (selection, autosave, frame change) must not
    # bring the hint back while the pointer is outside the Canvas.
    canvas.update_view()
    assert hint.isHidden()

    canvas.handle_mouse_move(_mouse_move(300, 300))
    assert not hint.isHidden()


def test_frame_hint_size_covers_its_outlined_text(scene):
    canvas, view, frame, feature, history = scene
    view.resize(900, 600)
    view.show()
    hint = view.frame_action_hint
    hint.setText("Element · 20 × 23 px\nCV требует расчёта или проверки")
    hint.fit_to_text(440)
    metrics = hint.fontMetrics()
    assert hint.width() >= metrics.horizontalAdvance("CV требует расчёта или проверки")
    assert hint.height() >= 2 * metrics.height()
    assert not hint.grab().isNull()


def test_relation_hints_name_create_and_move_explicitly(scene):
    from screen_selector.selector.ui.canvas.interaction.gesture_hints import cursor_hint

    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    edges = canvas.edge_controller
    edges.relation_pending = True
    edges.repoint_request = None
    assert cursor_hint(canvas).text.startswith("Создать связь")
    edges.repoint_request = object()
    assert cursor_hint(canvas).text.startswith("Переместить конец связи")
    edges.relation_pending = False
    edges.repoint_request = None


def test_hovering_existing_relation_offers_select_and_edit(scene, monkeypatch):
    from screen_selector.selector.ui.canvas.interaction.gesture_hints import cursor_hint

    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    canvas.handle_mouse_move(_mouse_move(300, 300))
    assert cursor_hint(canvas) is None
    monkeypatch.setitem(canvas.edges_map, "edge-1", object())
    view.edge_renderer.hovered_edge_id = "edge-1"
    hint = cursor_hint(canvas)
    assert hint.action == "select" and "связь" in hint.text
    assert [item.icon for item in hint.alternatives] == ["relation"]
    assert "Изменить" in hint.alternatives[0].text
