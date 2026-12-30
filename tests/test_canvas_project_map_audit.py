"""Canvas map: failures, camera ownership and gestures that once left the map wrong or unusable."""

import logging
from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from screen_selector.selector.application.canvas.project_map.model import Link, Ref, View
from tests.canvas_map_part import part_of_map  # noqa: F401
from tests.test_canvas_project_map_frame_entry import _wheel_out_to_map, frames_on_map  # noqa: F401  (fixture)
from tests.test_canvas_project_map_interactions import _render_at, map_layer  # noqa: F401  (fixture)
from tests.test_markup_frame_transfer import _binding


def _frames(count):
    return [Ref("frame", f"image-{i}", "material") for i in range(count)]


def _wait_ready(qtbot, layer):
    owner = layer.owner
    qtbot.waitUntil(lambda: owner.index_state == "ready" and layer._revision == owner.revision, timeout=10000)


def _add_frame(qtbot, window, width, height):
    owner = window.canvas_map_layer.owner
    previous = owner.current
    shot = QImage(width, height, QImage.Format.Format_RGB32)
    shot.fill(QColor("#884422"))
    assert window.screen_capture_widget.add_captured_frame(QPixmap.fromImage(shot))
    qtbot.waitUntil(lambda: owner.current not in (None, previous), timeout=10000)
    return owner.current


# --- drawing --------------------------------------------------------------

def test_pile_is_drawn_while_its_centre_has_no_place(map_layer):  # noqa: F811
    """A centre new to the scene waits for the layout; its frames are already on the map."""
    current, display = map_layer
    centre, *members = _frames(3)
    layer = display([current, centre, *members], (
        Link("next_frame", current, centre), *(Link("cross_frame", centre, ref) for ref in members)))
    hub = layer._ix[centre]
    assert set(layer._piles[hub]) == {layer._ix[ref] for ref in members}
    layer._p[hub] = None
    layer._geometry_epoch += 1
    _render_at(layer, members[0], 200)
    assert layer._cache is not None and members[0] in layer.drawing.cards and centre not in layer.drawing.cards


def test_drawing_error_is_logged_once_and_the_map_recovers(map_layer, monkeypatch):  # noqa: F811
    current, display = map_layer
    layer = display([current, *_frames(1)], ())
    logged = []
    monkeypatch.setattr(logging.getLogger(type(layer).__module__), "error",
                        lambda *args, **kwargs: logged.append(kwargs["exc_info"]))

    def broken(*_args):
        raise KeyError("lost")

    with monkeypatch.context() as patch:
        patch.setattr(layer, "_layout_titles", broken)
        for _ in range(3):
            _render_at(layer, current, 120)
    assert [type(error) for error in logged] == [KeyError] and layer._cache is None
    _render_at(layer, current, 120)
    assert layer._cache is not None and layer.drawing.title_hits


