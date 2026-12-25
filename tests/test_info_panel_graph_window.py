from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QScrollArea
from PySide6.QtGui import QFontDatabase, QImage
import json
import pytest
from shiboken6 import isValid

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView
from screen_selector.selector.project_io import graph_view
from tests.test_info_panel_graph_ux import _js


def _settle_layout():
    for _ in range(8):
        QApplication.processEvents()


@pytest.mark.parametrize("web_renderer", [False, True])
def test_detached_details_controls_return_without_growing_panel(qtbot, monkeypatch, tmp_path, web_renderer):
    if web_renderer and graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/segoeui.ttf")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: not web_renderer)
    panel = MainInfoPanelView(controller=None)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setWidget(panel)
    scroll.resize(380, 600)
    panel.show_subject_details("element")
    panel._set_section_heights(tree=310, properties=280, image_series=340)
    scroll.show()
    _settle_layout()
    graph = panel.element_graph
    renderer = graph.graph_view
    element = ScreenElement(id="root", name="Root", x1=0, y1=0, x2=40, y2=20,
                            description_human="An object with a preview and description")
    thumbnail = QImage(40, 20, QImage.Format.Format_ARGB32)
    thumbnail.fill(Qt.GlobalColor.green)
    graph.set_thumbnail_provider(lambda _node_id: thumbnail)
    graph.update_graph({element.id: element}, element.id)
    qtbot.waitUntil(lambda: not graph._graph_dirty)
    if web_renderer:
        qtbot.waitUntil(lambda: renderer._page_ready, timeout=15000)
        page = renderer._web.page()
    _settle_layout()
    original_heights = (panel.element_tree_tabs.height(), panel.details_group.height(), panel.minimumHeight())
    original_preferences = dict(panel._section_heights)
    original_labels = {key: button.accessibleName() for key, button in graph.detail_buttons.items()}
    for _ in range(3):
        graph.window_button.click()
        panel.graph_window.resize(1100, 850)
        _settle_layout()
        assert graph.details_toolbar.isHidden()
        for button in graph.detail_buttons.values():
            assert button.parentWidget() is graph.toolbar
            assert button.geometry().center().y() == graph.zoom_in_button.geometry().center().y()
            if not button.isChecked():
                qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        if web_renderer:
            qtbot.waitUntil(lambda: _js(qtbot, renderer, "String(thumbnails.get('root')).slice(0,15)") == "data:image/png;",
                            timeout=15000)
        panel.graph_window.close()
        _settle_layout()
        assert graph.graph_view is renderer
        if web_renderer:
            assert renderer._web.page() is page
        assert graph.parentWidget() is panel.graph_block
        assert (panel.element_tree_tabs.height(), panel.details_group.height(), panel.minimumHeight()) == original_heights
        assert panel._section_heights == original_preferences
        assert graph.details_toolbar.isVisible()
        for button in graph.detail_buttons.values():
            assert button.parentWidget() is graph.details_toolbar
            assert button.isChecked()
            assert button.accessibleName() == button.toolTip()
        assert {key: button.accessibleName() for key, button in graph.detail_buttons.items()} == original_labels
        assert panel.details_group.y() > panel.element_tree_tabs.geometry().bottom()
        assert panel.element_properties.isVisible() and panel.image_series.isVisible()
        scroll.ensureWidgetVisible(panel.image_series_resize_handle)
        _settle_layout()
        position = panel.image_series_resize_handle.mapTo(scroll.viewport(), QPoint(0, 0))
        assert 0 <= position.y() < scroll.viewport().height()
    panel.grab().save(str(tmp_path / "info-panel-returned.png"))
    graph.window_button.click()
    _settle_layout()
    if web_renderer:
        qtbot.waitUntil(lambda: _js(qtbot, renderer, "String(thumbnails.get('root')).slice(0,15)") == "data:image/png;",
                        timeout=15000)
    panel.graph_window.grab().save(str(tmp_path / "graph-window-controls.png"))
    panel.graph_window.close()


