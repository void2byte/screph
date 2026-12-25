from __future__ import annotations

from ui_common import notifications

import json
import logging
from pathlib import Path
import re
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, Qt, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog as QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.panel.candidate_source_preview import (
    CandidateSourcePreviewPanel,
)
from screen_selector.cv.panel.uav_canonical_evidence import (
    UavCanonicalEvidencePanel,
)
from screen_selector.cv.panel.mode_workspace_layout import mode_action_row
from screen_selector.cv.panel.uav_workspace_imports import (
    _show_uav_workspace_error,
    apply_uav_source_import,
    import_uav_calibration_file,
    import_uav_calibration_file_from_dialog,
    import_uav_source_file,
    import_uav_source_file_from_dialog,
    import_uav_source_folder,
    import_uav_source_folder_from_dialog,
    import_uav_source_spec,
    import_uav_telemetry_file,
    import_uav_telemetry_file_from_dialog,
)
from screen_selector.cv.panel.uav_workspace_presenter import (
    _artifact_refs_text,
    _calibration_text,
    _diagnostics_text,
    _evidence_text,
    _export_text,
    _mapping,
    _markup_candidate_combo_label,
    _markup_links_text,
    _plan_dry_run_diff_text,
    _plan_dry_run_temporal_text,
    _plan_dry_run_text,
    _plan_text,
    _preflight_text,
    _review_text,
    _run_text,
    _source_text,
    _telemetry_text,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.cv.uav.agent_provider import UavCvAgentProvider
from screen_selector.cv.uav.canonical_evidence import (
    _current_uav_plan,
    _lookup_uav_canvas_target,
    _selected_uav_markup_target,
    _to_mapping,
    _uav_canonical_markup_evidence_summary,
    _uav_source_image,
)
from screen_selector.cv.uav.plan_preview import (
    build_uav_plan_dry_run_diff,
    build_uav_plan_dry_run_source_preview,
    build_uav_plan_dry_run_temporal_preview,
)
from screen_selector.cv.uav.stored_run_loader import (
    latest_run_ref as _latest_run_ref,
    read_run_json_artifact as _read_run_json_artifact,
    read_run_jsonl_artifact as _read_run_jsonl_artifact,
    restored_calibration_summary as _restored_calibration_summary,
    restored_telemetry_summary as _restored_telemetry_summary,
    root_relative_run_artifact_ref as _root_relative_run_artifact_ref,
)
from screen_selector.cv.uav.workflow_status import uav_workflow_status
from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from screen_selector.cv.panel.uav_workspace_jobs import (
    UavWorkspaceJobResult,
    apply_uav_workspace_job_result,
    capture_uav_workspace_job_snapshot,
    execute_uav_workspace_job,
    uav_workspace_job_context_revision,
)

logger = logging.getLogger(__name__)


class UavCvWorkspace(QWidget):
    def __init__(self, panel: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panel = panel
        self._jobs = QtJobController(
            self,
            current_context_revision=lambda: uav_workspace_job_context_revision(
                self._panel
            ),
        )
        self._jobs.finished.connect(self._on_job_finished)
        self._jobs.idle.connect(self._on_job_idle)
        self._job_error_title = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.group = QGroupBox(
            QCoreApplication.translate("UavCvWorkspace", "UAV CV"),
            self,
        )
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

        self.source_page, self.source_page_content, source_layout = (
            create_workspace_tab(QCoreApplication.translate("UavCvWorkspace", "Source"))
        )
        self.preview_page, self.preview_page_content, preview_layout = (
            create_workspace_tab(
                QCoreApplication.translate("UavCvWorkspace", "Preset dry-run")
            )
        )
        self.apply_page, self.apply_page_content, apply_layout = create_workspace_tab(
            QCoreApplication.translate("UavCvWorkspace", "Candidate decision")
        )
        self.evidence_page, self.evidence_page_content, evidence_layout = (
            create_workspace_tab(
                QCoreApplication.translate("UavCvWorkspace", "Evidence")
            )
        )
        self._source_form = source_layout
        self._preview_form = preview_layout
        self._apply_form = apply_layout
        self._evidence_form = evidence_layout
        group_layout.addWidget(self.workspace_tabs)

        self.plan_label = QLabel(self.group)
        self.plan_dry_run_label = QLabel(self.group)
        self.plan_dry_run_diff_view = QPlainTextEdit(self.group)
        self.plan_dry_run_diff_view.setReadOnly(True)
        self.plan_dry_run_diff_view.setMaximumBlockCount(48)
        self.plan_dry_run_diff_view.setFixedHeight(92)
        self.plan_dry_run_candidate_combo = QComboBox(self.group)
        self.plan_dry_run_source_preview = CandidateSourcePreviewPanel(self.group)
        self.plan_dry_run_temporal_label = QLabel(self.group)
        self.plan_dry_run_temporal_widget = QWidget(self.group)
        temporal_preview_layout = QHBoxLayout(self.plan_dry_run_temporal_widget)
        temporal_preview_layout.setContentsMargins(0, 0, 0, 0)
        temporal_preview_layout.setSpacing(6)
        self.plan_dry_run_reference_preview = CandidateSourcePreviewPanel(
            self.plan_dry_run_temporal_widget
        )
        self.plan_dry_run_current_preview = CandidateSourcePreviewPanel(
            self.plan_dry_run_temporal_widget
        )
        temporal_preview_layout.addWidget(self.plan_dry_run_reference_preview)
        temporal_preview_layout.addWidget(self.plan_dry_run_current_preview)
        self.plan_dry_run_temporal_widget.setVisible(False)
        self.source_label = QLabel(self.group)
        self.telemetry_label = QLabel(self.group)
        self.calibration_label = QLabel(self.group)
        self.preflight_label = QLabel(self.group)
        self.preflight_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Run preflight"),
            self.group,
        )
        self.run_plan_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Run plan"),
            self.group,
        )
        self.create_object_task_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Create object task..."),
            self.group,
        )
        self.create_object_task_btn.setObjectName("uav_create_object_task")
        self.choose_evidence_folder_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Choose evidence folder..."),
            self.group,
        )
        self.choose_evidence_folder_btn.setObjectName("uav_choose_evidence_folder")
        self.evidence_folder_label = QLabel(self.group)
        self.evidence_folder_label.setObjectName("uav_evidence_folder")
        self.evidence_folder_label.setTextFormat(Qt.TextFormat.PlainText)
        self.evidence_folder_label.setWordWrap(True)
        self.load_latest_run_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Load latest run"),
            self.group,
        )
        self.prepare_review_draft_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Draft candidate decision"),
            self.group,
        )
        self.apply_review_draft_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Apply candidate decision"),
            self.group,
        )
        self.prepare_promotion_patch_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Draft markup apply patch"),
            self.group,
        )
        self.apply_promotion_patch_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Apply candidate to markup"),
            self.group,
        )
        self.prepare_export_draft_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Draft evidence manifest"),
            self.group,
        )
        self.apply_export_draft_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Apply evidence manifest"),
            self.group,
        )
        self.import_source_file_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Import source file"),
            self.group,
        )
        self.import_source_folder_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Import source folder"),
            self.group,
        )
        self.import_telemetry_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Import telemetry"),
            self.group,
        )
        self.import_calibration_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Настроить калибровку камеры…"),
            self.group,
        )
        source_actions = mode_action_row(
            self.import_source_file_btn, self.import_source_folder_btn
        )
        self.cancel_job_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Cancel current job"),
            self.group,
        )
        self.cancel_job_btn.setEnabled(False)
        data_actions = mode_action_row(
            self.import_telemetry_btn, self.import_calibration_btn
        )
        self.run_label = QLabel(self.group)
        self.diagnostics_view = QPlainTextEdit(self.group)
        self.diagnostics_view.setReadOnly(True)
        self.diagnostics_view.setMaximumBlockCount(64)
        self.diagnostics_view.setFixedHeight(88)
        self.evidence_label = QLabel(self.group)
        self.markup_links_label = QLabel(self.group)
        self.markup_candidate_combo = QComboBox(self.group)
        self.canonical_apply_operation_box = QComboBox(self.group)
        self.canonical_apply_operation_box.addItem(
            QCoreApplication.translate("UavCvWorkspace", "Create new canonical markup"),
            "create",
        )
        self.canonical_apply_operation_box.addItem(
            QCoreApplication.translate(
                "UavCvWorkspace", "Update selected canonical markup"
            ),
            "update",
        )
        self.explain_markup_links_btn = QPushButton(
            QCoreApplication.translate("UavCvWorkspace", "Explain markup links"),
            self.group,
        )
        self.artifact_refs_view = QPlainTextEdit(self.group)
        self.artifact_refs_view.setReadOnly(True)
        self.artifact_refs_view.setMaximumBlockCount(64)
        self.artifact_refs_view.setFixedHeight(88)
        self.review_label = QLabel(self.group)
        self.review_decision_combo = QComboBox(self.group)
        self.review_decision_combo.setObjectName("uav_review_draft_decision")
        for decision in ("needs_rework", "accepted", "rejected"):
            self.review_decision_combo.addItem("", decision)
        self._retranslate_review_decisions()
        self.canonical_evidence_panel = UavCanonicalEvidencePanel(self.group)
        self.export_label = QLabel(self.group)
        for label in (
            self.plan_label,
            self.plan_dry_run_label,
            self.plan_dry_run_temporal_label,
            self.source_label,
            self.telemetry_label,
            self.calibration_label,
            self.preflight_label,
            self.run_label,
            self.evidence_label,
            self.markup_links_label,
            self.review_label,
            self.export_label,
        ):
            label.setTextInteractionFlags(label.textInteractionFlags())
            label.setWordWrap(True)

        source_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Plan"),
            self.plan_label,
        )
        preview_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Preset dry-run"),
            self.plan_dry_run_label,
        )
        preview_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Proposed plan diff"),
            self.plan_dry_run_diff_view,
        )
        preview_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Dry-run candidate"),
            self.plan_dry_run_candidate_combo,
        )
        preview_layout.addRow("", self.plan_dry_run_source_preview)
        preview_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Temporal pair preview"),
            self.plan_dry_run_temporal_label,
        )
        preview_layout.addRow("", self.plan_dry_run_temporal_widget)
        source_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Source"),
            self.source_label,
        )
        source_layout.addRow("", source_actions)
        source_layout.addRow("", mode_action_row(self.create_object_task_btn))
        source_layout.addRow("", self.evidence_folder_label)
        source_layout.addRow("", mode_action_row(self.choose_evidence_folder_btn))
        source_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Telemetry"),
            self.telemetry_label,
        )
        source_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Calibration"),
            self.calibration_label,
        )
        source_layout.addRow("", data_actions)
        source_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Preflight"),
            self.preflight_label,
        )
        source_layout.addRow(
            "",
            mode_action_row(
                self.preflight_btn,
                self.run_plan_btn,
                self.load_latest_run_btn,
                self.cancel_job_btn,
            ),
        )
        source_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Run"),
            self.run_label,
        )
        evidence_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Diagnostics"),
            self.diagnostics_view,
        )
        evidence_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Evidence"),
            self.evidence_label,
        )
        apply_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Markup links"),
            self.markup_links_label,
        )
        apply_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Candidate target"),
            self.markup_candidate_combo,
        )
        apply_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Markup apply operation"),
            self.canonical_apply_operation_box,
        )
        apply_layout.addRow("", mode_action_row(self.explain_markup_links_btn))
        evidence_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Artifacts"),
            self.artifact_refs_view,
        )
        apply_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Candidate decision"),
            self.review_label,
        )
        apply_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Draft decision (not saved)"),
            self.review_decision_combo,
        )
        apply_layout.addRow(
            "",
            mode_action_row(self.prepare_review_draft_btn, self.apply_review_draft_btn),
        )
        apply_layout.addRow(
            "",
            mode_action_row(
                self.prepare_promotion_patch_btn, self.apply_promotion_patch_btn
            ),
        )
        apply_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Canonical evidence"),
            self.canonical_evidence_panel,
        )
        evidence_layout.addRow(
            QCoreApplication.translate("UavCvWorkspace", "Evidence manifest"),
            self.export_label,
        )
        evidence_layout.addRow(
            "",
            mode_action_row(self.prepare_export_draft_btn, self.apply_export_draft_btn),
        )
        layout.addWidget(self.group)
        self.import_source_file_btn.clicked.connect(self.import_source_file_from_dialog)
        self.import_source_folder_btn.clicked.connect(
            self.import_source_folder_from_dialog
        )
        self.import_telemetry_btn.clicked.connect(self.import_telemetry_from_dialog)
        self.import_calibration_btn.clicked.connect(self.import_calibration_from_dialog)
        self.preflight_btn.clicked.connect(self._start_preflight_job)
        self.run_plan_btn.clicked.connect(self._start_run_plan_job)
        self.create_object_task_btn.clicked.connect(self.create_object_task_from_panel)
        self.choose_evidence_folder_btn.clicked.connect(
            self.choose_evidence_folder_from_panel
        )
        self.load_latest_run_btn.clicked.connect(self._start_load_latest_job)
        self.cancel_job_btn.clicked.connect(
            lambda: self._jobs.cancel("UAV job was cancelled by the user.")
        )
        self.explain_markup_links_btn.clicked.connect(
            self.explain_markup_links_from_panel
        )
        self.markup_candidate_combo.currentIndexChanged.connect(
            self.markup_candidate_selection_changed
        )
        self.canonical_apply_operation_box.currentIndexChanged.connect(
            self.canonical_apply_operation_changed
        )
        self.plan_dry_run_candidate_combo.currentIndexChanged.connect(
            self.plan_dry_run_candidate_selection_changed
        )
        self.prepare_review_draft_btn.clicked.connect(
            self.prepare_review_draft_from_panel
        )
        self.apply_review_draft_btn.clicked.connect(self.apply_review_draft_from_panel)
        self.review_decision_combo.currentIndexChanged.connect(
            self.review_decision_changed
        )
        self.prepare_promotion_patch_btn.clicked.connect(
            self.prepare_promotion_patch_from_panel
        )
        self.apply_promotion_patch_btn.clicked.connect(
            self.apply_promotion_patch_from_panel
        )
        self.prepare_export_draft_btn.clicked.connect(
            self.prepare_export_draft_from_panel
        )
        self.apply_export_draft_btn.clicked.connect(self.apply_export_draft_from_panel)
        self.refresh_from_panel()

    def retranslate_ui(self) -> None:
        def translate(source: str) -> str:
            return QCoreApplication.translate("UavCvWorkspace", source)

        self.group.setTitle(translate("UAV CV"))
        self._retranslate_review_decisions()
        for page, source in (
            (self.source_page, "Source"),
            (self.preview_page, "Preset dry-run"),
            (self.apply_page, "Candidate decision"),
            (self.evidence_page, "Evidence"),
        ):
            self.workspace_tabs.setTabText(
                self.workspace_tabs.indexOf(page),
                translate(source),
            )
        for button, source in (
            (self.preflight_btn, "Run preflight"),
            (self.run_plan_btn, "Run plan"),
            (self.create_object_task_btn, "Create object task..."),
            (self.choose_evidence_folder_btn, "Choose evidence folder..."),
            (self.load_latest_run_btn, "Load latest run"),
            (self.prepare_review_draft_btn, "Draft candidate decision"),
            (self.apply_review_draft_btn, "Apply candidate decision"),
            (self.prepare_promotion_patch_btn, "Draft markup apply patch"),
            (self.apply_promotion_patch_btn, "Apply candidate to markup"),
            (self.prepare_export_draft_btn, "Draft evidence manifest"),
            (self.apply_export_draft_btn, "Apply evidence manifest"),
            (self.import_source_file_btn, "Import source file"),
            (self.import_source_folder_btn, "Import source folder"),
            (self.import_telemetry_btn, "Import telemetry"),
            (self.import_calibration_btn, "Настроить калибровку камеры…"),
            (self.cancel_job_btn, "Cancel current job"),
            (self.explain_markup_links_btn, "Explain markup links"),
        ):
            button.setText(translate(source))
        for data, source in (
            ("create", "Create new canonical markup"),
            ("update", "Update selected canonical markup"),
        ):
            self.canonical_apply_operation_box.setItemText(
                self.canonical_apply_operation_box.findData(data),
                translate(source),
            )
        for form, rows in (
            (
                self._source_form,
                (
                    (self.plan_label, "Plan"),
                    (self.source_label, "Source"),
                    (self.telemetry_label, "Telemetry"),
                    (self.calibration_label, "Calibration"),
                    (self.preflight_label, "Preflight"),
                    (self.run_label, "Run"),
                ),
            ),
            (
                self._preview_form,
                (
                    (self.plan_dry_run_label, "Preset dry-run"),
                    (self.plan_dry_run_diff_view, "Proposed plan diff"),
                    (self.plan_dry_run_candidate_combo, "Dry-run candidate"),
                    (
                        self.plan_dry_run_temporal_label,
                        "Temporal pair preview",
                    ),
                ),
            ),
            (
                self._apply_form,
                (
                    (self.markup_links_label, "Markup links"),
                    (self.markup_candidate_combo, "Candidate target"),
                    (
                        self.canonical_apply_operation_box,
                        "Markup apply operation",
                    ),
                    (self.review_label, "Candidate decision"),
                    (self.review_decision_combo, "Draft decision (not saved)"),
                    (self.canonical_evidence_panel, "Canonical evidence"),
                ),
            ),
            (
                self._evidence_form,
                (
                    (self.diagnostics_view, "Diagnostics"),
                    (self.evidence_label, "Evidence"),
                    (self.artifact_refs_view, "Artifacts"),
                    (self.export_label, "Evidence manifest"),
                ),
            ),
        ):
            for field, source in rows:
                form.labelForField(field).setText(translate(source))
        self.refresh_from_panel()

    def _start_preflight_job(self) -> None:
        self._start_job(
            "preflight",
            QCoreApplication.translate("UavCvWorkspace", "UAV preflight failed"),
        )

    def _start_run_plan_job(self) -> None:
        self._start_job(
            "run_plan",
            QCoreApplication.translate("UavCvWorkspace", "UAV plan run failed"),
        )

    def _start_load_latest_job(self) -> None:
        self._start_job(
            "load_latest",
            QCoreApplication.translate("UavCvWorkspace", "Load latest UAV run failed"),
        )

    def _start_job(self, operation: str, error_title: str) -> None:
        try:
            if operation == "run_plan":
                from screen_selector.program_mode_runtime import program_mode_projection_error
                projection_error = program_mode_projection_error(self._panel)
                if projection_error:
                    raise RuntimeError(projection_error)
            snapshot = capture_uav_workspace_job_snapshot(self._panel)

            def execute(_request, cancellation_token):
                cancellation_token.checkpoint()
                result = execute_uav_workspace_job(snapshot, operation)
                cancellation_token.checkpoint()
                return result

            self._job_error_title = str(error_title)
            self._set_job_controls(running=True)
            self._jobs.start(
                f"uav_{operation}",
                execute,
                context_revision=snapshot.context_revision,
                timeout_seconds=300,
            )
        except Exception as exc:
            self._set_job_controls(running=False)
            _show_uav_workspace_error(self, error_title, exc)

    @Slot(object)
    def _on_job_finished(self, job_result: JobResult) -> None:
        if job_result.status == JobStatus.CANCELLED:
            logger.info("UAV workspace job cancelled: %s", job_result.request.job_id)
            return
        if job_result.status == JobStatus.STALE:
            _show_uav_workspace_error(
                self,
                self._job_error_title,
                RuntimeError(
                    QCoreApplication.translate(
                        "UavCvWorkspace",
                        "UAV job result is stale because the source context changed.",
                    )
                ),
            )
            return
        if job_result.status != JobStatus.SUCCEEDED:
            message = (
                job_result.error.message
                if job_result.error is not None
                else job_result.status.value
            )
            _show_uav_workspace_error(
                self,
                self._job_error_title,
                RuntimeError(message),
            )
            return
        result = job_result.value
        if not isinstance(result, UavWorkspaceJobResult):
            _show_uav_workspace_error(
                self,
                self._job_error_title,
                RuntimeError(
                    QCoreApplication.translate(
                        "UavCvWorkspace",
                        "UAV background job returned an invalid result.",
                    )
                ),
            )
            return
        apply_uav_workspace_job_result(self._panel, result)
        self.refresh_from_panel()

    @Slot(object)
    def _on_job_idle(self, _request) -> None:
        self._set_job_controls(running=False)

    def _set_job_controls(self, *, running: bool) -> None:
        for button in (
            self.preflight_btn,
            self.run_plan_btn,
            self.create_object_task_btn,
            self.choose_evidence_folder_btn,
            self.load_latest_run_btn,
        ):
            button.setEnabled(not running)
        self.cancel_job_btn.setEnabled(running)
        self._refresh_review_decision_editor()

    def refresh_from_panel(self) -> dict[str, Any]:
        snapshot = uav_workspace_snapshot(self._panel)
        self.plan_label.setText(_plan_text(snapshot))
        self.plan_dry_run_label.setText(_plan_dry_run_text(snapshot))
        self.plan_dry_run_diff_view.setPlainText(_plan_dry_run_diff_text(snapshot))
        self._refresh_plan_dry_run_candidate_combo(snapshot)
        self._set_plan_dry_run_previews(snapshot)
        self.source_label.setText(_source_text(snapshot))
        root = getattr(self._panel, "uav_cv_store_root", None) or getattr(
            self._panel, "uav_store_root", None
        )
        self.evidence_folder_label.setText(
            self.tr(
                "Evidence folder: {path}. Run plan uses this folder for evidence; "
                "this is not project Save."
            ).format(path=root)
            if root else self.tr("No evidence folder selected. Choose one before Run plan.")
        )
        self.telemetry_label.setText(_telemetry_text(snapshot))
        self.calibration_label.setText(_calibration_text(snapshot))
        self.preflight_label.setText(_preflight_text(snapshot))
        self.run_label.setText(_run_text(snapshot))
        self.diagnostics_view.setPlainText(_diagnostics_text(snapshot))
        self.evidence_label.setText(_evidence_text(snapshot))
        self.markup_links_label.setText(_markup_links_text(snapshot))
        self._refresh_markup_candidate_combo(snapshot)
        self.artifact_refs_view.setPlainText(_artifact_refs_text(snapshot))
        self.review_label.setText(_review_text(snapshot))
        self._refresh_review_decision_editor()
        self.canonical_evidence_panel.set_evidence(
            _mapping(snapshot.get("canonical_evidence")),
            image_resolver=lambda source_ref: _uav_source_image(
                self._panel,
                source_ref,
            ),
        )
        self.export_label.setText(_export_text(snapshot))
        workflow = _uav_workflow_summary()
        for button in (
            self.prepare_review_draft_btn,
            self.apply_review_draft_btn,
        ):
            button.setEnabled(bool(workflow.get("candidate_decision_ready")))
        for button in (
            self.prepare_promotion_patch_btn,
            self.apply_promotion_patch_btn,
        ):
            button.setEnabled(bool(workflow.get("canonical_markup_apply_ready")))
        for button in (
            self.prepare_export_draft_btn,
            self.apply_export_draft_btn,
        ):
            button.setEnabled(bool(workflow.get("legacy_production_workflow_ready")))
        operation = str(
            getattr(self._panel, "uav_cv_canonical_apply_operation", "create")
            or "create"
        )
        index = self.canonical_apply_operation_box.findData(operation)
        self.canonical_apply_operation_box.blockSignals(True)
        self.canonical_apply_operation_box.setCurrentIndex(max(0, index))
        self.canonical_apply_operation_box.blockSignals(False)
        self.setVisible(_uav_surface_enabled(self._panel))
        return snapshot

    def choose_evidence_folder_from_panel(self) -> str | None:
        from .uav_workspace_imports import _clear_uav_run
        from screen_selector.cv.uav.stored_run_loader import inspect_uav_store_folder

        if (
            not self.choose_evidence_folder_btn.isEnabled()
            or not _uav_surface_enabled(self._panel)
        ):
            return None
        try:
            revision = uav_workspace_job_context_revision(self._panel)
            previous_run = getattr(self._panel, "uav_cv_run", None)
            previous_root = getattr(self._panel, "uav_cv_store_root", None) or getattr(
                self._panel, "uav_store_root", None
            )
            previous_session = str(
                getattr(self._panel, "uav_cv_session_id", None)
                or getattr(self._panel, "uav_session_id", None)
                or "uav_session"
            )
            path = QFileDialog.getExistingDirectory(
                self,
                self.tr(
                    "Choose an empty folder or UAV store; changing it clears transient results"
                ),
                str(previous_root or ""),
            )
            if not path:
                return None
            if (
                not self.choose_evidence_folder_btn.isEnabled()
                or not _uav_surface_enabled(self._panel)
                or uav_workspace_job_context_revision(self._panel) != revision
                or getattr(self._panel, "uav_cv_run", None) is not previous_run
            ):
                raise ValueError(self.tr("UAV context changed. Choose the evidence folder again."))
            try:
                root, session = inspect_uav_store_folder(path)
            except (OSError, ValueError, TypeError) as exc:
                raise ValueError(self.tr(
                    "Choose an empty folder or a UAV store with a readable session manifest. "
                    "The previous binding has not changed."
                )) from exc
            if (
                previous_root and Path(previous_root).resolve() == root
                and previous_session == session
            ):
                return str(root)
            # Selection does not initialize a store, persist a run or load another one.
            _clear_uav_run(self._panel)
            self._panel.uav_cv_markup_refs_ref = ""
            self._panel.uav_markup_refs_ref = ""
            self._panel.uav_cv_store_root = str(root)
            self._panel.uav_cv_session_id = session
            self.refresh_from_panel()
            return str(root)
        except Exception as exc:
            _show_uav_workspace_error(
                self, self.tr("Evidence folder could not be selected"), exc
            )
            return None

    def create_object_task_from_panel(self) -> object | None:
        from .uav_object_task_dialog import UavObjectTaskDialog
        from .uav_workspace_imports import _clear_uav_preflight, _clear_uav_run
        from screen_selector.cv.uav.planning.presets import build_uav_preset
        from screen_selector.cv.uav.sources.importer import UavSourceImportResult

        if not self.create_object_task_btn.isEnabled():
            return None
        dialog = None
        try:
            imported = getattr(self._panel, "uav_cv_source_import", None)
            inputs = get_current_uav_inputs(self._panel)
            if (
                not isinstance(imported, UavSourceImportResult)
                or inputs is not imported.inputs
                or imported.source_bundle.source_kind != "image_file"
                or len(inputs.frames) != 1
            ):
                raise ValueError(self.tr("Import one color image before creating an object plan."))
            frame = next(iter(inputs.frames.values()))
            previous_plan = _current_uav_plan(self._panel)
            dialog = UavObjectTaskDialog(frame, imported.source_bundle, self)
            if dialog.exec() != dialog.DialogCode.Accepted:
                return None
            if dialog.task_card is None:
                raise ValueError(self.tr("Confirm a valid object task before using the plan."))
            if (
                get_current_uav_inputs(self._panel) is not inputs
                or getattr(self._panel, "uav_cv_source_import", None) is not imported
                or inputs.get(frame.source_ref) is not frame
                or _current_uav_plan(self._panel) is not previous_plan
            ):
                raise ValueError(self.tr("Source or plan changed. Open the object task again."))
            plan = build_uav_preset(
                dialog.task_card, preset_id="detect_objects_in_frame",
                options={"params": {"detect_objects": {
                    key: dialog.fields[key].value() for key in ("threshold", "min_area")
                }}},
            )
            # Publish only after validation; cancellation preserves the old task.
            _clear_uav_preflight(self._panel)
            _clear_uav_run(self._panel)
            self._panel.uav_cv_plan_dry_run_preview = None
            self._panel.uav_cv_selected_plan_dry_run_candidate_id = ""
            self._panel.uav_cv_markup_refs_ref = ""
            self._panel.uav_markup_refs_ref = ""
            self._panel.uav_cv_plan = plan
            self.refresh_from_panel()
            return plan
        except Exception as exc:
            _show_uav_workspace_error(self, self.tr("Object task could not be prepared"), exc)
            return None
        finally:
            if dialog is not None:
                dialog.deleteLater()

    def run_preflight_from_panel(self) -> dict[str, Any]:
        try:
            runner = getattr(self._panel, "run_uav_preflight", None) or getattr(
                self._panel,
                "run_uav_cv_preflight",
                None,
            )
            report = runner() if callable(runner) else run_uav_cv_preflight(self._panel)
            self.refresh_from_panel()
            return dict(report or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate("UavCvWorkspace", "UAV preflight failed"),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def run_plan_from_panel(self) -> dict[str, Any]:
        try:
            runner = getattr(self._panel, "run_uav_plan", None) or getattr(
                self._panel,
                "run_uav_cv_plan",
                None,
            )
            run = runner() if callable(runner) else run_uav_cv_plan(self._panel)
            self.refresh_from_panel()
            return dict(run or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate("UavCvWorkspace", "UAV plan run failed"),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def load_latest_run_from_panel(self) -> dict[str, Any]:
        try:
            loader = getattr(self._panel, "load_latest_uav_run", None) or getattr(
                self._panel,
                "load_latest_uav_cv_run",
                None,
            )
            run = loader() if callable(loader) else load_latest_uav_cv_run(self._panel)
            self.refresh_from_panel()
            return dict(run or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace", "Load latest UAV run failed"
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def explain_markup_links_from_panel(self) -> dict[str, Any]:
        try:
            explainer = getattr(
                self._panel, "explain_uav_markup_links", None
            ) or getattr(
                self._panel,
                "explain_uav_cv_markup_links",
                None,
            )
            result = (
                explainer()
                if callable(explainer)
                else explain_uav_cv_markup_links(self._panel)
            )
            self.refresh_from_panel()
            return dict(result or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace",
                    "Explain UAV markup links failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def markup_candidate_selection_changed(self, _index: int) -> None:
        candidate_id = str(self.markup_candidate_combo.currentData() or "").strip()
        if candidate_id:
            setattr(self._panel, "uav_cv_selected_markup_candidate_id", candidate_id)
        elif hasattr(self._panel, "uav_cv_selected_markup_candidate_id"):
            setattr(self._panel, "uav_cv_selected_markup_candidate_id", "")
        self._refresh_review_decision_editor()

    def plan_dry_run_candidate_selection_changed(self, _index: int) -> None:
        candidate_id = str(
            self.plan_dry_run_candidate_combo.currentData() or ""
        ).strip()
        setattr(
            self._panel,
            "uav_cv_selected_plan_dry_run_candidate_id",
            candidate_id,
        )
        snapshot = uav_workspace_snapshot(self._panel)
        self._set_plan_dry_run_previews(snapshot)

    def _set_plan_dry_run_previews(self, snapshot: Mapping[str, Any]) -> None:
        temporal = _mapping(snapshot.get("plan_dry_run_temporal_preview"))
        has_temporal_pair = bool(temporal.get("available"))

        def image_resolver(source_ref: str):
            return _uav_source_image(self._panel, source_ref)

        self.plan_dry_run_source_preview.set_preview(
            (
                {}
                if has_temporal_pair
                else _mapping(snapshot.get("plan_dry_run_source_preview"))
            ),
            image_resolver=image_resolver,
        )
        self.plan_dry_run_temporal_label.setText(_plan_dry_run_temporal_text(temporal))
        self.plan_dry_run_temporal_label.setVisible(has_temporal_pair)
        self.plan_dry_run_temporal_widget.setVisible(has_temporal_pair)
        self.plan_dry_run_reference_preview.set_preview(
            _mapping(temporal.get("reference_preview")),
            image_resolver=image_resolver,
        )
        self.plan_dry_run_current_preview.set_preview(
            _mapping(temporal.get("current_preview")),
            image_resolver=image_resolver,
        )

    def _refresh_plan_dry_run_candidate_combo(
        self,
        snapshot: Mapping[str, Any],
    ) -> None:
        dry_run = _mapping(snapshot.get("plan_dry_run"))
        candidates = [
            dict(item)
            for item in list(dry_run.get("candidates") or [])
            if isinstance(item, Mapping)
        ]
        selected_id = str(
            getattr(
                self._panel,
                "uav_cv_selected_plan_dry_run_candidate_id",
                "",
            )
            or ""
        ).strip()
        if not selected_id and candidates:
            selected_id = str(candidates[0].get("markup_candidate_id") or "").strip()
        self.plan_dry_run_candidate_combo.blockSignals(True)
        self.plan_dry_run_candidate_combo.clear()
        for candidate in candidates:
            candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
            if not candidate_id:
                continue
            self.plan_dry_run_candidate_combo.addItem(
                _markup_candidate_combo_label(candidate),
                candidate_id,
            )
        selected_index = self.plan_dry_run_candidate_combo.findData(selected_id)
        if selected_index < 0 and self.plan_dry_run_candidate_combo.count():
            selected_index = 0
        if selected_index >= 0:
            self.plan_dry_run_candidate_combo.setCurrentIndex(selected_index)
            setattr(
                self._panel,
                "uav_cv_selected_plan_dry_run_candidate_id",
                str(self.plan_dry_run_candidate_combo.currentData() or ""),
            )
        self.plan_dry_run_candidate_combo.setVisible(bool(candidates))
        self.plan_dry_run_candidate_combo.setEnabled(bool(candidates))
        self.plan_dry_run_candidate_combo.blockSignals(False)

    def _refresh_markup_candidate_combo(self, snapshot: Mapping[str, Any]) -> None:
        markup = _mapping(snapshot.get("markup_links"))
        links = [
            dict(item)
            for item in list(markup.get("links") or [])
            if isinstance(item, Mapping)
        ]
        selected_candidate_id = str(
            getattr(self._panel, "uav_cv_selected_markup_candidate_id", None)
            or getattr(self._panel, "uav_selected_markup_candidate_id", None)
            or ""
        ).strip()
        if not selected_candidate_id and len(links) == 1:
            selected_candidate_id = str(
                links[0].get("markup_candidate_id") or ""
            ).strip()
        self.markup_candidate_combo.blockSignals(True)
        self.markup_candidate_combo.clear()
        self.markup_candidate_combo.addItem(
            QCoreApplication.translate("UavCvWorkspace", "No markup target selected"),
            "",
        )
        selected_index = 0
        for item in links:
            candidate_id = str(item.get("markup_candidate_id") or "").strip()
            if not candidate_id:
                continue
            self.markup_candidate_combo.addItem(
                _markup_candidate_combo_label(item), candidate_id
            )
            if candidate_id == selected_candidate_id:
                selected_index = self.markup_candidate_combo.count() - 1
        self.markup_candidate_combo.setEnabled(bool(links))
        self.markup_candidate_combo.setCurrentIndex(selected_index)
        self.markup_candidate_combo.blockSignals(False)
        if selected_index > 0:
            setattr(
                self._panel,
                "uav_cv_selected_markup_candidate_id",
                selected_candidate_id,
            )

    def _retranslate_review_decisions(self) -> None:
        for decision, label in (
            ("needs_rework", self.tr("Needs rework")),
            ("accepted", self.tr("Accept candidate")),
            ("rejected", self.tr("Reject candidate")),
        ):
            self.review_decision_combo.setItemText(
                self.review_decision_combo.findData(decision), label
            )
        self.review_decision_combo.setAccessibleName(self.tr("Draft decision (not saved)"))

    def _refresh_review_decision_editor(self) -> None:
        draft = _to_mapping(getattr(self._panel, "uav_cv_review_draft", None))
        candidate = str(draft.get("markup_candidate_id") or "")
        stored = _mapping(getattr(self._panel, "uav_cv_stored_run", None))
        root = getattr(self._panel, "uav_cv_store_root", None) or getattr(self._panel, "uav_store_root", None)
        session = getattr(self._panel, "uav_cv_session_id", None) or getattr(self._panel, "uav_session_id", None)
        combo = self.review_decision_combo
        combo.blockSignals(True)
        combo.setCurrentIndex(max(0, combo.findData(draft.get("decision") or "needs_rework")))
        combo.blockSignals(False)
        combo.setEnabled(bool(
            candidate and candidate == _selected_markup_candidate_id(self._panel)
            and root and session and draft.get("run_ref")
            and draft["run_ref"] == stored.get("run_ref")
            and draft.get("run_id") == _current_uav_run(self._panel).get("run_id")
            and _uav_workflow_summary().get("candidate_decision_ready")
            and not self.cancel_job_btn.isEnabled()
        ))

    def review_decision_changed(self, _index: int) -> None:
        choice = str(self.review_decision_combo.currentData())
        self._refresh_review_decision_editor()
        if not self.review_decision_combo.isEnabled():
            return
        try:
            draft = _to_mapping(getattr(self._panel, "uav_cv_review_draft", None))
            proposed = {**draft, "decision": choice}
            _validate_uav_review_draft_for_apply(self._panel, proposed)
            self._panel.uav_cv_review_draft = proposed
            self._panel.uav_cv_review_draft_outcome = None
        except Exception as exc:
            _show_uav_workspace_error(self, self.tr("Draft decision could not be changed"), exc)
        self.refresh_from_panel()

    def prepare_review_draft_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_uav_core_capability(
                "candidate_decision_ready", "UAV candidate decision"
            )
            preparer = getattr(
                self._panel, "prepare_uav_review_draft", None
            ) or getattr(
                self._panel,
                "prepare_uav_cv_review_draft",
                None,
            )
            draft = (
                preparer()
                if callable(preparer)
                else prepare_uav_cv_review_draft(self._panel)
            )
            self.refresh_from_panel()
            return dict(draft or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace",
                    "Draft UAV candidate decision failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def apply_review_draft_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_uav_core_capability(
                "candidate_decision_ready", "UAV candidate decision apply"
            )
            applier = getattr(self._panel, "apply_uav_review_draft", None) or getattr(
                self._panel,
                "apply_uav_cv_review_draft",
                None,
            )
            decision = (
                applier()
                if callable(applier)
                else apply_uav_cv_review_draft(self._panel)
            )
            self.refresh_from_panel()
            return dict(decision or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace",
                    "Apply UAV candidate decision failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def prepare_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_uav_core_capability(
                "canonical_markup_apply_ready", "UAV canonical markup draft"
            )
            preparer = getattr(
                self._panel,
                "prepare_uav_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "prepare_uav_cv_markup_promotion_patch",
                None,
            )
            patch = (
                preparer()
                if callable(preparer)
                else prepare_uav_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return patch
        except Exception as exc:
            logger.exception("Prepare UAV candidate-to-markup patch failed")
            notifications.warning(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace",
                    "Draft UAV candidate-to-markup patch failed",
                ),
                str(exc),
            )
            self.refresh_from_panel()
            return {}

    def apply_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_uav_core_capability(
                "canonical_markup_apply_ready", "UAV canonical markup apply"
            )
            applier = getattr(
                self._panel,
                "apply_uav_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "apply_uav_cv_markup_promotion_patch",
                None,
            )
            result = (
                applier()
                if callable(applier)
                else apply_uav_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return result
        except Exception as exc:
            logger.exception("Apply UAV candidate-to-markup patch failed")
            notifications.warning(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace",
                    "Apply UAV candidate to markup failed",
                ),
                str(exc),
            )
            self.refresh_from_panel()
            return {}

    def canonical_apply_operation_changed(self, _index: int) -> None:
        operation = str(
            self.canonical_apply_operation_box.currentData() or "create"
        ).strip()
        setattr(self._panel, "uav_cv_canonical_apply_operation", operation)
        setattr(self._panel, "uav_cv_markup_promotion_patch", None)
        self.refresh_from_panel()

    def prepare_export_draft_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_uav_workflow_ready("UAV evidence manifest")
            preparer = getattr(
                self._panel, "prepare_uav_export_draft", None
            ) or getattr(
                self._panel,
                "prepare_uav_cv_export_draft",
                None,
            )
            draft = (
                preparer()
                if callable(preparer)
                else prepare_uav_cv_export_draft(self._panel)
            )
            self.refresh_from_panel()
            return dict(draft or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace",
                    "Draft UAV evidence manifest failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def apply_export_draft_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_uav_workflow_ready("UAV export apply")
            applier = getattr(self._panel, "apply_uav_export_draft", None) or getattr(
                self._panel,
                "apply_uav_cv_export_draft",
                None,
            )
            manifest = (
                applier()
                if callable(applier)
                else apply_uav_cv_export_draft(self._panel)
            )
            self.refresh_from_panel()
            return dict(manifest or {})
        except Exception as exc:
            _show_uav_workspace_error(
                self,
                QCoreApplication.translate(
                    "UavCvWorkspace",
                    "Apply UAV evidence manifest failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def import_source_file_from_dialog(self) -> object | None:
        return import_uav_source_file_from_dialog(self._panel, parent=self)

    def import_source_folder_from_dialog(self) -> object | None:
        return import_uav_source_folder_from_dialog(self._panel, parent=self)

    def import_telemetry_from_dialog(self) -> object | None:
        return import_uav_telemetry_file_from_dialog(self._panel, parent=self)

    def import_calibration_from_dialog(self) -> object | None:
        workspace = getattr(getattr(self._panel, "mw", None), "camera_calibration_workspace", None)
        if workspace is None:
            raise RuntimeError(self.tr("Общая библиотека калибровки недоступна."))
        return workspace.open_for_uav(self._panel)


def install_uav_cv_workspace(panel: object, layout: QVBoxLayout) -> None:
    if not callable(getattr(panel, "get_current_uav_inputs", None)):
        setattr(panel, "get_current_uav_inputs", lambda: get_current_uav_inputs(panel))
    if not callable(getattr(panel, "run_uav_preflight", None)):
        setattr(panel, "run_uav_preflight", lambda: run_uav_cv_preflight(panel))
    if not callable(getattr(panel, "run_uav_plan", None)):
        setattr(panel, "run_uav_plan", lambda: run_uav_cv_plan(panel))
    if not callable(getattr(panel, "load_latest_uav_run", None)):
        setattr(panel, "load_latest_uav_run", lambda: load_latest_uav_cv_run(panel))
    if not callable(getattr(panel, "explain_uav_markup_links", None)):
        setattr(
            panel,
            "explain_uav_markup_links",
            lambda: explain_uav_cv_markup_links(panel),
        )
    if not callable(getattr(panel, "prepare_uav_review_draft", None)):
        setattr(
            panel,
            "prepare_uav_review_draft",
            lambda: prepare_uav_cv_review_draft(panel),
        )
    if not callable(getattr(panel, "set_uav_review_draft", None)):
        setattr(
            panel,
            "set_uav_review_draft",
            lambda draft: _set_uav_cv_panel_state(panel, "uav_cv_review_draft", draft),
        )
    if not callable(getattr(panel, "apply_uav_review_draft", None)):
        setattr(
            panel,
            "apply_uav_review_draft",
            lambda: apply_uav_cv_review_draft(panel),
        )
    if not callable(getattr(panel, "prepare_uav_markup_promotion_patch", None)):
        setattr(
            panel,
            "prepare_uav_markup_promotion_patch",
            lambda: prepare_uav_cv_markup_promotion_patch(panel),
        )
    if not callable(getattr(panel, "set_uav_markup_promotion_patch", None)):
        setattr(
            panel,
            "set_uav_markup_promotion_patch",
            lambda patch: _set_uav_cv_panel_state(
                panel,
                "uav_cv_markup_promotion_patch",
                patch,
            ),
        )
    if not callable(getattr(panel, "apply_uav_markup_promotion_patch", None)):
        setattr(
            panel,
            "apply_uav_markup_promotion_patch",
            lambda: apply_uav_cv_markup_promotion_patch(panel),
        )
    if not callable(getattr(panel, "prepare_uav_export_draft", None)):
        setattr(
            panel,
            "prepare_uav_export_draft",
            lambda: prepare_uav_cv_export_draft(panel),
        )
    if not callable(getattr(panel, "set_uav_export_draft", None)):
        setattr(
            panel,
            "set_uav_export_draft",
            lambda draft: _set_uav_cv_panel_state(panel, "uav_cv_export_draft", draft),
        )
    if not callable(getattr(panel, "apply_uav_export_draft", None)):
        setattr(
            panel,
            "apply_uav_export_draft",
            lambda: apply_uav_cv_export_draft(panel),
        )
    if not callable(getattr(panel, "apply_uav_source_import", None)):
        setattr(
            panel,
            "apply_uav_source_import",
            lambda result: apply_uav_source_import(panel, result),
        )
    if not callable(getattr(panel, "import_uav_source_spec", None)):
        setattr(
            panel,
            "import_uav_source_spec",
            lambda spec: import_uav_source_spec(panel, spec),
        )
    if not callable(getattr(panel, "import_uav_source_file", None)):
        setattr(
            panel,
            "import_uav_source_file",
            lambda path: import_uav_source_file(panel, path),
        )
    if not callable(getattr(panel, "import_uav_source_folder", None)):
        setattr(
            panel,
            "import_uav_source_folder",
            lambda path: import_uav_source_folder(panel, path),
        )
    if not callable(getattr(panel, "import_uav_telemetry_file", None)):
        setattr(
            panel,
            "import_uav_telemetry_file",
            lambda path: import_uav_telemetry_file(panel, path),
        )
    if not callable(getattr(panel, "import_uav_calibration_file", None)):
        setattr(
            panel,
            "import_uav_calibration_file",
            lambda path: import_uav_calibration_file(panel, path),
        )
    workspace = UavCvWorkspace(panel, getattr(panel, "cv_left_column_widget", None))
    workspace.setVisible(_uav_surface_enabled(panel))
    setattr(panel, "uav_cv_workspace", workspace)
    layout.addWidget(workspace)


def _set_uav_cv_panel_state(panel: object, attr: str, value: object) -> object:
    setattr(panel, attr, value)
    refresh_uav_cv_workspace(panel)
    return value


def refresh_uav_cv_workspace(panel: object) -> None:
    workspace = getattr(panel, "uav_cv_workspace", None)
    if workspace is None:
        return
    refresh = getattr(workspace, "refresh_from_panel", None)
    if callable(refresh):
        refresh()


def get_current_uav_inputs(panel: object) -> object:
    source_import = getattr(panel, "uav_cv_source_import", None) or getattr(
        panel,
        "uav_source_import",
        None,
    )
    return (
        getattr(panel, "uav_cv_input_bundle", None)
        or getattr(panel, "uav_input_bundle", None)
        or getattr(source_import, "inputs", None)
    )


def run_uav_cv_preflight(panel: object) -> dict[str, Any]:
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.preflight_inputs",
            payload={
                "plan": _current_uav_plan(panel),
                "inputs": get_current_uav_inputs(panel),
                "telemetry": _current_uav_telemetry(panel),
                "calibration": _current_uav_calibration(panel),
            },
        )
    )
    payload = dict(outcome.payload or {})
    report = dict(payload.get("preflight_report") or {})
    setattr(panel, "uav_cv_preflight_report", report)
    setattr(
        panel,
        "uav_cv_preflight_outcome",
        {
            "status": outcome.status,
            "diagnostics": list(outcome.diagnostics),
            "preflight_report": report,
        },
    )
    return report


def run_uav_cv_plan(panel: object) -> dict[str, Any]:
    from screen_selector.program_mode_runtime import program_mode_projection_error
    projection_error = program_mode_projection_error(panel)
    if projection_error:
        raise RuntimeError(projection_error)
    from screen_selector.cv.uav.domain.plans import UavCvPlan
    from screen_selector.cv.uav.execution.runner import (
        UavCvPlanRunner,
        UavCvPlanRunnerConfig,
    )
    from screen_selector.cv.uav.store import UavCvRunStore

    raw_plan = _current_uav_plan(panel)
    if raw_plan is None:
        raise ValueError("UAV plan is missing.")
    plan = (
        raw_plan
        if isinstance(raw_plan, UavCvPlan)
        else UavCvPlan.from_dict(dict(raw_plan))
    )
    inputs = get_current_uav_inputs(panel)
    if inputs is None:
        raise ValueError("UAV source inputs are missing.")
    runner = UavCvPlanRunner(
        UavCvPlanRunnerConfig(
            allow_side_effect_steps=bool(
                getattr(panel, "uav_cv_allow_side_effect_steps", False)
                or getattr(panel, "uav_allow_side_effect_steps", False)
            )
        )
    )
    result = runner.run_plan(
        plan,
        inputs,
        run_id=_current_uav_run_id(panel, plan),
        telemetry=_current_uav_telemetry(panel),
        calibration=_current_uav_calibration(panel),
        max_telemetry_time_gap_ms=_current_uav_max_telemetry_gap_ms(panel),
    )
    preflight = getattr(result, "preflight", None)
    if preflight is not None:
        preflight_to_dict = getattr(preflight, "to_dict", None)
        if callable(preflight_to_dict):
            setattr(panel, "uav_cv_preflight_report", preflight_to_dict())
    run_payload = result.run.to_dict()
    store_root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    if store_root:
        session_id = str(
            getattr(panel, "uav_cv_session_id", None)
            or getattr(panel, "uav_session_id", None)
            or "uav_session"
        )
        store = UavCvRunStore.at(store_root, session_id=session_id)
        stored = store.persist(result)
        run_payload = _read_stored_uav_run_payload(store.layout.root, stored.run_ref)
        setattr(panel, "uav_cv_stored_run", stored.to_dict())
    setattr(panel, "uav_cv_run_result", result)
    setattr(panel, "uav_cv_run", run_payload)
    refresh_uav_cv_workspace(panel)
    return dict(run_payload)


def load_latest_uav_cv_run(panel: object) -> dict[str, Any]:
    from screen_selector.cv.uav.store import UavCvRunStore

    store_root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    if not store_root:
        raise ValueError("UAV store root is not configured.")
    session_id = str(
        getattr(panel, "uav_cv_session_id", None)
        or getattr(panel, "uav_session_id", None)
        or "uav_session"
    )
    store = UavCvRunStore.at(store_root, session_id=session_id)
    runs = list(store.list_runs())
    if not runs:
        raise ValueError("UAV store has no persisted runs.")
    run_payload = dict(runs[-1])
    run_ref = _latest_run_ref(store)
    setattr(panel, "uav_cv_run", run_payload)
    _restore_latest_uav_workspace_artifacts(
        panel, store.layout.root, run_ref, run_payload
    )
    _restore_latest_uav_preflight_report(panel, store.layout.root, run_ref, run_payload)
    _restore_latest_uav_markup_links(panel, run_payload)
    _restore_latest_uav_review_export_state(panel, store, run_ref, run_payload)
    setattr(
        panel,
        "uav_cv_stored_run",
        {
            "run_ref": run_ref,
            "plan_ref": str(run_payload.get("plan_ref") or ""),
            "trace_ref": _root_relative_run_artifact_ref(run_payload, "trace", run_ref),
            "report_ref": _root_relative_run_artifact_ref(
                run_payload, "report", run_ref
            ),
            "diagnostics_ref": _root_relative_run_artifact_ref(
                run_payload,
                "diagnostics",
                run_ref,
            ),
        },
    )
    refresh_uav_cv_workspace(panel)
    return run_payload


def _restore_latest_uav_markup_links(
    panel: object, run_payload: Mapping[str, Any]
) -> None:
    if not str(run_payload.get("run_id") or "").strip():
        return
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.explain_markup_links",
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": dict(run_payload),
            },
        )
    )
    result = dict(outcome.payload or {})
    if "candidate_count" not in result:
        raise ValueError("UAV agent did not return markup links for restored run.")
    markup_refs_ref = str(
        result.get("markup_refs_ref")
        or _mapping(run_payload.get("artifact_refs")).get("markup_refs")
        or ""
    ).strip()
    setattr(panel, "uav_cv_markup_refs_ref", markup_refs_ref)
    setattr(panel, "uav_markup_refs_ref", markup_refs_ref)
    setattr(panel, "uav_cv_markup_links", result)
    setattr(panel, "uav_cv_markup_links_outcome", _agent_outcome_payload(outcome))


def prepare_uav_cv_review_draft(panel: object) -> dict[str, Any]:
    from uuid import uuid4

    _ensure_uav_core_capability("candidate_decision_ready", "UAV candidate decision")
    run_payload = _current_uav_run(panel)
    run_id = str(run_payload.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("UAV run is required before drafting a candidate decision.")
    target = _default_review_target(panel, run_payload)
    artifact_ref = str(target.get("artifact_ref") or "")
    if not artifact_ref:
        raise ValueError("UAV run has no artifact refs for a candidate decision.")
    draft = {
        "schema_version": "uav-cv-review-decision.v2",
        "decision_id": f"review_{uuid4().hex}",
        "run_id": run_id,
        "run_ref": str(
            _mapping(getattr(panel, "uav_cv_stored_run", None)).get("run_ref") or ""
        ),
        "artifact_ref": artifact_ref,
        "target_ref": str(target.get("target_ref") or ""),
        "decision": "needs_rework",
        "notes": "Draft candidate decision. Confirm before appending to the UAV review store.",
    }
    markup_candidate_id = str(target.get("markup_candidate_id") or "")
    if markup_candidate_id:
        draft["markup_candidate_id"] = markup_candidate_id
        draft["type_catalog_id"] = str(target.get("type_catalog_id") or "")
        draft["type_id"] = str(target.get("type_id") or "")
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": run_payload,
                "review_draft": draft,
            },
        )
    )
    payload = dict(outcome.payload or {})
    review_draft = dict(payload.get("review_draft") or {})
    if not review_draft:
        raise ValueError("UAV agent did not return a candidate decision draft.")
    setattr(panel, "uav_cv_review_draft", review_draft)
    setattr(panel, "uav_cv_review_draft_outcome", _agent_outcome_payload(outcome))
    refresh_uav_cv_workspace(panel)
    return review_draft


