from __future__ import annotations

from dataclasses import replace
import json

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QFontDatabase, QPalette

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.project_io import graph_view
from screen_selector.selector.project_io.project_graph import (
    ProjectGraph, ProjectGraphEdge, ProjectGraphNode, _svg_payload,
)
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView


def test_graph_navigation_toolbar_fits_narrow_inspector(qtbot, monkeypatch):
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/segoeui.ttf")
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    widget.resize(320, 240)
    widget.show()
    assert not widget.focus_button.isEnabled()
    assert not widget.fit_button.isEnabled()
    element = ScreenElement(id="root", name="Main window", x1=0, y1=0, x2=10, y2=10)
    widget.update_graph({element.id: element}, element.id)
    assert widget.toolbar.minimumSizeHint().width() <= 320
    assert widget.minimumSizeHint().width() <= 320
    assert widget.selection_label.textFormat() == Qt.TextFormat.PlainText
    assert widget.focus_button.isEnabled()
    assert all(button.accessibleName() and button.toolTip() for button in (
        widget.zoom_in_button, widget.zoom_out_button, widget.fit_button, widget.focus_button,
    ))
    widget.clear()
    assert not widget.focus_button.isEnabled()
    assert not widget.fit_button.isEnabled()


def test_compact_graph_has_readable_nodes_without_changing_project_manager_layout():
    node = ProjectGraphNode("root", "Main window", "element", "hidden")
    graph = ProjectGraph((node,), ())
    compact = _svg_payload(graph, compact=True, show_visibility_controls=True)
    normal = _svg_payload(graph)
    assert compact["labelFontSize"] >= 11
    assert compact["visibilityButtonSize"] >= 22
    assert compact["nodeHeight"] >= 42
    assert "скрыт" in compact["nodes"][0]["subtitle"]
    assert normal["nodeWidth"] == 170
    assert normal["nodeHeight"] == 48
    assert normal["nodes"][0]["subtitle"] == "element · hidden"


def test_compact_graph_translates_kinds_states_and_actions_without_changing_names(qt_application):
    from PySide6.QtCore import QCoreApplication, QTranslator
    translations = {"Элемент": "Element", "Область": "Area", "Модуль": "Module",
                    "Признак": "Feature", "скрыт": "hidden", "внимание": "warning", "ошибка": "error"}
    class EnglishGraph(QTranslator):
        def isEmpty(self):
            return False
        def translate(self, context, source, disambiguation=None, n=-1):
            if context == "ProjectGraphView":
                return translations.get(source, "English action: " + source)
            return ""
    graph = ProjectGraph(tuple(ProjectGraphNode(str(index), "Моё имя", kind, status,
        tags=("display_id=" + str(index),)) for index, (kind, status) in enumerate((
            ("element", "hidden"), ("selection_area", "warning"),
            ("tree_module", "error"), ("feature_region", "ready")), 1)), ())
    translator = EnglishGraph()
    try:
        QCoreApplication.installTranslator(translator)
        payload = _svg_payload(graph, compact=True)
        assert [node["subtitle"] for node in payload["nodes"]] == [
            "Element 1 · hidden", "Area 2 · warning", "Module 3 · error", "Feature 4"]
        assert all(node["label"] == "Моё имя" for node in payload["nodes"])
        assert all(text.startswith("English action: ") for text in payload["labels"].values())
    finally:
        QCoreApplication.removeTranslator(translator)


def _js(qtbot, view, expression):
    results = []
    view._web.page().runJavaScript(expression, 0, results.append)
    qtbot.waitUntil(lambda: bool(results), timeout=10000)
    return results[0]


