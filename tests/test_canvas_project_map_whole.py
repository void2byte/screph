"""The whole project map: the same places and names whatever frame is open and wherever the camera is."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF

from screen_selector.selector.application.canvas.project_map.model import (
    Link, Node, ProjectMap, Ref, Scene, View, VisibleNode,
)
from screen_selector.selector.application.canvas.project_map.whole import NODE_LIMIT, whole_scene
from screen_selector.selector.ui.canvas.project_map.layout import Item, Request, layout
from tests.test_canvas_project_map_drawing import stand  # noqa: F401


def _frame(n):
    return Ref("frame", f"asset{n}@rev:0")


def _clip(n):
    return Ref("clip", f"clip{n}")


def _project(count):
    """Clips of two frames each, one after another in time."""
    frames = [_frame(n) for n in range(count)]
    clips = [_clip(n) for n in range(count // 2)]
    links = [Link("in_clip", frame, clips[n // 2], index=n) for n, frame in enumerate(frames)]
    links += [Link("next_clip", first, second) for first, second in zip(clips, clips[1:])]
    return ProjectMap({ref: Node(ref) for ref in (*frames, *clips)}, tuple(links))


def _request(count, memory=(), extra=0):
    items = [Item(("clip", n), "clip", time=10 * n) for n in range(count)]
    edges = []
    for n in range(count):
        for k in range(3 + (extra if n == 0 else 0)):
            edges.append((len(items), n))
            items.append(Item(("frame", n, k), "frame", size=(1.0, 0.56), order=10 * n + k))
    return Request(tuple(items), tuple(edges), 0, dict(memory), "clouds", parts=True)


def test_the_whole_scene_holds_every_node_within_the_filters():
    graph = _project(8)
    scene = whole_scene(graph, View(hops=1, limit=8))
    assert {row.node.ref for row in scene.nodes} == set(graph.nodes) and not scene.truncated
    assert not {row.depth for row in scene.nodes} - {0.0}
    frames = whole_scene(graph, View(hidden_nodes=frozenset({"clip"})))
    assert {row.node.ref.kind for row in frames.nodes} == {"frame"}


def test_a_project_past_the_limit_is_cut_and_says_so():
    scene = whole_scene(_project(2 * NODE_LIMIT), View())
    assert scene.truncated and len(scene.nodes) == NODE_LIMIT


def test_a_new_frame_finds_room_and_nothing_else_moves():
    before = layout(_request(6))
    after = layout(_request(6, before, extra=1))
    assert {key: after[key] for key in before} == pytest.approx(before)
    x, y = after[("frame", 0, 3)]
    assert all(abs(x - px) > 0.5 or abs(y - py) > 0.28 for key, (px, py) in before.items() if key[0] == "frame")


def test_parts_of_a_project_stand_in_the_order_of_time():
    places = layout(_request(4))
    assert [places[("clip", n)][0] for n in range(2)] == sorted(places[("clip", n)][0] for n in range(2))
    boxes = []
    for n in range(4):
        xs, ys = zip(*(places[("frame", n, k)] for k in range(3)))
        boxes.append((min(xs) - 0.5, min(ys) - 0.28, max(xs) + 0.5, max(ys) + 0.28))
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]


def test_camera_pointer_and_another_frame_change_nothing_on_the_whole_map(stand, monkeypatch):  # noqa: F811
    layer = stand.display([stand.current], ())
    owner = layer.owner
    graph = _project(24)
    nodes = [*graph.nodes, stand.current]
    scene = Scene(None, tuple(VisibleNode(Node(ref), 0, 0.0) for ref in nodes),
                  whole_scene(graph, View()).links, False, ())
    monkeypatch.setattr(owner, "whole_scene", lambda **_: scene, raising=False)
    look = layer.appearance
    try:
        layer.set_appearance(replace(look, extent="whole", clips="nodes"))
        stand.qtbot.waitUntil(lambda: layer._whole and set(layer._target) == set(nodes) and not layer._moving(),
                              timeout=30000)
        layer.fit_all(remember=False)
        stand.qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
        layer.repaint()
        assert not [(ref, other) for ref, title in layer._title_hits.items() for other, dot in layer._dots.items()
                    if title.contains(dot) and ref != other]
        places, origin = dict(layer._target), layer._camera()[1]
        names = {ref: title.topLeft() - origin for ref, title in layer._title_hits.items()}
        renders = layer.renders
        layer._hover, layer._selected = _frame(3), _clip(5)
        layer.repaint()
        layer._centre = layer._centre + QPointF(30 / layer._scale, 0)   # a third of the way to the edge
        layer.repaint()
        assert (layer.renders, set(layer._paint_errors)) == (renders, set())
        monkeypatch.setattr(type(owner), "current", property(lambda self: _frame(7)))
        layer.refresh()
        layer.repaint()
        origin = layer._camera()[1]
        assert layer._target == places
        moved = {ref: title.topLeft() - origin for ref, title in layer._title_hits.items() if ref in names}
        common = [ref for ref in moved if ref not in (stand.current, _frame(7))]
        assert common and all((moved[ref] - names[ref]).manhattanLength() < 0.01 for ref in common)
    finally:
        layer._hover = layer._selected = None
        layer.set_appearance(look)


def test_hidden_methods_come_back_to_their_places_on_the_whole_map(stand, monkeypatch):  # noqa: F811
    layer = stand.display([stand.current], ())
    graph, method = _project(8), Ref("method", "Color")
    used = [Ref("cv_binding", "single_method:Color", _frame(n).id) for n in (0, 5)]
    links = (*whole_scene(graph, View()).links, *(Link("bound_to", _frame(n), node) for n, node in zip((0, 5), used)),
             *(Link("uses", node, method) for node in used))
    graph = ProjectMap({**graph.nodes, **{ref: Node(ref) for ref in (*used, method)}}, links)
    scenes = [whole_scene(graph, View(hidden_nodes=frozenset(hidden)))
              for hidden in ((), ("method", "cv_binding"), ())]
    look = layer.appearance
    try:
        layer.set_appearance(replace(look, extent="whole", clips="nodes"))
        places = []
        for scene in scenes:
            monkeypatch.setattr(layer.owner, "whole_scene", lambda scene=scene, **_: scene, raising=False)
            layer._rebuild()
            stand.qtbot.waitUntil(lambda: layer._whole and set(layer._target) == {row.node.ref for row in scene.nodes}
                                  and not layer._moving(), timeout=30000)
            places.append({ref: (round(x, 6), round(y, 6)) for ref, (x, y) in layer._target.items()})
        assert method not in places[1] and places[2] == places[0]
    finally:
        layer.set_appearance(look)
