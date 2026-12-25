"""The panel of a composite frame: dense packing, rearranging, recovery, pixels and markup."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QColor, QImage, QPainter

from screen_selector.selector.application.frame_layout import (
    BACKGROUND, BORDER, BORDER_OFFSET, BOTTOM, GAP, RIGHT, FrameLayout, Layer, LayoutEditError, LayoutMoveMap, Rect,
    add_piece, compose, infer_layout, move_piece, moves_between, rearranged_layers, remove_piece, repack, trim,
)
from screen_selector.selector.domain.geometry import GeometryV1
from visual_authoring.geometry import GeometryBounds


def _image(width, height, color):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    return image


def _apart(layout):
    rects = layout.rects()
    return all(not a.intersects(b, layout.gap) for index, a in enumerate(rects) for b in rects[index + 1:])


def _packed(sizes, base=(1920, 1032)):
    layout = FrameLayout.plain(base)
    for size in sizes:
        layout, _piece = add_piece(layout, size, {"capture_provenance": "attached_frame_cut"})
    return layout


def test_new_pieces_fill_free_space_before_the_panel_grows():
    cuts = [(370, 200), (500, 200), (300, 100), (640, 180), (200, 200), (900, 60), (120, 120), (400, 90)]
    layout = _packed(cuts)
    assert layout.base == Rect(0, 0, 1920, 1032) and layout.size[0] == 1920  # the frame keeps its width
    assert [piece.id for piece in layout.pieces] == [f"p{index}" for index in range(1, 9)]
    assert _apart(layout) and all(piece.rect.y >= 1032 + GAP for piece in layout.pieces)
    assert all(piece.rect.right <= layout.size[0] and piece.rect.bottom <= layout.size[1] for piece in layout.pieces)
    # The first row is filled left to right at a constant gap; nothing is a full-width strip.
    first, second, third = (piece.rect for piece in layout.pieces[:3])
    assert (first.x, first.y) == (0, 1032 + GAP) and (second.x, second.y) == (370 + GAP, 1032 + GAP)
    assert (third.x, third.y) == (370 + GAP + 500 + GAP, 1032 + GAP)
    strips = 1032 + sum(height for _width, height in cuts)  # one strip per cut, as before
    assert layout.size[1] < 1032 + 2 * (200 + GAP) + 100 < strips
    # A piece wider than the frame widens the panel; an edge can still be asked for.
    wide, piece = add_piece(layout, (2000, 50), {})
    assert wide.size[0] == 2000 and piece.rect.x == 0 and _apart(wide)
    right, piece = add_piece(FrameLayout.plain((200, 100)), (60, 150), {}, RIGHT)
    assert piece.rect == Rect(200 + GAP, 0, 60, 150) and right.size == (272, 150)
    below, piece = add_piece(FrameLayout.plain((200, 100)), (60, 40), {}, BOTTOM)
    assert piece.rect == Rect(0, 100 + GAP, 60, 40) and below.size == (200, 152)
    with pytest.raises(ValueError):
        add_piece(layout, (1, 1), {}, "left")


def test_pieces_asked_below_or_beside_the_frame_fill_free_cells_before_the_panel_grows():
    """"Below" and "to the right" are regions, not a stack at the edge (the markup project had p13…p18 in a column)."""
    layout = FrameLayout((1920, 1556), Rect(0, 0, 1920, 1032), (
        Piece_("p1", 0, 1044, 404, 300), Piece_("p2", 416, 1044, 262, 152), Piece_("p3", 0, 1356, 460, 200)))
    grown = layout
    for size in ((60, 60), (80, 80), (120, 100), (110, 100), (80, 80), (80, 80)):
        grown, piece = add_piece(grown, size, {}, BOTTOM)
        assert piece.rect.y >= 1032 + GAP  # under the frame's own image
    assert grown.size == (1920, 1556) and _apart(grown)  # the panel did not grow at all
    assert all(piece.rect.x > 0 for piece in grown.pieces[3:])  # nothing went under p3 at the left edge
    # Only a piece that fits nowhere grows the panel, by as little as it can.
    wide, piece = add_piece(layout, (1500, 300), {}, BOTTOM)
    assert piece.rect == Rect(0, 1568, 1500, 300) and wide.size == (1920, 1868)
    # Beside the frame: a column to its right that fills before the panel widens again.
    beside = FrameLayout.plain((200, 300))
    for _ in range(3):
        beside, piece = add_piece(beside, (50, 80), {}, RIGHT)
    assert [piece.rect for piece in beside.pieces] == [
        Rect(212, 0, 50, 80), Rect(212, 92, 50, 80), Rect(212, 184, 50, 80)]
    assert beside.size == (262, 300)


def test_pieces_move_are_removed_repacked_and_trimmed():
    layout = FrameLayout((400, 900), Rect(0, 0, 400, 300), (
        Piece_("p1", 0, 300, 100, 80), Piece_("p2", 0, 380, 200, 80), Piece_("p3", 0, 460, 90, 200),
        Piece_("p4", 0, 660, 60, 60)))
    packed = repack(layout)
    assert packed.base == layout.base and _apart(packed) and packed.size[0] == 400
    assert packed.size[1] == 300 + GAP + 200 < 900 - 180  # one row under the frame instead of four strips
    assert {piece.id: (piece.rect.w, piece.rect.h) for piece in packed.pieces} == {
        "p1": (100, 80), "p2": (200, 80), "p3": (90, 200), "p4": (60, 60)}
    assert packed.piece("p3").rect == Rect(0, 312, 90, 200)  # tallest first
    moves = moves_between(layout, packed)
    assert (Rect(0, 460, 90, 200), 0, -148) in moves and len(moves) == 4

    moved = move_piece(layout, "p4", 300, 320)
    assert moved.piece("p4").rect == Rect(300, 320, 60, 60) and moved.size == (400, 900)
    assert trim(moved).size == (400, 660)
    assert move_piece(layout, "p4", 500, 0).size == (560, 900)  # the panel grows to hold it
    for target, code, subject in (((10, 10), "layout.overlap", "base"), ((50, 350), "layout.overlap", "p1"),
                                  ((-1, 700), "layout.outside", "p4")):
        with pytest.raises(LayoutEditError) as refused:
            move_piece(layout, "p4", *target)
        assert (refused.value.code, refused.value.subject) == (code, subject)
    with pytest.raises(LayoutEditError) as missing:
        move_piece(layout, "p9", 0, 0)
    assert missing.value.code == "layout.piece_missing"
    without = remove_piece(layout, "p4")
    assert [piece.id for piece in without.pieces] == ["p1", "p2", "p3"] and without.size == (400, 660)
    assert without.next_piece_id() == "p4" and layout.next_piece_id() == "p5"

    record = packed.to_record()
    assert FrameLayout.from_record(record, packed.size) == packed
    assert FrameLayout.from_record(record, (1, 1)) is None  # another image
    overlapping = {**record, "pieces": [record["pieces"][0], {**record["pieces"][1], "rect": record["pieces"][0]["rect"]}]}
    assert FrameLayout.from_record(overlapping, packed.size) is None
    assert FrameLayout.from_record({"schema": "other"}, packed.size) is None
    assert packed.region_of(5, 5) == "base" and packed.region_of(10, 320) == "p3" and packed.region_of(399, 400) == ""


def Piece_(piece_id, x, y, w, h):
    from screen_selector.selector.application.frame_layout import Piece

    return Piece(piece_id, Rect(x, y, w, h), {})


def _legacy(base, additions):
    """A frame grown the old way: transparent canvas, images at the right edge or below."""
    image = base.convertToFormat(QImage.Format.Format_RGBA8888)
    for added, side in additions:
        if side == RIGHT:
            size, at = (image.width() + added.width(), max(image.height(), added.height())), (image.width(), 0)
        else:
            size, at = (max(image.width(), added.width()), image.height() + added.height()), (0, image.height())
        grown = QImage(size[0], size[1], QImage.Format.Format_RGBA8888)
        grown.fill(QColor(0, 0, 0, 0))
        painter = QPainter(grown)
        painter.drawImage(0, 0, image)
        painter.drawImage(at[0], at[1], added)
        painter.end()
        image = grown
    return image


def test_unrecorded_panel_is_recovered_from_its_transparency():
    grown = _legacy(_image(200, 100, "#aa0000"), [
        (_image(60, 40, "#0000aa"), BOTTOM), (_image(30, 20, "#00aa00"), RIGHT), (_image(120, 50, "#aaaa00"), BOTTOM)])
    layout = infer_layout(grown)
    assert not layout.recorded and layout.size == (230, 190) and layout.base == Rect(0, 0, 200, 100)
    # The order of recovery is not the order of attaching; the rectangles are the attached images.
    assert sorted(piece.id for piece in layout.pieces) == ["p1", "p2", "p3"]
    assert sorted((piece.rect.x, piece.rect.y, piece.rect.w, piece.rect.h) for piece in layout.pieces) == [
        (0, 100, 60, 40), (0, 140, 120, 50), (200, 0, 30, 20)]
    assert all(piece.origin == {"capture_provenance": "inferred"} for piece in layout.pieces)
    # An opaque image and what cannot be separated stay the frame's own image.
    plain = infer_layout(_image(200, 100, "#aa0000"))
    assert plain.pieces == () and plain.base == Rect(0, 0, 200, 100) and not plain.recorded
    full = infer_layout(_legacy(_image(200, 100, "#aa0000"), [(_image(200, 40, "#0000aa"), BOTTOM)]))
    assert full.pieces == () and full.base == Rect(0, 0, 200, 140)


def _canvas(size, blocks):
    """A transparent canvas with opaque blocks: how panels were composed by hand before layouts."""
    image = QImage(size[0], size[1], QImage.Format.Format_RGBA8888)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    for rect, color in blocks:
        painter.fillRect(*rect, QColor(color))
    painter.end()
    return image


def test_hand_composed_panels_are_recovered_around_the_frame():
    # A screen frame with cuts put side by side under it and one beside it.
    layout = infer_layout(_canvas((2223, 1677), [
        ((0, 0, 1920, 1032), "#203040"), ((1920, 0, 303, 230), "#aa0000"), ((0, 1032, 775, 645), "#00aa00"),
        ((800, 1032, 60, 110), "#0000aa")]))
    assert layout.base == Rect(0, 0, 1920, 1032) and not layout.recorded
    assert [piece.rect for piece in layout.pieces] == [
        Rect(1920, 0, 303, 230), Rect(0, 1032, 775, 645), Rect(800, 1032, 60, 110)]
    packed = repack(layout)
    assert packed.base == layout.base and packed.size == (1920, 1032 + GAP + 645) and _apart(packed)
    # The corner is transparent: the frame's own image is the topmost area and keeps its place.
    centred = infer_layout(_canvas((1920, 1682), [
        ((745, 392, 430, 270), "#203040"), ((0, 1032, 475, 440), "#aa0000"), ((500, 1032, 180, 55), "#00aa00")]))
    assert centred.base == Rect(745, 392, 430, 270)
    assert [piece.rect for piece in centred.pieces] == [Rect(0, 1032, 475, 440), Rect(500, 1032, 180, 55)]
    moved = repack(centred)
    assert moved.base == centred.base and _apart(moved) and moved.size[1] < 1682
    panel = compose(moved, rearranged_layers(_canvas((1920, 1682), [((745, 392, 430, 270), "#203040")]),
                                             centred, moved))
    assert panel.pixelColor(745, 392).name() == "#203040"  # the frame did not move
    # Stacked images of different widths that touch come apart; a frame without transparency is whole.
    stacked = infer_layout(_canvas((200, 190), [
        ((0, 0, 200, 100), "#aa0000"), ((0, 100, 60, 40), "#0000aa"), ((0, 140, 120, 50), "#00aa00")]))
    assert stacked.base == Rect(0, 0, 200, 100)
    assert [piece.rect for piece in stacked.pieces] == [Rect(0, 100, 60, 40), Rect(0, 140, 120, 50)]
    assert infer_layout(_image(300, 200, "#aa0000")).pieces == ()
    assert infer_layout(_canvas((50, 50), [])).base == Rect(0, 0, 50, 50)


def test_panel_pixels_keep_the_frame_and_frame_every_piece():
    base, cut = _image(200, 100, "#aa0000"), _image(60, 40, "#0000aa")
    before, piece = add_piece(FrameLayout.plain((200, 100)), (60, 40), {})
    panel = compose(before, [Layer(base, None, (0, 0)), Layer(cut, None, (piece.rect.x, piece.rect.y))])
    assert (panel.width(), panel.height()) == (200, 152) and piece.rect == Rect(0, 112, 60, 40)
    assert panel.pixelColor(0, 0).name() == "#aa0000" == panel.pixelColor(199, 99).name()
    assert panel.pixelColor(0, 112).name() == "#0000aa" == panel.pixelColor(59, 151).name()
    assert panel.pixelColor(100, 105) == BACKGROUND and panel.pixelColor(150, 130) == BACKGROUND
    assert panel.pixelColor(30, 112 - BORDER_OFFSET) == BORDER  # the line runs in the gap, not over pixels
    assert panel.pixelColor(60 + BORDER_OFFSET - 1, 130) == BORDER and panel.pixelColor(30, 111) == BACKGROUND

    after = move_piece(before, "p1", 100, 120)
    moved = compose(after, rearranged_layers(panel, before, after))
    assert moved.pixelColor(100, 120).name() == "#0000aa" == moved.pixelColor(159, 159).name()
    assert moved.pixelColor(0, 112) == BACKGROUND and moved.pixelColor(199, 99).name() == "#aa0000"
    # A piece is drawn from its own image when it has one, whatever the panel holds there.
    own = compose(after, rearranged_layers(panel, before, after, {"p1": _image(60, 40, "#00aa00")}))
    assert own.pixelColor(100, 120).name() == "#00aa00"


def test_markup_of_a_moved_piece_moves_with_it_and_the_rest_stays():
    mapper = LayoutMoveMap([(Rect(0, 112, 60, 40), 100, 8)], (200, 160))

    def mapped(left, top, right, bottom):
        bounds = mapper.geometry(GeometryV1.rect(GeometryBounds(left, top, right, bottom))).bounds
        return bounds.left, bounds.top, bounds.right, bounds.bottom

    assert mapped(10, 120, 30, 140) == (110, 128, 130, 148)  # inside the piece
    assert mapped(10, 10, 60, 40) == (10, 10, 60, 40)  # on the frame's own image
    assert mapped(50, 120, 100, 140) == (50, 120, 100, 140)  # its centre is outside the piece
    assert mapper.geometry(GeometryV1.rect(GeometryBounds(0, 0, 1, 1))).source_size == (200, 160)
    with pytest.raises(ValueError):
        mapper.geometry(GeometryV1.rect(GeometryBounds(0, 0, 1, 1), coordinate_space="screen_px"))
