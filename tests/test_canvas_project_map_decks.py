"""Clips and sections as decks of frames: what lies in a deck and which card the wheel brings close."""

from dataclasses import replace

from PySide6.QtCore import QPointF, QSizeF

from screen_selector.selector.application.canvas.project_map.decks import CARD_LIMIT, deck_scene
from screen_selector.selector.application.canvas.project_map.model import Ref, View
from screen_selector.selector.ui.canvas.project_map import indexing
from screen_selector.selector.ui.canvas.project_map.decks import deck_plan
from tests.canvas_project_map_stand import _wheel
from tests.test_canvas_project_map_drawing import stand  # noqa: F401


def _frame(asset, n=0):
    return Ref("frame", f"{asset}@r1:{n}")


def _graph():
    """An image, a clip of five frames, a section of three images, a long video."""
    clips, start = [], 0
    for n, count in enumerate((1, 5, 1, 1, 1, 200)):
        clips.append((f"c{n}", f"clip {n}", f"a{n}", "r1", start, start + count - 1, 0, count, "", ""))
        start += count
    section = {"group_id": "s", "label": "Section", "entry_clip_id": "c2", "entry_frame_offset": 0,
               "member_clip_ids": ["c2", "c3", "c4"], "branch_element_id": "e"}
    marked = {"geometry_source_frame_ref": _frame("a5", 77).id, "geometry_source_size_px": {"w": 100, "h": 50}}
    data = indexing.MapInput("", "t", 1, (("e", "e", "", "", indexing._encode(marked)),), (), (), (),
                             tuple(clips), (indexing._encode(section),), None, None)
    return indexing.build_index(data, {}, lambda: None).graph


def test_frames_are_the_nodes_and_a_clip_or_a_section_is_their_deck():
    scene = deck_scene(_graph(), View())
    decks = {deck.ref: deck for deck in scene.decks}
    assert decks[Ref("clip", "c1")].frames == tuple(_frame("a1", n) for n in range(5))
    assert decks[Ref("clip_group", "s")].frames == (_frame("a2"), _frame("a3"), _frame("a4"))
    video = decks[Ref("clip", "c5")]
    assert video.total == 200 and len(video.frames) <= CARD_LIMIT + 1 and _frame("a5", 77) in video.frames
    refs = {row.node.ref for row in scene.nodes}
    assert _frame("a0") in refs and {ref for ref in refs if ref.kind in ("clip", "clip_group")} == set(decks)
    assert not {link.kind for link in scene.links} & {"in_clip", "next_frame", "next_clip"}


def test_an_opening_deck_never_shrinks_its_cards_and_fits_the_pane():
    pane = QSizeF(1200, 800)
    plan = deck_plan([0.56] * 24, pane, QSizeF(1100, 700), 120.0, 0.5)
    widths, scale = [], plan.closed
    while scale < plan.opened * 1.1:
        widths.append(plan.place(23, QPointF(), scale, plan.spread(scale))[0].width())
        scale *= 1.03
    assert plan.spread(plan.closed) == 0.0 and plan.spread(plan.opened) == 1.0
    assert all(b >= a - 1e-6 for a, b in zip(widths, widths[1:]))
    cards = [plan.place(k, QPointF(), plan.opened, 1.0)[0] for k in range(24)]
    assert not any(a.intersects(b) for n, a in enumerate(cards) for b in cards[n + 1:])
    assert max(c.right() for c in cards) - min(c.left() for c in cards) <= pane.width()
    assert max(c.bottom() for c in cards) - min(c.top() for c in cards) <= pane.height()


