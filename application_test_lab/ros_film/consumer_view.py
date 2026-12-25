"""Teaching application: measured geometry from independent DDS receipts."""
import math

from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QPixmap, QPainter, QPen, QColor, QPolygonF
from PySide6.QtWidgets import (QDialog, QLabel, QVBoxLayout, QHBoxLayout, QPushButton,
                               QTableWidget, QTableWidgetItem, QHeaderView)


class ConsumerView(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("rosFilmDdsConsumer")
        self.setWindowTitle(self.tr("Геометрия детали · ROS 2 / DDS"))
        self.resize(1340, 930)
        layout = QVBoxLayout(self)
        self.disclosure = QLabel(self.tr("Учебные фотографии · измерения в пикселях исходного изображения"), self)
        self.disclosure.setWordWrap(True)
        self.photo = QLabel(self)
        self.photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.photo.setMinimumSize(300, 220)
        self.result = QLabel(self)
        font = self.result.font()
        font.setPointSize(24)
        font.setBold(True)
        self.result.setFont(font)
        self.result.setWordWrap(True)
        self.measurements = QTableWidget(0, 5, self)
        self.measurements.setHorizontalHeaderLabels([
            self.tr("Пластина"), self.tr("Центр, px"), self.tr("Площадь, px²"),
            self.tr("Угол, °"), self.tr("Длина × ширина, px")])
        self.measurements.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.measurements.verticalHeader().hide()
        self.measurements.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.measurements.setMaximumHeight(125)
        self.measurements.hide()
        self.detail = QLabel(self)
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for widget in (self.disclosure, self.photo, self.result, self.measurements, self.detail):
            layout.addWidget(widget, 1 if widget is self.photo else 0)
        self.controls = QHBoxLayout()
        self.start_code = QPushButton(self.tr("Запустить отдельный ROS-узел"), self)
        self.stop_code = QPushButton(self.tr("Остановить обработку в узле"), self)
        self.start_code.setObjectName("RosFilmStartExternalCode")
        self.stop_code.setObjectName("RosFilmStopExternalCode")
        for button in (self.start_code, self.stop_code):
            self.controls.addWidget(button)
            button.hide()
        layout.addLayout(self.controls)
        self.receipt = None

    def show_source(self, path, geometries=()):
        photo = QPixmap(str(path))
        if photo.isNull():
            raise ValueError("Consumer source image is unavailable")
        if geometries:
            painter = QPainter(photo)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                for index, geometry in enumerate(geometries, 1):
                    painter.setPen(QPen(QColor("#38f2a1"), 4))
                    painter.drawPolygon(QPolygonF([QPointF(*p) for p in geometry["boundary_px"]]))
                    center = QPointF(*geometry["center_px"])
                    painter.setPen(QPen(QColor("#ffd166"), 3))
                    painter.drawPolygon(QPolygonF([QPointF(*p) for p in geometry["rotated_rectangle_px"]]))
                    angle = math.radians(geometry["orientation_deg"])
                    half = geometry["length_px"] * .35
                    axis = QPointF(math.cos(angle)*half, math.sin(angle)*half)
                    painter.drawLine(center-axis, center+axis)
                    painter.drawEllipse(center, 8, 8)
                    font = painter.font()
                    font.setPixelSize(30)
                    font.setBold(True)
                    painter.setFont(font)
                    painter.setPen(QColor("#ffffff"))
                    painter.fillRect(int(center.x())+14, int(center.y())-40, 55, 40, QColor("#172334"))
                    painter.drawText(center+QPointF(20,-10), str(index))
            finally:
                painter.end()
        self.photo.setPixmap(photo.scaled(1220, 565, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))

    def opening(self, path):
        self.show_source(path)
        self.result.setText(self.tr("Границы, центр и ориентация пластины"))
        self.detail.setText(self.tr("Настройка: кадр → CV-схема в Screph → код\n"
                                    "Исполнение: ROS Image → отдельный узел → геометрия детали"))

    def prepare_external(self):
        self.start_code.show()
        self.stop_code.show()
        self.stop_code.setEnabled(False)
        self.result.setText(self.tr("Код подготовлен для отдельной ROS-программы"))
        self.detail.setText(self.tr("Учебный пульт запуска созданного ROS-пакета.\n"
                                    "Узел получает ROS Image и вызывает код из сохранённого проекта."))

    def received_external(self, receipt, path):
        geometries = receipt.get("geometries", [])
        if (receipt.get("transport") != "DDS" or receipt.get("status") != "ok" or not geometries
                or not receipt.get("executor_pid") or not receipt.get("consumer_pid")
                or receipt["executor_pid"] == receipt["consumer_pid"]
                or not receipt.get("entrypoint") or not receipt.get("export_manifest_sha256")
                or any(g.get("units") != "px" or g.get("coordinate_space") != "source_image"
                       for g in geometries)):
            raise ValueError("Geometry view requires independently verified DDS code execution")
        self.receipt = receipt
        self.show_source(path, geometries)
        self.measurements.setRowCount(len(geometries))
        for row, geometry in enumerate(geometries):
            x, y = geometry["center_px"]
            values = (str(row+1), f"{x:.1f}; {y:.1f}", f"{geometry['area_px2']:.1f}",
                      f"{geometry['orientation_deg']:.1f}", f"{geometry['length_px']:.1f} × {geometry['width_px']:.1f}")
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.measurements.setItem(row, col, item)
        self.measurements.show()
        self.result.setText(self.tr("Контуры приняты через DDS · геометрия измерена"))
        self.detail.setText(self.tr("Зелёный — контур · жёлтый — охватывающий прямоугольник и длинная ось.\n"
            "Угол в изображении, по часовой стрелке, с периодом 180°. Для координат робота нужна калибровка.\n"
            "Код: {0} · Процесс ROS: {1} · Получатель: {2}").format(
                receipt["entrypoint"], receipt["executor_pid"], receipt["consumer_pid"]))

    def waiting(self, path):
        self.receipt = None
        self.show_source(path)
        self.measurements.hide()
        self.result.setText(self.tr("Ожидаем новое сообщение DDS…"))
        self.detail.clear()

    def stopped(self):
        self.result.setText(self.tr("Обработка остановлена · источник продолжает публикацию"))
        self.detail.setText(self.tr("Последняя подтверждённая геометрия сохранена в отчёте.\n"
                                    "Новые кадры не обрабатываются и новые результаты не публикуются."))
