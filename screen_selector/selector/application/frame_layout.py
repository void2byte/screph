"""Layout of a composite frame: the frame's own image and the cuts attached to it.

A frame grown with snips or attached images is a panel: the frame's own image
(the *base*, always at the top-left corner and never moved or covered) and
*pieces*, the attached images, each a rectangle with its origin. The layout is
recorded beside the frame's image file, in the sidecar the snip placement
writes (``frame_layout``), so every image revision of the frame carries the
layout it was composed with and Undo returns the previous one with the
previous file.

Pieces are packed densely: a new piece goes to the first free place of the
existing panel (bottom-left candidates over the occupied rectangles, a
constant gap apart) and the panel grows only when nothing fits. The panel
background is a uniform dark fill and every piece gets a thin frame line in
its gap, so neighbouring cuts stay distinguishable.

A frame grown before layouts were recorded has no record. Its pieces are
recovered from the image: such panels were composed on a transparent canvas,
so the frame's own image is the largest opaque rectangle at the corner and
every other opaque area is a piece. What cannot be separated stays together.

Everything here is pure geometry and pixels; the snip placement service
coordinates Capture (the new image revision) and Canvas (the markup).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPainter, QPen

LAYOUT_SCHEMA = "screph.frame-layout.v1"
GAP = 12  # px between pieces and between a piece and the base
BORDER_OFFSET = 3  # the frame line of a piece runs this far outside it, inside the gap
BACKGROUND = QColor(30, 30, 30)
BORDER = QColor(120, 120, 120)
PACK, RIGHT, BOTTOM = "pack", "right", "bottom"
SIDES = (PACK, RIGHT, BOTTOM)
MAX_INFERRED_PIECES = 512


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def intersects(self, other: "Rect", margin: int = 0) -> bool:
        """Overlap, or closer than ``margin`` pixels."""
        return (self.x < other.right + margin and other.x < self.right + margin
                and self.y < other.bottom + margin and other.y < self.bottom + margin)

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def moved(self, x: int, y: int) -> "Rect":
        return Rect(int(x), int(y), self.w, self.h)

    def inflated(self, by: int) -> "Rect":
        return Rect(self.x - by, self.y - by, self.w + 2 * by, self.h + 2 * by)

    def qrect(self) -> QRect:
        return QRect(self.x, self.y, self.w, self.h)

    def to_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_dict(cls, value) -> "Rect":
        if not isinstance(value, dict):
            raise ValueError("rect must be an object")
        rect = cls(*(int(value[key]) for key in ("x", "y", "w", "h")))
        if rect.x < 0 or rect.y < 0 or rect.w <= 0 or rect.h <= 0:
            raise ValueError("rect must be positive and inside the image")
        return rect


@dataclass(frozen=True)
class Piece:
    id: str
    rect: Rect
    origin: dict = field(default_factory=dict)
    source: str = ""  # file name of the piece's own image, beside the panel image

    def to_dict(self) -> dict:
        row = {"id": self.id, "rect": self.rect.to_dict(), "origin": dict(self.origin)}
        if self.source:
            row["source"] = self.source
        return row


@dataclass(frozen=True)
class FrameLayout:
    size: tuple[int, int]
    base: Rect
    pieces: tuple[Piece, ...] = ()
    recorded: bool = True  # False: recovered from the pixels of an unrecorded panel
    gap: int = GAP
    base_source: str = ""  # the frame's image file before the first piece was attached

    # -- reading -----------------------------------------------------------------------

    def rects(self) -> list[Rect]:
        return [self.base, *(piece.rect for piece in self.pieces)]

    def piece(self, piece_id: str) -> Piece | None:
        return next((piece for piece in self.pieces if piece.id == piece_id), None)

    def content_size(self) -> tuple[int, int]:
        rects = self.rects()
        return max(rect.right for rect in rects), max(rect.bottom for rect in rects)

    def free_fraction(self) -> float:
        width, height = self.size
        used = sum(rect.w * rect.h for rect in self.rects())
        return round(max(0.0, 1.0 - used / float(max(1, width * height))), 4)

    def region_of(self, x: float, y: float) -> str:
        """``base``, a piece ID or ``""`` (gap or background) for an image point."""
        for piece in self.pieces:
            if piece.rect.contains(x, y):
                return piece.id
        return "base" if self.base.contains(x, y) else ""

    def next_piece_id(self) -> str:
        numbers = [int(piece.id[1:]) for piece in self.pieces if piece.id[1:].isdigit()]
        return f"p{max(numbers, default=0) + 1}"

    def to_record(self) -> dict:
        record = {"schema": LAYOUT_SCHEMA, "size": list(self.size), "gap": self.gap,
                  "base": self.base.to_dict(), "pieces": [piece.to_dict() for piece in self.pieces]}
        if self.base_source:
            record["base_source"] = self.base_source
        return record

    def describe(self) -> dict:
        width, height = self.content_size()
        return {"size": list(self.size), "recorded": self.recorded, "gap": self.gap,
                "base": self.base.to_dict(), "pieces": [piece.to_dict() for piece in self.pieces],
                "free_fraction": self.free_fraction(), "content_size": [width, height]}

    @classmethod
    def plain(cls, size: tuple[int, int]) -> "FrameLayout":
        """A frame without attached images: the whole image is its own."""
        width, height = int(size[0]), int(size[1])
        return cls((width, height), Rect(0, 0, width, height))

    @classmethod
    def from_record(cls, record, size: tuple[int, int]) -> "FrameLayout | None":
        """The recorded layout, if it is valid for an image of ``size``."""
        if not isinstance(record, dict) or record.get("schema") != LAYOUT_SCHEMA:
            return None
        try:
            if [int(value) for value in record.get("size", ())] != [int(size[0]), int(size[1])]:
                return None
            base = Rect.from_dict(record["base"])
            pieces = tuple(Piece(str(row["id"]), Rect.from_dict(row["rect"]), dict(row.get("origin") or {}),
                                 str(row.get("source") or ""))
                           for row in record.get("pieces", ()))
            layout = cls((int(size[0]), int(size[1])), base, pieces, True, int(record.get("gap", GAP)),
                         str(record.get("base_source") or ""))
        except (KeyError, TypeError, ValueError):
            return None
        if len({piece.id for piece in pieces}) != len(pieces):
            return None
        rects = layout.rects()
        if any(rect.right > size[0] or rect.bottom > size[1] for rect in rects):
            return None
        if any(a.intersects(b) for index, a in enumerate(rects) for b in rects[index + 1:]):
            return None
        return layout


# -- placing -----------------------------------------------------------------------------


def _candidates(rects: list[Rect], gap: int, min_x: int, min_y: int) -> tuple[list[int], list[int]]:
    """Corners a piece can start at: the region's own edge, next to every rectangle and aligned with it."""
    xs = {min_x, *(rect.right + gap for rect in rects), *(rect.x for rect in rects)}
    ys = {min_y, *(rect.bottom + gap for rect in rects), *(rect.y for rect in rects)}
    return sorted(x for x in xs if x >= min_x), sorted(y for y in ys if y >= min_y)


