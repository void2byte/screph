"""Read-only Evidence Console controls and reports (intentionally no viewport)."""

from __future__ import annotations

import json

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QLabel,
    QLayout,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from ui_common.assets import load_icon


COMPARE_EVIDENCE_CONTENT_MIN_HEIGHT = 320
COMPARE_EVIDENCE_TABS_MIN_HEIGHT = 230


class CompareEvidenceWidget(QWidget):
    presentation_selected = Signal(str)
    peer_selected = Signal(str)
    fit_all_requested = Signal()
    refresh_requested = Signal()
    comparison_amount_requested = Signal(float)
    component_selected = Signal(str)
    component_opacity_requested = Signal(float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorCompareEvidenceConsole")
        self.setMinimumSize(0, 0)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.content_scroll = QScrollArea(self)
        self.content_scroll.setObjectName("evidenceConsoleScroll")
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.content_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.content_scroll.setMinimumSize(0, 0)
        self.content_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        page_layout.addWidget(self.content_scroll)

        self.content_widget = QWidget(self.content_scroll)
        self.content_widget.setMinimumSize(
            0,
            COMPARE_EVIDENCE_CONTENT_MIN_HEIGHT,
        )
        self.content_widget.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.MinimumExpanding,
        )
        root = QVBoxLayout(self.content_widget)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        controls = QGridLayout()
        self.presentation_selector = QComboBox(self)
        self.peer_selector = QComboBox(self)
        for selector in (self.presentation_selector, self.peer_selector):
            selector.setMinimumWidth(0)
            selector.setSizePolicy(
                QSizePolicy.Policy.Ignored,
                QSizePolicy.Policy.Fixed,
            )
        self.presentation_selector.currentIndexChanged.connect(
            lambda index: self._emit_combo(self.presentation_selector, index, self.presentation_selected)
        )
        self.peer_selector.currentIndexChanged.connect(
            lambda index: self._emit_combo(self.peer_selector, index, self.peer_selected)
        )
        self.presentation_label = QLabel(self)
        self.peer_label = QLabel(self)
        self.fit_button = QPushButton(self)
        self.fit_button.setIcon(load_icon("workspace_fit.svg"))
        self.fit_button.setIconSize(QSize(16, 16))
        self.fit_button.setFixedSize(28, 24)
        self.fit_button.clicked.connect(self.fit_all_requested.emit)
        self.refresh_button = QPushButton(self)
        self.refresh_button.setIcon(load_icon("action_refresh.svg"))
        self.refresh_button.setIconSize(QSize(16, 16))
        self.refresh_button.setFixedSize(28, 24)
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.flicker_button = QPushButton(self)
        self.flicker_button.setIcon(load_icon("action_flicker.svg"))
        self.flicker_button.setIconSize(QSize(16, 16))
        self.flicker_button.setFixedSize(28, 24)
        self.flicker_button.setCheckable(True)
        self._flicker_phase = False
        self._flicker_timer = QTimer(self)
        self._flicker_timer.setInterval(400)
        self._flicker_timer.timeout.connect(self._advance_flicker)
        self.flicker_button.toggled.connect(self._set_flicker_enabled)
        controls.addWidget(self.presentation_label, 0, 0)
        controls.addWidget(self.presentation_selector, 0, 1)
        controls.addWidget(self.fit_button, 0, 2)
        controls.addWidget(self.refresh_button, 0, 3)
        controls.addWidget(self.flicker_button, 0, 4)
        controls.addWidget(self.peer_label, 1, 0)
        controls.addWidget(self.peer_selector, 1, 1, 1, 4)
        controls.setColumnStretch(1, 1)
        root.addLayout(controls)

        self.tabs = QTabWidget(self.content_widget)
        self.tabs.setMinimumSize(0, COMPARE_EVIDENCE_TABS_MIN_HEIGHT)
        self.tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        self.summary_view = self._read_only_view("evidenceSummary")
        self.diagnostics_view = self._read_only_view("evidenceDiagnostics")
        self.provenance_view = self._read_only_view("evidenceProvenance")
        self.tabs.addTab(self.summary_view, "")
        self.tabs.addTab(self.diagnostics_view, "")
        self.tabs.addTab(self.provenance_view, "")
        self.component_tab = QWidget(self.tabs)
        self.component_tab.setMinimumSize(0, 0)
        component_layout = QVBoxLayout(self.component_tab)
        component_controls = QGridLayout()
        self.component_filter_label = QLabel(self.component_tab)
        self.component_filter = QComboBox(self.component_tab)
        self.component_filter.setMinimumWidth(0)
        self.component_filter.addItem("", "all")
        self.component_filter.addItem("", "accepted")
        self.component_filter.addItem("", "rejected")
        self.component_filter.currentIndexChanged.connect(
            self._refresh_component_rows
        )
        self.component_opacity_label = QLabel(self.component_tab)
        self.component_opacity = QSlider(
            Qt.Orientation.Horizontal, self.component_tab
        )
        self.component_opacity.setRange(0, 100)
        self.component_opacity.setValue(44)
        self.component_opacity.valueChanged.connect(
            lambda value: self.component_opacity_requested.emit(value / 100.0)
        )
        component_controls.addWidget(self.component_filter_label, 0, 0)
        component_controls.addWidget(self.component_filter, 0, 1)
        component_controls.addWidget(self.component_opacity_label, 1, 0)
        component_controls.addWidget(self.component_opacity, 1, 1)
        component_controls.setColumnStretch(1, 1)
        component_layout.addLayout(component_controls)
        self.component_table = QTableWidget(0, 11, self.component_tab)
        self.component_table.setObjectName("componentEvidenceTable")
        self.component_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.component_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.component_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.component_table.setSortingEnabled(True)
        self.component_table.itemSelectionChanged.connect(
            self._component_table_selection_changed
        )
        component_layout.addWidget(self.component_table, 1)
        self._component_rows = []
        self._component_report = None
        self._component_presentation_id = ""
        self._component_selected_id = ""
        self._component_tab_index = self.tabs.addTab(
            self.component_tab, ""
        )
        self.tabs.setTabVisible(self._component_tab_index, False)
        root.addWidget(self.tabs, 1)
        self.content_scroll.setWidget(self.content_widget)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        current_filter = str(self.component_filter.currentData() or "all")
        self.presentation_label.setText(self.tr("A:"))
        self.peer_label.setText(self.tr("B:"))
        self.fit_button.setToolTip(
            self.tr("Вписать изображения во все представления")
        )
        self.fit_button.setAccessibleName(self.tr("Вписать все представления"))
        self.refresh_button.setToolTip(self.tr("Обновить данные сравнения"))
        self.refresh_button.setAccessibleName(self.tr("Обновить сравнение"))
        self.flicker_button.setToolTip(
            self.tr("Попеременно показывать сравниваемые представления")
        )
        self.flicker_button.setAccessibleName(self.tr("Мерцающее сравнение"))
        self.presentation_selector.setPlaceholderText(self.tr("Нет представлений"))
        self.peer_selector.setPlaceholderText(self.tr("Нет представлений"))
        empty_report = self.tr(
            "Данных пока нет. Выберите представления A и B и обновите сравнение."
        )
        for view in (self.summary_view, self.diagnostics_view, self.provenance_view):
            view.setPlaceholderText(empty_report)

        self.tabs.setTabText(
            self.tabs.indexOf(self.summary_view),
            self.tr("Сводка"),
        )
        self.tabs.setTabText(
            self.tabs.indexOf(self.diagnostics_view),
            self.tr("Диагностика"),
        )
        self.tabs.setTabText(
            self.tabs.indexOf(self.provenance_view),
            self.tr("Происхождение"),
        )
        self.tabs.setTabText(
            self.tabs.indexOf(self.component_tab),
            self.tr("Компоненты"),
        )
        self.component_filter_label.setText(self.tr("Показывать:"))
        self.component_opacity_label.setText(self.tr("Прозрачность маски:"))

        self.component_filter.blockSignals(True)
        for data, text in (
            ("all", self.tr("Все")),
            ("accepted", self.tr("Принятые")),
            ("rejected", self.tr("Отклонённые")),
        ):
            index = self.component_filter.findData(data)
            if index >= 0:
                self.component_filter.setItemText(index, text)
        current_index = self.component_filter.findData(current_filter)
        self.component_filter.setCurrentIndex(current_index)
        self.component_filter.blockSignals(False)

        self.component_table.setHorizontalHeaderLabels(
            (
                self.tr("Состояние"),
                self.tr("Компонент"),
                self.tr("Площадь"),
                self.tr("Рамка"),
                self.tr("Центр"),
                self.tr("Ориентация"),
                self.tr("Эксцентриситет"),
                self.tr("Заполненность"),
                self.tr("Средняя яркость"),
                self.tr("У края"),
                self.tr("Причина отклонения"),
            )
        )
        self._refresh_component_rows()

    def set_presentations(self, choices, selected_id="", peer_id="") -> None:
        for combo, current in ((self.presentation_selector, selected_id), (self.peer_selector, peer_id)):
            combo.blockSignals(True)
            combo.clear()
            for presentation_id, label in choices:
                combo.addItem(str(label), str(presentation_id))
            index = combo.findData(current)
            combo.setCurrentIndex(index if index >= 0 else (0 if combo.count() else -1))
            combo.blockSignals(False)

    def set_report(self, report) -> None:
        payload = report.to_dict() if hasattr(report, "to_dict") else dict(report or {})
        self._set_component_report(report, payload)
        summary = {
            "summary": payload.get("summary", {}),
            "samples": payload.get("samples", {}),
            "clipped": payload.get("clipped", {}),
            "histograms": payload.get("histograms", {}),
        }
        self.summary_view.setPlainText(self._json(summary))
        self.diagnostics_view.setPlainText(self._json(payload.get("diagnostics", [])))
        self.provenance_view.setPlainText(self._json(payload.get("provenance", {})))

    def set_pair_reports(self, first, second=None) -> None:
        if second is None:
            self.set_report(first)
            return
        a = first.to_dict() if hasattr(first, "to_dict") else dict(first or {})
        b = second.to_dict() if hasattr(second, "to_dict") else dict(second or {})
        component_report = (
            first
            if a.get("plugin_id") == "industrial.components"
            else second
            if b.get("plugin_id") == "industrial.components"
            else None
        )
        component_payload = (
            component_report.to_dict()
            if hasattr(component_report, "to_dict")
            else dict(component_report or {})
        )
        self._set_component_report(component_report, component_payload)
        self.summary_view.setPlainText(self._json({
            "A": {key: a.get(key, {}) for key in ("summary", "samples", "clipped", "histograms")},
            "B": {key: b.get(key, {}) for key in ("summary", "samples", "clipped", "histograms")},
        }))
        self.diagnostics_view.setPlainText(self._json({"A": a.get("diagnostics", []), "B": b.get("diagnostics", [])}))
        self.provenance_view.setPlainText(self._json({"A": a.get("provenance", {}), "B": b.get("provenance", {})}))

    def selected_presentation_id(self) -> str:
        return str(self.presentation_selector.currentData() or "")

    def component_report(self):
        return self._component_report

    def component_presentation_id(self) -> str:
        return self._component_presentation_id

    def selected_component_evidence_id(self) -> str:
        return self._component_selected_id

    def _table_component_evidence_id(self) -> str:
        items = self.component_table.selectedItems()
        if not items:
            return ""
        row = items[0].row()
        item = self.component_table.item(row, 0)
        return (
            str(item.data(Qt.ItemDataRole.UserRole) or "")
            if item
            else ""
        )

    def select_component(self, evidence_id: str) -> bool:
        wanted = str(evidence_id or "").strip()
        if not wanted:
            return False
        row = self._component_row_for_id(wanted)
        if row < 0:
            all_index = self.component_filter.findData("all")
            if all_index >= 0:
                self.component_filter.setCurrentIndex(all_index)
            row = self._component_row_for_id(wanted)
        if row < 0:
            return False
        self._component_selected_id = wanted
        self.component_table.selectRow(row)
        self.component_table.scrollToItem(self.component_table.item(row, 0))
        return True

    def _set_flicker_enabled(self, enabled: bool) -> None:
        self._flicker_phase = False
        if enabled:
            self._flicker_timer.start()
            self._advance_flicker()
        else:
            self._flicker_timer.stop()
            self.comparison_amount_requested.emit(0.0)

    def _advance_flicker(self) -> None:
        self._flicker_phase = not self._flicker_phase
        self.comparison_amount_requested.emit(1.0 if self._flicker_phase else 0.0)

    def _set_component_report(self, report, payload) -> None:
        is_component = payload.get("plugin_id") == "industrial.components"
        self._component_report = report if is_component else None
        self._component_presentation_id = (
            str(payload.get("presentation_id") or "") if is_component else ""
        )
        if not is_component:
            self._component_selected_id = ""
        self._component_rows = list(
            dict(payload.get("summary", {}) or {}).get("component_rows", ())
            if is_component
            else ()
        )
        self.tabs.setTabVisible(self._component_tab_index, is_component)
        self._refresh_component_rows()
        intensity_available = bool(
            dict(payload.get("summary", {}) or {}).get("intensity_available")
        )
        self.component_table.setColumnHidden(8, not intensity_available)

    def _refresh_component_rows(self, *_args) -> None:
        state = str(self.component_filter.currentData() or "all")
        selected = self._component_selected_id
        rows = [
            dict(item) for item in self._component_rows
            if state == "all"
            or bool(item.get("accepted")) == (state == "accepted")
        ]
        self.component_table.blockSignals(True)
        self.component_table.setSortingEnabled(False)
        self.component_table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = (
                (
                    self.tr("Принят")
                    if row.get("accepted")
                    else self.tr("Отклонён")
                ),
                " / ".join(
                    item for item in (
                        str(row.get("evidence_id") or ""),
                        str(row.get("component_id") or ""),
                    ) if item
                ),
                row.get("area_px2"),
                _format_bbox(row.get("bbox")),
                _format_point(row.get("centroid")),
                row.get("orientation_deg"),
                row.get("eccentricity"),
                row.get("solidity"),
                row.get("mean_intensity"),
                (
                    self.tr("Да")
                    if row.get("touches_border")
                    else self.tr("Нет")
                ),
                str(row.get("reject_reason") or ""),
            )
            for column, value in enumerate(values):
                if column in {2, 5, 6, 7, 8} and isinstance(value, (int, float)):
                    item = _NumericTableWidgetItem(
                        str(value) if column == 2 else _format_number(value),
                        float(value),
                    )
                else:
                    item = QTableWidgetItem(
                        str(value if value is not None else "")
                    )
                item.setData(
                    Qt.ItemDataRole.UserRole,
                    str(row.get("evidence_id") or ""),
                )
                self.component_table.setItem(row_index, column, item)
        self.component_table.setSortingEnabled(True)
        if selected:
            row = self._component_row_for_id(selected)
            if row >= 0:
                self.component_table.selectRow(row)
        self.component_table.blockSignals(False)

    def _component_row_for_id(self, evidence_id: str) -> int:
        for row in range(self.component_table.rowCount()):
            item = self.component_table.item(row, 0)
            if item and str(item.data(Qt.ItemDataRole.UserRole) or "") == evidence_id:
                return row
        return -1

    def _component_table_selection_changed(self) -> None:
        evidence_id = self._table_component_evidence_id()
        if evidence_id:
            self._component_selected_id = evidence_id
            self.component_selected.emit(evidence_id)

    @staticmethod
    def _read_only_view(name):
        view = QPlainTextEdit()
        view.setObjectName(name)
        view.setReadOnly(True)
        return view

    @staticmethod
    def _json(payload):
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str)

    @staticmethod
    def _emit_combo(combo, index, signal):
        value = combo.itemData(index)
        if value:
            signal.emit(str(value))


def _format_number(value):
    return "" if value is None else f"{float(value):.4f}"


class _NumericTableWidgetItem(QTableWidgetItem):
    """Keep compact display text while sorting by the underlying number."""

    def __init__(self, text: str, value: float) -> None:
        super().__init__(text)
        self._numeric_value = float(value)

    def __lt__(self, other) -> bool:
        if isinstance(other, _NumericTableWidgetItem):
            return self._numeric_value < other._numeric_value
        return super().__lt__(other)


def _format_bbox(value):
    data = dict(value or {})
    return "{x},{y} {width}x{height}".format(
        x=data.get("x", ""), y=data.get("y", ""),
        width=data.get("width", ""), height=data.get("height", ""),
    )


def _format_point(value):
    data = dict(value or {})
    if data.get("x") is None or data.get("y") is None:
        return ""
    return f"{float(data['x']):.2f}, {float(data['y']):.2f}"
