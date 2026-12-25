"""Read-only linked residual report; observed error and coverage stay distinct."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QHeaderView, QHBoxLayout, QLabel, QSizePolicy,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)


def _number(value):
    return "—" if value is None else f"{value:.3f}"


class _ErrorPlot(QWidget):
    view_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.selected = ""
        self.setMinimumHeight(110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setObjectName("calibrationErrorPlot")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            palette = self.palette()
            painter.fillRect(self.rect(), palette.base())
            painter.setPen(palette.text().color())
            if not self.rows:
                return
            maximum = max(.001, max(row["rms_px"] for row in self.rows))
            painter.drawText(4, 14, self.tr("RMS, px · {maximum}").format(maximum=_number(maximum)))
            width = max(1, self.width() - 12) / len(self.rows)
            bottom = self.height() - 18
            for index, row in enumerate(self.rows):
                height = max(1, round((bottom - 20) * row["rms_px"] / maximum))
                color = palette.highlight().color() if row["held_out"] else palette.text().color()
                painter.fillRect(round(6 + index * width), bottom - height, max(1, round(width - 2)), height, color)
                if row["uid"] == self.selected:
                    painter.setPen(QPen(palette.highlight().color(), 2))
                    painter.drawRect(round(6 + index * width), 19, max(1, round(width - 2)), bottom - 19)
            painter.setPen(palette.text().color())
            painter.drawText(4, self.height() - 3, self.tr("Кадры: {count}; цвет выделения — отложенные").format(count=len(self.rows)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rows:
            index = int((event.position().x() - 6) / max(1, self.width() - 12) * len(self.rows))
            if 0 <= index < len(self.rows):
                self.view_selected.emit(self.rows[index]["uid"])
                event.accept()
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self.rows and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
            index = next((i for i, row in enumerate(self.rows) if row["uid"] == self.selected), 0)
            if event.key() == Qt.Key.Key_Home:
                index = 0
            elif event.key() == Qt.Key.Key_End:
                index = len(self.rows) - 1
            else:
                index = max(0, min(len(self.rows) - 1, index + (1 if event.key() == Qt.Key.Key_Right else -1)))
            self.view_selected.emit(self.rows[index]["uid"])
            event.accept()
            return
        super().keyPressEvent(event)


class CalibrationDiagnosticsWidget(QWidget):
    view_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("calibrationDiagnostics")
        self.report = None
        self._detailed = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel(self)
        self.summary.setObjectName("calibrationDiagnosticsSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.plot = _ErrorPlot(self)
        self.plot.view_selected.connect(self._plot_selected)
        layout.addWidget(self.plot)
        self.table = QTableWidget(0, 7, self)
        self.table.setObjectName("calibrationDiagnosticViews")
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 7):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.currentCellChanged.connect(self._table_selected)
        layout.addWidget(self.table)
        choices = QHBoxLayout()
        self.partition = QComboBox(self)
        self.partition.setObjectName("calibrationDiagnosticPartition")
        self.partition.addItem("", "training")
        self.partition.addItem("", "held_out")
        self.partition.currentIndexChanged.connect(self._refresh_grids)
        choices.addWidget(self.partition)
        choices.addStretch()
        layout.addLayout(choices)
        self.maps = QTabWidget(self)
        self.maps.setObjectName("calibrationDiagnosticMaps")
        self.error_map = self._make_map("calibrationObservedErrorMap")
        self.coverage_map = self._make_map("calibrationCoverageMap")
        self.sensitivity_map = self._make_map("calibrationSensitivityMap")
        self.uncertainty_map = self._make_map("calibrationConditionalUncertaintyMap")
        for grid in (self.error_map, self.coverage_map, self.sensitivity_map, self.uncertainty_map):
            self.maps.addTab(grid, "")
        layout.addWidget(self.maps)
        self.guidance = QLabel(self)
        self.guidance.setObjectName("calibrationDiagnosticNextRegion")
        self.guidance.setTextFormat(Qt.TextFormat.PlainText)
        self.guidance.setWordWrap(True)
        layout.addWidget(self.guidance)
        self.retranslate_ui()
        self.set_report(None)

    def set_detailed(self, detailed: bool):
        self._detailed = detailed
        self.table.setVisible(self.report is not None and detailed)
        for index in (2, 3):
            self.maps.setTabVisible(index, detailed)

    def _make_map(self, name):
        grid = QTableWidget(6, 8, self)
        grid.setObjectName(name)
        grid.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        grid.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        grid.setHorizontalHeaderLabels([str(i + 1) for i in range(8)])
        grid.setVerticalHeaderLabels([str(i + 1) for i in range(6)])
        return grid

    def set_report(self, report: dict | None):
        if report is not None and report.get("schema") != "screph.calibration-diagnostics.v1":
            raise ValueError("Unsupported calibration diagnostics schema")
        self.report = report
        self.plot.rows = report["views"] if report else []
        self.plot.selected = ""
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(self.plot.rows))
            for index, row in enumerate(self.plot.rows):
                values = [row["uid"], self.tr("Отложен") if row["held_out"] else self.tr("Расчёт"), str(row["points"]),
                          *[_number(row[field]) for field in ("rms_px", "median_px", "p95_px", "max_px")]]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setData(Qt.ItemDataRole.UserRole, row["uid"])
                    self.table.setItem(index, column, item)
        for widget in (self.plot, self.table, self.partition, self.maps, self.guidance):
            widget.setVisible(report is not None)
        self.set_detailed(self._detailed)
        self._refresh_summary()
        self._refresh_grids()
        self.plot.update()

    def selected_view(self):
        row = self.table.currentRow()
        return self.plot.rows[row] if 0 <= row < len(self.plot.rows) else None

    def select_view(self, uid: str):
        for index, row in enumerate(self.plot.rows):
            if row["uid"] == uid:
                with QSignalBlocker(self.table):
                    self.table.selectRow(index)
                    self.table.setCurrentCell(index, 0)
                self.plot.selected = uid
                self.plot.update()
                return
        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
        self.plot.selected = ""
        self.plot.update()

    def _plot_selected(self, uid):
        self.select_view(uid)
        self.view_selected.emit(uid)

    def _table_selected(self, row, *_):
        if 0 <= row < len(self.plot.rows):
            uid = self.plot.rows[row]["uid"]
            self.plot.selected = uid
            self.plot.update()
            self.view_selected.emit(uid)

    def _refresh_summary(self):
        if self.report is None:
            self.summary.setText(self.tr("Пространственная диагностика доступна после расчёта или проверки новыми кадрами."))
            return
        text = []
        for label, key in ((self.tr("Расчёт"), "training"), (self.tr("Отложенные"), "held_out")):
            row = self.report[key]
            if row["points"]:
                text.append(self.tr("{label}: RMS {rms}; median {median}; p95 {p95}; max {maximum} px ({points} точек).").format(
                    label=label, rms=_number(row["rms_px"]), median=_number(row["median_px"]),
                    p95=_number(row["p95_px"]), maximum=_number(row["max_px"]), points=row["points"]))
        text.append(self.tr("Ошибки относятся к точкам мишени. Покрытие, наблюдаемая ошибка и чувствительность — разные величины."))
        self.summary.setText("\n".join(text))
        region = self.report["next_region"]
        guidance = self.tr("Подсказка следующей области недоступна без расчётных кадров.")
        if region["status"] == "heuristic":
            guidance = self.tr("Следующий кадр: область {column}×{row}, разные наклоны и расстояния. Здесь {count} расчётных кадров. Это эвристика покрытия и ошибок, а не оптимизация неопределённости.").format(
                column=region["column"] + 1, row=region["row"] + 1, count=region["view_count"])
            if region.get("conditional_standard_error_px_equivalent") is not None:
                guidance = self.tr("Следующая область: {column}×{row}, разные наклоны и расстояния. Условная стандартная ошибка {error} экв. px; расчётных кадров: {count}. Это рекомендация области, а не расчёт достижимой позы оборудования.").format(
                    column=region["column"] + 1, row=region["row"] + 1, count=region["view_count"],
                    error=_number(region["conditional_standard_error_px_equivalent"]))
        uncertainty = self.report.get("conditional_uncertainty", {})
        if uncertainty.get("status") == "ok":
            guidance += "\n" + self.tr("Условная ошибка предполагает независимый шум точек, точную мишень и верную модель. Систематические ошибки не учтены.")
        elif uncertainty.get("reason") == "rank_deficient_or_ill_conditioned_intrinsics":
            guidance += "\n" + self.tr("Оценка неопределённости недоступна: геометрия недостаточно определяет параметры объектива.")
        sensitivity = self.report["repeatability"]
        if sensitivity["status"] == "not_requested":
            guidance += "\n" + self.tr("Чувствительность к составу набора ещё не рассчитана.")
        else:
            guidance += "\n" + self.tr("Чувствительность: {success}/{attempts} повторных расчётов. Это разброс того же набора, без доверительного интервала и оценки систематической ошибки.").format(
                success=sensitivity.get("successful_refits", 0), attempts=sensitivity.get("attempted_refits", 0))
        self.guidance.setText(guidance)

    def _refresh_grids(self, *_):
        if self.report is None:
            return
        grid = self.report[self.partition.currentData()]["grid"]
        cells = grid["cells"]
        self._fill_map(self.error_map, cells, "p95_px", self.tr("p95 ошибки, px"))
        self._fill_map(self.coverage_map, cells, "view_count", self.tr("Число кадров с точками в области"), integer=True)
        sensitivity = self.report["repeatability"].get("grid", [])
        self._fill_map(self.sensitivity_map, sensitivity, "rms_px_equivalent", self.tr("Разброс лучей при исключении групп кадров, эквивалент px"))
        self.maps.setTabEnabled(2, bool(sensitivity))
        uncertainty = self.report.get("conditional_uncertainty", {}).get("grid", [])
        self._fill_map(self.uncertainty_map, uncertainty, "rms_px_equivalent", self.tr("Условная стандартная ошибка направления луча, эквивалент px"))
        self.maps.setTabEnabled(3, bool(uncertainty))

    def _fill_map(self, widget, cells, field, title, integer=False):
        widget.clearContents()
        maximum = max((cell.get(field) or 0 for cell in cells), default=0)
        base, accent = self.palette().base().color(), self.palette().highlight().color()
        for cell in cells:
            value = cell.get(field)
            item = QTableWidgetItem(str(value) if integer and value is not None else _number(value))
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setToolTip(self.tr("{title}; область {column}×{row}. Точек: {points}; кадров: {views}.").format(
                title=title, column=cell["column"] + 1, row=cell["row"] + 1,
                points=cell.get("points", "—"), views=cell.get("view_count", "—")))
            item.setData(Qt.ItemDataRole.UserRole, value)
            if value is not None and maximum:
                strength = .6 * value / maximum
                color = QColor.fromRgbF(*[base.redF() * (1-strength) + accent.redF() * strength,
                    base.greenF() * (1-strength) + accent.greenF() * strength,
                    base.blueF() * (1-strength) + accent.blueF() * strength])
                item.setBackground(color)
            widget.setItem(cell["row"], cell["column"], item)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self):
        self.table.setHorizontalHeaderLabels([self.tr(text) for text in (QT_TRANSLATE_NOOP('CalibrationDiagnosticsWidget', 'Кадр'), QT_TRANSLATE_NOOP('CalibrationDiagnosticsWidget', 'Роль'), QT_TRANSLATE_NOOP('CalibrationDiagnosticsWidget', 'Точки'), "RMS px", "Median px", "p95 px", "Max px")])
        self.partition.setItemText(0, self.tr("Расчётные кадры"))
        self.partition.setItemText(1, self.tr("Отложенные кадры"))
        self.partition.setAccessibleName(self.tr("Набор для карты ошибок и покрытия"))
        self.plot.setAccessibleName(self.tr("График RMS по кадрам; выбор связан с таблицей"))
        for index, text in enumerate((QT_TRANSLATE_NOOP(
            "CalibrationDiagnosticsWidget",
            "Ошибка p95, px",
        ), QT_TRANSLATE_NOOP(
            "CalibrationDiagnosticsWidget",
            "Покрытие: число кадров",
        ), QT_TRANSLATE_NOOP(
            "CalibrationDiagnosticsWidget",
            "Чувствительность, экв. px",
        ), QT_TRANSLATE_NOOP(
            "CalibrationDiagnosticsWidget",
            "Условная ошибка, экв. px",
        ))):
            self.maps.setTabText(index, self.tr(text))
        if self.report is not None:
            for index, row in enumerate(self.plot.rows):
                self.table.item(index, 1).setText(self.tr("Отложен") if row["held_out"] else self.tr("Расчёт"))
        self._refresh_summary()
        self._refresh_grids()
        self.plot.update()
