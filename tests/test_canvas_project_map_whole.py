"""The whole project map: the same places and names whatever frame is open and wherever the camera is."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt

from screen_selector.selector.application.canvas.project_map.model import (
    Link, Node, ProjectMap, Ref, Scene, View, VisibleNode,
)
from screen_selector.selector.application.canvas.project_map.whole import NODE_LIMIT, whole_scene
from screen_selector.selector.ui.canvas.project_map.layout import Item, Request, layout
from tests.canvas_project_map_stand import _wheel
from tests.test_canvas_project_map_drawing import _place, stand  # noqa: F401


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


def test_dense_overview_keeps_enabled_links_and_hits_without_a_hover(stand, monkeypatch):  # noqa: F811
    layer = stand.display([stand.current], ())
    frames = [_frame(i) for i in range(27)]
    edges = tuple(Link("hierarchy", a, b) for n, a in enumerate(frames) for b in frames[n + 1:])
    nodes = tuple(VisibleNode(Node(ref), 0, 0.0) for ref in frames)
    scene = Scene(None, nodes, edges, False, ())
    monkeypatch.setattr(layer.owner, "whole_scene", lambda **_: scene, raising=False)
    look = layer.appearance
    try:
        layer.set_appearance(replace(look, extent="whole", clips="nodes"))
        stand.qtbot.waitUntil(lambda: layer._whole and set(layer._target) == set(frames)
                              and not layer._moving(), timeout=30000)
        stand.look(frames[0], scale=24)
        assert len(layer.drawing.groups) == len(edges) and not layer._paint_errors
        path, pair, _ = layer.drawing.groups[0]
        hits = layer._links_at(path.pointAtPercent(0.5))
        assert any({link.source, link.target} == pair for link in hits)
        assert not layer.drawing.signals
        # The bulk overview pass must meet each title and card at the same
        # coordinates as the single stroke used to highlight a relation.
        for shape in ("arcs", "straight"):
            layer.appearance = replace(layer.appearance, link_shape=shape, curvature=1.6)
            layer._redraw()
            layer.repaint()
            anchors = layer.drawing.drawn[2]
            assert len(layer.drawing.groups) == len(edges)
            for path, _, link in layer.drawing.groups:
                first, last = anchors[layer._ix[link.source]], anchors[layer._ix[link.target]]
                reference, _, _ = layer._curve(first.center(), last.center(), first, last, 0.0)
                for t in (0.0, 0.5, 1.0):
                    assert (path.pointAtPercent(t) - reference.pointAtPercent(t)).manhattanLength() < 1e-5
        # A dense hover finishes across paints. Repainting an unchanged
        # marker must neither restroke the paths nor multiply the hits.
        layer._hover = frames[0]
        layer.repaint()
        stand.qtbot.waitUntil(lambda: layer._accent_links is not None and layer._accent_links.steps is None)
        entry = layer._accent_links
        pixels = entry.image.cacheKey()
        layer.repaint()
        assert len(entry.hits) == 26 and layer.drawing.accent_groups == entry.hits
        assert layer._accent_links is entry and entry.image.cacheKey() == pixels
        layer._hover = frames[-1]
        layer.repaint()
        assert layer._accent_links is not entry
        assert all(frames[-1] in pair for _, pair, link in layer.drawing.accent_groups)
        layer._hover = None
        layer.repaint()
        assert layer._accent_links is None and not layer.drawing.accent_groups
        # Fine wheel input is synchronous. Reuse the picture throughout the
        # gesture and sharpen once it settles, even with hundreds of links.
        renders = layer.renders
        for _ in range(5):
            _wheel(layer, QPointF(layer.rect().center()), 12)
            layer.repaint()
        assert layer.renders == renders
        stand.qtbot.waitUntil(lambda: layer.renders > renders)
        assert layer._cache[1] == pytest.approx(layer._scale)
    finally:
        layer.set_appearance(look)


@pytest.fixture
def node_levels(stand, monkeypatch):  # noqa: F811
    layer = stand.display([stand.current], ())
    frames = [_frame(i) for i in range(12)]
    links = tuple(Link("next_frame", a, b) for a, b in zip(frames, frames[1:]))
    scene = Scene(None, tuple(VisibleNode(Node(ref), 0, 0.0) for ref in frames), links, False, ())
    monkeypatch.setattr(layer.owner, "whole_scene", lambda **_: scene, raising=False)
    look = layer.appearance
    try:
        layer.set_appearance(replace(look, extent="whole", clips="nodes"))
        stand.qtbot.waitUntil(lambda: layer._whole and set(layer._target) == set(frames)
                              and not layer._moving(), timeout=30000)
        # The whole-map zoom floor depends on the pane size. Keep both 120
        # and its lower neighbour reachable even on a large desktop.
        spacing = max(2.0, layer.width() / (60 * (len(frames) - 1)))
        _place(layer, {frame: (i * spacing, 0.0) for i, frame in enumerate(frames)})
        assert layer._min_free_scale() <= 60
        stand.look(frames[5], scale=120)
        yield layer, frames[5]
    finally:
        layer.set_appearance(look)


def test_reversing_near_a_level_reuses_it_without_moving_the_anchor(node_levels, qtbot):
    layer, _ = node_levels
    wheel = layer._free_wheel
    anchor = QPointF(layer.rect().center()) + QPointF(21, 0)
    start = layer._scale
    point = (anchor - layer._camera()[1]) / start
    for direction in (120, -120):
        _wheel(layer, anchor, direction)
        _wheel(layer, anchor, -direction)
        assert not wheel.running and wheel.target == pytest.approx(start)
        _wheel(layer, anchor, direction)
        wheel._animation.setCurrentTime(35)
        _wheel(layer, anchor, -direction)
        assert wheel.target == pytest.approx(start)
        qtbot.waitUntil(lambda: not layer._moving())
    _wheel(layer, anchor, 120)
    wheel._animation.setCurrentTime(int(wheel._animation.duration() * 0.8))
    visible = layer._scale
    assert 1.75 * start < visible < 2 * start
    _wheel(layer, anchor, -120)
    assert wheel.target == start and layer._scale == pytest.approx(visible)
    qtbot.waitUntil(lambda: not layer._moving())
    assert ((anchor - layer._camera()[1]) / layer._scale - point).manhattanLength() < 1e-6
    # A fine wheel delta is never rounded to the nearest whole step.
    _wheel(layer, anchor, 12)
    assert layer._scale == pytest.approx(start * 2 ** 0.1)
    qtbot.waitUntil(lambda: not layer._moving())
    # Reverse a multi-notch burst between two levels. The second notch
    # extends the new target, not the interrupted animation's destination.
    base = layer._scale
    _wheel(layer, anchor, 240)
    wheel._animation.setCurrentTime(int(wheel._animation.duration() * 0.31))
    assert 1.45 * base < layer._scale < 1.68 * base
    _wheel(layer, anchor, -120)
    assert wheel.target == pytest.approx(base)
    _wheel(layer, anchor, -120)
    assert wheel.target == pytest.approx(layer._clamp_free(base / 2))
    qtbot.waitUntil(lambda: not layer._moving())
    _wheel(layer, anchor, -1200)
    qtbot.waitUntil(lambda: not layer._moving())
    assert layer._scale == pytest.approx(layer._min_free_scale())


def test_a_burst_keeps_interrupted_levels_until_the_wheel_picks_a_destination(node_levels, qtbot):
    layer, _ = node_levels
    wheel = layer._free_wheel
    anchor = QPointF(layer.rect().center())
    levels = layer._neighbours.levels
    qtbot.waitUntil(lambda: 240 in levels and levels[240].ready)
    prepared = levels[240]
    _wheel(layer, anchor, 120)
    assert layer._sheet_job is prepared
    wheel._animation.setCurrentTime(55)
    _wheel(layer, anchor, 120)
    wheel._animation.setCurrentTime(45)
    layer.repaint()
    assert layer._sheet_job is None and levels[240] is prepared
    _wheel(layer, anchor, -120)
    qtbot.waitUntil(lambda: not layer._moving())
    assert layer._cache[1] == wheel.target
    assert not layer._paint_errors


def test_reversals_can_resume_an_unfinished_neighbour(node_levels, qtbot):
    layer, _ = node_levels
    wheel = layer._free_wheel
    anchor = QPointF(layer.rect().center())
    layer._neighbours.clear()
    _wheel(layer, anchor, 120)
    started = layer._sheet_job
    assert started is not None and not started.ready
    wheel._animation.setCurrentTime(35)
    _wheel(layer, anchor, -120)
    assert layer._neighbours.levels[240] is started and started.painter.isActive()
    wheel._animation.setCurrentTime(35)
    _wheel(layer, anchor, 120)
    assert layer._sheet_job is started
    qtbot.waitUntil(lambda: not layer._moving())
    assert layer.drawing is started.drawing and not started.painter.isActive()
    assert not layer._paint_errors

    # Start another turn while the front buffer is still from the old
    # geometry. The partially painted destination belongs to the new one.
    layer._geometry_epoch += 1
    layer._redraw()
    layer.repaint()
    _wheel(layer, anchor, -120)
    fresh = layer._sheet_job
    assert fresh.key == layer._content_key()
    wheel._animation.setCurrentTime(35)
    _wheel(layer, anchor, 120)
    wheel._animation.setCurrentTime(35)
    _wheel(layer, anchor, -120)
    assert layer._sheet_job is fresh
    qtbot.waitUntil(lambda: not layer._moving())
    assert layer.drawing is fresh.drawing and not fresh.painter.isActive()


def test_wheel_immediately_after_a_node_move_publishes_matching_hit_regions(node_levels, qtbot):
    layer, frame = node_levels
    anchor = QPointF(layer.rect().center())
    front, hits = layer._cache, layer.drawing
    i = layer._ix[frame]
    x, y = layer._p[i]
    layer._target[frame] = layer._target_list[i] = layer._p[i] = x + 0.2, y - 0.1
    layer._geometry_epoch += 1
    layer._redraw()
    layer.repaint()
    assert layer._cache is front and layer.drawing is hits
    interrupted = layer._sheet_job
    assert interrupted is not None and interrupted.drawing is not hits
    _wheel(layer, anchor, 120)
    assert layer._sheet_job is not interrupted and not interrupted.painter.isActive()
    qtbot.waitUntil(lambda: not layer._moving())
    assert layer._cache[1] == 240
    card = layer._on_screen(layer.drawing.cards[frame])
    assert (card.center() - layer._screen_rect(frame).center()).manhattanLength() < 0.01
    assert layer._node_at(card.center()) == frame
    # A second move at the same scale must also replace the projection.
    before = layer.drawing
    grab = card.center().toPoint()
    drop = grab + QPoint(-42, 24)
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=grab)
    qtbot.mouseMove(layer, pos=drop)
    layer.repaint()
    assert layer.drawing is before
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=drop)
    layer.repaint()
    assert frame in layer._dropped
    qtbot.waitUntil(lambda: layer.drawing is not before and not layer._moving())
    card = layer._on_screen(layer.drawing.cards[frame])
    assert (card.center().toPoint() - drop).manhattanLength() <= 1
    assert not layer._dropped
    assert (card.center() - layer._screen_rect(frame).center()).manhattanLength() < 0.01
    assert layer._node_at(card.center()) == frame
    assert not layer._paint_errors


def test_adjacent_node_levels_follow_the_actual_pivot_and_are_invalidated(node_levels, stand, monkeypatch):  # noqa: F811
    layer, frame = node_levels
    front, drawing, renders = layer._cache, layer.drawing, layer.renders
    levels = layer._neighbours.levels
    stand.qtbot.waitUntil(lambda: 240 in levels and levels[240].ready, timeout=5000)
    assert layer._cache is front and layer.drawing is drawing and layer.renders == renders
    draft = levels[240]
    assert not draft.painter.isActive() and not layer._moving()
    anchor = QPointF(layer.rect().center()) + QPointF(64, -38)
    _wheel(layer, anchor, 120)
    assert layer._sheet_job is draft and layer.drawing is drawing
    stand.qtbot.waitUntil(lambda: not layer._moving())
    assert layer.drawing is draft.drawing and layer._cache[1] == 240
    assert draft.origin != layer._camera()[1]
    card = layer._on_screen(layer.drawing.cards[frame])
    assert layer._node_at(card.center()) == frame
    assert (card.center() - layer._screen_rect(frame).center()).manhattanLength() < 0.01
    _wheel(layer, anchor, -120)
    stand.qtbot.waitUntil(lambda: not layer._moving())
    assert layer.drawing is drawing and layer._cache[3].cacheKey() == front[3].cacheKey()
    assert 240 in levels
    layer._show_pictures()
    assert 240 not in levels
    stand.qtbot.waitUntil(lambda: 240 in levels and levels[240].ready, timeout=5000)
    assert levels[240] is not draft
    layer._redraw()
    assert 240 in levels
    layer._geometry_epoch += 1
    layer._redraw()
    assert not levels and not layer._paint_errors

    # The same offset also applies during the hand-off to image editing,
    # before the prepared picture becomes the front one.
    opened = []
    monkeypatch.setattr(layer, "_open", lambda ref, **kwargs: opened.append((ref, kwargs["drawn"])))
    scale = layer.width() * 0.28
    stand.look(frame, scale=scale)
    stand.qtbot.waitUntil(lambda: 2 * scale in levels and levels[2 * scale].ready, timeout=5000)
    _wheel(layer, anchor, 120)
    assert layer._sheet_job.ready
    stand.qtbot.waitUntil(lambda: not layer._moving())
    assert len(opened) == 1 and opened[0][0] == frame
    assert (opened[0][1].center() - layer._screen_rect(frame).center()).manhattanLength() < 0.01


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
        assert not [(ref, other) for ref, title in layer.drawing.title_hits.items() for other, dot in layer.drawing.dots.items()
                    if title.contains(dot) and ref != other]
        places, origin = dict(layer._target), layer._camera()[1]
        names = {ref: title.topLeft() - origin for ref, title in layer.drawing.title_hits.items()}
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
        moved = {ref: title.topLeft() - origin for ref, title in layer.drawing.title_hits.items() if ref in names}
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