def test_graph_window_moves_same_widget_and_preserves_filters_selection_and_updates(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    panel = MainInfoPanelView(controller=None)
    qtbot.addWidget(panel)
    panel.show()
    graph = panel.element_graph
    renderer = graph.graph_view
    root = ScreenElement(id="root", name="Workshop", x1=0, y1=0, x2=10, y2=10)
    child = ScreenElement(id="press", name="Press", parent_id=root.id, x1=0, y1=0, x2=5, y2=5)
    graph.update_graph({root.id: root, child.id: child}, child.id)
    graph.ownership_filter.setChecked(False)
    requested = []
    visibility = []
    graph.element_selected.connect(requested.append)
    graph.element_visibility_toggled.connect(lambda *args: visibility.append(args))
    assert graph.set_branch_root(root.id)
    assert graph.set_branch_root(child.id)

    for _ in range(3):
        qtbot.mouseClick(graph.window_button, Qt.MouseButton.LeftButton)
        assert panel.graph_window.isVisible()
        assert panel.graph_window.isWindow()
        assert graph.parentWidget() is panel.graph_window
        assert graph.graph_view is renderer
        assert renderer.branch_root_id == child.id
        assert graph.scope_label.text() == "Ветка: Press"
        assert graph.full_graph_button.isVisible() and graph.back_button.isVisible()
        assert not graph.ownership_filter.isChecked()
        assert renderer._selected_node_id == child.id
        assert graph.window_button.accessibleName() == "Вернуть граф в панель"
        graph.graph_view._emit_node_selected(child.id)
        graph.element_visibility_toggled.emit(root.id, False)
        # Closing restores the same live widget; it creates no new projection.
        panel.graph_window.close()
        assert graph.parentWidget() is panel.graph_block
        assert graph.graph_view is renderer
        assert not panel.graph_window.isVisible()
        assert not panel.graph_window_placeholder.isVisible()
    assert requested == [child.id] * 3
    assert visibility == [(root.id, False)] * 3
    graph.back_button.click()
    assert renderer.branch_root_id == root.id
    assert renderer._selected_node_id == child.id
    graph.full_graph_button.click()
    assert renderer.branch_root_id is None

    graph.window_button.click()
    graph.update_graph({root.id: root}, root.id)
    qtbot.waitUntil(lambda: [node.node_id for node in renderer._graph.nodes] == [root.id])
    assert [node.node_id for node in renderer._graph.nodes] == [root.id]
    qtbot.keyClick(panel.graph_window, Qt.Key.Key_Escape)
    assert graph.parentWidget() is panel.graph_block
    assert renderer._selected_node_id == root.id


def test_destroying_inspector_destroys_detached_graph_and_window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    panel = MainInfoPanelView(controller=None)
    graph, window = panel.element_graph, panel.graph_window
    panel.show()
    graph.window_button.click()
    panel.deleteLater()
    qtbot.waitUntil(lambda: not isValid(panel))
    assert not isValid(graph)
    assert not isValid(window)


def test_web_graph_page_and_zoom_survive_detach_and_return(qtbot, monkeypatch, tmp_path):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    panel = MainInfoPanelView(controller=None)
    qtbot.addWidget(panel)
    panel.resize(350, 600)
    panel.show()
    graph = panel.element_graph
    element = ScreenElement(id="root", name="Workshop", x1=0, y1=0, x2=10, y2=10)
    graph.update_graph({element.id: element}, element.id)
    qtbot.waitUntil(lambda: graph.graph_view._page_ready, timeout=15000)
    page = graph.graph_view._web.page()
    _js(qtbot, graph.graph_view, "window.originalGraph = 'same-page'; zoomGraph(1.2)")
    scale = json.loads(_js(qtbot, graph.graph_view, "JSON.stringify(getGraphViewport())"))["scale"]
    for _ in range(2):
        graph.window_button.click()
        assert graph.parentWidget() is panel.graph_window
        graph.window_button.click()
        assert graph.parentWidget() is panel.graph_block
        assert graph.graph_view._web.page() is page
        assert _js(qtbot, graph.graph_view, "window.originalGraph") == "same-page"
        assert json.loads(_js(qtbot, graph.graph_view, "JSON.stringify(getGraphViewport())"))["scale"] == scale
