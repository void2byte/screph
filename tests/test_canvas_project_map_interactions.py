"""Canvas map input, visibility and rendering on a controlled graph in Selector."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, QSizeF, Qt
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
    assert layer.drawing.pile_spread[i] == 0
    top = layer._refs[layer._piles[i][0]]
    assert layer._node_at(layer.drawing.cards[top].center()) == top
    _render_at(layer, hub, 165)
    assert layer.drawing.pile_spread[i] == 1
    assert len({(layer.drawing.cards[ref].x(), layer.drawing.cards[ref].y()) for ref in images if ref in layer.drawing.cards}) >= 3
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
    spread, cells = layer.drawing.chip_cells[layer._ix[clip]]
    assert spread == 0 and {cell[1] for cell in cells} == {current}
    assert layer._chip_images[layer._ix[other]] == [image]
    assert layer._node_at(cells[0][0].center()) == clip
    # Structural membership stays quiet, only the directed next_clip moves.
    assert len(layer.drawing.signals) == 1 and layer._signal_timer.isActive()
    path = layer.drawing.signals[0][0]
    start = layer.drawing.cards[clip].center()
    assert (path.pointAtPercent(0) - start).manhattanLength() < (path.pointAtPercent(1) - start).manhattanLength()
    layer._set_signals(False)
    assert not layer._signal_timer.isActive()
    layer._set_signals(True)
    assert layer._signal_timer.isActive()
    _render_at(layer, clip, 350)
    spread, cells = layer.drawing.chip_cells[layer._ix[clip]]
    assert spread >= 0.5
    assert layer._node_at(cells[0][0].center()) == current


def test_cached_pan_keeps_card_and_line_hit_regions_under_the_pointer(map_layer):
    current, display = map_layer
    other = Ref("frame", "next", "material")
    link = Link("next_frame", current, other)
    layer = display([current, other], (link,))
    _render_at(layer, current, 100)
    assert layer._cache is not None
    path = layer.drawing.groups[0][0]
    card, line = layer.drawing.cards[other].center(), path.pointAtPercent(0.5)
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


def test_partial_map_prefetches_then_reveals_a_card_past_the_old_sheet(map_layer, qtbot):
    current, display = map_layer
    near, far = (Ref("frame", name, "material") for name in ("near", "far"))
    layer = display([current, near, far], (Link("next_frame", current, near), Link("next_frame", near, far)))
    # The extra 60 px for line ends and labels also count as cached.
    for ref, x in ((current, 0), (near, 0.8), (far, 2.6)):
        i = layer._ix[ref]
        layer._p[i] = layer._target_list[i] = layer._target[ref] = (x, 0)
    layer._geometry_epoch += 1
    _render_at(layer, current, layer.width() * 0.7)
    assert not layer._whole and near in layer.drawing.cards and far not in layer.drawing.cards
    old, front = layer._cache, layer.drawing
    assert old[4].width() > layer.width()
    layer._centre = QPointF(0.4, 0)
    layer.repaint()
    assert layer._sheet_job is not None
    assert layer._sheet_target(old, *layer._camera()).contains(QRectF(layer.rect()))
    layer._centre = QPointF(2.6, 0)
    layer.repaint()
    assert layer._cache is old and layer.drawing is front
    # The far frame is not in the old raster. An unpainted strip would be all mid-grey.
    shot = layer.grab().toImage()
    assert shot.pixelColor(shot.rect().center()) != layer.palette().mid().color()
    qtbot.waitUntil(lambda: layer._cache is not old and far in layer.drawing.cards, timeout=5000)
    qtbot.waitUntil(lambda: not layer._moving(), timeout=5000)
    assert layer._node_at(QPointF(layer.rect().center())) == far
    assert layer._previous_sheet is None and not layer._paint_errors

    # Go back far enough that a nearly complete job still overlaps, then
    # reverse before it can replace the full view of the same generation.
    original = layer._cache
    layer._centre = QPointF(2.6 - layer.width() * 0.8 / layer._scale, 0)
    layer.repaint()
    pending = layer._sheet_job
    assert pending is not None
    layer._centre = QPointF(2.6, 0)
    while layer._sheet_job is pending:
        layer._advance_sheet()
    assert layer._cache is original and not pending.painter.isActive()
    assert layer._node_at(QPointF(layer.rect().center())) == far


def test_a_new_zoom_replaces_the_draft_and_preserves_the_pointer(map_layer, qtbot):
    current, display = map_layer
    other = Ref("frame", "neighbour", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    _render_at(layer, current, 180)
    anchor = QPointF(layer.rect().center()) + QPointF(35, 0)
    scale, origin = layer._camera()
    under = (anchor - origin) / scale
    layer._scale_free(245, anchor)
    layer._zoom_rest.stop()
    layer.repaint()
    first = layer._sheet_job
    assert first is not None and first.painter.isActive()
    layer._scale_free(210, anchor)
    qtbot.waitUntil(lambda: not layer._moving() and layer._cache[1] == 210, timeout=5000)
    assert not first.painter.isActive()
    scale, origin = layer._camera()
    assert ((anchor - origin) / scale - under).manhattanLength() < 1e-6
    assert not layer._paint_errors


def test_wheel_prepares_the_next_scale_and_hover_keeps_the_front_buffer(map_layer, qtbot):
    from tests.canvas_project_map_stand import _wheel

    current, display = map_layer
    other = Ref("frame", "other", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    _render_at(layer, current, 42)
    qtbot.waitUntil(lambda: not layer._moving())
    anchor = QPointF(layer.rect().center()) + QPointF(40, 80)
    front = layer._cache
    wheel = layer._free_wheel
    _wheel(layer, anchor, 120)
    wheel._animation.setCurrentTime(wheel._animation.duration() - 80)
    layer.repaint()
    draft = layer._sheet_job
    assert draft is not None and draft.scale == wheel.target and wheel.running
    # A small scene can finish before the animation. The visible frame still owns input.
    while not draft.ready:
        layer._advance_sheet()
        assert layer._sheet_job is draft
    assert layer._cache is front and layer.drawing is not draft.drawing
    _wheel(layer, anchor, -120)
    assert not draft.painter.isActive()
    qtbot.waitUntil(lambda: not layer._moving() and layer._cache[1] == wheel.target)
    front = layer._cache
    layer._hover = current
    layer.repaint()
    assert layer._cache is front and layer._sheet_job is not None
    layer._hover = other
    layer.repaint()
    qtbot.waitUntil(lambda: not layer._moving() and layer.drawing.hover[0] == other)
    assert not layer._paint_errors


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
    assert layer.drawing.picture_alpha[clip] == 1
    # Do not invalidate the cache here. A scaled copy would skip the first animation step.
    before = layer.renders
    layer._scale = 30
    layer.repaint()
    assert layer.renders > before and layer._detail_timer.isActive()
    assert layer.drawing.picture_alpha[clip] == 1
    now += layer.drawing.details.DURATION / 2
    layer.repaint()
    middle = layer.drawing.picture_alpha[clip]
    assert middle == pytest.approx(0.5)
    layer._scale = 100
    layer.repaint()
    assert layer.drawing.picture_alpha[clip] == pytest.approx(middle)
    now += layer.drawing.details.DURATION / 2
    layer.repaint()
    assert middle < layer.drawing.picture_alpha[clip] < 1
    layer._scale = 30
    layer.repaint()
    now += 1
    layer.repaint()
    assert layer.drawing.picture_alpha[clip] == layer.drawing.picture_alpha[current] == 0
    assert not layer._detail_timer.isActive()
    title = layer.drawing.title_hits[clip]
    assert title.size() == size
    assert layer._node_at(title.center() + QPointF(size.width() / 2 - 5, 0)) == clip
    assert layer._node_at(layer.drawing.chip_cells[index][1][0][0].center()) != clip


def test_pan_and_zoom_follow_extremes_after_dragging_one_branch(map_layer, qtbot):
    current, display = map_layer
    other = Ref("frame", "right", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    _render_at(layer, current, 90)
    initial = layer._scene_bounds()
    start = layer.drawing.cards[other].center().toPoint()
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
        assert layer.drawing.picture_alpha[photo] == expected
        assert layer.drawing.picture_alpha[clip] == 1 - expected
        assert (feature in layer.drawing.markers) == bool(expected)
    top = layer.drawing.chip_cells[layer._ix[clip]][1][0][0].center()
    assert layer.drawing.cards[photo].contains(top)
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
    marker = layer.drawing.markers[feature]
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
    assert not layer.drawing.groups and not layer.drawing.markers and not layer.drawing.cards
    assert layer._drag is None and layer._press is None
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=marker.toPoint())


def test_a_drag_ends_when_its_node_leaves_the_map(map_layer, qtbot):
    """An agent that shows its view changes the scene and not the revision."""
    current, display = map_layer
    other, model = Ref("frame", "other", "material"), Ref("trained_model", "model")
    layer = display([current, other, model], (Link("next_frame", current, other), Link("association", current, model)))
    _render_at(layer, other, 150)
    grip = layer.drawing.cards[other].center().toPoint()
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=grip)
    qtbot.mouseMove(layer, pos=grip + QPoint(40, 0))
    assert layer._drag[0] == "move"
    display([current, model], (Link("association", current, model),))
    assert layer._drag is None and layer._press is None
    qtbot.mouseMove(layer, pos=grip + QPoint(60, 0))
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=grip + QPoint(60, 0))
    assert other not in layer._placed