def test_the_wheel_brings_the_card_under_the_pointer_into_the_working_area(stand, monkeypatch):  # noqa: F811
    layer = stand.display([stand.current], ())
    scene, deck = deck_scene(_graph(), View()), Ref("clip_group", "s")
    monkeypatch.setattr(layer.owner, "whole_scene", lambda **_: scene, raising=False)
    opened, look = [], layer.appearance
    monkeypatch.setattr(layer, "_open", lambda ref, *_, **__: opened.append(ref))
    try:
        layer.set_appearance(replace(look, extent="whole", clips="decks"))
        stand.qtbot.waitUntil(lambda: layer._whole and deck in layer._target and not layer._moving(), timeout=30000)
        layer.fit_all(remember=False)
        stand.qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
        layer.repaint()
        pile = layer._geometry()[0][layer._ix[deck]]
        at = QPointF(pile.left() + 6, pile.center().y())   # the first card shows from under the others
        for _ in range(14):
            if opened:
                break
            _wheel(layer, at, 120)
            stand.qtbot.waitUntil(lambda: not layer._free_wheel.running and not layer._moving(), timeout=5000)
            layer.repaint()
            assert opened or layer._decks.aim == _frame("a2")
        card = layer._geometry()[0][layer._ix[_frame("a2")]]
        assert opened[:1] == [_frame("a2")] and not layer._paint_errors
        assert (card.center() - layer.rect().center()).manhattanLength() < 0.1 * layer.width()
    finally:
        layer.set_appearance(look)


def test_the_set_for_the_agent_is_marked_on_the_cards_of_an_open_deck(stand, monkeypatch):  # noqa: F811
    layer = stand.display([stand.current], ())
    scene, deck, frame = deck_scene(_graph(), View()), Ref("clip_group", "s"), _frame("a3")
    monkeypatch.setattr(layer.owner, "whole_scene", lambda **_: scene, raising=False)
    look = layer.appearance
    try:
        layer.set_appearance(replace(look, extent="whole", clips="decks"))
        stand.qtbot.waitUntil(lambda: layer._whole and deck in layer._target and not layer._moving(), timeout=30000)
        layer.fit_all(remember=False)
        stand.qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
        layer._chosen = (frame,)
        layer._decks.approach(layer._ix[deck])
        stand.qtbot.waitUntil(lambda: bool(layer._decks.open()) and not layer._moving(), timeout=30000)
        marked = []
        monkeypatch.setattr(layer, "_outline_chosen", lambda painter, card, *_: marked.append(card))
        layer._decks._picture = None
        layer.repaint()
        card = layer._geometry()[0][layer._ix[frame]]
        assert marked and all(rect == card for rect in marked) and not layer._paint_errors
    finally:
        layer.set_appearance(look)


def test_wheel_reacquires_a_single_frame_after_a_miss_at_the_same_pointer(stand, monkeypatch):  # noqa: F811
    layer = stand.display([stand.current], ())
    scene, frame = deck_scene(_graph(), View()), _frame("a0")
    monkeypatch.setattr(layer.owner, "whole_scene", lambda **_: scene, raising=False)
    opened, look = [], layer.appearance
    monkeypatch.setattr(layer, "_open", lambda ref, *_, **__: opened.append(ref))
    try:
        layer.set_appearance(replace(look, extent="whole", clips="decks"))
        stand.qtbot.waitUntil(lambda: layer._whole and frame in layer._target and not layer._moving(), timeout=30000)
        point = QPointF(layer.rect().center())
        layer._decks.leave()
        layer._centre = QPointF(-1000, -1000)
        layer._scale = layer._decks._work_scale(layer._ix[frame]) / 2
        layer._redraw()
        layer.repaint()
        layer._decks.take_aim(point)
        assert layer._decks.aim is None
        # The map pans beneath a stationary pointer. A previous miss must not lock the wheel.
        layer._centre = QPointF(*layer._target[frame])
        layer._redraw()
        layer.repaint()
        _wheel(layer, point, 120)
        stand.qtbot.waitUntil(lambda: not layer._free_wheel.running, timeout=5000)
        assert opened == [frame] and layer._decks.aim == frame
    finally:
        layer.set_appearance(look)
