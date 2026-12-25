"""Pan/zoom raw/corrected comparison with explicit residual and valid support."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QT_TRANSLATE_NOOP
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGraphicsPixmapItem, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget)


class _CompareItem(QGraphicsPixmapItem):
    fraction = 1.0

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setClipRect(QRectF(0, 0, self.pixmap().width() * self.fraction, self.pixmap().height()))
        super().paint(painter, option, widget)
        painter.restore()


class _ImageView(QGraphicsView):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.parentWidget()._fitted:
            self.parentWidget().fit_image()

    def wheelEvent(self, event):
        if not self.scene().sceneRect().isEmpty():
            factor = 1.25 if event.angleDelta().y() > 0 else .8
            if .01 <= self.transform().m11() * factor <= 32:
                self.scale(factor, factor)
                self.parentWidget()._fitted = False
            event.accept()
        else:
            super().wheelEvent(event)


class CalibrationPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(200, 150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setObjectName("calibrationPreview")
        self._image, self._corrected = QPixmap(), QPixmap()
        self._fitted = True
        self._residual_item = self._support_item = None
        self._vector_data = None
        self._magnification = 20.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        self.mode = QComboBox(self)
        self.mode.setObjectName("calibrationPreviewMode")
        for mode in ("raw", "corrected", "split"):
            self.mode.addItem("", mode)
        self.mode.hide()
        self.fit_button = QPushButton(self)
        self.fit_button.setObjectName("calibrationPreviewFit")
        self.fit_button.clicked.connect(self.fit_image)
        self.domain = QCheckBox(self)
        self.domain.setObjectName("calibrationPreviewValidDomain")
        self.domain.setChecked(True)
        self.domain.hide()
        self.domain.toggled.connect(self._update_mode)
        actions.addWidget(self.mode, 1)
        actions.addWidget(self.domain)
        actions.addWidget(self.fit_button)
        layout.addLayout(actions)
        self.scene = QGraphicsScene(self)
        self.view = _ImageView(self.scene, self)
        self.view.setObjectName("calibrationPreviewCanvas")
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.view.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        layout.addWidget(self.view, 1)
        self.raw_item = self.scene.addPixmap(QPixmap())
        self.corrected_item = _CompareItem()
        self.scene.addItem(self.corrected_item)
        self.placeholder = self.scene.addText("")
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.note)
        self.note.hide()
        self.mode.currentIndexChanged.connect(self._update_mode)
        self.retranslate_ui()

    def show_path(self, path: str):
        self.show_comparison(path, "")

    def show_comparison(self, raw_path: str, corrected_path: str, support_path: str = ""):
        """Paths are SAME-SIZE rasters; mask 255 means full valid footprint."""
        raw = QPixmap(raw_path) if raw_path else QPixmap()
        corrected = QPixmap(corrected_path) if corrected_path else QPixmap()
        if not corrected.isNull() and corrected.size() != raw.size():
            raise ValueError("Comparison previews must have the same dimensions")
        self._image, self._corrected = raw, corrected
        self._vector_data = None
        self._remove_overlay("_residual_item")
        self._remove_overlay("_support_item")
        self.raw_item.setPixmap(raw)
        self.corrected_item.setPixmap(corrected)
        self.scene.setSceneRect(QRectF(raw.rect()))
        self.placeholder.setVisible(raw.isNull())
        self.mode.setVisible(not corrected.isNull())
        self.mode.setCurrentIndex(2 if not corrected.isNull() else 0)
        if support_path and not corrected.isNull():
            mask = QImage(support_path).convertToFormat(QImage.Format.Format_Grayscale8)
            if mask.size() != raw.size():
                raise ValueError("Comparison support mask dimensions differ")
            source = np.frombuffer(mask.constBits(), np.uint8).reshape(mask.height(), mask.bytesPerLine())[:, :mask.width()]
            pixels = np.zeros((mask.height(), mask.width(), 4), np.uint8)
            color = self.palette().highlight().color()
            pixels[:, :, :3] = (color.red(), color.green(), color.blue())
            pixels[:, :, 3] = np.where(source == 255, 0, 105)
            overlay = QImage(pixels.data, mask.width(), mask.height(), pixels.strides[0], QImage.Format.Format_RGBA8888).copy()
            self._support_item = _CompareItem(QPixmap.fromImage(overlay))
            self.scene.addItem(self._support_item)
            self._support_item.setZValue(3)
        self.domain.setVisible(self._support_item is not None)
        self._update_mode()
        self.fit_image()

    def set_residuals(self, row: dict | None, image_size=None, *, magnification=20.0):
        """Draw observed→projected arrows; magnification changes arrows only."""
        self._remove_overlay("_residual_item")
        self._vector_data, self._magnification = row, magnification
        if row is None or self._image.isNull():
            self.note.hide()
            return
        width, height = image_size or (self._image.width(), self._image.height())
        sx, sy = self._image.width() / width, self._image.height() / height
        path = QPainterPath()
        for point, vector in zip(row["image_points"], row["residual_vectors"]):
            start = QPointF(point[0] * sx, point[1] * sy)
            end = start + QPointF(vector[0] * magnification * sx, vector[1] * magnification * sy)
            path.moveTo(start)
            path.lineTo(end)
            path.addEllipse(start, 1.5, 1.5)
        pen = QPen(self.palette().highlight().color(), 1.5)
        pen.setCosmetic(True)
        self._residual_item = self.scene.addPath(path, pen)
        self._residual_item.setZValue(4)
        self._residual_note()
        self._update_mode()

    def _residual_note(self):
        if self._vector_data is not None:
            self.note.setText(self.tr("Векторы: найденная → рассчитанная точка, ×{scale}. Показано {shown}/{total} точек.").format(
                scale=f"{self._magnification:g}", shown=len(self._vector_data["image_points"]), total=self._vector_data["points"]))

    def _remove_overlay(self, attribute):
        item = getattr(self, attribute)
        if item is not None:
            self.scene.removeItem(item)
            setattr(self, attribute, None)

    def _update_mode(self, *_):
        mode = self.mode.currentData()
        corrected = not self._corrected.isNull() and mode != "raw"
        self.corrected_item.setVisible(corrected)
        self.corrected_item.fraction = .5 if mode == "split" else 1.0
        self.corrected_item.update()
        if self._support_item is not None:
            self._support_item.fraction = self.corrected_item.fraction
            self._support_item.update()
            self._support_item.setVisible(corrected and self.domain.isChecked())
        if self._residual_item is not None:
            self._residual_item.setVisible(mode == "raw")
        self.note.setVisible(self._vector_data is not None and mode == "raw")

    def fit_image(self):
        if not self._image.isNull():
            self.view.resetTransform()
            self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._fitted = True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fitted:
            self.fit_image()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self):
        self.fit_button.setText(self.tr("Вписать"))
        self.fit_button.setToolTip(self.tr("Вписать кадр. Колесо — масштаб, перетаскивание — перемещение."))
        self.view.setAccessibleName(self.tr("Просмотр кадра с масштабированием и перемещением"))
        self.mode.setAccessibleName(self.tr("Сравнение исходного и исправленного кадра"))
        self.mode.setToolTip(self.tr("В сравнении слева исправленный кадр, справа исходный. Масштаб и положение общие."))
        for index, text in enumerate((QT_TRANSLATE_NOOP("CalibrationPreview", "Исходный"), QT_TRANSLATE_NOOP(
            "CalibrationPreview",
            "Исправленный",
        ), QT_TRANSLATE_NOOP(
            "CalibrationPreview",
            "Сравнение ½",
        ))):
            self.mode.setItemText(index, self.tr(text))
        self.domain.setText(self.tr("Границы"))
        self.domain.setToolTip(self.tr("Затенены пиксели без полного опорного участка в исходном кадре."))
        self.placeholder.setPlainText(self.tr("Выберите кадр для просмотра"))
        self._residual_note()
