"""Right-click journeys through the real Canvas menu and its document adapter."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.domain.dataset_relations import dataset_model_properties
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject
from test_canvas_frame_picking import _mark_dataset
from test_selector_canvas_selection_area_multi_selection import (
    _add_element,
    _make_controller,
)


@pytest.fixture
def scene(qtbot, monkeypatch):
    canvas, view, frame, feature = _make_controller()
    qtbot.addWidget(view)
    canvas.main_window_logic.canvas_controller = canvas
    history = ProjectUndoService(project_generation=0)
    history.setParent(canvas)
    canvas.main_window_logic.project_undo_service = history
    monkeypatch.setattr(canvas.data_manager, "trigger_auto_save", lambda: None)
    canvas.set_dataset_object_display_mode("all")
    frame.name = "Button"
    feature.name = "Pattern"
    view.resize(480, 320)
    view.show()
    yield canvas, view, frame, feature, history
    for menu in tuple(getattr(view, "_active_context_menus", ())):
        menu.close()
    view.close()
    QApplication.processEvents()
    history.stack.clear()


def _open_menu(qtbot, canvas, point, subject):
    canvas.update_view()
    QApplication.processEvents()
    view = canvas.view
    qtbot.mouseClick(
        view,
        Qt.MouseButton.RightButton,
        pos=view.map_canvas_to_widget(QPointF(*point)).toPoint(),
    )
    assert canvas.selection_subject == subject
    menus = getattr(view, "_active_context_menus", [])
    assert len(menus) == 1
    menu = menus[0]
    assert menu.isVisible()
    return menu


@pytest.mark.parametrize("kind", ("ordinary", "area", "dataset", "feature"))
@pytest.mark.parametrize("edge_count", (0, 1, 2))
def test_right_click_opens_real_menu_with_relation_actions(scene, qtbot, kind, edge_count):
    canvas, view, frame, feature, _history = scene
    if kind == "dataset":
        _mark_dataset(frame)
    elif kind == "area":
        mark_as_selection_area(frame)
    feature_anchor = kind == "feature"
    subject = (
        SelectionSubject.feature(feature.id)
        if feature_anchor
        else SelectionSubject.element(frame.id)
    )
    anchor = EdgeEndpoint(subject.kind, subject.id)
    opposite = (
        EdgeEndpoint.element(frame.id)
        if feature_anchor
        else EdgeEndpoint.feature(feature.id)
    )
    if edge_count:
        assert canvas._relation_service().create_edge(
            anchor, opposite, edge_type=EdgeType.ASSOCIATION
        ) is not None
    if edge_count == 2:
        other = _add_element(canvas, "2", (100, 10, 130, 40))
        assert canvas._relation_service().create_edge(
            EdgeEndpoint.element(other.id), anchor, edge_type=EdgeType.ASSOCIATION
        ) is not None
    menu = _open_menu(
        qtbot, canvas, (62, 78) if feature_anchor else (12, 38), subject
    )
    actions = {action.text(): action for action in menu.actions()}
    assert actions["Выбрать"].isEnabled()
    assert actions["Создать связь..."].isEnabled()
    if edge_count:
        if edge_count == 1 and not feature_anchor:
            edge_labels = [text for text in actions if text.startswith("Удалить связь:")]
        else:
            submenu = actions["Удалить связи"].menu()
            edge_labels = [
                action.text()
                for action in submenu.actions()
                if " -> " in action.text()
            ]
        assert len(edge_labels) == edge_count
        assert any("Button" in text and "Pattern" in text for text in edge_labels)
    elif not feature_anchor:
        assert not actions["Связей нет"].isEnabled()
    menu.close()
    assert not view._active_context_menus


@pytest.mark.parametrize("remove_anchor", (False, True))
def test_menu_names_dataset_relation_without_requiring_its_canvas_frame(
    scene, qtbot, remove_anchor
):
    canvas, _view, frame, _feature, _history = scene
    sample = _mark_dataset(_add_element(canvas, "2", (100, 10, 130, 40)))
    source, target = EdgeEndpoint.element(frame.id), EdgeEndpoint.element(sample.id)
    edge = canvas._relation_service().create_edge(
        source,
        target,
        edge_type=EdgeType.DATASET_MODEL,
        properties=dataset_model_properties(source, target, canvas.elements_map),
    )
    assert edge is not None
    if remove_anchor:
        canvas.graph_manager.remove_element(sample.id)
    menu = _open_menu(qtbot, canvas, (12, 38), SelectionSubject.element(frame.id))
    action = next(
        action for action in menu.actions() if action.text().startswith("Удалить связь:")
    )
    assert "Датасет · будущая модель: buttons" in action.text()
    assert "[missing]" not in action.text()


def test_deleting_relation_from_menu_updates_reopened_menu_and_supports_undo(scene, qtbot):
    canvas, _view, frame, feature, history = scene
    edge = canvas._relation_service().create_edge(
        EdgeEndpoint.element(frame.id),
        EdgeEndpoint.feature(feature.id),
        edge_type=EdgeType.ASSOCIATION,
    )
    subject = SelectionSubject.element(frame.id)
    menu = _open_menu(qtbot, canvas, (12, 38), subject)
    action = next(
        action for action in menu.actions() if action.text().startswith("Удалить связь:")
    )
    qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
    assert edge.id not in canvas.edges_map
    assert history.stack.count() == 1
    menu = _open_menu(qtbot, canvas, (12, 38), subject)
    assert any(action.text() == "Связей нет" for action in menu.actions())
    menu.close()
    assert history.undo().ok
    assert edge.id in canvas.edges_map
    menu = _open_menu(qtbot, canvas, (12, 38), subject)
    assert any(action.text().startswith("Удалить связь:") for action in menu.actions())
