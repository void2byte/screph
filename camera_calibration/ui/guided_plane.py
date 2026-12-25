"""Source-pixel picking with declared physical plane origin and axes."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                              QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget)


class _PlaneImage(QWidget):
    picked = Signal(float, float)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("calibrationPlaneSourceImage")
        self.setMinimumHeight(210)
        self.setMinimumWidth(200)
        self.pixmap = None
        self.image_size = (0, 0)
        self.anchors = {}

    def image_rect(self):
        if self.pixmap is None:
            return QRectF()
        scaled = self.pixmap.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF((self.width() - scaled.width()) / 2, (self.height() - scaled.height()) / 2, scaled.width(), scaled.height())

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), self.palette().base())
            if self.pixmap is None:
                return
            rect = self.image_rect()
            painter.drawPixmap(rect.toRect(), self.pixmap)
            def mapped(point):
                return QPointF(rect.left() + point[0] / self.image_size[0] * rect.width(), rect.top() + point[1] / self.image_size[1] * rect.height())
            painter.setPen(QPen(self.palette().highlight().color(), 2))
            origin = self.anchors.get("origin")
            if origin:
                for key, label in (("x", "+X"), ("y", "+Y")):
                    if key in self.anchors:
                        end = mapped(self.anchors[key])
                        painter.drawLine(mapped(origin), end)
                        painter.drawText(end + QPointF(5, -5), label)
            for key, point in self.anchors.items():
                center = mapped(point)
                painter.drawEllipse(center, 4, 4)
                if key == "origin":
                    painter.drawText(center + QPointF(5, -5), "O")

    def mousePressEvent(self, event):
        rect = self.image_rect()
        if self.pixmap is not None and event.button() == Qt.MouseButton.LeftButton and rect.contains(event.position()):
            x = min(self.image_size[0] - 1., (event.position().x() - rect.left()) / rect.width() * self.image_size[0])
            y = min(self.image_size[1] - 1., (event.position().y() - rect.top()) / rect.height() * self.image_size[1])
            self.picked.emit(x, y)
        super().mousePressEvent(event)


class PlanePointPicker(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.source_path = ""
        self.source_sha256 = ""
        self.setObjectName("calibrationPlanePointPicker")
        layout = QVBoxLayout(self)
        self.open = QPushButton(self)
        self.open.setObjectName("calibrationPlaneOpenImage")
        self.open.clicked.connect(self._open)
        layout.addWidget(self.open)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.mode = QComboBox(self)
        self.mode.setObjectName("calibrationPlanePickMode")
        self.mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mode.setMinimumContentsLength(12)
        for key in ("origin", "x", "y", "training", "validation"):
            self.mode.addItem(" ", key)
        self.form.addRow(" ", self.mode)
        self.x_length, self.y_length = QDoubleSpinBox(self), QDoubleSpinBox(self)
        for key, control in (("X", self.x_length), ("Y", self.y_length)):
            control.setObjectName("calibrationPlaneAxisLength" + key)
            control.setRange(.001, 1e6)
            control.setValue(100)
            control.setDecimals(3)
            control.setSuffix(" mm")
            self.form.addRow(" ", control)
        layout.addLayout(self.form)
        self.caption = QLabel(self)
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        self.image = _PlaneImage(self)
        self.image.picked.connect(self._pick)
        self.image.hide()
        layout.addWidget(self.image)
        self.retranslate_ui()

    def _open(self):
        self.owner._require_action()
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Исходное изображение плоскости"), "", self.tr("Изображения (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)"))
        if path:
            self.owner._start("guided_import", {"workflow": "plane_image", "path": path})

    def apply_snapshot(self, result):
        self.source_path = result["source_path"]
        self.source_sha256 = result["source_sha256"]
        self.image.pixmap = QPixmap(result["preview_path"])
        self.image.image_size = tuple(result["image_size"])
        self.image.anchors = {}
        self.owner.points.setRowCount(0)
        self.owner._rows.clear()
        if self.owner._artifact is not None and self.owner._artifact["task"] == "plane":
            self.owner._artifact = None
            self.owner.result_path = ""
        self.owner.width.setValue(result["image_size"][0])
        self.owner.height.setValue(result["image_size"][1])
        self.image.show()
        self.image.update()

    def _pick(self, x, y):
        self.owner._require_action()
        if self.owner.is_busy:
            return
        key = self.mode.currentData()
        if key in ("origin", "x", "y"):
            physical = {"origin": (0, 0), "x": (self.x_length.value(), 0), "y": (0, self.y_length.value())}[key]
            self.owner.add_plane_point(False, (x, y, *physical))
            self.image.anchors[key] = (x, y)
            self.image.update()
            next_mode = {"origin": "x", "x": "y", "y": "training"}[key]
            self.mode.setCurrentIndex(self.mode.findData(next_mode))
        else:
            row = self.owner.points.currentRow()
            validation = key == "validation"
            if row >= 0 and self.owner.points.cellWidget(row, 4).currentData() == validation:
                self.owner.points.item(row, 0).setText(format(x, ".6g"))
                self.owner.points.item(row, 1).setText(format(y, ".6g"))
            else:
                self.owner.add_plane_point(validation, (x, y, 0, 0))
                row = self.owner.points.rowCount() - 1
        if key in ("origin", "x", "y"):
            row = self.owner.points.rowCount() - 1
        self.owner.points.setCurrentCell(row, 2)
        self.caption.setText(self.tr("Точка записана в исходных пикселях. Задайте её известные X/Y в миллиметрах в таблице; добавьте четвёртую опорную и три отдельные контрольные точки."))

    def refresh(self):
        enabled = self.owner._allowed() and not self.owner.is_busy
        for control in (self.open, self.mode, self.x_length, self.y_length, self.image):
            control.setEnabled(enabled)

    def retranslate_ui(self):
        self.open.setText(self.tr("Открыть изображение и указать точки мышью"))
        self.open.setAccessibleName(self.open.text())
        for index, text in enumerate((self.tr("Начало координат O"), self.tr("Известная точка на +X"), self.tr("Известная точка на +Y"), self.tr("Опорная точка"), self.tr("Независимая контрольная точка"))):
            self.mode.setItemText(index, text)
        for control, text in ((self.mode, self.tr("Роль выбранной точки")), (self.x_length, self.tr("Расстояние O → точка +X")), (self.y_length, self.tr("Расстояние O → точка +Y"))):
            self.form.labelForField(control).setText(text)
            self.form.labelForField(control).setWordWrap(True)
            control.setAccessibleName(text)
        self.caption.setText(self.tr("Укажите начало и две физические оси плоскости по известным длинам. Щелчок добавляет точку исходного растра; направления O/+X/+Y показаны на изображении. Для расчёта нужны минимум четыре опорные и три независимые контрольные точки."))
        self.image.setAccessibleName(self.tr("Исходное изображение для выбора координат плоскости мышью"))