def test_links_stay_off_the_image_when_its_frame_is_not_on_the_map(map_layer, monkeypatch):  # noqa: F811
    current, display = map_layer
    a, b, c = _frames(3)
    links = (Link("next_frame", a, b), Link("next_frame", b, c))
    layer = display([a, b, c], links)
    _render_at(layer, b, 100)
    assert len(layer.drawing.groups) == 2 and layer.drawing.overlay_paths == []
    # The overlay draws by itself while the picture of the map is stretched.
    drawn = []
    monkeypatch.setattr(layer, "_paint_links", lambda *args, **kwargs: drawn.append(kwargs))
    monkeypatch.setattr(layer, "_free", False)
    layer.drawing.overlay_camera = None
    target = QImage(50, 50, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(target)
    layer.paint_overlay(painter)
    painter.end()
    assert drawn == []
    layer = display([current, a], (Link("next_frame", current, a),))
    monkeypatch.undo()
    _render_at(layer, a, 100)
    assert len(layer.drawing.overlay_paths) == 1


def test_overview_covers_the_canvas_image_beside_a_shifted_picture(map_layer):  # noqa: F811
    current, display = map_layer
    layer = display([current], ())
    _render_at(layer, current, 100)
    renders = layer.renders
    shift = max(layer.width(), layer.height()) / 8   # further out the map is redrawn
    layer._centre -= QPointF(shift, 0) / layer._scale
    picture = layer.grab().toImage()
    assert layer.renders == renders, "the cached picture is shifted, not redrawn"
    ratio = picture.devicePixelRatio()
    beside = picture.pixelColor(round(shift / 2 * ratio), round(layer.height() / 2 * ratio))
    assert beside.name() == layer.palette().mid().color().name()


def test_nearest_gaps_match_a_plain_scan():
    import numpy as np

    from screen_selector.selector.ui.canvas.project_map.layer import _gaps

    points = [QPointF((i * 37) % 101, (i * 53) % 89) for i in range(40)]
    rows = [3, 17, 39]
    expected = [[(points[i] - other).manhattanLength() * 0.75 for other in points] for i in rows]
    x, y = np.array([point.toTuple() for point in points]).T
    assert _gaps(x, y, rows).tolist() == [pytest.approx(row) for row in expected]
    assert _gaps(x[:0], y[:0]).shape == (0, 0)


# --- index ----------------------------------------------------------------

def test_map_stays_while_the_index_is_rebuilt(frames_on_map, qtbot, monkeypatch):  # noqa: F811
    window, layer, frames = frames_on_map
    owner = layer.owner
    _wait_ready(qtbot, layer)
    qtbot.waitUntil(lambda: layer.stacks["before"].isVisible(), timeout=10000)
    with monkeypatch.context() as patch:
        patch.setattr(owner._jobs, "request", lambda *_args: None)   # the new index takes its time
        owner.invalidate()
        layer.refresh()
        assert owner.index_state == "building" and layer.stacks["before"].isVisible()
    owner.invalidate()
    _wait_ready(qtbot, layer)
    _wheel_out_to_map(qtbot, window, layer)
    layer._selected = frames[0]
    rows = dict(layer._rows)
    assert window.focusWidget() is layer
    with monkeypatch.context() as patch:
        patch.setattr(owner._jobs, "request", lambda *_args: None)
        owner.invalidate()
        layer.refresh()
        assert owner.index_state == "building"
        assert layer.isVisible() and layer._rows == rows and layer._selected == frames[0]
        assert window.focusWidget() is layer and layer.hud.status.text() == "Карта строится…"
        # What is still shown belongs to the old index: its commands are refused, not misapplied.
        focus = owner.view.focus
        layer._apply(layer._revision, focus=frames[0])
        assert owner.view.focus == focus
    owner.invalidate()
    _wait_ready(qtbot, layer)
    assert layer.isVisible() and layer._selected == frames[0] and window.focusWidget() is layer


def test_failed_index_offers_a_retry_on_the_map(frames_on_map, qtbot, monkeypatch):  # noqa: F811
    window, layer, frames = frames_on_map
    owner = layer.owner
    _wait_ready(qtbot, layer)
    window.view_transform.apply_zoom_at_viewport_center(0.2)
    qtbot.waitUntil(lambda: layer.isVisible(), timeout=5000)
    with monkeypatch.context() as patch:
        patch.setattr(owner._jobs, "request", lambda *_args: None)
        owner.invalidate()
        owner.scene()
        owner._failed(owner._jobs.epoch, "ValueError")
        layer.refresh()
    assert owner.index_state == "failed" and not layer.isVisible()
    assert layer.hud.isVisible() and layer.hud.status.text() == "Карта не построена."
    qtbot.mouseClick(layer.hud.status_button, Qt.MouseButton.LeftButton)
    _wait_ready(qtbot, layer)
    assert layer.isVisible() and frames[0] in layer._rows


# --- camera ---------------------------------------------------------------

def test_opening_for_markup_ends_a_map_set_to_stay_open(frames_on_map, qtbot):  # noqa: F811
    window, layer, frames = frames_on_map
    owner, view = layer.owner, window.canvas_controller.primary_view
    fitted = view.scale_factor
    window.view_transform.apply_zoom_at_viewport_center(fitted / 2)
    for ref in (frames[0], owner.current):   # another frame, then the one on Canvas
        owner.present(replace(owner.view, display="show"), owner.revision)
        qtbot.waitUntil(lambda: layer._free and layer._revision == owner.revision, timeout=5000)
        ref = ref if ref == frames[0] else owner.current
        layer._open(ref, edit=True)
        qtbot.waitUntil(lambda ref=ref: owner.current == ref and not layer._free, timeout=10000)
        qtbot.wait(300)   # a refresh would bring the overview back here
        assert not layer._free and owner.view.display == "auto"
        assert view.scale_factor == pytest.approx(fitted)


@pytest.mark.parametrize("overview", [False, True])
def test_opening_for_markup_fits_the_frame_that_arrives(frames_on_map, qtbot, overview):  # noqa: F811
    window, layer, frames = frames_on_map
    owner, view = layer.owner, window.canvas_controller.primary_view
    tall = _add_frame(qtbot, window, 300, 900)
    _wait_ready(qtbot, layer)
    owner.navigate(frames[2], owner.revision)   # its neighbour on the timeline
    qtbot.waitUntil(lambda: owner.current == frames[2] and tall in layer._rows
                    and layer._revision == owner.revision, timeout=10000)
    if overview:
        _wheel_out_to_map(qtbot, window, layer)
    else:
        window.fit_zoom()
    before = view.scale_factor
    layer._open(tall, edit=True)
    qtbot.waitUntil(lambda: owner.current == tall and not layer._free, timeout=10000)
    qtbot.wait(300)
    shown = view.scale_factor
    window.fit_zoom()
    assert shown == pytest.approx(view.scale_factor) and shown != pytest.approx(before)


def test_only_a_canvas_zoom_or_move_ends_the_overview(frames_on_map, qtbot):  # noqa: F811
    window, layer, frames = frames_on_map
    owner = layer.owner
    _wheel_out_to_map(qtbot, window, layer)
    window.set_pixel_grid_enabled(True)
    window.canvas_controller.primary_view.set_interpolation_policy("nearest")
    assert layer._free
    window.screen_capture_widget.go_to_frame(1)
    qtbot.waitUntil(lambda: owner.current == frames[1], timeout=10000)
    assert layer._free
    _add_frame(qtbot, window, 300, 900)   # another size is centred again on Canvas
    qtbot.wait(100)
    assert layer._free
    _wait_ready(qtbot, layer)
    clip = next(ref for ref in layer._rows if ref.kind == "clip")
    layer._activate(clip)
    qtbot.waitUntil(lambda: owner.current == frames[0], timeout=10000)
    qtbot.wait(200)
    assert layer._free
    window.set_pixel_grid_enabled(False)
    assert layer._free
    window.view_transform.zoom_in()
    assert not layer._free


def test_back_returns_to_the_image_and_to_every_other_camera(frames_on_map, qtbot):  # noqa: F811
    window, layer, frames = frames_on_map
    view = window.canvas_controller.primary_view
    _wait_ready(qtbot, layer)
    window.view_transform.apply_zoom_at_viewport_center(0.3)
    qtbot.waitUntil(lambda: layer.isVisible(), timeout=5000)
    for enter in (layer.fit_all, lambda: layer._toggle_overview(True)):
        place = view.scale_factor, view.pos()
        enter()
        assert layer._free
        qtbot.waitUntil(lambda: layer._flight.state() == layer._flight.State.Stopped, timeout=3000)
        window.canvas_workspace.setFocus()
        layer.go_back()
        assert not layer._free and (view.scale_factor, view.pos()) == place
    # The same centre seen from two distances is two steps.
    layer._enter_free()
    layer._history.clear()
    layer._centre, layer._scale = QPointF(*layer._target[frames[0]]), 60.0
    layer._remember()
    layer._remember()
    assert len(layer._history) == 1
    layer._scale = 240.0
    layer._remember()
    assert len(layer._history) == 2
    layer.go_back()
    qtbot.waitUntil(lambda: layer._flight.state() == layer._flight.State.Stopped, timeout=3000)
    assert layer._free and layer._scale == pytest.approx(60.0)
    layer.go_back()
    assert layer._free and not layer.hud.back_button.isEnabled()


def test_back_returns_to_a_centre_that_is_not_on_the_map_and_ends_the_view_of_an_agent(
        frames_on_map, qtbot):  # noqa: F811
    window, layer, _frames = frames_on_map
    owner = layer.owner
    next(iter(window.canvas_controller.elements_cache.values())).properties["cv_compute_binding"] = _binding()
    owner.invalidate()
    _wait_ready(qtbot, layer)
    processing, method = (next(ref for ref in owner._index().nodes if ref.kind == kind)
                          for kind in ("cv_binding", "method"))
    layer._enter_free()
    for ref in (processing, method):
        layer._centre_on(ref)
        qtbot.waitUntil(lambda: layer._focus == ref and ref in layer._rows, timeout=5000)
    assert processing not in layer._rows
    layer.go_back()
    assert owner.view.focus == processing
    # The filters of an agent are not left behind.
    own = owner.user_view
    owner.present(View(hidden_nodes=frozenset({"clip"}), hops=2, limit=20), owner.revision, origin="task")
    layer.go_back()
    assert not owner.presenting and owner.user_view == replace(own, focus=None)
    # To hide the kind of the centre is to leave that centre.
    layer._apply(owner.revision, focus=method)
    layer._apply(owner.revision, hidden_nodes=frozenset({"method"}))
    assert owner.user_view == replace(own, focus=None, hidden_nodes=frozenset({"method"}))


def test_map_shown_by_the_agent_leaves_the_keyboard_alone(frames_on_map, qtbot):  # noqa: F811
    window, layer, _frames_shown = frames_on_map
    owner = layer.owner
    _wait_ready(qtbot, layer)
    field = QLineEdit(window)
    field.show()
    field.setFocus()
    assert window.focusWidget() is field
    owner.present(replace(owner.view, display="show"), owner.revision, origin="task")
    qtbot.waitUntil(lambda: layer._free and layer.isVisible(), timeout=5000)
    assert window.focusWidget() is field
    owner.restore_user_view(owner.revision)
    qtbot.waitUntil(lambda: not layer._free, timeout=5000)
    # The user's own choice in the map menu goes on with the map keys.
    owner.present(replace(owner.view, display="show"), owner.revision)
    qtbot.waitUntil(lambda: layer._free and layer.isVisible(), timeout=5000)
    assert window.focusWidget() is layer


# --- stacks, piles and gestures ---------------------------------------------

def test_stack_preview_opens_its_frame_whatever_the_map_last_showed(frames_on_map, qtbot):  # noqa: F811
    window, layer, frames = frames_on_map
    owner = layer.owner
    _wait_ready(qtbot, layer)
    stack = layer.stacks["before"]
    qtbot.waitUntil(lambda: stack.isVisible(), timeout=10000)
    # Left from an overview in which this frame lay in a folded pile.
    hub = layer._ix[owner.current]
    member = layer._ix[frames[0]]
    layer._piles, layer._pile_of, layer.drawing.pile_spread = {hub: [member]}, {member: hub}, {hub: 0.0}
    stack.fan()
    rect = next(rect for rect, target in stack._cells if target == frames[0])
    qtbot.mouseClick(stack, Qt.MouseButton.LeftButton, pos=rect.center().toPoint())
    qtbot.waitUntil(lambda: owner.current == frames[0], timeout=10000)
    assert not layer._free


def test_stacks_go_when_their_branch_is_open_on_a_dimmed_map(frames_on_map, qtbot):  # noqa: F811
    window, layer, frames = frames_on_map
    _wait_ready(qtbot, layer)
    qtbot.waitUntil(lambda: layer.stacks["before"].isVisible(), timeout=10000)
    layer.set_appearance(replace(layer.appearance, map_opacity=0.4))
    window.view_transform.apply_zoom_at_viewport_center(0.15)
    qtbot.waitUntil(lambda: layer.isVisible() and frames[0] in layer.drawing.cards, timeout=5000)
    assert layer._alpha() == pytest.approx(0.4)
    assert not layer.stacks["before"].isVisible()


def test_click_acts_on_a_cloud_its_neighbours_keep_folded(map_layer, monkeypatch):  # noqa: F811
    current, display = map_layer
    groups = [Ref("group", f"g{i}") for i in range(10)]
    layer = display([current, *groups], tuple(Link("member", current, ref) for ref in groups))
    centred, approached = [], []
    monkeypatch.setattr(layer, "_centre_on", lambda ref, *_: centred.append(ref))
    monkeypatch.setattr(layer, "_approach_cloud", lambda i: approached.append(layer._refs[i]))
    _render_at(layer, current, 60)
    layer._click(groups[0])
    assert approached == [groups[0]] and not centred   # far away: come closer first
    _render_at(layer, current, layer.CLOUD_OPEN * 1.1 / 0.42)
    folded = [ref for ref in groups if layer.drawing.chip_cells[layer._ix[ref]][0] < 0.5]
    assert folded, "ten nodes around one frame leave no room for all the clouds"
    layer._click(folded[0])
    assert centred == [folded[0]] and approached == [groups[0]]


def test_double_click_keeps_to_the_node_of_its_first_click(map_layer, monkeypatch):  # noqa: F811
    current, display = map_layer
    first, second = _frames(2)
    layer = display([current, first, second], (Link("next_frame", current, first), Link("next_frame", first, second)))
    _render_at(layer, first, 120)
    point = layer.drawing.cards[first].center()
    opened = []
    monkeypatch.setattr(layer, "_open", lambda ref, *_args, edit, **_kwargs: opened.append((ref, edit)))

    def navigate(*_args, **_kwargs):   # the first click moves the map: another frame comes under the pointer
        layer._centre += (layer.drawing.cards[second].center() - point) / layer._scale
        layer._redraw()
        layer.repaint()
        assert layer._node_at(point) == second

    monkeypatch.setattr(layer, "_navigate", navigate)
    QTest.mouseDClick(layer, Qt.MouseButton.LeftButton, pos=point.toPoint())
    assert opened == [(first, True)]

    # Or the image has taken the place of the map, and the second click arrives there.
    kinds = QEvent.Type

    def send(kind):
        spot = QPointF(5, 5)
        event = QMouseEvent(kind, spot, QPointF(layer.view.mapToGlobal(spot.toPoint())), Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(layer.view, event)

    layer._clicked = (first,)
    for kind in (kinds.MouseButtonDblClick, kinds.MouseButtonRelease):
        send(kind)
    assert opened == [(first, True)] * 2
    layer._clicked = (first,)
    # A double click of its own on Canvas.
    for kind in (kinds.MouseButtonPress, kinds.MouseButtonRelease, kinds.MouseButtonDblClick, kinds.MouseButtonRelease):
        send(kind)
    assert len(opened) == 2


def test_dragging_a_cloud_picture_moves_its_cloud(map_layer, qtbot):  # noqa: F811
    current, display = map_layer
    clip, other = Ref("clip", "a"), Ref("clip", "b")
    image, = _frames(1)
    layer = display([current, clip, other, image], (
        Link("in_clip", current, clip), Link("next_clip", clip, other), Link("in_clip", image, other)))
    hub = layer._ix[other]
    _render_at(layer, other, 350)
    card = layer.drawing.chip_cells[hub][1][0][0]
    layer._centre += (card.center() - QPointF(layer.rect().center())) / layer._scale
    layer._redraw()
    layer.repaint()
    spread, cells = layer.drawing.chip_cells[hub]
    start = cells[0][0].center().toPoint()
    assert spread >= 0.5 and layer._node_at(QPointF(start)) == image
    own, place = layer._target[image], layer._target[other]
    finish = start + QPointF(60, 0).toPoint()
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(layer, pos=finish)
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=finish)
    assert layer._target[image] == own
    assert layer._target[other] == pytest.approx((place[0] + 60 / layer._scale, place[1]))


def test_look_changed_just_before_closing_is_kept(map_layer):  # noqa: F811
    from screen_selector.local_state_service import SelectorLocalStateService

    current, display = map_layer
    layer = display([current], ())
    layer.set_appearance(replace(layer.appearance, link_width=1.7))
    assert layer._save_timer.isActive()
    layer.cleanup()
    assert not layer._save_timer.isActive()
    assert SelectorLocalStateService().load_project_map_appearance()["link_width"] == 1.7
