from itertools import combinations

import pytest
from PySide6.QtCore import QPoint, QRectF, Qt

from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.graph_layout import dependency_layout
from screen_selector.cv.pipeline.method_graph_ui.method_graph_view import CVMethodGraphViewWidget
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, new_graph_edge


def test_dependency_layout_separates_wide_branches_and_preserves_locked_nodes():
    graph = GraphSpec(
        nodes=[build_graph_node(kind, node_id=key) for key, kind in (
            ("source", "source_image"), ("gray", "preprocess_grayscale"),
            ("blur", "preprocess_gaussian_blur"), ("result", "result_output"),
            ("locked", "preprocess_gamma"),
        )],
        edges=[new_graph_edge("source", "image", "gray", "image"),
               new_graph_edge("source", "image", "blur", "image"),
               new_graph_edge("gray", "image", "result", "image")],
    )
    graph.nodes[-1].position = (40.0, 40.0)
    sizes = {node.id: (340.0, 220.0) for node in graph.nodes}
    sizes["gray"] = (520.0, 360.0)
    positions = dependency_layout(
        graph, ["source", "gray", "blur", "result", "locked"], sizes, {"locked"},
        horizontal_spacing=100.0, vertical_spacing=100.0,
    )
    assert "locked" not in positions
    assert graph.nodes[-1].position == (40.0, 40.0)
    positions["locked"] = graph.nodes[-1].position
    rectangles = {key: QRectF(*position, *sizes[key]) for key, position in positions.items()}
    for first, second in combinations(rectangles.values(), 2):
        assert not first.intersects(second)
    for edge in graph.edges:
        assert rectangles[edge.source_node_id].right() < rectangles[edge.target_node_id].left()


def test_layout_includes_nodes_left_out_of_topological_order():
    graph = GraphSpec(nodes=[build_graph_node("preprocess_gamma", node_id=key) for key in ("a", "b")])
    graph.edges = [new_graph_edge("a", "image", "b", "image"), new_graph_edge("b", "image", "a", "image")]
    positions = dependency_layout(
        graph, [], {"a": (300, 180), "b": (300, 180)}, set(),
        horizontal_spacing=400, vertical_spacing=240,
    )
    assert set(positions) == {"a", "b"}
    assert positions["a"] != positions["b"]


@pytest.mark.parametrize("size", [(1100, 700), (640, 480)])
def test_minimap_stays_inside_bottom_of_canvas_after_resize(qtbot, size):
    widget = CVMethodGraphViewWidget()
    qtbot.addWidget(widget)
    widget.resize(*size)
    widget.show()
    qtbot.waitUntil(lambda: widget.isVisible())
    assert widget.minimap.y() > widget.height() / 2
    assert widget.rect().contains(widget.minimap.geometry())
    assert widget.rect().contains(widget.minimap_toggle_button.geometry())
    widget.resize(size[0] - 80, size[1] - 40)
    assert widget.minimap.geometry().bottom() <= widget.height() - 20


@pytest.mark.parametrize("pan_button", [Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton])
def test_pan_moves_viewport_without_editing_nodes(qtbot, pan_button):
    widget = CVMethodGraphViewWidget()
    qtbot.addWidget(widget)
    widget.set_graph_spec(GraphSpec(nodes=[build_graph_node("source_image", node_id="source")]))
    widget.resize(700, 500)
    widget.show()
    view = widget.view
    view.setSceneRect(QRectF(-1000, -1000, 3000, 3000))
    view.centerOn(200, 200)
    view.setFocus()
    node_position = widget._node_items["source"].pos()
    changes = []
    widget.changed.connect(lambda: changes.append(True))
    start_scroll = view.horizontalScrollBar().value()
    if pan_button == Qt.MouseButton.LeftButton:
        qtbot.keyPress(view, Qt.Key.Key_Space)
    qtbot.mousePress(view.viewport(), pan_button, pos=QPoint(170, 170))
    qtbot.mouseMove(view.viewport(), pos=QPoint(230, 190))
    qtbot.mouseRelease(view.viewport(), pan_button, pos=QPoint(230, 190))
    if pan_button == Qt.MouseButton.LeftButton:
        qtbot.keyRelease(view, Qt.Key.Key_Space)
    assert view.horizontalScrollBar().value() < start_scroll
    assert widget._node_items["source"].pos() == node_position
    assert not changes
    assert view._pan_position is None
    assert not view._space_pan