def explain_uav_cv_markup_links(panel: object) -> dict[str, Any]:
    run_payload = _current_uav_run(panel)
    run_id = str(run_payload.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("UAV run is required before explaining markup links.")
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.explain_markup_links",
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": run_payload,
            },
        )
    )
    result = dict(outcome.payload or {})
    if not result or "candidate_count" not in result:
        raise ValueError("UAV agent did not return markup links.")
    setattr(panel, "uav_cv_markup_links", result)
    setattr(panel, "uav_cv_markup_links_outcome", _agent_outcome_payload(outcome))
    refresh_uav_cv_workspace(panel)
    return result


def apply_uav_cv_review_draft(panel: object) -> dict[str, Any]:
    _ensure_uav_core_capability(
        "candidate_decision_ready", "UAV candidate decision apply"
    )
    from screen_selector.cv.uav.domain.review import UavReviewDecision
    from screen_selector.cv.uav.store import UavCvRunStore

    draft = _to_mapping(getattr(panel, "uav_cv_review_draft", None))
    if not draft:
        raise ValueError("UAV candidate decision draft is required before applying.")
    store_root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    if not store_root:
        raise ValueError("UAV store root is not configured.")
    _validate_uav_review_draft_for_apply(panel, dict(draft))
    session_id = str(
        getattr(panel, "uav_cv_session_id", None)
        or getattr(panel, "uav_session_id", None)
        or "uav_session"
    )
    decision = UavCvRunStore.at(
        store_root, session_id=session_id
    ).append_review_decision(UavReviewDecision.from_dict(dict(draft)))
    payload = decision.to_dict()
    setattr(panel, "uav_cv_review_decision", payload)
    setattr(panel, "uav_cv_review_draft", None)
    setattr(panel, "uav_cv_markup_promotion_patch", None)
    setattr(panel, "uav_cv_markup_promotion_patch_outcome", None)
    refresh_uav_cv_workspace(panel)
    return payload