def find_place(rects: list[Rect], size: tuple[int, int], panel: tuple[int, int], *,
               gap: int = GAP, min_x: int = 0, min_y: int = 0, grow: str = BOTTOM) -> tuple[int, int]:
    """Top-left corner for a ``size`` image among ``rects``: free space first, then growth.

    The piece starts at or right of ``min_x`` and at or below ``min_y``. With
    ``grow`` BOTTOM the panel keeps its width (or takes the image's own, if
    wider) and grows downwards, so a wide screen frame stays a column with its
    cuts under it; with RIGHT it keeps its height and grows to the right.
    Among the places that fit, the one that grows the panel least wins, then
    the one closest to the frame, so a new piece fills the free cells of the
    lowest row before it starts a new row.
    """
    width, height = int(size[0]), int(size[1])
    across = grow == RIGHT
    if across:
        limit = max(int(panel[1]), min_y + height)
    else:
        limit = max(int(panel[0]), min_x + width)
    xs, ys = _candidates(rects, gap, int(min_x), int(min_y))
    best = None
    for y in ys:
        for x in xs:
            if (y + height if across else x + width) > limit:
                continue
            rect = Rect(x, y, width, height)
            if any(rect.intersects(other, gap) for other in rects):
                continue
            key = ((max(int(panel[0]), rect.right), x, y) if across
                   else (max(int(panel[1]), rect.bottom), y, x))
            if best is None or key < best:
                best = key
    if best is None:  # pragma: no cover - the region's edge past everything always fits
        if across:
            return max([min_x, *(rect.right + gap for rect in rects)]), min_y
        return min_x, max([min_y, *(rect.bottom + gap for rect in rects)])
    return (best[1], best[2]) if across else (best[2], best[1])


