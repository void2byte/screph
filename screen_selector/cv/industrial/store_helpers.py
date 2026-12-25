from __future__ import annotations

import json
import logging
from pathlib import Path
import shutil
from typing import Any

from .domain.diagnostics import IndustrialDiagnostic
from .domain.markup import (
    IndustrialMarkupRefPackage,
)
from .domain.review import IndustrialReviewDecision
from .domain.review_audit import (
    INDUSTRIAL_REVIEW_DECISION_AUDIT_SCHEMA,
    IndustrialReviewDecisionAudit,
)
from .execution.runner import IndustrialCvPlanRunResult
from .store_artifacts import (
    _relative,
    _read_json_object,
    _write_jsonl_atomic,
)
from .workflow_status import industrial_workflow_status

logger = logging.getLogger(__name__)


def _restore_file(path: Path, payload: bytes | None) -> None:
    """Restore a review log when a multi-file publication fails."""
    if payload is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.rollback.tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def _build_report(
    result: IndustrialCvPlanRunResult,
    *,
    artifact_refs: dict[str, str] | None = None,
) -> dict[str, Any]:
    refs = dict(artifact_refs or {})
    measurements: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    for output in result.run.outputs.values():
        industrial = dict(dict(output or {}).get("data", {}) or {}).get("industrial")
        if not isinstance(industrial, dict):
            continue
        measurements.extend(
            dict(item)
            for item in industrial.get("measurements", [])
            if isinstance(item, dict)
        )
        decisions.extend(
            dict(item)
            for item in industrial.get("decisions", [])
            if isinstance(item, dict)
        )
    return {
        "report_role": "industrial_cv_report",
        "run_id": result.run.run_id,
        "plan_id": result.plan.plan_id,
        "status": result.run.status,
        "markup_refs_ref": refs.get("markup_refs", ""),
        "measurements": measurements,
        "decisions": decisions,
        "diagnostics": [item.to_dict() for item in result.run.diagnostics],
    }


def _append_unique(
    existing: tuple[str, ...], additions: tuple[str, ...]
) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*existing, *(item for item in additions if item))))


def _trace_write_failure_diagnostic(
    *,
    run_id: str,
    plan_id: str,
    trace_path: Path,
    root: Path,
    error: Exception,
) -> IndustrialDiagnostic:
    try:
        trace_ref = _relative(trace_path, root)
    except ValueError:
        trace_ref = str(trace_path)
    return IndustrialDiagnostic(
        code="trace_write_failed",
        message="Industrial run trace could not be persisted.",
        severity="error",
        plan_id=plan_id,
        run_id=run_id,
        required={
            "trace_artifact": "complete JSON trace before run persistence",
        },
        found={
            "trace_ref": trace_ref,
            "error_type": type(error).__name__,
            "error": str(error),
        },
        safe_action=(
            "Do not review or export this run. Correct trace serialization or "
            "storage access, then rerun the Industrial plan."
        ),
        details={"persistence_stage": "trace_write"},
    )


def _remove_failed_staging_directory(
    staging_dir: Path,
    *,
    expected_parent: Path,
) -> None:
    if not staging_dir.exists():
        return
    resolved_staging = staging_dir.resolve()
    resolved_parent = expected_parent.resolve()
    if resolved_staging.parent != resolved_parent or not staging_dir.name.startswith(
        "."
    ):
        logger.error(
            "industrial.store.staging_cleanup_refused path=%s expected_parent=%s",
            resolved_staging,
            resolved_parent,
        )
        return
    try:
        shutil.rmtree(resolved_staging)
    except Exception:
        logger.exception(
            "industrial.store.staging_cleanup_failed path=%s",
            resolved_staging,
        )


def _read_jsonl(
    path: Path, *, row_description: str = "Industrial JSONL row",
) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                payload = json.loads(line)
                if not isinstance(payload, dict):
                    raise ValueError(f"{row_description} must be an object.")
                rows.append(payload)
    return rows


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    rows = _read_jsonl(path)
    rows.append(dict(row))
    _write_jsonl_atomic(path, rows)


def _side_effect_workflow_status(
    *,
    operation: str,
    allow_workflow_not_ready: bool,
) -> dict[str, Any]:
    workflow = industrial_workflow_status()
    if bool(workflow.get("workflow_ready")):
        return workflow
    reason = str(workflow.get("blocked_reason") or "industrial_workflow_not_ready")
    if allow_workflow_not_ready:
        return workflow
    raise ValueError(
        f"workflow_not_ready: Industrial {operation} is blocked while {reason}."
    )