def _validate_uav_review_draft_for_apply(panel: object, draft: dict[str, Any]) -> None:
    candidate = str(draft.get("markup_candidate_id") or "")
    selected = _selected_markup_candidate_id(panel)
    if candidate and selected and candidate != selected:
        raise ValueError(QCoreApplication.translate(
            "UavCvWorkspace", "Select the draft's candidate before changing or applying its decision."
        ))
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": _current_uav_run(panel),
                "review_draft": draft,
            },
        )
    )
    if str(outcome.status or "") == "preview" and not outcome.diagnostics:
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(diagnostic.get("code") or "agent.cv.uav.review_invalid")
    message = str(
        diagnostic.get("message") or "UAV candidate decision failed validation."
    )
    raise ValueError(f"{code}: {message}")


def prepare_uav_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    _ensure_uav_core_capability(
        "canonical_markup_apply_ready", "UAV canonical markup draft"
    )
    run_payload = _current_uav_run(panel)
    if not str(run_payload.get("run_id") or "").strip():
        persisted = _load_persisted_uav_markup_state(panel)
        run_payload = dict(persisted.get("run") or run_payload)
    if not str(run_payload.get("run_id") or "").strip():
        raise ValueError(
            "UAV run is required before drafting a candidate-to-markup patch."
        )
    review = _accepted_uav_review_for_promotion(panel)
    candidate_id = str(review.get("markup_candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError(
            "UAV candidate-to-markup apply requires candidate markup_candidate_id."
        )
    selected = str(_selected_markup_candidate_id(panel) or "").strip()
    if selected and selected != candidate_id:
        raise ValueError(
            "Selected UAV markup_candidate_id does not match accepted candidate decision."
        )
    operation = (
        str(getattr(panel, "uav_cv_canonical_apply_operation", "create") or "create")
        .strip()
        .lower()
    )
    if operation not in {"create", "update"}:
        raise ValueError(f"UAV canonical markup operation is invalid: {operation!r}.")
    expected_target_revision = ""
    if operation == "update":
        from screen_selector.cv.candidate_to_markup import (
            canonical_markup_target_revision,
        )
        from screen_selector.cv.uav.domain.promotion import (
            uav_canonical_target_kind,
        )

        expected_kind = uav_canonical_target_kind(review.get("type_id"))
        selected_kind, target_ref = _selected_uav_markup_target(panel)
        if not target_ref:
            raise ValueError(
                "UAV canonical markup update requires a selected canonical target."
            )
        if selected_kind != expected_kind:
            raise ValueError(
                "Selected UAV canonical target kind does not match the candidate type: "
                f"expected {expected_kind}, got {selected_kind}."
            )
        selected_target = _lookup_uav_canvas_target(
            panel,
            target_kind=selected_kind,
            target_ref=target_ref,
        )
        if selected_target is None:
            raise ValueError("Selected UAV canonical markup target is unavailable.")
        expected_target_revision = canonical_markup_target_revision(selected_target)
    else:
        target_ref = _promotion_target_ref(candidate_id)
    store_patch = _build_persisted_uav_promotion_patch(
        panel,
        run_id=str(run_payload.get("run_id") or ""),
        markup_candidate_id=candidate_id,
        target_ref=target_ref,
        operation=operation,
        expected_target_revision=expected_target_revision,
    )
    if store_patch:
        setattr(panel, "uav_cv_markup_promotion_patch", store_patch)
        refresh_uav_cv_workspace(panel)
        return store_patch
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_markup_promotion_patch",
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": run_payload,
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
                or "UAV agent did not return a candidate-to-markup patch."
            )
        )
    _attach_persisted_uav_markup_refs_to_patch(panel, patch)
    setattr(panel, "uav_cv_markup_promotion_patch", patch)
    setattr(
        panel,
        "uav_cv_markup_promotion_patch_outcome",
        _agent_outcome_payload(outcome),
    )
    refresh_uav_cv_workspace(panel)
    return patch


