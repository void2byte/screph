"""Visual language of the Canvas project map: categories, link styles and depth.

Colours derive from the palette lightness so they read in light and dark themes.
Nothing here holds project state.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPolygonF

CATEGORY = {
    "frame": "image", "project": "image",
    "element": "markup", "feature": "markup", "group": "markup",
    "clip": "time", "clip_group": "time", "track": "time", "observation": "time",
    "dataset": "data", "dataset_model": "data", "class": "data", "sample": "data", "annotation": "data",
    "dataset_version": "training", "training_run": "training", "trained_model": "training",
    "cv_binding": "cv", "method": "cv", "cv_result": "cv",
}
_HUE = {"image": -1, "markup": 212, "time": 176, "data": 135, "training": 276, "cv": 28, "agent": 318}

LINK_CATEGORY = {
    "next_frame": "image", "project_image": "image", "cross_frame": "markup",
    "on_frame": "markup", "association": "markup", "hierarchy": "markup", "owns": "markup", "member": "markup",
    "in_clip": "time", "next_clip": "time", "derived_from": "time", "in_section": "time", "branch": "time",
    "observed_on": "time", "track_observation": "time", "confirmed_member": "time", "same_track": "time",
    "track_origin": "time",
    "dataset_model": "data", "model_for": "data", "assigned_dataset": "data", "assigned_class": "data",
    "class_of": "data", "imported_as": "data", "sample_of": "data", "annotation_of": "data",
    "train": "training", "validation": "training", "test": "training", "version_of": "training",
    "run_version": "training", "published_model": "training", "active_model": "training",
    "bound_to": "cv", "uses": "cv", "result": "cv",
}
# Relations the user authored or confirmed are drawn strongest; structure is quiet.
_STRONG = {"association", "confirmed_member", "same_track", "active_model", "published_model",
           "train", "validation", "test", "imported_as"}
_DASHED = {"hierarchy", "imported_as", "derived_from", "track_origin", "validation", "test"}
# Structural membership: thin and translucent. A dash pattern on long antialiased
# curves costs about 0.2 ms per link, so only rare relations are dashed.
_QUIET = {"in_clip", "in_section", "project_image", "member", "owns", "class_of", "sample_of",
          "annotation_of", "on_frame", "observed_on", "track_observation",
          # CV wiring is reference, not the story of the project: quiet unless hovered.
          "bound_to", "uses", "result"}
_UNDIRECTED = {"same_track", "association", "cross_frame"}
SPLIT_MARK = {"train": "T", "validation": "V", "test": "Te"}


@dataclass(frozen=True, slots=True)
class LinkStyle:
    color: QColor
    width: float
    pattern: Qt.PenStyle
    arrow: bool
    strong: bool


class Palette:
    """Category colours resolved once per palette change."""

    def __init__(self, palette: QPalette):
        self.palette = palette
        window = palette.window().color()
        self.dark = window.lightness() < 128
        self.text = palette.text().color()
        self.base = palette.base().color()
        self.window = window
        self.mid = palette.mid().color()
        self.highlight = palette.highlight().color()
        self._colors = {}
        for name, hue in _HUE.items():
            if hue < 0:
                self._colors[name] = QColor(self.text)
                self._colors[name].setAlphaF(0.7)
            else:
                value = QColor.fromHsl(hue, 150, 175 if self.dark else 95)
                self._colors[name] = value

    def kind(self, kind: str) -> QColor:
        return QColor(self._colors[CATEGORY.get(kind, "image")])

    def category(self, name: str) -> QColor:
        return QColor(self._colors[name])

    def link(self, kind: str, reason: str = "") -> LinkStyle:
        effective = reason if kind == "cross_frame" and reason else kind
        color = QColor(self._colors[LINK_CATEGORY.get(effective, "image")])
        strong = effective in _STRONG
        pattern = Qt.PenStyle.DashLine if effective in _DASHED else Qt.PenStyle.SolidLine
        quiet = effective in _QUIET
        if effective == "next_frame":
            color.setAlphaF(0.55)
        elif quiet:
            color.setAlphaF(0.32)
        elif not strong:
            color.setAlphaF(0.75)
        width = 2.4 if strong else 1.0 if quiet else 1.4
        return LinkStyle(color, width, pattern, effective not in _UNDIRECTED and not quiet, strong)


def proposal_label_rect(area: QRectF, preferred: QRectF, occupied: list[QRectF]) -> QRectF:
    """Keep the label near its marker, clear of nearby cards and earlier labels."""
    bounds = area.adjusted(4, 4, -4, -4)
    w, h = min(preferred.width(), max(1.0, bounds.width())), preferred.height()
    x = max(bounds.left(), min(preferred.left(), bounds.right() - w))
    y = max(bounds.top(), min(preferred.top(), bounds.bottom() - h))
    best = QRectF(x, y, w, h)
    distance = float("inf")
    # Sweep horizontal gaps on the preferred line and adjacent lines. Limit
    # displacement so a dense map cannot push a caption far from its marker.
    for row in (0, -1, 1, -2, 2):
        top = y + row * (h + 4)
        if top < bounds.top() or top + h > bounds.bottom() or abs(top - y) >= distance:
            continue
        spans = sorted((r.left() - 4, r.right() + 4) for r in occupied
                       if r.top() - 4 < top + h and r.bottom() + 4 > top)
        left = bounds.left()
        for start, stop in [*spans, (bounds.right(), bounds.right())]:
            right = min(start, bounds.right())
            if right - left >= w:
                pos = max(left, min(x, right - w))
                cost = abs(pos - x) + abs(top - y)
                if cost < distance and abs(pos - x) <= w / 2:
                    best, distance = QRectF(pos, top, w, h), cost
            left = max(left, stop)
    return best


def picture_rect(card: QRectF, size: QSize) -> QRectF:
    """The part of a card that its picture takes without stretching. Rounding is not a difference."""
    if size.isEmpty() or card.isEmpty():
        return card
    scale = min(card.width() / size.width(), card.height() / size.height())
    w, h = size.width() * scale, size.height() * scale
    if w > 0.985 * card.width() and h > 0.985 * card.height():
        return card
    return QRectF(card.center().x() - w / 2, card.center().y() - h / 2, w, h)


def covering_rect(card: QRectF, size: QSize) -> QRectF:
    """Where a picture lies when it fills the card without stretching. The card shows its middle."""
    if size.isEmpty() or card.isEmpty():
        return card
    scale = max(card.width() / size.width(), card.height() / size.height())
    w, h = size.width() * scale, size.height() * scale
    return QRectF(card.center().x() - w / 2, card.center().y() - h / 2, w, h)


def depth_factor(depth: float, mode: str) -> float:
    """Card scale for a node ``depth`` layers away from the focus."""
    if mode == "flat" or depth <= 0:
        return 1.0
    return 1.0 / (1.0 + 0.14 * depth)


def depth_opacity(depth: float, mode: str) -> float:
    if mode == "flat":
        return 1.0
    return max(0.42, 1.0 - 0.09 * depth)


def project(point: QPointF, depth: float, vanishing: QPointF, mode: str) -> QPointF:
    """Perspective: deeper nodes are pulled towards the vanishing point (parallax on pan)."""
    if mode != "perspective" or depth <= 0:
        return point
    factor = depth_factor(depth, mode)
    return vanishing + (point - vanishing) * (0.55 + 0.45 * factor)


def arrow_polygon(tip: QPointF, direction: QPointF, size: float) -> QPolygonF:
    length = (direction.x() ** 2 + direction.y() ** 2) ** 0.5
    if length < 1e-6:
        return QPolygonF()
    ux, uy = direction.x() / length, direction.y() / length
    return QPolygonF([tip, QPointF(tip.x() - ux * size - uy * size * 0.55, tip.y() - uy * size + ux * size * 0.55),
                      QPointF(tip.x() - ux * size + uy * size * 0.55, tip.y() - uy * size - ux * size * 0.55)])


def arrow(painter: QPainter, tip: QPointF, direction: QPointF, size: float, color: QColor):
    length = (direction.x() ** 2 + direction.y() ** 2) ** 0.5
    if length < 1e-6:
        return
    ux, uy = direction.x() / length, direction.y() / length
    left = QPointF(tip.x() - ux * size - uy * size * 0.55, tip.y() - uy * size + ux * size * 0.55)
    right = QPointF(tip.x() - ux * size + uy * size * 0.55, tip.y() - uy * size - ux * size * 0.55)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPolygon(QPolygonF([tip, left, right]))
    painter.restore()
