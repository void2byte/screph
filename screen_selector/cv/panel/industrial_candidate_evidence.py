from __future__ import annotations

import json
import re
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


class IndustrialCandidateEvidencePanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.summary_label)

        self.context_table = _table(
            self,
            (
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Field"),
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Value"),
            ),
            height=128,
        )
        layout.addWidget(self.context_table)

        self.artifact_table = _table(
            self,
            (
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Evidence"),
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Status"),
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Artifact"),
            ),
            height=96,
        )
        layout.addWidget(self.artifact_table)

        self.artifact_details = QPlainTextEdit(self)
        self.artifact_details.setReadOnly(True)
        self.artifact_details.setMaximumHeight(112)
        self.artifact_details.setPlaceholderText(
            QCoreApplication.translate(
                "IndustrialCandidateEvidencePanel",
                "Select evidence to inspect bounded metadata",
            )
        )
        layout.addWidget(self.artifact_details)

        self.diagnostic_table = _table(
            self,
            (
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Severity"),
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Code"),
                QCoreApplication.translate("IndustrialCandidateEvidencePanel", "Message"),
            ),
            height=96,
        )
        layout.addWidget(self.diagnostic_table)
        self._artifacts: list[dict[str, Any]] = []
        self.artifact_table.currentCellChanged.connect(
            self._selected_artifact_changed
        )
        self.setVisible(False)

    def retranslate_ui(self) -> None:
        self.context_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate(
                    "IndustrialCandidateEvidencePanel", source
                )
                for source in ("Field", "Value")
            ]
        )
        self.artifact_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate(
                    "IndustrialCandidateEvidencePanel", source
                )
                for source in ("Evidence", "Status", "Artifact")
            ]
        )
        self.diagnostic_table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate(
                    "IndustrialCandidateEvidencePanel", source
                )
                for source in ("Severity", "Code", "Message")
            ]
        )
        self.artifact_details.setPlaceholderText(
            QCoreApplication.translate(
                "IndustrialCandidateEvidencePanel",
                "Select evidence to inspect bounded metadata",
            )
        )
        self._show_artifact_details(self.artifact_table.currentRow())

    def set_evidence(self, summary: Mapping[str, Any]) -> None:
        payload = dict(summary or {})
        available = bool(payload.get("available"))
        self.setVisible(available)
        if not available:
            self.summary_label.clear()
            _set_rows(self.context_table, [])
            _set_rows(self.artifact_table, [])
            _set_rows(self.diagnostic_table, [])
            self._artifacts = []
            self.artifact_details.clear()
            return
        self.summary_label.setText(_summary_text(payload))
        _set_rows(
            self.context_table,
            [
                (str(item.get("field") or ""), str(item.get("value") or ""))
                for item in list(payload.get("context_rows") or [])
                if isinstance(item, Mapping)
            ],
        )
        self._artifacts = [
            dict(item)
            for item in list(payload.get("artifacts") or [])
            if isinstance(item, Mapping)
        ]
        _set_rows(
            self.artifact_table,
            [
                (
                    str(item.get("kind") or ""),
                    str(item.get("status") or ""),
                    str(item.get("artifact_ref") or ""),
                )
                for item in self._artifacts
            ],
        )
        _set_rows(
            self.diagnostic_table,
            [
                (
                    str(item.get("severity") or ""),
                    str(item.get("code") or ""),
                    str(item.get("message") or ""),
                )
                for item in list(payload.get("diagnostics") or [])
                if isinstance(item, Mapping)
            ],
        )
        self.artifact_table.setVisible(self.artifact_table.rowCount() > 0)
        self.artifact_details.setVisible(self.artifact_table.rowCount() > 0)
        self.diagnostic_table.setVisible(self.diagnostic_table.rowCount() > 0)
        if self._artifacts:
            self.artifact_table.selectRow(0)
            self._show_artifact_details(0)
        else:
            self.artifact_details.clear()

    def current_artifact(self) -> dict[str, Any]:
        row = self.artifact_table.currentRow()
        if 0 <= row < len(self._artifacts):
            return dict(self._artifacts[row])
        return {}

    def _selected_artifact_changed(
        self,
        current_row: int,
        _current_column: int,
        _previous_row: int,
        _previous_column: int,
    ) -> None:
        self._show_artifact_details(current_row)

    def _show_artifact_details(self, row: int) -> None:
        if not (0 <= row < len(self._artifacts)):
            self.artifact_details.clear()
            return
        artifact = self._artifacts[row]
        metadata = artifact.get("metadata")
        safe_metadata = dict(metadata) if isinstance(metadata, Mapping) else {}
        self.artifact_details.setPlainText(
            QCoreApplication.translate(
                "IndustrialCandidateEvidencePanel",
                "kind={kind}; status={status}\nartifact={artifact}\nmetadata={metadata}",
            ).format(
                kind=artifact.get("kind") or "unknown",
                status=artifact.get("status") or "unknown",
                artifact=artifact.get("artifact_ref") or "none",
                metadata=json.dumps(
                    safe_metadata,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            )
        )


def industrial_candidate_evidence_summary(
    *,
    plan: object,
    run: object,
    dry_run: Mapping[str, Any],
    review_candidates: Mapping[str, Any],
    selected_dry_run_candidate_id: str,
    selected_review_candidate_id: str,
    markup_refs_ref: str,
    canonical_evidence: Mapping[str, Any],
) -> dict[str, Any]:
    dry_rows = _rows(dry_run.get("candidates"))
    review_rows = _rows(review_candidates.get("candidates"))
    source_kind = "dry_run" if dry_run and dry_rows else "run"
    candidates = dry_rows if source_kind == "dry_run" else review_rows
    selected_id = (
        selected_dry_run_candidate_id
        if source_kind == "dry_run"
        else selected_review_candidate_id
    )
    candidate = _selected(candidates, selected_id)
    if not candidate:
        return {"available": False, "state": "missing"}

    effective_plan = _mapping(dry_run.get("plan")) if source_kind == "dry_run" else _mapping(plan)
    action = _plan_action(effective_plan, str(candidate.get("action_id") or ""))
    run_payload = _mapping(run)
    plan_metadata = _mapping(effective_plan.get("metadata"))
    task_card = _mapping(plan_metadata.get("task_card"))
    source_ref = str(candidate.get("frame_id") or action.get("source_ref") or "").strip()
    diagnostics = (
        _rows(dry_run.get("diagnostics"))
        if source_kind == "dry_run"
        else _rows(run_payload.get("diagnostics"))
    )
    action_id = str(candidate.get("action_id") or "").strip()
    task_card_hash_raw = str(plan_metadata.get("task_card_hash") or "").strip()
    task_card_hash = _authority_hash(task_card_hash_raw)
    pipeline_hashes = _mapping(plan_metadata.get("pipeline_spec_hashes"))
    pipeline_spec_hash_raw = str(pipeline_hashes.get(action_id) or "").strip()
    pipeline_spec_hash = _authority_hash(pipeline_spec_hash_raw)
    pipeline_spec_hash_schema = str(
        plan_metadata.get("pipeline_spec_hash_schema") or ""
    ).strip()
    hash_context_state = (
        "invalid"
        if (task_card_hash_raw and not task_card_hash)
        or (pipeline_spec_hash_raw and not pipeline_spec_hash)
        or (
            pipeline_spec_hash_schema
            and pipeline_spec_hash_schema != "industrial-pipeline-spec-hash.v1"
        )
        else "ready"
        if task_card_hash
        and pipeline_spec_hash
        and pipeline_spec_hash_schema == "industrial-pipeline-spec-hash.v1"
        else "partial"
        if task_card_hash or pipeline_spec_hash or pipeline_spec_hash_schema
        else "missing"
    )
    diagnostics = [
        item
        for item in diagnostics
        if not str(item.get("action_id") or "").strip()
        or str(item.get("action_id") or "").strip() == action_id
    ]
    canonical_candidate_id = str(
        canonical_evidence.get("markup_candidate_id") or ""
    ).strip()
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    canonical_linked = bool(candidate_id and candidate_id == canonical_candidate_id)
    artifacts = _artifact_rows(
        candidate,
        run_payload,
        source_ref=source_ref,
        markup_refs_ref=markup_refs_ref,
        transient=source_kind == "dry_run",
    )
    roi = _mapping(action.get("roi"))
    task_id = str(dry_run.get("task_id") or task_card.get("task_id") or "").strip()
    preset_id = str(dry_run.get("preset_id") or plan_metadata.get("preset_id") or "").strip()
    plan_id = str(effective_plan.get("plan_id") or "").strip()
    run_id = str(
        dry_run.get("run_id") if source_kind == "dry_run" else run_payload.get("run_id")
        or candidate.get("run_id")
        or ""
    ).strip()
    run_status = str(
        dry_run.get("run_status") if source_kind == "dry_run" else run_payload.get("status")
        or "unknown"
    ).strip()
    canonical_target_kind = str(
        canonical_evidence.get("target_kind") or ""
    ).strip()
    if not canonical_target_kind:
        if str(canonical_evidence.get("feature_id") or "").strip():
            canonical_target_kind = "feature"
        elif str(canonical_evidence.get("element_id") or "").strip():
            canonical_target_kind = "element"
    canonical_target_ref = str(
        canonical_evidence.get("target_ref")
        or canonical_evidence.get("element_id")
        or ""
    ).strip()
    return {
        "available": True,
        "state": "canonical_linked" if canonical_linked else "transient" if source_kind == "dry_run" else "candidate",
        "source_kind": source_kind,
        "candidate_id": candidate_id,
        "type_id": str(candidate.get("type_id") or ""),
        "evidence_kind": str(candidate.get("evidence_kind") or ""),
        "task_id": task_id,
        "preset_id": preset_id,
        "plan_id": plan_id,
        "task_card_hash": task_card_hash,
        "pipeline_spec_hash": pipeline_spec_hash,
        "pipeline_spec_hash_schema": pipeline_spec_hash_schema,
        "hash_context_state": hash_context_state,
        "run_id": run_id,
        "run_status": run_status,
        "source_ref": source_ref,
        "roi": roi,
        "canonical_linked": canonical_linked,
        "canonical_target_kind": canonical_target_kind if canonical_linked else "",
        "canonical_target_ref": canonical_target_ref if canonical_linked else "",
        "canonical_element_id": (
            canonical_target_ref
            if canonical_linked and canonical_target_kind == "element"
            else ""
        ),
        "artifact_count": len(artifacts),
        "diagnostic_count": len(diagnostics),
        "artifacts": artifacts,
        "diagnostics": diagnostics[:16],
        "context_rows": [
            {"field": "task", "value": task_id or "none"},
            {"field": "preset", "value": preset_id or "none"},
            {"field": "plan", "value": plan_id or "none"},
            {"field": "task hash", "value": task_card_hash or hash_context_state},
            {
                "field": "pipeline spec hash",
                "value": pipeline_spec_hash or hash_context_state,
            },
            {"field": "hash context", "value": hash_context_state},
            {"field": "run", "value": f"{run_id or 'none'} / {run_status}"},
            {"field": "source", "value": source_ref or "none"},
            {"field": "roi", "value": _roi_text(roi)},
            {
                "field": "canonical",
                "value": (
                    f"{canonical_target_kind}:{canonical_target_ref}"
                    if canonical_linked
                    else "not linked"
                ),
            },
        ],
    }


def industrial_review_candidate_selection_for_canonical(
    *,
    review_candidates: Mapping[str, Any],
    selected_candidate_id: str,
    canonical_evidence: Mapping[str, Any],
) -> str:
    """Follow an explicit Canvas target only when its candidate still exists.

    This resolves presentation selection only. It does not create a review
    decision or grant canonical apply authority.
    """
    current = str(selected_candidate_id or "").strip()
    if (
        str(canonical_evidence.get("selection_source") or "").strip()
        != "selection"
    ):
        return current
    canonical_candidate_id = str(
        canonical_evidence.get("markup_candidate_id") or ""
    ).strip()
    if not canonical_candidate_id:
        return current
    canonical_run_id = str(canonical_evidence.get("run_id") or "").strip()
    candidate_package_ref = str(
        review_candidates.get("markup_refs_ref") or ""
    ).strip()
    canonical_package_ref = str(
        canonical_evidence.get("markup_refs_ref") or ""
    ).strip()
    if (
        canonical_package_ref
        and candidate_package_ref
        and canonical_package_ref != candidate_package_ref
    ):
        return current
    for item in _rows(review_candidates.get("candidates")):
        if str(item.get("markup_candidate_id") or "").strip() != canonical_candidate_id:
            continue
        candidate_run_id = str(item.get("run_id") or "").strip() or str(
            review_candidates.get("run_id") or ""
        ).strip()
        if canonical_run_id and candidate_run_id != canonical_run_id:
            return current
        return canonical_candidate_id
    return current


def _artifact_rows(
    candidate: Mapping[str, Any],
    run: Mapping[str, Any],
    *,
    source_ref: str,
    markup_refs_ref: str,
    transient: bool,
) -> list[dict[str, str]]:
    if transient:
        return []
    refs: list[tuple[str, str]] = []
    candidate_ref = str(candidate.get("artifact_ref") or "").strip()
    if candidate_ref:
        refs.append((str(candidate.get("source_artifact_key") or "candidate"), candidate_ref))
    source_artifact_ref = str(candidate.get("source_artifact_ref") or "").strip()
    for item in _rows(run.get("inputs")):
        if str(item.get("source_ref") or "").strip() == source_ref:
            source_artifact_ref = source_artifact_ref or str(item.get("artifact_ref") or "").strip()
            break
    if source_artifact_ref:
        refs.append(("source_image", source_artifact_ref))
    if markup_refs_ref:
        refs.append(("markup_refs", markup_refs_ref))
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for kind, artifact_ref in refs:
        if artifact_ref in seen:
            continue
        seen.add(artifact_ref)
        rows.append({"kind": kind, "status": "linked", "artifact_ref": artifact_ref})
    return rows


def _selected(rows: list[dict[str, Any]], selected_id: str) -> dict[str, Any]:
    normalized = str(selected_id or "").strip()
    if normalized:
        for row in rows:
            if str(row.get("markup_candidate_id") or "").strip() == normalized:
                return row
    return rows[0] if rows else {}


def _plan_action(plan: Mapping[str, Any], action_id: str) -> dict[str, Any]:
    actions = _rows(plan.get("actions"))
    for action in actions:
        if str(action.get("action_id") or "").strip() == action_id:
            return action
    return actions[0] if len(actions) == 1 else {}


def _roi_text(roi: Mapping[str, Any]) -> str:
    if not roi:
        return "none"
    return "{space}: x={x}, y={y}, w={w}, h={h}".format(
        space=roi.get("space") or "unknown",
        x=roi.get("x", roi.get("x1", "?")),
        y=roi.get("y", roi.get("y1", "?")),
        w=roi.get("width", roi.get("w", "?")),
        h=roi.get("height", roi.get("h", "?")),
    )


def _summary_text(summary: Mapping[str, Any]) -> str:
    return QCoreApplication.translate(
        "IndustrialCandidateEvidencePanel",
        "state={state}; candidate={candidate}; type={type_id}; evidence={evidence}; artifacts={artifacts}; health={health}; diagnostics={diagnostics}",
    ).format(
        state=summary.get("state") or "unknown",
        candidate=summary.get("candidate_id") or "none",
        type_id=summary.get("type_id") or "none",
        evidence=summary.get("evidence_kind") or "none",
        artifacts=int(summary.get("artifact_count") or 0),
        health=summary.get("artifact_health") or "unknown",
        diagnostics=int(summary.get("diagnostic_count") or 0),
    )


def _table(parent: QWidget, headers: tuple[str, ...], *, height: int) -> QTableWidget:
    table = QTableWidget(parent)
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    header = table.horizontalHeader()
    for index in range(len(headers) - 1):
        header.setSectionResizeMode(index, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(len(headers) - 1, QHeaderView.ResizeMode.Stretch)
    table.setFixedHeight(height)
    return table


def _set_rows(table: QTableWidget, rows: list[tuple[str, ...]]) -> None:
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column_index, value in enumerate(row):
            table.setItem(row_index, column_index, QTableWidgetItem(value))


def _rows(value: object) -> list[dict[str, Any]]:
    return [dict(item) for item in list(value or []) if isinstance(item, Mapping)]


def _mapping(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    converter = getattr(value, "to_dict", None)
    if callable(converter):
        payload = converter()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _authority_hash(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if re.fullmatch(r"sha256:[0-9a-f]{64}", normalized):
        return normalized
    return ""
