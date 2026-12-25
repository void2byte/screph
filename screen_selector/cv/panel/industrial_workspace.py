from __future__ import annotations

from ui_common import notifications

from datetime import datetime, timezone
import json
import logging
import posixpath
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.industrial.agent_provider import (
    IndustrialCvAgentProvider,
)
from screen_selector.cv.industrial.canonical_evidence import (
    _canonical_markup_evidence_summary,
    _lookup_industrial_canvas_target,
    _selected_industrial_markup_target,
)
from screen_selector.cv.industrial.canonical_apply_service import (
    execute_industrial_canonical_apply,
)
from screen_selector.cv.industrial.evidence_artifacts import (
    _candidate_evidence_with_artifact_health,
)
from screen_selector.cv.industrial.domain.manifests import IndustrialCvArtifactLayout
from screen_selector.cv.industrial.promotion_audit_builder import (
    promotion_patch_revision,
)
from screen_selector.cv.industrial.review_draft import (
    build_industrial_review_decision_draft,
)
from screen_selector.cv.industrial.run_service import (
    IndustrialLoadedRun,
    IndustrialRunExecution,
    IndustrialRunRequest,
    IndustrialStoreConfig,
    execute_industrial_run_request,
    load_latest_industrial_run as load_latest_industrial_run_state,
)
from screen_selector.cv.industrial.stored_run_loader import (
    normalize_stored_run_ref as _root_relative_industrial_run_ref,
    read_industrial_markup_refs_for_stored_run as _read_industrial_markup_refs_for_stored_run,
)
from screen_selector.cv.industrial.workspace_diagnostics import (
    _append_industrial_workspace_diagnostic,
    _diagnostics_summary,
    _is_industrial_persistence_error,
    _load_latest_diagnostic_from_exception,
    _panel_persistence_diagnostics,
    _persistence_diagnostic_from_exception,
    _review_preflight_diagnostics,
    _workspace_diagnostics_summary,
)
from screen_selector.cv.industrial.workflow_status import industrial_workflow_status
from screen_selector.cv.industrial.workspace_snapshot import (
    _collection_summary,
    _ensure_industrial_apply_preview_evidence_health,
    _ensure_industrial_apply_preview_mode_catalog,
    _ensure_industrial_apply_preview_ready,
    _evidence_summary,
    _export_summary,
    _industrial_apply_preview_summary,
    _mapping,
    _markup_summary,
    _plan_summary,
    _program_runtime_summary,
    _promotion_summary,
    _review_audit_context,
    _review_candidates_summary,
    _review_preflight_summary,
    _review_summary,
    _run_summary,
    _to_mapping,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.cv.panel.industrial_candidate_preview import (
    IndustrialCandidateSourcePreviewPanel,
    industrial_candidate_source_preview_summary,
)
from screen_selector.cv.panel.industrial_candidate_evidence import (
    IndustrialCandidateEvidencePanel,
    industrial_candidate_evidence_summary,
    industrial_review_candidate_selection_for_canonical,
)
from screen_selector.cv.panel.industrial_candidate_apply_presenter import (
    _canonical_evidence_non_negative_int,
)
from screen_selector.cv.panel.industrial_evidence_widgets import (
    IndustrialCandidateApplyPreviewPanel,
    IndustrialCanonicalEvidencePanel,
)
from screen_selector.cv.panel.industrial_plan_diff import (
    build_industrial_plan_dry_run_diff,
)
from screen_selector.cv.panel.industrial_workspace_widgets import (
    IndustrialDiagnosticsPanel,
    IndustrialReviewCandidatesPanel,
)
from screen_selector.cv.panel.industrial_workspace_presenter import (
    _candidate_evidence_text,
    _collection_text,
    _diagnostics_text,
    _evidence_text,
    _export_readiness_text,
    _export_text,
    _markup_text,
    _plan_dry_run_diff_text,
    _plan_dry_run_text,
    _plan_text,
    _program_runtime_text,
    _promotion_text,
    _review_candidates_text,
    _review_preflight_text,
    _review_target_text,
    _review_text,
    _run_text,
    _workflow_text,
)
from screen_selector.cv.panel.industrial_workspace_jobs import (
    IndustrialWorkspaceJobController,
)
from screen_selector.cv.panel.mode_workspace_layout import (
    MODE_WORKSPACE_ACTION_MAX_WIDTH,
    mode_action_row,
)

logger = logging.getLogger(__name__)
INDUSTRIAL_ACTION_BUTTON_MAX_WIDTH = MODE_WORKSPACE_ACTION_MAX_WIDTH


def _workflow_summary() -> dict[str, Any]:
    return industrial_workflow_status()


def _ensure_industrial_core_capability(
    capability: str,
    operation: str,
) -> None:
    workflow = industrial_workflow_status()
    if bool(workflow.get(capability)):
        return
    reason = str(workflow.get("blocked_reason") or "industrial_core_workflow_not_ready")
    raise ValueError(
        f"{operation} is unavailable; capability {capability!r} is blocked "
        f"while {reason}."
    )


class IndustrialCvWorkspace(QWidget):
    def __init__(self, panel: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panel = panel
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.group = QGroupBox(QCoreApplication.translate('IndustrialCvWorkspace', "Industrial CV"), self)
        group_layout = QVBoxLayout(self.group)
        group_layout.setContentsMargins(6, 6, 6, 6)
        group_layout.setSpacing(4)

        self.workspace_tabs = QTabWidget(self.group)
        self.workspace_tabs.setMinimumHeight(360)
        self.workspace_tabs.setMaximumHeight(560)
        self.workspace_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )

        def create_workspace_tab(title: str):
            page = QScrollArea(self.workspace_tabs)
            page.setWidgetResizable(True)
            content = QWidget(page)
            form = QFormLayout(content)
            form.setContentsMargins(6, 6, 6, 6)
            form.setSpacing(4)
            page.setWidget(content)
            self.workspace_tabs.addTab(page, title)
            return page, content, form

        (
            self.plan_page,
            self.plan_page_content,
            plan_layout,
        ) = create_workspace_tab(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "План и запуск"
            )
        )
        (
            self.candidates_page,
            self.candidates_page_content,
            candidates_layout,
        ) = create_workspace_tab(
            QCoreApplication.translate("IndustrialCvWorkspace", "Кандидаты")
        )
        (
            self.apply_page,
            self.apply_page_content,
            apply_layout,
        ) = create_workspace_tab(
            QCoreApplication.translate("IndustrialCvWorkspace", "Применение")
        )
        (
            self.diagnostics_page,
            self.diagnostics_page_content,
            diagnostics_layout,
        ) = create_workspace_tab(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "Диагностика и evidence"
            )
        )
        self._plan_form = plan_layout
        self._candidates_form = candidates_layout
        self._apply_form = apply_layout
        self._diagnostics_form = diagnostics_layout
        group_layout.addWidget(self.workspace_tabs)

        self.workflow_label = QLabel(self.group)
        self.manual_source_label = QLabel(self.group)
        self.evidence_folder_label = QLabel(self.group)
        self.manual_source_label.setTextFormat(Qt.TextFormat.PlainText)
        self.evidence_folder_label.setTextFormat(Qt.TextFormat.PlainText)
        self.program_runtime_label = QLabel(self.group)
        self.plan_label = QLabel(self.group)
        self.plan_dry_run_label = QLabel(self.group)
        self.plan_dry_run_diff_label = QLabel(self.group)
        self.plan_parameter_diff_table = QTableWidget(self.group)
        self.plan_parameter_diff_table.setColumnCount(4)
        self.plan_parameter_diff_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("IndustrialCvWorkspace", "Scope"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Field"),
                QCoreApplication.translate("IndustrialCvWorkspace", "Before"),
                QCoreApplication.translate("IndustrialCvWorkspace", "After"),
            ]
        )
        self.plan_parameter_diff_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )
        self.plan_parameter_diff_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.plan_parameter_diff_table.setAlternatingRowColors(True)
        self.plan_parameter_diff_table.verticalHeader().setVisible(False)
        parameter_diff_header = self.plan_parameter_diff_table.horizontalHeader()
        parameter_diff_header.setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        parameter_diff_header.setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        parameter_diff_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        parameter_diff_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.plan_parameter_diff_table.setFixedHeight(112)
        self.plan_dry_run_candidate_box = QComboBox(self.group)
        self.plan_dry_run_source_preview_panel = IndustrialCandidateSourcePreviewPanel(
            self.group
        )
        self.run_label = QLabel(self.group)
        self.diagnostics_label = QLabel(self.group)
        self.diagnostics_panel = IndustrialDiagnosticsPanel(self.group)
        self.evidence_label = QLabel(self.group)
        self.markup_label = QLabel(self.group)
        self.review_candidates_label = QLabel(self.group)
        self.review_candidates_panel = IndustrialReviewCandidatesPanel(self.group)
        self.candidate_source_preview_panel = IndustrialCandidateSourcePreviewPanel(
            self.group
        )
        self.candidate_evidence_panel = IndustrialCandidateEvidencePanel(self.group)
        self.review_preflight_label = QLabel(self.group)
        self.review_label = QLabel(self.group)
        self.review_target_label = QLabel(self.group)
        self.promotion_label = QLabel(self.group)
        self.canonical_apply_operation_box = QComboBox(self.group)
        self.canonical_apply_operation_box.addItem(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "Create new canonical markup"
            ),
            "create",
        )
        self.canonical_apply_operation_box.addItem(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "Update selected canonical markup"
            ),
            "update",
        )
        self.apply_preview_panel = IndustrialCandidateApplyPreviewPanel(self.group)
        self.canonical_evidence_panel = IndustrialCanonicalEvidencePanel(self.group)
        self.export_label = QLabel(self.group)
        self.export_readiness_label = QLabel(self.group)
        self.collection_label = QLabel(self.group)
        for label in (
            self.workflow_label,
            self.manual_source_label,
            self.evidence_folder_label,
            self.program_runtime_label,
            self.plan_label,
            self.plan_dry_run_label,
            self.plan_dry_run_diff_label,
            self.run_label,
            self.diagnostics_label,
            self.evidence_label,
            self.markup_label,
            self.review_candidates_label,
            self.review_preflight_label,
            self.review_label,
            self.review_target_label,
            self.promotion_label,
            self.export_label,
            self.export_readiness_label,
            self.collection_label,
        ):
            label.setTextInteractionFlags(label.textInteractionFlags())
            label.setWordWrap(True)
        self.prepare_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "Draft canonical markup apply",
            ),
            self.group,
        )
        self.apply_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "Apply candidate to canonical markup",
            ),
            self.group,
        )
        self.accept_review_candidate_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "Draft accept decision",
            ),
            self.group,
        )
        self.reject_review_candidate_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "Draft reject decision",
            ),
            self.group,
        )
        self.run_plan_btn = QPushButton(
            QCoreApplication.translate("IndustrialCvWorkspace", "Run plan"),
            self.group,
        )
        self.prepare_part_task_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "Use selected ROI for part count"
            ),
            self.group,
        )
        self.choose_evidence_folder_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "Choose evidence folder..."
            ),
            self.group,
        )
        self.load_latest_run_btn = QPushButton(
            QCoreApplication.translate("IndustrialCvWorkspace", "Load latest run"),
            self.group,
        )
        self.open_registration_evidence_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "Открыть registration evidence"
            ),
            self.group,
        )
        self.open_component_evidence_btn = QPushButton(
            QCoreApplication.translate(
                "IndustrialCvWorkspace", "Open component evidence"
            ),
            self.group,
        )
        self._jobs = IndustrialWorkspaceJobController(self)
        self._jobs.started.connect(self._workspace_job_started)
        self._jobs.succeeded.connect(self._workspace_job_succeeded)
        self._jobs.failed.connect(self._workspace_job_failed)
        self._jobs.idle.connect(self._workspace_job_idle)

        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Workflow"),
            self.workflow_label,
        )
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Source and ROI"),
            self.manual_source_label,
        )
        plan_layout.addRow("", mode_action_row(self.prepare_part_task_btn))
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Evidence folder"),
            self.evidence_folder_label,
        )
        plan_layout.addRow("", mode_action_row(self.choose_evidence_folder_btn))
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Program runtime"),
            self.program_runtime_label,
        )
        plan_layout.addRow(QCoreApplication.translate('IndustrialCvWorkspace', "Plan"), self.plan_label)
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Preset dry-run"),
            self.plan_dry_run_label,
        )
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Preset plan diff"),
            self.plan_dry_run_diff_label,
        )
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Plan parameter diff"),
            self.plan_parameter_diff_table,
        )
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Dry-run candidate"),
            self.plan_dry_run_candidate_box,
        )
        plan_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Dry-run source preview"),
            self.plan_dry_run_source_preview_panel,
        )
        plan_layout.addRow(
            "", mode_action_row(self.run_plan_btn, self.load_latest_run_btn)
        )

        candidates_layout.addRow(QCoreApplication.translate('IndustrialCvWorkspace', "Run"), self.run_label)
        candidates_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Evidence"),
            self.evidence_label,
        )
        candidates_layout.addRow("", self.open_registration_evidence_btn)
        candidates_layout.addRow("", self.open_component_evidence_btn)
        candidates_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Markup refs"),
            self.markup_label,
        )
        candidates_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Decision candidates"),
            self.review_candidates_label,
        )
        candidates_layout.addRow("", self.review_candidates_panel)
        candidates_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Candidate source preview"),
            self.candidate_source_preview_panel,
        )
        candidates_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Selected candidate evidence"),
            self.candidate_evidence_panel,
        )
        candidates_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Decision preflight"),
            self.review_preflight_label,
        )
        candidates_layout.addRow(
            "",
            mode_action_row(
                self.accept_review_candidate_btn,
                self.reject_review_candidate_btn,
            ),
        )
        candidates_layout.addRow(QCoreApplication.translate('IndustrialCvWorkspace', "Candidate decision"), self.review_label)
        candidates_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Candidate target"),
            self.review_target_label,
        )

        apply_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Canonical apply operation"),
            self.canonical_apply_operation_box,
        )
        apply_layout.addRow(
            "",
            mode_action_row(
                self.prepare_promotion_patch_btn,
                self.apply_promotion_patch_btn,
            ),
        )
        apply_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Canonical markup apply"),
            self.promotion_label,
        )
        apply_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Canonical markup apply preview"),
            self.apply_preview_panel,
        )
        apply_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Canonical evidence"),
            self.canonical_evidence_panel,
        )

        diagnostics_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Diagnostics"),
            self.diagnostics_label,
        )
        diagnostics_layout.addRow("", self.diagnostics_panel)
        diagnostics_layout.addRow(QCoreApplication.translate('IndustrialCvWorkspace', "Evidence manifest"), self.export_label)
        diagnostics_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Evidence readiness"),
            self.export_readiness_label,
        )
        diagnostics_layout.addRow(
            QCoreApplication.translate("IndustrialCvWorkspace", "Collection"),
            self.collection_label,
        )
        layout.addWidget(self.group)
        self.run_plan_btn.clicked.connect(self.run_plan_from_panel)
        self.prepare_part_task_btn.clicked.connect(self.prepare_part_task_from_panel)
        self.choose_evidence_folder_btn.clicked.connect(self.choose_evidence_folder_from_panel)
        self.load_latest_run_btn.clicked.connect(self.load_latest_run_from_panel)
        self.open_registration_evidence_btn.clicked.connect(
            self.open_registration_evidence_from_panel
        )
        self.open_component_evidence_btn.clicked.connect(
            self.open_component_evidence_from_panel
        )
        self.accept_review_candidate_btn.clicked.connect(
            self.accept_review_candidate_from_panel
        )
        self.reject_review_candidate_btn.clicked.connect(
            self.reject_review_candidate_from_panel
        )
        self.review_candidates_panel.table.currentCellChanged.connect(
            self._selected_review_candidate_changed
        )
        self.plan_dry_run_candidate_box.currentIndexChanged.connect(
            self._selected_plan_dry_run_candidate_changed
        )
        self.prepare_promotion_patch_btn.clicked.connect(
            self.prepare_promotion_patch_from_panel
        )
        self.canonical_apply_operation_box.currentIndexChanged.connect(
            self._canonical_apply_operation_changed
        )
        self.apply_promotion_patch_btn.clicked.connect(
            self.apply_promotion_patch_from_panel
        )
        self.refresh_from_panel()

    def retranslate_ui(self) -> None:
        self.group.setTitle(QCoreApplication.translate('IndustrialCvWorkspace', "Industrial CV"))
        for page, source in (
            (self.plan_page, "План и запуск"),
            (self.candidates_page, "Кандидаты"),
            (self.apply_page, "Применение"),
            (self.diagnostics_page, "Диагностика и evidence"),
        ):
            self.workspace_tabs.setTabText(
                self.workspace_tabs.indexOf(page),
                QCoreApplication.translate('IndustrialCvWorkspace', source),
            )
        self.plan_parameter_diff_table.setHorizontalHeaderLabels(
            [QCoreApplication.translate('IndustrialCvWorkspace', source) for source in ("Scope", "Field", "Before", "After")]
        )
        for data, source in (
            ("create", "Create new canonical markup"),
            ("update", "Update selected canonical markup"),
        ):
            self.canonical_apply_operation_box.setItemText(
                self.canonical_apply_operation_box.findData(data),
                QCoreApplication.translate('IndustrialCvWorkspace', source),
            )
        for button, source in (
            (self.prepare_promotion_patch_btn, "Draft canonical markup apply"),
            (
                self.apply_promotion_patch_btn,
                "Apply candidate to canonical markup",
            ),
            (self.accept_review_candidate_btn, "Draft accept decision"),
            (self.reject_review_candidate_btn, "Draft reject decision"),
            (self.run_plan_btn, "Run plan"),
            (self.prepare_part_task_btn, "Use selected ROI for part count"),
            (self.choose_evidence_folder_btn, "Choose evidence folder..."),
            (self.load_latest_run_btn, "Load latest run"),
            (
                self.open_registration_evidence_btn,
                "Открыть registration evidence",
            ),
            (self.open_component_evidence_btn, "Open component evidence"),
        ):
            button.setText(QCoreApplication.translate('IndustrialCvWorkspace', source))
        for form, rows in (
            (
                self._plan_form,
                (
                    (self.workflow_label, "Workflow"),
                    (self.manual_source_label, "Source and ROI"),
                    (self.evidence_folder_label, "Evidence folder"),
                    (self.program_runtime_label, "Program runtime"),
                    (self.plan_label, "Plan"),
                    (self.plan_dry_run_label, "Preset dry-run"),
                    (self.plan_dry_run_diff_label, "Preset plan diff"),
                    (self.plan_parameter_diff_table, "Plan parameter diff"),
                    (self.plan_dry_run_candidate_box, "Dry-run candidate"),
                    (
                        self.plan_dry_run_source_preview_panel,
                        "Dry-run source preview",
                    ),
                ),
            ),
            (
                self._candidates_form,
                (
                    (self.run_label, "Run"),
                    (self.evidence_label, "Evidence"),
                    (self.markup_label, "Markup refs"),
                    (self.review_candidates_label, "Decision candidates"),
                    (
                        self.candidate_source_preview_panel,
                        "Candidate source preview",
                    ),
                    (
                        self.candidate_evidence_panel,
                        "Selected candidate evidence",
                    ),
                    (self.review_preflight_label, "Decision preflight"),
                    (self.review_label, "Candidate decision"),
                    (self.review_target_label, "Candidate target"),
                ),
            ),
            (
                self._apply_form,
                (
                    (
                        self.canonical_apply_operation_box,
                        "Canonical apply operation",
                    ),
                    (self.promotion_label, "Canonical markup apply"),
                    (
                        self.apply_preview_panel,
                        "Canonical markup apply preview",
                    ),
                    (self.canonical_evidence_panel, "Canonical evidence"),
                ),
            ),
            (
                self._diagnostics_form,
                (
                    (self.diagnostics_label, "Diagnostics"),
                    (self.export_label, "Evidence manifest"),
                    (self.export_readiness_label, "Evidence readiness"),
                    (self.collection_label, "Collection"),
                ),
            ),
        ):
            for field, source in rows:
                form.labelForField(field).setText(QCoreApplication.translate('IndustrialCvWorkspace', source))
        for child in (
            self.diagnostics_panel,
            self.review_candidates_panel,
            self.candidate_evidence_panel,
            self.apply_preview_panel,
            self.canonical_evidence_panel,
        ):
            child.retranslate_ui()
        self.refresh_from_panel()

    def refresh_from_panel(self) -> dict[str, Any]:
        snapshot = industrial_workspace_snapshot(self._panel)
        if synchronize_industrial_candidate_focus_from_canonical(
            self._panel,
            snapshot=snapshot,
        ):
            snapshot = industrial_workspace_snapshot(self._panel)
        self.workflow_label.setText(_workflow_text(snapshot))
        plan_payload = _to_mapping(_current_industrial_plan(self._panel))
        source_binding = _mapping(_mapping(plan_payload.get("metadata")).get("selector_source_binding"))
        source_text = str(source_binding.get("source_ref") or "").strip()
        self.manual_source_label.setText(
            source_text or QCoreApplication.translate(
                "IndustrialCvWorkspace", "Select an image ROI, then prepare a part task."
            )
        )
        store_root = getattr(self._panel, "industrial_cv_store_root", None)
        self.evidence_folder_label.setText(
            str(store_root) if store_root else QCoreApplication.translate(
                "IndustrialCvWorkspace", "No evidence folder selected."
            )
        )
        self.program_runtime_label.setText(_program_runtime_text(snapshot))
        self.plan_label.setText(_plan_text(snapshot))
        self.plan_dry_run_label.setText(_plan_dry_run_text(snapshot))
        self.plan_dry_run_diff_label.setText(_plan_dry_run_diff_text(snapshot))
        self._set_plan_parameter_diff(_mapping(snapshot.get("plan_dry_run_diff")))
        self._reload_plan_dry_run_candidates(snapshot)
        self.plan_dry_run_source_preview_panel.set_preview(
            self._panel,
            _mapping(snapshot.get("plan_dry_run_source_preview")),
        )
        self.run_label.setText(_run_text(snapshot))
        workspace_diagnostics = _workspace_diagnostics_summary(snapshot)
        diagnostics_snapshot = dict(snapshot)
        diagnostics_snapshot["diagnostics"] = workspace_diagnostics
        self.diagnostics_label.setText(_diagnostics_text(diagnostics_snapshot))
        self.diagnostics_panel.set_diagnostics(workspace_diagnostics)
        self.evidence_label.setText(_evidence_text(snapshot))
        self.markup_label.setText(_markup_text(snapshot))
        self.review_candidates_label.setText(_review_candidates_text(snapshot))
        selected_candidate_id = str(
            getattr(self._panel, "industrial_cv_selected_review_candidate_id", "") or ""
        ).strip()
        self.review_candidates_panel.set_candidates(
            _mapping(snapshot.get("review_candidates")),
            selected_candidate_id=selected_candidate_id,
        )
        self.candidate_source_preview_panel.set_preview(
            self._panel,
            _mapping(snapshot.get("candidate_source_preview")),
        )
        self.candidate_evidence_panel.set_evidence(
            _mapping(snapshot.get("candidate_evidence"))
        )
        self.review_preflight_label.setText(_review_preflight_text(snapshot))
        self.review_label.setText(_review_text(snapshot))
        self.review_target_label.setText(_review_target_text(snapshot))
        promotion = _mapping(snapshot.get("promotion_patch"))
        operation = str(
            getattr(
                self._panel,
                "industrial_cv_canonical_apply_operation",
                "create",
            )
            or "create"
        )
        operation_index = self.canonical_apply_operation_box.findData(operation)
        self.canonical_apply_operation_box.blockSignals(True)
        self.canonical_apply_operation_box.setCurrentIndex(
            operation_index if operation_index >= 0 else 0
        )
        self.canonical_apply_operation_box.blockSignals(False)
        self.promotion_label.setText(_promotion_text(snapshot))
        self.apply_preview_panel.set_preview(promotion)
        self.canonical_evidence_panel.set_evidence(
            _mapping(snapshot.get("canonical_evidence"))
        )
        self.export_label.setText(_export_text(snapshot))
        self.export_readiness_label.setText(_export_readiness_text(snapshot))
        self.collection_label.setText(_collection_text(snapshot))
        workflow = _mapping(snapshot.get("workflow"))
        candidate_decision_ready = bool(workflow.get("candidate_decision_ready"))
        canonical_apply_ready = bool(workflow.get("canonical_markup_apply_ready"))
        plan = _mapping(snapshot.get("plan"))
        workspace_idle = not self._jobs.is_running
        manual_plan = bool(source_binding)
        self.run_plan_btn.setEnabled(
            workspace_idle and bool(plan.get("available"))
            and (not manual_plan or bool(store_root))
        )
        self.prepare_part_task_btn.setEnabled(workspace_idle)
        self.choose_evidence_folder_btn.setEnabled(workspace_idle)
        self.load_latest_run_btn.setEnabled(workspace_idle)
        self.open_registration_evidence_btn.setEnabled(
            workspace_idle and _registration_evidence_action_id(
                _mapping(getattr(self._panel, "industrial_cv_run", None))
            )
            is not None
        )
        self.open_component_evidence_btn.setEnabled(
            workspace_idle and _component_evidence_action_id(
                _mapping(getattr(self._panel, "industrial_cv_run", None))
            )
            is not None
        )
        review_candidates = _mapping(snapshot.get("review_candidates"))
        candidate_actions_enabled = (
            candidate_decision_ready
            and bool(review_candidates.get("available"))
            and bool(self.review_candidates_panel.current_candidate())
        )
        self.accept_review_candidate_btn.setEnabled(candidate_actions_enabled)
        self.reject_review_candidate_btn.setEnabled(candidate_actions_enabled)
        self.prepare_promotion_patch_btn.setEnabled(canonical_apply_ready)
        self.apply_promotion_patch_btn.setEnabled(
            canonical_apply_ready and bool(promotion.get("available"))
        )
        self.setVisible(_industrial_surface_enabled(self._panel))
        return snapshot

    def _set_plan_parameter_diff(self, diff: Mapping[str, Any]) -> None:
        rows = [
            dict(item)
            for item in list(diff.get("parameter_rows") or [])
            if isinstance(item, Mapping)
        ]
        self.plan_parameter_diff_table.setRowCount(len(rows))
        self.plan_parameter_diff_table.setVisible(bool(rows))
        for row_index, row in enumerate(rows):
            for column_index, key in enumerate(("scope", "field", "before", "after")):
                self.plan_parameter_diff_table.setItem(
                    row_index,
                    column_index,
                    QTableWidgetItem(str(row.get(key) or "")),
                )

    def _reload_plan_dry_run_candidates(
        self,
        snapshot: Mapping[str, Any],
    ) -> None:
        dry_run = _mapping(snapshot.get("plan_dry_run"))
        candidates = [
            dict(item)
            for item in list(dry_run.get("candidates") or [])
            if isinstance(item, Mapping)
            and str(item.get("markup_candidate_id") or "").strip()
        ]
        selected_id = str(
            getattr(
                self._panel,
                "industrial_cv_selected_plan_dry_run_candidate_id",
                "",
            )
            or ""
        ).strip()
        self.plan_dry_run_candidate_box.blockSignals(True)
        try:
            self.plan_dry_run_candidate_box.clear()
            for candidate in candidates:
                candidate_id = str(candidate.get("markup_candidate_id") or "")
                label = "{type_id} / {evidence} / {candidate_id}".format(
                    type_id=candidate.get("type_id") or "UNKNOWN",
                    evidence=candidate.get("evidence_kind") or "evidence",
                    candidate_id=candidate_id,
                )
                self.plan_dry_run_candidate_box.addItem(label, candidate_id)
            selected_index = self.plan_dry_run_candidate_box.findData(selected_id)
            if selected_index < 0 and candidates:
                selected_index = 0
            if selected_index >= 0:
                self.plan_dry_run_candidate_box.setCurrentIndex(selected_index)
                setattr(
                    self._panel,
                    "industrial_cv_selected_plan_dry_run_candidate_id",
                    str(self.plan_dry_run_candidate_box.currentData() or ""),
                )
        finally:
            self.plan_dry_run_candidate_box.blockSignals(False)
        self.plan_dry_run_candidate_box.setVisible(bool(candidates))
        self.plan_dry_run_candidate_box.setEnabled(bool(candidates))

    def _selected_plan_dry_run_candidate_changed(self, *_args: object) -> None:
        selected_id = str(self.plan_dry_run_candidate_box.currentData() or "").strip()
        setattr(
            self._panel,
            "industrial_cv_selected_plan_dry_run_candidate_id",
            selected_id,
        )
        snapshot = industrial_workspace_snapshot(self._panel)
        self.plan_dry_run_source_preview_panel.set_preview(
            self._panel,
            _mapping(snapshot.get("plan_dry_run_source_preview")),
        )
        self.candidate_evidence_panel.set_evidence(
            _mapping(snapshot.get("candidate_evidence"))
        )

    def _selected_review_candidate_changed(self, *_args: object) -> None:
        selected_candidate = self.review_candidates_panel.current_candidate()
        selected_candidate_id = str(
            selected_candidate.get("markup_candidate_id") or ""
        ).strip()
        setattr(
            self._panel,
            "industrial_cv_selected_review_candidate_id",
            selected_candidate_id,
        )
        snapshot = industrial_workspace_snapshot(self._panel)
        self.candidate_source_preview_panel.set_preview(
            self._panel,
            _mapping(snapshot.get("candidate_source_preview")),
        )
        self.candidate_evidence_panel.set_evidence(
            _mapping(snapshot.get("candidate_evidence"))
        )
        self.review_preflight_label.setText(_review_preflight_text(snapshot))
        workspace_diagnostics = _workspace_diagnostics_summary(snapshot)
        diagnostics_snapshot = dict(snapshot)
        diagnostics_snapshot["diagnostics"] = workspace_diagnostics
        self.diagnostics_label.setText(_diagnostics_text(diagnostics_snapshot))
        self.diagnostics_panel.set_diagnostics(workspace_diagnostics)
        self.accept_review_candidate_btn.setEnabled(bool(selected_candidate_id))
        self.reject_review_candidate_btn.setEnabled(bool(selected_candidate_id))

    def run_plan_from_panel(self) -> dict[str, Any]:
        try:
            request = _industrial_run_request(self._panel)
            _clear_industrial_current_run_state(self._panel)
            self._jobs.start(
                "run",
                lambda request=request: execute_industrial_run_request(request),
            )
            self.refresh_from_panel()
            return {}
        except Exception as exc:
            if _is_industrial_persistence_error(exc):
                record_industrial_cv_persistence_error(
                    self._panel,
                    exc,
                    parent=self,
                )
            else:
                _show_industrial_workspace_error(
                    self,
                    QCoreApplication.translate(
                        "IndustrialCvWorkspace",
                        "Industrial plan run failed",
                    ),
                    exc,
                )
            self.refresh_from_panel()
            return {}

    def prepare_part_task_from_panel(self) -> object | None:
        from screen_selector.cv.industrial.manual_part_task import prepare_manual_part_task

        if self._jobs.is_running or not _industrial_surface_enabled(self._panel):
            return None
        try:
            ports = getattr(self._panel, "context_ports", None)
            input_port = getattr(ports, "input", None)
            if input_port is None:
                raise ValueError(self.tr("Selector image input is unavailable."))
            selected = input_port.capture_selected_roi(self._panel)
            full = input_port.capture_full_image(self._panel)
            if selected is None or full is None:
                raise ValueError(self.tr(
                    "Select a rectangular image ROI in a single Source presentation."
                ))
            task = prepare_manual_part_task(full, selected)
            _clear_industrial_current_run_state(self._panel)
            self._panel.industrial_cv_input_bundle = task.inputs
            self._panel.industrial_cv_plan = task.plan
            self._panel.industrial_cv_plan_dry_run_preview = task.dry_run.to_dict()
            self._panel.industrial_cv_selected_plan_dry_run_candidate_id = ""
            self.refresh_from_panel()
            return task.plan
        except Exception as exc:
            _show_industrial_workspace_error(
                self, self.tr("Industrial part task could not be prepared"), exc
            )
            return None

    def choose_evidence_folder_from_panel(self) -> str | None:
        from screen_selector.cv.industrial.store_folder import inspect_industrial_store_folder

        if self._jobs.is_running or not _industrial_surface_enabled(self._panel):
            return None
        previous_root = getattr(self._panel, "industrial_cv_store_root", None)
        path = QFileDialog.getExistingDirectory(
            self,
            self.tr("Choose an empty folder or an Industrial evidence store"),
            str(previous_root or ""),
        )
        if not path:
            return None
        try:
            root, session_id = inspect_industrial_store_folder(path)
            if self._jobs.is_running:
                raise ValueError(self.tr("Industrial run state changed. Choose the folder again."))
            previous_session = getattr(self._panel, "industrial_cv_session_id", None)
            if str(previous_root or "") != str(root) or previous_session != session_id:
                _clear_industrial_current_run_state(self._panel)
                self._panel.industrial_cv_store_root = str(root)
                self._panel.industrial_cv_session_id = session_id
            self.refresh_from_panel()
            return str(root)
        except Exception as exc:
            _show_industrial_workspace_error(
                self, self.tr("Industrial evidence folder could not be selected"), exc
            )
            return None
    def load_latest_run_from_panel(self) -> dict[str, Any]:
        try:
            store_root, session_id = _industrial_store_config(
                self._panel,
                operation="load latest run",
            )
            store_config = IndustrialStoreConfig.create(store_root, session_id)
            self._jobs.start(
                "load_latest",
                lambda store_config=store_config: load_latest_industrial_run_state(
                    store_config
                ),
            )
            self.refresh_from_panel()
            return {}
        except Exception as exc:
            record_industrial_cv_load_latest_error(self._panel, exc)
            _show_industrial_workspace_error(
                self,
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "Load latest Industrial run failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def open_registration_evidence_from_panel(self) -> tuple[str, ...]:
        try:
            return open_industrial_registration_evidence(self._panel)
        except Exception as exc:
            _show_industrial_workspace_error(
                self,
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "Registration evidence is unavailable",
                ),
                exc,
            )
            return ()

    def open_component_evidence_from_panel(self) -> tuple[str, ...]:
        try:
            return open_industrial_component_evidence(self._panel)
        except Exception as exc:
            _show_industrial_workspace_error(
                self,
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "Component evidence is unavailable",
                ),
                exc,
            )
            return ()

    def _workspace_job_started(self, _operation: str) -> None:
        self.run_plan_btn.setEnabled(False)
        self.load_latest_run_btn.setEnabled(False)
        self.open_registration_evidence_btn.setEnabled(False)
        self.open_component_evidence_btn.setEnabled(False)

    def _workspace_job_succeeded(self, operation: str, result: object) -> None:
        try:
            if operation == "run":
                if not isinstance(result, IndustrialRunExecution):
                    raise TypeError(
                        "Industrial run worker returned an invalid execution result."
                    )
                _apply_industrial_run_execution(self._panel, result)
            elif operation == "load_latest":
                if not isinstance(result, IndustrialLoadedRun):
                    raise TypeError(
                        "Industrial load worker returned an invalid persisted state."
                    )
                _apply_loaded_industrial_run(self._panel, result)
            else:
                raise ValueError(
                    f"Unknown Industrial workspace operation {operation!r}."
                )
        except Exception as exc:
            self._workspace_job_failed(operation, exc)
            return
        self.refresh_from_panel()

    def _workspace_job_failed(self, operation: str, exc: object) -> None:
        error = exc if isinstance(exc, Exception) else RuntimeError(str(exc))
        if operation == "load_latest":
            record_industrial_cv_load_latest_error(self._panel, error)
            title = QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "Load latest Industrial run failed",
            )
        elif _is_industrial_persistence_error(error):
            record_industrial_cv_persistence_error(
                self._panel,
                error,
                parent=self,
            )
            self.refresh_from_panel()
            return
        else:
            title = QCoreApplication.translate(
                "IndustrialCvWorkspace",
                "Industrial plan run failed",
            )
        _show_industrial_workspace_error(self, title, error)
        self.refresh_from_panel()

    def _workspace_job_idle(self, _operation: str) -> None:
        self.refresh_from_panel()

    def accept_review_candidate_from_panel(self) -> dict[str, Any]:
        return self.prepare_review_decision_from_panel("accepted")

    def reject_review_candidate_from_panel(self) -> dict[str, Any]:
        return self.prepare_review_decision_from_panel("rejected")

    def prepare_review_decision_from_panel(self, decision: str) -> dict[str, Any]:
        try:
            selected_candidate = self.review_candidates_panel.current_candidate()
            selected_candidate_id = str(
                selected_candidate.get("markup_candidate_id") or ""
            ).strip()
            setattr(
                self._panel,
                "industrial_cv_selected_review_candidate_id",
                selected_candidate_id,
            )
            setattr(self._panel, "industrial_cv_review_audit_context", {})
            if _industrial_review_confirmation_required():
                confirmed = _confirm_industrial_review_decision(
                    self,
                    self._panel,
                    decision=decision,
                    candidate=selected_candidate,
                )
                if not confirmed:
                    self.refresh_from_panel()
                    return {}
            preparer = getattr(
                self._panel,
                "prepare_industrial_review_decision",
                None,
            ) or getattr(
                self._panel,
                "prepare_industrial_cv_review_decision",
                None,
            )
            draft = (
                preparer(decision, selected_candidate_id)
                if callable(preparer)
                else prepare_industrial_cv_review_decision_from_panel(
                    self._panel,
                    decision=decision,
                    candidate_id=selected_candidate_id,
                )
            )
            persisted = _persist_industrial_candidate_decision(
                self._panel,
                dict(draft or {}),
            )
            setattr(self._panel, "industrial_cv_review_draft", {})
            setattr(
                self._panel,
                "industrial_cv_review_decision",
                persisted,
            )
            self.refresh_from_panel()
            return persisted
        except Exception as exc:
            _show_industrial_workspace_error(
                self,
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "Record Industrial candidate decision failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def prepare_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            preparer = getattr(
                self._panel,
                "prepare_industrial_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "prepare_industrial_cv_markup_promotion_patch",
                None,
            )
            patch = (
                preparer()
                if callable(preparer)
                else prepare_industrial_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return patch
        except Exception as exc:
            _show_industrial_workspace_error(
                self,
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "Draft Industrial canonical markup apply failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def apply_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            setattr(self._panel, "industrial_cv_promotion_audit_context", {})
            if _industrial_promotion_confirmation_required():
                confirmed = _confirm_industrial_promotion_apply(
                    self,
                    self._panel,
                )
                if not confirmed:
                    self.refresh_from_panel()
                    return {}
            applier = getattr(
                self._panel,
                "apply_industrial_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "apply_industrial_cv_markup_promotion_patch",
                None,
            )
            result = (
                applier()
                if callable(applier)
                else apply_industrial_cv_markup_promotion_patch(self._panel)
            )
            setattr(self._panel, "industrial_cv_promotion_audit_context", {})
            self.refresh_from_panel()
            return result
        except Exception as exc:
            setattr(self._panel, "industrial_cv_promotion_audit_context", {})
            _show_industrial_workspace_error(
                self,
                QCoreApplication.translate(
                    "IndustrialCvWorkspace",
                    "Apply Industrial candidate to canonical markup failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def _canonical_apply_operation_changed(self, _index: int) -> None:
        operation = str(
            self.canonical_apply_operation_box.currentData() or "create"
        ).strip()
        setattr(
            self._panel,
            "industrial_cv_canonical_apply_operation",
            operation,
        )
        setattr(self._panel, "industrial_cv_markup_promotion_patch", {})
        setattr(self._panel, "industrial_cv_promotion_audit_context", {})
        setattr(self._panel, "industrial_cv_markup_promotion_audit_result", {})
        self.refresh_from_panel()


def _industrial_review_confirmation_required() -> bool:
    return True


def _confirm_industrial_review_decision(
    parent: QWidget,
    panel: object,
    *,
    decision: str,
    candidate: Mapping[str, Any],
) -> bool:
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    evidence = _candidate_evidence_text(candidate) or candidate_id or "unknown"
    title = QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "Confirm Industrial candidate decision",
    )
    message = QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "Record {decision} Industrial candidate decision for candidate {candidate}?\n\n"
        "This persists the candidate decision as evidence. Canonical markup "
        "apply still requires a separate preview and confirmation.",
    ).format(
        decision=str(decision or "").strip().lower() or "unknown",
        candidate=evidence,
    )
    answer = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if answer != QMessageBox.StandardButton.Yes:
        return False
    setattr(
        panel,
        "industrial_cv_review_audit_context",
        _industrial_review_audit_context_from_ui(
            panel,
            decision=decision,
            candidate=candidate,
        ),
    )
    return True


def _industrial_review_audit_context_from_ui(
    panel: object,
    *,
    decision: str,
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    run = _current_industrial_run(panel)
    plan = _to_mapping(_current_industrial_plan(panel))
    markup = _markup_summary(panel, run)
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    stamp = _utc_stamp()
    return {
        "confirmed": True,
        "caller": "industrial_workspace",
        "confirmed_at": stamp,
        "context_revision": _industrial_review_context_revision(panel),
        "confirmation_id": (
            f"industrial_review_{_safe_run_component(decision)}_"
            f"{_safe_run_component(candidate_id)}_{_safe_run_component(stamp)}"
        ),
        "decision": str(decision or "").strip().lower(),
        "candidate_id": candidate_id,
        "run_id": str(run.get("run_id") or candidate.get("run_id") or "").strip(),
        "run_ref": str(run.get("run_ref") or run.get("artifact_ref") or "").strip(),
        "plan_id": str(plan.get("plan_id") or run.get("plan_id") or "").strip(),
        "plan_ref": str(plan.get("plan_ref") or run.get("plan_ref") or "").strip(),
        "markup_refs_ref": str(markup.get("markup_refs_ref") or "").strip(),
        "artifact_ref": str(candidate.get("artifact_ref") or "").strip(),
        "source": "industrial_workspace.review_candidate_action",
    }


def _industrial_review_context_revision(panel: object) -> str:
    snapshot = IndustrialCvAgentProvider().build_snapshot(
        plan=_current_industrial_plan_for_provider(panel),
        run=_current_industrial_run_for_provider(panel),
    )
    revision = str(snapshot.get("context_revision") or "").strip()
    if not revision:
        raise ValueError("Industrial review audit context revision is required.")
    return revision


def _industrial_review_context_revision_status(panel: object) -> tuple[str, str]:
    try:
        return _industrial_review_context_revision(panel), ""
    except Exception as exc:
        logger.exception(
            "Industrial review context revision calculation failed: %s",
            exc,
        )
        return "", str(exc)


def _industrial_promotion_confirmation_required() -> bool:
    return True


def _confirm_industrial_promotion_apply(parent: QWidget, panel: object) -> bool:
    patch = _current_industrial_promotion_patch(panel)
    if not patch:
        raise ValueError(
            "Industrial canonical markup apply draft is required before confirmation."
        )
    review = _accepted_industrial_review_for_promotion(panel)
    run = _current_industrial_run(panel)
    _ensure_promotion_review_matches_current_context(panel, run, review)
    _validate_industrial_promotion_patch_authority(panel, patch, review)
    _ensure_industrial_apply_preview_mode_catalog(panel, patch)
    _ensure_industrial_apply_preview_evidence_health(panel, patch)
    target_kind, target_ref = _promotion_patch_target_identity(patch)
    if not target_ref:
        raise ValueError("Industrial canonical markup apply target is required.")
    if str(patch.get("operation") or "create").strip() == "create":
        _ensure_promotion_target_is_new(
            _canvas_controller_for_promotion(panel),
            target_kind=target_kind,
            target_ref=target_ref,
        )
    _ensure_industrial_apply_preview_ready(panel, patch)
    candidate_id = str(
        patch.get("markup_candidate_id") or review.get("markup_candidate_id") or ""
    ).strip()
    run_id = str(run.get("run_id") or review.get("run_id") or "").strip()
    evidence_ref = _industrial_promotion_evidence_ref(
        panel,
        patch=patch,
        review=review,
        run=run,
    )
    title = QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "Confirm Industrial canonical markup apply",
    )
    message = QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "Apply Industrial candidate to canonical markup {target_kind} {target_ref}?\n\n"
        "Operation: {operation}\n"
        "Source run: {run_id}\n"
        "Candidate: {candidate_id}\n"
        "Evidence: {evidence_ref}\n\n"
        "This mutates canvas/project state. A failed mutation is rolled back "
        "automatically; later operator revert is not yet exposed.",
    ).format(
        target_kind=target_kind,
        target_ref=target_ref,
        operation=str(patch.get("operation") or "create"),
        run_id=run_id or "unknown",
        candidate_id=candidate_id or "unknown",
        evidence_ref=evidence_ref or "unknown",
    )
    answer = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if answer != QMessageBox.StandardButton.Yes:
        return False
    setattr(
        panel,
        "industrial_cv_promotion_audit_context",
        _industrial_promotion_audit_context_from_ui(
            panel,
            patch=patch,
            review=review,
        ),
    )
    return True


def _industrial_promotion_audit_context_from_ui(
    panel: object,
    *,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
) -> dict[str, Any]:
    run = _current_industrial_run(panel)
    target_kind, target_ref = _promotion_patch_target_identity(patch)
    candidate_id = str(
        patch.get("markup_candidate_id") or review.get("markup_candidate_id") or ""
    ).strip()
    decision_id = str(
        patch.get("decision_id") or review.get("decision_id") or ""
    ).strip()
    markup_refs_ref = _promotion_patch_markup_refs_ref(
        patch
    ) or _review_markup_refs_ref_for_context(
        review,
        run_ref=_current_industrial_run_ref_for_context(panel, run),
        current_markup_refs_ref=_current_industrial_markup_refs_ref_for_context(
            panel,
            run,
            _current_industrial_run_ref_for_context(panel, run),
        ),
    )
    stamp = _utc_stamp()
    return {
        "schema_version": "industrial-promotion-audit.v1",
        "confirmed": True,
        "caller": "industrial_workspace",
        "confirmed_at": stamp,
        "context_revision": _industrial_review_context_revision(panel),
        "patch_revision": promotion_patch_revision(patch),
        "confirmation_id": (
            "industrial_promotion_apply_"
            f"{_safe_run_component(target_kind)}_"
            f"{_safe_run_component(target_ref)}_"
            f"{_safe_run_component(candidate_id)}_"
            f"{_safe_run_component(stamp)}"
        ),
        "target_kind": target_kind,
        "target_ref": target_ref,
        "operation": str(patch.get("operation") or "create"),
        "expected_target_revision": str(patch.get("expected_target_revision") or ""),
        "element_id": target_ref if target_kind == "element" else "",
        "feature_id": target_ref if target_kind == "feature" else "",
        "candidate_id": candidate_id,
        "decision_id": decision_id,
        "run_id": str(run.get("run_id") or review.get("run_id") or "").strip(),
        "run_ref": _current_industrial_run_ref_for_context(panel, run),
        "plan_id": str(
            run.get("plan_id") or _review_context_value(review, "plan_id") or ""
        ).strip(),
        "markup_refs_ref": markup_refs_ref,
        "evidence_ref": _industrial_promotion_evidence_ref(
            panel,
            patch=patch,
            review=review,
            run=run,
        ),
        "artifact_ref": str(review.get("artifact_ref") or "").strip(),
        "revert_supported": False,
        "source": "industrial_workspace.promotion_apply_action",
    }


def install_industrial_cv_workspace(panel: object, layout: QVBoxLayout) -> None:
    workspace = IndustrialCvWorkspace(
        panel, getattr(panel, "cv_left_column_widget", None)
    )
    workspace.setVisible(_industrial_surface_enabled(panel))
    setattr(panel, "industrial_cv_workspace", workspace)
    if not callable(getattr(panel, "get_current_industrial_inputs", None)):
        setattr(
            panel,
            "get_current_industrial_inputs",
            lambda: get_current_industrial_inputs(panel),
        )
    if not callable(getattr(panel, "run_industrial_plan", None)):
        setattr(panel, "run_industrial_plan", lambda: run_industrial_cv_plan(panel))
    if not callable(getattr(panel, "load_latest_industrial_run", None)):
        setattr(
            panel,
            "load_latest_industrial_run",
            lambda: load_latest_industrial_cv_run(panel),
        )
    if not callable(getattr(panel, "prepare_industrial_review_decision", None)):
        setattr(
            panel,
            "prepare_industrial_review_decision",
            lambda decision, candidate_id="": (
                prepare_industrial_cv_review_decision_from_panel(
                    panel,
                    decision=decision,
                    candidate_id=candidate_id,
                )
            ),
        )
    if not callable(getattr(panel, "prepare_industrial_markup_promotion_patch", None)):
        setattr(
            panel,
            "prepare_industrial_markup_promotion_patch",
            lambda: prepare_industrial_cv_markup_promotion_patch(panel),
        )
    if not callable(getattr(panel, "apply_industrial_markup_promotion_patch", None)):
        setattr(
            panel,
            "apply_industrial_markup_promotion_patch",
            lambda: apply_industrial_cv_markup_promotion_patch(panel),
        )
    layout.addWidget(workspace)


def open_industrial_registration_evidence(panel: object) -> tuple[str, ...]:
    """Open the current run's exact ECC artifacts in the central canvas."""

    from screen_selector.selector.application.registration_evidence import (
        build_registration_evidence_session,
        load_registration_evidence_images,
        open_registration_evidence_session,
    )

    run_payload = dict(
        _mapping(
            getattr(panel, "industrial_cv_run", None)
            or getattr(panel, "industrial_run", None)
        )
    )
    action_id = _registration_evidence_action_id(run_payload)
    if action_id is None:
        raise ValueError(
            "The current Industrial run must contain exactly one registration action."
        )

    input_images: dict[str, Any] = {}
    aligned_image = None
    valid_overlap_mask = None
    integrity_diagnostics: tuple[Mapping[str, Any], ...] = ()
    execution = getattr(panel, "industrial_cv_run_result", None)
    if (
        execution is not None
        and str(getattr(getattr(execution, "run", None), "run_id", "") or "")
        == str(run_payload.get("run_id") or "")
    ):
        input_images = {
            frame.source_ref: frame.image for frame in execution.inputs.frames
        }
        material = dict(execution.evidence_materials.get(action_id, {}) or {})
        aligned_image = material.get("aligned_image")
        valid_overlap_mask = material.get("valid_overlap_mask")
    else:
        store_root, _session_id = _industrial_store_config(
            panel, operation="open registration evidence"
        )
        stored_run = _mapping(getattr(panel, "industrial_cv_stored_run", None))
        run_ref = str(stored_run.get("run_ref") or "").strip()
        run_root = (
            (Path(store_root) / run_ref).parent
            if run_ref
            else _industrial_run_root(
                Path(store_root),
                str(run_payload.get("run_id") or ""),
            )
        )
        input_images, aligned_image, integrity_diagnostics = (
            load_registration_evidence_images(
                run_payload,
                run_root=run_root,
                action_id=action_id,
            )
        )

    main_window = getattr(panel, "mw", None) or getattr(panel, "main_window", None)
    presentation_controller = getattr(
        main_window, "canvas_presentation_controller", None
    )
    open_comparison = getattr(main_window, "open_canvas_comparison", None)
    if presentation_controller is None or not callable(open_comparison):
        raise ValueError("The central canvas comparison service is unavailable.")
    source_spec = presentation_controller.spec(
        presentation_controller.SOURCE_PRESENTATION_ID
    )
    if source_spec is None:
        raise ValueError("The canonical canvas source presentation is unavailable.")
    session = build_registration_evidence_session(
        run_payload,
        input_images=input_images,
        aligned_image=aligned_image,
        valid_overlap_mask=valid_overlap_mask,
        action_id=action_id,
        canonical_source_ref=source_spec.canonical_source_ref,
        source_revision=source_spec.source_revision,
        context_revision=source_spec.context_revision,
        integrity_diagnostics=integrity_diagnostics,
    )
    return open_registration_evidence_session(
        session,
        presentation_controller=presentation_controller,
        open_canvas_comparison=open_comparison,
    )


def _registration_evidence_action_id(
    run_payload: Mapping[str, Any],
) -> str | None:
    action_ids = []
    for action_id, output in dict(run_payload.get("outputs", {}) or {}).items():
        registration = dict(
            dict(
                dict(dict(output or {}).get("data", {}) or {}).get(
                    "industrial", {}
                )
                or {}
            ).get("registration", {})
            or {}
        )
        if registration:
            action_ids.append(str(action_id))
    return action_ids[0] if len(action_ids) == 1 else None


def open_industrial_component_evidence(panel: object) -> tuple[str, ...]:
    """Open exact persisted/runtime component evidence in the central canvas."""

    from screen_selector.selector.application.component_evidence import (
        build_component_evidence_session,
        load_component_evidence_images,
        open_component_evidence_session,
    )

    run_payload = dict(
        _mapping(
            getattr(panel, "industrial_cv_run", None)
            or getattr(panel, "industrial_run", None)
        )
    )
    action_id = _component_evidence_action_id(run_payload)
    if action_id is None:
        raise ValueError(
            "The current Industrial run must contain exactly one component-evidence action."
        )
    output = dict(dict(run_payload.get("outputs", {}) or {}).get(action_id, {}) or {})
    industrial = dict(dict(output.get("data", {}) or {}).get("industrial", {}) or {})
    context = dict(industrial.get("component_evidence_context", {}) or {})
    recipe = dict(
        dict(run_payload.get("execution_recipes", {}) or {}).get(action_id, {})
        or {}
    )
    if not recipe:
        raise ValueError("The exact component execution recipe is unavailable.")

    source_image = None
    component_mask = None
    intensity_image = None
    integrity_diagnostics: tuple[Mapping[str, Any], ...] = ()
    execution = getattr(panel, "industrial_cv_run_result", None)
    if (
        execution is not None
        and str(getattr(getattr(execution, "run", None), "run_id", "") or "")
        == str(run_payload.get("run_id") or "")
    ):
        frames = tuple(getattr(getattr(execution, "inputs", None), "frames", ()) or ())
        wanted_ref = str(context.get("canonical_source_ref") or "")
        source_frame = next(
            (frame for frame in frames if str(frame.source_ref) == wanted_ref),
            frames[0] if frames else None,
        )
        source_image = None if source_frame is None else source_frame.image
        material = dict(execution.evidence_materials.get(action_id, {}) or {})
        component_mask = material.get("component_mask")
        intensity_image = material.get("component_source_image")
    else:
        store_root, _session_id = _industrial_store_config(
            panel, operation="open component evidence"
        )
        stored_run = _mapping(getattr(panel, "industrial_cv_stored_run", None))
        run_ref = str(stored_run.get("run_ref") or "").strip()
        run_root = (
            (Path(store_root) / run_ref).parent
            if run_ref
            else _industrial_run_root(
                Path(store_root),
                str(run_payload.get("run_id") or ""),
            )
        )
        source_image, component_mask, intensity_image, integrity_diagnostics = (
            load_component_evidence_images(
                run_payload,
                run_root=run_root,
                action_id=action_id,
            )
        )
    if source_image is None or component_mask is None:
        raise ValueError("The exact component source or mask artifact is unavailable.")

    main_window = getattr(panel, "mw", None) or getattr(panel, "main_window", None)
    presentation_controller = getattr(
        main_window, "canvas_presentation_controller", None
    )
    open_comparison = getattr(main_window, "open_canvas_comparison", None)
    if presentation_controller is None or not callable(open_comparison):
        raise ValueError("The central canvas comparison service is unavailable.")
    source_spec = presentation_controller.spec(
        presentation_controller.SOURCE_PRESENTATION_ID
    )
    if source_spec is None:
        raise ValueError("The canonical canvas source presentation is unavailable.")
    session = build_component_evidence_session(
        run_id=str(run_payload.get("run_id") or ""),
        action_id=action_id,
        industrial_payload=industrial,
        source_image=source_image,
        component_mask=component_mask,
        intensity_source_image=intensity_image,
        execution_recipe=recipe,
        canonical_source_ref=source_spec.canonical_source_ref,
        source_revision=source_spec.source_revision,
        context_revision=source_spec.context_revision,
        integrity_diagnostics=integrity_diagnostics,
    )
    return open_component_evidence_session(
        session,
        presentation_controller=presentation_controller,
        open_canvas_comparison=open_comparison,
    )


def _component_evidence_action_id(
    run_payload: Mapping[str, Any],
) -> str | None:
    action_ids = []
    for action_id, output in dict(run_payload.get("outputs", {}) or {}).items():
        industrial = dict(
            dict(dict(output or {}).get("data", {}) or {}).get("industrial", {})
            or {}
        )
        if industrial.get("component_evidence") is not None:
            action_ids.append(str(action_id))
    return action_ids[0] if len(action_ids) == 1 else None


def refresh_industrial_cv_workspace(panel: object) -> None:
    workspace = getattr(panel, "industrial_cv_workspace", None)
    if workspace is None:
        return
    refresh = getattr(workspace, "refresh_from_panel", None)
    if callable(refresh):
        refresh()


def industrial_workspace_snapshot(panel: object) -> dict[str, Any]:
    plan = getattr(panel, "industrial_cv_plan", None) or getattr(
        panel, "industrial_plan", None
    )
    run = getattr(panel, "industrial_cv_run", None) or getattr(
        panel, "industrial_run", None
    )
    review_draft = getattr(panel, "industrial_cv_review_draft", None) or getattr(
        panel,
        "industrial_review_draft",
        None,
    )
    review_decision = getattr(
        panel,
        "industrial_cv_review_decision",
        None,
    ) or getattr(panel, "industrial_review_decision", None)
    review = review_draft or review_decision
    review_state = "draft" if review_draft else ("decision" if review_decision else "")
    export = (
        getattr(panel, "industrial_cv_export_draft", None)
        or getattr(panel, "industrial_cv_export_manifest", None)
        or getattr(panel, "industrial_export_manifest", None)
        or getattr(panel, "industrial_export_draft", None)
    )
    collection = getattr(
        panel,
        "industrial_cv_collection_manifest",
        None,
    ) or getattr(panel, "industrial_collection_manifest", None)
    promotion = getattr(panel, "industrial_cv_markup_promotion_patch", None) or getattr(
        panel, "industrial_cv_markup_promotion_result", None
    )
    promotion_audit = getattr(
        panel,
        "industrial_cv_markup_promotion_audit_result",
        None,
    )
    review_audit_result = getattr(
        panel,
        "industrial_cv_review_audit_result",
        None,
    )
    evidence_summary = _evidence_summary(run, export)
    markup_summary = _markup_summary(panel, run)
    review_summary = _review_summary(
        review,
        state=review_state,
        audit_result=review_audit_result,
    )
    workflow_summary = _workflow_summary()
    review_candidates = _review_candidates_summary(
        markup_summary,
        review_summary,
        workflow_summary,
    )
    run_summary = _run_summary(run)
    promotion_summary = _promotion_summary(
        promotion,
        audit_result=promotion_audit,
        panel=panel,
        canvas=_promotion_preview_canvas(panel),
    )
    canonical_evidence = _canonical_markup_evidence_summary(
        panel,
        promotion_summary=promotion_summary,
    )
    selected_candidate_id = str(
        getattr(panel, "industrial_cv_selected_review_candidate_id", "") or ""
    ).strip()
    review_audit_context = _review_audit_context(panel)
    review_context_revision, review_context_revision_error = (
        _industrial_review_context_revision_status(panel)
    )
    review_preflight = _review_preflight_summary(
        markup_summary,
        review_candidates,
        run_summary,
        workflow_summary,
        selected_candidate_id,
        review_audit_context,
        expected_context_revision=review_context_revision,
        context_revision_error=review_context_revision_error,
    )
    review_preflight_diagnostics = _diagnostics_summary(
        {},
        extra_diagnostics=_review_preflight_diagnostics(review_preflight),
    )
    terminal_export_types = _terminal_export_types(plan, run, export)
    export_summary = _export_summary(export)
    program_runtime_summary = _program_runtime_summary(panel)
    export_readiness = _export_readiness_summary(
        export_summary,
        markup_summary,
        review_summary,
        terminal_export_types,
        workflow_summary,
        canonical_evidence,
    )
    plan_summary = _plan_summary(plan)
    plan_dry_run = _mapping(getattr(panel, "industrial_cv_plan_dry_run_preview", None))
    plan_dry_run_candidates = {
        "candidates": [
            dict(item)
            for item in list(plan_dry_run.get("candidates") or [])
            if isinstance(item, Mapping)
        ]
    }
    plan_dry_run_selected_candidate_id = str(
        getattr(
            panel,
            "industrial_cv_selected_plan_dry_run_candidate_id",
            "",
        )
        or ""
    ).strip()
    candidate_evidence = industrial_candidate_evidence_summary(
        plan=plan,
        run=run,
        dry_run=plan_dry_run,
        review_candidates=review_candidates,
        selected_dry_run_candidate_id=plan_dry_run_selected_candidate_id,
        selected_review_candidate_id=selected_candidate_id,
        markup_refs_ref=str(markup_summary.get("markup_refs_ref") or ""),
        canonical_evidence=canonical_evidence,
    )
    candidate_evidence = _candidate_evidence_with_artifact_health(
        panel,
        candidate_evidence,
    )
    return {
        "workflow": workflow_summary,
        "program_runtime": program_runtime_summary,
        "plan": plan_summary,
        "plan_dry_run": plan_dry_run,
        "plan_dry_run_diff": _plan_dry_run_diff(plan, plan_dry_run),
        "plan_dry_run_source_preview": (
            industrial_candidate_source_preview_summary(
                panel,
                plan=_mapping(plan_dry_run.get("plan")),
                candidates=plan_dry_run_candidates,
                selected_candidate_id=plan_dry_run_selected_candidate_id,
                candidate_required=False,
            )
            if plan_dry_run
            else {}
        ),
        "run": run_summary,
        "diagnostics": _diagnostics_summary(
            run,
            extra_diagnostics=_panel_persistence_diagnostics(panel),
        ),
        "evidence": evidence_summary,
        "markup_refs": markup_summary,
        "review_candidates": review_candidates,
        "candidate_source_preview": industrial_candidate_source_preview_summary(
            panel,
            plan=plan,
            run=run,
            candidates=review_candidates,
            selected_candidate_id=selected_candidate_id,
        ),
        "candidate_evidence": candidate_evidence,
        "review_preflight": review_preflight,
        "review_preflight_diagnostics": review_preflight_diagnostics,
        "review_draft": review_summary,
        "promotion_patch": promotion_summary,
        "canonical_evidence": canonical_evidence,
        "export_draft": export_summary,
        "export_readiness": export_readiness,
        "collection_manifest": _collection_summary(collection),
    }


def synchronize_industrial_candidate_focus_from_canonical(
    panel: object,
    *,
    snapshot: Mapping[str, Any] | None = None,
) -> bool:
    """Apply Canvas selection to presentation focus from an explicit UI path."""
    current_snapshot = dict(snapshot or industrial_workspace_snapshot(panel))
    canonical_evidence = _mapping(current_snapshot.get("canonical_evidence"))
    review_candidates = _mapping(current_snapshot.get("review_candidates"))
    selected_candidate_id = str(
        getattr(panel, "industrial_cv_selected_review_candidate_id", "") or ""
    ).strip()
    canonical_focus_key = (
        "{kind}:{target}:{candidate}:{run}:{package}".format(
            kind=str(canonical_evidence.get("target_kind") or "").strip(),
            target=str(canonical_evidence.get("target_ref") or "").strip(),
            candidate=str(canonical_evidence.get("markup_candidate_id") or "").strip(),
            run=str(canonical_evidence.get("run_id") or "").strip(),
            package=str(canonical_evidence.get("markup_refs_ref") or "").strip(),
        )
        if str(canonical_evidence.get("selection_source") or "").strip() == "selection"
        and str(canonical_evidence.get("target_ref") or "").strip()
        else ""
    )
    previous_focus_key = str(
        getattr(panel, "industrial_cv_candidate_focus_canonical_target", "") or ""
    ).strip()
    setattr(
        panel,
        "industrial_cv_candidate_focus_canonical_target",
        canonical_focus_key,
    )
    if not canonical_focus_key or canonical_focus_key == previous_focus_key:
        return False
    effective_candidate_id = industrial_review_candidate_selection_for_canonical(
        review_candidates=review_candidates,
        selected_candidate_id=selected_candidate_id,
        canonical_evidence=canonical_evidence,
    )
    if effective_candidate_id == selected_candidate_id:
        return False
    setattr(
        panel,
        "industrial_cv_selected_review_candidate_id",
        effective_candidate_id,
    )
    return True


def get_current_industrial_inputs(panel: object) -> object:
    from screen_selector.cv.industrial.dry_run import (
        resolve_industrial_input_bundle,
    )

    return resolve_industrial_input_bundle(panel)


def _verify_industrial_manual_source_from_panel(panel: object, raw_plan: object) -> None:
    from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
    from screen_selector.cv.industrial.manual_part_task import verify_manual_part_source

    if isinstance(raw_plan, IndustrialCvPlan):
        plan = raw_plan
    elif isinstance(raw_plan, Mapping):
        metadata = raw_plan.get("metadata")
        if not isinstance(metadata, Mapping) or not metadata.get("selector_source_binding"):
            return
        plan = IndustrialCvPlan.from_dict(dict(raw_plan))
    else:
        return
    if not plan.metadata.get("selector_source_binding"):
        return
    ports = getattr(panel, "context_ports", None)
    input_port = getattr(ports, "input", None)
    capture = getattr(input_port, "capture_full_image", None)
    if not callable(capture):
        raise ValueError("Industrial source binding cannot be verified.")
    verify_manual_part_source(plan, capture(panel))


_plan_dry_run_diff = build_industrial_plan_dry_run_diff


def _industrial_run_request(panel: object) -> IndustrialRunRequest:
    from screen_selector.program_mode_runtime import program_mode_projection_error
    projection_error = program_mode_projection_error(panel)
    if projection_error:
        raise RuntimeError(projection_error)
    raw_plan = _current_industrial_plan(panel)
    if raw_plan is None:
        raise ValueError("Industrial plan is missing.")
    _verify_industrial_manual_source_from_panel(panel, raw_plan)
    inputs = get_current_industrial_inputs(panel)
    store_root = getattr(panel, "industrial_cv_store_root", None) or getattr(
        panel,
        "industrial_store_root",
        None,
    )
    store_config = None
    if store_root is not None:
        store_config = IndustrialStoreConfig.create(
            store_root,
            getattr(panel, "industrial_cv_session_id", None)
            or getattr(panel, "industrial_session_id", None),
        )
    return IndustrialRunRequest(
        plan=raw_plan,
        inputs=inputs,
        run_id=_current_industrial_run_id(panel, raw_plan),
        allow_side_effect_steps=bool(
            getattr(panel, "industrial_cv_allow_side_effect_steps", False)
            or getattr(panel, "industrial_allow_side_effect_steps", False)
        ),
        store_config=store_config,
    )


def _apply_industrial_run_execution(
    panel: object,
    execution: IndustrialRunExecution,
) -> dict[str, Any]:
    if execution.stored_run is not None and execution.store_root is not None:
        _restore_industrial_stored_run_artifacts(
            panel,
            store_root=execution.store_root,
            stored_run=execution.stored_run,
        )

    clear_industrial_cv_persistence_diagnostics(panel, refresh=False)
    setattr(panel, "industrial_cv_run_result", execution.result)
    setattr(panel, "industrial_cv_run", execution.run_payload)
    refresh_industrial_cv_workspace(panel)
    return dict(execution.run_payload)


def run_industrial_cv_plan(panel: object) -> dict[str, Any]:
    request = _industrial_run_request(panel)
    _clear_industrial_current_run_state(panel)
    return _apply_industrial_run_execution(
        panel,
        execute_industrial_run_request(request),
    )


def _apply_loaded_industrial_run(
    panel: object,
    loaded: IndustrialLoadedRun,
) -> dict[str, Any]:
    _clear_industrial_current_run_state(panel)
    setattr(panel, "industrial_cv_plan", loaded.plan)
    setattr(panel, "industrial_cv_run", loaded.run)
    setattr(panel, "industrial_cv_stored_run", loaded.stored_run)
    setattr(panel, "industrial_cv_markup_refs", loaded.markup_refs)
    setattr(
        panel,
        "industrial_cv_markup_refs_ref",
        loaded.stored_run.get("markup_refs_ref", ""),
    )
    setattr(panel, "industrial_cv_review_decision", loaded.review)
    setattr(panel, "industrial_cv_review_audit_result", loaded.review_audit)
    setattr(
        panel, "industrial_cv_markup_promotion_audit_result", loaded.promotion_audit
    )
    setattr(panel, "industrial_cv_markup_promotion_result", loaded.promotion_result)
    setattr(panel, "industrial_cv_export_manifest", loaded.export)
    setattr(panel, "industrial_cv_collection_manifest", loaded.collection)
    clear_industrial_cv_persistence_diagnostics(panel, refresh=False)
    refresh_industrial_cv_workspace(panel)
    return dict(loaded.run)


def load_latest_industrial_cv_run(panel: object) -> dict[str, Any]:
    store_root, session_id = _industrial_store_config(
        panel,
        operation="load latest run",
    )
    loaded = load_latest_industrial_run_state(
        IndustrialStoreConfig.create(store_root, session_id)
    )
    return _apply_loaded_industrial_run(panel, loaded)


def record_industrial_cv_load_latest_error(
    panel: object,
    exc: Exception,
) -> dict[str, Any]:
    diagnostic = _load_latest_diagnostic_from_exception(panel, exc)
    _clear_industrial_current_run_state(panel, clear_plan=True)
    _append_industrial_workspace_diagnostic(panel, diagnostic)
    setattr(panel, "industrial_cv_last_load_latest_error", diagnostic)
    logger.error(
        "industrial.workspace.load_latest_failed code=%s required=%s found=%s "
        "safe_action=%s",
        diagnostic.get("code"),
        diagnostic.get("required"),
        diagnostic.get("found"),
        diagnostic.get("safe_action"),
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    refresh_industrial_cv_workspace(panel)
    return diagnostic


def record_industrial_cv_persistence_error(
    panel: object,
    exc: Exception,
    *,
    parent: QWidget | None = None,
) -> dict[str, Any]:
    diagnostic = _persistence_diagnostic_from_exception(exc)
    _append_industrial_workspace_diagnostic(panel, diagnostic)
    setattr(panel, "industrial_cv_last_persistence_error", diagnostic)
    logger.error(
        "industrial.workspace.persistence_failed code=%s plan_id=%s run_id=%s "
        "required=%s found=%s safe_action=%s",
        diagnostic.get("code"),
        diagnostic.get("plan_id"),
        diagnostic.get("run_id"),
        diagnostic.get("required"),
        diagnostic.get("found"),
        diagnostic.get("safe_action"),
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    notifications.warning(
        parent,
        QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "Industrial persistence failed",
        ),
        QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "Industrial CV run was not persisted.\n"
            "code={code}\n"
            "message={message}\n"
            "safe_action={safe_action}\n"
            "The run was not added to the Industrial manifest.",
        ).format(
            code=diagnostic.get("code") or "persistence_failed",
            message=diagnostic.get("message") or str(exc),
            safe_action=diagnostic.get("safe_action") or "missing",
        ),
    )
    refresh_industrial_cv_workspace(panel)
    return diagnostic


def clear_industrial_cv_persistence_diagnostics(
    panel: object,
    *,
    refresh: bool = True,
) -> None:
    setattr(panel, "industrial_cv_persistence_diagnostics", [])
    setattr(panel, "industrial_cv_last_persistence_error", {})
    setattr(panel, "industrial_cv_last_load_latest_error", {})
    if refresh:
        refresh_industrial_cv_workspace(panel)


def _clear_industrial_current_run_state(
    panel: object,
    *,
    clear_plan: bool = False,
) -> None:
    if clear_plan:
        setattr(panel, "industrial_cv_plan", {})
        setattr(panel, "industrial_plan", {})
    setattr(panel, "industrial_cv_run", {})
    setattr(panel, "industrial_cv_run_result", None)
    setattr(panel, "industrial_cv_stored_run", {})
    setattr(panel, "industrial_cv_markup_refs", {})
    setattr(panel, "industrial_cv_markup_refs_ref", "")
    _clear_industrial_review_export_collection_state(panel)


def _clear_industrial_review_export_collection_state(panel: object) -> None:
    setattr(panel, "industrial_cv_review_draft", {})
    setattr(panel, "industrial_cv_review_decision", {})
    setattr(panel, "industrial_cv_review_audit_result", {})
    setattr(panel, "industrial_cv_export_draft", {})
    setattr(panel, "industrial_cv_export_manifest", {})
    setattr(panel, "industrial_cv_collection_manifest", {})
    setattr(panel, "industrial_cv_markup_promotion_patch", {})
    setattr(panel, "industrial_cv_markup_promotion_result", {})
    setattr(panel, "industrial_cv_promotion_audit_context", {})
    setattr(panel, "industrial_cv_markup_promotion_audit_result", {})


def prepare_industrial_cv_review_decision_from_panel(
    panel: object,
    *,
    decision: str,
    candidate_id: str = "",
) -> dict[str, Any]:
    selected_candidate_id = str(
        candidate_id
        or getattr(panel, "industrial_cv_selected_review_candidate_id", "")
        or ""
    ).strip()
    if selected_candidate_id:
        setattr(
            panel,
            "industrial_cv_selected_review_candidate_id",
            selected_candidate_id,
        )
    _ensure_industrial_core_capability(
        "candidate_decision_ready",
        "Industrial candidate decision",
    )
    run_payload = _current_industrial_run(panel)
    draft = build_industrial_review_decision_draft(
        snapshot=industrial_workspace_snapshot(panel),
        run_payload=run_payload,
        decision=decision,
        selected_candidate_id=selected_candidate_id,
        workflow_status=_workflow_summary(),
    )
    setattr(panel, "industrial_cv_review_draft", draft)
    refresh_industrial_cv_workspace(panel)
    return draft


def _persist_industrial_candidate_decision(
    panel: object,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    config = _optional_industrial_store_config(panel)
    if config is None:
        raise ValueError(
            "Industrial candidate decision requires configured store_root and "
            "session_id."
        )
    root, session_id = config
    from screen_selector.cv.industrial.domain.review import (
        IndustrialReviewDecision,
    )
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    store = IndustrialCvRunStore.at(root, session_id=session_id)
    persisted = store.append_review_decision(
        IndustrialReviewDecision.from_dict(dict(payload))
    )
    return persisted.to_dict()


def prepare_industrial_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    _verify_industrial_manual_source_from_panel(panel, _current_industrial_plan(panel))
    run_payload = _current_industrial_run(panel)
    if not str(run_payload.get("run_id") or "").strip():
        persisted = _load_persisted_industrial_markup_state(panel)
        run_payload = dict(persisted.get("run") or run_payload)
    if not str(run_payload.get("run_id") or "").strip():
        raise ValueError(
            "Industrial run is required before drafting canonical markup apply."
        )
    review = _accepted_industrial_review_for_promotion(panel)
    _ensure_promotion_review_matches_current_context(panel, run_payload, review)
    candidate_id = str(review.get("markup_candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError(
            "Industrial canonical markup apply requires candidate markup_candidate_id."
        )
    operation = (
        str(
            getattr(panel, "industrial_cv_canonical_apply_operation", "create")
            or "create"
        )
        .strip()
        .lower()
    )
    if operation not in {"create", "update"}:
        raise ValueError(
            f"Industrial canonical markup apply operation is invalid: {operation!r}."
        )
    expected_target_revision = ""
    if operation == "update":
        from screen_selector.cv.candidate_to_markup import (
            canonical_markup_target_revision,
        )

        selected_kind, target_ref = _selected_industrial_markup_target(panel)
        if not target_ref:
            raise ValueError(
                "Industrial canonical markup update requires a selected canonical "
                "element or feature."
            )
        selected_target = _lookup_industrial_canvas_target(
            panel,
            target_kind=selected_kind,
            target_ref=target_ref,
        )
        if selected_target is None:
            raise ValueError(
                "Industrial canonical markup update selected target is unavailable."
            )
        expected_target_revision = canonical_markup_target_revision(selected_target)
    else:
        target_ref = _promotion_target_ref(candidate_id)
    outcome = IndustrialCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.industrial.prepare_markup_promotion_patch",
            payload={
                "plan": _current_industrial_plan_for_provider(panel),
                "run": _current_industrial_run_for_provider(panel),
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "target_ref": target_ref,
                "operation": operation,
                "expected_target_revision": expected_target_revision,
            },
        )
    )
    payload = dict(outcome.payload or {})
    patch = dict(payload.get("promotion_patch") or {})
    if not patch:
        diagnostics = list(outcome.diagnostics or ())
        diagnostic = diagnostics[0] if diagnostics else {}
        raise ValueError(
            str(
                diagnostic.get("message")
                or "Industrial agent did not return a canonical markup apply draft."
            )
        )
    _attach_persisted_industrial_markup_refs_to_patch(panel, patch)
    _attach_industrial_task_spec_context_to_patch(panel, patch)
    setattr(panel, "industrial_cv_promotion_audit_context", {})
    setattr(panel, "industrial_cv_markup_promotion_audit_result", {})
    setattr(panel, "industrial_cv_markup_promotion_patch", patch)
    setattr(
        panel,
        "industrial_cv_markup_promotion_patch_outcome",
        _agent_outcome_payload(outcome),
    )
    refresh_industrial_cv_workspace(panel)
    return patch


def apply_industrial_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    _ensure_industrial_core_capability(
        "canonical_markup_apply_ready",
        "Industrial canonical markup apply",
    )
    _verify_industrial_manual_source_from_panel(panel, _current_industrial_plan(panel))
    patch = _current_industrial_promotion_patch(panel)
    if not patch:
        raise ValueError(
            "Industrial canonical markup apply draft is required before applying."
        )
    review = _accepted_industrial_review_for_promotion(panel)
    _ensure_promotion_review_matches_current_context(
        panel,
        _current_industrial_run(panel),
        review,
    )
    pending_audit = _promotion_audit_context(panel)
    setattr(panel, "industrial_cv_promotion_audit_context", {})
    audit = _ensure_industrial_promotion_audit_context(
        panel,
        patch=patch,
        review=review,
        audit_context=pending_audit,
    )
    _validate_industrial_promotion_patch_for_apply(panel, dict(patch), review)
    _ensure_industrial_apply_preview_mode_catalog(panel, patch)
    _ensure_industrial_apply_preview_evidence_health(panel, patch)
    canvas = _canvas_controller_for_promotion(panel)
    apply_preview = _industrial_apply_preview_summary(
        patch,
        panel=panel,
        canvas=canvas,
    )
    _ensure_industrial_apply_preview_ready(
        panel,
        patch,
        preview=apply_preview,
    )
    current_run_id = str(
        _current_industrial_run(panel).get("run_id") or review.get("run_id") or ""
    )
    workflow_status = _workflow_summary()
    audit_store_config = _optional_industrial_store_config(panel)

    def publish_audit(payload: dict[str, Any]) -> None:
        setattr(panel, "industrial_cv_markup_promotion_audit_result", payload)

    result = execute_industrial_canonical_apply(
        patch=patch,
        review=review,
        audit_context=audit,
        workflow_status=workflow_status,
        current_run_id=current_run_id,
        markup_refs_ref=_promotion_patch_markup_refs_ref(patch),
        canvas=canvas,
        apply_preview=apply_preview,
        audit_store_config=audit_store_config,
        refresh_target=lambda target_kind, target_ref: _refresh_after_promotion_apply(
            panel,
            target_kind=target_kind,
            target_ref=target_ref,
        ),
        publish_audit=publish_audit,
    )
    audit_result = dict(result.get("audit") or {})
    setattr(panel, "industrial_cv_markup_promotion_result", result)
    setattr(panel, "industrial_cv_markup_promotion_audit_result", audit_result)
    setattr(panel, "industrial_cv_markup_promotion_patch", None)
    setattr(panel, "industrial_cv_promotion_audit_context", {})
    refresh_industrial_cv_workspace(panel)
    return result


def _industrial_surface_enabled(panel: object) -> bool:
    from screen_selector.cv.image_mode_policy import domain_workspace_visible
    mode = cv_app_mode_for_panel(panel, context="IndustrialCvWorkspace")
    return mode is not None and domain_workspace_visible(mode, AppMode.INDUSTRIAL)


def _terminal_export_types(
    plan: object,
    run: object,
    export: object,
) -> list[str]:
    values: list[str] = []
    for action in _action_payloads(_to_mapping(plan)):
        for step in _step_payloads(action):
            step_type = str(step.get("step_type") or step.get("type") or "").strip()
            params = _mapping(step.get("params"))
            if step_type == "export_vector":
                values.append(str(params.get("format") or "svg"))
            elif step_type == "export_gcode_basic":
                values.append("gcode_basic")
    for output in _mapping(_to_mapping(run).get("outputs")).values():
        if not isinstance(output, Mapping):
            continue
        for artifact in _mapping(output.get("artifacts")).values():
            if isinstance(artifact, Mapping):
                _append_artifact_export_type(values, artifact)
    for artifact in list(_to_mapping(export).get("artifacts") or []):
        if isinstance(artifact, Mapping):
            _append_artifact_export_type(values, artifact)
    return sorted(dict.fromkeys(item for item in values if item))


def _action_payloads(plan_payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [
        item
        for item in list(plan_payload.get("actions") or [])
        if isinstance(item, Mapping)
    ]


def _step_payloads(action_payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [
        item
        for item in list(action_payload.get("steps") or [])
        if isinstance(item, Mapping)
    ]


def _append_artifact_export_type(
    values: list[str],
    artifact: Mapping[str, Any],
) -> None:
    fmt = str(artifact.get("format") or "").strip()
    dialect = str(artifact.get("dialect") or "").strip()
    if fmt == "gcode" and dialect:
        values.append(dialect)
    elif fmt:
        values.append(fmt)


def _export_readiness_summary(
    export: Mapping[str, Any],
    markup: Mapping[str, Any],
    review: Mapping[str, Any],
    terminal_export_types: list[str],
    workflow: Mapping[str, Any],
    canonical_evidence: Mapping[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    workflow_ready = bool(workflow.get("workflow_ready", True))
    evidence_reasons = _canonical_evidence_export_readiness_reasons(canonical_evidence)
    if not export.get("available"):
        if terminal_export_types:
            reasons.append("export_draft_missing")
            reasons.extend(evidence_reasons)
            if bool(review.get("workflow_bypass")):
                reasons.append("review_workflow_bypass")
            if not workflow_ready:
                reasons.append("workflow_not_ready")
            state = "blocked"
        else:
            state = "not_requested"
        return {
            "state": state,
            "ready": False,
            "terminal_export_types": list(terminal_export_types),
            "reasons": reasons or ["no_terminal_export_steps_or_artifacts"],
        }
    if int(export.get("artifacts") or 0) <= 0:
        reasons.append("export_artifacts_missing")
    catalog = str(export.get("type_catalog_id") or "").strip()
    if not catalog:
        reasons.append("type_catalog_id_missing")
    elif catalog != "industrial":
        reasons.append("type_catalog_id_mismatch")
    if not str(export.get("markup_refs_ref") or "").strip():
        reasons.append("markup_refs_ref_missing")
    if (
        bool(export.get("review_required", True))
        and int(export.get("review_ref_count") or 0) <= 0
    ):
        if str(review.get("decision") or "").strip().lower() == "accepted":
            reasons.append("accepted_review_ref_missing")
        else:
            reasons.append("accepted_review_missing")
    if _mapping(review.get("review_target")).get("error"):
        reasons.append("review_target_invalid")
    if bool(review.get("workflow_bypass")):
        reasons.append("review_workflow_bypass")
    if bool(export.get("workflow_bypass")):
        reasons.append("export_workflow_bypass")
    if str(markup.get("type_catalog_id") or "industrial") != "industrial":
        reasons.append("markup_type_catalog_mismatch")
    reasons.extend(evidence_reasons)
    if not workflow_ready:
        reasons.append("workflow_not_ready")
    return {
        "state": "ready" if not reasons else "blocked",
        "ready": not reasons,
        "terminal_export_types": list(terminal_export_types),
        "canonical_evidence_available": bool(canonical_evidence.get("available")),
        "canonical_evidence_health": str(
            canonical_evidence.get("artifact_health") or "unknown"
        ),
        "canonical_evidence_health_reason": str(
            canonical_evidence.get("artifact_health_reason") or "unknown"
        ),
        "canonical_evidence_issue_total": _canonical_evidence_non_negative_int(
            canonical_evidence.get("artifact_issue_total")
        ),
        "reasons": reasons,
    }


def _canonical_evidence_export_readiness_reasons(
    canonical_evidence: Mapping[str, Any],
) -> list[str]:
    if not canonical_evidence.get("available"):
        return []
    health = str(canonical_evidence.get("artifact_health") or "").strip()
    if health not in {"warning", "blocked"}:
        return []
    return [f"canonical_evidence_artifact_health_{health}"]


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _compact_json(value: object) -> str:
    return json.dumps(
        dict(_mapping(value)),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )


def _restore_industrial_stored_run_artifacts(
    panel: object,
    *,
    store_root: object,
    stored_run: Mapping[str, Any],
) -> None:
    stored_payload = dict(stored_run)
    setattr(panel, "industrial_cv_stored_run", stored_payload)
    markup_refs_ref = str(stored_payload.get("markup_refs_ref") or "").strip()
    if not markup_refs_ref:
        return
    markup_payload = _read_industrial_markup_refs_for_stored_run(
        Path(store_root),
        stored_payload,
        expected_run_id=str(stored_payload.get("run_id") or ""),
    )
    setattr(panel, "industrial_cv_markup_refs_ref", markup_refs_ref)
    setattr(panel, "industrial_cv_markup_refs", markup_payload)


def _industrial_store_config(panel: object, *, operation: str) -> tuple[object, str]:
    root = getattr(panel, "industrial_cv_store_root", None) or getattr(
        panel,
        "industrial_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "industrial_cv_session_id", None)
        or getattr(panel, "industrial_session_id", None)
        or ""
    ).strip()
    if not root or not session_id:
        raise ValueError(f"Industrial {operation} requires store_root and session_id.")
    return root, session_id


def _industrial_run_root(store_root: Path, run_id: str) -> Path:
    """Resolve the compact run directory, retaining read compatibility for legacy data."""

    layout = IndustrialCvArtifactLayout(Path(store_root))
    compact = layout.run_dir(run_id)
    if compact.exists():
        return compact
    return layout.runs_dir / str(run_id or "")


def _current_industrial_plan(panel: object) -> object:
    return getattr(panel, "industrial_cv_plan", None) or getattr(
        panel,
        "industrial_plan",
        None,
    )


def _current_industrial_plan_for_provider(panel: object) -> object:
    from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan

    plan = _current_industrial_plan(panel)
    if plan is None:
        return None
    if isinstance(plan, IndustrialCvPlan):
        return plan
    if isinstance(plan, Mapping):
        return IndustrialCvPlan.from_dict(dict(plan))
    return plan


def _current_industrial_run(panel: object) -> dict[str, Any]:
    run = getattr(panel, "industrial_cv_run", None) or getattr(
        panel,
        "industrial_run",
        None,
    )
    payload = _to_mapping(run)
    return dict(payload)


def _current_industrial_run_for_provider(panel: object) -> object:
    from screen_selector.cv.industrial.domain.runs import IndustrialCvRun

    run = getattr(panel, "industrial_cv_run", None) or getattr(
        panel,
        "industrial_run",
        None,
    )
    if run is None:
        return None
    if isinstance(run, IndustrialCvRun):
        return run
    if isinstance(run, Mapping):
        return IndustrialCvRun.from_dict(dict(run))
    return run


def _current_industrial_run_id(panel: object, plan: object) -> str:
    explicit = str(
        getattr(panel, "industrial_cv_run_id", None)
        or getattr(panel, "industrial_run_id", None)
        or ""
    ).strip()
    if explicit:
        return explicit
    plan_id = str(
        getattr(plan, "plan_id", "")
        or (_mapping(plan).get("plan_id") if isinstance(plan, Mapping) else "")
        or "plan"
    )
    return (
        f"industrial_{_safe_run_component(plan_id)}_"
        f"{_safe_run_component(_utc_stamp())}_{uuid4().hex[:12]}"
    )


def _current_industrial_promotion_patch(panel: object) -> dict[str, Any]:
    return _to_mapping(
        getattr(panel, "industrial_cv_markup_promotion_patch", None)
        or getattr(panel, "industrial_markup_promotion_patch", None)
    )


def _promotion_patch_element_id(patch: Mapping[str, Any]) -> str:
    target_kind, target_ref = _promotion_patch_target_identity(patch)
    return target_ref if target_kind == "element" else ""


def _promotion_patch_target_identity(
    patch: Mapping[str, Any],
) -> tuple[str, str]:
    target_kind = str(patch.get("target_kind") or "").strip()
    target_ref = str(patch.get("target_ref") or "").strip()
    if target_kind or target_ref:
        if target_kind not in {"element", "feature"} or not target_ref:
            raise ValueError(
                "Industrial canonical markup apply target_kind and target_ref "
                "must identify an element or feature."
            )
        return target_kind, target_ref
    elements = [
        item
        for item in list(patch.get("gui_elements") or [])
        if isinstance(item, Mapping)
    ]
    if not elements:
        return "", ""
    return "element", str(elements[0].get("id") or "").strip()


def _promotion_patch_markup_refs_ref(patch: Mapping[str, Any]) -> str:
    properties = _promotion_patch_target_properties(patch)
    return str(
        patch.get("markup_refs_ref")
        or properties.get("markup_refs_ref")
        or properties.get("mode_package_ref")
        or ""
    ).strip()


def _industrial_promotion_evidence_ref(
    panel: object,
    *,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
    run: Mapping[str, Any],
) -> str:
    properties = _promotion_patch_target_properties(patch)
    source_artifact_ref = str(properties.get("source_artifact_ref") or "").strip()
    if source_artifact_ref:
        return source_artifact_ref
    patch_markup_refs_ref = _promotion_patch_markup_refs_ref(patch)
    if patch_markup_refs_ref:
        return patch_markup_refs_ref
    run_ref = _current_industrial_run_ref_for_context(panel, run)
    current_markup_refs_ref = _current_industrial_markup_refs_ref_for_context(
        panel,
        run,
        run_ref,
    )
    review_markup_refs_ref = _review_markup_refs_ref_for_context(
        review,
        run_ref=run_ref,
        current_markup_refs_ref=current_markup_refs_ref,
    )
    return str(
        review_markup_refs_ref
        or review.get("artifact_ref")
        or current_markup_refs_ref
        or ""
    ).strip()


def _promotion_audit_context(panel: object) -> dict[str, Any]:
    return _to_mapping(
        getattr(panel, "industrial_cv_promotion_audit_context", None)
        or getattr(panel, "industrial_promotion_audit_context", None)
    )


def _ensure_industrial_promotion_audit_context(
    panel: object,
    *,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
    audit_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    audit = (
        dict(audit_context)
        if audit_context is not None
        else _promotion_audit_context(panel)
    )
    if not audit:
        raise ValueError("Industrial canonical markup apply confirmation is required.")
    if str(audit.get("schema_version") or "").strip() != (
        "industrial-promotion-audit.v1"
    ):
        raise ValueError(
            "Industrial canonical markup apply confirmation schema_version must be "
            "industrial-promotion-audit.v1."
        )
    if not bool(audit.get("confirmed")):
        raise ValueError(
            "Industrial canonical markup apply confirmation is not confirmed."
        )
    actor = str(
        audit.get("operator_id") or audit.get("actor") or audit.get("caller") or ""
    ).strip()
    if not actor:
        raise ValueError(
            "Industrial canonical markup apply confirmation actor is required."
        )
    if not str(audit.get("confirmed_at") or "").strip():
        raise ValueError(
            "Industrial canonical markup apply confirmation timestamp is required."
        )
    if not str(audit.get("confirmation_id") or "").strip():
        raise ValueError(
            "Industrial canonical markup apply confirmation_id is required."
        )

    expected_revision = _industrial_review_context_revision(panel)
    _require_promotion_audit_value(
        audit,
        "context_revision",
        expected_revision,
        "context_revision",
    )
    _require_promotion_audit_value(
        audit,
        "patch_revision",
        promotion_patch_revision(patch),
        "patch_revision",
    )
    target_kind, target_ref = _promotion_patch_target_identity(patch)
    _require_promotion_audit_value(
        audit,
        "target_kind",
        target_kind,
        "target_kind",
    )
    _require_promotion_audit_value(
        audit,
        "target_ref",
        target_ref,
        "target_ref",
    )
    _require_promotion_audit_value(
        audit,
        "operation",
        str(patch.get("operation") or "create").strip(),
        "operation",
    )
    expected_target_revision = str(patch.get("expected_target_revision") or "").strip()
    if str(patch.get("operation") or "create").strip() == "update":
        _require_promotion_audit_value(
            audit,
            "expected_target_revision",
            expected_target_revision,
            "expected_target_revision",
        )
    elif str(audit.get("expected_target_revision") or "").strip():
        raise ValueError(
            "Industrial canonical markup create confirmation must not carry "
            "expected_target_revision."
        )
    _require_promotion_audit_value(
        audit,
        "candidate_id",
        str(
            patch.get("markup_candidate_id") or review.get("markup_candidate_id") or ""
        ).strip(),
        "candidate_id",
    )
    _require_promotion_audit_value(
        audit,
        "decision_id",
        str(patch.get("decision_id") or review.get("decision_id") or "").strip(),
        "decision_id",
    )
    _require_promotion_audit_value(
        audit,
        "run_id",
        str(
            _current_industrial_run(panel).get("run_id") or review.get("run_id") or ""
        ).strip(),
        "run_id",
    )
    _require_promotion_audit_value(
        audit,
        "plan_id",
        str(
            _current_industrial_run(panel).get("plan_id")
            or _review_context_value(review, "plan_id")
            or ""
        ).strip(),
        "plan_id",
    )
    _require_promotion_audit_value(
        audit,
        "markup_refs_ref",
        (
            _promotion_patch_markup_refs_ref(patch)
            or _review_markup_refs_ref_for_context(
                review,
                run_ref=_current_industrial_run_ref_for_context(
                    panel,
                    _current_industrial_run(panel),
                ),
                current_markup_refs_ref=_current_industrial_markup_refs_ref_for_context(
                    panel,
                    _current_industrial_run(panel),
                    _current_industrial_run_ref_for_context(
                        panel,
                        _current_industrial_run(panel),
                    ),
                ),
            )
        ),
        "markup_refs_ref",
    )
    _require_promotion_audit_value(
        audit,
        "evidence_ref",
        _industrial_promotion_evidence_ref(
            panel,
            patch=patch,
            review=review,
            run=_current_industrial_run(panel),
        ),
        "evidence_ref",
    )
    return dict(audit)


def _require_promotion_audit_value(
    audit: Mapping[str, Any],
    key: str,
    expected: str,
    label: str,
) -> None:
    expected_value = str(expected or "").strip()
    actual_value = str(audit.get(key) or "").strip()
    if not expected_value:
        raise ValueError(
            f"Industrial canonical markup apply audit {label} is required."
        )
    if not actual_value:
        raise ValueError(
            f"Industrial canonical markup apply audit {label} is required."
        )
    if actual_value != expected_value:
        raise ValueError(
            f"Industrial canonical markup apply audit {label} mismatch: "
            f"expected {expected_value!r}, got {actual_value!r}."
        )


def _optional_industrial_store_config(panel: object) -> tuple[object, str] | None:
    root = getattr(panel, "industrial_cv_store_root", None) or getattr(
        panel,
        "industrial_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "industrial_cv_session_id", None)
        or getattr(panel, "industrial_session_id", None)
        or ""
    ).strip()
    if not root and not session_id:
        return None
    if not root or not session_id:
        raise ValueError(
            "Industrial canonical markup apply audit persistence requires store_root "
            "and session_id."
        )
    return root, session_id


def _candidate_feature_locations(canvas: object, feature_id: str) -> list[str]:
    locations: list[str] = []
    feature_controller = getattr(canvas, "feature_controller", None)
    for label, owner, attr in (
        ("canvas.features_map", canvas, "features_map"),
        ("canvas.features_cache", canvas, "features_cache"),
        ("feature_controller.features_cache", feature_controller, "features_cache"),
    ):
        mapping = getattr(owner, attr, None) if owner is not None else None
        if isinstance(mapping, Mapping) and feature_id in mapping:
            locations.append(label)
    return locations


def _accepted_industrial_review_for_promotion(panel: object) -> dict[str, Any]:
    review = _to_mapping(
        getattr(panel, "industrial_cv_review_decision", None)
        or getattr(panel, "industrial_review_decision", None)
    )
    draft = _to_mapping(
        getattr(panel, "industrial_cv_review_draft", None)
        or getattr(panel, "industrial_review_draft", None)
    )
    if not review:
        persisted = _load_persisted_industrial_markup_state(panel)
        review = _to_mapping(persisted.get("review"))
    if not review and draft:
        raise ValueError(
            "Industrial canonical markup apply requires an accepted "
            "candidate decision; decision drafts are not accepted decisions."
        )
    if not review:
        raise ValueError(
            "Industrial accepted candidate decision is required for "
            "canonical markup apply."
        )
    if str(review.get("decision") or "").strip().lower() != "accepted":
        raise ValueError(
            "Industrial canonical markup apply requires an accepted "
            "candidate decision."
        )
    return dict(review)


def _ensure_promotion_review_matches_current_context(
    panel: object,
    run_payload: Mapping[str, Any],
    review: Mapping[str, Any],
) -> None:
    workflow_ready = bool(_workflow_summary().get("workflow_ready"))
    current_run_id = str(run_payload.get("run_id") or "").strip()
    review_run_id = str(review.get("run_id") or "").strip()
    if not review_run_id:
        raise ValueError("Industrial candidate decision is missing run_id.")
    if current_run_id and review_run_id != current_run_id:
        raise ValueError(
            "Industrial candidate decision run_id mismatch: "
            f"expected {current_run_id!r}, got {review_run_id!r}."
        )

    current_run_ref = _current_industrial_run_ref_for_context(panel, run_payload)
    review_run_ref = str(review.get("run_ref") or "").strip()
    if current_run_ref and review_run_ref and review_run_ref != current_run_ref:
        raise ValueError(
            "Industrial candidate decision run_ref mismatch: "
            f"expected {current_run_ref!r}, got {review_run_ref!r}."
        )

    current_plan_id = str(run_payload.get("plan_id") or "").strip()
    review_plan_id = _review_context_value(review, "plan_id")
    if current_plan_id and review_plan_id and review_plan_id != current_plan_id:
        raise ValueError(
            "Industrial candidate decision plan_id mismatch: "
            f"expected {current_plan_id!r}, got {review_plan_id!r}."
        )
    if workflow_ready and current_plan_id and not review_plan_id:
        raise ValueError("Industrial candidate decision plan_id is required.")

    current_markup_refs_ref = _current_industrial_markup_refs_ref_for_context(
        panel,
        run_payload,
        current_run_ref,
    )
    review_markup_refs_ref = _review_markup_refs_ref_for_context(
        review,
        run_ref=current_run_ref,
        current_markup_refs_ref=current_markup_refs_ref,
    )
    if (
        current_markup_refs_ref
        and review_markup_refs_ref
        and review_markup_refs_ref != current_markup_refs_ref
    ):
        raise ValueError(
            "Industrial candidate decision markup_refs_ref mismatch: "
            f"expected {current_markup_refs_ref!r}, got {review_markup_refs_ref!r}."
        )
    if workflow_ready and current_markup_refs_ref and not review_markup_refs_ref:
        raise ValueError("Industrial candidate decision markup_refs_ref is required.")

    review_context_revision = _review_context_value(review, "context_revision")
    if workflow_ready and not review_context_revision:
        raise ValueError("Industrial candidate decision context_revision is required.")
    if workflow_ready and review_context_revision:
        expected_context_revision, revision_error = (
            _industrial_review_context_revision_status(panel)
        )
        if revision_error:
            raise ValueError(
                "Industrial canonical markup apply context_revision is unavailable: "
                f"{revision_error}"
            )
        if (
            expected_context_revision
            and review_context_revision != expected_context_revision
        ):
            raise ValueError(
                "Industrial candidate decision context_revision mismatch: "
                f"expected {expected_context_revision!r}, "
                f"got {review_context_revision!r}."
            )


def _current_industrial_run_ref_for_context(
    panel: object,
    run_payload: Mapping[str, Any],
) -> str:
    stored_run = _to_mapping(
        getattr(panel, "industrial_cv_stored_run", None)
        or getattr(panel, "industrial_stored_run", None)
    )
    return (
        str(
            run_payload.get("run_ref")
            or stored_run.get("run_ref")
            or getattr(panel, "industrial_cv_run_ref", "")
            or getattr(panel, "industrial_run_ref", "")
            or ""
        )
        .replace("\\", "/")
        .strip()
    )


def _current_industrial_markup_refs_ref_for_context(
    panel: object,
    run_payload: Mapping[str, Any],
    run_ref: str,
) -> str:
    artifact_refs = _mapping(run_payload.get("artifact_refs"))
    ref = str(
        getattr(panel, "industrial_cv_markup_refs_ref", None)
        or getattr(panel, "industrial_markup_refs_ref", None)
        or artifact_refs.get("markup_refs")
        or ""
    ).strip()
    return _normalize_industrial_context_artifact_ref(ref, run_ref=run_ref)


def _review_context_value(review: Mapping[str, Any], key: str) -> str:
    metadata = _mapping(review.get("metadata"))
    audit = _mapping(metadata.get("audit"))
    return str(metadata.get(key) or audit.get(key) or review.get(key) or "").strip()


def _review_markup_refs_ref_for_context(
    review: Mapping[str, Any],
    *,
    run_ref: str,
    current_markup_refs_ref: str,
) -> str:
    ref = _review_context_value(review, "markup_refs_ref")
    normalized = _normalize_industrial_context_artifact_ref(ref, run_ref=run_ref)
    if normalized:
        return normalized
    artifact_ref = _normalize_industrial_context_artifact_ref(
        str(review.get("artifact_ref") or ""),
        run_ref=run_ref,
    )
    if artifact_ref and artifact_ref == current_markup_refs_ref:
        return artifact_ref
    return ""


def _normalize_industrial_context_artifact_ref(ref: object, *, run_ref: str) -> str:
    normalized = str(ref or "").replace("\\", "/").strip()
    if not normalized:
        return ""
    if normalized.startswith("/") or Path(normalized).is_absolute():
        raise ValueError(
            f"Industrial canonical markup apply artifact ref must be relative: {normalized}"
        )
    if normalized.startswith("runs/") or not run_ref:
        return posixpath.normpath(normalized)
    return _root_relative_industrial_run_ref(normalized, run_ref=run_ref)


def _load_persisted_industrial_markup_state(panel: object) -> dict[str, Any]:
    root = getattr(panel, "industrial_cv_store_root", None) or getattr(
        panel,
        "industrial_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "industrial_cv_session_id", None)
        or getattr(panel, "industrial_session_id", None)
        or ""
    ).strip()
    if not root and not session_id:
        return {}
    if not root or not session_id:
        raise ValueError(
            "Industrial persisted markup requires store_root and session_id."
        )
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    store = IndustrialCvRunStore.at(root, session_id=session_id)
    manifest = store.read_manifest()
    run_refs = tuple(getattr(manifest, "run_refs", ()) or ())
    if not run_refs:
        return {}
    run_ref = str(run_refs[-1])
    run_path = store.layout.root / run_ref
    run_payload = json.loads(run_path.read_text(encoding="utf-8"))
    if not isinstance(run_payload, dict):
        raise ValueError("Stored Industrial run payload must be a JSON object.")
    metadata = dict(getattr(manifest, "metadata", {}) or {})
    refs_by_run = metadata.get("markup_refs_by_run", {})
    markup_refs_ref = ""
    if isinstance(refs_by_run, Mapping):
        markup_refs_ref = str(refs_by_run.get(run_ref) or "").strip()
    if not markup_refs_ref:
        artifact_ref = str(
            dict(run_payload.get("artifact_refs", {}) or {}).get("markup_refs") or ""
        ).strip()
        if artifact_ref:
            markup_refs_ref = str(
                (run_path.parent / artifact_ref).relative_to(store.layout.root)
            )
    markup_refs: dict[str, Any] = {}
    if markup_refs_ref:
        payload = json.loads(
            (store.layout.root / markup_refs_ref).read_text(encoding="utf-8")
        )
        if not isinstance(payload, dict):
            raise ValueError(
                "Stored Industrial markup_refs payload must be a JSON object."
            )
        markup_refs = payload
    review = _latest_industrial_review_for_run(
        store.list_review_decisions(),
        run_id=str(run_payload.get("run_id") or ""),
        run_ref=run_ref,
    )
    state = {
        "run_ref": run_ref,
        "run": run_payload,
        "markup_refs_ref": markup_refs_ref,
        "markup_refs": markup_refs,
        "review": review.to_dict() if review is not None else {},
    }
    setattr(panel, "industrial_cv_run", run_payload)
    if markup_refs:
        setattr(panel, "industrial_cv_markup_refs", markup_refs)
    if markup_refs_ref:
        setattr(panel, "industrial_cv_markup_refs_ref", markup_refs_ref)
    if review is not None:
        setattr(panel, "industrial_cv_review_decision", state["review"])
    return state


def _latest_industrial_review_for_run(
    decisions: tuple[object, ...],
    *,
    run_id: str,
    run_ref: str,
    accepted_only: bool = True,
) -> object | None:
    for decision in reversed(decisions):
        if (
            accepted_only
            and str(getattr(decision, "decision", "") or "").strip().lower()
            != "accepted"
        ):
            continue
        if str(getattr(decision, "run_id", "") or "") != run_id:
            continue
        decision_run_ref = str(getattr(decision, "run_ref", "") or "")
        if decision_run_ref and decision_run_ref != run_ref:
            continue
        if (
            accepted_only
            and not str(getattr(decision, "markup_candidate_id", "") or "").strip()
        ):
            continue
        return decision
    return None


def _latest_industrial_review_decision_audit_for_run(
    audits: tuple[object, ...],
    *,
    run_id: str,
    run_ref: str,
) -> object | None:
    for audit in reversed(audits):
        if str(getattr(audit, "run_id", "") or "") != run_id:
            continue
        audit_run_ref = str(getattr(audit, "run_ref", "") or "")
        if audit_run_ref and audit_run_ref != run_ref:
            continue
        return audit
    return None


def _persisted_industrial_review_audit_payload(audit: object) -> dict[str, Any]:
    payload = _to_mapping(audit)
    audit_id = str(payload.get("audit_id") or "").strip()
    payload["persistence"] = {
        "status": "persisted",
        "ref": f"review/audits.jsonl#{audit_id}",
    }
    return payload


def _latest_industrial_promotion_apply_audit_for_run(
    audits: tuple[object, ...],
    *,
    run_id: str,
    run_ref: str,
) -> object | None:
    for audit in reversed(audits):
        if str(getattr(audit, "run_id", "") or "") != run_id:
            continue
        audit_run_ref = str(getattr(audit, "run_ref", "") or "")
        if audit_run_ref and audit_run_ref != run_ref:
            continue
        return audit
    return None


def _persisted_industrial_promotion_audit_payload(audit: object) -> dict[str, Any]:
    payload = _to_mapping(audit)
    audit_id = str(payload.get("audit_id") or "").strip()
    payload["persistence"] = {
        "status": "persisted",
        "ref": f"promotion/apply_audits.jsonl#{audit_id}",
    }
    return payload


def _promotion_result_from_apply_audit(audit: Mapping[str, Any]) -> dict[str, Any]:
    status = str(audit.get("status") or "").strip()
    target_kind = str(audit.get("target_kind") or "").strip()
    target_ref = str(audit.get("target_ref") or "").strip()
    return {
        "schema_version": "industrial-markup-promotion.v2",
        "target_kind": target_kind,
        "target_ref": target_ref,
        "element_id": str(audit.get("element_id") or ""),
        "feature_id": str(audit.get("feature_id") or ""),
        "markup_candidate_id": str(
            audit.get("markup_candidate_id") or audit.get("candidate_id") or ""
        ),
        "decision_id": str(audit.get("decision_id") or ""),
        "applied": status == "applied",
        "audit": dict(audit),
    }


def _attach_persisted_industrial_markup_refs_to_patch(
    panel: object,
    patch: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        getattr(panel, "industrial_cv_markup_refs_ref", None)
        or getattr(panel, "industrial_markup_refs_ref", None)
        or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    for operation in list(patch.get("operations") or []):
        if not isinstance(operation, dict):
            continue
        target = operation.get("payload")
        if not isinstance(target, dict):
            raise ValueError(
                "Industrial canonical markup apply operation payload must be an object."
            )
        properties = target.setdefault("properties", {})
        if not isinstance(properties, dict):
            raise ValueError(
                "Industrial canonical markup apply draft element properties must be an object."
            )
        properties["markup_refs_ref"] = markup_refs_ref
        properties["mode_package_ref"] = markup_refs_ref


def _attach_industrial_task_spec_context_to_patch(
    panel: object,
    patch: dict[str, Any],
) -> None:
    operations = [
        item for item in list(patch.get("operations") or []) if isinstance(item, dict)
    ]
    if len(operations) != 1:
        raise ValueError(
            "Industrial task/spec context requires exactly one apply operation."
        )
    payload = operations[0].get("payload")
    if not isinstance(payload, dict):
        raise ValueError(
            "Industrial task/spec context requires an object operation payload."
        )
    properties = payload.get("properties")
    if not isinstance(properties, dict):
        raise ValueError(
            "Industrial task/spec context requires object target properties."
        )
    action_id = str(properties.get("action_id") or "").strip()
    context = _industrial_task_spec_hash_context(panel, action_id=action_id)
    if context["state"] in {"invalid", "partial"}:
        raise ValueError(
            "Industrial canonical markup apply task/spec hash context is incomplete "
            "or invalid."
        )
    if context["state"] == "missing":
        return
    properties["hash_context_state"] = context["state"]
    properties["plan_id"] = context["plan_id"]
    for key in (
        "task_card_hash",
        "pipeline_spec_hash",
        "pipeline_spec_hash_schema",
    ):
        if context[key]:
            properties[key] = context[key]


def _industrial_task_spec_hash_context(
    panel: object,
    *,
    action_id: str,
) -> dict[str, str]:
    plan = _to_mapping(_current_industrial_plan_for_provider(panel))
    metadata = _to_mapping(plan.get("metadata"))
    pipeline_hashes = _to_mapping(metadata.get("pipeline_spec_hashes"))
    task_hash_raw = str(metadata.get("task_card_hash") or "").strip()
    spec_hash_raw = str(pipeline_hashes.get(str(action_id or "")) or "").strip()
    task_hash = _industrial_authority_hash(task_hash_raw)
    spec_hash = _industrial_authority_hash(spec_hash_raw)
    schema = str(metadata.get("pipeline_spec_hash_schema") or "").strip()
    invalid = bool(
        (task_hash_raw and not task_hash)
        or (spec_hash_raw and not spec_hash)
        or (schema and schema != "industrial-pipeline-spec-hash.v1")
    )
    state = (
        "invalid"
        if invalid
        else (
            "ready"
            if task_hash and spec_hash and schema
            else "partial" if task_hash or spec_hash or schema else "missing"
        )
    )
    return {
        "state": state,
        "plan_id": str(plan.get("plan_id") or "").strip(),
        "task_card_hash": task_hash,
        "pipeline_spec_hash": spec_hash,
        "pipeline_spec_hash_schema": schema,
    }


def _industrial_authority_hash(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized.startswith("sha256:") or len(normalized) != 71:
        return ""
    try:
        int(normalized[7:], 16)
    except ValueError:
        return ""
    return normalized


def _validate_industrial_promotion_patch_for_apply(
    panel: object,
    patch: dict[str, Any],
    review: dict[str, Any],
) -> None:
    _validate_industrial_promotion_patch_authority(panel, patch, review)
    candidate_id = str(patch.get("markup_candidate_id") or "").strip()
    target_kind, target_ref = _promotion_patch_target_identity(patch)
    provider = IndustrialCvAgentProvider()
    snapshot = provider.build_snapshot(
        plan=_current_industrial_plan_for_provider(panel),
        run=_current_industrial_run_for_provider(panel),
    )
    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.industrial.prepare_markup_promotion_patch",
            expected_context_revision=str(snapshot.get("context_revision") or ""),
            payload={
                "plan": _current_industrial_plan_for_provider(panel),
                "run": _current_industrial_run_for_provider(panel),
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "target_ref": target_ref,
                "operation": str(patch.get("operation") or "create"),
                "expected_target_revision": str(
                    patch.get("expected_target_revision") or ""
                ),
            },
        )
    )
    if str(outcome.status or "") == "applied" and not outcome.diagnostics:
        expected = dict(dict(outcome.payload or {}).get("promotion_patch") or {})
        if str(expected.get("markup_candidate_id") or "") != candidate_id:
            raise ValueError(
                "Industrial canonical markup apply draft markup_candidate_id is stale."
            )
        if str(expected.get("target_kind") or "") != target_kind:
            raise ValueError(
                "Industrial canonical markup apply draft target_kind is stale."
            )
        if str(expected.get("target_ref") or "") != target_ref:
            raise ValueError(
                "Industrial canonical markup apply draft target_ref is stale."
            )
        if str(expected.get("operation") or "") != str(patch.get("operation") or ""):
            raise ValueError(
                "Industrial canonical markup apply draft operation is stale."
            )
        if str(expected.get("expected_target_revision") or "") != str(
            patch.get("expected_target_revision") or ""
        ):
            raise ValueError(
                "Industrial canonical markup apply draft target revision is stale."
            )
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(
        diagnostic.get("code") or "agent.cv.industrial.markup_promotion_invalid"
    )
    message = str(
        diagnostic.get("message")
        or "Industrial canonical markup apply draft failed validation."
    )
    raise ValueError(f"{code}: {message}")


def _validate_industrial_promotion_patch_authority(
    panel: object,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
) -> None:
    properties = _promotion_patch_target_properties(patch)
    task_spec_context = _industrial_task_spec_hash_context(
        panel,
        action_id=str(properties.get("action_id") or ""),
    )
    if task_spec_context["state"] in {"invalid", "partial"}:
        raise ValueError(
            "Industrial canonical markup apply current task/spec hash context is "
            "incomplete or invalid."
        )
    if task_spec_context["state"] != "missing":
        for key in (
            "plan_id",
            "task_card_hash",
            "pipeline_spec_hash",
            "pipeline_spec_hash_schema",
        ):
            expected_value = str(task_spec_context.get(key) or "").strip()
            if not expected_value:
                continue
            actual_value = str(properties.get(key) or "").strip()
            if actual_value != expected_value:
                raise ValueError(
                    "Industrial canonical markup apply task/spec context mismatch: "
                    f"{key}."
                )
    review_candidate_id = str(review.get("markup_candidate_id") or "").strip()
    patch_candidate_id = str(
        patch.get("markup_candidate_id") or properties.get("markup_candidate_id") or ""
    ).strip()
    if not review_candidate_id:
        raise ValueError(
            "Industrial canonical markup apply requires candidate markup_candidate_id."
        )
    if not patch_candidate_id:
        raise ValueError(
            "Industrial canonical markup apply draft markup_candidate_id is required."
        )
    if patch_candidate_id != review_candidate_id:
        raise ValueError(
            "Industrial canonical markup apply draft markup_candidate_id does not match "
            "accepted candidate decision."
        )

    patch_property_candidate_id = str(
        properties.get("markup_candidate_id") or ""
    ).strip()
    if not patch_property_candidate_id:
        raise ValueError(
            "Industrial canonical markup apply target markup_candidate_id is required."
        )
    if patch_property_candidate_id != review_candidate_id:
        raise ValueError(
            "Industrial canonical markup apply target markup_candidate_id does not "
            "match accepted candidate decision."
        )

    review_decision_id = str(review.get("decision_id") or "").strip()
    patch_decision_id = str(patch.get("decision_id") or "").strip()
    if not review_decision_id:
        raise ValueError(
            "Industrial canonical markup apply requires candidate decision_id."
        )
    if not patch_decision_id:
        raise ValueError(
            "Industrial canonical markup apply draft decision_id is required."
        )
    if patch_decision_id != review_decision_id:
        raise ValueError(
            "Industrial canonical markup apply draft decision_id does not match "
            "accepted candidate decision."
        )
    property_review = _mapping(properties.get("review"))
    property_decision_id = str(property_review.get("decision_id") or "").strip()
    if not property_decision_id:
        raise ValueError(
            "Industrial canonical markup apply target review.decision_id is required."
        )
    if property_decision_id != review_decision_id:
        raise ValueError(
            "Industrial canonical markup apply target review.decision_id does not "
            "match accepted candidate decision."
        )

    review_run_id = str(review.get("run_id") or "").strip()
    patch_run_id = str(patch.get("run_id") or properties.get("run_id") or "").strip()
    if not review_run_id:
        raise ValueError("Industrial canonical markup apply requires candidate run_id.")
    if not patch_run_id:
        raise ValueError("Industrial canonical markup apply draft run_id is required.")
    if patch_run_id != review_run_id:
        raise ValueError(
            "Industrial canonical markup apply draft run_id does not match "
            "accepted candidate decision."
        )
    current_run_id = str(_current_industrial_run(panel).get("run_id") or "").strip()
    if current_run_id and current_run_id != review_run_id:
        raise ValueError(
            "Industrial candidate decision run_id does not match current run."
        )

    expected_markup_refs_ref = str(
        getattr(panel, "industrial_cv_markup_refs_ref", None)
        or getattr(panel, "industrial_markup_refs_ref", None)
        or ""
    ).strip()
    patch_markup_refs_ref = str(
        patch.get("markup_refs_ref")
        or properties.get("markup_refs_ref")
        or properties.get("mode_package_ref")
        or ""
    ).strip()
    if expected_markup_refs_ref:
        if not patch_markup_refs_ref:
            raise ValueError(
                "Industrial canonical markup apply draft markup_refs_ref is required."
            )
        if patch_markup_refs_ref != expected_markup_refs_ref:
            raise ValueError(
                "Industrial canonical markup apply draft markup_refs_ref does not match "
                "current markup refs."
            )


def _promotion_patch_target_properties(
    patch: Mapping[str, Any],
) -> dict[str, Any]:
    operations = [
        dict(item)
        for item in list(patch.get("operations") or [])
        if isinstance(item, Mapping)
    ]
    if operations:
        if len(operations) != 1:
            raise ValueError(
                "Industrial canonical markup apply draft must contain exactly one operation."
            )
        payload = operations[0].get("payload")
        if not isinstance(payload, Mapping):
            raise ValueError(
                "Industrial canonical markup apply operation payload must be an object."
            )
        properties = payload.get("properties")
        if not isinstance(properties, Mapping):
            raise ValueError(
                "Industrial canonical markup apply target properties must be an object."
            )
        return dict(properties)
    elements = [
        dict(item)
        for item in list(patch.get("gui_elements") or [])
        if isinstance(item, Mapping)
    ]
    if len(elements) != 1:
        raise ValueError(
            "Industrial canonical markup apply draft must contain exactly one gui_element."
        )
    properties = elements[0].get("properties")
    if not isinstance(properties, Mapping):
        raise ValueError(
            "Industrial canonical markup apply draft element properties must be an object."
        )
    return dict(properties)


def _promotion_target_ref(markup_candidate_id: str) -> str:
    return f"industrial_{_safe_run_component(markup_candidate_id)}"


def _canvas_controller_for_promotion(panel: object) -> object:
    for candidate in (
        getattr(panel, "canvas_controller", None),
        getattr(panel, "canvas", None),
        getattr(getattr(panel, "mw", None), "canvas_controller", None),
        getattr(getattr(panel, "mw", None), "canvas", None),
        getattr(getattr(panel, "main_window", None), "canvas_controller", None),
        getattr(getattr(panel, "main_window", None), "canvas", None),
    ):
        if candidate is not None:
            return candidate
    raise ValueError(
        "CanvasController is required for Industrial canonical markup apply."
    )


def _promotion_preview_canvas(panel: object) -> object | None:
    try:
        return _canvas_controller_for_promotion(panel)
    except ValueError:
        return None


def _ensure_promotion_target_is_new(
    canvas: object,
    *,
    target_kind: str,
    target_ref: str,
) -> None:
    normalized = str(target_ref or "").strip()
    if not normalized:
        raise ValueError("Industrial canonical markup apply target ref is required.")
    if target_kind == "feature":
        locations = _candidate_feature_locations(canvas, normalized)
        if locations:
            raise ValueError(
                "Industrial canonical markup apply feature id already exists: "
                f"{normalized}"
            )
        return
    if target_kind != "element":
        raise ValueError(
            f"Industrial canonical markup apply target kind is unsupported: {target_kind}."
        )
    for attr in ("elements_cache", "elements_data"):
        mapping = getattr(canvas, attr, None)
        if isinstance(mapping, Mapping) and normalized in mapping:
            raise ValueError(
                f"Industrial canonical markup apply element id already exists: {normalized}"
            )
    graph_manager = getattr(canvas, "graph_manager", None)
    elements = getattr(graph_manager, "elements", None)
    if isinstance(elements, Mapping) and normalized in elements:
        raise ValueError(
            f"Industrial canonical markup apply element id already exists: {normalized}"
        )


def _refresh_after_promotion_apply(
    panel: object,
    *,
    target_kind: str,
    target_ref: str,
) -> None:
    canvas = _canvas_controller_for_promotion(panel)
    for owner in (
        canvas,
        getattr(panel, "mw", None),
        getattr(panel, "main_window", None),
    ):
        if owner is None:
            continue
        for name in (
            "refresh_elements_from_graph_manager",
            "refresh_element_tree",
            "refresh_save_profile_ui",
        ):
            callback = getattr(owner, name, None)
            if callable(callback):
                try:
                    callback()
                except TypeError:
                    callback(target_ref)
    info = getattr(
        getattr(panel, "mw", None), "info_panel_controller", None
    ) or getattr(
        getattr(panel, "main_window", None),
        "info_panel_controller",
        None,
    )
    if info is not None and target_kind == "element":
        set_selected = getattr(info, "set_selected_element", None)
        if callable(set_selected):
            set_selected(target_ref)


def _agent_outcome_payload(outcome: object) -> dict[str, Any]:
    return {
        "status": str(getattr(outcome, "status", "") or ""),
        "payload": dict(getattr(outcome, "payload", {}) or {}),
        "diagnostics": [
            dict(item)
            for item in list(getattr(outcome, "diagnostics", ()) or ())
            if isinstance(item, Mapping)
        ],
    }


def _safe_run_component(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in text
    )
    return cleaned.strip("_") or "unknown"


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _show_industrial_workspace_error(
    parent: QWidget | None,
    title: str,
    exc: Exception,
) -> None:
    logger.exception("%s: %s", title, exc)
    notifications.warning(
        parent,
        title,
        QCoreApplication.translate('IndustrialCvWorkspace', "{title}: {error}").format(
            title=title, error=_industrial_manual_error_text(exc)
        ),
    )


def _industrial_manual_error_text(exc: Exception) -> str:
    """Translate errors from the Qt-free manual task and folder boundaries."""
    source = str(exc)
    messages = {
        "Industrial part task requires captured Selector input snapshots.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial part task requires captured Selector input snapshots."),
        "Industrial part task requires image source and ROI.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial part task requires image source and ROI."),
        "Industrial source changed while capturing the selected ROI.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial source changed while capturing the selected ROI."),
        "Industrial part task currently requires a rectangular ROI.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial part task currently requires a rectangular ROI."),
        "Industrial part task requires an 8-bit color source image.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial part task requires an 8-bit color source image."),
        "Industrial part task requires pixel-aligned ROI bounds.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial part task requires pixel-aligned ROI bounds."),
        "Industrial ROI is outside the captured source image.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial ROI is outside the captured source image."),
        "Industrial source pixels changed while capturing the ROI.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial source pixels changed while capturing the ROI."),
        "Industrial part preview failed; inspect its diagnostics.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial part preview failed; inspect its diagnostics."),
        "Industrial source binding is unavailable.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial source binding is unavailable."),
        "Industrial source changed; prepare a new part task.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial source changed; prepare a new part task."),
        "Industrial source pixels changed; prepare a new part task.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial source pixels changed; prepare a new part task."),
        "Industrial evidence folder is required.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial evidence folder is required."),
        "Industrial evidence folder must be a directory.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial evidence folder must be a directory."),
        "Industrial evidence folder must be empty or contain an Industrial session.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial evidence folder must be empty or contain an Industrial session."),
        "Industrial measurement geometry requires a translation-only source transform.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial measurement geometry requires a translation-only source transform."),
        "Industrial source binding cannot be verified.":
            QCoreApplication.translate("IndustrialCvWorkspace", "Industrial source binding cannot be verified."),
    }
    return messages.get(source, source)