def apply_uav_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    _ensure_uav_core_capability(
        "canonical_markup_apply_ready", "UAV canonical markup apply"
    )
    from screen_selector.cv.candidate_to_markup import (
        canonical_markup_apply_transaction,
        prepare_candidate_to_markup_apply,
        raise_for_candidate_to_markup_rollback_failure,
        rollback_candidate_to_markup_apply,
    )

    patch = _to_mapping(getattr(panel, "uav_cv_markup_promotion_patch", None))
    if not patch:
        raise ValueError("UAV candidate-to-markup patch is required before applying.")
    review = _accepted_uav_review_for_promotion(panel)
    _validate_uav_promotion_patch_for_apply(panel, dict(patch), review)
    canvas = _canvas_controller_for_promotion(panel)
    apply_plan = prepare_candidate_to_markup_apply(
        patch,
        canvas=canvas,
        operation_label="UAV candidate-to-markup",
    )
    target_kind = apply_plan.target_kind
    target = apply_plan.target
    target_ref = apply_plan.target_ref
    mutation_method = (
        f"add_{target_kind}"
        if apply_plan.operation == "create"
        else f"update_{target_kind}"
    )
    mutation = getattr(canvas, mutation_method, None)
    if not callable(mutation):
        raise ValueError(
            f"CanvasController.{mutation_method} is required for UAV canonical markup apply."
        )
    with canonical_markup_apply_transaction(canvas):
        try:
            mutation(target)
            _refresh_after_promotion_apply(
                panel,
                target_kind=target_kind,
                target_ref=target_ref,
            )
        except Exception as exc:
            rollback = rollback_candidate_to_markup_apply(
                apply_plan,
                canvas=canvas,
            )
            logger.exception(
                "uav_workspace.canonical_markup_apply_failed",
                extra={"rollback": rollback},
            )
            raise_for_candidate_to_markup_rollback_failure(
                rollback,
                original_error=exc,
            )
            raise
    result = {
        "schema_version": str(patch.get("schema_version") or "uav-markup-promotion.v2"),
        "target_kind": target_kind,
        "target_ref": target_ref,
        "operation": apply_plan.operation,
        "element_id": target_ref if target_kind == "element" else "",
        "feature_id": target_ref if target_kind == "feature" else "",
        "group_id": target_ref if target_kind == "group" else "",
        "markup_candidate_id": str(patch.get("markup_candidate_id") or ""),
        "decision_id": str(patch.get("decision_id") or ""),
        "expected_target_revision": apply_plan.expected_target_revision,
        "actual_target_revision": apply_plan.actual_target_revision,
        "applied": True,
        "apply_preview": apply_plan.preview,
    }
    setattr(panel, "uav_cv_markup_promotion_result", result)
    setattr(panel, "uav_cv_markup_promotion_patch", None)
    refresh_uav_cv_workspace(panel)
    return result


