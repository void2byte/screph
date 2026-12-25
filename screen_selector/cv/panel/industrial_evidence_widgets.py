from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.panel.industrial_candidate_apply_presenter import (
    _candidate_apply_preview_details_with_artifact_text,
    _candidate_apply_preview_diff_rows,
    _candidate_apply_preview_element_bounds,
    _candidate_apply_preview_evidence_rows,
    _candidate_apply_preview_summary_text,
    _canonical_evidence_artifact_preview_pixmap,
    _canonical_evidence_artifact_preview_text,
    _canonical_evidence_artifact_rows,
    _canonical_evidence_details_with_artifact_text,
    _canonical_evidence_package_text,
    _mapping,
)

_EVIDENCE_IMAGE_PREVIEW_MAX_HEIGHT = 140


class IndustrialCandidateApplyPreviewPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._preview: dict[str, Any] = {}
        self._evidence_rows: list[dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.summary_label)

        self.diff_table = QTableWidget(self)
        self.diff_table.setColumnCount(5)
        self.diff_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", "Action"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Element"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Type"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Geometry"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Candidate"),
            ]
        )
        self.diff_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.diff_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.diff_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.diff_table.setAlternatingRowColors(True)
        self.diff_table.verticalHeader().setVisible(False)
        diff_header = self.diff_table.horizontalHeader()
        diff_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        diff_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        diff_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        diff_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        diff_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.diff_table.setFixedHeight(82)
        layout.addWidget(self.diff_table)

        self.evidence_table = QTableWidget(self)
        self.evidence_table.setColumnCount(4)
        self.evidence_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", "Evidence"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Status"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Artifact"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Candidate"),
            ]
        )
        self.evidence_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.evidence_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.evidence_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.evidence_table.setAlternatingRowColors(True)
        self.evidence_table.verticalHeader().setVisible(False)
        evidence_header = self.evidence_table.horizontalHeader()
        evidence_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        evidence_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        evidence_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        evidence_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.evidence_table.setFixedHeight(82)
        layout.addWidget(self.evidence_table)

        self.preview_label = QLabel(self)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.preview_label.setFixedHeight(_EVIDENCE_IMAGE_PREVIEW_MAX_HEIGHT + 18)
        layout.addWidget(self.preview_label)

        self.details_view = QPlainTextEdit(self)
        self.details_view.setReadOnly(True)
        self.details_view.setMaximumBlockCount(80)
        self.details_view.setFixedHeight(92)
        layout.addWidget(self.details_view)
        self.evidence_table.currentCellChanged.connect(
            self._show_current_evidence_preview
        )
        self.setVisible(False)

    def retranslate_ui(self) -> None:
        self.diff_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", source)
                for source in (
                    "Action",
                    "Element",
                    "Type",
                    "Geometry",
                    "Candidate",
                )
            ]
        )
        self.evidence_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", source)
                for source in ("Evidence", "Status", "Artifact", "Candidate")
            ]
        )
        self._show_current_evidence_preview()

    def set_preview(self, promotion: Mapping[str, Any]) -> None:
        preview = _mapping(promotion.get("apply_preview"))
        available = bool(preview.get("available"))
        self.setVisible(available)
        self._preview = dict(preview) if available else {}
        self.summary_label.setText(
            _candidate_apply_preview_summary_text(preview)
            if available
            else QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "No canonical markup apply preview",
            )
        )
        diff_rows = _candidate_apply_preview_diff_rows(preview) if available else []
        evidence_rows = (
            _candidate_apply_preview_evidence_rows(preview) if available else []
        )
        self._evidence_rows = evidence_rows
        self.diff_table.setRowCount(len(diff_rows))
        self.diff_table.setVisible(bool(diff_rows))
        for row_index, row in enumerate(diff_rows):
            values = (
                str(row.get("action") or ""),
                str(row.get("element_id") or ""),
                str(row.get("type") or ""),
                str(row.get("geometry") or ""),
                str(row.get("markup_candidate_id") or ""),
            )
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                )
                self.diff_table.setItem(row_index, column_index, item)
        if diff_rows:
            self.diff_table.selectRow(0)
        self.evidence_table.setRowCount(len(evidence_rows))
        self.evidence_table.setVisible(bool(evidence_rows))
        for row_index, row in enumerate(evidence_rows):
            values = (
                str(row.get("kind") or ""),
                str(row.get("status") or ""),
                str(row.get("artifact_ref") or ""),
                str(row.get("markup_candidate_id") or ""),
            )
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                )
                self.evidence_table.setItem(row_index, column_index, item)
        if evidence_rows:
            self.evidence_table.selectRow(0)
        self._show_current_evidence_preview()

    def current_evidence_status(self) -> dict[str, Any]:
        row_index = self.evidence_table.currentRow()
        if row_index < 0 or row_index >= len(self._evidence_rows):
            return {}
        return dict(self._evidence_rows[row_index])

    def _show_current_evidence_preview(self, *_args: object) -> None:
        self.preview_label.clear()
        if not self._preview:
            self.details_view.setPlainText(
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "No canonical markup apply preview",
                )
            )
            self.preview_label.setText(
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "No canonical markup apply preview",
                )
            )
            return
        artifact = self.current_evidence_status()
        self.details_view.setPlainText(
            _candidate_apply_preview_details_with_artifact_text(
                self._preview,
                artifact,
            )
        )
        pixmap = _canonical_evidence_artifact_preview_pixmap(
            artifact,
            element_bounds=_candidate_apply_preview_element_bounds(self._preview),
        )
        if pixmap is not None:
            self.preview_label.setPixmap(pixmap)
            return
        self.preview_label.setText(_canonical_evidence_artifact_preview_text(artifact))


class IndustrialCanonicalEvidencePanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._summary: dict[str, Any] = {}
        self._artifact_rows: list[dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.package_label = QLabel(self)
        self.package_label.setWordWrap(True)
        self.package_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.package_label)

        self.artifact_table = QTableWidget(self)
        self.artifact_table.setColumnCount(4)
        self.artifact_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", "Evidence"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Status"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Artifact"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Candidate"),
            ]
        )
        self.artifact_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.artifact_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.artifact_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.artifact_table.setAlternatingRowColors(True)
        self.artifact_table.verticalHeader().setVisible(False)
        header = self.artifact_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.artifact_table.setFixedHeight(104)
        layout.addWidget(self.artifact_table)

        self.preview_label = QLabel(self)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.preview_label.setFixedHeight(_EVIDENCE_IMAGE_PREVIEW_MAX_HEIGHT + 18)
        layout.addWidget(self.preview_label)

        self.details_view = QPlainTextEdit(self)
        self.details_view.setReadOnly(True)
        self.details_view.setMaximumBlockCount(96)
        self.details_view.setFixedHeight(92)
        layout.addWidget(self.details_view)
        self.artifact_table.currentCellChanged.connect(
            self._show_current_artifact_details
        )
        self.setVisible(False)

    def retranslate_ui(self) -> None:
        self.artifact_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", source)
                for source in ("Evidence", "Status", "Artifact", "Candidate")
            ]
        )
        self._show_current_artifact_details()

    def set_evidence(self, summary: Mapping[str, Any]) -> None:
        available = bool(summary.get("available"))
        self.setVisible(available)
        self._summary = dict(summary) if available else {}
        self.package_label.setText(
            _canonical_evidence_package_text(summary)
            if available
            else QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "No canonical markup evidence selected",
            )
        )
        self._artifact_rows = (
            _canonical_evidence_artifact_rows(summary) if available else []
        )
        self.artifact_table.setRowCount(len(self._artifact_rows))
        self.artifact_table.setVisible(bool(self._artifact_rows))
        for row_index, row in enumerate(self._artifact_rows):
            values = (
                str(row.get("kind") or ""),
                str(row.get("status") or ""),
                str(row.get("artifact_ref") or ""),
                str(row.get("markup_candidate_id") or ""),
            )
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                )
                self.artifact_table.setItem(row_index, column_index, item)
        if self._artifact_rows:
            self.artifact_table.selectRow(0)
        self._show_current_artifact_details()

    def current_artifact_status(self) -> dict[str, Any]:
        row_index = self.artifact_table.currentRow()
        if row_index < 0 or row_index >= len(self._artifact_rows):
            return {}
        return dict(self._artifact_rows[row_index])

    def _show_current_artifact_details(self, *_args: object) -> None:
        if not self._summary:
            self.details_view.setPlainText(
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "No canonical markup evidence selected",
                )
            )
            self.preview_label.clear()
            self.preview_label.setText(
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "No visual preview for selected artifact",
                )
            )
            return
        artifact = self.current_artifact_status()
        self.details_view.setPlainText(
            _canonical_evidence_details_with_artifact_text(
                self._summary,
                artifact,
            )
        )
        self._show_current_artifact_preview(artifact)

    def _show_current_artifact_preview(self, artifact: Mapping[str, Any]) -> None:
        self.preview_label.clear()
        pixmap = _canonical_evidence_artifact_preview_pixmap(
            artifact,
            element_bounds=_mapping(self._summary.get("element_bounds")),
        )
        if pixmap is not None:
            self.preview_label.setPixmap(pixmap)
            return
        self.preview_label.setText(_canonical_evidence_artifact_preview_text(artifact))
