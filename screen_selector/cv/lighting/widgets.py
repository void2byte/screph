"""Small presentation widgets for the lighting workbench."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsPixmapItem, QGridLayout, QLabel, QWidget

from screen_selector.cv.widgets.result_image_view import ResultImageView


def image_to_qimage(image: np.ndarray) -> QImage:
    if image.ndim == 2:
        return QImage(image.data, image.shape[1], image.shape[0], image.strides[0],
                      QImage.Format.Format_Grayscale8).copy()
    return QImage(image.data, image.shape[1], image.shape[0], image.strides[0],
                  QImage.Format.Format_BGR888).copy()


class _WipePixmap(QGraphicsPixmapItem):
    fraction = 0.5
    right_side = False

    def paint(self, painter, option, widget=None):
        painter.save()
        rectangle = self.boundingRect()
        if self.right_side:
            rectangle.setLeft(rectangle.width() * self.fraction)
        else:
            rectangle.setWidth(rectangle.width() * self.fraction)
        painter.setClipRect(rectangle)
        super().paint(painter, option, widget)
        painter.restore()
        if not self.right_side and 0 < self.fraction < 1:
            painter.setPen(QPen(QColor(255, 255, 255), 1))
            x = self.boundingRect().width() * self.fraction
            painter.drawLine(x, 0, x, self.boundingRect().height())


class LightingImageView(ResultImageView):
    """One image-coordinate transform for result, original and wipe comparison."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._original = None
        self._result = None
        self._clipping = None
        self._wipe_item = None
        self._clipping_item = None
        self.mode = 'wipe'
        self.fraction = 0.5
        self.show_clipping = False
        self.selection_rect = None
        self.setObjectName('lightingImageView')
        # A stable viewport avoids the one-pixel pan change caused by scroll
        # bars appearing asynchronously after switching from fit to 1:1.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)

    def set_preview(self, original: QImage, result: QImage, clipping: QImage, *, selection_rect=None):
        self._original, self._result, self._clipping = original, result, clipping
        self.selection_rect = QRectF(*selection_rect) if selection_rect is not None else None
        self.refresh()

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if self.selection_rect is None:
            return
        # A cosmetic double outline stays readable at every zoom and never
        # becomes part of the result pixels or the clipping overlay.
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        halo = QPen(self.palette().color(QPalette.ColorRole.HighlightedText), 4)
        halo.setCosmetic(True)
        painter.setPen(halo)
        painter.drawRect(self.selection_rect)
        pen = QPen(self.palette().color(QPalette.ColorRole.Highlight), 2, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawRect(self.selection_rect)
        painter.restore()

    def refresh(self):
        if self._result is None:
            return
        for item in (self._wipe_item, self._clipping_item):
            if item is not None:
                self.scene().removeItem(item)
        self._wipe_item = self._clipping_item = None
        self.set_image(self._original if self.mode == 'original' else self._result,
                       preserve_view=True)
        if self.mode == 'wipe':
            self._wipe_item = _WipePixmap(QPixmap.fromImage(self._original))
            self._wipe_item.fraction = self.fraction
            self._wipe_item.setZValue(1)
            self.scene().addItem(self._wipe_item)
        if (self.show_clipping and self.mode != 'original'
                and self._clipping is not None and not self._clipping.isNull()):
            self._clipping_item = _WipePixmap(QPixmap.fromImage(self._clipping))
            self._clipping_item.right_side = True
            self._clipping_item.fraction = self.fraction if self.mode == 'wipe' else 0
            self.scene().addItem(self._clipping_item)
            self._clipping_item.setZValue(2)

    def set_fraction(self, fraction):
        self.fraction = fraction
        if self._wipe_item is not None:
            self._wipe_item.fraction = fraction
            self._wipe_item.update()
        if self._clipping_item is not None and self.mode == 'wipe':
            self._clipping_item.fraction = fraction
            self._clipping_item.update()


class HistogramWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.original = []
        self.result = []
        self.setObjectName('lightingHistogram')
        self.setMinimumHeight(95)

    def sizeHint(self):
        return QSize(320, 105)

    def set_histograms(self, original, result):
        self.original, self.result = original, result
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            area = QRectF(self.rect()).adjusted(3, 5, -3, -16)
            painter.fillRect(self.rect(), self.palette().brush(QPalette.ColorRole.Base))
            maximum = max([1, *self.original, *self.result])
            for histogram, role in ((self.original, QPalette.ColorRole.Mid),
                                    (self.result, QPalette.ColorRole.Highlight)):
                painter.setPen(QPen(self.palette().color(role), 1.3))
                for index, value in enumerate(histogram):
                    x = area.left() + index * area.width() / 255
                    painter.drawLine(x, area.bottom(), x, area.bottom() - value / maximum * area.height())
            painter.setPen(self.palette().color(QPalette.ColorRole.Text))
            painter.drawText(3, self.height() - 2, '0')
            painter.drawText(self.width() - 25, self.height() - 2, '255')


class LightingStatisticsWidget(QWidget):
    """Native layout keeps every diagnostic row visible at different DPI."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('lightingStatistics')
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(3)
        self._cells = {}
        self.note = QLabel(self)
        self.note.setWordWrap(True)

    def set_rows(self, headers, rows, footnote):
        self.grid.removeWidget(self.note)
        for index, row in enumerate([('', *headers), *rows]):
            for column, text in enumerate(row):
                key = (index, column)
                if key not in self._cells:
                    label = QLabel(self)
                    label.setTextFormat(Qt.TextFormat.PlainText)
                    font = label.font()
                    font.setBold(index == 0)
                    label.setFont(font)
                    self._cells[key] = label
                    self.grid.addWidget(label, index, column)
                self._cells[key].setText(text)
        self.note.setText(footnote)
        self.grid.addWidget(self.note, len(rows) + 1, 0, 1, 3)
        self.grid.activate()
        self.updateGeometry()