def _validate_uav_promotion_patch_for_apply(
    panel: object,
    patch: dict[str, Any],
    review: dict[str, Any],
) -> None:
    decision_id = str(patch.get("decision_id") or "").strip()
    if not decision_id or decision_id != str(review.get("decision_id") or "").strip():
        raise ValueError("UAV canonical markup patch decision_id is stale.")
    candidate_id = str(patch.get("markup_candidate_id") or "").strip()
    target_ref = str(patch.get("target_ref") or "").strip()
    target_kind = str(patch.get("target_kind") or "").strip()
    operation = str(patch.get("operation") or "").strip()
    expected_revision = str(patch.get("expected_target_revision") or "").strip()
    snapshot = UavCvAgentProvider().build_snapshot(
        plan=_current_uav_plan_for_provider(panel),
        run=_current_uav_run(panel),
        review=review,
    )
    outcome = UavCvAgentProvider().apply(
        CVModeAgentCommand(
            kind="cv.uav.prepare_markup_promotion_patch",
            expected_context_revision=str(snapshot.get("context_revision") or ""),
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": _current_uav_run(panel),
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "target_ref": target_ref,
                "operation": operation,
                "expected_target_revision": expected_revision,
            },
        )
    )
    if str(outcome.status or "") == "applied" and not outcome.diagnostics:
        expected = dict(dict(outcome.payload or {}).get("promotion_patch") or {})
        if str(expected.get("markup_candidate_id") or "") != candidate_id:
            raise ValueError(
                "UAV candidate-to-markup patch markup_candidate_id is stale."
            )
        for key, actual in (
            ("decision_id", decision_id),
            ("target_kind", target_kind),
            ("target_ref", target_ref),
            ("operation", operation),
            ("expected_target_revision", expected_revision),
        ):
            if str(expected.get(key) or "") != actual:
                raise ValueError(f"UAV canonical markup patch {key} is stale.")
        from screen_selector.cv.uav.promotion_payload import (
            require_matching_uav_promotion_operations,
        )

        require_matching_uav_promotion_operations(
            patch, expected, run_ref=str(review.get("run_ref") or ""),
        )
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(diagnostic.get("code") or "agent.cv.uav.markup_promotion_invalid")
    message = str(
        diagnostic.get("message") or "UAV candidate-to-markup patch failed validation."
    )
    raise ValueError(f"{code}: {message}")


def prepare_uav_cv_export_draft(panel: object) -> dict[str, Any]:
    _ensure_uav_workflow_ready("UAV evidence manifest")
    run_payload = _current_uav_run(panel)
    run_id = str(run_payload.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("UAV run is required before drafting an evidence manifest.")
    artifact_rows = _export_artifact_rows(run_payload)
    if not artifact_rows:
        raise ValueError("UAV run has no artifact refs for an evidence manifest.")
    stored_run = _mapping(getattr(panel, "uav_cv_stored_run", None))
    draft = {
        "schema_version": "uav-cv-export-manifest.v1",
        "session_id": str(
            getattr(panel, "uav_cv_session_id", None)
            or getattr(panel, "uav_session_id", None)
            or "uav_session"
        ),
        "run_id": run_id,
        "run_ref": str(stored_run.get("run_ref") or ""),
        "plan_ref": str(
            run_payload.get("plan_ref") or stored_run.get("plan_ref") or ""
        ),
        "source_refs": [
            str(item.get("source_ref") or "")
            for item in list(run_payload.get("inputs") or [])
            if isinstance(item, Mapping) and item.get("source_ref")
        ],
        "artifacts": artifact_rows,
        "review_required": True,
        "review_decision_refs": _accepted_review_refs(
            panel,
            run_payload=run_payload,
            artifact_rows=artifact_rows,
        ),
        "markup_refs_ref": _export_markup_refs_ref(panel, run_payload),
        "type_catalog_id": _export_type_catalog_id(panel),
        "metadata": {"draft_source": "uav_workspace"},
    }
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": run_payload,
                "export_draft": draft,
            },
        )
    )
    payload = dict(outcome.payload or {})
    export_draft = dict(payload.get("export_draft") or {})
    if not export_draft:
        raise ValueError("UAV agent did not return an evidence manifest draft.")
    setattr(panel, "uav_cv_export_draft", export_draft)
    setattr(panel, "uav_cv_export_draft_outcome", _agent_outcome_payload(outcome))
    refresh_uav_cv_workspace(panel)
    return export_draft


