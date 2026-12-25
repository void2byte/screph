"""Small interactive workbench; deliberately separate from Selector UI."""

from __future__ import annotations

import sys

import cv2
import numpy as np
from PySide6.QtCore import Qt, QPoint, QPointF, QRect, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget,
)

from .model import MAX_SIDE, Options, compute, intelligent_scissors_available


def image_array(image: QImage) -> np.ndarray:
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(rgba.constBits(), dtype=np.uint8, count=rgba.sizeInBytes()).reshape(
        rgba.height(), rgba.bytesPerLine()
    )[:, :rgba.width() * 4].reshape(rgba.height(), rgba.width(), 4).copy()


def scene(kind: str) -> QImage:
    """Synthetic scenes show nearby parallel edges and large mistaken jumps."""
    image = QImage(640, 420, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#f2f2ee"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if kind == "far":
        painter.fillRect(QRect(295, 35, 4, 350), QColor("#a6a6a6"))
        painter.fillRect(QRect(335, 35, 6, 350), QColor("#171c21"))
        painter.setPen(QPen(QColor("#c8d1d5"), 2))
        painter.drawLine(QPoint(70, 130), QPoint(565, 275))
    elif kind == "parallel":
        painter.setPen(QPen(QColor("#252c34"), 8))
        painter.drawEllipse(QRect(110, 65, 380, 280))
        painter.setPen(QPen(QColor("#8297a6"), 3))
        painter.drawEllipse(QRect(170, 115, 260, 180))
        painter.setPen(QPen(QColor("#d56c50"), 5))
        painter.drawLine(QPoint(65, 40), QPoint(560, 370))
    else:
        painter.fillRect(QRect(90, 55, 460, 315), QColor("#d7e6f0"))
        painter.setPen(QPen(QColor("#212b36"), 5))
        points = [QPoint(130, 110), QPoint(340, 72), QPoint(520, 170),
                  QPoint(440, 315), QPoint(175, 330), QPoint(130, 110)]
        for first, second in zip(points[:-1], points[1:]):
            painter.drawLine(first, second)
        painter.setPen(QPen(QColor("#7c8e9a"), 2))
        painter.drawEllipse(QRect(225, 165, 180, 110))
    painter.end()
    return image


class TraceCanvas(QWidget):
    trace_finished = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.image = scene("parallel")
        self.trace: list[tuple[float, float]] = []
        self.path = np.empty((0, 2), dtype=np.float64)
        self.dragging = False
        self.setFixedSize(self.image.size())
        self.setMouseTracking(True)
        self.setObjectName("lassoCanvas")

    def set_image(self, image: QImage) -> None:
        self.image = image
        self.setFixedSize(image.size())
        self.clear()

    def clear(self) -> None:
        self.trace = []
        self.path = np.empty((0, 2), dtype=np.float64)
        self.dragging = False
        self.update()

    def _point(self, event) -> tuple[float, float] | None:
        point = event.position()
        if 0 <= point.x() < self.image.width() and 0 <= point.y() < self.image.height():
            return (float(point.x()), float(point.y()))
        return None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            point = self._point(event)
            if point is not None:
                self.clear()
                self.trace.append(point)
                self.dragging = True
                self.update()
                event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self.dragging:
            point = self._point(event)
            if point is not None and (not self.trace or np.linalg.norm(
                    np.subtract(point, self.trace[-1])) >= 3):
                self.trace.append(point)
                self.update()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.dragging:
            point = self._point(event)
            if point is not None and point != self.trace[-1]:
                self.trace.append(point)
            self.dragging = False
            self.update()
            if len(self.trace) >= 2:
                self.trace_finished.emit(np.asarray(self.trace, dtype=np.float64))
            event.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.drawImage(0, 0, self.image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if len(self.trace) >= 2:
            painter.setPen(QPen(QColor(255, 130, 40, 170), 2, Qt.PenStyle.DashLine))
            for first, second in zip(self.trace[:-1], self.trace[1:]):
                painter.drawLine(QPointF(*first), QPointF(*second))
        if len(self.path) >= 2:
            painter.setPen(QPen(QColor("#00dfd7"), 3))
            for first, second in zip(self.path[:-1], self.path[1:]):
                painter.drawLine(QPointF(*first), QPointF(*second))
        painter.end()


class LassoLab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(self.tr("Магнитное лассо — лаборатория сравнения"))
        self.setObjectName("lassoLab")
        self.scene_key: str | None = "parallel"
        self.canvas = TraceCanvas(self)
        self._build_ui()
        self._mode_changed()
        self.resize(1050, 620)

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidget(self.canvas)
        scroll.setWidgetResizable(False)
        scroll.setFrameShape(QFrame.Shape.StyledPanel)
        layout.addWidget(scroll, 1)

        side = QWidget(self)
        side.setMinimumWidth(305)
        side_layout = QVBoxLayout(side)
        form = QFormLayout()
        side_layout.addLayout(form)
        self.mode = QComboBox(side)
        self.mode.setObjectName("lassoMode")
        self.mode.addItem(self.tr("Screph: текущий алгоритм"), "baseline")
        self.mode.addItem(self.tr("OpenCV: Intelligent Scissors"), "opencv")
        self.mode.addItem(self.tr("Узкий коридор траектории"), "corridor")
        self.mode.addItem(self.tr("Эластичная лента"), "ribbon")
        self.mode.setCurrentIndex(2)
        if not intelligent_scissors_available():
            # Through the model: PySide keeps a wrapper of a native row after Qt deletes it.
            self.mode.setItemData(1, 0, Qt.ItemDataRole.UserRole - 1)
            self.mode.setItemText(1, self.tr("OpenCV: недоступен в этой среде"))
        self.mode.currentIndexChanged.connect(self._mode_changed)
        form.addRow(self.tr("Режим"), self.mode)
        self.scenes = QComboBox(side)
        self.scenes.setObjectName("lassoScene")
        self.scenes.addItem(self.tr("Параллельные границы"), "parallel")
        self.scenes.addItem(self.tr("Дальний сильный край"), "far")
        self.scenes.addItem(self.tr("Ломаный контур"), "polygon")
        self.scenes.currentIndexChanged.connect(self._scene_changed)
        form.addRow(self.tr("Сцена"), self.scenes)
        self.radius = self._int(form, "radius", self.tr("Ширина поиска, px"), 2, 48, 18)
        self.contrast = self._int(form, "contrast", self.tr("Контраст, %"), 1, 100, 20)
        self.frequency = self._int(form, "frequency", self.tr("Частота, %"), 0, 100, 57)
        self.anchor_gap = self._int(form, "anchorGap", self.tr("Интервал якорей, px"), 12, 160, 48)
        self.attraction = self._double(form, "attraction", self.tr("Притяжение к краю"), 0, 10, 3)
        self.proximity = self._double(form, "proximity", self.tr("Близость к курсору"), 0, 5, .8)
        self.smoothness = self._double(form, "smoothness", self.tr("Непрерывность"), 0, 8, 1)

        load = QPushButton(self.tr("Открыть изображение…"), side)
        load.setObjectName("lassoLoad")
        load.clicked.connect(self._load_image)
        side_layout.addWidget(load)
        retry = QPushButton(self.tr("Пересчитать путь"), side)
        retry.setObjectName("lassoRecompute")
        retry.clicked.connect(self.recompute)
        side_layout.addWidget(retry)
        preset = QPushButton(self.tr("Показать пример траектории"), side)
        preset.setObjectName("lassoExampleTrace")
        preset.clicked.connect(self.example_trace)
        side_layout.addWidget(preset)
        clear = QPushButton(self.tr("Очистить траекторию"), side)
        clear.setObjectName("lassoClear")
        clear.clicked.connect(self.canvas.clear)
        side_layout.addWidget(clear)
        self.hint = QLabel(side)
        self.hint.setWordWrap(True)
        side_layout.addWidget(self.hint)
        self.status = QLabel(self.tr("Зажмите левую кнопку и проведите приблизительно вдоль границы."), side)
        self.status.setObjectName("lassoStatus")
        self.status.setWordWrap(True)
        side_layout.addWidget(self.status)
        side_layout.addStretch()
        layout.addWidget(side)
        self.canvas.trace_finished.connect(self.recompute)

    @staticmethod
    def _int(form: QFormLayout, name: str, label: str, low: int, high: int, value: int) -> QSpinBox:
        control = QSpinBox()
        control.setObjectName(name)
        control.setRange(low, high)
        control.setValue(value)
        form.addRow(label, control)
        return control

    @staticmethod
    def _double(form: QFormLayout, name: str, label: str, low: float, high: float,
                value: float) -> QDoubleSpinBox:
        control = QDoubleSpinBox()
        control.setObjectName(name)
        control.setRange(low, high)
        control.setSingleStep(.1)
        control.setValue(value)
        form.addRow(label, control)
        return control

    def _mode_changed(self) -> None:
        mode = self.mode.currentData()
        for widget in (self.radius, self.contrast, self.frequency):
            widget.setEnabled(mode == "baseline" or
                              (mode in ("corridor", "ribbon") and widget != self.frequency))
        self.anchor_gap.setEnabled(mode == "opencv")
        for widget in (self.attraction, self.proximity, self.smoothness):
            widget.setEnabled(mode in ("corridor", "ribbon"))
        explanations = {
            "baseline": self.tr("Текущий MagneticLassoSession. Может отказать по лимиту поиска; это часть сравнения."),
            "opencv": self.tr("Настоящий OpenCV IntelligentScissorsMB. Его путь строится между точками траектории; прозрачность смешивается с белым."),
            "corridor": self.tr("Экспериментальный DP: поиск только в узком коридоре вдоль мыши."),
            "ribbon": self.tr("Экспериментальный DP: мягкая привязка к мыши и награда непрерывной границе."),
        }
        self.hint.setText(explanations[mode])

    def _scene_changed(self) -> None:
        self.scene_key = self.scenes.currentData()
        self.canvas.set_image(scene(self.scene_key))
        self.status.setText(self.tr("Зажмите левую кнопку и проведите приблизительно вдоль границы."))

    def _load_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Изображение для лассо"), "",
                                               self.tr("Изображения (*.png *.jpg *.jpeg *.bmp *.webp)"))
        if not path:
            return
        image = QImage(path)
        if image.isNull():
            self.status.setText(self.tr("Не удалось открыть изображение."))
            return
        if max(image.width(), image.height()) > MAX_SIDE:
            image = image.scaled(MAX_SIDE, MAX_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        self.scene_key = None
        self.canvas.set_image(image.convertToFormat(QImage.Format.Format_RGBA8888))
        self.status.setText(self.tr("Изображение загружено. Траектория измеряется в пикселях этого превью."))

    def options(self) -> Options:
        return Options(mode=self.mode.currentData(), radius=self.radius.value(),
                       contrast=self.contrast.value(), frequency=self.frequency.value(),
                       attraction=self.attraction.value(), proximity=self.proximity.value(),
                       smoothness=self.smoothness.value(), anchor_gap=self.anchor_gap.value())

    def example_trace(self) -> None:
        if self.scene_key is None:
            self.status.setText(self.tr("Пример доступен только для встроенных сцен."))
            return
        if self.scene_key == "far":
            points = np.stack((np.full(38, 305.0), np.linspace(70, 350, 38)), axis=1)
        elif self.scene_key == "parallel":
            ys = np.linspace(142, 278, 38)
            xs = 300 - 130 * np.sqrt(1 - ((ys - 205) / 90) ** 2) - 10
            points = np.stack((xs, ys), axis=1)
        else:
            vertices = np.asarray([[134, 115], [334, 78], [510, 171],
                                   [435, 310], [180, 325]], dtype=np.float64)
            points = np.concatenate([
                np.linspace(first + [9, 8], second + [9, 8], 14)
                for first, second in zip(vertices[:-1], vertices[1:])
            ])
        self.canvas.trace = [tuple(point) for point in points]
        self.canvas.path = np.empty((0, 2), dtype=np.float64)
        self.canvas.update()
        self.recompute()

    def recompute(self, _trace: object = None) -> None:
        if len(self.canvas.trace) < 2:
            self.status.setText(self.tr("Сначала проведите траекторию мышью по изображению."))
            return
        self.status.setText(self.tr("Вычисление…"))
        QApplication.processEvents()
        try:
            result = compute(image_array(self.canvas.image),
                             np.asarray(self.canvas.trace, dtype=np.float64), self.options())
        except (RuntimeError, ValueError, cv2.error) as exc:
            self.canvas.path = np.empty((0, 2), dtype=np.float64)
            self.status.setText(self.tr("Путь не найден: {error}").format(error=str(exc)))
        else:
            self.canvas.path = result.points
            self.status.setText(self.tr("{count} точек · {ms:.0f} мс · среднее отклонение {mean:.1f} px · максимум {maximum:.1f} px\n{detail}").format(
                count=len(result.points), ms=result.elapsed_ms,
                mean=result.mean_deviation, maximum=result.max_deviation,
                detail=result.detail))
        self.canvas.update()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = LassoLab()
    window.show()
    return app.exec()
