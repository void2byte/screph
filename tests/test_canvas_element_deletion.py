"""Selected element deletion publishes through the Canvas render/history owner."""
import pytest

from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from test_selector_canvas_selection_area_multi_selection import _make_controller


@pytest.mark.parametrize("selection_area", [False, True])
def test_selected_deletion_updates_current_widget_and_round_trips_history(qtbot, monkeypatch, selection_area):
    canvas, view, element, feature = _make_controller()
    qtbot.addWidget(view)
    assert isinstance(view, CanvasWidgetView)
    canvas.main_window_logic.canvas_controller = canvas
    history = ProjectUndoService(project_generation=0, parent=canvas)
    canvas.main_window_logic.project_undo_service = history
    monkeypatch.setattr(canvas.data_manager, "trigger_auto_save", lambda: None)
    if selection_area:
        mark_as_selection_area(element)
    canvas.set_object_display_mode("all")
    canvas.set_selection_subject(SelectionSubject.element(element.id))
    canvas.update_view()
    original_geometry = element.geometry_v1
    assert element.id in view.elements_to_draw
    assert history.stack.count() == 0
    removed = []
    canvas.element_controller.element_removed.connect(removed.append)
    before = canvas._render_revision

    try:
        # The public selected-element path enters the actual mutation gateway;
        # the QWidget itself intentionally has no update_view compatibility API.
        canvas.element_controller.delete_selected_element()
        assert removed == [element.id]
        assert element.id not in canvas.graph_manager.elements
        assert element.id not in canvas.elements_cache
        assert element.id not in view.elements_to_draw
        assert canvas._render_revision > before
        assert canvas.features_map[feature.id] is feature
        assert history.stack.count() == history.stack.index() == 1

        assert history.undo().ok
        restored = canvas.elements_cache[element.id]
        assert restored.uuid_val == element.uuid_val and restored.geometry_v1 == original_geometry
        assert element.id in view.elements_to_draw
        assert canvas.selection_subject == SelectionSubject.element(element.id)
        assert history.stack.count() == 1 and history.stack.index() == 0

        assert history.redo().ok
        assert element.id not in canvas.graph_manager.elements
        assert element.id not in view.elements_to_draw
        assert history.stack.count() == history.stack.index() == 1
        assert canvas.features_map[feature.id] is feature
    finally:
        history.stack.clear()
