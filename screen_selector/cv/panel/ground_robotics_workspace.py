from __future__ import annotations

from ui_common import notifications

import logging
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.candidate_to_markup import (
    require_single_canonical_markup_operation,
)
from screen_selector.cv.ground_robotics.agent_provider import (
    GroundRoboticsCvAgentProvider,
)
from screen_selector.cv.ground_robotics.adapters import (
    build_ground_robotics_readonly_live_sensor_context,
    ground_robotics_mcap_writer_capability_report,
)
from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore
from screen_selector.cv.ground_robotics.store_helpers import (
    _latest_accepted_review_for_candidate,
)
from screen_selector.cv.ground_robotics.workflow_status import (
    ground_robotics_dev_workspace_enabled,
    ground_robotics_workflow_status,
)
from screen_selector.cv.ground_robotics.workspace_snapshot import (
    _export_summary,
    _markup_summary,
    _mcap_preflight_summary,
    _plan_summary,
    _promotion_summary,
    _review_summary,
    _sensor_summary_with_panel_error,
)
from screen_selector.cv.panel.ground_robotics_workspace_presenter import (
    _export_text,
    _markup_text,
    _plan_text,
    _promotion_text,
    _review_text,
)
from screen_selector.cv.panel.mode_workspace_layout import mode_action_row
from screen_selector.cv.promotion_draft_identity import require_draft_of_current_candidate
from screen_selector.cv.settings_access import cv_app_mode_for_panel

logger = logging.getLogger(__name__)


