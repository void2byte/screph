from copy import deepcopy
from types import SimpleNamespace

import pytest

from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.ui.info_panel.controllers.inspector_actions.selection import (
    on_element_visibility_toggled_from_tree,
)
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import InfoPanelController
from screen_selector.selector.ui.shell.main_window_setup import bind_canvas_object_state_projection
from PySide6.QtWidgets import QMainWindow
from tests.test_selector_canvas_selection_area_multi_selection import _make_controller, _add_element


def _branch(qtbot):
    canvas, view, root, feature = _make_controller()
    qtbot.addWidget(view)
    child = _add_element(canvas, "child", (20, 20, 40, 40))
    child.parent_id = root.id
    other = _add_element(canvas, "other", (50, 50, 60, 60))
    feature.owner_element_id = child.id
    hidden_feature = deepcopy(feature)
    hidden_feature.id = "initially-hidden"
    hidden_feature.owner_element_id = root.id
    unrelated = deepcopy(feature)
    unrelated.id = "unrelated"
    unrelated.owner_element_id = other.id
    canvas.features_cache.update({hidden_feature.id: hidden_feature, unrelated.id: unrelated})
    canvas.hidden_element_ids = {child.id}
    canvas.hidden_feature_ids = {hidden_feature.id}
    history = ProjectUndoService(project_generation=canvas._project_generation)
    canvas.main_window_logic.project_undo_service = history
    return canvas, root, child, feature, hidden_feature, unrelated, history


def test_graph_branch_visibility_is_one_undo_and_restores_individual_hidden_flags(qtbot, monkeypatch):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    canvas, root, child, feature, hidden_feature, unrelated, history = _branch(qtbot)
    graph = ElementGraphWidget()
    qtbot.addWidget(graph)
    graph.update_graph(canvas.elements_cache, root.id, features_data=canvas.features_cache)
    inspector = SimpleNamespace(main_window=SimpleNamespace(canvas_controller=canvas), refresh_element_tree=lambda: None)
    graph.element_visibility_toggled.connect(lambda *args: on_element_visibility_toggled_from_tree(inspector, *args))
    graph.element_visibility_toggled.emit(root.id, False)
    assert canvas.hidden_element_ids == {root.id, child.id}
    assert canvas.hidden_feature_ids == {feature.id, hidden_feature.id}
    assert unrelated.id not in canvas.hidden_feature_ids
    assert history.stack.count() == 1
    assert history.undo().ok
    assert canvas.hidden_element_ids == {child.id}
    assert canvas.hidden_feature_ids == {hidden_feature.id}
    assert history.redo().ok
    assert canvas.hidden_feature_ids == {feature.id, hidden_feature.id}
    graph.element_visibility_toggled.emit(root.id, True)
    assert not canvas.hidden_element_ids and not canvas.hidden_feature_ids
    assert history.stack.count() == 2
    assert history.undo().ok
    assert canvas.hidden_element_ids == {root.id, child.id}
    assert canvas.hidden_feature_ids == {feature.id, hidden_feature.id}


def test_failed_feature_visibility_rolls_back_branch_and_history(qtbot, monkeypatch):
    canvas, root, child, feature, hidden_feature, unrelated, history = _branch(qtbot)
    def fail(*_args):
        raise RuntimeError("feature owner failed")
    monkeypatch.setattr(canvas, "set_feature_visibility", fail)
    with pytest.raises(RuntimeError, match="feature owner failed"):
        canvas.set_element_branch_visibility([root.id], False)
    assert canvas.hidden_element_ids == {child.id}
    assert canvas.hidden_feature_ids == {hidden_feature.id}
    assert history.stack.count() == 0


def test_owner_visibility_and_undo_refresh_tree_and_graph_once(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    canvas, root, child, feature, hidden_feature, unrelated, history = _branch(qtbot)
    initial_elements = set(canvas.hidden_element_ids)
    initial_features = set(canvas.hidden_feature_ids)
    refreshes = []
    original_refresh = InfoPanelController.refresh_element_tree
    def refresh(controller, *args, **kwargs):
        refreshes.append((set(canvas.hidden_element_ids), set(canvas.hidden_feature_ids)))
        return original_refresh(controller, *args, **kwargs)
    monkeypatch.setattr(InfoPanelController, "refresh_element_tree", refresh)
    window = QMainWindow()
    qtbot.addWidget(window)
    window.canvas_controller = canvas
    window.settings_manager = canvas.main_window_logic.settings_manager
    window.info_panel_controller = InfoPanelController(window, canvas.graph_manager)
    inspector = window.info_panel_controller
    bind_canvas_object_state_projection(window)
    window.setCentralWidget(inspector.view)
    inspector.view.show_elements_tab()
    inspector.view.element_tree_tabs.setCurrentWidget(inspector.view.graph_block)
    window.show()
    graph = inspector.view.element_graph
    tree = inspector.view.element_tree

    def assert_projection(expected_elements, expected_features):
        def graph_matches():
            if graph.graph_view._graph is None:
                return False
            nodes = {node.node_id: node for node in graph.graph_view._graph.nodes}
            return all((nodes[identity].status == "hidden") == (identity in expected_elements)
                       for identity in (root.id, child.id)) and all(
                (nodes[identity].status == "hidden") == (identity in expected_features)
                for identity in (feature.id, hidden_feature.id, unrelated.id))
        qtbot.waitUntil(graph_matches)
        assert tree._hidden_element_ids == expected_elements
        assert tree._hidden_feature_ids == expected_features
        assert canvas.hidden_element_ids == expected_elements
        assert canvas.hidden_feature_ids == expected_features

    # Populate through the same owner publication used by project restoration.
    canvas.restore_project_canvas_object_state(canvas.project_canvas_object_state())
    assert_projection(initial_elements, initial_features)
    refreshes.clear()
    graph.element_visibility_toggled.emit(root.id, False)
    assert_projection({root.id, child.id}, {feature.id, hidden_feature.id})
    assert len(refreshes) == 1

    refreshes.clear()
    assert history.undo().ok
    assert_projection(initial_elements, initial_features)
    assert refreshes == [(initial_elements, initial_features)]
    refreshes.clear()
    assert history.redo().ok
    assert_projection({root.id, child.id}, {feature.id, hidden_feature.id})
    assert len(refreshes) == 1

    # A direct feature owner action uses the same route as graph/tree actions.
    refreshes.clear()
    assert canvas.set_feature_visibility([feature.id], True)
    assert_projection({root.id, child.id}, {hidden_feature.id})
    assert len(refreshes) == 1

    # Focus-only ROI memory must not rebuild a large graph.
    refreshes.clear()
    assert canvas.remember_roi_element(unrelated.owner_element_id)
    qtbot.wait(20)
    assert refreshes == []
