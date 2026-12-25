"""Canvas map input, visibility and rendering on a controlled graph in Selector."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QPointF, QSizeF, Qt
from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.selector.application.canvas.project_map.model import Link, Node, Ref, Scene, VisibleNode
from tests.test_image_edit_agent import _window


@pytest.fixture
def map_layer(qtbot, monkeypatch, tmp_path):
    window = _window(qtbot, monkeypatch, tmp_path)
    window.resize(1500, 980)
    window.show()
    qtbot.waitExposed(window)
    layer = window.canvas_map_layer
    owner = layer.owner
    try:
        image = QPixmap(640, 360)
        image.fill(QColor("navy"))
        assert window.screen_capture_widget.add_captured_frame(image)
        # The first frame and index of a fresh window: tens of seconds on a busy machine,
        # where tests run at low priority.
        qtbot.waitUntil(lambda: owner.current is not None and bool(owner.scene().nodes), timeout=30000)
        layer.set_appearance(replace(layer.appearance, depth_mode="flat", extent="part"))

        def display(refs, links, *, labels=None):
            names = labels or {}
            nodes = tuple(VisibleNode(Node(ref, names.get(ref, "")), 0, 0) for ref in refs)
            scene = Scene(owner.current, nodes, links, False, ())
            monkeypatch.setattr(owner, "scene", lambda: scene)
            owner.present(replace(owner.view, display="show"), owner.revision)
            qtbot.waitUntil(lambda: layer._revision == owner.revision and layer._free
                            and set(layer._target) == set(refs) and not layer._moving(), timeout=10000)
            return layer

        yield owner.current, display
    finally:
        window._closing_for_update = True
        window.close()


def _render_at(layer, centre, scale):
    layer._centre = QPointF(*layer._target[centre])
    layer._scale = scale
    layer._redraw()
    layer.repaint()


def test_zoom_opens_a_picture_pile_without_clicking_and_stops_at_half_the_pane(map_layer):
    current, display = map_layer
    hub = Ref("clip", "clip")
    images = [Ref("frame", str(i), "material") for i in range(6)]
    layer = display([current, hub, *images], tuple(Link("in_clip", ref, hub) for ref in [current, *images]))
    i = layer._ix[hub]
    _render_at(layer, hub, 40)
    assert layer._pile_spread[i] == 0
    top = layer._refs[layer._piles[i][0]]
    assert layer._node_at(layer._cards[top].center()) == top
    _render_at(layer, hub, 165)
    assert layer._pile_spread[i] == 1
    assert len({(layer._cards[ref].x(), layer._cards[ref].y()) for ref in images if ref in layer._cards}) >= 3
    assert layer.owner.current == current
    anchor = QPointF(layer.rect().center())
    floor = layer._min_free_scale()
    layer.zoom_free(0.001, anchor)
    assert layer._scale == pytest.approx(floor)
    rects = [layer._screen_rect(ref) for ref in layer._refs]
    width = max(r.right() for r in rects) - min(r.left() for r in rects)
    height = max(r.bottom() for r in rects) - min(r.top() for r in rects)
    assert max(width / layer.width(), height / layer.height()) == pytest.approx(0.5)


def test_picture_cloud_hit_targets_follow_zoom_and_only_directed_edges_pulse(map_layer):
    current, display = map_layer
    clip, other = Ref("clip", "a"), Ref("clip", "b")
    image = Ref("frame", "linked", "material")
    layer = display([current, clip, other, image], (
        Link("in_clip", current, clip), Link("next_clip", clip, other), Link("in_clip", image, other),
    ))
    _render_at(layer, clip, 70)
    spread, cells = layer._chip_cells[layer._ix[clip]]
    assert spread == 0 and {cell[1] for cell in cells} == {current}
    assert layer._chip_images[layer._ix[other]] == [image]
    assert layer._node_at(cells[0][0].center()) == clip
    # Structural membership stays quiet, only the directed next_clip moves.
    assert len(layer._signals) == 1 and layer._signal_timer.isActive()
    path = layer._signals[0][0]
    start = layer._cards[clip].center()
    assert (path.pointAtPercent(0) - start).manhattanLength() < (path.pointAtPercent(1) - start).manhattanLength()
    layer._set_signals(False)
    assert not layer._signal_timer.isActive()
    layer._set_signals(True)
    assert layer._signal_timer.isActive()
    _render_at(layer, clip, 350)
    spread, cells = layer._chip_cells[layer._ix[clip]]
    assert spread >= 0.5
    assert layer._node_at(cells[0][0].center()) == current


def test_cached_pan_keeps_card_and_line_hit_regions_under_the_pointer(map_layer):
    current, display = map_layer
    other = Ref("frame", "next", "material")
    link = Link("next_frame", current, other)
    layer = display([current, other], (link,))
    _render_at(layer, current, 100)
    assert layer._cache is not None
    card, line = layer._cards[other].center(), layer._lines[0][3]
    path = layer._groups[0][0]
    assert path.elementAt(1).isCurveTo()
    assert (line - (path.pointAtPercent(0) + path.pointAtPercent(1)) / 2).manhattanLength() > 1
    assert layer._node_at(card) == other and layer._links_at(line) == (link,)
    offset = QPointF(0, 80)
    renders = layer.renders
    layer._centre -= offset / layer._scale
    layer.repaint()
    assert layer.renders == renders
    assert layer._node_at(card + offset) == other and layer._node_at(card) is None
    assert layer._links_at(line + offset) == (link,) and layer._links_at(line) == ()


def test_zoom_fades_pictures_in_place_and_reverses_without_resetting_the_title(map_layer, monkeypatch):
    from screen_selector.selector.ui.canvas.project_map import layer as presentation

    current, display = map_layer
    clip = Ref("clip", "long")
    name = "Проверка последовательности кадров при обучении модели распознавания"
    layer = display([current, clip], (Link("in_clip", current, clip),), labels={clip: name})
    # The fade itself is under test, at a scale where these two titles never collide.
    monkeypatch.setattr(layer, "CHIP_PICTURES", 60.0)
    now = presentation.perf_counter()
    monkeypatch.setattr(presentation, "perf_counter", lambda: now)
    _render_at(layer, clip, 100)
    now += 1
    layer.repaint()
    index = layer._ix[clip]
    text, size = layer._titles[index]
    start, _, end = text.partition("…")   # both ends stay: names often differ in the last word
    assert start and end and name.startswith(start) and name.endswith(end)
    assert 180 <= size.width() <= 268
    assert name in layer._describe(clip)
    assert layer._picture_alpha[clip] == 1
    # Do not invalidate the cache here. A scaled copy would skip the first animation step.
    before = layer.renders
    layer._scale = 30
    layer.repaint()
    assert layer.renders > before and layer._detail_timer.isActive()
    assert layer._picture_alpha[clip] == 1
    now += layer._details.DURATION / 2
    layer.repaint()
    middle = layer._picture_alpha[clip]
    assert middle == pytest.approx(0.5)
    layer._scale = 100
    layer.repaint()
    assert layer._picture_alpha[clip] == pytest.approx(middle)
    now += layer._details.DURATION / 2
    layer.repaint()
    assert middle < layer._picture_alpha[clip] < 1
    layer._scale = 30
    layer.repaint()
    now += 1
    layer.repaint()
    assert layer._picture_alpha[clip] == layer._picture_alpha[current] == 0
    assert not layer._detail_timer.isActive()
    title = layer._title_hits[clip]
    assert title.size() == size
    assert layer._node_at(title.center() + QPointF(size.width() / 2 - 5, 0)) == clip
    assert layer._node_at(layer._chip_cells[index][1][0][0].center()) != clip


def test_pan_and_zoom_follow_extremes_after_dragging_one_branch(map_layer, qtbot):
    current, display = map_layer
    other = Ref("frame", "right", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    _render_at(layer, current, 90)
    initial = layer._scene_bounds()
    start = layer._cards[other].center().toPoint()
    finish = layer.rect().bottomRight() - QPointF(90, 90).toPoint()
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(layer, pos=finish)
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=finish)
    bounds = layer._scene_bounds()
    assert bounds.right() > initial.right() and bounds.bottom() > initial.bottom()
    assert bounds == layer._world_rect(current).united(layer._world_rect(other))
    layer._minimap_jump(QPointF(1e6, 1e6))
    assert layer._centre == bounds.bottomRight()
    qtbot.mousePress(layer, Qt.MouseButton.MiddleButton, pos=finish - start)
    qtbot.mouseMove(layer, pos=finish)
    qtbot.mouseRelease(layer, Qt.MouseButton.MiddleButton, pos=finish)
    assert bounds.contains(layer._centre) and layer._centre != bounds.bottomRight()
    layer._minimap_jump(QPointF(-1e6, -1e6))
    assert layer._centre == bounds.topLeft()
    layer._scale = 400
    layer.zoom_free(0.001, QPointF(layer.width(), layer.height()))
    assert layer._centre == bounds.topLeft()
    assert layer._scale == pytest.approx(layer._min_free_scale())
    assert all(layer.rect().contains(layer._screen_rect(ref).center().toPoint()) for ref in (current, other))


def test_portrait_card_cannot_stay_above_the_cloud_after_zooming_back_out(map_layer, qtbot):
    current, display = map_layer
    clip = Ref("clip", "c")
    photo = Ref("frame", "portrait", "material")
    feature = Ref("feature", "on-portrait")
    layer = display([current, clip, photo, feature], (
        Link("in_clip", photo, clip), Link("next_frame", current, photo), Link("on_frame", feature, photo),
    ))
    # After visiting a portrait frame the map knows its tall original aspect.
    i = layer._ix[photo]
    x, y = layer._target[clip]
    layer._node_size[i] = (1.0, 1.8)
    layer._p[i] = layer._target_list[i] = layer._target[photo] = (x, y - 0.65)
    layer._geometry_epoch += 1
    for scale, expected in ((95, 0), (270, 1), (95, 0)):
        _render_at(layer, clip, scale)
        qtbot.waitUntil(lambda: not layer._moving(), timeout=3000)
        assert layer._picture_alpha[photo] == expected
        assert layer._picture_alpha[clip] == 1 - expected
        assert (feature in layer._markers) == bool(expected)
    top = layer._chip_cells[layer._ix[clip]][1][0][0].center()
    assert layer._cards[photo].contains(top)
    assert layer._node_at(top) == clip
    layer._conceal()
    assert layer._cache is None and not layer._detail_timer.isActive()


def test_scaled_picture_cache_reuses_current_pixels_and_stays_bounded(map_layer, monkeypatch):
    from screen_selector.selector.ui.canvas.project_map import layer as presentation

    current, display = map_layer
    layer = display([current], ())
    monkeypatch.setattr(presentation, "_PICTURE_PIXELS", 5000)
    image = QImage(60, 40, QImage.Format.Format_RGB32)
    image.fill(QColor("navy"))
    size = QSizeF(60, 40)
    original = layer._picture(current, image, size)
    assert layer._picture(current, image, size) is original
    image.fill(QColor("lime"))
    assert layer._picture(current, image, size).toImage().pixelColor(0, 0) == QColor("lime")
    for width in range(60, 90):
        layer._picture(current, image, QSizeF(width, 40))
    assert sum(p.width() * p.height() for p in layer._pictures.values()) == layer._picture_pixels <= 5000
    assert layer._picture(current, image, QSizeF(100, 100)) is None


def test_marker_drag_and_hit_regions_cannot_leak_into_a_new_revision(map_layer, qtbot, monkeypatch):
    current, display = map_layer
    feature = Ref("feature", "feature")
    layer = display([current, feature], (Link("on_frame", feature, current),))
    _render_at(layer, current, 200)
    marker = layer._markers[feature]
    assert layer._node_at(marker) == feature
    before = dict(layer._target)
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=marker.toPoint())
    qtbot.mouseMove(layer, pos=(marker + QPointF(30, 0)).toPoint())
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=(marker + QPointF(30, 0)).toPoint())
    assert layer._target == before
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=marker.toPoint())
    assert layer._press is not None
    owner = layer.owner
    owner.invalidate()
    monkeypatch.setattr(owner, "scene", lambda: Scene(None, (), (), False, ("index_pending",)))
    layer.refresh()
    # Deliberately between refresh and repaint. No input may use the previous host table.
    assert layer._node_at(marker) is None
    assert not layer._lines and not layer._markers and not layer._cards
    assert layer._drag is None and layer._press is None
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=marker.toPoint())


def test_a_drag_ends_when_its_node_leaves_the_map(map_layer, qtbot):
    """An agent that shows its view changes the scene and not the revision."""
    current, display = map_layer
    other, model = Ref("frame", "other", "material"), Ref("trained_model", "model")
    layer = display([current, other, model], (Link("next_frame", current, other), Link("association", current, model)))
    _render_at(layer, other, 150)
    grip = layer._cards[other].center().toPoint()
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=grip)
    qtbot.mouseMove(layer, pos=grip + QPoint(40, 0))
    assert layer._drag[0] == "move"
    display([current, model], (Link("association", current, model),))
    assert layer._drag is None and layer._press is None
    qtbot.mouseMove(layer, pos=grip + QPoint(60, 0))
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=grip + QPoint(60, 0))
    assert other not in layer._placed