class GroundRoboticsCvWorkspace(QWidget):
    def __init__(self, panel: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panel = panel
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.group = QGroupBox(
            QCoreApplication.translate(
                "GroundRoboticsCvWorkspace",
                "Ground Robotics CV",
            ),
            self,
        )
        group_layout = QFormLayout(self.group)
        self._form_layout = group_layout
        group_layout.setContentsMargins(6, 6, 6, 6)
        group_layout.setSpacing(4)

        self.plan_label = QLabel(self.group)
        self.markup_label = QLabel(self.group)
        self.review_label = QLabel(self.group)
        self.promotion_label = QLabel(self.group)
        self.export_label = QLabel(self.group)
        for label in (
            self.plan_label,
            self.markup_label,
            self.review_label,
            self.promotion_label,
            self.export_label,
        ):
            label.setTextInteractionFlags(label.textInteractionFlags())
            label.setWordWrap(True)

        self.prepare_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "GroundRoboticsCvWorkspace",
                "Draft markup apply patch",
            ),
            self.group,
        )
        self.apply_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "GroundRoboticsCvWorkspace",
                "Apply candidate to markup",
            ),
            self.group,
        )
        self.prepare_export_draft_btn = QPushButton(
            QCoreApplication.translate(
                "GroundRoboticsCvWorkspace",
                "Draft evidence manifest",
            ),
            self.group,
        )
        self.apply_export_draft_btn = QPushButton(
            QCoreApplication.translate(
                "GroundRoboticsCvWorkspace",
                "Apply evidence manifest",
            ),
            self.group,
        )

        group_layout.addRow(
            QCoreApplication.translate("GroundRoboticsCvWorkspace", "Plan"),
            self.plan_label,
        )
        group_layout.addRow(
            QCoreApplication.translate("GroundRoboticsCvWorkspace", "Markup"),
            self.markup_label,
        )
        group_layout.addRow(
            QCoreApplication.translate("GroundRoboticsCvWorkspace", "Candidate decision"),
            self.review_label,
        )
        group_layout.addRow(
            "",
            mode_action_row(
                self.prepare_promotion_patch_btn,
                self.apply_promotion_patch_btn,
            ),
        )
        group_layout.addRow(
            QCoreApplication.translate("GroundRoboticsCvWorkspace", "Markup apply patch"),
            self.promotion_label,
        )
        group_layout.addRow(
            "",
            mode_action_row(
                self.prepare_export_draft_btn,
                self.apply_export_draft_btn,
            ),
        )
        group_layout.addRow(
            QCoreApplication.translate("GroundRoboticsCvWorkspace", "Evidence manifest"),
            self.export_label,
        )
        layout.addWidget(self.group)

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
        self.group.setTitle(
            QCoreApplication.translate(
                "GroundRoboticsCvWorkspace", "Ground Robotics CV"
            )
        )
        for button, source in (
            (self.prepare_promotion_patch_btn, "Draft markup apply patch"),
            (self.apply_promotion_patch_btn, "Apply candidate to markup"),
            (self.prepare_export_draft_btn, "Draft evidence manifest"),
            (self.apply_export_draft_btn, "Apply evidence manifest"),
        ):
            button.setText(
                QCoreApplication.translate("GroundRoboticsCvWorkspace", source)
            )
        for field, source in (
            (self.plan_label, "Plan"),
            (self.markup_label, "Markup"),
            (self.review_label, "Candidate decision"),
            (self.promotion_label, "Markup apply patch"),
            (self.export_label, "Evidence manifest"),
        ):
            self._form_layout.labelForField(field).setText(
                QCoreApplication.translate("GroundRoboticsCvWorkspace", source)
            )
        self.refresh_from_panel()

    def refresh_from_panel(self) -> dict[str, Any]:
        snapshot = ground_robotics_workspace_snapshot(self._panel)
        self.plan_label.setText(_plan_text(snapshot))
        self.markup_label.setText(_markup_text(snapshot))
        self.review_label.setText(_review_text(snapshot))
        self.promotion_label.setText(_promotion_text(snapshot))
        self.export_label.setText(_export_text(snapshot))
        self.setVisible(_ground_robotics_surface_enabled(self._panel))
        return snapshot

    def prepare_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_ground_robotics_workflow_ready(
                "Ground Robotics candidate-to-markup patch"
            )
            preparer = getattr(
                self._panel,
                "prepare_ground_robotics_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "prepare_ground_robotics_cv_markup_promotion_patch",
                None,
            )
            patch = (
                preparer()
                if callable(preparer)
                else prepare_ground_robotics_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return patch
        except Exception as exc:
            _show_ground_robotics_workspace_error(
                self,
                QCoreApplication.translate(
                    "GroundRoboticsCvWorkspace",
                    "Draft Ground Robotics candidate-to-markup patch failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def prepare_export_draft_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_ground_robotics_workflow_ready(
                "Ground Robotics evidence manifest"
            )
            preparer = getattr(
                self._panel,
                "prepare_ground_robotics_export_draft",
                None,
            ) or getattr(
                self._panel,
                "prepare_ground_robotics_cv_export_draft",
                None,
            )
            draft = (
                preparer()
                if callable(preparer)
                else prepare_ground_robotics_cv_export_draft(self._panel)
            )
            self.refresh_from_panel()
            return draft
        except Exception as exc:
            _show_ground_robotics_workspace_error(
                self,
                QCoreApplication.translate(
                    "GroundRoboticsCvWorkspace",
                    "Draft Ground Robotics evidence manifest failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def apply_export_draft_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_ground_robotics_workflow_ready(
                "Ground Robotics evidence manifest apply"
            )
            applier = getattr(
                self._panel,
                "apply_ground_robotics_export_draft",
                None,
            ) or getattr(
                self._panel,
                "apply_ground_robotics_cv_export_draft",
                None,
            )
            manifest = (
                applier()
                if callable(applier)
                else apply_ground_robotics_cv_export_draft(self._panel)
            )
            self.refresh_from_panel()
            return manifest
        except Exception as exc:
            _show_ground_robotics_workspace_error(
                self,
                QCoreApplication.translate(
                    "GroundRoboticsCvWorkspace",
                    "Apply Ground Robotics evidence manifest failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def apply_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            _ensure_ground_robotics_workflow_ready(
                "Ground Robotics candidate-to-markup apply"
            )
            applier = getattr(
                self._panel,
                "apply_ground_robotics_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "apply_ground_robotics_cv_markup_promotion_patch",
                None,
            )
            result = (
                applier()
                if callable(applier)
                else apply_ground_robotics_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return result
        except Exception as exc:
            _show_ground_robotics_workspace_error(
                self,
                QCoreApplication.translate(
                    "GroundRoboticsCvWorkspace",
                    "Apply Ground Robotics candidate to markup failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}


def install_ground_robotics_cv_workspace(panel: object, layout: QVBoxLayout) -> None:
    workspace = GroundRoboticsCvWorkspace(
        panel,
        getattr(panel, "cv_left_column_widget", None),
    )
    workspace.setVisible(_ground_robotics_surface_enabled(panel))
    setattr(panel, "ground_robotics_cv_workspace", workspace)
    if not callable(
        getattr(panel, "prepare_ground_robotics_markup_promotion_patch", None)
    ):
        setattr(
            panel,
            "prepare_ground_robotics_markup_promotion_patch",
            lambda: prepare_ground_robotics_cv_markup_promotion_patch(panel),
        )
    if not callable(getattr(panel, "apply_ground_robotics_markup_promotion_patch", None)):
        setattr(
            panel,
            "apply_ground_robotics_markup_promotion_patch",
            lambda: apply_ground_robotics_cv_markup_promotion_patch(panel),
        )
    if not callable(getattr(panel, "prepare_ground_robotics_export_draft", None)):
        setattr(
            panel,
            "prepare_ground_robotics_export_draft",
            lambda: prepare_ground_robotics_cv_export_draft(panel),
        )
    if not callable(getattr(panel, "persist_ground_robotics_sensor_context", None)):
        setattr(
            panel,
            "persist_ground_robotics_sensor_context",
            lambda sensor_context=None: persist_ground_robotics_cv_sensor_context_evidence(
                panel,
                sensor_context=sensor_context,
            ),
        )
    if not callable(getattr(panel, "get_ground_robotics_sensor_context", None)):
        setattr(
            panel,
            "get_ground_robotics_sensor_context",
            lambda: _current_ground_robotics_sensor_context(panel),
        )
    if not callable(getattr(panel, "list_ground_robotics_sensor_contexts", None)):
        setattr(
            panel,
            "list_ground_robotics_sensor_contexts",
            lambda: list_ground_robotics_cv_sensor_context_evidence(panel),
        )
    if not callable(getattr(panel, "select_ground_robotics_sensor_context", None)):
        setattr(
            panel,
            "select_ground_robotics_sensor_context",
            lambda source_id: select_ground_robotics_cv_sensor_context_evidence(
                panel,
                source_id=source_id,
            ),
        )
    if not callable(getattr(panel, "apply_ground_robotics_export_draft", None)):
        setattr(
            panel,
            "apply_ground_robotics_export_draft",
            lambda: apply_ground_robotics_cv_export_draft(panel),
        )
    layout.addWidget(workspace)


def refresh_ground_robotics_cv_workspace(panel: object) -> None:
    workspace = getattr(panel, "ground_robotics_cv_workspace", None)
    if workspace is None:
        return
    refresh = getattr(workspace, "refresh_from_panel", None)
    if callable(refresh):
        refresh()


def ground_robotics_workspace_snapshot(panel: object) -> dict[str, Any]:
    plan = _current_ground_robotics_plan(panel)
    sensor_context = _current_ground_robotics_sensor_context(panel)
    markup_refs = _current_ground_robotics_markup_refs(panel)
    review = _accepted_ground_robotics_review_for_snapshot(panel)
    promotion = (
        getattr(panel, "ground_robotics_cv_markup_promotion_patch", None)
        or getattr(panel, "ground_robotics_cv_markup_promotion_result", None)
    )
    export = _current_ground_robotics_export_payload(panel)
    return {
        "plan": _plan_summary(plan),
        "sensor": _sensor_summary_with_panel_error(panel, sensor_context),
        "markup": _markup_summary(markup_refs),
        "review": _review_summary(review),
        "promotion_patch": _promotion_summary(
            promotion,
            canvas=_promotion_preview_canvas(panel),
        ),
        "export": _export_summary(export),
        "mcap_preflight": _mcap_preflight_summary(
            _current_ground_robotics_mcap_preflight(panel)
        ),
    }


def persist_ground_robotics_cv_sensor_context_evidence(
    panel: object,
    sensor_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload = dict(sensor_context or _current_ground_robotics_sensor_context(panel))
    if not payload:
        source_payload = _current_ground_robotics_live_context_source(panel)
        if not source_payload:
            raise ValueError(
                "Ground robotics sensor context or live context source is required."
            )
        payload = build_ground_robotics_readonly_live_sensor_context(source_payload)
    source_id = str(
        payload.get("source_id")
        or getattr(panel, "ground_robotics_cv_source_id", None)
        or getattr(panel, "ground_robotics_source_id", None)
        or ""
    ).strip()
    if not source_id:
        raise ValueError("Ground robotics sensor context source_id is required.")
    store = _ground_robotics_store_for_panel(panel)
    ref = store.persist_sensor_context_evidence(
        source_id=source_id,
        sensor_context=payload,
    )
    payload = store.read_sensor_context_evidence(source_id=source_id)
    setattr(panel, "ground_robotics_cv_sensor_context", payload)
    setattr(panel, "ground_robotics_cv_sensor_context_ref", ref)
    setattr(panel, "ground_robotics_cv_source_id", source_id)
    refresh_ground_robotics_cv_workspace(panel)
    _publish_ground_robotics_context_updated(
        panel,
        {
            "source_id": source_id,
            "sensor_bundle_ref": ref,
            "sensor_context_ref": ref,
            "update_reason": "sensor_context_evidence_persisted",
        },
    )
    return {"source_id": source_id, "sensor_bundle_ref": ref, "sensor_context": payload}


def list_ground_robotics_cv_sensor_context_evidence(
    panel: object,
) -> tuple[dict[str, Any], ...]:
    return _ground_robotics_store_for_panel(panel).list_sensor_context_evidence()


def select_ground_robotics_cv_sensor_context_evidence(
    panel: object,
    *,
    source_id: str,
) -> dict[str, Any]:
    normalized_source_id = str(source_id or "").strip()
    if not normalized_source_id:
        raise ValueError("Ground robotics sensor context source_id is required.")
    store = _ground_robotics_store_for_panel(panel)
    payload = store.read_sensor_context_evidence(source_id=normalized_source_id)
    ref = store.source_bundle_ref_for_source(normalized_source_id)
    setattr(panel, "ground_robotics_cv_sensor_context", payload)
    setattr(panel, "ground_robotics_cv_sensor_context_ref", ref)
    setattr(panel, "ground_robotics_cv_source_id", normalized_source_id)
    refresh_ground_robotics_cv_workspace(panel)
    _publish_ground_robotics_context_updated(
        panel,
        {
            "source_id": normalized_source_id,
            "sensor_bundle_ref": ref,
            "sensor_context_ref": ref,
            "update_reason": "sensor_context_evidence_selected",
        },
    )
    return {
        "source_id": normalized_source_id,
        "sensor_bundle_ref": ref,
        "sensor_context": payload,
    }


def prepare_ground_robotics_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    _ensure_ground_robotics_workflow_ready(
        "Ground Robotics candidate-to-markup patch"
    )
    markup_refs = _current_ground_robotics_markup_refs(panel)
    if not markup_refs:
        raise ValueError(
            "Ground robotics markup_refs package is required before preparing "
            "candidate-to-markup patch."
        )
    review = _accepted_ground_robotics_review_for_promotion(panel)
    candidate_id = str(review.get("markup_candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError(
            "Ground robotics candidate-to-markup apply requires candidate "
            "markup_candidate_id."
        )
    element_id = _promotion_element_id(candidate_id)
    outcome = GroundRoboticsCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_markup_promotion_patch",
            payload={
                "markup_refs": markup_refs,
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "element_id": element_id,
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
                or "Ground robotics agent did not return a candidate-to-markup patch."
            )
        )
    _attach_persisted_markup_refs_to_patch(panel, patch)
    setattr(panel, "ground_robotics_cv_markup_promotion_patch", patch)
    setattr(
        panel,
        "ground_robotics_cv_markup_promotion_patch_outcome",
        _agent_outcome_payload(outcome),
    )
    refresh_ground_robotics_cv_workspace(panel)
    return patch


def apply_ground_robotics_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    _ensure_ground_robotics_workflow_ready(
        "Ground Robotics candidate-to-markup apply"
    )
    from screen_selector.cv.candidate_to_markup import (
        canonical_markup_apply_transaction,
        prepare_candidate_to_markup_apply,
        raise_for_candidate_to_markup_rollback_failure,
        rollback_candidate_to_markup_apply,
    )

    patch = _to_mapping(
        getattr(panel, "ground_robotics_cv_markup_promotion_patch", None)
    )
    if not patch:
        raise ValueError(
            "Ground robotics candidate-to-markup patch is required before applying."
    )
    review = _accepted_ground_robotics_review_for_promotion(panel)
    _validate_ground_robotics_promotion_patch_for_apply(panel, dict(patch), review)
    canvas = _canvas_controller_for_promotion(panel)
    apply_plan = prepare_candidate_to_markup_apply(
        patch,
        canvas=canvas,
        operation_label="Ground robotics candidate-to-markup",
    )
    element = apply_plan.element
    create_element = getattr(canvas, "create_element", None)
    if not callable(create_element):
        raise ValueError(
            "CanvasController.create_element is required for Ground Robotics promotion."
        )
    with canonical_markup_apply_transaction(canvas):
        try:
            create_element(element)
            _refresh_after_promotion_apply(panel, element.id)
        except Exception as exc:
            rollback = rollback_candidate_to_markup_apply(
                apply_plan,
                canvas=canvas,
            )
            logger.exception(
                "ground_robotics_workspace.canonical_markup_apply_failed",
                extra={"rollback": rollback},
            )
            raise_for_candidate_to_markup_rollback_failure(
                rollback,
                original_error=exc,
            )
            raise
    result = {
        "schema_version": str(
            patch.get("schema_version") or "ground-robotics-markup-promotion.v1"
        ),
        "element_id": element.id,
        "markup_candidate_id": str(patch.get("markup_candidate_id") or ""),
        "decision_id": str(patch.get("decision_id") or ""),
        "applied": True,
        "apply_preview": apply_plan.preview,
    }
    setattr(panel, "ground_robotics_cv_markup_promotion_result", result)
    setattr(panel, "ground_robotics_cv_markup_promotion_patch", None)
    refresh_ground_robotics_cv_workspace(panel)
    return result


def prepare_ground_robotics_cv_export_draft(panel: object) -> dict[str, Any]:
    _ensure_ground_robotics_workflow_ready("Ground Robotics evidence manifest")
    draft = _current_ground_robotics_export_draft(panel)
    if not draft:
        draft = _build_ground_robotics_export_draft_from_persisted_run(panel)
    provider = GroundRoboticsCvAgentProvider()
    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            payload={
                "export_draft": draft,
                "run": _current_ground_robotics_export_run(panel, draft),
                "sensor_context": _current_ground_robotics_sensor_context(panel),
                "mcap_preflight": _current_ground_robotics_mcap_preflight(panel),
                "requested_formats": _ground_robotics_export_formats_from_draft_or_panel(
                    panel,
                    draft,
                ),
                "mcap_writer_backend_available": (
                    _ground_robotics_mcap_writer_backend_available(panel)
                ),
            },
        )
    )
    payload = dict(outcome.payload or {})
    export_draft = dict(payload.get("export_draft") or {})
    if str(outcome.status or "").strip().lower() in {"failed", "blocked"}:
        diagnostics = list(outcome.diagnostics or ())
        diagnostic = diagnostics[0] if diagnostics else {}
        raise ValueError(
            str(
                diagnostic.get("message")
                or "Ground robotics evidence manifest failed validation."
            )
        )
    if not export_draft:
        diagnostics = list(outcome.diagnostics or ())
        diagnostic = diagnostics[0] if diagnostics else {}
        raise ValueError(
            str(
                diagnostic.get("message")
                or "Ground robotics agent did not return an evidence manifest."
            )
        )
    setattr(panel, "ground_robotics_cv_export_draft", export_draft)
    setattr(
        panel,
        "ground_robotics_cv_export_draft_outcome",
        _agent_outcome_payload(outcome),
    )
    refresh_ground_robotics_cv_workspace(panel)
    return export_draft


def preflight_ground_robotics_cv_mcap_replay_export(panel: object) -> dict[str, Any]:
    store = _ground_robotics_store_for_panel(panel)
    run_id = _ground_robotics_export_run_id(panel, store)
    report = store.preflight_mcap_replay_export(run_id=run_id)
    setattr(panel, "ground_robotics_cv_mcap_preflight", report)
    return report


def apply_ground_robotics_cv_export_draft(panel: object) -> dict[str, Any]:
    _ensure_ground_robotics_workflow_ready("Ground Robotics evidence manifest apply")
    draft = _current_ground_robotics_export_draft(panel)
    if not draft:
        raise ValueError(
            "Ground robotics evidence manifest is required before applying."
        )
    _validate_ground_robotics_export_draft_for_apply(panel, draft)
    store = _ground_robotics_store_for_panel(panel)
    export_ref = store.write_export_manifest(draft)
    manifest = store.read_export_manifest().to_dict()
    manifest["manifest_ref"] = export_ref
    setattr(panel, "ground_robotics_cv_export_manifest", manifest)
    setattr(panel, "ground_robotics_cv_export_manifest_ref", export_ref)
    setattr(panel, "ground_robotics_cv_export_draft", None)
    refresh_ground_robotics_cv_workspace(panel)
    return manifest


def _ground_robotics_surface_enabled(panel: object) -> bool:
    mode = cv_app_mode_for_panel(panel, context="GroundRoboticsCvWorkspace")
    return (
        mode is AppMode.GROUND_ROBOTICS
        and (
            bool(_ground_robotics_workflow_summary().get("workflow_ready"))
            or ground_robotics_dev_workspace_enabled()
        )
    )


def _ground_robotics_workflow_summary() -> dict[str, Any]:
    return dict(ground_robotics_workflow_status())


def _ensure_ground_robotics_workflow_ready(operation: str) -> None:
    workflow = _ground_robotics_workflow_summary()
    if (
        bool(workflow.get("workflow_ready"))
        or ground_robotics_dev_workspace_enabled()
    ):
        return
    reason = str(workflow.get("blocked_reason") or "ground_robotics_mode_deferred")
    raise RuntimeError(
        f"{operation} is blocked: Ground Robotics workflow is deferred ({reason})."
    )


def _current_ground_robotics_markup_refs(panel: object) -> dict[str, Any]:
    markup_refs = (
        getattr(panel, "ground_robotics_cv_markup_refs", None)
        or getattr(panel, "ground_robotics_markup_refs", None)
    )
    payload = _to_mapping(markup_refs)
    if payload:
        return payload
    package = getattr(panel, "ground_robotics_cv_markup_ref_package", None) or getattr(
        panel,
        "ground_robotics_markup_ref_package",
        None,
    )
    payload = _to_mapping(package)
    if payload:
        return payload
    persisted = _load_persisted_ground_robotics_markup_state(panel)
    if persisted:
        return _to_mapping(persisted.get("markup_refs"))
    return {}


def _current_ground_robotics_plan(panel: object) -> dict[str, Any]:
    return _to_mapping(
        getattr(panel, "ground_robotics_cv_plan", None)
        or getattr(panel, "ground_robotics_plan", None)
        or getattr(panel, "current_ground_robotics_plan", None)
        or getattr(panel, "active_ground_robotics_plan", None)
    )


def _current_ground_robotics_sensor_context(panel: object) -> dict[str, Any]:
    payload = _to_mapping(
        getattr(panel, "ground_robotics_cv_sensor_context", None)
        or getattr(panel, "ground_robotics_sensor_context", None)
        or getattr(panel, "ground_robotics_cv_context", None)
        or getattr(panel, "ground_robotics_context", None)
    )
    if payload:
        return payload
    source_id = str(
        getattr(panel, "ground_robotics_cv_source_id", None)
        or getattr(panel, "ground_robotics_source_id", None)
        or ""
    ).strip()
    try:
        store = _ground_robotics_store_for_panel(panel)
        if source_id:
            payload = store.read_sensor_context_evidence(source_id=source_id)
            ref = store.source_bundle_ref_for_source(source_id)
        else:
            rows = store.list_sensor_context_evidence()
            if len(rows) > 1:
                setattr(
                    panel,
                    "ground_robotics_cv_sensor_context_error",
                    (
                        "Ground robotics sensor context source_id is required "
                        "when multiple persisted sensor contexts exist."
                    ),
                )
                setattr(
                    panel,
                    "ground_robotics_cv_sensor_context_candidates",
                    [dict(item) for item in rows],
                )
                return {}
            source_id, ref, payload = store.latest_sensor_context_evidence()
    except (FileNotFoundError, ValueError):
        return {}
    setattr(panel, "ground_robotics_cv_sensor_context_error", "")
    setattr(panel, "ground_robotics_cv_sensor_context_candidates", [])
    setattr(panel, "ground_robotics_cv_sensor_context", payload)
    setattr(
        panel,
        "ground_robotics_cv_sensor_context_ref",
        ref,
    )
    setattr(panel, "ground_robotics_cv_source_id", source_id)
    return payload


def _current_ground_robotics_live_context_source(panel: object) -> dict[str, Any]:
    return _to_mapping(
        getattr(panel, "ground_robotics_cv_live_context_source", None)
        or getattr(panel, "ground_robotics_live_context_source", None)
    )


def _accepted_ground_robotics_review_for_snapshot(panel: object) -> dict[str, Any]:
    try:
        return _accepted_ground_robotics_review_for_promotion(panel)
    except ValueError:
        return _to_mapping(
            getattr(panel, "ground_robotics_cv_review_draft", None)
            or getattr(panel, "ground_robotics_review_draft", None)
        )


def _accepted_ground_robotics_review_for_promotion(panel: object) -> dict[str, Any]:
    review = _to_mapping(
        getattr(panel, "ground_robotics_cv_review_decision", None)
        or getattr(panel, "ground_robotics_review_decision", None)
    )
    if not review:
        review = _to_mapping(
            getattr(panel, "ground_robotics_cv_review_draft", None)
            or getattr(panel, "ground_robotics_review_draft", None)
        )
    if not review:
        persisted = _load_persisted_ground_robotics_markup_state(panel)
        review = _to_mapping(persisted.get("review")) if persisted else {}
    if not review:
        raise ValueError(
            "Ground robotics accepted candidate decision is required for "
            "candidate-to-markup apply."
        )
    # With a persisted binding, panel state identifies the candidate only;
    # it must not override a newer decision (or a missing/corrupt journal).
    root = getattr(panel, "ground_robotics_cv_store_root", None) or getattr(
        panel, "ground_robotics_store_root", None
    )
    session_id = str(
        getattr(panel, "ground_robotics_cv_session_id", None)
        or getattr(panel, "ground_robotics_session_id", None)
        or ""
    ).strip()
    if root or session_id:
        current = _latest_accepted_review_for_candidate(
            _ground_robotics_store_for_panel(panel).list_review_decisions(),
            source_id=str(review.get("source_id") or "").strip(),
            markup_candidate_id=str(review.get("markup_candidate_id") or "").strip(),
        )
        if current is None:
            raise ValueError(
                "Ground robotics candidate-to-markup apply requires a current "
                "accepted candidate decision."
            )
        review = current.to_dict()
    if str(review.get("decision") or "").strip().lower() != "accepted":
        raise ValueError(
            "Ground robotics candidate-to-markup apply requires an accepted "
            "candidate decision."
        )
    return dict(review)


def _validate_ground_robotics_promotion_patch_for_apply(
    panel: object,
    patch: dict[str, Any],
    review: dict[str, Any],
) -> None:
    candidate_id = str(patch.get("markup_candidate_id") or "").strip()
    element_id = str(patch.get("element_id") or "").strip()
    decision_id = str(patch.get("decision_id") or "").strip()
    if not decision_id or decision_id != str(review.get("decision_id") or "").strip():
        raise ValueError(
            "Ground robotics candidate-to-markup patch decision_id is stale; "
            "prepare a new patch from the current accepted decision."
        )
    markup_refs_ref = str(patch.get("markup_refs_ref") or "").strip()
    provider = GroundRoboticsCvAgentProvider()
    snapshot = provider.build_snapshot(
        markup_refs=_current_ground_robotics_markup_refs(panel),
        review=review,
    )
    operation = require_single_canonical_markup_operation(
        patch,
        operation_label="Ground robotics promotion",
        expected_target_kind="element",
    )
    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_markup_promotion_patch",
            expected_context_revision=str(snapshot.get("context_revision") or ""),
            payload={
                "markup_refs": _current_ground_robotics_markup_refs(panel),
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "element_id": element_id,
                "name": str(operation["payload"].get("name") or ""),
                "markup_refs_ref": markup_refs_ref,
            },
        )
    )
    if str(outcome.status or "") == "applied" and not outcome.diagnostics:
        expected = dict(dict(outcome.payload or {}).get("promotion_patch") or {})
        if str(expected.get("markup_candidate_id") or "") != candidate_id:
            raise ValueError(
                "Ground robotics candidate-to-markup patch markup_candidate_id is stale."
            )
        if str(expected.get("element_id") or "") != element_id:
            raise ValueError(
                "Ground robotics candidate-to-markup patch element_id is stale."
            )
        # Agent drafts may omit the package link; a stated one must be current.
        if markup_refs_ref:
            _attach_persisted_markup_refs_to_patch(panel, expected)
        require_draft_of_current_candidate(patch, expected, label="Ground robotics")
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(
        diagnostic.get("code")
        or "agent.cv.ground_robotics.markup_promotion_invalid"
    )
    message = str(
        diagnostic.get("message")
        or "Ground robotics candidate-to-markup patch failed validation."
    )
    raise ValueError(f"{code}: {message}")


def _validate_ground_robotics_export_draft_for_apply(
    panel: object,
    draft: dict[str, Any],
) -> None:
    provider = GroundRoboticsCvAgentProvider()
    current_export = _current_ground_robotics_export_manifest(panel)
    snapshot = provider.build_snapshot(
        markup_refs=_current_ground_robotics_markup_refs(panel),
        review=_accepted_ground_robotics_review_for_snapshot(panel),
        export=current_export,
        run=_current_ground_robotics_export_run(panel, draft),
        sensor_context=_current_ground_robotics_sensor_context(panel),
        mcap_preflight=_current_ground_robotics_mcap_preflight(panel),
    )
    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            expected_context_revision=str(snapshot.get("context_revision") or ""),
            payload={
                "export_draft": draft,
                "export": current_export,
                "markup_refs": _current_ground_robotics_markup_refs(panel),
                "review": _accepted_ground_robotics_review_for_snapshot(panel),
                "run": _current_ground_robotics_export_run(panel, draft),
                "sensor_context": _current_ground_robotics_sensor_context(panel),
                "mcap_preflight": _current_ground_robotics_mcap_preflight(panel),
                "requested_formats": _ground_robotics_export_formats_from_draft_or_panel(
                    panel,
                    draft,
                ),
                "mcap_writer_backend_available": (
                    _ground_robotics_mcap_writer_backend_available(panel)
                ),
            },
        )
    )
    if str(outcome.status or "") == "applied" and not outcome.diagnostics:
        expected = dict(dict(outcome.payload or {}).get("export_draft") or {})
        if str(expected.get("run_id") or "") != str(draft.get("run_id") or ""):
            raise ValueError("Ground robotics evidence manifest run_id is stale.")
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(
        diagnostic.get("code") or "agent.cv.ground_robotics.export_invalid"
    )
    message = str(
        diagnostic.get("message")
        or "Ground robotics evidence manifest failed validation."
    )
    raise ValueError(f"{code}: {message}")


def _ground_robotics_store_for_panel(panel: object) -> GroundRoboticsMarkupStore:
    root = getattr(panel, "ground_robotics_cv_store_root", None) or getattr(
        panel,
        "ground_robotics_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "ground_robotics_cv_session_id", None)
        or getattr(panel, "ground_robotics_session_id", None)
        or ""
    ).strip()
    if not root or not session_id:
        raise ValueError(
            "Ground robotics export apply requires store_root and session_id."
        )
    return GroundRoboticsMarkupStore.at(
        root,
        session_id=session_id,
        mcap_writer_backend=_ground_robotics_mcap_writer_backend(panel),
    )


def _ground_robotics_mcap_writer_backend(panel: object) -> object | None:
    return getattr(panel, "ground_robotics_cv_mcap_writer_backend", None) or getattr(
        panel,
        "ground_robotics_mcap_writer_backend",
        None,
    )


def _ground_robotics_mcap_writer_backend_available(panel: object) -> bool:
    return bool(
        ground_robotics_mcap_writer_capability_report(
            _ground_robotics_mcap_writer_backend(panel)
        ).get("available", False)
    )


def _current_ground_robotics_export_draft(panel: object) -> dict[str, Any]:
    return _to_mapping(
        getattr(panel, "ground_robotics_cv_export_draft", None)
        or getattr(panel, "ground_robotics_export_draft", None)
    )


def _build_ground_robotics_export_draft_from_persisted_run(
    panel: object,
) -> dict[str, Any]:
    store = _ground_robotics_store_for_panel(panel)
    run_id = _ground_robotics_export_run_id(panel, store)
    _validate_ground_robotics_selected_source_matches_run(panel, store, run_id)
    formats = _ground_robotics_export_formats(panel)
    if "mcap" in {item.strip().lower() for item in formats}:
        if _ground_robotics_mcap_writer_backend(panel) is None:
            raise ValueError(
                "Ground robotics MCAP export requires an explicit writer backend "
                "before prepare_export_draft."
            )
        if not _ground_robotics_mcap_writer_backend_available(panel):
            report = ground_robotics_mcap_writer_capability_report(
                _ground_robotics_mcap_writer_backend(panel)
            )
            raise ValueError(
                "Ground robotics MCAP writer backend is unavailable: "
                + str(report.get("reason") or "unknown")
                + "."
            )
    require_review = _ground_robotics_export_require_review(panel)
    draft = store.build_export_manifest_draft_for_run(
        run_id=run_id,
        formats=formats,
        require_review=require_review,
    ).to_dict()
    setattr(panel, "ground_robotics_cv_export_run_id", run_id)
    setattr(panel, "ground_robotics_cv_export_formats", formats)
    setattr(panel, "ground_robotics_cv_export_draft", draft)
    return draft


def _validate_ground_robotics_selected_source_matches_run(
    panel: object,
    store: GroundRoboticsMarkupStore,
    run_id: str,
) -> None:
    selected_source_id = str(
        getattr(panel, "ground_robotics_cv_source_id", None)
        or getattr(panel, "ground_robotics_source_id", None)
        or ""
    ).strip()
    if not selected_source_id:
        return
    run = store.read_run(run_id=run_id)
    run_source_id = str(run.get("source_id") or "").strip()
    if run_source_id and run_source_id != selected_source_id:
        raise ValueError(
            "Ground robotics selected sensor source_id does not match export run "
            f"source_id: selected={selected_source_id!r}, run={run_source_id!r}."
        )


def _current_ground_robotics_export_run(
    panel: object,
    draft: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    for attr_name in (
        "ground_robotics_cv_run",
        "ground_robotics_run",
        "current_ground_robotics_run",
        "active_ground_robotics_run",
    ):
        payload = _to_mapping(getattr(panel, attr_name, None))
        if payload:
            return payload
    run_id = str((draft or {}).get("run_id") or "").strip()
    if not run_id:
        run_id = str(
            getattr(panel, "ground_robotics_cv_export_run_id", None)
            or getattr(panel, "ground_robotics_export_run_id", None)
            or getattr(panel, "ground_robotics_cv_run_id", None)
            or getattr(panel, "ground_robotics_run_id", None)
            or ""
        ).strip()
    if not run_id:
        return {}
    try:
        payload = _ground_robotics_store_for_panel(panel).read_run(run_id=run_id)
    except (FileNotFoundError, ValueError):
        return {}
    draft_run_ref = str((draft or {}).get("run_ref") or "").strip()
    if draft_run_ref and not str(payload.get("run_ref") or "").strip():
        payload = dict(payload)
        payload["run_ref"] = draft_run_ref
    return payload


def _ground_robotics_export_run_id(
    panel: object,
    store: GroundRoboticsMarkupStore,
) -> str:
    run_id = str(
        getattr(panel, "ground_robotics_cv_export_run_id", None)
        or getattr(panel, "ground_robotics_export_run_id", None)
        or getattr(panel, "ground_robotics_cv_run_id", None)
        or getattr(panel, "ground_robotics_run_id", None)
        or ""
    ).strip()
    if run_id:
        return run_id
    for attr_name in (
        "ground_robotics_cv_run",
        "ground_robotics_run",
        "current_ground_robotics_run",
        "active_ground_robotics_run",
    ):
        run = _to_mapping(getattr(panel, attr_name, None))
        run_id = str(run.get("run_id") or "").strip()
        if run_id:
            return run_id
    runs = store.list_runs()
    if len(runs) == 1:
        run_id = str(runs[0].get("run_id") or "").strip()
        if run_id:
            return run_id
    if len(runs) > 1:
        raise ValueError(
            "Ground robotics export run_id is required when multiple runs exist."
        )
    raise ValueError("Ground robotics export requires a persisted run_id.")


def _ground_robotics_export_formats(panel: object) -> tuple[str, ...]:
    raw = getattr(panel, "ground_robotics_cv_export_formats", None) or getattr(
        panel,
        "ground_robotics_export_formats",
        None,
    )
    if raw is None:
        return ("tum", "kitti", "nav2", "pcd", "metrics")
    if isinstance(raw, str):
        formats = tuple(part.strip() for part in raw.split(",") if part.strip())
    else:
        formats = tuple(str(item).strip() for item in list(raw) if str(item).strip())
    if not formats:
        raise ValueError("Ground robotics export formats are required.")
    return formats


def _ground_robotics_export_formats_from_draft_or_panel(
    panel: object,
    draft: Mapping[str, Any],
) -> tuple[str, ...]:
    metadata = draft.get("metadata")
    if isinstance(metadata, Mapping):
        requested = metadata.get("requested_formats")
        if requested:
            if isinstance(requested, str):
                return tuple(
                    part.strip() for part in requested.split(",") if part.strip()
                )
            return tuple(
                str(item).strip()
                for item in list(requested)
                if str(item).strip()
            )
    return _ground_robotics_export_formats(panel)


def _ground_robotics_export_require_review(panel: object) -> bool | None:
    raw = getattr(panel, "ground_robotics_cv_export_require_review", None)
    if raw is None:
        raw = getattr(panel, "ground_robotics_export_require_review", None)
    if raw is None:
        return None
    return bool(raw)


def _current_ground_robotics_export_manifest(panel: object) -> dict[str, Any]:
    manifest = _to_mapping(
        getattr(panel, "ground_robotics_cv_export_manifest", None)
        or getattr(panel, "ground_robotics_export_manifest", None)
    )
    if manifest:
        return manifest
    try:
        store = _ground_robotics_store_for_panel(panel)
        payload = store.read_export_manifest().to_dict()
    except (FileNotFoundError, ValueError):
        return {}
    payload["manifest_ref"] = "exports/export_manifest.json"
    setattr(panel, "ground_robotics_cv_export_manifest", payload)
    setattr(
        panel,
        "ground_robotics_cv_export_manifest_ref",
        "exports/export_manifest.json",
    )
    return payload


def _current_ground_robotics_export_payload(panel: object) -> dict[str, Any]:
    draft = _current_ground_robotics_export_draft(panel)
    if draft:
        return draft
    return _current_ground_robotics_export_manifest(panel)


def _current_ground_robotics_mcap_preflight(panel: object) -> dict[str, Any]:
    return _to_mapping(
        getattr(panel, "ground_robotics_cv_mcap_preflight", None)
        or getattr(panel, "ground_robotics_mcap_preflight", None)
    )


def _publish_ground_robotics_context_updated(
    panel: object,
    payload: Mapping[str, Any],
) -> None:
    bridge = getattr(panel, "ai_agent_cv_signal_bridge", None)
    publisher = getattr(bridge, "publish_ground_robotics_context_updated", None)
    if not callable(publisher):
        return
    try:
        publisher(dict(payload))
    except Exception:
        logger.exception("agent.cv.ground_robotics.context_updated_publish_failed")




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
    raise ValueError("CanvasController is required for Ground Robotics promotion apply.")


def _promotion_preview_canvas(panel: object) -> object | None:
    try:
        return _canvas_controller_for_promotion(panel)
    except ValueError:
        return None


def _ensure_promotion_element_is_new(canvas: object, element_id: str) -> None:
    normalized = str(element_id or "").strip()
    if not normalized:
        raise ValueError("Ground robotics candidate-to-markup element id is required.")
    for attr in ("elements_cache", "elements_data"):
        mapping = getattr(canvas, attr, None)
        if isinstance(mapping, Mapping) and normalized in mapping:
            raise ValueError(
                "Ground robotics candidate-to-markup element id already exists: "
                f"{normalized}"
            )
    graph_manager = getattr(canvas, "graph_manager", None)
    elements = getattr(graph_manager, "elements", None)
    if isinstance(elements, Mapping) and normalized in elements:
        raise ValueError(
            "Ground robotics candidate-to-markup element id already exists: "
            f"{normalized}"
        )


def _refresh_after_promotion_apply(panel: object, element_id: str) -> None:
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
                    callback(element_id)
    info = getattr(getattr(panel, "mw", None), "info_panel_controller", None) or getattr(
        getattr(panel, "main_window", None),
        "info_panel_controller",
        None,
    )
    if info is not None:
        set_selected = getattr(info, "set_selected_element", None)
        if callable(set_selected):
            set_selected(element_id)


def _promotion_element_id(markup_candidate_id: str) -> str:
    return f"ground_robotics_{_safe_run_component(markup_candidate_id)}"


def _load_persisted_ground_robotics_markup_state(panel: object) -> dict[str, Any]:
    root = getattr(panel, "ground_robotics_cv_store_root", None) or getattr(
        panel,
        "ground_robotics_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "ground_robotics_cv_session_id", None)
        or getattr(panel, "ground_robotics_session_id", None)
        or ""
    ).strip()
    if not root and not session_id:
        return {}
    if not root or not session_id:
        raise ValueError(
            "Ground robotics persisted markup requires store_root and session_id."
        )
    store = GroundRoboticsMarkupStore.at(root, session_id=session_id)
    manifest = store.read_manifest()
    markup_refs_by_source = dict(manifest.get("markup_refs_by_source", {}) or {})
    source_ids = [
        str(item or "").strip()
        for item in list(manifest.get("sources") or [])
        if str(item or "").strip()
        and str(markup_refs_by_source.get(str(item or "").strip()) or "").strip()
    ]
    if not source_ids:
        return {}
    source_id = source_ids[-1]
    package = store.read_markup_refs(source_id=source_id)
    review = _latest_review_for_source(store.list_review_decisions(), source_id)
    state = {
        "source_id": source_id,
        "markup_refs_ref": str(markup_refs_by_source.get(source_id) or ""),
        "markup_refs": package.to_dict(),
        "review": review.to_dict() if review is not None else {},
    }
    setattr(panel, "ground_robotics_cv_markup_refs", state["markup_refs"])
    if state["markup_refs_ref"]:
        setattr(panel, "ground_robotics_cv_markup_refs_ref", state["markup_refs_ref"])
    if review is not None:
        setattr(panel, "ground_robotics_cv_review_decision", state["review"])
    return state


def _attach_persisted_markup_refs_to_patch(
    panel: object,
    patch: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        getattr(panel, "ground_robotics_cv_markup_refs_ref", None)
        or getattr(panel, "ground_robotics_markup_refs_ref", None)
        or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    operation = require_single_canonical_markup_operation(
        patch,
        operation_label="Ground robotics promotion",
        expected_target_kind="element",
    )
    element = operation["payload"]
    properties = element.setdefault("properties", {})
    if not isinstance(properties, dict):
        raise ValueError(
            "Ground robotics candidate-to-markup patch element properties "
            "must be an object."
        )
    properties["markup_refs_ref"] = markup_refs_ref
    properties["mode_package_ref"] = markup_refs_ref


def _latest_review_for_source(decisions: tuple[object, ...], source_id: str) -> object | None:
    for decision in reversed(decisions):
        if str(getattr(decision, "source_id", "") or "") == source_id:
            return decision
    return None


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


def _to_mapping(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _safe_run_component(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in text
    )
    return cleaned.strip("_") or "unknown"


def _show_ground_robotics_workspace_error(
    parent: QWidget | None,
    title: str,
    exc: Exception,
) -> None:
    logger.exception("%s: %s", title, exc)
    notifications.warning(
        parent,
        title,
        QCoreApplication.translate(
            "GroundRoboticsCvWorkspace",
            "{title}: {error}",
        ).format(title=title, error=str(exc)),
    )
