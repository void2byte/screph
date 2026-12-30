"""Background-free Canvas hint text: white glyphs with a black outline.

Canvas hints sit on top of arbitrary image content, so a theme colour can
vanish on a matching background and an opaque panel hides the markup the user
is working on. A light fill with a dark outline keeps contrast on any pixels.
"""

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen, QTextLayout, QTextOption

TEXT_FILL = QColor(255, 255, 255)
TEXT_OUTLINE = QColor(0, 0, 0)
OUTLINE_WIDTH = 2.5
# Half of the outline lies outside the glyph path.
OUTLINE_MARGIN = OUTLINE_WIDTH / 2


def outlined_text_path(font, text: str, max_width: float) -> tuple[QPainterPath, QSizeF]:
    """Lay out ``text`` (``\\n`` separated paragraphs) wrapped to ``max_width``.

    Returns the glyph path with its top-left at (0, 0) and the size of the
    laid-out text without the outline margin.
    """
    metrics = QFontMetricsF(font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    path = QPainterPath()
    width = 0.0
    y = 0.0
    for paragraph in str(text).split("\n"):
        if not paragraph:
            y += metrics.lineSpacing()
            continue
        layout = QTextLayout(paragraph, font)
        layout.setTextOption(option)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1.0, max_width))
            line.setPosition(QPointF(0, y))
            chunk = paragraph[line.textStart():line.textStart() + line.textLength()].rstrip()
            if chunk:
                path.addText(QPointF(line.x(), y + line.ascent()), font, chunk)
                width = max(width, metrics.horizontalAdvance(chunk))
            y += line.height()
        layout.endLayout()
    return path, QSizeF(min(width, max(1.0, max_width)), y)


def draw_outlined_path(painter: QPainter, path: QPainterPath, outline: QColor = TEXT_OUTLINE) -> None:
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(outline, OUTLINE_WIDTH)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.strokePath(path, pen)
        painter.fillPath(path, TEXT_FILL)
    finally:
        painter.restore()


def draw_outlined_text(painter: QPainter, rect: QRectF, text: str, font) -> None:
    """Paint wrapped outlined text inside ``rect`` (top-left aligned)."""
    path, _size = outlined_text_path(font, text, rect.width())
    path.translate(rect.topLeft())
    draw_outlined_path(painter, path)


def draw_outlined_line(painter: QPainter, rect: QRectF, text: str, font) -> None:
    """Paint one unwrapped outlined line vertically centred in ``rect``."""
    metrics = QFontMetricsF(font)
    baseline = rect.top() + (rect.height() - metrics.height()) / 2 + metrics.ascent()
    path = QPainterPath()
    path.addText(QPointF(rect.left(), baseline), font, str(text))
    draw_outlined_path(painter, path)
