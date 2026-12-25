"""Collision settlement is layout-only and belongs to one user gesture."""

from copy import deepcopy
from random import Random
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from screen_selector.cv.pipeline.method_graph_ui.graph_layout import nearest_free_translation
from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
from screen_selector.cv.pipeline.method_graph_ui.method_graph_view import CVMethodGraphViewWidget
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, new_graph_node, graph_spec_semantic_digest
from screen_selector.cv.pipeline.method_graph_ui.comment_frames import add_comment_frame, get_comment_frames, update_comment_frame
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.clipboard import build_selection_clipboard_package
from screen_selector.cv.pipeline.method_graph_ui.models import new_graph_edge, serialize_graph_spec, set_graph_node_layout_size


def _payload(spec):
    payload = serialize_graph_spec(spec)
    payload.pop("revision", None)
    return payload


def _assert_single_undo(host, before, count):
    after = host.get_graph_spec()
    assert len(host._history.entries()) == count + 1
    host._undo_history()
    assert _payload(host.get_graph_spec()) == _payload(before)
    host._redo_history()
    assert _payload(host.get_graph_spec()) == _payload(after)


def _arrangement_host(qtbot, *, vertical=False, cramped=False):
    host = AdvancedCVMethodFlowHost()
    qtbot.addWidget(host)
    positions = [(8, 8), (80 if cramped else 380, 45), (160 if cramped else 950, 25)]
    sizes = [(250, 135), (410, 195), (300, 165)]
    nodes = []
    for index, (position, size) in enumerate(zip(positions, sizes)):
        if vertical:
            position = position[::-1]
        node = build_graph_node("threshold", node_id=str(index), position=position)
        set_graph_node_layout_size(node, size)
        nodes.append(node)
    blocker = build_graph_node("threshold", node_id="locked", position=(8, 8), metadata={"locked": True})
    set_graph_node_layout_size(blocker, (550, 230))
    nodes.append(blocker)
    host.hydrate_graph_spec(GraphSpec(nodes=nodes))
    host.graph_view._snap_to_grid = True
    host.graph_view.select_nodes([node.id for node in nodes])
    return host


@pytest.mark.parametrize("mode", ["left", "top", "center_x", "center_y"])
def test_alignment_preserves_actual_axis_and_packs_other_axis_around_locked_nodes(qtbot, mode):
    host = _arrangement_host(qtbot, vertical=mode in {"top", "center_y"})
    before = host.get_graph_spec()
    count = len(host._history.entries())
    layout_events, semantic_events = [], []
    host.layoutChanged.connect(lambda: layout_events.append(True))
    host.changed.connect(lambda: semantic_events.append(True))
    host._align_selected_nodes(mode)
    after = host.get_graph_spec()
    rects = [host.graph_view._node_items[str(index)].sceneBoundingRect() for index in range(3)]
    values = [getattr(rect, {"left": "left", "top": "top"}.get(mode, "center"))() for rect in rects]
    if mode.startswith("center"):
        values = [value.x() if mode == "center_x" else value.y() for value in values]
    assert values == pytest.approx([values[0]] * 3)
    assert all(_clear([rect], rects[index+1:]) for index, rect in enumerate(rects))
    assert _clear(rects, [host.graph_view._node_items["locked"].sceneBoundingRect()])
    assert after.nodes[-1].position == before.nodes[-1].position
    assert graph_spec_semantic_digest(after) == graph_spec_semantic_digest(before)
    assert after.revision.layout == before.revision.layout + 1
    assert layout_events == [True] and semantic_events == []
    for node in after.nodes:
        item = host.graph_view._node_items[node.id]
        assert node.position == item.pos().toTuple()
        assert item.sceneBoundingRect().left() >= 8 and item.sceneBoundingRect().top() >= 8
    _assert_single_undo(host, before, count)


