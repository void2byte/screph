"""The light of the character at work: only drawing, in scene coordinates, without time or motion of its own.

Everything stays inside ``AgentEffectFrame.damage``. The picture under the light must remain readable, so
areas get a thin veil and the strong colour goes to edges.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtGui import QRadialGradient

if TYPE_CHECKING:
    from .agent_effects import AgentEffectFrame

RED, TEAL = QColor("#ff2b2b"), QColor("#00c8b0")
_BOARD_MARGIN, _LABEL_HEIGHT = 5, 18


def _tint(color: QColor, alpha: float) -> QColor:
    result = QColor(color)
    result.setAlpha(max(0, min(255, round(alpha))))
    return result


def _pen(color: QColor, width: float, style=Qt.PenStyle.SolidLine) -> QPen:
    return QPen(color, width, style, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def _cone(eye: QPointF, area: QRectF) -> QPainterPath:
    """The silhouette of the area as seen from one eye."""
    corners = [area.topLeft(), area.topRight(), area.bottomRight(), area.bottomLeft()]
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for a, b in zip(corners, corners[1:] + corners[:1]):
        side = (a.x() - eye.x()) * (b.y() - eye.y()) - (a.y() - eye.y()) * (b.x() - eye.x())
        triangle = (eye, a, b) if side >= 0 else (eye, b, a)  # one direction, so the overlaps stay filled
        path.addPolygon(QPolygonF(triangle))
        path.closeSubpath()
    return path


def _beam(painter: QPainter, frame: AgentEffectFrame, color: QColor, near: float, far: float) -> None:
    """Two lamps, stronger at the eyes. The area itself is left to its own light."""
    outside = QPainterPath()
    outside.addRect(frame.target)
    painter.setPen(Qt.PenStyle.NoPen)
    for eye in frame.eyes:
        light = QLinearGradient(eye, frame.target.center())
        light.setColorAt(0, _tint(color, near))
        light.setColorAt(1, _tint(color, far))
        painter.fillPath(_cone(eye, frame.target).subtracted(outside), light)
    for eye in frame.eyes:
        _glow(painter, eye, 6, color)


def _glow(painter: QPainter, center: QPointF, radius: float, color: QColor) -> None:
    light = QRadialGradient(center, radius)
    light.setColorAt(0, _tint(QColor("white"), 240))
    light.setColorAt(.3, _tint(color, 220))
    light.setColorAt(1, _tint(color, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(light)
    painter.drawEllipse(center, radius, radius)
    painter.setBrush(Qt.BrushStyle.NoBrush)


def _brackets(painter: QPainter, area: QRectF, color: QColor) -> None:
    """Corners of a viewfinder over a dark line, legible on any picture."""
    arm = min(area.width(), area.height()) * .24
    lines = []
    for corner, dx, dy in ((area.topLeft(), 1, 1), (area.topRight(), -1, 1),
                           (area.bottomRight(), -1, -1), (area.bottomLeft(), 1, -1)):
        lines += [QLineF(corner, corner + QPointF(dx * arm, 0)), QLineF(corner, corner + QPointF(0, dy * arm))]
    for ink, width in ((QColor(0, 0, 0, 120), 4), (color, 2)):
        painter.setPen(_pen(ink, width))
        painter.drawLines(lines)


def _scan(painter: QPainter, frame: AgentEffectFrame) -> None:
    _beam(painter, frame, RED, 120, 34)
    painter.fillRect(frame.target, _tint(RED, 40 + 10 * math.sin(frame.elapsed * 9)))
    _brackets(painter, frame.target, RED)


def _laser(painter: QPainter, frame: AgentEffectFrame) -> None:
    style = Qt.PenStyle.DashLine if frame.proposed else Qt.PenStyle.SolidLine
    for color, width, line in ((_tint(RED, 60), 8, Qt.PenStyle.SolidLine), (_tint(RED, 235), 2.4, style)):
        painter.strokePath(frame.trace, _pen(color, width, line))
    for eye in frame.eyes:
        for color, width in ((_tint(RED, 50), 7), (_tint(RED, 220), 2.6), (QColor(255, 235, 235), 1)):
            painter.setPen(_pen(color, width))
            painter.drawLine(eye, frame.tip)
        _glow(painter, eye, 5, RED)
    painter.setPen(_pen(QColor("#ffc27a"), 1.3))
    for index in range(5):  # sparks: their length and turn depend only on the time of the frame
        angle = index * math.tau / 5 + frame.elapsed * 7
        reach = 6 + 6 * abs(math.sin(frame.elapsed * 23 + index * 1.9))
        ray = QPointF(math.cos(angle), math.sin(angle))
        painter.drawLine(frame.tip + ray * 4, frame.tip + ray * reach)
    _glow(painter, frame.tip, 8, RED)


def _analyze(painter: QPainter, frame: AgentEffectFrame) -> None:
    area = frame.target
    _beam(painter, frame, TEAL, 70, 16)
    painter.save()
    painter.setClipRect(area, Qt.ClipOperation.IntersectClip)
    trail = QRectF(area.left(), frame.tip.y() - area.height() * .4, area.width(), area.height() * .4)
    light = QLinearGradient(trail.topLeft(), trail.bottomLeft())
    light.setColorAt(0, _tint(TEAL, 0))
    light.setColorAt(1, _tint(TEAL, 90))
    painter.fillRect(trail, light)
    ticks, step = [], 8.
    y = area.top() + frame.elapsed * 26 % step
    while y < area.bottom():
        ticks += [QLineF(area.left(), y, area.left() + 5, y), QLineF(area.right() - 5, y, area.right(), y)]
        y += step
    painter.setPen(_pen(_tint(TEAL, 200), 1))
    painter.drawLines(ticks)
    line = QLineF(area.left(), frame.tip.y(), area.right(), frame.tip.y())
    for color, width in ((_tint(TEAL, 90), 6), (QColor("#d8fffa"), 1.6)):
        painter.setPen(_pen(color, width))
        painter.drawLine(line)
    painter.restore()
    _brackets(painter, area, TEAL)


def _pulse(painter: QPainter, frame: AgentEffectFrame) -> None:
    """The brackets close on the place, and a ring leaves it."""
    fade = 1 - frame.progress
    spread = 10 * fade
    _brackets(painter, frame.target.adjusted(-spread, -spread, spread, spread), TEAL)
    out = 10 * frame.progress
    painter.setPen(_pen(_tint(TEAL, 200 * fade), 2))
    painter.drawRoundedRect(frame.target.adjusted(-out, -out, out, out), 6, 6)
    painter.fillRect(frame.target, _tint(TEAL, 50 * fade))


def _board(painter: QPainter, frame: AgentEffectFrame) -> None:
    """A small hologram stands for a frame that is not the one on the screen."""
    board = frame.board
    painter.setPen(_pen(_tint(TEAL, 70), 5))
    painter.setBrush(QColor(10, 24, 30, 232))
    painter.drawRoundedRect(board, 5, 5)
    painter.setPen(_pen(_tint(TEAL, 230), 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(board, 5, 5)
    inside = board.adjusted(_BOARD_MARGIN, _BOARD_MARGIN, -_BOARD_MARGIN, -_BOARD_MARGIN)
    strip = QRectF(inside.left(), inside.top(), inside.width(), _LABEL_HEIGHT)
    picture = inside.adjusted(0, _LABEL_HEIGHT, 0, 0)
    painter.setPen(_pen(_tint(TEAL, 34), 1))
    y = picture.top() + 2
    while y < picture.bottom():
        painter.drawLine(QPointF(picture.left(), y), QPointF(picture.right(), y))
        y += 4
    painter.setPen(_pen(_tint(TEAL, 110), 1))
    painter.drawRect(picture)
    font = QFont(painter.font())
    font.setPixelSize(12)
    painter.setFont(font)
    painter.setPen(QColor("#dffcf8"))
    label = QFontMetricsF(font).elidedText(frame.label, Qt.TextElideMode.ElideRight, strip.width() - 4)
    painter.drawText(strip.adjusted(2, 0, -2, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)


_EFFECTS = {"scan": _scan, "laser": _laser, "analyze": _analyze, "pulse": _pulse}


def paint_agent_effect(painter: QPainter, frame: AgentEffectFrame) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if frame.board is not None:
        _board(painter, frame)
    _EFFECTS[frame.kind](painter, frame)


__all__ = ["paint_agent_effect"]