def add_piece(layout: FrameLayout, size: tuple[int, int], origin: dict, side: str = PACK,
              source: str = "") -> tuple[FrameLayout, Piece]:
    """The layout with a new piece in the first free place that grows the panel least.

    PACK looks anywhere on the panel; BOTTOM only under the frame's own image
    (the panel grows downwards), RIGHT only to its right (the panel grows to
    the right). The piece never stacks at an edge while a free cell fits it.
    """
    width, height = int(size[0]), int(size[1])
    base, gap = layout.base, layout.gap
    if side == PACK:
        x, y = find_place(layout.rects(), (width, height), layout.size, gap=gap)
    elif side == BOTTOM:
        x, y = find_place(layout.rects(), (width, height), layout.size, gap=gap, min_y=base.bottom + gap)
    elif side == RIGHT:
        x, y = find_place(layout.rects(), (width, height), layout.size, gap=gap, min_x=base.right + gap,
                          grow=RIGHT)
    else:
        raise ValueError(f"Unknown side: {side!r}")
    piece = Piece(layout.next_piece_id(), Rect(x, y, width, height), dict(origin), str(source))
    grown = (max(layout.size[0], piece.rect.right), max(layout.size[1], piece.rect.bottom))
    return replace(layout, size=grown, pieces=(*layout.pieces, piece)), piece


def move_piece(layout: FrameLayout, piece_id: str, x: int, y: int) -> FrameLayout:
    """The layout with one piece at ``(x, y)``; the panel grows to hold it, never shrinks."""
    piece = layout.piece(piece_id)
    if piece is None:
        raise LayoutEditError("layout.piece_missing", piece_id)
    if int(x) < 0 or int(y) < 0:
        raise LayoutEditError("layout.outside", piece_id)
    rect = piece.rect.moved(x, y)
    others = [layout.base, *(item.rect for item in layout.pieces if item.id != piece_id)]
    hit = next((index for index, other in enumerate(others) if rect.intersects(other)), None)
    if hit is not None:
        names = ["base", *(item.id for item in layout.pieces if item.id != piece_id)]
        raise LayoutEditError("layout.overlap", names[hit])
    pieces = tuple(replace(item, rect=rect) if item.id == piece_id else item for item in layout.pieces)
    size = (max(layout.size[0], rect.right), max(layout.size[1], rect.bottom))
    return replace(layout, size=size, pieces=pieces, recorded=True)


def remove_piece(layout: FrameLayout, piece_id: str) -> FrameLayout:
    """The layout without one piece, cut to what is left."""
    if layout.piece(piece_id) is None:
        raise LayoutEditError("layout.piece_missing", piece_id)
    return trim(replace(layout, pieces=tuple(item for item in layout.pieces if item.id != piece_id)))


def trim(layout: FrameLayout) -> FrameLayout:
    """The layout cut to its content: empty right and bottom margins removed."""
    return replace(layout, size=layout.content_size(), recorded=True)


def repack(layout: FrameLayout) -> FrameLayout:
    """Every piece packed anew under and beside the base, tallest first, then trimmed."""
    order = sorted(layout.pieces, key=lambda piece: (-piece.rect.h, -piece.rect.w, piece.id))
    width = max([layout.base.right, *(piece.rect.w for piece in layout.pieces)])
    placed: dict[str, Rect] = {}
    rects = [layout.base]
    panel = (width, layout.base.bottom)
    for piece in order:
        x, y = find_place(rects, (piece.rect.w, piece.rect.h), panel, gap=layout.gap)
        rect = piece.rect.moved(x, y)
        placed[piece.id] = rect
        rects.append(rect)
        panel = (panel[0], max(panel[1], rect.bottom))
    pieces = tuple(replace(piece, rect=placed[piece.id]) for piece in layout.pieces)
    return trim(replace(layout, pieces=pieces))


class LayoutEditError(ValueError):
    def __init__(self, code: str, subject: str = "") -> None:
        super().__init__(code)
        self.code, self.subject = code, subject