@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("cramped", [False, True])
def test_distribution_uses_equal_real_gaps_and_expands_insufficient_span(qtbot, axis, cramped):
    host = _arrangement_host(qtbot, vertical=axis == "y", cramped=cramped)
    before = host.get_graph_spec()
    count = len(host._history.entries())
    host._distribute_selected_nodes(axis)
    after = host.get_graph_spec()
    rects = [host.graph_view._node_items[str(index)].sceneBoundingRect() for index in range(3)]
    gaps = [(b.left() - a.right()) if axis == "x" else (b.top() - a.bottom())
            for a, b in zip(rects, rects[1:])]
    assert gaps[0] == pytest.approx(gaps[1])
    assert gaps[0] >= 20 - 1e-8
    if cramped:
        assert gaps[0] == pytest.approx(20)
    assert _clear(rects, [host.graph_view._node_items["locked"].sceneBoundingRect()])
    assert after.nodes[-1].position == before.nodes[-1].position
    assert graph_spec_semantic_digest(after) == graph_spec_semantic_digest(before)
    assert after.revision.layout == before.revision.layout + 1
    assert all(host.graph_view.scene.sceneRect().contains(rect) for rect in rects)
    _assert_single_undo(host, before, count)


def _fragment_host(qtbot):
    host = AdvancedCVMethodFlowHost()
    qtbot.addWidget(host)
    first = build_graph_node("preprocess_grayscale", node_id="first", position=(80, 80), metadata={"locked": True})
    second = build_graph_node("preprocess_gaussian_blur", node_id="second", position=(520, 80))
    set_graph_node_layout_size(first, (330, 170))
    set_graph_node_layout_size(second, (430, 200))
    edge = new_graph_edge(first.id, "image", second.id, "image")
    spec = GraphSpec(nodes=[first, second], edges=[edge])
    frame = add_comment_frame(spec, title="Copied frame", position=(40, 40), size=(970, 280)).frame
    update_comment_frame(spec, frame.id, metadata={"locked": True})
    host.hydrate_graph_spec(spec)
    return host, frame.id


def _assert_fragment_placement(host, before, original_nodes):
    after = host.get_graph_spec()
    old_ids = {node.id for node in before.nodes}
    new_nodes = [node for node in after.nodes if node.id not in old_ids]
    assert len(new_nodes) == len(original_nodes)
    source_by_type = {node.node_type: node for node in original_nodes}
    translations = [(node.position[0] - source.position[0], node.position[1] - source.position[1])
                    for node in new_nodes for source in [source_by_type[node.node_type]]]
    assert translations == [translations[0]] * len(translations)
    items = host.graph_view._node_items
    assert _clear([items[node.id].sceneBoundingRect() for node in new_nodes],
                  [items[key].sceneBoundingRect() for key in old_ids])
    assert [node.position for node in after.nodes if node.id in old_ids] == [node.position for node in before.nodes]
    assert all(items[node.id].pos().toTuple() == node.position for node in new_nodes)
    return new_nodes, translations[0]


def test_duplicate_places_locked_copies_rigidly_and_commits_once(qtbot):
    host, _ = _fragment_host(qtbot)
    before = host.get_graph_spec()
    count = len(host._history.entries())
    host.graph_view.select_nodes([node.id for node in before.nodes])
    host._duplicate_selected_nodes()
    new_nodes, _ = _assert_fragment_placement(host, before, before.nodes)
    for node in new_nodes:
        source = next(source for source in before.nodes if source.node_type == node.node_type)
        assert (node.params, node.inputs, node.outputs, node.metadata) == (source.params, source.inputs, source.outputs, source.metadata)
    assert len(host.get_graph_spec().edges) == 2
    _assert_single_undo(host, before, count)


def test_paste_places_entire_locked_fragment_and_frame_at_boundary_in_one_commit(qtbot):
    host, frame_id = _fragment_host(qtbot)
    before = host.get_graph_spec()
    count = len(host._history.entries())
    package = build_selection_clipboard_package(before, node_ids=[node.id for node in before.nodes], frame_ids=[frame_id])
    assert host._apply_graph_package(package, scene_pos=QPointF(-100, -60), history_message="Paste test", status_message="")
    new_nodes, delta = _assert_fragment_placement(host, before, before.nodes)
    new_frame = next(frame for frame in get_comment_frames(host.get_graph_spec()) if frame.id != frame_id)
    old_frame = get_comment_frames(before)[0]
    assert new_frame.position == (old_frame.position[0] + delta[0], old_frame.position[1] + delta[1])
    assert min(new_frame.position) >= 8
    assert new_frame.metadata == old_frame.metadata
    assert next(node for node in new_nodes if node.node_type == "preprocess_grayscale").metadata["locked"] is True
    assert len(host.get_graph_spec().edges) == 2
    _assert_single_undo(host, before, count)


