from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHeaderView,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.industrial.workspace_snapshot import _candidate_row_index
from screen_selector.cv.panel.industrial_workspace_presenter import (
    _candidate_evidence_text,
    _diagnostic_details_text,
    _diagnostic_location,
    _review_candidate_details_text,
)


class IndustrialDiagnosticsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self._visible_rows: list[dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.severity_filter = QComboBox(self)
        self.severity_filter.addItem(
            QCoreApplication.translate("IndustrialCvWorkspace", "All diagnostics"),
            "all",
        )
        self.severity_filter.addItem(
            QCoreApplication.translate("IndustrialCvWorkspace", "Errors"),
            "error",
        )
        self.severity_filter.addItem(
            QCoreApplication.translate("IndustrialCvWorkspace", "Warnings"),
            "warning",
        )
        self.severity_filter.addItem(
            QCoreApplication.translate("IndustrialCvWorkspace", "Info"),
            "info",
        )
        self.severity_filter.addItem(
            QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "Incomplete contract",
            ),
            "incomplete",
        )
        layout.addWidget(self.severity_filter)

        self.table = QTableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", "Severity"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Code"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Location"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Message"),
            ]
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setFixedHeight(118)
        layout.addWidget(self.table)

        self.details_view = QPlainTextEdit(self)
        self.details_view.setReadOnly(True)
        self.details_view.setMaximumBlockCount(64)
        self.details_view.setFixedHeight(92)
        layout.addWidget(self.details_view)

        self.severity_filter.currentIndexChanged.connect(self._reload)
        self.table.currentCellChanged.connect(self._show_current_details)
        self.setVisible(False)

    def retranslate_ui(self) -> None:
        for data, source in (
            ("all", "All diagnostics"),
            ("error", "Errors"),
            ("warning", "Warnings"),
            ("info", "Info"),
            ("incomplete", "Incomplete contract"),
        ):
            self.severity_filter.setItemText(
                self.severity_filter.findData(data),
                QCoreApplication.translate("IndustrialCvWorkspace", source),
            )
        self.table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", source)
                for source in ("Severity", "Code", "Location", "Message")
            ]
        )
        self._reload()

    def set_diagnostics(self, summary: Mapping[str, Any]) -> None:
        self._rows = [
            dict(item)
            for item in list(summary.get("rows") or [])
            if isinstance(item, Mapping)
        ]
        self.setVisible(bool(self._rows))
        self._reload()

    def current_diagnostic(self) -> dict[str, Any]:
        row_index = self.table.currentRow()
        if row_index < 0 or row_index >= len(self._visible_rows):
            return {}
        return dict(self._visible_rows[row_index])

    def _reload(self) -> None:
        selected_filter = str(self.severity_filter.currentData() or "all")
        if selected_filter == "incomplete":
            rows = [row for row in self._rows if not row.get("contract_complete")]
        elif selected_filter in {"error", "warning", "info"}:
            rows = [
                row
                for row in self._rows
                if str(row.get("severity") or "") == selected_filter
            ]
        else:
            rows = list(self._rows)
        self._visible_rows = rows
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = (
                str(row.get("severity") or "error"),
                str(row.get("code") or "industrial_diagnostic"),
                _diagnostic_location(row),
                str(row.get("message") or ""),
            )
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                )
                self.table.setItem(row_index, column_index, item)
        if rows:
            self.table.selectRow(0)
            self._show_current_details()
        else:
            self.details_view.setPlainText(
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "No diagnostics match the filter",
                )
            )

    def _show_current_details(self, *_args: object) -> None:
        row = self.current_diagnostic()
        if not row:
            self.details_view.clear()
            return
        self.details_view.setPlainText(_diagnostic_details_text(row))


class IndustrialReviewCandidatesPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self._summary: dict[str, Any] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.table = QTableWidget(self)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", "Candidate"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Evidence"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Type"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Artifact"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Action"),
            ]
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setFixedHeight(116)
        layout.addWidget(self.table)

        self.details_view = QPlainTextEdit(self)
        self.details_view.setReadOnly(True)
        self.details_view.setMaximumBlockCount(64)
        self.details_view.setFixedHeight(96)
        layout.addWidget(self.details_view)

        self.table.currentCellChanged.connect(self._show_current_details)
        self.setVisible(False)

    def retranslate_ui(self) -> None:
        selected_candidate_id = str(
            self.current_candidate().get("markup_candidate_id") or ""
        )
        self.table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", source)
                for source in (
                    "Candidate",
                    "Evidence",
                    "Type",
                    "Artifact",
                    "Action",
                )
            ]
        )
        self.set_candidates(
            self._summary,
            selected_candidate_id=selected_candidate_id,
        )

    def set_candidates(
        self,
        summary: Mapping[str, Any],
        *,
        selected_candidate_id: str = "",
    ) -> None:
        self._summary = dict(summary)
        self._rows = [
            dict(item)
            for item in list(summary.get("candidates") or [])
            if isinstance(item, Mapping)
        ]
        self.table.setRowCount(len(self._rows))
        for row_index, row in enumerate(self._rows):
            values = (
                str(row.get("markup_candidate_id") or ""),
                _candidate_evidence_text(row),
                str(row.get("type_id") or ""),
                str(row.get("artifact_ref") or ""),
                str(row.get("action_id") or ""),
            )
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                )
                self.table.setItem(row_index, column_index, item)
        self.setVisible(bool(self._rows))
        if self._rows:
            selected_row = _candidate_row_index(
                self._rows,
                selected_candidate_id,
            )
            self.table.selectRow(selected_row)
            self._show_current_details()
        else:
            self.details_view.setPlainText(
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "No review candidate selected",
                )
            )

    def current_candidate(self) -> dict[str, Any]:
        row_index = self.table.currentRow()
        if row_index < 0 or row_index >= len(self._rows):
            return {}
        return dict(self._rows[row_index])

    def _show_current_details(self, *_args: object) -> None:
        row = self.current_candidate()
        if not row:
            self.details_view.setPlainText(
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "No review candidate selected",
                )
            )
            return
        self.details_view.setPlainText(
            _review_candidate_details_text(row, self._summary)
        )