def apply_uav_cv_export_draft(panel: object) -> dict[str, Any]:
    _ensure_uav_workflow_ready("UAV export apply")
    from screen_selector.cv.uav.store import UavCvRunStore

    draft = _to_mapping(getattr(panel, "uav_cv_export_draft", None))
    if not draft:
        raise ValueError("UAV evidence manifest draft is required before applying.")
    store_root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    if not store_root:
        raise ValueError("UAV store root is not configured.")
    session_id = str(
        getattr(panel, "uav_cv_session_id", None)
        or getattr(panel, "uav_session_id", None)
        or str(draft.get("session_id") or "")
        or "uav_session"
    )
    artifact_keys = tuple(
        str(item.get("artifact_key") or "")
        for item in list(draft.get("artifacts") or [])
        if isinstance(item, Mapping) and item.get("artifact_key")
    )
    _validate_uav_export_draft_for_apply(panel, dict(draft))
    store = UavCvRunStore.at(store_root, session_id=session_id)
    store.write_export_manifest(
        run_id=str(draft.get("run_id") or ""),
        artifact_keys=artifact_keys,
        require_review=bool(draft.get("review_required", True)),
        metadata=dict(draft.get("metadata") or {}),
    )
    manifest = store.read_export_manifest().to_dict()
    setattr(panel, "uav_cv_export_manifest", manifest)
    setattr(panel, "uav_cv_export_draft", None)
    refresh_uav_cv_workspace(panel)
    return manifest


def _validate_uav_export_draft_for_apply(panel: object, draft: dict[str, Any]) -> None:
    outcome = UavCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={
                "plan": _current_uav_plan_for_provider(panel),
                "run": _current_uav_run(panel),
                "review": getattr(panel, "uav_cv_review_decision", None)
                or getattr(panel, "uav_review_decision", None),
                "export_draft": draft,
            },
        )
    )
    if str(outcome.status or "") == "preview" and not outcome.diagnostics:
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(diagnostic.get("code") or "agent.cv.uav.export_invalid")
    message = str(
        diagnostic.get("message") or "UAV evidence manifest failed validation."
    )
    raise ValueError(f"{code}: {message}")


def _accepted_uav_review_for_promotion(panel: object) -> dict[str, Any]:
    review = _to_mapping(
        getattr(panel, "uav_cv_review_decision", None)
        or getattr(panel, "uav_review_decision", None)
    )
    if not review:
        review = _to_mapping(
            getattr(panel, "uav_cv_review_draft", None)
            or getattr(panel, "uav_review_draft", None)
        )
    root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel, "uav_store_root", None
    )
    session_id = str(
        getattr(panel, "uav_cv_session_id", None)
        or getattr(panel, "uav_session_id", None)
        or ""
    ).strip()
    if root or session_id:
        if not root or not session_id:
            raise ValueError("UAV persisted markup requires store_root and session_id.")
        from screen_selector.cv.uav.store import UavCvRunStore

        # Cache/draft supplies lookup identity, never persisted decision authority.
        run_id = str(
            _current_uav_run(panel).get("run_id") or review.get("run_id") or ""
        ).strip()
        candidate_id = _selected_markup_candidate_id(panel) or str(
            review.get("markup_candidate_id") or ""
        ).strip()
        if not run_id or not candidate_id:
            raise ValueError("UAV persisted review requires run_id and markup_candidate_id.")
        store = UavCvRunStore.at(root, session_id=session_id)
        run_ref, _ = store._find_run_payload(run_id)
        # This is a journal snapshot, not a lock across the later Canvas transaction.
        # Inspect the latest matching row, including rejected/needs_rework.
        review = next(
            (
                decision.to_dict()
                for decision in reversed(store.list_review_decisions())
                if decision.run_id == run_id
                and (not decision.run_ref or decision.run_ref == run_ref)
                and decision.markup_candidate_id == candidate_id
            ),
            {},
        )
    if not review:
        raise ValueError(
            "UAV accepted candidate decision is required for candidate-to-markup apply."
        )
    if str(review.get("decision") or "").strip().lower() != "accepted":
        raise ValueError(
            "UAV candidate-to-markup apply requires an accepted candidate decision."
        )
    return dict(review)


def _load_persisted_uav_markup_state(panel: object) -> dict[str, Any]:
    root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "uav_cv_session_id", None)
        or getattr(panel, "uav_session_id", None)
        or ""
    ).strip()
    if not root and not session_id:
        return {}
    if not root or not session_id:
        raise ValueError("UAV persisted markup requires store_root and session_id.")
    from screen_selector.cv.uav.store import UavCvRunStore

    store = UavCvRunStore.at(root, session_id=session_id)
    manifest = store.read_manifest()
    run_refs = tuple(getattr(manifest, "run_refs", ()) or ())
    if not run_refs:
        return {}
    run_ref = str(run_refs[-1])
    run_payload = _read_stored_uav_run_payload(store.layout.root, run_ref)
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
                ((store.layout.root / run_ref).parent / artifact_ref).relative_to(
                    store.layout.root
                )
            )
    markup_refs: dict[str, Any] = {}
    if markup_refs_ref:
        payload = json.loads(
            (store.layout.root / markup_refs_ref).read_text(encoding="utf-8")
        )
        if not isinstance(payload, dict):
            raise ValueError("Stored UAV markup_refs payload must be a JSON object.")
        markup_refs = payload
        markup_refs["markup_refs_ref"] = markup_refs_ref
    review = _latest_uav_review_for_run(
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
    setattr(panel, "uav_cv_run", run_payload)
    if markup_refs:
        setattr(panel, "uav_cv_markup_refs", markup_refs)
        setattr(panel, "uav_cv_markup_links", _markup_links_payload(markup_refs))
    if markup_refs_ref:
        setattr(panel, "uav_cv_markup_refs_ref", markup_refs_ref)
    if review is not None:
        setattr(panel, "uav_cv_review_decision", state["review"])
    return state


def _latest_uav_review_for_run(
    decisions: tuple[object, ...],
    *,
    run_id: str,
    run_ref: str,
) -> object | None:
    for decision in reversed(decisions):
        if str(getattr(decision, "decision", "") or "").strip().lower() != "accepted":
            continue
        if str(getattr(decision, "run_id", "") or "") != run_id:
            continue
        decision_run_ref = str(getattr(decision, "run_ref", "") or "")
        if decision_run_ref and decision_run_ref != run_ref:
            continue
        if not str(getattr(decision, "markup_candidate_id", "") or "").strip():
            continue
        return decision
    return None


def _build_persisted_uav_promotion_patch(
    panel: object,
    *,
    run_id: str,
    markup_candidate_id: str,
    target_ref: str,
    operation: str,
    expected_target_revision: str,
) -> dict[str, Any]:
    root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "uav_cv_session_id", None)
        or getattr(panel, "uav_session_id", None)
        or ""
    ).strip()
    if not root and not session_id:
        return {}
    if not root or not session_id:
        raise ValueError("UAV persisted markup requires store_root and session_id.")
    from screen_selector.cv.uav.store import UavCvRunStore

    return UavCvRunStore.at(root, session_id=session_id).build_markup_promotion_patch(
        run_id=run_id,
        markup_candidate_id=markup_candidate_id,
        target_ref=target_ref,
        operation=operation,
        expected_target_revision=expected_target_revision,
    )


