from __future__ import annotations

import json
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase

from screen_selector.selector.project_io import graph_view
from screen_selector.selector.project_io.project_graph import ProjectGraph, ProjectGraphEdge, ProjectGraphNode, _svg_payload
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget
from screen_selector.selector.domain.models import ScreenElement


def _tree():
    # Deliberately interleaved input; the old independent columns cross branches.
    nodes = tuple(ProjectGraphNode(key, key, "element", "ready", depth=depth)
                  for key, depth in (("root", 0), ("a", 1), ("b", 1), ("b1", 2), ("a1", 2), ("a2", 2)))
    edges = tuple(ProjectGraphEdge(a, b, "hierarchy", a + b)
                  for a, b in (("root", "a"), ("root", "b"), ("a", "a1"), ("a", "a2"), ("b", "b1")))
    return ProjectGraph(nodes, edges + (ProjectGraphEdge("a1", "b1", "association", "cross"),))


def test_structural_layout_separates_subtrees_without_rewriting_edges():
    graph = _tree()
    payload = _svg_payload(graph, compact=True)
    pos = payload["positions"]
    assert pos["a1"]["y"] < pos["a2"]["y"] < pos["b1"]["y"]
    assert pos["a"]["y"] == pos["a1"]["y"]
    assert pos["b"]["y"] == pos["b1"]["y"]
    assert len(payload["edges"]) == len(graph.edges)
    assert payload == _svg_payload(graph, compact=True)
    assert _svg_payload(graph)["positions"]["b1"]["y"] == 24  # Other graph surface unchanged.


def test_branch_keeps_all_internal_links_and_ancestors_not_association_peers():
    graph = _tree()
    payload = _svg_payload(graph, compact=True, branch_root_id="a")
    assert set(payload["positions"]) == {"root", "a", "a1", "a2"}
    assert {edge["id"] for edge in payload["edges"]} == {"roota", "aa1", "aa2"}
    assert payload["totalNodes"] == 6
    assert payload["totalEdges"] == 6
    assert len(graph.nodes) == 6 and len(graph.edges) == 6


def test_cycles_dag_and_deep_graph_have_bounded_nonoverlapping_layout():
    nodes = tuple(ProjectGraphNode(str(i), str(i), "element", "ready") for i in range(1100))
    edges = tuple(ProjectGraphEdge(str(i), str(i + 1), "hierarchy", str(i)) for i in range(1099))
    edges += (ProjectGraphEdge("1099", "0", "hierarchy", "cycle"),
              ProjectGraphEdge("0", "9", "hierarchy", "dag"),
              ProjectGraphEdge("4", "4", "association", "self"))
    graph = ProjectGraph(nodes, edges)
    payload = _svg_payload(graph, compact=True, branch_root_id="5")
    assert len(payload["positions"]) == 1100
    assert len(payload["edges"]) == len(edges)
    assert len({(p["x"], p["y"]) for p in payload["positions"].values()}) == 1100
    assert payload["layoutParents"]["9"] == "8"


def _js(qtbot, view, expression):
    results = []
    view._web.page().runJavaScript(expression, 0, results.append)
    qtbot.waitUntil(lambda: bool(results), timeout=10000)
    return results[0]


def test_branch_port_preserves_page_controls_selection_and_context(qtbot, monkeypatch):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine unavailable")
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    view = graph_view.ProjectGraphView(compact_nodes=True, visibility_controls=True)
    qtbot.addWidget(view)
    view.resize(960, 480)
    view.show()
    graph = _tree()
    view.set_graph(graph)
    qtbot.waitUntil(lambda: view._page_ready and view._rendered_graph == graph, timeout=15000)
    _js(qtbot, view, "window.pageToken = 'kept'")
    view.select_node("a1")
    assert json.loads(_js(qtbot, view, "JSON.stringify(Array.from(document.querySelectorAll('.related-node')).map(n=>n.dataset.id))")) == ["root", "a", "b1", "a1"]
    assert _js(qtbot, view, "+document.querySelector('.edge[data-id=\"cross\"]').classList.contains('related-edge')") == 1
    assert view.set_branch_root("a")
    qtbot.waitUntil(lambda: view._rendered_graph == graph and view._graph_update_in_flight is None)
    assert _js(qtbot, view, "graph.nodes.length") == 4
    assert _js(qtbot, view, "selectedNodeId") == "a1"
    assert view._graph is graph
    view.set_detail_options({"description": True})
    qtbot.waitUntil(lambda: view._rendered_graph == graph and view._graph_update_in_flight is None)
    assert _js(qtbot, view, "graph.branchRootId") == "a"
    assert _js(qtbot, view, "window.pageToken") == "kept"
    assert not view.set_branch_root("missing")
    assert view.branch_root_id == "a"
    view.select_node("b1")
    assert view.branch_root_id == "a"  # Selection alone does not move the view.
    view.focus_selection()
    assert view.branch_root_id is None  # Explicit reveal can leave the branch.
    qtbot.waitUntil(lambda: view._rendered_graph == graph and view._graph_update_in_flight is None)
    assert _js(qtbot, view, "graph.nodes.length") == 6
    assert _js(qtbot, view, "graph.edges.length") == 6
    assert _js(qtbot, view, "document.querySelector('.selected').dataset.id") == "b1"
    view.select_edge("cross")
    assert _js(qtbot, view, "document.querySelector('.selected-edge').dataset.id") == "cross"
    view.set_branch_root("a")
    view.set_graph(replace(graph, nodes=tuple(n for n in graph.nodes if n.node_id != "a")))
    assert view.branch_root_id is None


def test_branch_button_does_not_emit_domain_visibility_or_selection(qtbot, monkeypatch):
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/segoeui.ttf")
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    widget.resize(320, 300)
    widget.show()
    elements = {key: ScreenElement(id=key, name=key, x1=0, y1=0, x2=10, y2=10)
                for key in ("a", "b")}
    widget.update_graph(elements, "a")
    qtbot.waitUntil(lambda: not widget._graph_dirty)
    emitted = []
    widget.element_visibility_toggled.connect(lambda *args: emitted.append(args))
    widget.element_selected.connect(lambda *args: emitted.append(args))
    qtbot.mouseClick(widget.branch_button, Qt.MouseButton.LeftButton)
    assert widget.graph_view.branch_root_id == "a"
    assert not widget.branch_button.isEnabled()
    assert widget.full_graph_button.isEnabled()
    assert widget.minimumSizeHint().width() <= 320
    qtbot.mouseClick(widget.full_graph_button, Qt.MouseButton.LeftButton)
    assert widget.graph_view.branch_root_id is None
    assert emitted == []


def test_explicit_branch_navigation_resolves_a_hidden_lazy_projection(qtbot, monkeypatch):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    element = ScreenElement(id="new", name="New", x1=0, y1=0, x2=10, y2=10)
    widget.update_graph({"new": element}, None)
    assert widget._graph_dirty and widget.graph_view._graph is None
    assert widget.set_branch_root("new")
    assert widget.graph_view.branch_root_id == "new"
    assert not widget._graph_dirty
    assert widget._current_selected_id is None
    assert not widget.set_branch_root("missing")
