"""From the map to one frame: wheel zoom opens a frame and keeps the zoom it opened at."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QImage, QMouseEvent, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMenu

from screen_selector.selector.application.canvas.project_map.model import Link, Ref
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.models import ScreenElement
from tests.canvas_map_part import part_of_map  # noqa: F401
from tests.test_canvas_project_map_interactions import _render_at, map_layer  # noqa: F401  (fixture)
from tests.test_image_edit_agent import _window


def _wheel(target, position: QPointF, delta: int):
    point = QPointF(position)
    QApplication.sendEvent(target, QWheelEvent(
        point, QPointF(target.mapToGlobal(point.toPoint())), QPoint(0, 0), QPoint(0, delta),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


@pytest.fixture
def frames_on_map(qtbot, monkeypatch, tmp_path):
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget
        owner, layer = canvas.project_map, window.canvas_map_layer
        frames = []
        for color in ("#ffbb77", "#bbff77", "#77bbff"):
            previous = owner.current
            shot = QImage(640, 360, QImage.Format.Format_RGB32)
            shot.fill(QColor(color))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
            # A frame of a fresh window: tens of seconds on a busy machine at low priority.
            qtbot.waitUntil(lambda: owner.current is not None and owner.current != previous, timeout=30000)
            frames.append(owner.current)
            item = ScreenElement(200, 120, 240, 120, name=color, properties={
                **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
            canvas.create_element(item)
        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        qtbot.waitUntil(lambda: all(frame in layer._rows for frame in frames), timeout=30000)
        window.fit_zoom()
        qtbot.wait(300)
        yield window, layer, frames
    finally:
        window._closing_for_update = True
        window.close()


def _settle(qtbot, layer):
    view_wheel = layer._view_transform.smooth_wheel
    qtbot.waitUntil(lambda: not layer._free_wheel.running and not view_wheel.running, timeout=3000)
    qtbot.wait(30)


def test_timeline_click_returns_to_editing_even_on_the_current_frame(frames_on_map, qtbot):
    window, layer, frames = frames_on_map
    timeline = window.screen_capture_widget.get_timeline_presentation_host()
    strip = timeline.timeline_canvas
    layer.set_appearance(replace(layer.appearance, extent="whole", clips="decks"))
    for index in (2, 0):
        _wheel_out_to_map(qtbot, window, layer)
        qtbot.waitUntil(lambda: layer._whole and layer._decks.active and not layer._moving(), timeout=10000)
        assert layer.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        point = strip.frame_marker_rect(index).center().toPoint()
        assert strip.frame_at_position(QPointF(point)) == index
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=point)
        qtbot.waitUntil(lambda: layer.owner.current == frames[index] and not layer.covers_image, timeout=10000)
        qtbot.waitUntil(lambda: not layer.isVisible(), timeout=5000)
        assert layer.view.isVisible() and not layer.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)


def test_wheel_from_the_editor_opens_a_different_card_of_the_same_deck(frames_on_map, qtbot):
    window, layer, frames = frames_on_map
    layer.set_appearance(replace(layer.appearance, extent="whole", clips="decks"))
    qtbot.waitUntil(lambda: layer._decks.active and frames[0] in layer._target, timeout=10000)
    _wheel_out_to_map(qtbot, window, layer)
    qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
    target = frames[0]
    i = layer._ix[target]
    assert layer.owner.current != target and i in layer._decks.deck_of
    anchor = layer._geometry()[0][i].center()
    assert layer.rect().contains(anchor.toPoint())
    _wheel(layer, anchor, 720)
    qtbot.waitUntil(lambda: layer.owner.current == target and not layer.covers_image, timeout=15000)
    assert layer.view.isVisible() and layer._share() > 0.8


def test_zoom_on_cover_enters_the_exact_repeated_placement(qtbot, monkeypatch, tmp_path):
    from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
    from screen_selector.capture.domain.external_sources import media_source_spec_from_path
    from screen_selector.capture.domain.temporal_identity import new_timeline_clip_id
    from screen_selector.selector.application.canvas.project_map.model import Scene, VisibleNode

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        layer = window.canvas_map_layer
        owner = layer.owner
        path = tmp_path / "repeated.png"
        image = QImage(640, 360, QImage.Format.Format_RGB32)
        image.fill(QColor("navy"))
        assert image.save(str(path))
        first = media_source_spec_from_path(str(path))
        second = replace(first, clip_id=new_timeline_clip_id())
        source = CaptureTemporalSourceService(owner.frames).revision_snapshot()
        assert owner.capture.controller.source_controller.replace_timeline_media_sources(
            [first, second], success_message="", expected_timeline_id=source["timeline_id"],
            expected_timeline_revision=source["timeline_revision"], on_committed=lambda: None, focus_frame_index=0)
        qtbot.waitUntil(lambda: owner.at_placement(0) and bool(owner.scene().nodes), timeout=30000)
        frame = owner.current
        assert owner.timeline_frame(1) == frame
        clip = Ref("clip", second.clip_id)
        # The visible neighbourhood ends at this clip. Its picture has no frame node.
        scene = Scene(clip, (VisibleNode(owner._index().nodes[clip], 0, 0),), (), False, ())
        monkeypatch.setattr(owner, "scene", lambda: scene)
        owner.present(replace(owner.view, display="show"), owner.revision)
        qtbot.waitUntil(lambda: layer._free and layer._clip_covers.get(clip) == frame
                        and set(layer._target) == {clip} and not layer._moving(), timeout=30000)
        assert frame not in layer._ix
        _render_at(layer, clip, layer.width() * 0.88)
        card = layer._on_screen(layer.drawing.chip_cells[layer._ix[clip]][1][0][0])
        seen = _record_hand_back(monkeypatch, layer)
        _wheel(layer, card.center(), 120)
        qtbot.waitUntil(lambda: owner.at_placement(1) and not layer.covers_image, timeout=30000)
        assert owner.current == frame and layer.view.isVisible() and len(seen) == 1
        top_left, width = _image_rect(window, layer)
        assert (top_left - seen[0].topLeft()).manhattanLength() < 3
        assert width == pytest.approx(seen[0].width(), rel=0.01)
    finally:
        window._closing_for_update = True
        window.close()


def _wheel_out_to_map(qtbot, window, layer):
    view = window.canvas_controller.primary_view
    for _ in range(12):
        if layer._free:
            break
        target = view if view.isVisible() else layer
        _wheel(target, QPointF(target.rect().center()), -120)
        _settle(qtbot, layer)
    assert layer._free, f"no overview after zooming out, Canvas scale {view.scale_factor:.3f}"


def _wheel_in_on(qtbot, layer, frame, point_of, notches=14):
    """Turn the wheel over a frame card until the map opens it."""
    owner = layer.owner
    for _ in range(notches):
        if owner.current == frame and not layer._free:
            return
        layer.repaint()
        card = layer._screen_rect(frame)
        assert card is not None
        _wheel(layer, point_of(card), 120)
        _settle(qtbot, layer)
    raise AssertionError(f"wheel did not open {frame}: current {owner.current}, free {layer._free}, "
                         f"card {layer._screen_rect(frame)}, pane {layer.width()}")


def _record_hand_back(monkeypatch, layer):
    seen = []
    original = layer._hand_back

    def record(screen_rect):
        seen.append(screen_rect)
        original(screen_rect)

    monkeypatch.setattr(layer, "_hand_back", record)
    return seen


def _record_opening(monkeypatch, layer):
    """The card as drawn when the frame starts to load (perspective included)."""
    drawn = []
    original = layer._open

    def record(ref, *args, **kwargs):
        rect = layer._geometry()[0][layer._ix[ref]]
        drawn.append(QRectF(rect) if rect is not None else None)
        original(ref, *args, **kwargs)

    monkeypatch.setattr(layer, "_open", record)
    return drawn


def _image_rect(window, layer):
    view = window.canvas_controller.primary_view
    area = layer.parentWidget()
    image = view.base_image
    top_left = view.mapTo(area, QPoint(0, 0))
    return QPointF(top_left), image.width() * view.scale_factor


@pytest.mark.parametrize("aim", ["card", "markup"])
def test_wheel_opens_a_neighbour_frame_and_keeps_the_zoom(frames_on_map, qtbot, monkeypatch, aim):
    window, layer, frames = frames_on_map
    owner, view = layer.owner, window.canvas_controller.primary_view
    target = frames[1]
    _wheel_out_to_map(qtbot, window, layer)
    qtbot.waitUntil(lambda: target in layer.drawing.cards, timeout=5000)
    seen = _record_hand_back(monkeypatch, layer)
    drawn = _record_opening(monkeypatch, layer)

    def point_of(card):
        if aim == "card":   # a free corner of the picture
            return QPointF(card.left() + card.width() * 0.15, card.top() + card.height() * 0.8)
        # Over the element drawn inside the card: the wheel still means "this frame".
        return card.center()

    _wheel_in_on(qtbot, layer, target, point_of)
    assert seen, "the frame opened without handing the camera back from its card"
    card = seen[-1]
    qtbot.wait(600)   # any late fit or recentring of Canvas would land here
    assert owner.current == target and not layer._free
    expected = card.width() / view.base_image.width()
    assert view.scale_factor == pytest.approx(expected, rel=0.03), "zoom jumped when the frame loaded"
    # The image takes the place and size of the card the user zoomed on, as it was drawn
    # (a neighbour is smaller in perspective), moved only if it left the pane.
    assert drawn and drawn[-1] is not None
    place = drawn[-1].translated(layer._nudge(drawn[-1]))
    assert card.width() == pytest.approx(drawn[-1].width(), rel=0.01)
    assert (card.topLeft() - place.topLeft()).manhattanLength() < 3
    top_left, width = _image_rect(window, layer)
    assert (top_left - card.topLeft()).manhattanLength() < 3 and width == pytest.approx(card.width(), rel=0.01)
    scale = window.findChild(QLabel, "canvasPaneScale_primary")
    assert scale.isVisible() and scale.text() == f"{view.scale_factor * 100:.0f} %"   # above the image: the kept zoom
    assert window.menuBar().isAncestorOf(window.statusBar())   # the messages take no row of their own


def test_the_menu_of_the_map_sends_its_objects_to_the_agent(frames_on_map, monkeypatch):
    window, layer, frames = frames_on_map
    named = []
    monkeypatch.setattr("screen_selector.selector.ui.canvas.project_map.layer.add_message_action",
                        lambda _menu, _widget, references: named.extend(references))
    element = next(ref for ref in layer._rows if ref.kind == "element")
    clip = next(ref for ref in layer.owner._index().nodes if ref.kind == "clip")  # one for the three captured frames
    for ref in (frames[1], element, clip):
        layer._menu_for(ref, window.mapToGlobal(window.rect().center()))
    for menu in layer.findChildren(QMenu):
        menu.close()
    assert named == [{"start_frame": 1, "end_frame": 1}, {"object_kind": "element", "id": element.id},
                     {"start_frame": 0, "end_frame": 2}]


def test_ctrl_and_shift_choose_what_goes_to_the_agent(frames_on_map, qtbot, monkeypatch):
    window, layer, frames = frames_on_map
    menus = []
    monkeypatch.setattr("screen_selector.selector.ui.canvas.project_map.layer.add_message_action",
                        lambda _menu, _widget, references: menus.append(references))
    monkeypatch.setattr(layer, "_node_at", lambda point: under[0])
    monkeypatch.setattr(layer, "_hit", lambda point: (under[0], None))
    ctrl, shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    element = next(ref for ref in layer._rows if ref.kind == "element")
    clip = next((ref for ref in layer._rows if ref.kind == "clip"), None)
    under = [None]
    opened = layer.owner.current

    def click(ref, modifiers=Qt.KeyboardModifier.NoModifier):
        under[0] = ref
        for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            QApplication.sendEvent(layer, QMouseEvent(
                kind, QPointF(9, 9), QPointF(layer.mapToGlobal(QPoint(9, 9))), Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton, modifiers))

    def menu_on(ref):
        under[0] = ref
        QApplication.sendEvent(layer, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(9, 9), layer.mapToGlobal(QPoint(9, 9))))
        for menu in layer.findChildren(QMenu):
            menu.close()
        return menus[-1]

    window.canvas_map_layer.go_home()
    layer._enter_free()
    click(frames[2], ctrl)
    click(frames[0], ctrl)
    click(element, ctrl)
    assert layer._chosen == (frames[2], frames[0], element)
    assert layer.owner.current == opened          # choosing does not open frames
    assert menu_on(frames[0]) == [{"start_frame": 0, "end_frame": 0}, {"start_frame": 2, "end_frame": 2},
                                  {"object_kind": "element", "id": element.id}]
    click(element, ctrl)
    click(frames[0], ctrl)
    assert layer._chosen == (frames[2],)
    assert menu_on(frames[1]) == [{"start_frame": 1, "end_frame": 1}]   # beside the set: only this frame
    assert layer._chosen == () and layer._selected == frames[1]
    click(frames[0], ctrl)
    click(frames[2], shift)                       # with everything between them on the timeline
    assert set(layer._chosen) == set(frames)
    assert menu_on(frames[1]) == [{"start_frame": 0, "end_frame": 2}]
    if clip is not None:
        monkeypatch.setattr(layer.owner, "clip_spans", lambda: {clip.id: (3, 6)})   # none of these is on the map
        click(clip, shift)
        assert set(layer._chosen) == {*frames, clip}
        assert menu_on(clip) == [{"start_frame": 0, "end_frame": 6}]
    layer.repaint()
    qtbot.keyClick(layer, Qt.Key.Key_Escape)
    assert layer._chosen == () and layer._free


def test_wheel_back_onto_the_current_frame_returns_at_the_same_zoom(frames_on_map, qtbot, monkeypatch):
    window, layer, frames = frames_on_map
    owner, view = layer.owner, window.canvas_controller.primary_view
    current = owner.current
    _wheel_out_to_map(qtbot, window, layer)
    seen = _record_hand_back(monkeypatch, layer)
    _wheel_in_on(qtbot, layer, current, lambda card: card.center())
    qtbot.wait(600)
    assert owner.current == current and not layer._free and seen
    assert view.scale_factor == pytest.approx(seen[-1].width() / view.base_image.width(), rel=0.03)


def test_first_wheel_from_a_fresh_window_opens_the_frame(frames_on_map, qtbot):
    """The first transition after start: no click needed."""
    window, layer, frames = frames_on_map
    _wheel_out_to_map(qtbot, window, layer)
    _wheel_in_on(qtbot, layer, frames[0], lambda card: card.center())
    assert layer.owner.current == frames[0]


def test_frame_that_drifted_off_screen_is_nudged_back_without_zooming_out(frames_on_map, qtbot, monkeypatch):
    window, layer, frames = frames_on_map
    owner, view = layer.owner, window.canvas_controller.primary_view
    target = frames[0]
    _wheel_out_to_map(qtbot, window, layer)
    qtbot.waitUntil(lambda: target in layer.drawing.cards, timeout=5000)
    seen = _record_hand_back(monkeypatch, layer)
    # Aim near the card's edge: zooming in pushes most of the card out of the pane.
    _wheel_in_on(qtbot, layer, target, lambda card: QPointF(card.right() - card.width() * 0.08, card.center().y()))
    qtbot.wait(600)
    assert owner.current == target and not layer._free and seen
    card = seen[-1]
    assert view.scale_factor == pytest.approx(card.width() / view.base_image.width(), rel=0.03)
    top_left, width = _image_rect(window, layer)
    pane = layer.parentWidget().rect()
    visible = min(top_left.x() + width, pane.right()) - max(top_left.x(), pane.left())
    assert visible >= min(width, pane.width()) * 0.3, "the opened frame is lost off screen"


def test_slow_frame_preparation_keeps_the_map_until_the_frame_arrives(frames_on_map, qtbot, monkeypatch):
    """A frame can take seconds to prepare (a slow disk, a huge image); the map waits for it."""
    import time

    from screen_selector.selector.application import capture_preview

    window, layer, frames = frames_on_map
    owner, view = layer.owner, window.canvas_controller.primary_view
    target = frames[1]
    assert layer.ENTER_TIMEOUT >= 15, "a live frame took 4.5 s to prepare; the map must wait for it"
    _wheel_out_to_map(qtbot, window, layer)
    qtbot.waitUntil(lambda: target in layer.drawing.cards, timeout=5000)
    digest = capture_preview.image_identity

    def slow(image):
        time.sleep(1.5)
        return digest(image)

    monkeypatch.setattr(capture_preview, "image_identity", slow)
    opened = []
    original_open = layer._open
    monkeypatch.setattr(layer, "_open", lambda ref, *a, **k: (opened.append(ref), original_open(ref, *a, **k)))
    seen = _record_hand_back(monkeypatch, layer)
    for _ in range(14):
        if layer._entering is not None:
            break
        card = layer._geometry()[0][layer._ix[target]]
        _wheel(layer, card.center(), 120)
        _settle(qtbot, layer)
    assert layer._entering is not None and owner.current != target, "the frame should still be loading"
    # The user keeps turning the wheel while it loads: the map follows, nothing reopens.
    card = layer._geometry()[0][layer._ix[target]]
    _wheel(layer, card.center(), 120)
    _settle(qtbot, layer)
    assert layer._free and opened == [target]
    qtbot.waitUntil(lambda: owner.current == target and not layer._free, timeout=10000)
    qtbot.wait(600)
    assert seen and view.scale_factor == pytest.approx(seen[-1].width() / view.base_image.width(), rel=0.03)


def test_wheel_on_a_cloud_picture_opens_that_frame_where_the_picture_is(map_layer, monkeypatch):  # noqa: F811
    """A frame shown only as a picture in another node's cloud opened by click, not by zoom."""
    current, display = map_layer
    clip, other = Ref("clip", "a"), Ref("clip", "b")
    image = Ref("frame", "linked", "material")
    layer = display([current, clip, other, image], (
        Link("in_clip", current, clip), Link("next_clip", clip, other), Link("in_clip", image, other),
    ))
    hub = layer._ix[other]
    _render_at(layer, other, layer.width() * 1.3)
    card = layer.drawing.chip_cells[hub][1][0][0]
    layer._centre += (card.center() - QPointF(layer.rect().center())) / layer._scale
    layer.repaint()
    spread, cells = layer.drawing.chip_cells[hub]
    card, picture = cells[0][0], cells[0][1]
    # The pan may have moved the sheet without recomputing its hit regions.
    card = layer._on_screen(card)
    assert (card.center() - QPointF(layer.rect().center())).manhattanLength() < 1
    assert picture == image and spread >= 0.5 and card.width() >= 0.42 * layer.width()
    opened = []
    monkeypatch.setattr(layer, "_open", lambda ref, *args, **kwargs: opened.append((ref, kwargs)))
    layer._open_zoomed_frame(card.center())
    assert [ref for ref, _ in opened] == [image]
    assert opened[0][1]["chip"] == (other, image) and opened[0][1]["drawn"] == card
    # On arrival the image replaces the picture the user zoomed on, not the frame's own card.
    entry = layer._begin_entering(image, card, (other, image))
    assert layer._arrival_rect(entry) == card
    assert layer._geometry()[0][layer._ix[image]] != card


