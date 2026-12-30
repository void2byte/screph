"""Plot and export controls for a raw-source line profile."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QComboBox,
    QGridLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.line_profile import LineProfile
from screen_selector.selector.domain.measurement import LineMeasurement
from ui_common.assets import load_icon

from .layer_labels import sampled_layer_text, sampled_layer_tooltip


class LineProfileWidget(QWidget):
    MINIMUM_WORKING_HEIGHT = 280

    profile_mode_toggled = Signal(bool)
    copy_requested = Signal()
    export_path_selected = Signal(str)
    measurement_selected = Signal(str)
    delete_requested = Signal()
    undo_requested = Signal()
    redo_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorLineProfile")
        self.setMinimumSize(0, self.MINIMUM_WORKING_HEIGHT)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.MinimumExpanding,
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        controls = QGridLayout()
        self.title_label = QLabel(self)
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.profile_button = QToolButton(self)
        self.profile_button.setCheckable(True)
        self.measurement_combo = QComboBox(self)
        self.measurement_combo.setMinimumWidth(0)
        self.measurement_combo.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        self.delete_button = QToolButton(self)
        self.undo_button = QToolButton(self)
        self.redo_button = QToolButton(self)
        self.copy_button = QPushButton(self)
        self.export_button = QPushButton(self)
        for button, icon_name in (
            (self.profile_button, "action_draw_line.svg"),
            (self.delete_button, "delete_entry.svg"),
            (self.undo_button, "action_undo.svg"),
            (self.redo_button, "action_redo.svg"),
            (self.copy_button, "action_copy.svg"),
            (self.export_button, "action_export.svg"),
        ):
            button.setIcon(load_icon(icon_name))
            button.setIconSize(QSize(16, 16))
            button.setFixedSize(28, 24)
            if isinstance(button, QToolButton):
                button.setAutoRaise(True)
        self.status_label = QLabel(self)
        self.status_label.setMinimumWidth(0)
        self.status_label.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        controls.addWidget(self.title_label, 0, 0, 1, 2)
        controls.addWidget(self.status_label, 0, 2, 1, 5)
        controls.addWidget(self.profile_button, 1, 0)
        controls.addWidget(self.measurement_combo, 1, 1)
        controls.addWidget(self.delete_button, 1, 2)
        controls.addWidget(self.undo_button, 1, 3)
        controls.addWidget(self.redo_button, 1, 4)
        controls.addWidget(self.copy_button, 1, 5)
        controls.addWidget(self.export_button, 1, 6)
        controls.setColumnStretch(1, 1)
        root.addLayout(controls)

        self.plot = None
        self.profile_button.toggled.connect(self.profile_mode_toggled.emit)
        self.measurement_combo.currentIndexChanged.connect(
            self._emit_measurement_selection
        )
        self.delete_button.clicked.connect(self.delete_requested.emit)
        self.undo_button.clicked.connect(self.undo_requested.emit)
        self.redo_button.clicked.connect(self.redo_requested.emit)
        self.copy_button.clicked.connect(self.copy_requested.emit)
        self.export_button.clicked.connect(self._choose_export_path)
        self._measurements: tuple[LineMeasurement, ...] = ()
        self._selected_measurement_id = ""
        self._profile: LineProfile | None = None
        self.retranslate_ui()
        self.set_undo_state(False, False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.plot is not None:
            return
        import pyqtgraph as pg

        self.plot = pg.PlotWidget(self)
        self.plot.setBackground(None)
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setYRange(0, 255, padding=0.02)
        self.plot.addLegend(offset=(8, 8))
        self.red_curve = self.plot.plot(
            pen=pg.mkPen("#e53935", width=2),
            name="R",
        )
        self.green_curve = self.plot.plot(
            pen=pg.mkPen("#43a047", width=2),
            name="G",
        )
        self.blue_curve = self.plot.plot(
            pen=pg.mkPen("#1e88e5", width=2),
            name="B",
        )
        self.luma_curve = self.plot.plot(
            pen=pg.mkPen(
                "#eeeeee",
                width=2,
                style=Qt.PenStyle.DashLine,
            ),
            name="Y",
        )
        self.layout().addWidget(self.plot, 1)
        self._translate_axes()
        self._update_curves()

    def _translate_axes(self) -> None:
        self.plot.setLabel("bottom", self.tr("Расстояние"), units="px")
        self.plot.setLabel("left", self.tr("Значение"))

    def retranslate_ui(self) -> None:
        self.title_label.setText(self.tr("Профиль линии"))
        self.measurement_combo.setPlaceholderText(self.tr("Нет измерений"))
        self.measurement_combo.setToolTip(self.tr("Измерение, профиль которого показан"))
        self.measurement_combo.setAccessibleName(self.tr("Измерение"))
        self.profile_button.setText("")
        self.profile_button.setToolTip(
            self.tr("Перетащите линию по изображению на холсте")
        )
        self.profile_button.setAccessibleName(self.tr("Провести линию измерения"))
        self.delete_button.setText("")
        self.delete_button.setToolTip(
            self.tr("Удалить выбранное измерение")
        )
        self.delete_button.setAccessibleName(self.tr("Удалить измерение"))
        self.undo_button.setText("")
        self.undo_button.setToolTip(
            self.tr("Отменить изменение измерений")
        )
        self.undo_button.setAccessibleName(self.tr("Отменить изменение"))
        self.redo_button.setText("")
        self.redo_button.setToolTip(
            self.tr("Повторить изменение измерений")
        )
        self.redo_button.setAccessibleName(self.tr("Повторить изменение"))
        self.copy_button.setText("")
        self.copy_button.setToolTip(self.tr("Копировать профиль как TSV"))
        self.copy_button.setAccessibleName(self.tr("Копировать профиль как TSV"))
        self.export_button.setText("")
        self.export_button.setToolTip(self.tr("Экспортировать профиль в CSV"))
        self.export_button.setAccessibleName(
            self.tr("Экспортировать профиль в CSV")
        )
        if self.plot is not None:
            self._translate_axes()
        self.set_measurements(
            self._measurements,
            self._selected_measurement_id,
        )
        self.set_profile(self._profile)

    def set_profile(self, profile: LineProfile | None) -> None:
        self._profile = profile
        available = profile is not None and profile.available
        self.copy_button.setEnabled(available)
        self.export_button.setEnabled(available)
        if self.plot is not None:
            self._update_curves()
        if not available:
            self.status_label.setText(self.tr("Профиль не выбран"))
            self.status_label.setToolTip(
                self.tr("Проведите линию по изображению на холсте")
            )
            return
        self.status_label.setText(
            self.tr("Отсчётов: %n", "", int(profile.sample_count))
            + f" · {sampled_layer_text(profile.sampled_layer)}"
        )
        self.status_label.setToolTip(sampled_layer_tooltip(profile.sampled_layer))

    def _update_curves(self) -> None:
        profile = self._profile
        if profile is None or not profile.available:
            for curve in (self.red_curve, self.green_curve, self.blue_curve, self.luma_curve):
                curve.setData([], [])
            return
        distance = profile.distance
        self.red_curve.setData(distance, profile.red, name="R")
        self.green_curve.setData(distance, profile.green, name="G")
        self.blue_curve.setData(distance, profile.blue, name="B")
        self.luma_curve.setData(distance, profile.luminance, name="Y")

    def set_profile_mode(self, enabled: bool) -> None:
        if self.profile_button.isChecked() == bool(enabled):
            return
        self.profile_button.blockSignals(True)
        self.profile_button.setChecked(bool(enabled))
        self.profile_button.blockSignals(False)

    def set_source_available(self, available: bool) -> None:
        self.profile_button.setEnabled(bool(available))
        if not available:
            self.set_profile_mode(False)

    def set_measurements(
        self,
        measurements: tuple[LineMeasurement, ...],
        selected_id: str,
    ) -> None:
        self._measurements = tuple(measurements)
        self._selected_measurement_id = str(selected_id or "")
        self.measurement_combo.blockSignals(True)
        self.measurement_combo.clear()
        for measurement in self._measurements:
            self.measurement_combo.addItem(
                self.tr("Линия {number}").format(
                    number=measurement.ordinal
                ),
                measurement.measurement_id,
            )
        selected_index = self.measurement_combo.findData(
            self._selected_measurement_id
        )
        self.measurement_combo.setCurrentIndex(selected_index)
        self.measurement_combo.blockSignals(False)
        self.delete_button.setEnabled(selected_index >= 0)

    def set_undo_state(self, can_undo: bool, can_redo: bool) -> None:
        self.undo_button.setEnabled(bool(can_undo))
        self.redo_button.setEnabled(bool(can_redo))

    def _emit_measurement_selection(self) -> None:
        measurement_id = self.measurement_combo.currentData()
        if measurement_id:
            self.measurement_selected.emit(str(measurement_id))

    def _choose_export_path(self) -> None:
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Экспорт профиля линии"),
            "line_profile.csv",
            self.tr("CSV-файлы (*.csv)"),
        )
        if path:
            self.export_path_selected.emit(path)