def test_snippet_uses_same_rigid_placement_before_one_commit(qtbot):
    from screen_selector.cv.pipeline.method_graph_ui.snippets import build_method_flow_snippet_package
    host, _ = _fragment_host(qtbot)
    before = host.get_graph_spec()
    count = len(host._history.entries())
    package = build_method_flow_snippet_package("preprocess_stable_contours")
    host._insert_snippet("preprocess_stable_contours", scene_pos=QPointF(80, 80))
    _assert_fragment_placement(host, before, package.nodes)
    _assert_single_undo(host, before, count)


def _node(node_id, position, *, locked=False):
    return new_graph_node("source", node_id=node_id, title=node_id, position=position,
                          metadata={"locked": locked})


def _clear(rects, obstacles):
    return all(not rect.adjusted(-20, -20, 20, 20).intersects(other)
               for rect in rects for other in obstacles)


@pytest.mark.parametrize("grid", [0, 20])
@pytest.mark.parametrize("minimum", [(0, 0), (-100, -100)])
def test_nearest_free_position_matches_independent_lattice_oracle(grid, minimum):
    random = Random(314)
    for _ in range(30):
        moving = [QRectF(40, 40, 40, 40)]
        obstacles = [QRectF(random.randrange(0, 9) * 20, random.randrange(0, 9) * 20, 40, 40)
                     for _ in range(6)]
        dx, dy = nearest_free_translation(moving, obstacles, minimum_translation=minimum, grid=grid)
        oracle = min(x*x + y*y for x in range(minimum[0], 261, 20) for y in range(minimum[1], 261, 20)
                     if _clear([moving[0].translated(x, y)], obstacles))
        assert dx*dx + dy*dy == oracle
        assert _clear([moving[0].translated(dx, dy)], obstacles)
        assert nearest_free_translation([moving[0].translated(dx, dy)], obstacles,
                                        minimum_translation=(minimum[0] - dx, minimum[1] - dy), grid=grid) == (0, 0)


def test_nearest_free_position_uses_diagonal_gap_and_workspace_boundary():
    moving = [QRectF(8, 8, 100, 100)]
    obstacles = [QRectF(8, 8, 100, 40), QRectF(8, 68, 40, 180)]
    assert nearest_free_translation(moving, obstacles) == (60, 60)
    assert nearest_free_translation(moving, obstacles, grid=40) == (80, 80)


def _drag(widget, item, target):
    view = widget.view
    start = view.mapFromScene(item.mapToScene(QPointF(60, 16)))
    end = view.mapFromScene(QPointF(*target) + QPointF(60, 16))
    QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(view.viewport().mapToGlobal(end)),
                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(view.viewport(), move)
    QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)


def test_mouse_drop_settles_only_moved_card_and_preserves_zoom(qtbot):
    widget = CVMethodGraphViewWidget()
    qtbot.addWidget(widget)
    widget.resize(1000, 680)
    widget.set_minimap_visibility(False)
    spec = GraphSpec(nodes=[_node("moving", (40, 40)), _node("fixed", (430, 40), locked=True)])
    widget.set_graph_spec(spec)
    widget.show()
    widget.view.scale(0.85, 0.85)
    qtbot.waitExposed(widget)
    before = graph_spec_semantic_digest(spec)
    commits = []
    widget.nodeMoveCommitted.connect(commits.append)
    fixed = widget._node_items["fixed"]
    fixed_position = fixed.pos()
    _drag(widget, widget._node_items["moving"], (420, 40))
    moved = widget._node_items["moving"]
    assert commits == [["moving"]]
    assert _clear([moved.sceneBoundingRect()], [fixed.sceneBoundingRect()])
    assert fixed.pos() == fixed_position
    assert graph_spec_semantic_digest(spec) == before
    assert widget.view.transform().m11() == pytest.approx(0.85)
    assert spec.nodes[0].position == (moved.pos().x(), moved.pos().y())
    assert widget.scene.sceneRect().contains(moved.sceneBoundingRect())


