from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from screen_selector.selector.application.clip_group_bridge import ClipGroupBridge
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView
from tests.test_capture_clip_group_ui import GroupOwner


@pytest.mark.parametrize("detached", [False, True])
def test_explicit_clip_group_reveals_graph_but_frame_change_does_not(qtbot, monkeypatch, tmp_path, detached):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    window = QWidget()
    panel = MainInfoPanelView(controller=None)
    qtbot.addWidget(window)
    qtbot.addWidget(panel)
    owner = GroupOwner()
    elements = {f"branch-{i}": ScreenElement(id=f"branch-{i}", name=f"Branch {i}",
                                            x1=0, y1=0, x2=20, y2=20) for i in range(13)}
    window.screen_capture_widget = SimpleNamespace(controller=owner)
    window.canvas_controller = SimpleNamespace(elements_cache=elements)
    window.info_panel_controller = SimpleNamespace(view=panel)
    bridge = ClipGroupBridge(window)
    graph = panel.element_graph
    graph.update_graph(elements, None)
    panel.show()
    if detached:
        graph.window_button.click()
        panel.graph_window.hide()
    panel.show_element_tree_tab()
    panel.tabs.setCurrentWidget(panel.diagnostics_tab)
    focus_calls = []
    monkeypatch.setattr(graph.graph_view, "focus_selection", lambda: focus_calls.append(True))
    owner.go_to_frame(296)
    assert graph.graph_view.branch_root_id is None
    assert panel.tabs.currentWidget() is panel.diagnostics_tab
    assert panel.element_tree_tabs.currentWidget() is panel.element_tree_block
    assert focus_calls == []
    if detached:
        assert panel.graph_window.isHidden()

    owner.activate_clip_group("group-3")
    assert graph.graph_view.branch_root_id == "branch-3"
    assert focus_calls == [True]
    assert bridge.graph is graph
    graph.full_graph_button.click()
    assert graph.graph_view.show_all
    owner.go_to_frame(296)
    assert graph.graph_view.show_all
    assert graph.graph_view.branch_root_id is None
    assert graph.graph_view.remembered_branch_root_id == "branch-3"
    graph.full_graph_button.click()
    assert graph.graph_view.branch_root_id == "branch-3"
    assert owner.activations == ["group-3"]
    assert focus_calls == [True]
    if detached:
        assert graph.parentWidget() is panel.graph_window
        assert panel.graph_window.isVisible()
        assert panel.tabs.currentWidget() is panel.diagnostics_tab
        panel.graph_window.close()
    else:
        assert panel.tabs.currentWidget() is panel.elements_tab
        assert panel.element_tree_tabs.currentWidget() is panel.graph_block
        assert graph.isVisible()