def test_zooming_out_past_a_branch_returns_to_the_whole_map(map_layer, monkeypatch):  # noqa: F811
    """After a jump the scene may be one branch; zooming out at its edge widens it, step by step."""
    current, display = map_layer
    other = Ref("frame", "next", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    owner = layer.owner
    owner.present(replace(owner.view, focus=current, hops=2, limit=40), owner.revision)
    scene = owner.scene()
    monkeypatch.setattr(owner, "scene", lambda: replace(scene, truncated=True))
    anchor = QPointF(layer.rect().center())
    layer.zoom_free(3.0, anchor)
    layer._map_wheel_finished(-120, anchor)
    assert owner.view.focus == current and owner.view.hops == 2, "not at the edge yet: nothing changes"
    steps = []
    for _ in range(4):
        layer.zoom_free(0.001, anchor)
        assert layer._scale == pytest.approx(layer._min_free_scale())
        layer._map_wheel_finished(-120, anchor)
        steps.append((owner.view.focus, owner.view.hops, owner.view.limit))
    assert steps == [(None, 4, 80), (None, 6, 160), (None, 8, 256), (None, 8, 256)]
    assert "Карта расширена" in layer.window().statusBar().currentMessage()
    # Only the overview is wider. The view the user set is there for the image and for the gear.
    chosen = owner.user_view
    assert (chosen.focus, chosen.hops, chosen.limit) == (current, 2, 40)
    ways = []
    for back in (layer.go_home, layer.go_back, layer.go_back):
        back()
        ways.append((owner.view.focus, owner.view.hops, owner.view.limit))
    assert ways == [(None, 2, 40), (None, 8, 256), (None, 6, 160)]
    layer._leave_free()
    assert owner.view == chosen


def test_at_the_closest_zoom_the_wheel_opens_a_smaller_picture(map_layer, monkeypatch):  # noqa: F811
    """Perspective keeps far pictures under 0.42 of the pane even at the zoom limit."""
    current, display = map_layer
    other = Ref("frame", "next", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    picture = QRectF(300, 200, 0.39 * layer.width(), 0.22 * layer.width())
    monkeypatch.setattr(layer, "_frame_under", lambda point: (other, picture, None))
    opened = []
    monkeypatch.setattr(layer, "_open", lambda ref, *args, **kwargs: opened.append(ref))
    layer._scale = layer._clamp_free(float("inf")) / 2
    layer._open_zoomed_frame(picture.center())
    assert opened == [], "below the limit the picture must still grow to 0.42 of the pane"
    layer._scale = layer._clamp_free(float("inf"))
    layer._open_zoomed_frame(picture.center())
    assert opened == [other]


def test_tall_picture_opens_when_it_fills_the_height_of_the_pane(map_layer, monkeypatch):  # noqa: F811
    current, display = map_layer
    other = Ref("frame", "tall", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    picture = QRectF(0, 0, 0.18 * layer.width(), 0.9 * layer.height())
    monkeypatch.setattr(layer, "_frame_under", lambda point: (other, picture, None))
    opened = []
    monkeypatch.setattr(layer, "_open", lambda ref, *args, **kwargs: opened.append(ref))
    layer._open_zoomed_frame(picture.center())
    assert opened == [other]


def test_stacks_put_the_frame_viewed_last_on_top(frames_on_map, qtbot):
    """Order comes from the Canvas image history (arrows above Canvas), the agent's views too."""
    window, layer, frames = frames_on_map
    owner = layer.owner
    history = window.canvas_image_history
    for ref in (frames[1], frames[0], frames[2]):   # as an agent or the user opens them
        owner.navigate(ref, owner.revision)
        qtbot.waitUntil(lambda ref=ref: owner.current == ref, timeout=10000)
        qtbot.wait(700)                           # longer than a passing image
    shown = history.last_shown()
    assert shown[frames[0].id] > shown[frames[1].id]
    qtbot.waitUntil(lambda: layer._sides.get("before") and set(layer._sides["before"]) == set(frames[:2]),
                    timeout=10000)
    # Nearest first would put frame 1 on top; frame 0 was viewed later.
    assert layer._sides["before"] == [frames[0], frames[1]]
    stack = layer.stacks["before"]
    qtbot.waitUntil(lambda: [entry[0] for entry in stack.entries] == [frames[0], frames[1]], timeout=5000)


def test_piles_and_clouds_put_the_frame_viewed_last_on_top(map_layer, monkeypatch):  # noqa: F811
    current, display = map_layer
    hub = Ref("clip", "clip")
    images = [Ref("frame", str(i), "material") for i in range(6)]
    layer = display([current], ())
    viewed = {images[4]: 20.0, images[1]: 10.0}
    monkeypatch.setattr(layer, "_viewed", lambda: viewed)
    layer = display([current, hub, *images], tuple(Link("in_clip", ref, hub) for ref in [current, *images]))
    i = layer._ix[hub]
    assert [layer._refs[m] for m in layer._piles[i][:2]] == [images[4], images[1]]
    # Folded, the pile lies where its top picture will be when it spreads: zooming on the
    # pile keeps that picture under the pointer until it opens.
    _render_at(layer, hub, 40)
    assert layer.drawing.pile_spread[i] == 0
    top = layer._ix[images[4]]
    folded = layer._geometry()[0][top]
    assert (folded.center() - layer._screen_rect(images[4]).center()).manhattanLength() < 3
    # A cloud of pictures puts the viewed frame first: drawn on top, at the cloud's centre.
    label = Ref("class", "c", "dataset")
    layer = display([current, label, images[0], images[4]], (
        Link("next_frame", current, images[0]), Link("next_frame", current, images[4]),
        Link("assigned_class", images[0], label), Link("assigned_class", images[4], label),
    ))
    assert layer._chip_images[layer._ix[label]][:2] == [images[4], images[0]]


def test_agent_activity_covers_the_action_and_a_short_afterglow():
    from time import monotonic

    from ai_agent import activity

    assert not activity.is_agent_acting(monotonic() + activity.AFTERGLOW + 1)
    with activity.agent_acting():
        assert activity.is_agent_acting()
        with activity.agent_acting():
            assert activity.is_agent_acting()
    ended = monotonic()
    assert activity.is_agent_acting(ended + activity.AFTERGLOW / 2)   # a frame may arrive later
    assert not activity.is_agent_acting(ended + activity.AFTERGLOW + 0.01)


def test_images_the_agent_opened_can_be_left_out_of_stack_order(frames_on_map, qtbot, monkeypatch):
    from ai_agent import activity

    window, layer, frames = frames_on_map
    owner, history = layer.owner, window.canvas_image_history
    monkeypatch.setattr(activity, "AFTERGLOW", 1.0)

    def show(ref, *, agent=False):
        if agent:
            with activity.agent_acting():
                owner.navigate(ref, owner.revision)
        else:
            owner.navigate(ref, owner.revision)
        qtbot.waitUntil(lambda: owner.current == ref, timeout=10000)
        qtbot.wait(1300)   # past the dwell and the agent's afterglow

    show(frames[1])
    show(frames[0], agent=True)
    show(frames[2])
    everyone, mine = history.last_shown(), history.last_shown(include_agent=False)
    assert everyone[frames[0].id] > everyone[frames[1].id]
    # Without the agent frame 0 keeps only its earlier user view (when it was captured).
    assert mine[frames[0].id] < mine[frames[1].id]
    qtbot.waitUntil(lambda: layer._sides.get("before") == [frames[0], frames[1]], timeout=10000)
    layer.set_appearance(replace(layer.appearance, agent_views=False))
    qtbot.waitUntil(lambda: layer._sides.get("before") == [frames[1], frames[0]], timeout=10000)


def test_map_learns_of_a_drawn_and_a_recorded_change_without_other_signals(frames_on_map, qtbot, monkeypatch):
    """Drawing sends only element_created; nudging and describing only reach the project history."""
    from screen_selector.selector.ui.canvas.elements.lifecycle_helpers import register_created_element

    window, layer, frames = frames_on_map
    # A drawn element starts voice annotation; there is no speech model in tests.
    monkeypatch.setattr(window.ui_manager, "_proceed_with_new_annotation", lambda target: None)
    owner, canvas = layer.owner, window.canvas_controller
    qtbot.waitUntil(lambda: owner.index_state == "ready", timeout=10000)

    def on_map(ref):
        return ref in {node.node.ref for node in owner.scene().nodes}

    from screen_selector.selector.domain.models import ElementType

    # As the rectangle tool finishes: the element enters the graph, then is registered.
    elements = canvas.element_controller
    item = elements._finish_creating_element(QRectF(40, 40, 60, 30), element_type=ElementType.GENERIC,
                                             name_prefix="Element")
    register_created_element(elements, item, "rectangle")
    qtbot.waitUntil(lambda: on_map(Ref("element", item.id)), timeout=10000)
    # A nudge with the arrows (a recorded change) reaches the map through the history;
    # a save or a clean mark (state_changed without a new position) rebuilds nothing.
    from screen_selector.selector.ui.authoring.frames.context import selected_frames
    from screen_selector.selector.ui.authoring.frames.geometry import nudge

    history = window.project_undo_service
    qtbot.wait(400)
    built = owner.revision
    history.state_changed.emit()
    qtbot.wait(400)
    assert owner.revision == built
    assert nudge(canvas, selected_frames(canvas), 1, 0)
    qtbot.waitUntil(lambda: owner.revision != built, timeout=10000)


def test_double_click_beside_the_image_opens_the_frame_for_markup(qtbot, frames_on_map):
    """Its first click moves the timeline and starts loading the frame, the second one must not be refused."""
    window, layer, frames = frames_on_map
    view, target = window.canvas_controller.primary_view, frames[1]
    for _ in range(8):
        if target in layer.drawing.cards and layer.isVisible():
            break
        _wheel(view, QPointF(view.rect().center()), -120)
        _settle(qtbot, layer)
        layer.repaint()
    assert not layer._free and layer.owner.current != target
    point = layer.drawing.cards[target].center().toPoint()
    QTest.mouseClick(layer, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseDClick(layer, Qt.MouseButton.LeftButton, pos=point)
    qtbot.waitUntil(lambda: layer.owner.current == target and layer._share() > 0.62, timeout=20000)
