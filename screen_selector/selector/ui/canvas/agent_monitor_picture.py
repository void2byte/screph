"""A frame in a small window. The image, outlines and light share one projection."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QTransform

from .companion_target import region_outline, source_area


@dataclass(frozen=True)
class FrameOutlines:
    size: tuple[int, int]
    focus: QRectF
    before: tuple[QPainterPath, ...]
    after: tuple[QPainterPath, ...]
    proposed: bool

    @classmethod
    def from_place(cls, place):
        if place is None or not place.source_size or min(place.source_size) <= 0:
            return None
        focus = source_area(place)
        source = QRectF(0, 0, *place.source_size)
        if not focus.isEmpty() and not source.adjusted(-.01, -.01, .01, .01).contains(focus):
            return None
        return cls(place.source_size, focus, tuple(map(region_outline, place.before_regions)),
                   tuple(map(region_outline, place.regions)), place.phase == "proposed")

    def draw_outlines(self, painter, bounds):
        """The explicit Canvas visit and the thumbnail share source-pixel contours."""
        painter.save()
        matrix = QTransform.fromTranslate(bounds.left(), bounds.top())
        matrix.scale(bounds.width() / self.size[0], bounds.height() / self.size[1])
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for group, color, dashed in ((self.before, "#ced6e1", True),
                                     (self.after, "#ffcb69" if self.proposed else "#51ffcf", self.proposed)):
            for path in group:
                shape = matrix.map(path)
                painter.strokePath(shape, QPen(QColor(7, 18, 30, 180), 3.2))
                ink = QPen(QColor(color), 1.5)
                if dashed:
                    ink.setStyle(Qt.PenStyle.DashLine)
                painter.strokePath(shape, ink)
        if not self.focus.isEmpty() and not self.after:
            rect = matrix.mapRect(self.focus)
            painter.setPen(QPen(QColor("#ffd277"), 1.5, Qt.PenStyle.DashLine))
            painter.drawRect(rect)
        painter.restore()


@dataclass(frozen=True)
class MonitorPicture(FrameOutlines):
    image: QImage
    detail_scale: float

    @classmethod
    def from_frame(cls, image, place):
        width, height = image.width(), image.height()
        layers = FrameOutlines.from_place(place)
        # A decoder may round either side by one pixel. Never stretch a
        # contour across a different aspect ratio or an unknown coordinate grid.
        if (layers is None
                or abs(width * layers.size[1] - height * layers.size[0]) > max(layers.size)):
            return cls((width, height), QRectF(), (), (), False, image, 1.)
        size, focus = layers.size, layers.focus
        detail = 1.
        if not focus.isEmpty():
            detail = max(1., min(3.5, .45 * size[0] / focus.width(), .45 * size[1] / focus.height()))
        return cls(size, focus, layers.before, layers.after, layers.proposed, image, detail)

    def projection(self, screen: QRectF, progress: float) -> QRectF:
        """Fit the entire picture first. Only the monitor zooms, never the underlying Canvas."""
        width, height = self.size
        scale = min(screen.width() / width, screen.height() / height)
        fit = QRectF(0., 0., width * scale, height * scale)
        fit.moveCenter(screen.center())
        if self.detail_scale == 1. or not progress:
            return fit
        factor = self.detail_scale ** progress
        # Move the point of interest to the centre, respecting all four image edges.
        result = QRectF(0., 0., fit.width() * factor, fit.height() * factor)
        point = self.focus.center()
        x = screen.center().x() - point.x() * scale * factor
        y = screen.center().y() - point.y() * scale * factor
        result.moveLeft(max(fit.right() - result.width(), min(fit.left(), x)))
        result.moveTop(max(fit.bottom() - result.height(), min(fit.top(), y)))
        return result

    def draw(self, painter, screen, progress):
        bounds = self.projection(screen, progress)
        painter.save()
        painter.setClipRect(screen, Qt.ClipOperation.IntersectClip)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(bounds, self.image, QRectF(self.image.rect()))
        self.draw_outlines(painter, bounds)
        painter.restore()


def draw_probe(painter, screen, sample):
    """Keep the frame title visible and put coordinates away from the sampled pixel."""
    point, x, y = sample
    painter.save()
    painter.setClipRect(screen, Qt.ClipOperation.IntersectClip)
    path = QPainterPath()
    for delta in (QPointF(1, 0), QPointF(-1, 0), QPointF(0, 1), QPointF(0, -1)):
        path.moveTo(point + delta * 3.)
        path.lineTo(point + delta * 9.)
    painter.strokePath(path, QPen(QColor(9, 17, 26, 192), 3.))
    painter.strokePath(path, QPen(QColor("#f5fffb"), 1.))
    text = f"x {x}   y {y}"
    metrics = painter.fontMetrics()
    box = QRectF(0., 0., metrics.horizontalAdvance(text) + 12., metrics.height() + 4.)
    box.moveRight(screen.right() - 4.)
    if point.y() > screen.center().y():
        box.moveTop(screen.top() + 4.)
    else:
        box.moveBottom(screen.bottom() - 4.)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(9, 17, 26, 208))
    painter.drawRoundedRect(box, 4., 4.)
    painter.setPen(QColor("#f5fffb"))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()


def draw_monitor_icon(painter, center: QPointF, *, folded: bool, hover: bool):
    """Outlined twice so the floating restore button needs no opaque background."""
    x, y = center.x(), center.y()
    if hover:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(17, 48, 65, 224))
        painter.drawRoundedRect(QRectF(x - 12, y - 12, 24, 24), 6, 6)
    path = QPainterPath()
    if folded:
        path.addRoundedRect(QRectF(x - 8, y - 7, 16, 11), 2., 2.)
        path.moveTo(x, y + 4)
        path.lineTo(x, y + 7)
        path.moveTo(x - 4, y + 7)
        path.lineTo(x + 4, y + 7)
    else:
        path.moveTo(x - 5, y)
        path.lineTo(x + 5, y)
    for color, width in ((QColor(7, 16, 27, 207), 4.), (QColor("#eaf8ff"), 1.8)):
        painter.strokePath(path, QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    if folded:
        painter.setBrush(QColor("#46efcd"))
        painter.setPen(QPen(QColor("#112536"), 1.))
        painter.drawEllipse(QPointF(x + 7, y - 6), 3., 3.)


def draw_case(painter, rect, screen, *, character, active, proposed, titles):
    """Dark glass around the picture, with a slim foot only in character mode."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    if character:
        ink = QColor("#445969")
        center = rect.center().x()
        painter.setBrush(ink)
        painter.drawRect(QRectF(center - 8., rect.bottom() - 3., 16., 9.))
        painter.setPen(QPen(QColor(9, 21, 33, 190), 1))
        painter.drawRoundedRect(QRectF(center - 28., rect.bottom() + 5., 56., 4.), 2., 2.)
    painter.setBrush(QColor("#12212d" if character else "#17232f"))
    painter.setPen(QPen(QColor("#08141e"), 2.))
    painter.drawRoundedRect(rect, 7., 7.)
    painter.setPen(QPen(QColor("#6b8495" if character else "#506479"), 1.))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(rect.adjusted(1.5, 1.5, -1.5, -1.5), 5., 5.)
    painter.fillRect(screen, QColor("#08131f"))
    lamp = QColor("#ffca65" if proposed else "#47e5c4" if active else "#9ab5c8")
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(lamp)
    painter.drawEllipse(QPointF(rect.left() + 13, rect.top() + 13), 3., 3.)
    painter.setPen(QColor("#eff7ff"))
    font = painter.font()
    font.setPixelSize(12)
    font.setWeight(font.Weight.DemiBold)
    painter.setFont(font)
    header = QRectF(rect.left() + 23, rect.top(), rect.width() - 52, 26)
    metrics = painter.fontMetrics()
    text = next((title for title in titles if metrics.horizontalAdvance(title) <= header.width()), None)
    if text is None:
        text = metrics.elidedText(titles[-1], Qt.TextElideMode.ElideRight, int(header.width()))
    painter.drawText(header, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