def moves_between(before: FrameLayout, after: FrameLayout) -> list[tuple[Rect, int, int]]:
    """``(old rect, dx, dy)`` of every piece that moved."""
    result = []
    for piece in before.pieces:
        moved = after.piece(piece.id)
        if moved is not None and moved.rect != piece.rect:
            result.append((piece.rect, moved.rect.x - piece.rect.x, moved.rect.y - piece.rect.y))
    return result


# -- recovering an unrecorded panel --------------------------------------------------------


def _alpha_mask(image: QImage):
    import numpy as np

    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    data = np.frombuffer(rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes())
    rows = data.reshape(height, rgba.bytesPerLine())[:, : width * 4].reshape(height, width, 4)
    return rows[:, :, 3] > 0


def _anchored_base(mask) -> Rect | None:
    """The largest opaque rectangle at the top-left corner: the frame's own image.

    Each row contributes its opaque run from the left edge; the rectangle of
    the first ``y`` rows is as wide as the narrowest of them. A piece attached
    beside the frame widens only its own rows and one under it narrows the
    rows below, so the largest such rectangle is the frame.
    """
    import numpy as np

    height, width = mask.shape
    if not height or not width or not mask[0, 0]:
        return None
    lead = np.where(mask.all(axis=1), width, mask.argmin(axis=1))
    narrowest = np.minimum.accumulate(lead)
    areas = narrowest * np.arange(1, height + 1)
    rows = int(areas.argmax()) + 1
    return Rect(0, 0, int(narrowest[rows - 1]), rows)


def _bands(mask, box: Rect) -> list[Rect]:
    """A component split where its rows change: stacked images of different widths come apart.

    Only rows holding one contiguous run are split; a component with a row of
    several runs (images side by side with a gap inside) stays one box.
    """
    import numpy as np

    part = mask[box.y:box.bottom, box.x:box.right]
    counts = part.sum(axis=1)
    starts = part.argmax(axis=1)
    ends = box.w - part[:, ::-1].argmax(axis=1)
    if np.any(ends - starts != counts):
        return [box]
    bands, top = [], 0
    for row in range(1, box.h + 1):
        if row == box.h or starts[row] != starts[top] or ends[row] != ends[top]:
            bands.append(Rect(box.x + int(starts[top]), box.y + top, int(ends[top] - starts[top]), row - top))
            top = row
    return bands


def _merge(rects: list[Rect]) -> list[Rect]:
    """Overlapping boxes as one: a piece is never partly inside another."""
    rects = list(rects)
    merged = True
    while merged:
        merged = False
        for index, a in enumerate(rects):
            for other in range(index + 1, len(rects)):
                b = rects[other]
                if a.intersects(b):
                    x, y = min(a.x, b.x), min(a.y, b.y)
                    rects[index] = Rect(x, y, max(a.right, b.right) - x, max(a.bottom, b.bottom) - y)
                    del rects[other]
                    merged = True
                    break
            if merged:
                break
    return rects


def infer_layout(image: QImage) -> FrameLayout:
    """The layout of a panel composed without a record, recovered from its alpha channel.

    Such panels were composed on a transparent canvas: the frame's own image
    at the top-left corner and images put beside it, below it or anywhere in
    the free area. The frame is the largest opaque rectangle at the corner
    (or, when the corner is transparent, the topmost opaque area); every
    other opaque area is a piece, split where stacked images change width.
    Touching images of equal width come as one piece, and an image without
    transparency is all the frame's own.
    """
    import cv2
    import numpy as np

    size = (image.width(), image.height())
    plain = replace(FrameLayout.plain(size), recorded=False)
    if image.isNull() or not image.hasAlphaChannel():
        return plain
    mask = _alpha_mask(image)
    if not mask.any():
        return plain
    base = _anchored_base(mask)
    rest = mask.copy()
    if base is not None:
        rest[base.y:base.bottom, base.x:base.right] = False
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(rest.astype(np.uint8), connectivity=8)
    boxes = sorted((Rect(int(x), int(y), int(w), int(h)) for x, y, w, h, _area in stats[1:count]),
                   key=lambda rect: (rect.y, rect.x))
    if base is None:
        if not boxes:
            return plain
        base, boxes = boxes[0], boxes[1:]
    pieces = [band for box in boxes for band in _bands(mask, box)]
    # A box reaching into the frame's own image belongs to it; the frame grows to hold it.
    while True:
        rects = _merge([base, *pieces])
        holder = next(rect for rect in rects if rect.intersects(base))
        pieces = [rect for rect in rects if rect is not holder]
        if holder == base:
            break
        base = holder
    pieces = sorted(pieces, key=lambda rect: (rect.y, rect.x))[:MAX_INFERRED_PIECES]
    return FrameLayout(size, base, tuple(Piece(f"p{index + 1}", rect, {"capture_provenance": "inferred"})
                                         for index, rect in enumerate(pieces)), recorded=False, gap=GAP)


