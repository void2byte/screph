"""Marks of the agents on the frame strip: a view aid that owns neither the frames nor the agents.

A mark names the frame an agent reads or has read last. The current frame, the selection and the
viewport of the person stay as they are. A frame the filter hides gets no mark: any place of the strip
would name another frame.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPen, QPolygonF

from ui_common.agent_glow import agent_ink

RUNNING, READ, FACTS, MOVED, FAILED = "running", "read", "facts", "moved", "failed"
PROPOSED, MARKED = "proposed", "marked"  # regions on the frame, before and after they are in the project
COMPUTED, OUTDATED = "computed", "outdated"  # a CV run on the frame; its result came too late to be accepted
_ENDING = {FAILED: "!", PROPOSED: "?"}
_DIAMOND = 4.0
_PADDING = 4.0
_GAP = 2.0


@dataclass(frozen=True, slots=True)
class TimelineAgentMark:
    key: str          # of the agent
    frame: int        # zero-based
    label: str        # one to three characters, different for every agent
    description: str  # the whole sentence for the hint and the screen reader
    state: str = READ  # FACTS: the data of the frame without its picture; MOVED: the agent opened it for the person
    focused: bool = False  # the agent shown above the primary Canvas


@dataclass(frozen=True, slots=True)
class PlacedAgentMark:
    mark: TimelineAgentMark
    rect: QRectF
    beyond: int = 0  # -1 and 1: the frame lies to the left or right of the visible part
    text: str = ""


def mark_font(font: QFont) -> QFont:
    small = QFont(font)
    small.setBold(True)
    if font.pointSizeF() > 0:
        small.setPointSizeF(max(6.0, font.pointSizeF() * 0.85))
    else:
        small.setPixelSize(max(8, round(font.pixelSize() * 0.85)))
    return small


def place_agent_marks(marks, area: QRectF, visible: tuple[int, int], badge_center, font: QFont,
                      ) -> tuple[PlacedAgentMark, ...]:
    """Keep the agent label near its frame. Collisions go to the next line or aside.

    ``area`` is the room of the marks on the strip, ``badge_center`` leaves the cursor visible.
    """
    metrics = QFontMetricsF(mark_font(font))
    height = min(area.height(), metrics.height() + 2.0)
    if height <= 0:
        return ()
    lines = [[] for _ in range(max(1, int((area.height() + 1.0) // (height + 1.0))))]
    placed = []
    first, last = visible
    for mark in marks:
        beyond = -1 if mark.frame < first else 1 if mark.frame > last else 0
        text = mark.label + _ENDING.get(mark.state, "")
        if beyond:
            text = f"{text} {mark.frame + 1}"
        width = metrics.horizontalAdvance(text) + 2 * (_DIAMOND + _PADDING) + _GAP
        center = area.left() if beyond < 0 else area.right() if beyond else badge_center(mark, width)
        left = max(area.left(), min(center - width / 2, area.right() - width))
        free = [index for index, line in enumerate(lines)
                if all(left >= other.right() + _GAP or left + width + _GAP <= other.left() for other in line)]
        line = free[0] if free else len(lines) - 1
        if not free:  # no line is free: it stands beside the marks that hold its place
            aside = max(other.right() for other in lines[line]) + _GAP
            left = aside if aside + width <= area.right() else min(other.left() for other in lines[line]) - _GAP - width
        rect = QRectF(left, area.bottom() - (line + 1) * height - line, width, height)
        lines[line].append(rect)
        placed.append(PlacedAgentMark(mark, rect, beyond, text))
    return tuple(placed)


def draw_agent_marks(painter: QPainter, placed, palette, font: QFont) -> None:
    """The state does not depend on a hue: a running read is inverted, a diamond is full only with the picture."""
    painter.save()
    painter.setFont(mark_font(font))
    ink, paper = palette.text().color(), palette.base().color()
    for item in placed:
        running = item.mark.state == RUNNING
        rect = item.rect
        painter.setPen(QPen(agent_ink() if item.mark.focused else ink, 1.4 if item.mark.focused else 1.0))
        painter.setBrush(ink if running else paper)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 3.0, 3.0)
        color = paper if running else ink
        full = running or item.mark.state in (READ, MOVED, MARKED, COMPUTED)
        painter.setPen(QPen(color, 1.0))
        painter.setBrush(color if full else Qt.BrushStyle.NoBrush)
        text_rect = rect.adjusted(_PADDING + 2 * _DIAMOND + _GAP, 0, -_PADDING + 2, 0)
        center = QPointF(rect.left() + _PADDING + _DIAMOND, rect.center().y())
        if item.beyond > 0:
            text_rect.moveLeft(rect.left() + _PADDING)
            center.setX(rect.right() - _PADDING - _DIAMOND)
        side = _DIAMOND - 1
        if item.mark.state == MOVED and not item.beyond:
            painter.drawEllipse(center, side, side)
        elif item.mark.state in (PROPOSED, MARKED) and not item.beyond:
            painter.drawRect(QRectF(center.x() - side, center.y() - side, 2 * side, 2 * side))
        elif item.mark.state in (COMPUTED, OUTDATED) and not item.beyond:
            painter.drawPolygon(QPolygonF([center + QPointF(0, -side), center + QPointF(side, side),
                                           center + QPointF(-side, side)]))
        else:
            painter.drawPolygon(_sign(center, item.beyond))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, item.text)
    painter.restore()


def _sign(center: QPointF, beyond: int) -> QPolygonF:
    """A diamond on the frame, an arrow towards a frame outside the visible part."""
    size = _DIAMOND - 0.5
    if beyond:
        return QPolygonF([center + QPointF(beyond * size, 0), center + QPointF(-beyond * size, -size),
                          center + QPointF(-beyond * size, size)])
    return QPolygonF([center + QPointF(0, -size), center + QPointF(size, 0),
                      center + QPointF(0, size), center + QPointF(-size, 0)])


__all__ = ["COMPUTED", "FACTS", "FAILED", "MARKED", "MOVED", "OUTDATED", "PROPOSED", "READ", "RUNNING",
           "PlacedAgentMark", "TimelineAgentMark", "draw_agent_marks", "mark_font", "place_agent_marks"]
