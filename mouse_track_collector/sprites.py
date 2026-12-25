"""Simple toy characters, rasterized into a bounded set of animation frames."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen

from .rendering import RasterCache, pixmap_for

MODE_COLORS = {
    "classic": "#4e83df",
    "cartoons": "#ed826e",
    "tanks": "#69b68a",
    "hamster": "#e4b652",
}
INK = QColor("#24344d")
PAPER = QColor("#eef4fa")
COLORS = tuple(QColor(value) for value in MODE_COLORS.values())


class SpriteAtlas:
    def __init__(self, rasters: RasterCache):
        self.rasters = rasters

    def pixmap(self, name: str, size: QSize, dpr: float, frame=0, variant=0):
        def render():
            image = pixmap_for(size, dpr)
            painter = QPainter(image)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.translate(size.width() / 2, size.height() / 2)
                painter.scale(size.width() / 64, size.height() / 64)
                self._paint(painter, name, frame, variant)
            finally:
                painter.end()
            return image

        return self.rasters.get(
            ("sprite", name, size.width(), size.height(), dpr, frame, variant), render
        )

    def draw(self, painter, name, rect: QRectF, frame=0, variant=0):
        size = QSize(max(1, round(rect.width())), max(1, round(rect.height())))
        image = self.pixmap(
            name, size, painter.device().devicePixelRatioF(), frame, variant
        )
        painter.drawPixmap(rect, image, QRectF(image.rect()))

    def icon(self, mode: str) -> QIcon:
        icon = QIcon()
        for dpr in (1.0, 2.0):
            icon.addPixmap(self.pixmap(mode, QSize(48, 48), dpr, variant=1))
        return icon

    @staticmethod
    def _rect(p, x, y, w, h, color, radius=0, outline=True):
        p.setPen(QPen(INK, 2.5) if outline else Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

    @staticmethod
    def _circle(p, x, y, radius, color, outline=True):
        p.setPen(QPen(INK, 2.5) if outline else Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(x, y), radius, radius)

    def _eyes(self, p, frame, y=-5, spacing=12):
        for x in (-spacing, spacing):
            if frame == 10:
                p.setPen(QPen(INK, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(x - 4, y), QPointF(x + 4, y))
            else:
                self._circle(p, x, y, 8, PAPER, False)
                self._circle(p, x + (1 if frame < 6 else -1), y + 1, 3.5, INK, False)
                self._circle(p, x + 2, y - 1, 1, PAPER, False)

    def _tile(self, p, color):
        # Opaque square corners are part of the clickable body in every mode.
        p.fillRect(QRectF(-32, -32, 64, 64), INK)
        p.fillRect(QRectF(-29, -29, 58, 58), color)
        p.fillRect(QRectF(-27, -27, 54, 4), color.lighter(125))
        p.fillRect(QRectF(-27, 24, 54, 3), color.darker(115))

    def _paint(self, p, name, frame, variant):
        color = COLORS[variant % len(COLORS)]
        bob = (0, 0, 1, 1, 2, 2, 2, 1, 1, 0, 0, 0)[frame % 12]
        if name == "classic":
            self._tile(p, QColor(MODE_COLORS[name]).lighter(140))
            for radius, fill in (
                (23, QColor(MODE_COLORS[name])),
                (16, PAPER),
                (8, QColor(MODE_COLORS[name])),
            ):
                self._circle(p, 0, 0, radius, fill, False)
            self._circle(p, 0, 0, 3 + bob * 0.5, INK, False)
        elif name == "cartoons":
            self._tile(p, color)
            self._eyes(p, frame, y=-6 + bob)
            p.setPen(QPen(INK, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(-11, 1 + bob, 22, 16), 180 * 16, 180 * 16)
            if variant % 2:
                self._rect(p, 1, 12 + bob, 7, 7, PAPER, radius=2, outline=False)
            for x in (-21, 21):
                self._circle(p, x, 8, 3, color.lighter(145), False)
        elif name == "hamster":
            gold = QColor(MODE_COLORS[name])
            self._tile(p, gold)
            for x in (-19, 19):
                self._circle(p, x, -19, 9, gold.lighter(125))
                self._circle(p, x, -19, 4, QColor(MODE_COLORS["cartoons"]), False)
            for x in (-13, 13):
                self._circle(p, x, 11, 13 + bob * 0.5, PAPER, False)
            self._eyes(p, frame, y=-5)
            self._rect(p, -4, 5, 8, 5, INK, radius=2, outline=False)
            self._rect(p, -5, 12, 10, 8, PAPER, radius=1)
            p.drawLine(QPointF(0, 14), QPointF(0, 19))
        elif name == "tanks":
            green = QColor(MODE_COLORS[name])
            self._tile(p, green.lighter(135))
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            for x in (-24, 14):
                self._rect(p, x, -22, 10, 46, INK, outline=False)
                for y in range(-19, 20, 8):
                    self._rect(
                        p, x + 2, y + frame % 3, 6, 3, green.lighter(160), outline=False
                    )
            self._rect(p, -16, -19, 32, 39, green)
            self._rect(p, -10, -10, 20, 22, green.darker(120))
            self._rect(p, -3, -27, 6, 24, PAPER)
            self._rect(p, -5, 3, 10, 6, green.lighter(155), outline=False)
        elif name == "soldier":
            green = QColor(MODE_COLORS["tanks"])
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            self._rect(p, -12, -1, 24, 22, green)
            for x in (-11, 3):
                self._rect(p, x, 22, 8, 8, INK, outline=False)
            self._rect(p, -12, -20, 24, 21, PAPER)
            self._rect(p, -17, -25, 34, 11, green)
            for x in (-6, 5):
                self._rect(p, x, -11, 3, 4, INK, outline=False)
            self._rect(p, 14, -15 if frame else 3, 7, 18, green)
        elif name == "ball":
            self._circle(p, 0, 0, 25, QColor(MODE_COLORS["cartoons"]))
            p.setPen(QPen(PAPER, 7))
            p.drawArc(QRectF(-21, -21, 42, 42), 10 * 16, 115 * 16)
            p.drawLine(QPointF(-18, 12), QPointF(16, -14))
        elif name == "grenade":
            self._rect(p, -6, -26, 12, 8, PAPER, radius=2)
            self._rect(p, -18, -18, 36, 43, QColor(MODE_COLORS["tanks"]), radius=10)
            p.setPen(QPen(INK, 3))
            p.drawLine(QPointF(-15, 2), QPointF(15, 2))
            p.drawLine(QPointF(0, -15), QPointF(0, 22))
        elif name == "wallet":
            self._rect(p, -26, -18, 52, 38, QColor(MODE_COLORS["classic"]), radius=7)
            self._rect(p, 4, -5, 22, 13, PAPER, radius=3)
            self._circle(p, 13, 1.5, 2, INK, False)
        elif name == "coin":
            p.scale(max(0.2, frame / 10), 1)
            gold = QColor(MODE_COLORS["hamster"])
            self._circle(p, 0, 0, 27, gold)
            self._circle(p, 0, 0, 19, gold.lighter(135))
            self._rect(p, -3, -11, 6, 22, gold.darker(155), radius=2, outline=False)
        else:
            raise KeyError(name)