# -- pixels ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Layer:
    image: QImage
    source: Rect | None  # the part of ``image``; the whole image when None
    target: tuple[int, int]
    exact: bool = True  # copy pixels with their alpha; False draws over the background


def compose(layout: FrameLayout, layers: list[Layer]) -> QImage:
    """The panel image: background, the layers, and a frame line around every piece."""
    width, height = layout.size
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(BACKGROUND)
    painter = QPainter(result)
    try:
        for layer in layers:
            image = layer.image if layer.image.format() == QImage.Format.Format_RGBA8888 else (
                layer.image.convertToFormat(QImage.Format.Format_RGBA8888))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source if layer.exact
                                       else QPainter.CompositionMode.CompositionMode_SourceOver)
            x, y = layer.target
            if layer.source is None:
                painter.drawImage(int(x), int(y), image)
            else:
                painter.drawImage(int(x), int(y), image, layer.source.x, layer.source.y,
                                  layer.source.w, layer.source.h)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setPen(QPen(BORDER, 1))
        rects = layout.rects()
        for piece in layout.pieces:
            ring = piece.rect.inflated(BORDER_OFFSET)
            # A line only where it crosses nothing: touching legacy pieces get none.
            if any(ring.intersects(other) for other in rects if other != piece.rect):
                continue
            painter.drawRect(ring.x, ring.y, ring.w - 1, ring.h - 1)
    finally:
        painter.end()
    return result


def rearranged_layers(image: QImage, before: FrameLayout, after: FrameLayout,
                      sources: dict[str, QImage] | None = None) -> list[Layer]:
    """The base and every piece copied to its place in ``after``.

    A piece is drawn from its own image in ``sources`` when there is one,
    and cut from the panel ``image`` otherwise.
    """
    layers = [Layer(image, before.base, (before.base.x, before.base.y))]
    for piece in before.pieces:
        target = after.piece(piece.id)
        if target is None:
            continue
        own = (sources or {}).get(piece.id)
        if own is not None:
            layers.append(Layer(own, None, (target.rect.x, target.rect.y)))
        else:
            layers.append(Layer(image, piece.rect, (target.rect.x, target.rect.y)))
    return layers


# -- markup --------------------------------------------------------------------------------


class LayoutMoveMap:
    """Markup of moved pieces follows them; everything else keeps its pixels.

    A geometry belongs to the piece holding its centre, as the user sees it.
    """

    def __init__(self, moves: list[tuple[Rect, int, int]], size: tuple[int, int]) -> None:
        self.moves = list(moves)
        self.size = (int(size[0]), int(size[1]))

    def offset(self, x: float, y: float) -> tuple[int, int]:
        for rect, dx, dy in self.moves:
            if rect.contains(x, y):
                return dx, dy
        return 0, 0

    def geometry(self, geometry):
        from PySide6.QtCore import QCoreApplication

        if geometry.coordinate_space != "screenshot_raw_px":
            raise ValueError(QCoreApplication.translate(
                "ImageEditMarkupTransfer", "координаты объекта заданы не в пикселях изображения"))
        bounds = geometry.bounds
        dx, dy = self.offset((bounds.left + bounds.right) / 2.0, (bounds.top + bounds.bottom) / 2.0)
        return replace(geometry.translated(dx, dy), source_size=self.size)


def center_of(bounds) -> tuple[float, float]:
    return (bounds.left + bounds.right) / 2.0, (bounds.top + bounds.bottom) / 2.0


__all__ = ["BACKGROUND", "BORDER", "BOTTOM", "FrameLayout", "GAP", "LAYOUT_SCHEMA", "Layer",
           "LayoutEditError", "LayoutMoveMap", "PACK", "Piece", "RIGHT", "Rect", "SIDES", "add_piece",
           "center_of", "compose", "find_place", "infer_layout", "move_piece", "moves_between",
           "rearranged_layers", "remove_piece", "repack", "trim"]
