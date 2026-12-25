import pytest
from dataclasses import replace
from PySide6.QtCore import Qt, QTimer, QPoint
import json
from PySide6.QtGui import QImage, QColor, QFontDatabase

from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, FeaturePoint, ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.project_io import graph_view
from screen_selector.selector.project_io.project_graph import ProjectGraph, ProjectGraphNode, ProjectGraphEdge, _svg_payload
from screen_selector.selector.ui.info_panel.element_graph import build_element_graph
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget


def _js(qtbot, view, expression):
    result = []
    view._web.page().runJavaScript(expression, 0, result.append)
    qtbot.waitUntil(lambda: bool(result), timeout=10000)
    return result[0]


def test_details_are_each_objects_own_description_geometry_and_kind():
    root = ScreenElement(id="root", name="Parent", x1=0, y1=0, x2=900, y2=600,
                         description_human="Parent description")
    pixel = ImagePrimitiveFeature(id="pixel", kind=FeatureKind.PIXEL, owner_element_id="root",
                                  point=FeaturePoint(71, 82), description_human="Pixel description")
    region = ImagePrimitiveFeature(id="region", kind=FeatureKind.REGION, owner_element_id="root",
                                  geometry=FeatureGeometry(bbox={"x": 13, "y": 24, "w": 35, "h": 46}))
    graph = build_element_graph({root.id: root}, features_data={pixel.id: pixel, region.id: region})
    nodes = {node.node_id: node for node in graph.nodes}
    assert nodes["root"].coordinates == "900x600 @ 0,0"
    assert nodes["pixel"].coordinates == "x=71, y=82"
    assert nodes["region"].coordinates == "35x46 @ 13,24"
    assert nodes["pixel"].entity_type == "Пиксель"
    assert nodes["region"].description == ""
    assert nodes["pixel"].description == "Pixel description"
    assert nodes["region"].entity_type == "Область · Прямоугольник"


@pytest.mark.parametrize("catalog,type_id,shape,expected", [
    ("general_image", "OBJECT", "rect", "Объект · Прямоугольник"),
    ("gui_automation", "SELECTION_AREA", "ellipse", "Область выбора · Эллипс"),
    ("gui_automation", "BUTTON", "rect", "Неизвестный тип · Прямоугольник"),
    ("general_image", "OBJECT", "path", "Объект · Контур"),
    ("missing_plugin", "OBJECT", "rect", "Неизвестный тип · Прямоугольник"),
    ("general_image", "NOT_REGISTERED", "rect", "Неизвестный тип · Прямоугольник"),
])
def test_catalog_role_and_authored_shape_are_readable(catalog, type_id, shape, expected):
    element = ScreenElement(id="root", x1=1, y1=2, x2=11, y2=22,
                            type_catalog_id=catalog, type_id=type_id)
    element.geometry_type = shape
    if shape == "path":
        element.geometry_data = [(1, 2), (11, 22)]
    node = build_element_graph({"root": element}).nodes[0]
    assert node.entity_type == expected
    assert f"{catalog}:{type_id}" in node.detail


def test_detail_toggles_are_local_accessible_and_fit_inspector(qtbot, monkeypatch):
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/segoeui.ttf")
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    widget.resize(320, 280)
    widget.show()
    node = ScreenElement(id="a", x1=10, y1=20, x2=30, y2=40)
    widget.update_graph({"a": node}, "a")
    qtbot.waitUntil(lambda: not widget._graph_dirty)
    projection = widget.graph_view._graph
    assert widget.minimumSizeHint().width() <= 320
    for key, button in widget.detail_buttons.items():
        assert button.toolTip() and button.accessibleName() and not button.icon().isNull()
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        assert widget.graph_view._detail_options[key]
    widget.set_separate_window(True)
    widget.set_separate_window(False)
    assert all(button.isChecked() for button in widget.detail_buttons.values())
    assert widget.graph_view._graph is projection
    assert node.x1 == 10 and node.y1 == 20


def test_details_expand_only_compact_layout():
    graph = ProjectGraph((ProjectGraphNode("a", "A", "element", "ready"),), ())
    options = dict.fromkeys(("thumbnails", "description", "coordinates", "entity_type"), True)
    compact = _svg_payload(graph, compact=True, detail_options=options)
    normal = _svg_payload(graph, detail_options=options)
    assert compact["nodeHeight"] >= 180
    assert normal["nodeHeight"] == 48
    assert not any(normal["detailOptions"].values())


