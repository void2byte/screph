"""Collapsed branches of the map: small stacks of frame previews beside the image.

A stack shows the nearest frame on top and the edges of the next ones under it,
so it costs little screen space at any zoom. Hovering fans it out into readable
previews; "expand" hands the branch to the full map. The widget sits above the
Canvas image but covers only its own rectangle, so Canvas tools keep working
everywhere else. It holds no project state: the layer gives it references,
captions and a picture provider.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from .style import picture_rect

COLLAPSED_WIDTH = 60
FANNED_WIDTH = 150
_LAYERS = 5        # edges visible under the top card
_STEP = 5          # px between edges
_GAP = 8
_FAN_LIMIT = 8


class FrameStack(QWidget):
    activated = Signal(object)        # Ref: open the frame
    edit_requested = Signal(object)   # Ref: open it for markup
    expand_requested = Signal(str)    # side
    menu_requested = Signal(object, QPoint)

    def __init__(self, parent, side: str, pictures):
        super().__init__(parent)
        self.side = side                  # "before" | "after" | "other"
        self._pictures = pictures         # Ref -> QImage | None
        self._opacity = 1.0
        self.setObjectName(f"canvasProjectMapStack_{side}")
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.entries: list[tuple] = []    # (Ref, caption) viewed last first, then nearest
        self.aspect = 9 / 16
        self.fanned = False
        self._anchor = QRect()
        self._pane = QRect()
        self._hover = -1
        self._cells: list[tuple[QRectF, object]] = []   # fanned: (rect, Ref or side)
        self._collapse = QTimer(self)
        self._collapse.setSingleShot(True)
        self._collapse.setInterval(280)
        self._collapse.timeout.connect(self._fold)
        self.expand_text = "Развернуть ветку"
        # Fan-out: previews fly from the top card to their places, one after another.
        self._origin = QRectF()
        self._last_collapsed = QRect()
        self.placed = False
        self._progress = 1.0
        self._bloom = QVariantAnimation(self)
        self._bloom.setDuration(420)
        self._bloom.setStartValue(0.0)
        self._bloom.setEndValue(1.0)
        self._bloom.valueChanged.connect(self._grow)
        self._overshoot = QEasingCurve(QEasingCurve.Type.OutBack)
        self._overshoot.setOvershoot(1.3)
        self.hide()

    # --- content and placement --------------------------------------------

    def set_opacity(self, opacity: float):
        if opacity != self._opacity:
            self._opacity = opacity
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, opacity < 0.5)
            self.update()

    def set_entries(self, entries, aspect: float):
        aspect = min(1.6, max(0.3, aspect))
        if entries == self.entries and abs(aspect - self.aspect) <= 1e-3:
            return
        self.entries, self.aspect = list(entries), aspect
        if not self.entries:
            self.fanned = False
        self._layout()

    def dock(self, anchor: QRect, pane: QRect):
        """``anchor`` is the image on screen, ``pane`` the visible part of the pane."""
        self._anchor, self._pane = QRect(anchor), QRect(pane)
        self._layout()

    def _card(self, width) -> QSize:
        return QSize(width, max(18, round(width * self.aspect)))

    def _stack_size(self, width: int) -> QSize:
        card = self._card(width)
        depth = (min(len(self.entries), _LAYERS + 1) - 1) * self._step(width)
        if self.side == "other":
            return QSize(card.width(), card.height() + depth)
        return QSize(card.width() + depth, card.height())

    def _width(self) -> int:
        """Card width of the folded stack as placed (it shrinks in a narrow margin)."""
        rect = self._last_collapsed
        for width in (COLLAPSED_WIDTH, 44, 32, 22):
            if rect.size() == self._stack_size(width):
                return width
        return COLLAPSED_WIDTH

    @staticmethod
    def _step(width: int) -> int:
        return max(2, round(_STEP * width / COLLAPSED_WIDTH))

    def _collapsed_rect(self) -> QRect | None:
        """A place in the free margin; a folded stack never covers the image.

        Beside the image on its own side first, then in the margin below or above
        it at that end, then smaller in whatever margin is left. None: no room.
        """
        pane = self._pane.adjusted(4, 4, -4, -4)
        image = self._anchor
        visible = image.intersected(pane)
        if visible.isEmpty():
            visible = pane
        for width in (COLLAPSED_WIDTH, 44, 32, 22):
            size = self._stack_size(width)
            w, h = size.width(), size.height()
            middle_y = visible.center().y() - h // 2
            below, above = image.bottom() + _GAP, image.top() - _GAP - h
            if self.side == "before":
                spots = [(image.left() - _GAP - w, middle_y), (visible.left(), below), (visible.left(), above)]
            elif self.side == "after":
                spots = [(image.right() + _GAP, middle_y), (visible.right() - w, below), (visible.right() - w, above)]
            else:
                spots = [(visible.center().x() - w // 2, below), (visible.center().x() - w // 2, above)]
            for x, y in spots:
                rect = QRect(QPoint(x, y), size)
                if pane.contains(rect) and not rect.intersects(image):
                    return rect
        return None

    def _fanned_cells(self) -> tuple[QRect, list[tuple[QRectF, object]]]:
        pane = self._pane.adjusted(6, 6, -6, -6)
        shown = self.entries[:_FAN_LIMIT]
        count = len(shown) + 1  # the expand tile
        card = self._card(FANNED_WIDTH)
        # Columns that fit the pane; rows grow away from the image.
        columns = max(1, min(count, (pane.width() + _GAP) // (card.width() + _GAP)))
        if self.side != "other":
            room = (self._anchor.left() - pane.left()) if self.side == "before" else (pane.right() - self._anchor.right())
            columns = max(1, min(columns, max(1, (room - _GAP) // (card.width() + _GAP)), count))
        rows = (count + columns - 1) // columns
        size = QSize(columns * (card.width() + _GAP) - _GAP, rows * (card.height() + _GAP) - _GAP)
        collapsed = self._collapsed_rect() or self._last_collapsed
        if self.side == "before":
            x = collapsed.right() - size.width()
        elif self.side == "after":
            x = collapsed.left()
        else:
            x = collapsed.center().x() - size.width() // 2
        y = collapsed.center().y() - size.height() // 2 if self.side != "other" else collapsed.top()
        x = min(max(x, pane.left()), max(pane.left(), pane.right() - size.width()))
        y = min(max(y, pane.top()), max(pane.top(), pane.bottom() - size.height()))
        area = QRect(QPoint(x, y), size)
        cells = []
        targets = [row[0] for row in shown] + [self.side]
        for n, target in enumerate(targets):
            column, row = n % columns, n // columns
            if self.side == "before":
                column = columns - 1 - column  # nearest frame next to the image
            cells.append((QRectF(column * (card.width() + _GAP), row * (card.height() + _GAP),
                                 card.width(), card.height()), target))
        return area, cells

    def _layout(self):
        self.placed = False
        if not self.entries or self._pane.isEmpty():
            self.hide()
            return
        collapsed = self._collapsed_rect()
        if collapsed is not None:
            self._last_collapsed = collapsed
        if self.fanned:
            area, self._cells = self._fanned_cells()
            self.setGeometry(area)
        elif collapsed is None:
            self.hide()  # no free margin: never draw over the image
            return
        else:
            self._cells = []
            self.setGeometry(collapsed)
        self.placed = True
        self.update()

    # --- hover fan ----------------------------------------------------------

    def fan(self):
        self._collapse.stop()
        if not self.fanned and self.entries:
            top = self._collapsed_rect() or self._last_collapsed
            card = self._card(self._width())
            left = top.right() - card.width() + 1 if self.side == "before" else top.left()
            self._origin = QRectF(QPointF(left, top.top()), QSizeF(card))
            self.fanned = True
            self.raise_()
            self._layout()
            self._progress = 0.0
            self._bloom.stop()
            self._bloom.start()

    def _grow(self, value):
        self._progress = float(value)
        self.update()

    def _cell_rect(self, n, rect: QRectF) -> QRectF:
        if self._progress >= 1.0:
            return rect
        count = max(1, len(self._cells))
        delay = 0.45 * n / count
        t = min(1.0, max(0.0, (self._progress - delay) / (1.0 - 0.45 * (count - 1) / count)))
        e = self._overshoot.valueForProgress(t)
        start = self._origin.translated(-self.x(), -self.y())
        return QRectF(start.left() + (rect.left() - start.left()) * e, start.top() + (rect.top() - start.top()) * e,
                      start.width() + (rect.width() - start.width()) * e,
                      start.height() + (rect.height() - start.height()) * e)

    def fold(self):
        self._collapse.stop()
        if self.fanned:
            self.fanned = False
            self._layout()

    def enterEvent(self, event):
        self.fan()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = -1
        self._collapse.start()
        super().leaveEvent(event)

    def _fold(self):
        if self.fanned and not self.rect().contains(self.mapFromGlobal(self.cursor().pos())):
            self.fanned = False
            self._layout()

    def _cell_at(self, point) -> int:
        return next((n for n, (rect, _) in enumerate(self._cells) if rect.contains(QPointF(point))), -1)

    def mouseMoveEvent(self, event):
        hover = self._cell_at(event.position())
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, event):
        event.accept()
        if not self.fanned:
            self.fan()
            return
        n = self._cell_at(event.position())
        if n < 0:
            return
        target = self._cells[n][1]
        if event.button() == Qt.MouseButton.RightButton:
            if not isinstance(target, str):
                self.menu_requested.emit(target, event.globalPosition().toPoint())
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if isinstance(target, str):
            self.fanned = False
            self.expand_requested.emit(target)
        else:
            self.activated.emit(target)

    def mouseDoubleClickEvent(self, event):
        n = self._cell_at(event.position())
        if self.fanned and n >= 0 and not isinstance(self._cells[n][1], str):
            self.edit_requested.emit(self._cells[n][1])
        event.accept()

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            if not self.fanned:
                QToolTip.showText(event.globalPos(), self.toolTip(), self)
                return True
            n = self._cell_at(event.pos())
            if n >= 0:
                target = self._cells[n][1]
                text = self.expand_text if isinstance(target, str) else dict(self.entries).get(target, "")
                QToolTip.showText(event.globalPos(), text, self)
                return True
        return super().event(event)

    # --- painting -------------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.fanned:
            self._paint_fan(painter)
        else:
            self._paint_stack(painter)
        painter.end()

    def _picture(self, painter, rect: QRectF, ref, shade: float = 0.0):
        palette = self.palette()
        path = QPainterPath()
        path.addRoundedRect(rect, 3, 3)
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(rect, palette.base())
        image = self._pictures(ref)
        if image is not None and not image.isNull():
            painter.drawImage(picture_rect(rect, image.size()), image)
        if shade > 0:
            painter.fillRect(rect, QColor(0, 0, 0, int(255 * shade)))
        painter.restore()
        border = QColor(palette.text().color())
        border.setAlphaF(0.45)
        painter.setPen(QPen(border, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 3, 3)

    def _paint_stack(self, painter):
        width = self._width()
        card = QSizeF(self._card(width))
        layers = min(len(self.entries), _LAYERS + 1)
        for k in reversed(range(layers)):
            offset = k * self._step(width)
            if self.side == "before":
                origin = QPointF(self.width() - card.width() - offset, 0)
            elif self.side == "after":
                origin = QPointF(offset, 0)
            else:
                origin = QPointF(0, offset)
            self._picture(painter, QRectF(origin, card), self.entries[k][0], shade=0.12 * k)
        # How many frames the stack holds.
        top = QRectF(QPointF(self.width() - card.width(), 0) if self.side == "before" else QPointF(0, 0), card)
        text = str(len(self.entries))
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, self.font().pointSizeF() * 0.8))
        font.setBold(True)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 8
        badge = QRectF(top.right() - width - 2, top.top() + 2, width, painter.fontMetrics().height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.palette().highlight())
        painter.drawRoundedRect(badge, badge.height() / 2, badge.height() / 2)
        painter.setPen(self.palette().highlightedText().color())
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_fan(self, painter):
        palette = self.palette()
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, self.font().pointSizeF() * 0.85))
        painter.setFont(font)
        captions = dict(self.entries)
        # Later cards first, so the nearest frame flies out on top.
        for n, (final, target) in reversed(list(enumerate(self._cells))):
            rect = self._cell_rect(n, final)
            if rect.width() < 4:
                continue
            hovered = n == self._hover
            if isinstance(target, str):
                # A compact button in the middle of its cell, not a blank card-sized box.
                more = len(self.entries) - min(len(self.entries), _FAN_LIMIT)
                text = self.expand_text + (f"  +{more}" if more else "")
                metrics = painter.fontMetrics()
                width = min(rect.width(), metrics.horizontalAdvance(text) + 22)
                height = min(rect.height(), metrics.height() + 12)
                button = QRectF(rect.center().x() - width / 2, rect.center().y() - height / 2, width, height)
                fill = QColor(palette.highlight().color() if hovered else palette.window().color())
                fill.setAlphaF(0.95 if hovered else 0.9)
                painter.setPen(QPen(palette.highlight().color(), 1.2))
                painter.setBrush(fill)
                painter.drawRoundedRect(button, height / 2, height / 2)
                painter.setPen(palette.highlightedText().color() if hovered else palette.text().color())
                painter.drawText(button, Qt.AlignmentFlag.AlignCenter,
                                 metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(button.width()) - 12))
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 60))
            painter.drawRoundedRect(rect.translated(1.5, 2.5), 4, 4)
            self._picture(painter, rect, target)
            caption = QRectF(rect.left(), rect.bottom() - 18, rect.width(), 18)
            veil = QColor(palette.window().color())
            veil.setAlphaF(0.85)
            painter.fillRect(caption, veil)
            painter.setPen(palette.text().color())
            painter.drawText(caption.adjusted(5, 0, -5, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             painter.fontMetrics().elidedText(captions.get(target, ""), Qt.TextElideMode.ElideRight,
                                                              int(caption.width() - 10)))
            if hovered:
                painter.setPen(QPen(palette.highlight().color(), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect, 4, 4)

