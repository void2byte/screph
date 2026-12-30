"""Zoom targets follow the visible picture, including a clip without a frame node."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QTransform, QWheelEvent
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.canvas.project_map.model import Link, Node, Ref
from tests.test_canvas_project_map_drawing import _place, stand  # noqa: F401
from tests.test_canvas_project_map_frame_entry import _wheel


def _point(card, angle):
    offset = QPointF(card.width() * 0.21, card.height() * -0.15)
    return card.center() + QTransform().rotate(angle).map(offset)


def _cell(layer, hub, key):
    cells = layer.drawing.chip_cells[layer._ix[hub]][1]
    return next((layer._on_screen(card), angle) for card, ref, angle, alpha in cells
                if key == ref and alpha > 0.5)


@pytest.mark.parametrize("kind", ["cover", "clip", "section"])
def test_zoom_follows_the_same_rotated_picture_until_dispatch(stand, monkeypatch, kind):
    frame = Ref("frame", "shared@rev:0")
    hub = Ref("clip_group" if kind == "section" else "clip", "target")
    key = hub if kind == "cover" else frame
    layer = stand.display([stand.current], ())
    monkeypatch.setattr(layer.owner, "clip_cover", lambda ref, revision: frame)
    if kind == "cover":
        stand.display([stand.current, Node(hub, entry=7, clip_order=1)], ())
    else:
        links = [Link("in_clip" if kind == "clip" else "assigned_dataset", frame, hub, index=7),
                 Link("next_frame", stand.current, frame)]
        stand.display([stand.current, hub, frame], links)
    positions = {stand.current: (-8, -8), hub: (0, 0)}
    if kind != "cover":
        positions[frame] = (8, 8)
    _place(layer, positions)
    stand.look(hub, 36)
    requests = []
    monkeypatch.setattr(layer.owner, "navigate", lambda ref, rev, **kw: requests.append((ref, kw)))
    point = _point(*_cell(layer, hub, key))
    for _ in range(7):
        _wheel(layer, point, 120)
        stand.qtbot.waitUntil(lambda: not layer._moving() and layer._pending_open is None, timeout=10000)
        card, angle = _cell(layer, hub, key)
        assert (_point(card, angle) - point).manhattanLength() < 0.1
        if requests:
            break
    assert requests == [(key, {"index": None if kind == "section" else 7, "nearest": kind == "section"})]
    assert layer._entering.frame == frame
    assert layer._entering.chip == (hub, key)
    assert layer._entering.drawn == card
    assert layer._arrival_rect(layer._entering) == card
    _wheel(layer, point, -12)
    assert layer._entering is None and layer._pending_open is None


def test_zero_vertical_delta_preserves_pending_entry_and_reverse_cancels_it(stand, monkeypatch):
    other = Ref("frame", "next", "material")
    layer = stand.display([stand.current, other], (Link("next_frame", stand.current, other),))
    stand.look(other, layer.width() * 0.35)
    point = layer._on_screen(layer.drawing.cards[other]).center()
    opened = []
    monkeypatch.setattr(layer, "_open", lambda ref, **kw: opened.append(ref))
    _wheel(layer, point, 60)
    assert layer._pending_open == point
    for phase in (Qt.ScrollPhase.ScrollBegin, Qt.ScrollPhase.NoScrollPhase, Qt.ScrollPhase.ScrollEnd):
        for pixels in (QPoint(), QPoint(18, 0)):
            QApplication.sendEvent(layer, QWheelEvent(point, point, pixels, QPoint(), Qt.MouseButton.NoButton,
                                                      Qt.KeyboardModifier.NoModifier, phase, False))
            assert layer._pending_open == point
    layer._redraw()
    assert layer._pending_open == point
    stand.qtbot.waitUntil(lambda: bool(opened), timeout=10000)
    assert opened == [other]
    _wheel(layer, point, 12)
    assert layer._pending_open == point
    _wheel(layer, point, -12)
    assert layer._pending_open is None
    stand.qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
    assert opened == [other]


def test_zoom_tracks_the_top_card_as_a_pile_unfolds(stand, monkeypatch):
    clip = Ref("clip", "pile")
    frames = [Ref("frame", str(i), "material") for i in range(3)]
    layer = stand.display([stand.current, clip, *frames], [
        Link("in_clip", ref, clip) for ref in (stand.current, *frames)])
    _place(layer, {stand.current: (-8, -8), clip: (0, 0), frames[0]: (2, 0),
                   frames[1]: (0, 2), frames[2]: (5, 5)})
    stand.look(clip, 40)
    top = layer._piles[layer._ix[clip]][0]
    target = layer._refs[top]
    point = _point(layer._on_screen(layer.drawing.cards[target]), layer.drawing.pile_turn[top][0])
    assert layer._displayed_picture(point)[0] == target
    opened = []
    monkeypatch.setattr(layer, "_open", lambda ref, **kw: opened.append(ref))
    for _ in range(5):
        layer.zoom_free(2, point)
        card = layer._geometry()[0][top]
        turn = layer.drawing.pile_turn.get(top, (0.0,))[0]
        assert (_point(card, turn) - point).manhattanLength() < 0.1
        if opened:
            break
    assert opened == [target]


def test_arrival_follows_cell_identity_and_drops_expired_source(stand, monkeypatch):
    hub = Ref("clip", "reordered")
    frame = Ref("frame", "linked", "material")
    layer = stand.display([stand.current, hub, frame], (Link("in_clip", frame, hub),))
    stand.look(hub, 300)
    before, after = QRectF(20, 10, 120, 80), QRectF(50, 20, 140, 90)
    entry = layer._begin_entering(frame, before, (hub, frame))
    layer._geometry()
    layer.drawing.chip_cells[layer._ix[hub]] = (1, [(before, stand.current, 0, 1), (after, frame, 0, 1)])
    assert layer._arrival_rect(entry) == after
    layer.drawing.chip_cells.clear()
    assert layer._arrival_rect(entry) == before
    layer._entering = replace(entry, started=entry.started - layer.ENTER_TIMEOUT)
    assert not layer._opening() and layer._entering is None
    layer._entering = entry
    monkeypatch.setattr(type(layer.owner), "entry_source", property(lambda self: ("different",)))
    assert not layer._arrived(frame) and layer._entering is None


def test_timeline_repeated_source_waits_for_the_latest_placement(stand, monkeypatch):
    layer = stand.display([stand.current], ())
    # The playhead can already have reached the requested index before the image is published.
    published = [1]
    fitted = []
    monkeypatch.setattr(layer.owner, "timeline_frame", lambda index: stand.current)
    monkeypatch.setattr(layer.owner, "at_placement", lambda index: published[0] == index)
    monkeypatch.setattr(layer, "_fit_canvas", lambda: fitted.append(published[0]))
    layer._timeline_activated(2)
    layer._timeline_activated(0)
    assert not layer.covers_image and fitted == []
    for index in (2, 0, 0):
        published[0] = index
        layer._image_changed()
    assert fitted == [0] and layer._entering is None