def test_thumbnail_key_tracks_authored_shape_point_and_source_without_pixels():
    element = ScreenElement(id="root", x1=1, y1=2, x2=11, y2=22)
    feature = ImagePrimitiveFeature(id="region", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(type="rect", bbox=dict(x=1, y=2, w=10, h=20)))
    pixel = ImagePrimitiveFeature(id="pixel", kind=FeatureKind.PIXEL, point=FeaturePoint(3, 4))
    def keys():
        return {node.node_id: node.thumbnail_key for node in build_element_graph(
            {"root": element}, features_data={"region": feature, "pixel": pixel}).nodes}
    previous = keys()
    feature.geometry.type = "ellipse"
    current = keys()
    assert current["region"] != previous["region"]
    assert current["root"] == previous["root"]
    previous = current
    feature.source = {"source_image_id": "other", "source_image_sha256": "a" * 64}
    current = keys()
    assert current["region"] != previous["region"]
    previous = current
    element.properties["geometry_source_frame_ref"] = "asset@revision:3"
    pixel.point.x += 1
    current = keys()
    assert current["root"] != previous["root"]
    assert current["pixel"] != previous["pixel"]
    previous = current
    feature.description_human = "Only presentation changed"
    assert keys() == previous


def test_web_details_toggle_lazy_thumbnails_and_invalidation(qtbot, monkeypatch, tmp_path):
    if graph_view.QWebEngineView is None:
        pytest.skip("QtWebEngine is not installed")
    monkeypatch.setattr(graph_view, "_web_graph_disabled", lambda: False)
    monkeypatch.delenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", raising=False)
    widget = ElementGraphWidget()
    view = widget.graph_view
    qtbot.addWidget(widget)
    widget.resize(760, 560)
    widget.show()
    calls = []
    pending = {"0"}
    ready_during_batch = [False]
    image = QImage(60, 30, QImage.Format.Format_ARGB32)
    image.fill(QColor("#23a567"))
    def thumbnail(node_id):
        calls.append(node_id)
        if node_id in pending:
            if ready_during_batch[0]:
                def complete():
                    pending.discard(node_id)
                    widget.invalidate_thumbnail_nodes([node_id])
                QTimer.singleShot(0, complete)
            return graph_view.GRAPH_THUMBNAIL_PENDING
        return image if node_id != "1" else None
    widget.set_thumbnail_provider(thumbnail)
    nodes = tuple(ProjectGraphNode(str(index), f"Object {index}", "feature_region", "ready",
                                  depth=index % 2, description="Own <description> & text with more words to wrap.",
                                  coordinates=f"24x12 @ {index},20", entity_type="Область-признак")
                  for index in range(950))
    graph = ProjectGraph(nodes, tuple(ProjectGraphEdge("0", str(index), "hierarchy", f"edge-{index}")
                                     for index in range(1, 950)))
    view.set_graph(graph)
    qtbot.waitUntil(lambda: view._page_ready and view._rendered_graph == graph, timeout=15000)
    assert calls == []
    _js(qtbot, view, "window.pageIdentity = 'retained'")
    view.select_node("0")
    for button in widget.detail_buttons.values():
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: _js(qtbot, view, "document.querySelectorAll('.node-thumbnail').length") > 0, timeout=15000)
    qtbot.waitUntil(lambda: _js(qtbot, view, "Number(thumbnailPending)") == 0, timeout=15000)
    assert 0 < len(calls) < 30
    assert _js(qtbot, view, "window.pageIdentity") == "retained"
    assert _js(qtbot, view, "Number(Array.from(document.querySelectorAll('.edge')).every(edge => edge.getBBox().height <= (graphEl.clientHeight+202)/scale))") == 1
    assert _js(qtbot, view, "document.querySelector('.edge[data-id=\"edge-949\"]').getAttribute('marker-end') || ''") == ""
    assert _js(qtbot, view, "document.querySelector('.selected')?.dataset.id") == "0"
    assert _js(qtbot, view, "document.querySelectorAll('.node-description').length") > 0
    assert _js(qtbot, view, "document.querySelector('.node-description').textContent").startswith("Own <description> &")
    assert _js(qtbot, view, "document.querySelector('.node-coordinates').textContent") == "24x12 @ 0,20"
    assert _js(qtbot, view, "document.querySelector('.node-entity-type').textContent") == "Область-признак"
    assert _js(qtbot, view, "Number(Array.from(document.querySelectorAll('.thumbnail-status')).some(e => e.textContent.includes('Нет изображения')))")
    assert _js(qtbot, view, "thumbnails.get('0')") == "pending"
    other_calls = calls.count("2")
    pending.clear()
    widget.invalidate_thumbnail_nodes(["0"])
    qtbot.waitUntil(lambda: _js(qtbot, view, "String(thumbnails.get('0')).slice(0, 15)") == "data:image/png;", timeout=15000)
    assert calls.count("2") == other_calls
    before_target = calls.count("0")
    graph = replace(graph, nodes=tuple(replace(node, thumbnail_key="changed") if node.node_id == "0" else node
                                      for node in graph.nodes))
    view.set_graph(graph)
    qtbot.waitUntil(lambda: calls.count("0") > before_target)
    qtbot.waitUntil(lambda: _js(qtbot, view, "Number(thumbnailPending)") == 0)
    assert calls.count("2") == other_calls
    widget.grab().save(str(tmp_path / "graph-node-details.png"))
    before = len(calls)
    pending.add("0")
    ready_during_batch[0] = True
    widget.invalidate_thumbnails()
    qtbot.waitUntil(lambda: len(calls) > before)
    qtbot.waitUntil(lambda: _js(qtbot, view, "Number(thumbnailPending)") == 0)
    qtbot.waitUntil(lambda: _js(qtbot, view, "String(thumbnails.get('0')).slice(0, 15)") == "data:image/png;", timeout=15000)
    view.select_node("949")
    view.focus_selection()
    qtbot.waitUntil(lambda: "949" in calls, timeout=15000)
    assert _js(qtbot, view, "document.querySelector('.selected')?.dataset.id") == "949"
    widget.detail_buttons["thumbnails"].click()
    qtbot.waitUntil(lambda: _js(qtbot, view, "document.querySelectorAll('.node-thumbnail').length") == 0)
    assert not view._thumbnail_timer.isActive()
    assert _js(qtbot, view, "window.pageIdentity") == "retained"
    # Focus issued while the card dimensions are updating uses the committed
    # layout, rather than leaving the selected row at an old scroll position.
    view.select_node("400")
    widget.detail_buttons["thumbnails"].click()
    widget.detail_buttons["description"].click()
    view.focus_selection()
    qtbot.waitUntil(lambda: "400" in calls, timeout=15000)
    assert _js(qtbot, view, "document.querySelector('.selected')?.dataset.id") == "400"
    qtbot.waitUntil(lambda: _js(qtbot, view, "Number(thumbnailPending)") == 0)
    assert _js(qtbot, view, "document.querySelector('.edge[data-id=\"edge-400\"]').getAttribute('marker-end')") == "url(#edgeArrow)"
    # The clipped middle of a long edge keeps its real ID, pointer hit area
    # and selection route; clipping must not invent an arrow at the viewport.
    view.select_edge("edge-949")
    view.focus_selection()
    qtbot.waitUntil(lambda: _js(qtbot, view, "document.querySelector('.selected-edge')?.dataset.id") == "edge-949")
    position = json.loads(_js(qtbot, view, """JSON.stringify((() => {
      const edge = document.querySelector('.edge-hit[data-id="edge-949"]');
      const point = edge.getPointAtLength(edge.getTotalLength()/2).matrixTransform(edge.getScreenCTM());
      return {x:point.x,y:point.y,cursor:getComputedStyle(edge).cursor};
    })())"""))
    assert position["cursor"] == "pointer"
    selected_edges = []
    view.edge_selected.connect(selected_edges.append)
    qtbot.mouseClick(view._web.focusProxy() or view._web, Qt.MouseButton.LeftButton,
                    pos=QPoint(round(position["x"]), round(position["y"])))
    qtbot.waitUntil(lambda: selected_edges == ["edge-949"])
    # An unusually dense viewport must not evict/refetch visible thumbnails
    # forever once its bounded cache is full.
    assert _js(qtbot, view, """(() => {
      resetGraphThumbnails(); graphEl.scrollLeft = 0; graphEl.scrollTop = 0;
      graph.edges = [];
      graph.detailOptions.thumbnails = true;
      for (const node of graph.nodes) graph.positions[node.id] = {x:24, y:24};
      for (const node of graph.nodes.slice(0,192)) thumbnails.set(node.id, '');
      thumbnailBridge = {request: () => { throw new Error('cache churn'); }, cancel: () => {}};
      render(); return Number(thumbnailPending);
    })()""") == 0
    assert _js(qtbot, view, "thumbnails.size") == 192
    # A source worker capacity notification invalidates pending entries only.
    assert _js(qtbot, view, """(() => {
      thumbnails.clear(); thumbnails.set('0','pending'); thumbnails.set('1','');
      thumbnails.set('2','data:image/png;base64,ready'); thumbnailBridge=null;
      retryPendingGraphThumbnails();
      return JSON.stringify([...thumbnails.keys()]);
    })()""") == '["1","2"]'