def test_info_panel_graph_tab_renders_project_above_webengine_html_limit(qtbot, monkeypatch, tmp_path):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    panel = MainInfoPanelView(controller=None)
    qtbot.addWidget(panel)
    panel.resize(420, 600)
    panel.tabs.setCurrentWidget(panel.elements_tab)
    panel.element_tree_tabs.setCurrentWidget(panel.element_tree_block)
    panel.show()
    description = "Описание элемента. " * 36
    elements = {
        str(index): ScreenElement(id=str(index), name=f"Элемент {index}",
                                  x1=0, y1=0, x2=20, y2=20, description_human=description)
        for index in range(700)
    }
    panel.update_element_tree_display(elements, "0")
    renderer = panel.element_graph.graph_view
    assert renderer._graph is None
    panel.element_tree_tabs.setCurrentWidget(panel.graph_block)

    qtbot.waitUntil(lambda: renderer._page_ready and renderer._rendered_graph is not None, timeout=10000)
    assert _js(qtbot, renderer, "graph.nodes.length") == len(elements)
    assert _js(qtbot, renderer, "document.querySelector('.selected text').textContent") == "Элемент 0"


def test_large_graph_renders_viewport_and_focuses_an_offscreen_selection(qtbot, monkeypatch):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    view = graph_view.ProjectGraphView(compact_nodes=True, visibility_controls=True)
    qtbot.addWidget(view)
    view.resize(500, 300)
    view.show()
    nodes = tuple(ProjectGraphNode(str(index), f"Object {index}", "element", "ready", depth=index % 2)
                  for index in range(600))
    graph = ProjectGraph(nodes, ())
    view.set_graph(graph)
    qtbot.waitUntil(lambda: view._page_ready and view._rendered_graph == graph, timeout=15000)
    assert _js(qtbot, view, "graph.nodes.length") == 600
    assert 0 < _js(qtbot, view, "document.querySelectorAll('.node').length") < 100
    generation = view._render_generation
    view.select_node("599")
    view.focus_selection()
    qtbot.waitUntil(lambda: _js(qtbot, view, "document.querySelector('.selected')?.dataset.id || ''") == "599")
    assert view._render_generation == generation
    assert _js(qtbot, view, "document.querySelector('.selected text').textContent") == "Object 599"
    latest = None
    for number in range(5):
        latest = replace(graph, nodes=tuple(replace(node, label=f"Version {number}") for node in nodes))
        view.set_graph(latest)
    qtbot.waitUntil(lambda: view._rendered_graph == latest and view._graph_update_in_flight is None, timeout=15000)
    assert _js(qtbot, view, "document.querySelector('.selected text').textContent") == "Version 4"


def test_element_graph_coalesces_updates_and_keeps_selection_out_of_projection(qtbot, monkeypatch):
    from screen_selector.selector.ui.info_panel.views import element_graph_widget
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    widget.show()
    calls = []
    build = element_graph_widget.build_element_graph
    def counted(*args, **kwargs):
        calls.append(1)
        return build(*args, **kwargs)
    monkeypatch.setattr(element_graph_widget, "build_element_graph", counted)
    elements = {str(index): ScreenElement(id=str(index), x1=0, y1=0, x2=10, y2=10) for index in range(3)}
    for index in range(3):
        widget.update_graph(elements, str(index))
    assert calls == []
    qtbot.waitUntil(lambda: not widget._graph_dirty)
    assert calls == [1]
    projection = widget.graph_view._graph
    widget.update_graph(elements, "0")
    qtbot.waitUntil(lambda: not widget._graph_dirty)
    assert widget.graph_view._graph == projection
    assert widget.graph_view._selected_node_id == "0"