def _review_decision_audit_from_metadata(
    decision: IndustrialReviewDecision,
    *,
    run_payload: dict[str, Any],
) -> IndustrialReviewDecisionAudit | None:
    metadata = dict(decision.metadata or {})
    audit = dict(metadata.get("audit") or {})
    if not audit:
        return None
    if (
        audit.get("confirmed") is not True
        and not str(audit.get("confirmation_id") or "").strip()
    ):
        return None
    decision_id = str(decision.decision_id or "").strip()
    confirmation_id = str(audit.get("confirmation_id") or "").strip()
    audit_id = str(audit.get("audit_id") or "").strip()
    if not audit_id and decision_id and confirmation_id:
        audit_id = f"{decision_id}_{confirmation_id}"
    return IndustrialReviewDecisionAudit.from_dict(
        {
            "schema_version": INDUSTRIAL_REVIEW_DECISION_AUDIT_SCHEMA,
            "audit_id": audit_id,
            "decision_id": decision_id,
            "decision": decision.decision,
            "run_id": decision.run_id,
            "run_ref": decision.run_ref,
            "plan_id": (
                audit.get("plan_id")
                or metadata.get("plan_id")
                or run_payload.get("plan_id")
                or ""
            ),
            "plan_ref": audit.get("plan_ref") or metadata.get("plan_ref") or "",
            "artifact_ref": audit.get("artifact_ref") or decision.artifact_ref,
            "markup_candidate_id": (
                audit.get("candidate_id")
                or audit.get("markup_candidate_id")
                or decision.markup_candidate_id
            ),
            "markup_refs_ref": (
                audit.get("markup_refs_ref") or metadata.get("markup_refs_ref") or ""
            ),
            "actor": (
                audit.get("actor")
                or audit.get("actor_id")
                or audit.get("operator_id")
                or audit.get("caller")
                or ""
            ),
            "confirmed_at": audit.get("confirmed_at") or "",
            "context_revision": audit.get("context_revision") or "",
            "confirmation_id": confirmation_id,
            "confirmed": audit.get("confirmed") is True,
            "source": (
                audit.get("source") or "industrial_workspace.review_candidate_action"
            ),
            "workflow_status": metadata.get("workflow_status") or {},
            "metadata": {
                "review_target": dict(metadata.get("review_target") or {}),
            },
        }
    )


def _root_relative_run_ref(ref: str, *, run_ref: str, root: Path) -> str:
    text = str(ref or "").strip()
    if not text:
        return ""
    path = Path(text)
    if path.is_absolute():
        return _relative(path, root)
    run_path = root / run_ref
    resolved = (run_path.parent / path).resolve()
    return _relative(resolved, root)


def _resolve_artifact_ref(ref: str, *, run_ref: str, root: Path) -> Path:
    text = str(ref or "").strip()
    if not text:
        raise ValueError("Industrial artifact_ref is required.")
    path = Path(text)
    root_path = root.resolve()
    if path.is_absolute():
        resolved = path.resolve()
    else:
        run_path = (root / run_ref).resolve()
        resolved = (run_path.parent / path).resolve()
    if resolved != root_path and root_path not in resolved.parents:
        raise ValueError(
            f"Industrial artifact_ref escapes industrial CV artifact root: {ref}"
        )
    return resolved


def _normalized_artifact_ref_for_run(
    ref: str,
    *,
    run_ref: str,
    root: Path,
) -> str:
    text = str(ref or "").replace("\\", "/").strip()
    if not text:
        raise ValueError("Industrial persisted artifact ref is required.")
    path = Path(text)
    root_path = root.resolve()
    if path.is_absolute():
        resolved = path.resolve()
    elif text.startswith("runs/"):
        resolved = (root_path / path).resolve()
    else:
        resolved = _resolve_artifact_ref(text, run_ref=run_ref, root=root_path)
    if resolved != root_path and root_path not in resolved.parents:
        raise ValueError(
            "Industrial persisted artifact ref escapes artifact root: " f"{text}"
        )
    return _relative(resolved, root_path)


def _markup_ref_package_for_run(
    run_payload: dict[str, Any],
    *,
    run_ref: str,
    root: Path,
) -> IndustrialMarkupRefPackage:
    refs = dict(run_payload.get("artifact_refs", {}) or {})
    markup_refs_ref = str(refs.get("markup_refs") or "").strip()
    if not markup_refs_ref:
        raise ValueError(
            "Industrial canonical markup apply requires run markup_refs artifact."
        )
    markup_path = _resolve_artifact_ref(markup_refs_ref, run_ref=run_ref, root=root)
    return IndustrialMarkupRefPackage.from_dict(_read_json_object(markup_path))


def _latest_accepted_review_for_candidate(
    decisions: tuple[IndustrialReviewDecision, ...],
    *,
    run_id: str,
    run_ref: str,
    markup_candidate_id: str,
) -> IndustrialReviewDecision | None:
    candidate_id = str(markup_candidate_id or "").strip()
    for decision in reversed(decisions):
        if decision.run_id != run_id:
            continue
        if decision.run_ref and decision.run_ref != run_ref:
            continue
        if decision.markup_candidate_id != candidate_id:
            continue
        # The append-only log's latest matching row supersedes earlier choices.
        # Rejected/needs_rework must not resurrect a previous acceptance.
        return decision if decision.decision == "accepted" else None
    return None


def _accepted_review_for_promotion_audit(
    decisions: tuple[IndustrialReviewDecision, ...],
    *,
    run_id: str,
    run_ref: str,
    markup_candidate_id: str,
    decision_id: str,
) -> IndustrialReviewDecision | None:
    # A new apply must cite the current accepted decision, not a superseded one.
    decision = _latest_accepted_review_for_candidate(
        decisions,
        run_id=run_id,
        run_ref=run_ref,
        markup_candidate_id=markup_candidate_id,
    )
    expected_decision_id = str(decision_id or "").strip()
    if decision is None or decision.decision_id != expected_decision_id:
        return None
    return decision


def _run_artifact_root_ref(
    run_payload: dict[str, Any],
    run_ref: str,
    key: str,
    root: Path,
) -> str:
    ref = str(dict(run_payload.get("artifact_refs", {}) or {}).get(key) or "")
    if not ref:
        return ""
    return _root_relative_run_ref(ref, run_ref=run_ref, root=root)