def _attach_persisted_uav_markup_refs_to_patch(
    panel: object,
    patch: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        getattr(panel, "uav_cv_markup_refs_ref", None)
        or getattr(panel, "uav_markup_refs_ref", None)
        or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    operations = [
        item for item in list(patch.get("operations") or []) if isinstance(item, dict)
    ]
    if len(operations) != 1 or not isinstance(operations[0].get("payload"), dict):
        raise ValueError("UAV canonical markup patch must contain one target payload.")
    properties = operations[0]["payload"].setdefault("properties", {})
    if not isinstance(properties, dict):
        raise ValueError("UAV canonical markup target properties must be an object.")
    properties["markup_refs_ref"] = markup_refs_ref
    properties["mode_package_ref"] = markup_refs_ref


def _selected_markup_candidate_id(panel: object) -> str:
    return str(
        getattr(panel, "uav_cv_selected_markup_candidate_id", None)
        or getattr(panel, "uav_selected_markup_candidate_id", None)
        or ""
    ).strip()


def _promotion_target_ref(markup_candidate_id: str) -> str:
    return f"uav_{_safe_run_component(markup_candidate_id)}"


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
    raise ValueError("CanvasController is required for UAV candidate-to-markup apply.")


def _promotion_preview_canvas(panel: object) -> object | None:
    try:
        return _canvas_controller_for_promotion(panel)
    except ValueError:
        return None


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
    refresh_tree = getattr(info, "refresh_element_tree", None)
    if callable(refresh_tree) and target_kind == "element":
        try:
            refresh_tree(target_ref)
        except TypeError:
            refresh_tree()


def _current_uav_run_id(panel: object, plan: object) -> str:
    explicit = str(
        getattr(panel, "uav_cv_run_id", None)
        or getattr(panel, "uav_run_id", None)
        or ""
    ).strip()
    if explicit:
        return explicit
    plan_id = str(getattr(plan, "plan_id", "") or "plan")
    # Keep timestamp precision; only generated run IDs need the stricter alphabet.
    generated = f"uav_{_safe_run_component(plan_id)}_{_safe_run_component(_utc_stamp())}"
    return generated.replace(".", "_")


def _current_uav_max_telemetry_gap_ms(panel: object) -> float | None:
    value = getattr(panel, "uav_cv_max_telemetry_time_gap_ms", None)
    if value is None:
        value = getattr(panel, "uav_max_telemetry_time_gap_ms", None)
    if value in (None, ""):
        return None
    return float(value)


def _read_stored_uav_run_payload(root: Path, run_ref: str) -> dict[str, Any]:
    payload = json.loads((root / run_ref).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Stored UAV run payload must be a JSON object.")
    return payload


def _restore_latest_uav_workspace_artifacts(
    panel: object,
    root: Path,
    run_ref: str,
    run_payload: Mapping[str, Any],
) -> None:
    source_bundle = _read_run_json_artifact(root, run_ref, run_payload, "source_bundle")
    source_inputs = _read_run_jsonl_artifact(
        root, run_ref, run_payload, "source_inputs"
    )
    telemetry = _read_run_json_artifact(root, run_ref, run_payload, "telemetry")
    calibration = _read_run_json_artifact(root, run_ref, run_payload, "calibration")
    if source_bundle:
        setattr(panel, "uav_cv_source_bundle", source_bundle)
        setattr(
            panel,
            "uav_cv_source_import",
            {
                "source_bundle": source_bundle,
                "source_refs": [
                    str(item.get("source_ref") or "")
                    for item in source_inputs
                    if isinstance(item, Mapping) and item.get("source_ref")
                ],
            },
        )
    if telemetry:
        setattr(
            panel, "uav_cv_telemetry_bundle", _restored_telemetry_summary(telemetry)
        )
    if calibration:
        setattr(
            panel,
            "uav_cv_calibration_bundle",
            _restored_calibration_summary(calibration),
        )


def _restore_latest_uav_review_export_state(
    panel: object,
    store: object,
    run_ref: str,
    run_payload: Mapping[str, Any],
) -> None:
    run_id = str(run_payload.get("run_id") or "").strip()
    if not run_id:
        return
    setattr(panel, "uav_cv_review_draft", None)
    setattr(panel, "uav_cv_export_draft", None)
    decisions = [
        decision.to_dict()
        for decision in store.list_review_decisions()
        if decision.run_id == run_id
        and (not decision.run_ref or decision.run_ref == run_ref)
    ]
    if decisions:
        setattr(panel, "uav_cv_review_decision", decisions[-1])
    else:
        setattr(panel, "uav_cv_review_decision", None)
    export_path = store.layout.exports_dir / "export_manifest.json"
    if export_path.exists():
        export = store.read_export_manifest()
        if export.run_id == run_id:
            setattr(panel, "uav_cv_export_manifest", export.to_dict())
        else:
            setattr(panel, "uav_cv_export_manifest", None)
    else:
        setattr(panel, "uav_cv_export_manifest", None)


def _restore_latest_uav_preflight_report(
    panel: object,
    root: Path,
    run_ref: str,
    run_payload: Mapping[str, Any],
) -> None:
    trace = _read_run_json_artifact(root, run_ref, run_payload, "trace")
    preflight = next(
        (
            _mapping(item)
            for item in list(trace.get("traces") or [])
            if isinstance(item, Mapping) and item.get("stage") == "preflight"
        ),
        {},
    )
    if not preflight:
        setattr(panel, "uav_cv_preflight_report", None)
        return
    setattr(
        panel,
        "uav_cv_preflight_report",
        {
            "status": str(preflight.get("status") or ""),
            "diagnostics": [
                dict(item)
                for item in list(preflight.get("diagnostics") or [])
                if isinstance(item, Mapping)
            ],
            "source_bundle": dict(_mapping(preflight.get("source_bundle"))),
            "inputs": dict(_mapping(preflight.get("inputs"))),
            "telemetry": dict(_mapping(preflight.get("telemetry"))),
            "calibration": dict(_mapping(preflight.get("calibration"))),
        },
    )


def _utc_stamp() -> str:
    from screen_selector.cv.uav.domain.manifests import utc_now

    return utc_now()


def _safe_run_component(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "").strip())
    cleaned = cleaned.strip("._-")
    return cleaned or "run"


def uav_workspace_snapshot(panel: object) -> dict[str, Any]:
    plan = _current_uav_plan(panel)
    plan_dry_run = _mapping(getattr(panel, "uav_cv_plan_dry_run_preview", None))
    selected_dry_run_candidate_id = str(
        getattr(
            panel,
            "uav_cv_selected_plan_dry_run_candidate_id",
            "",
        )
        or ""
    ).strip()
    source_import = getattr(panel, "uav_cv_source_import", None) or getattr(
        panel,
        "uav_source_import",
        None,
    )
    source_bundle = (
        getattr(panel, "uav_cv_source_bundle", None)
        or getattr(panel, "uav_source_bundle", None)
        or getattr(source_import, "source_bundle", None)
        or getattr(plan, "source_bundle", None)
    )
    inputs = get_current_uav_inputs(panel)
    telemetry = _current_uav_telemetry(panel)
    calibration = _current_uav_calibration(panel)
    preflight = getattr(panel, "uav_cv_preflight_report", None) or getattr(
        panel,
        "uav_preflight_report",
        None,
    )
    run = getattr(panel, "uav_cv_run", None) or getattr(panel, "uav_run", None)
    review = (
        getattr(panel, "uav_cv_review_draft", None)
        or getattr(panel, "uav_cv_review_decision", None)
        or getattr(panel, "uav_review_decision", None)
        or getattr(panel, "uav_review_draft", None)
    )
    export = (
        getattr(panel, "uav_cv_export_draft", None)
        or getattr(panel, "uav_cv_export_manifest", None)
        or getattr(panel, "uav_export_manifest", None)
        or getattr(panel, "uav_export_draft", None)
    )
    promotion = getattr(panel, "uav_cv_markup_promotion_patch", None) or getattr(
        panel, "uav_cv_markup_promotion_result", None
    )
    promotion_summary = _promotion_summary(
        promotion,
        canvas=_promotion_preview_canvas(panel),
    )
    canonical_evidence = _uav_canonical_markup_evidence_summary(
        panel,
        promotion_summary=promotion_summary,
    )
    return {
        "workflow": _uav_workflow_summary(),
        "plan": _plan_summary(plan),
        "plan_dry_run": plan_dry_run,
        "plan_dry_run_diff": _uav_plan_dry_run_diff(plan, plan_dry_run),
        "plan_dry_run_source_preview": _uav_plan_dry_run_source_preview(
            panel,
            plan_dry_run,
            selected_candidate_id=selected_dry_run_candidate_id,
        ),
        "plan_dry_run_temporal_preview": _uav_plan_dry_run_temporal_preview(
            panel,
            plan_dry_run,
            selected_candidate_id=selected_dry_run_candidate_id,
        ),
        "source": _source_summary(source_import, source_bundle, inputs),
        "telemetry": _telemetry_summary(telemetry, preflight),
        "calibration": _calibration_summary(calibration, preflight),
        "preflight": _preflight_summary(preflight),
        "run": _run_summary(run),
        "evidence": _evidence_summary(run, export),
        "markup_links": _markup_links_summary(
            getattr(panel, "uav_cv_markup_links", None)
        ),
        "review_draft": _review_summary(review),
        "promotion_patch": promotion_summary,
        "canonical_evidence": canonical_evidence,
        "export_draft": _export_summary(export),
    }


def _current_uav_plan_for_provider(panel: object) -> object:
    from screen_selector.cv.uav.domain.plans import UavCvPlan

    plan = _current_uav_plan(panel)
    if plan is None:
        return None
    if isinstance(plan, UavCvPlan):
        return plan
    if isinstance(plan, Mapping):
        return UavCvPlan.from_dict(dict(plan))
    return plan


def _current_uav_run(panel: object) -> dict[str, Any]:
    return _to_mapping(
        getattr(panel, "uav_cv_run", None) or getattr(panel, "uav_run", None)
    )


def _current_uav_telemetry(panel: object) -> object:
    return getattr(panel, "uav_cv_telemetry_bundle", None) or getattr(
        panel,
        "uav_telemetry_bundle",
        None,
    )


def _current_uav_calibration(panel: object) -> object:
    return getattr(panel, "uav_cv_calibration_bundle", None) or getattr(
        panel,
        "uav_calibration_bundle",
        None,
    )


def _uav_surface_enabled(panel: object) -> bool:
    from screen_selector.cv.image_mode_policy import domain_workspace_visible
    mode = cv_app_mode_for_panel(panel, context="UavCvWorkspace")
    return mode is not None and domain_workspace_visible(mode, AppMode.UAV)


def _uav_workflow_summary() -> dict[str, Any]:
    return dict(uav_workflow_status())


def _ensure_uav_workflow_ready(operation: str) -> None:
    workflow = _uav_workflow_summary()
    if bool(workflow.get("workflow_ready")):
        return
    reason = str(workflow.get("blocked_reason") or "uav_core_workflow_not_ready")
    raise RuntimeError(
        f"{operation} is blocked: UAV full workflow is not ready ({reason})."
    )


def _ensure_uav_core_capability(capability: str, operation: str) -> None:
    workflow = _uav_workflow_summary()
    if bool(workflow.get(capability)):
        return
    reason = str(workflow.get("blocked_reason") or "uav_core_workflow_not_ready")
    raise RuntimeError(
        f"{operation} is blocked: UAV capability {capability!r} is not ready "
        f"({reason})."
    )


def _plan_summary(plan: object) -> dict[str, Any]:
    payload = _to_mapping(plan)
    actions = list(payload.get("actions") or [])
    source_bundle = _mapping(payload.get("source_bundle"))
    return {
        "available": bool(payload),
        "plan_id": str(payload.get("plan_id") or ""),
        "mission_id": str(payload.get("mission_id") or ""),
        "cv_mode": str(payload.get("cv_mode") or ""),
        "source_kind": str(source_bundle.get("source_kind") or ""),
        "action_count": len(actions),
    }


def _run_summary(run: object) -> dict[str, Any]:
    payload = _to_mapping(run)
    artifact_refs = _mapping(payload.get("artifact_refs"))
    diagnostics = list(payload.get("diagnostics") or _diagnostic_payloads(run))
    output_summary = _uav_output_summary(payload)
    return {
        "available": bool(payload),
        "run_id": str(payload.get("run_id") or ""),
        "status": str(payload.get("status") or ""),
        "diagnostics": len(diagnostics),
        "diagnostic_rows": [_diagnostic_row(item) for item in diagnostics],
        "artifact_ref_count": len(artifact_refs),
        "detection_count": output_summary["detections"],
        "track_count": output_summary["tracks"],
        "geo_observation_count": output_summary["geo_observations"],
        "quality_count": output_summary["quality"],
        "quality_failed": output_summary["quality_failed"],
        "quality_codes": output_summary["quality_codes"],
    }


def _evidence_summary(run: object, export: object) -> dict[str, Any]:
    run_payload = _to_mapping(run)
    export_payload = _to_mapping(export)
    artifact_refs = _mapping(run_payload.get("artifact_refs"))
    export_artifacts = [
        item
        for item in list(export_payload.get("artifacts") or [])
        if isinstance(item, Mapping)
    ]
    keys = sorted(str(key) for key in artifact_refs)
    return {
        "available": bool(artifact_refs or export_artifacts),
        "artifact_ref_count": len(artifact_refs),
        "artifact_keys": keys,
        "artifact_refs": {str(key): str(artifact_refs[key]) for key in keys},
        "telemetry_ref": str(artifact_refs.get("telemetry") or ""),
        "calibration_ref": str(artifact_refs.get("calibration") or ""),
        "report_ref": str(artifact_refs.get("report") or ""),
        "exported_artifacts": len(export_artifacts),
        "has_detections": bool(artifact_refs.get("detections")),
        "has_tracks": bool(artifact_refs.get("tracks")),
        "has_geo_observations": bool(artifact_refs.get("geo_observations")),
        "has_quality_metrics": bool(artifact_refs.get("quality_metrics")),
    }


def _markup_links_summary(markup_links: object) -> dict[str, Any]:
    payload = _to_mapping(markup_links)
    by_kind = _mapping(payload.get("by_evidence_kind"))
    links = [
        dict(item)
        for item in list(payload.get("links") or [])
        if isinstance(item, Mapping)
    ]
    return {
        "available": bool(payload),
        "candidate_count": int(payload.get("candidate_count") or len(links)),
        "type_catalog_id": str(payload.get("type_catalog_id") or ""),
        "markup_refs_ref": str(payload.get("markup_refs_ref") or ""),
        "by_evidence_kind": {str(key): int(by_kind.get(key) or 0) for key in by_kind},
        "links": links,
        "links_truncated": bool(payload.get("links_truncated")),
        "diagnostic_codes": [
            str(item)
            for item in list(payload.get("diagnostic_codes") or [])
            if str(item)
        ],
    }


def _markup_links_payload(markup_refs: Mapping[str, Any]) -> dict[str, Any]:
    refs = [
        dict(item)
        for item in list(markup_refs.get("refs") or [])
        if isinstance(item, Mapping)
    ]
    by_kind: dict[str, int] = {}
    for ref in refs:
        kind = str(ref.get("evidence_kind") or "unknown")
        by_kind[kind] = by_kind.get(kind, 0) + 1
    return {
        "candidate_count": int(
            dict(markup_refs.get("summary", {}) or {}).get("candidate_count")
            or len(refs)
        ),
        "type_catalog_id": str(markup_refs.get("type_catalog_id") or "uav"),
        "markup_refs_ref": str(markup_refs.get("markup_refs_ref") or ""),
        "by_evidence_kind": by_kind,
        "links": refs,
        "links_truncated": False,
    }


def _default_review_artifact_ref(run_payload: Mapping[str, Any]) -> str:
    refs = _mapping(run_payload.get("artifact_refs"))
    for key in ("report", "detections", "segments", "tracks", "geo_observations"):
        ref = str(refs.get(key) or "").strip()
        if ref:
            return ref
    for key in sorted(refs):
        ref = str(refs.get(key) or "").strip()
        if ref:
            return ref
    return ""


def _default_review_target(
    panel: object, run_payload: Mapping[str, Any]
) -> dict[str, str]:
    selected_candidate_id = str(
        getattr(panel, "uav_cv_selected_markup_candidate_id", None)
        or getattr(panel, "uav_selected_markup_candidate_id", None)
        or ""
    ).strip()
    markup_links = _mapping(getattr(panel, "uav_cv_markup_links", None))
    links = [
        dict(item)
        for item in list(markup_links.get("links") or [])
        if isinstance(item, Mapping)
    ]
    if selected_candidate_id:
        for item in links:
            if str(item.get("markup_candidate_id") or "") == selected_candidate_id:
                return _review_target_from_markup_link(item, markup_links)
        raise ValueError(
            "Selected UAV markup_candidate_id is not present in current markup links."
        )
    if len(links) == 1:
        return _review_target_from_markup_link(links[0], markup_links)
    if len(links) > 1:
        raise ValueError(
            "Multiple UAV markup candidates are available; select "
            "uav_cv_selected_markup_candidate_id before preparing review."
        )
    return {
        "artifact_ref": _default_review_artifact_ref(run_payload),
        "target_ref": str(run_payload.get("run_id") or ""),
    }


def _review_target_from_markup_link(
    link: Mapping[str, Any],
    markup_links: Mapping[str, Any],
) -> dict[str, str]:
    candidate_id = str(link.get("markup_candidate_id") or "").strip()
    artifact_ref = str(link.get("source_artifact_ref") or "").strip()
    if not artifact_ref:
        artifact_ref = str(markup_links.get("markup_refs_ref") or "").strip()
    if not candidate_id:
        raise ValueError("UAV markup link is missing markup_candidate_id.")
    if not artifact_ref:
        raise ValueError("UAV markup link is missing source artifact ref.")
    return {
        "artifact_ref": artifact_ref,
        "target_ref": "",
        "markup_candidate_id": candidate_id,
        "type_catalog_id": str(link.get("type_catalog_id") or ""),
        "type_id": str(link.get("type_id") or ""),
    }


def _export_artifact_rows(run_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, ref in sorted(_mapping(run_payload.get("artifact_refs")).items()):
        artifact_key = str(key or "").strip()
        artifact_ref = str(ref or "").strip()
        if not artifact_key or not artifact_ref:
            continue
        rows.append(
            {
                "artifact_key": artifact_key,
                "artifact_ref": artifact_ref,
                "artifact_role": f"uav_{artifact_key}",
            }
        )
    for action_id, output in sorted(_mapping(run_payload.get("outputs")).items()):
        output_payload = _mapping(output)
        for key, artifact in sorted(_mapping(output_payload.get("artifacts")).items()):
            artifact_payload = _mapping(artifact)
            artifact_key = str(key or "").strip()
            artifact_ref = str(
                artifact_payload.get("path") or artifact_payload.get("ref") or ""
            ).strip()
            if not artifact_key or not artifact_ref:
                continue
            row = {
                "action_id": str(action_id or ""),
                "artifact_key": artifact_key,
                "artifact_ref": artifact_ref,
                "artifact_role": str(
                    artifact_payload.get("artifact_role") or f"uav_{artifact_key}"
                ),
            }
            artifact_format = str(artifact_payload.get("format") or "").strip()
            media_type = str(artifact_payload.get("media_type") or "").strip()
            if artifact_format:
                row["format"] = artifact_format
            if media_type:
                row["media_type"] = media_type
            if "review_required" in artifact_payload:
                row["review_required"] = bool(artifact_payload.get("review_required"))
            rows.append(row)
    return rows


def _accepted_review_refs(
    panel: object,
    *,
    run_payload: Mapping[str, Any] | None = None,
    artifact_rows: list[dict[str, Any]] | None = None,
) -> list[str]:
    refs: list[str] = []
    review = _to_mapping(
        getattr(panel, "uav_cv_review_draft", None)
        or getattr(panel, "uav_cv_review_decision", None)
        or getattr(panel, "uav_review_decision", None)
    )
    if review.get("decision") == "accepted":
        decision_id = str(review.get("decision_id") or "").strip()
        if decision_id:
            refs.append(f"review/decisions.jsonl#{_safe_run_component(decision_id)}")
    refs.extend(
        _accepted_review_refs_from_store(
            panel,
            run_payload=run_payload,
            artifact_rows=artifact_rows,
        )
    )
    return list(dict.fromkeys(refs))


def _export_markup_refs_ref(panel: object, run_payload: Mapping[str, Any]) -> str:
    markup_links = _mapping(getattr(panel, "uav_cv_markup_links", None))
    ref = str(markup_links.get("markup_refs_ref") or "").strip()
    if ref:
        return ref
    artifact_refs = _mapping(run_payload.get("artifact_refs"))
    return str(artifact_refs.get("markup_refs") or "").strip()


def _export_type_catalog_id(panel: object) -> str:
    markup_links = _mapping(getattr(panel, "uav_cv_markup_links", None))
    return str(markup_links.get("type_catalog_id") or "uav").strip()


def _accepted_review_refs_from_store(
    panel: object,
    *,
    run_payload: Mapping[str, Any] | None,
    artifact_rows: list[dict[str, Any]] | None,
) -> list[str]:
    store_root = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    if not store_root:
        return []
    run = _mapping(run_payload or _current_uav_run(panel))
    run_id = str(run.get("run_id") or "").strip()
    if not run_id:
        return []
    session_id = str(
        getattr(panel, "uav_cv_session_id", None)
        or getattr(panel, "uav_session_id", None)
        or "uav_session"
    )
    stored_run = _mapping(getattr(panel, "uav_cv_stored_run", None))
    run_ref = str(stored_run.get("run_ref") or run.get("run_ref") or "").strip()
    artifacts = (
        artifact_rows if artifact_rows is not None else _export_artifact_rows(run)
    )
    artifact_ref_set = {
        str(item.get("artifact_ref") or "").strip()
        for item in list(artifacts or [])
        if isinstance(item, Mapping) and str(item.get("artifact_ref") or "").strip()
    }
    has_markup_refs_artifact = any(
        str(item).replace("\\", "/").endswith("markup_refs.json")
        for item in artifact_ref_set
    )
    try:
        from screen_selector.cv.uav.store import UavCvRunStore

        decisions = UavCvRunStore.at(
            store_root, session_id=session_id
        ).list_review_decisions()
    except Exception:
        logger.exception("uav_workspace_accepted_review_refs_from_store_failed")
        return []
    refs: list[str] = []
    for decision in decisions:
        if str(getattr(decision, "run_id", "") or "") != run_id:
            continue
        decision_run_ref = str(getattr(decision, "run_ref", "") or "").strip()
        if run_ref and decision_run_ref and decision_run_ref != run_ref:
            continue
        artifact_ref = str(getattr(decision, "artifact_ref", "") or "").strip()
        if (
            artifact_ref_set
            and artifact_ref not in artifact_ref_set
            and not (
                has_markup_refs_artifact
                and str(getattr(decision, "markup_candidate_id", "") or "").strip()
            )
        ):
            continue
        if str(getattr(decision, "decision", "") or "") != "accepted":
            continue
        decision_id = str(getattr(decision, "decision_id", "") or "").strip()
        if decision_id:
            refs.append(f"review/decisions.jsonl#{_safe_run_component(decision_id)}")
    return refs


def _agent_outcome_payload(outcome: object) -> dict[str, Any]:
    return {
        "status": str(getattr(outcome, "status", "") or ""),
        "payload": dict(getattr(outcome, "payload", {}) or {}),
        "diagnostics": list(getattr(outcome, "diagnostics", ()) or ()),
        "revert_token": dict(getattr(outcome, "revert_token", {}) or {}),
    }


def _source_summary(
    source_import: object,
    source_bundle: object,
    inputs: object,
) -> dict[str, Any]:
    import_payload = _to_mapping(source_import)
    bundle_payload = _mapping(import_payload.get("source_bundle"))
    if not bundle_payload:
        bundle_payload = _to_mapping(source_bundle)
    source_refs = list(import_payload.get("source_refs") or _input_source_refs(inputs))
    media_refs = list(bundle_payload.get("media_refs") or [])
    return {
        "available": bool(import_payload or bundle_payload or source_refs),
        "source_id": str(bundle_payload.get("source_id") or ""),
        "source_kind": str(bundle_payload.get("source_kind") or ""),
        "media_count": len(media_refs),
        "frame_count": len(source_refs) or len(media_refs),
        "frame_index_ref": str(bundle_payload.get("frame_index_ref") or ""),
    }


def _preflight_summary(preflight: object) -> dict[str, Any]:
    payload = _to_mapping(preflight)
    diagnostics = list(payload.get("diagnostics") or _diagnostic_payloads(preflight))
    return {
        "available": bool(payload or preflight is not None),
        "status": str(payload.get("status") or ""),
        "diagnostics": len(diagnostics),
        "diagnostic_rows": [_diagnostic_row(item) for item in diagnostics],
        "errors": sum(
            1 for item in diagnostics if _diagnostic_severity(item) == "error"
        ),
    }


def _telemetry_summary(telemetry: object, preflight: object) -> dict[str, Any]:
    payload = _to_mapping(telemetry)
    if not payload:
        preflight_payload = _to_mapping(preflight)
        payload = _mapping(preflight_payload.get("telemetry"))
    samples = list(payload.get("samples") or [])
    sample_count = int(payload.get("sample_count") or len(samples) or 0)
    return {
        "available": bool(payload and sample_count > 0),
        "telemetry_id": str(payload.get("telemetry_id") or ""),
        "source_ref": str(payload.get("source_ref") or ""),
        "sample_count": sample_count,
        "time_range_ms": list(payload.get("time_range_ms") or []),
    }


def _calibration_summary(calibration: object, preflight: object) -> dict[str, Any]:
    payload = _to_mapping(calibration)
    if not payload:
        preflight_payload = _to_mapping(preflight)
        payload = _mapping(preflight_payload.get("calibration"))
    image_size = _mapping(payload.get("image_size"))
    return {
        "available": bool(payload and payload.get("calibration_id")),
        "calibration_id": str(payload.get("calibration_id") or ""),
        "camera_model": str(payload.get("camera_model") or ""),
        "image_width": int(image_size.get("width") or 0),
        "image_height": int(image_size.get("height") or 0),
    }


def _review_summary(review: object) -> dict[str, Any]:
    payload = _to_mapping(review)
    decision = str(payload.get("decision") or "")
    return {
        "available": bool(payload),
        "decision_id": str(payload.get("decision_id") or ""),
        "decision": decision,
        "state": decision or "not_reviewed",
        "target_ref": str(payload.get("target_ref") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "run_id": str(payload.get("run_id") or ""),
        "artifact_ref": str(payload.get("artifact_ref") or ""),
    }


def _promotion_summary(
    promotion: object,
    *,
    canvas: object | None = None,
) -> dict[str, Any]:
    from screen_selector.cv.candidate_to_markup import (
        summarize_candidate_to_markup_apply_preview,
    )

    payload = _to_mapping(promotion)
    operations = [
        item
        for item in list(payload.get("operations") or [])
        if isinstance(item, Mapping)
    ]
    return {
        "available": bool(payload),
        "schema_version": str(payload.get("schema_version") or ""),
        "state": "applied" if payload.get("applied") else "draft",
        "target_kind": str(payload.get("target_kind") or ""),
        "target_ref": str(payload.get("target_ref") or ""),
        "operation": str(payload.get("operation") or ""),
        "element_id": str(payload.get("element_id") or ""),
        "feature_id": str(payload.get("feature_id") or ""),
        "group_id": str(payload.get("group_id") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "decision_id": str(payload.get("decision_id") or ""),
        "operations": len(operations),
        "apply_preview": summarize_candidate_to_markup_apply_preview(
            payload,
            canvas=canvas,
            operation_label="UAV candidate-to-markup",
        ),
    }


def _uav_plan_dry_run_source_preview(
    panel: object,
    dry_run: Mapping[str, Any],
    *,
    selected_candidate_id: str,
) -> dict[str, Any]:
    return build_uav_plan_dry_run_source_preview(
        lambda source_ref: _uav_source_image(panel, source_ref),
        dry_run,
        selected_candidate_id=selected_candidate_id,
    )


def _uav_plan_dry_run_temporal_preview(
    panel: object,
    dry_run: Mapping[str, Any],
    *,
    selected_candidate_id: str,
) -> dict[str, Any]:
    return build_uav_plan_dry_run_temporal_preview(
        lambda source_ref: _uav_source_image(panel, source_ref),
        dry_run,
        selected_candidate_id=selected_candidate_id,
    )


def _uav_plan_dry_run_diff(
    active_plan: object,
    dry_run: Mapping[str, Any],
) -> dict[str, Any]:
    return build_uav_plan_dry_run_diff(active_plan, dry_run)


def _export_summary(export: object) -> dict[str, Any]:
    payload = _to_mapping(export)
    artifacts = [
        item
        for item in list(payload.get("artifacts") or [])
        if isinstance(item, Mapping)
    ]
    review_refs = [
        str(item)
        for item in list(payload.get("review_decision_refs") or [])
        if str(item or "").strip()
    ]
    if str(payload.get("review_decision_ref") or "").strip():
        review_refs.append(str(payload.get("review_decision_ref")))
    return {
        "available": bool(payload),
        "run_id": str(payload.get("run_id") or ""),
        "artifacts": len(artifacts),
        "review_required": bool(payload.get("review_required", True)),
        "review_ref_count": len(review_refs),
        "markup_refs_ref": str(payload.get("markup_refs_ref") or ""),
        "type_catalog_id": str(payload.get("type_catalog_id") or ""),
        "state": "exported" if payload.get("created_at") else "draft",
    }


def _input_source_refs(inputs: object) -> list[str]:
    source_refs = getattr(inputs, "source_refs", None)
    if callable(source_refs):
        return [str(item) for item in source_refs()]
    frames = getattr(inputs, "frames", None)
    if isinstance(frames, Mapping):
        return [str(item) for item in frames.keys()]
    return []


def _uav_output_summary(run_payload: Mapping[str, Any]) -> dict[str, Any]:
    detections = 0
    tracks = 0
    geo_observations = 0
    quality = 0
    quality_failed = 0
    quality_codes: list[str] = []
    for output in _mapping(run_payload.get("outputs")).values():
        if not isinstance(output, Mapping):
            continue
        data = _mapping(output.get("data"))
        uav = _mapping(data.get("uav"))
        detection_rows = [
            item
            for item in list(uav.get("detections") or [])
            if isinstance(item, Mapping)
        ]
        track_rows = [
            item for item in list(uav.get("tracks") or []) if isinstance(item, Mapping)
        ]
        geo_rows = [
            item
            for item in list(uav.get("geo_observations") or [])
            if isinstance(item, Mapping)
        ]
        quality_rows = [
            item for item in list(uav.get("quality") or []) if isinstance(item, Mapping)
        ]
        detections += len(detection_rows)
        tracks += len(track_rows)
        geo_observations += len(geo_rows)
        quality += len(quality_rows)
        quality_failed += sum(1 for item in quality_rows if item.get("passed") is False)
        quality_codes.extend(_quality_code(item) for item in quality_rows)
    return {
        "detections": detections,
        "tracks": tracks,
        "geo_observations": geo_observations,
        "quality": quality,
        "quality_failed": quality_failed,
        "quality_codes": sorted({code for code in quality_codes if code}),
    }


def _quality_code(row: Mapping[str, Any]) -> str:
    for key in ("code", "metric", "name", "status"):
        value = str(row.get(key) or "").strip()
        if value:
            return value
    return ""


def _diagnostic_payloads(value: object) -> list[dict[str, Any]]:
    raw = getattr(value, "diagnostics", None)
    if raw is None:
        return []
    payloads: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, Mapping):
            payloads.append(dict(item))
            continue
        to_dict = getattr(item, "to_dict", None)
        if callable(to_dict):
            diagnostic = to_dict()
            if isinstance(diagnostic, Mapping):
                payloads.append(dict(diagnostic))
    return payloads


def _diagnostic_severity(value: object) -> str:
    if isinstance(value, Mapping):
        return str(value.get("severity") or "").strip().lower()
    return str(getattr(value, "severity", "") or "").strip().lower()


def _diagnostic_row(value: object) -> dict[str, str]:
    payload = _to_mapping(value)
    return {
        "severity": str(payload.get("severity") or "info"),
        "code": str(payload.get("code") or "diagnostic"),
        "message": str(payload.get("message") or ""),
        "action_id": str(payload.get("action_id") or ""),
        "step_type": str(payload.get("step_type") or ""),
    }
