"""Bounded, read-only presentation of measurements published by Contours."""
from collections.abc import Mapping
from copy import deepcopy
import math

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QSize
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLabel, QTableWidget, QTableWidgetItem,
    QToolButton, QVBoxLayout, QWidget,
)

FORMAT = "screph.cv.contour-measurements.v1"


def contour_measurements(value):
    """Recognize declared stage-pixel measurements; never infer them from pixels."""
    if not isinstance(value, Mapping) or value.get("format") != FORMAT:
        return None
    rows = value.get("rows")
    if (value.get("coordinate_space") != "stage_px" or not isinstance(rows, (list, tuple))
            or len(rows) > 200 or type(value.get("truncated")) is not bool
            or any(type(value.get(key)) is not int or value[key] < 0
                   for key in ("total_count", "shown_count", "invalid_count"))
            or value["shown_count"] != len(rows) or value["total_count"] < len(rows)
            or value["invalid_count"] > value["total_count"]):
        return None
    ids = set()
    for row in rows:
        if (not isinstance(row, Mapping) or type(row.get("id")) is not int
                or not 1 <= row["id"] <= value["total_count"] or row["id"] in ids):
            return None
        ids.add(row["id"])
        for key in ("area_px2", "perimeter_px", "circularity"):
            if key not in row:
                return None
            number = row.get(key)
            if key == "circularity" and number is None:
                continue
            if type(number) not in (int, float) or not math.isfinite(number) or number < 0:
                return None
    return deepcopy(dict(value))


def contour_summary(value):
    text = QCoreApplication.translate("ContourMeasurementsWidget", "Контуров: {count}").format(count=value["total_count"])
    circles = [row["circularity"] for row in value["rows"] if row["circularity"] is not None]
    if circles:
        text += " · " + QCoreApplication.translate("ContourMeasurementsWidget", "Круглость: {low:.3f}–{high:.3f}").format(low=min(circles), high=max(circles))
    if value["truncated"]:
        text += " · " + QCoreApplication.translate("ContourMeasurementsWidget", "Показано: {count}").format(count=value["shown_count"])
    if value["invalid_count"]:
        text += " · " + QCoreApplication.translate("ContourMeasurementsWidget", "Некорректная геометрия: {count}").format(count=value["invalid_count"])
    return text


class _MeasurementTable(QTableWidget):
    def sizeHint(self):
        height = self.horizontalHeader().sizeHint().height()
        height += self.verticalHeader().defaultSectionSize() * min(8, max(1, self.rowCount()))
        return QSize(super().sizeHint().width(), height + 2 * self.frameWidth())


class ContourMeasurementsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("CVContourMeasurements")
        self.measurements = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.summary = QLabel(self)
        self.summary.setObjectName("CVContourSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.toggle = QToolButton(self)
        self.toggle.setObjectName("CVContourMeasurementsToggle")
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        layout.addWidget(self.toggle)
        self.table = _MeasurementTable(0, 4, self)
        self.table.setObjectName("CVContourMeasurementsTable")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table)
        self.toggle.toggled.connect(self._toggle)
        self.retranslate_ui()
        self.set_measurements(None)

    def set_measurements(self, value):
        self.measurements = contour_measurements(value)
        self.table.setRowCount(0)
        if self.measurements is not None:
            rows = self.measurements["rows"]
            self.table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                for column, key in enumerate(("id", "area_px2", "perimeter_px", "circularity")):
                    number = row[key]
                    text = (str(number) if column == 0 else self.tr("—") if number is None
                            else f"{number:.3f}" if key == "circularity" else f"{number:.2f}")
                    item = QTableWidgetItem(text)
                    item.setData(Qt.ItemDataRole.UserRole, number)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    if number is None:
                        item.setToolTip(self.tr("Круглость не определена при нулевом периметре."))
                    self.table.setItem(index, column, item)
        self.summary.setText((contour_summary(self.measurements) + "\n" +
            self.tr("Измерения в исходных пикселях шага.")) if self.measurements is not None else "")
        self.setVisible(self.measurements is not None)
        self._toggle(self.toggle.isChecked())
        self._size_table()

    def _size_table(self):
        row_height = self.fontMetrics().lineSpacing() + 8
        self.table.verticalHeader().setDefaultSectionSize(row_height)
        height = self.table.horizontalHeader().sizeHint().height() + row_height * min(8, max(1, self.table.rowCount()))
        self.table.setMinimumHeight(self.table.horizontalHeader().sizeHint().height()
                                    + row_height * min(6, max(1, self.table.rowCount())) + 4)
        self.table.setMaximumHeight(height + self.table.horizontalScrollBar().sizeHint().height() + 4)
        self.table.updateGeometry()

    def _toggle(self, checked):
        self.table.setVisible(bool(checked and self.measurements is not None))
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)

    def retranslate_ui(self):
        self.toggle.setText(self.tr("Измерения контуров"))
        self.toggle.setAccessibleName(self.tr("Показать или скрыть измерения контуров"))
        self.table.setAccessibleName(self.tr("Измерения контуров последнего запуска"))
        self.table.setToolTip(self.tr("Номера совпадают с изображением. Площадь и периметр измерены в пикселях шага; круглость = 4π × площадь / периметр²."))
        self.table.setHorizontalHeaderLabels([self.tr("№"), self.tr("Площадь, px²"),
                                             self.tr("Периметр, px"), self.tr("Круглость")])
        if self.measurements is not None:
            self.set_measurements(self.measurements)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
