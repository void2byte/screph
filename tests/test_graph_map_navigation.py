import json

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from screen_selector.selector.project_io import graph_view
from screen_selector.selector.project_io.project_graph import ProjectGraph, ProjectGraphEdge, ProjectGraphNode
from tests.test_info_panel_graph_ux import _js


def _wheel_over(proxy, point):
    wheel = QWheelEvent(QPointF(point), QPointF(proxy.mapToGlobal(point)), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(proxy, wheel)


@pytest.mark.parametrize("size", [(320, 240), (1000, 600)])
def test_graph_fit_and_corner_zoom_use_margin_in_narrow_and_wide_views(qtbot, monkeypatch, size):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    view = graph_view.ProjectGraphView(compact_nodes=True)
    qtbot.addWidget(view)
    view.resize(*size)
    view.show()
    graph = ProjectGraph(
        tuple(ProjectGraphNode(str(i), f"Object {i}", "element", "ready") for i in range(3)),
        (ProjectGraphEdge("0", "1", "hierarchy"), ProjectGraphEdge("1", "2", "hierarchy")),
    )
    view.set_graph(graph)
    qtbot.waitUntil(lambda: view._rendered_graph == graph, timeout=15000)

    def geometry():
        return json.loads(_js(qtbot, view, """JSON.stringify((() => {
          const box = document.querySelector('#graph svg').getBoundingClientRect();
          return [box.left, box.top, box.width, box.height, graphEl.clientWidth, graphEl.clientHeight];
        })())"""))

    view.fit_graph()
    left, top, width, height, viewport_width, viewport_height = geometry()
    assert left + width / 2 == pytest.approx(viewport_width / 2, abs=1)
    assert top + height / 2 == pytest.approx(viewport_height / 2, abs=1)

    proxy = view._web.focusProxy()
    assert proxy is not None
    original_scale = _js(qtbot, view, "scale")
    _wheel_over(proxy, QPoint(1, 1))
    qtbot.waitUntil(lambda: _js(qtbot, view, "scale") > original_scale)
    left, top, _, _, _, _ = geometry()
    assert left == pytest.approx(viewport_width / 4, abs=6)
    assert 0 < top < viewport_height

    view.fit_graph()
    start = QPoint(viewport_width - 8, 8)
    assert _js(qtbot, view, f"getComputedStyle(document.elementFromPoint({start.x()}, {start.y()})).cursor") == "grab"
    QTest.mousePress(proxy, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(proxy, start + QPoint(-30, 30))
    qtbot.waitUntil(lambda: _js(qtbot, view, "graphEl.classList.contains('panning') ? 1 : 0") == 1)
    moved_left, moved_top, *_ = geometry()
    assert moved_left < (viewport_width - width) / 2
    assert moved_top > (viewport_height - height) / 2
    QTest.mouseRelease(proxy, Qt.MouseButton.LeftButton, pos=start + QPoint(-30, 30))


@pytest.mark.parametrize("compact", [False, True])
def test_native_graph_drag_threshold_release_outside_and_cursor_zoom(qtbot, monkeypatch, compact):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    view = graph_view.ProjectGraphView(compact_nodes=compact, visibility_controls=True)
    qtbot.addWidget(view)
    view.resize(600, 400)
    view.show()
    graph = ProjectGraph(tuple(ProjectGraphNode(str(i), f"Object {i}", "element", "ready", depth=i % 8)
                               for i in range(500)), ())
    view.set_graph(graph)
    qtbot.waitUntil(lambda: view._page_ready and view._rendered_graph == graph, timeout=15000)
    proxy = view._web.focusProxy()
    assert proxy is not None
    _js(qtbot, view, "restoreGraphViewport({left: 400, top: 400, scale: 1})")
    # Find an actual empty point, avoiding nodes in both layouts.
    point = json.loads(_js(qtbot, view, """JSON.stringify((() => {
      for (let y=150; y<300; y+=10) for (let x=100; x<400; x+=10) {
        const el=document.elementFromPoint(x,y);
        if (el && !el.closest('.node,.edge-hit,.edge.selectable')) return [x,y];
      }
    })())"""))
    start = QPoint(*point)
    QTest.mousePress(proxy, Qt.MouseButton.LeftButton, pos=start)
    qtbot.waitUntil(lambda: _js(qtbot, view, "panState === null ? 0 : 1") == 1)
    QTest.mouseMove(proxy, start + QPoint(2, 0))
    assert _js(qtbot, view, "getGraphViewport().left") == 400
    assert _js(qtbot, view, "panState.dragging ? 1 : 0") == 0
    QTest.mouseMove(proxy, start + QPoint(60, -60))
    qtbot.waitUntil(lambda: _js(qtbot, view, "getGraphViewport().left") == 340)
    assert _js(qtbot, view, "getGraphViewport().top") == 460
    QTest.mouseRelease(proxy, Qt.MouseButton.LeftButton, pos=QPoint(630, 430))
    qtbot.waitUntil(lambda: _js(qtbot, view, "panState === null ? 1 : 0") == 1)
    stopped = json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())"))
    QTest.mouseMove(proxy, start)
    assert json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())")) == stopped

    _js(qtbot, view, "restoreGraphViewport({left: 400, top: 400, scale: 1})")
    anchor = QPoint(160, 120)
    _wheel_over(proxy, anchor)
    qtbot.waitUntil(lambda: _js(qtbot, view, "scale") > 1)
    viewport = json.loads(_js(qtbot, view, "JSON.stringify(getGraphViewport())"))
    assert (viewport["left"] + anchor.x()) / viewport["scale"] == pytest.approx(560, abs=1)
    assert (viewport["top"] + anchor.y()) / viewport["scale"] == pytest.approx(520, abs=1)

    # Pointer capture must not intercept a node or its visibility button.
    selected, visibility = [], []
    view.node_selected.connect(selected.append)
    view.node_visibility_requested.connect(visibility.append)
    _js(qtbot, view, "restoreGraphViewport({left: 0, top: 0, scale: 1})")
    qtbot.waitUntil(lambda: _js(qtbot, view, "document.querySelector('.node[data-id=\"0\"]') ? 1 : 0") == 1)
    def center(selector):
        return QPoint(*json.loads(_js(qtbot, view, f"""JSON.stringify((() => {{
          const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();
          return [Math.round(r.left+r.width/2),Math.round(r.top+r.height/2)];
        }})())""")))
    QTest.mouseClick(proxy, Qt.MouseButton.LeftButton, pos=center('.node[data-id="0"] > rect'))
    qtbot.waitUntil(lambda: selected == ["0"])
    QTest.mouseClick(proxy, Qt.MouseButton.LeftButton, pos=center('.visibility-control[data-id="0"]'))
    qtbot.waitUntil(lambda: visibility == ["0"])
    assert selected == ["0"]
    assert _js(qtbot, view, "panState === null ? 1 : 0") == 1
    view.fit_graph()
    qtbot.waitUntil(lambda: _js(qtbot, view, "scale") < 1)
    view.zoom_by(1.2)
    view.zoom_by(1 / 1.2)


def test_unavailable_web_graph_keeps_existing_tree_fallback(qtbot, monkeypatch):
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: True)
    view = graph_view.ProjectGraphView(compact_nodes=True)
    qtbot.addWidget(view)
    view.set_graph(ProjectGraph((ProjectGraphNode("one", "One", "element", "ready"),), ()))
    view.fit_graph()
    view.zoom_by(1.2)
    view.zoom_by(1 / 1.2)
    assert view._web is None and view._fallback.text()