def test_web_graph_zoom_update_fit_focus_and_selection(qtbot, monkeypatch):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    monkeypatch.delenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", raising=False)
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    view = graph_view.ProjectGraphView(compact_nodes=True, visibility_controls=True)
    qtbot.addWidget(view)
    view.resize(320, 240)
    view.show()
    nodes = tuple(ProjectGraphNode(str(index), f"Object <{index}> & name", "element", "ready", depth=index % 3) for index in range(18)) + (
        ProjectGraphNode("feature", "Owned region", "feature_region", "warning", depth=2),
        ProjectGraphNode("dataset:abc", "Model dataset", "dataset", "ready", depth=2),
    )
    edge = ProjectGraphEdge("0", "17", "association", "relation")
    graph = ProjectGraph(nodes, (edge,))
    view.set_graph(graph)
    # A second projection arriving during initial load must reach the loaded page.
    graph = replace(graph, nodes=tuple(replace(node, detail="updated") for node in nodes))
    view.set_graph(graph)
    qtbot.waitUntil(lambda: view._page_ready and view._rendered_graph == graph, timeout=15000)
    assert _js(qtbot, view, "document.querySelectorAll('.node').length") == 20
    view.zoom_by(1.2)
    _js(qtbot, view, "graphEl.scrollLeft = 80; graphEl.scrollTop = 100;")
    before = json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())"))
    assert before["scale"] == pytest.approx(1.2)
    view.select_edge("relation")
    assert _js(qtbot, view, "document.querySelector('.selected-edge').dataset.id") == "relation"
    updated = replace(graph, nodes=tuple(replace(node, label=node.label + " refreshed") for node in nodes))
    load_events = []
    view._web.loadStarted.connect(lambda: load_events.append(True))
    _js(qtbot, view, "window.documentToken = 'original'")
    view.set_graph(updated)
    qtbot.waitUntil(lambda: view._rendered_graph == updated)
    after = json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())"))
    assert after == before
    assert _js(qtbot, view, "window.documentToken") == "original", (load_events, view._page_ready)
    assert load_events == [], view._page_ready
    assert _js(qtbot, view, "document.querySelector('.selected-edge').dataset.id") == "relation"
    assert _js(qtbot, view, "document.querySelector('.node text').textContent").startswith("Object <0> &")
    assert _js(qtbot, view, "document.querySelector('.edge-hit').getAttribute('d')")
    view.fit_graph()
    fitted = json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())"))
    assert fitted["scale"] < 1
    assert fitted["left"] == pytest.approx(_js(qtbot, view, "(graph.width * scale - graphEl.clientWidth) / 2"), abs=1)
    view.select_node("17")
    view.focus_selection()
    focused = json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())"))
    assert focused["scale"] >= 0.8
    assert focused["left"] > 0 and focused["top"] > 0
    assert _js(qtbot, view, "document.querySelector('.selected').dataset.id") == "17"
    assert _js(qtbot, view, "document.querySelectorAll('.selected-edge').length") == 0
    requested = []
    view.node_visibility_requested.connect(requested.append)
    view.fit_graph()
    rect = json.loads(_js(qtbot, view, "JSON.stringify(document.querySelector('.visibility-control').getBoundingClientRect().toJSON())"))
    qtbot.mouseClick(view._web.focusProxy() or view._web, Qt.MouseButton.LeftButton,
                    pos=QPoint(int(rect['x'] + rect['width'] / 2), int(rect['y'] + rect['height'] / 2)))
    qtbot.waitUntil(lambda: requested == ["0"])
    for selected_id in ("feature", "dataset:abc"):
        view.select_node(selected_id)
        updated = replace(updated, nodes=tuple(replace(node, detail=node.detail + ".") for node in updated.nodes))
        view.set_graph(updated)
        qtbot.waitUntil(lambda: view._rendered_graph == updated)
        assert _js(qtbot, view, "document.querySelector('.selected').dataset.id") == selected_id
    before_reload = json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())"))
    with qtbot.waitSignal(view._web.loadFinished, timeout=15000, check_params_cb=lambda ok: ok):
        view.set_graph(updated, force=True)
    qtbot.waitUntil(lambda: view._rendered_graph == updated)
    assert json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())")) == before_reload
    assert _js(qtbot, view, "document.querySelector('.selected').dataset.id") == "dataset:abc"
    palette = view.palette()
    palette.setColor(QPalette.ColorRole.Text, QColor("#f3f4f6"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#111827"))
    with qtbot.waitSignal(view._web.loadFinished, timeout=15000, check_params_cb=lambda ok: ok):
        view.setPalette(palette)
    qtbot.waitUntil(lambda: view._rendered_graph == updated)
    assert json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())")) == before_reload
    assert _js(qtbot, view, "getComputedStyle(document.querySelector('.node text')).fill") == "rgb(243, 244, 246)"
    with qtbot.waitSignal(view._web.loadFinished, timeout=15000, check_params_cb=lambda ok: ok):
        view.set_graph(None)
    assert _js(qtbot, view, "getComputedStyle(document.body).backgroundColor") == "rgb(17, 24, 39)"
    assert _js(qtbot, view, "getComputedStyle(document.body).color") == "rgb(243, 244, 246)"
    view.close()