def test_selection_settles_rigidly_with_comment_frame_and_ignores_locked_selection(qtbot):
    widget = CVMethodGraphViewWidget()
    qtbot.addWidget(widget)
    spec = GraphSpec(nodes=[_node("one", (40, 40)), _node("two", (40, 230)),
                            _node("locked", (440, 40), locked=True)])
    frame = add_comment_frame(spec, title="Group", position=(20, 20)).frame
    widget.set_graph_spec(spec)
    widget._settling_nodes = True
    for key in ("one", "two"):
        widget._node_items[key].moveBy(390, 0)
    widget._comment_frame_items[frame.id].moveBy(390, 0)
    widget._settling_nodes = False
    items = [widget._node_items[key] for key in ("one", "two")]
    old = [item.pos() for item in items]
    old_frame = widget._comment_frame_items[frame.id].pos()
    widget._settle_node_positions(["one", "two", "locked"], [frame.id])
    delta = items[0].pos() - old[0]
    assert items[1].pos() - old[1] == delta
    assert widget._comment_frame_items[frame.id].pos() - old_frame == delta
    assert get_comment_frames(spec)[0].position == tuple((old_frame + delta).toTuple())
    assert widget._node_items["locked"].pos() == QPointF(440, 40)
    assert _clear([item.sceneBoundingRect() for item in items], [widget._node_items["locked"].sceneBoundingRect()])


def test_resize_settles_using_actual_new_bounds_in_one_commit(qtbot):
    widget = CVMethodGraphViewWidget()
    qtbot.addWidget(widget)
    spec = GraphSpec(nodes=[_node("resize", (40, 40)), _node("fixed", (430, 40))])
    widget.set_graph_spec(spec)
    item = widget._node_items["resize"]
    widget._resize_node_drag = {"item": item, "node_id": "resize", "start_size": (item.width, item.total_height)}
    item.set_size(520, item.total_height)
    commits = []
    widget.nodeResizeCommitted.connect(commits.append)
    widget._finish_node_resize_from_event(SimpleNamespace(accept=lambda: None))
    assert commits == [["resize"]]
    assert _clear([item.sceneBoundingRect()], [widget._node_items["fixed"].sceneBoundingRect()])


def test_collision_correction_undo_redo_is_one_layout_revision(qtbot):
    host = AdvancedCVMethodFlowHost()
    qtbot.addWidget(host)
    view = host.graph_view
    view.auto_layout()
    host._on_graph_view_nodes_moved([node.id for node in view.get_graph_spec().nodes])
    before = host.get_graph_spec()
    moving, fixed = list(view._node_items.values())[:2]
    view._move_tracking = {f"node:{moving.node.id}": ("node", moving.node.position)}
    moving.setPos(fixed.pos())
    events = []
    host.layoutChanged.connect(lambda: events.append(True))
    view._finish_move_tracking_from_event(None)
    after = host.get_graph_spec()
    assert events == [True]
    assert after.revision.semantic == before.revision.semantic
    assert after.revision.layout == before.revision.layout + 1
    assert graph_spec_semantic_digest(after) == graph_spec_semantic_digest(before)
    host._undo_history()
    assert [node.position for node in host.get_graph_spec().nodes] == [node.position for node in before.nodes]
    host._redo_history()
    assert [node.position for node in host.get_graph_spec().nodes] == [node.position for node in after.nodes]


def test_add_node_at_occupied_position_settles_before_history_commit(qtbot):
    host = AdvancedCVMethodFlowHost()
    qtbot.addWidget(host)
    host.graph_view.auto_layout()
    host._on_graph_view_nodes_moved([node.id for node in host.graph_view.get_graph_spec().nodes])
    before = deepcopy(host.get_graph_spec())
    host._add_node_type("threshold", position=before.nodes[0].position)
    after = host.get_graph_spec()
    added = set(node.id for node in after.nodes) - set(node.id for node in before.nodes)
    assert len(added) == 1
    items = host.graph_view._node_items
    new_id = added.pop()
    assert _clear([items[new_id].sceneBoundingRect()], [item.sceneBoundingRect() for key, item in items.items() if key != new_id])
    assert [node.position for node in after.nodes if node.id != new_id] == [node.position for node in before.nodes]
    host._undo_history()
    assert [node.id for node in host.get_graph_spec().nodes] == [node.id for node in before.nodes]
