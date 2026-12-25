"""GUI-facing status projection for Action CV consumer artifacts."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QCoreApplication

from ..domain.manifests import ActionCvArtifactLayout
from ..domain.models import ActionCvDiagnostic, ActionCvRun, ReviewDecision

ACTION_CV_DECISIONS_JSONL = "decisions.jsonl"
ACTION_CV_STATUS_PROJECTION_JSON = "status_projection.json"
ACTION_CV_TARGETS_JSONL = "action_cv_targets.jsonl"


@dataclass(frozen=True)
class ActionCvStatusDefinition:
    status: str
    label: str
    tooltip: str
    color_token: str
    icon_name: str


@dataclass(frozen=True)
class ActionCvActionUiStatus:
    action_id: str
    status: str
    label: str
    tooltip: str
    color_token: str
    icon_name: str
    candidates_total: int = 0
    accepted_total: int = 0
    exported_total: int = 0
    rejected_total: int = 0
    diagnostics_errors: int = 0
    diagnostics_warnings: int = 0
    latest_run_id: str = ""
    latest_plan_id: str = ""
    primary_candidate_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def needs_review(self) -> bool:
        return self.status == "needs_review"

    @property
    def failed(self) -> bool:
        return self.status in {"failed_retryable", "failed_final", "blocked_privacy", "blocked_llm"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "status": self.status,
            "label": self.label,
            "tooltip": self.tooltip,
            "color_token": self.color_token,
            "icon_name": self.icon_name,
            "candidates_total": self.candidates_total,
            "accepted_total": self.accepted_total,
            "exported_total": self.exported_total,
            "rejected_total": self.rejected_total,
            "diagnostics_errors": self.diagnostics_errors,
            "diagnostics_warnings": self.diagnostics_warnings,
            "latest_run_id": self.latest_run_id,
            "latest_plan_id": self.latest_plan_id,
            "primary_candidate_id": self.primary_candidate_id,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class ActionCvSessionUiStatus:
    status: str
    label: str
    tooltip: str
    color_token: str
    icon_name: str
    actions_total: int = 0
    actions_done: int = 0
    review_total: int = 0
    accepted_total: int = 0
    failed_total: int = 0
    candidate_total: int = 0
    items: tuple[ActionCvActionUiStatus, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "label": self.label,
            "tooltip": self.tooltip,
            "color_token": self.color_token,
            "icon_name": self.icon_name,
            "actions_total": self.actions_total,
            "actions_done": self.actions_done,
            "review_total": self.review_total,
            "accepted_total": self.accepted_total,
            "failed_total": self.failed_total,
            "candidate_total": self.candidate_total,
            "items": [item.to_dict() for item in self.items],
        }


def build_action_cv_status(
    recording_dir: str | Path,
    *,
    write_projection: bool = False,
) -> ActionCvSessionUiStatus:
    layout = (
        recording_dir
        if isinstance(recording_dir, ActionCvArtifactLayout)
        else ActionCvArtifactLayout.for_recording(recording_dir)
    )
    if not layout.root.exists():
        return _session_status("disabled")

    action_ids = _read_action_ids(layout)
    current_action_ids = set(action_ids)
    runs_by_action = _filter_action_map(
        _read_runs_by_action(layout),
        current_action_ids,
    )
    llm_status_by_action = _filter_action_map(
        _read_llm_status_by_action(layout),
        current_action_ids,
    )
    decisions_by_action = _filter_action_map(
        _read_review_decisions_by_action(layout),
        current_action_ids,
    )
    exported_candidate_ids_by_action = _filter_action_map(
        _read_exported_candidate_ids_by_action(layout),
        current_action_ids,
    )
    queue_cancelled = _read_llm_queue_cancelled(layout)

    all_action_ids = sorted(current_action_ids)
    items = tuple(
        _action_status(
            action_id,
            runs_by_action.get(action_id, ()),
            llm_status_by_action.get(action_id, ""),
            decisions_by_action.get(action_id, ()),
            exported_candidate_ids_by_action.get(action_id, frozenset()),
            queue_cancelled,
        )
        for action_id in all_action_ids
    )
    session = _aggregate_session(items)
    if write_projection:
        _write_projection(layout, session)
    return session


def status_definition(status: str) -> ActionCvStatusDefinition:
    normalized = _normalize_status(status)
    label, tooltip, color, icon = _STATUS_DEFINITIONS.get(
        normalized,
        _STATUS_DEFINITIONS["ready"],
    )
    return ActionCvStatusDefinition(
        status=normalized,
        label=QCoreApplication.translate('ActionCvStatusModel', label),
        tooltip=QCoreApplication.translate('ActionCvStatusModel', tooltip),
        color_token=color,
        icon_name=icon,
    )


def _action_status(
    action_id: str,
    runs: tuple[ActionCvRun, ...],
    llm_status: str,
    decisions: tuple[ReviewDecision, ...],
    exported_candidate_ids: frozenset[str],
    queue_cancelled: bool = False,
) -> ActionCvActionUiStatus:
    latest_run = runs[-1] if runs else None
    candidates_total = sum(len(run.candidates) for run in runs)
    latest_candidates = latest_run.candidates if latest_run is not None else ()
    latest_decisions = tuple(_latest_decisions_by_candidate(decisions).values())
    accepted = tuple(decision for decision in latest_decisions if _decision_status(decision) == "accepted")
    rejected = tuple(decision for decision in latest_decisions if _decision_status(decision) == "rejected")
    exported_decisions = tuple(
        decision for decision in latest_decisions if _decision_status(decision) == "exported"
    )
    accepted_candidate_ids = {decision.candidate_id for decision in accepted if decision.candidate_id}
    exported_ids = {
        candidate_id
        for candidate_id in exported_candidate_ids
        if candidate_id in accepted_candidate_ids
    }
    exported_total = len(exported_ids) + sum(
        1
        for decision in exported_decisions
        if decision.candidate_id and decision.candidate_id not in exported_ids
    )
    diagnostics = tuple(_iter_run_diagnostics(runs))
    status = _derive_action_status(
        latest_run=latest_run,
        llm_status=llm_status,
        candidates_total=candidates_total,
        accepted_total=len(accepted),
        exported_total=exported_total,
        queue_cancelled=queue_cancelled,
    )
    definition = status_definition(status)
    primary_candidate_id = ""
    if accepted:
        primary_candidate_id = accepted[-1].candidate_id
    elif latest_candidates:
        primary_candidate_id = latest_candidates[0].candidate_id
    primary_candidate = _candidate_by_id(latest_candidates, primary_candidate_id)
    metadata: dict[str, Any] = {
        "llm_status": llm_status,
        "decision_count": len(decisions),
        "latest_run_artifact_refs": (
            dict(latest_run.artifact_refs) if latest_run is not None else {}
        ),
        "exported_candidate_ids": sorted(exported_ids),
        "llm_queue_cancelled": bool(queue_cancelled),
    }
    if primary_candidate is not None:
        metadata.update(
            {
                "primary_candidate_score": primary_candidate.score,
                "primary_candidate_method": primary_candidate.method,
                "primary_candidate_frame_phase": primary_candidate.frame_phase,
                "primary_candidate_bbox": (
                    primary_candidate.bbox.to_dict()
                    if primary_candidate.bbox is not None
                    else {}
                ),
                "primary_candidate_evidence": dict(primary_candidate.evidence),
                "primary_candidate_labels": dict(primary_candidate.labels),
                "primary_candidate_diagnostic_codes": [
                    diagnostic.code for diagnostic in primary_candidate.diagnostics
                ],
            }
        )
    return ActionCvActionUiStatus(
        action_id=action_id,
        status=definition.status,
        label=definition.label,
        tooltip=_action_tooltip(action_id, definition, candidates_total, diagnostics),
        color_token=definition.color_token,
        icon_name=definition.icon_name,
        candidates_total=candidates_total,
        accepted_total=len(accepted),
        exported_total=exported_total,
        rejected_total=len(rejected),
        diagnostics_errors=sum(1 for item in diagnostics if item.severity == "error"),
        diagnostics_warnings=sum(1 for item in diagnostics if item.severity == "warning"),
        latest_run_id=latest_run.run_id if latest_run is not None else "",
        latest_plan_id=latest_run.plan_id if latest_run is not None else "",
        primary_candidate_id=primary_candidate_id,
        metadata=metadata,
    )


def _derive_action_status(
    *,
    latest_run: ActionCvRun | None,
    llm_status: str,
    candidates_total: int,
    accepted_total: int,
    exported_total: int,
    queue_cancelled: bool = False,
) -> str:
    if exported_total:
        return "exported"
    if accepted_total:
        return "accepted"
    if latest_run is not None:
        if latest_run.status == "needs_review" or candidates_total:
            return "needs_review"
        if latest_run.status in {"cv_done_no_candidates"}:
            return "failed_retryable"
        if latest_run.status.startswith("failed"):
            return latest_run.status
        return "cv_running"
    if queue_cancelled:
        return "failed_retryable"
    if llm_status in {"blocked_privacy"}:
        return "blocked_privacy"
    if llm_status in {"failed_retryable", "invalid_response", "blocked_request"}:
        return "failed_retryable"
    if llm_status in {"parsed", "cache_hit"}:
        return "cv_running"
    if llm_status:
        return "llm_planning"
    return "ready"


def _aggregate_session(items: tuple[ActionCvActionUiStatus, ...]) -> ActionCvSessionUiStatus:
    if not items:
        return _session_status("ready")
    failed_total = sum(1 for item in items if item.failed)
    review_total = sum(1 for item in items if item.status == "needs_review")
    accepted_total = sum(1 for item in items if item.status in {"accepted", "exported"})
    done_total = sum(
        1
        for item in items
        if item.status in {"needs_review", "accepted", "exported", "failed_final", "failed_retryable", "blocked_privacy", "blocked_llm"}
    )
    if failed_total:
        status = "failed_retryable"
    elif review_total:
        status = "needs_review"
    elif accepted_total == len(items):
        status = "accepted"
    elif done_total:
        status = "cv_running"
    else:
        status = "ready"
    definition = status_definition(status)
    return ActionCvSessionUiStatus(
        status=definition.status,
        label=definition.label,
        tooltip=_session_tooltip(definition, len(items), done_total, review_total, failed_total),
        color_token=definition.color_token,
        icon_name=definition.icon_name,
        actions_total=len(items),
        actions_done=done_total,
        review_total=review_total,
        accepted_total=accepted_total,
        failed_total=failed_total,
        candidate_total=sum(item.candidates_total for item in items),
        items=items,
    )


def _session_status(status: str) -> ActionCvSessionUiStatus:
    definition = status_definition(status)
    return ActionCvSessionUiStatus(
        status=definition.status,
        label=definition.label,
        tooltip=definition.tooltip,
        color_token=definition.color_token,
        icon_name=definition.icon_name,
    )


def _read_action_ids(layout: ActionCvArtifactLayout) -> tuple[str, ...]:
    return _read_action_ids_from_jobs(layout)


def _read_action_ids_from_jobs(layout: ActionCvArtifactLayout) -> tuple[str, ...]:
    ids: set[str] = set()
    for payload in _read_jsonl(layout.jobs_dir / "jobs_000001.jsonl"):
        action_id = str(payload.get("action_id") or "").strip()
        if action_id:
            ids.add(action_id)
    return tuple(sorted(ids))


def _read_runs_by_action(layout: ActionCvArtifactLayout) -> dict[str, tuple[ActionCvRun, ...]]:
    result: dict[str, list[ActionCvRun]] = {}
    for path in sorted(layout.runs_dir.glob("*/*.json")):
        if not path.name.startswith("run") and not path.name.startswith("plan_"):
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        try:
            run = ActionCvRun.from_dict(payload)
        except Exception:
            continue
        if run.action_id:
            result.setdefault(run.action_id, []).append(run)
    return {key: tuple(value) for key, value in result.items()}


def _read_llm_status_by_action(layout: ActionCvArtifactLayout) -> dict[str, str]:
    queued = _read_llm_status_by_action_from_queue(layout)
    return queued if queued is not None else {}


def _read_llm_status_by_action_from_queue(
    layout: ActionCvArtifactLayout,
) -> dict[str, str] | None:
    path = layout.diagnostics_dir / "llm_planning_queue.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return None
    result: dict[str, str] = {}
    for item in payload.get("items", []):
        if not isinstance(item, dict):
            continue
        action_id = str(item.get("action_id") or "").strip()
        status = str(item.get("status") or "").strip()
        if action_id and status:
            result[action_id] = status
    return result


def _read_review_decisions_by_action(
    layout: ActionCvArtifactLayout,
) -> dict[str, tuple[ReviewDecision, ...]]:
    path = layout.review_dir / ACTION_CV_DECISIONS_JSONL
    result: dict[str, list[ReviewDecision]] = {}
    for payload in _read_jsonl(path):
        try:
            decision = ReviewDecision.from_dict(payload)
        except Exception:
            continue
        if decision.action_id:
            result.setdefault(decision.action_id, []).append(decision)
    return {key: tuple(value) for key, value in result.items()}


def _read_exported_candidate_ids_by_action(
    layout: ActionCvArtifactLayout,
) -> dict[str, frozenset[str]]:
    path = layout.exports_dir / ACTION_CV_TARGETS_JSONL
    result: dict[str, set[str]] = {}
    for payload in _read_jsonl(path):
        action_id = str(payload.get("action_id") or "").strip()
        candidate_id = str(payload.get("candidate_id") or "").strip()
        if action_id and candidate_id:
            result.setdefault(action_id, set()).add(candidate_id)
    return {key: frozenset(value) for key, value in result.items()}


def _read_llm_queue_cancelled(layout: ActionCvArtifactLayout) -> bool:
    path = layout.diagnostics_dir / "llm_planning_queue.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return bool(isinstance(payload, dict) and payload.get("cancelled"))


def _filter_action_map(payload: dict[str, Any], action_ids: set[str]) -> dict[str, Any]:
    if not action_ids:
        return dict(payload)
    return {key: value for key, value in payload.items() if key in action_ids}


def _read_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    if not path.exists():
        return ()
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except Exception:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return tuple(rows)


def _iter_run_diagnostics(runs: tuple[ActionCvRun, ...]) -> Iterable[ActionCvDiagnostic]:
    for run in runs:
        yield from run.diagnostics
        for candidate in run.candidates:
            yield from candidate.diagnostics


def _decision_status(decision: ReviewDecision) -> str:
    return str(
        decision.status
        or decision.metadata.get("decision")
        or decision.metadata.get("status")
        or ""
    ).strip()


def _latest_decisions_by_candidate(
    decisions: tuple[ReviewDecision, ...],
) -> dict[str, ReviewDecision]:
    result: dict[str, ReviewDecision] = {}
    for decision in decisions:
        if decision.candidate_id:
            result[decision.candidate_id] = decision
    return result


def _candidate_by_id(candidates, candidate_id: str):
    if not candidate_id:
        return None
    for candidate in candidates:
        if candidate.candidate_id == candidate_id:
            return candidate
    return None


def _action_tooltip(
    action_id: str,
    definition: ActionCvStatusDefinition,
    candidates_total: int,
    diagnostics: tuple[ActionCvDiagnostic, ...],
) -> str:
    errors = sum(1 for item in diagnostics if item.severity == "error")
    warnings = sum(1 for item in diagnostics if item.severity == "warning")
    parts = [
        QCoreApplication.translate('ActionCvStatusModel', "Action {action}: {status}.").format(
            action=action_id,
            status=definition.label,
        ),
        QCoreApplication.translate('ActionCvStatusModel', "Candidates: {count}.").format(count=candidates_total),
    ]
    if errors or warnings:
        parts.append(
            QCoreApplication.translate('ActionCvStatusModel', "Diagnostics: errors={errors}, warnings={warnings}.").format(
                errors=errors,
                warnings=warnings,
            )
        )
    return " ".join(parts)


def _session_tooltip(
    definition: ActionCvStatusDefinition,
    actions_total: int,
    done_total: int,
    review_total: int,
    failed_total: int,
) -> str:
    return QCoreApplication.translate('ActionCvStatusModel',
        "{status}: actions={actions}, done={done}, review={review}, failed={failed}."
    ).format(
        status=definition.label,
        actions=actions_total,
        done=done_total,
        review=review_total,
        failed=failed_total,
    )


def _write_projection(layout: ActionCvArtifactLayout, session: ActionCvSessionUiStatus) -> None:
    path = layout.diagnostics_dir / ACTION_CV_STATUS_PROJECTION_JSON
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _normalize_status(status: str) -> str:
    normalized = str(status or "ready").strip()
    if normalized not in _STATUS_DEFINITIONS:
        return "ready"
    return normalized


def _translation_catalog_for_lupdate() -> tuple[str, ...]:
    """Keep variable-backed status strings visible to Qt lupdate."""

    return (
        QCoreApplication.translate("ActionCvStatusModel", "Action {action}: {status}."),
        QCoreApplication.translate("ActionCvStatusModel", "Candidates: {count}."),
        QCoreApplication.translate("ActionCvStatusModel", "Diagnostics: errors={errors}, warnings={warnings}."),
        QCoreApplication.translate("ActionCvStatusModel", "{status}: actions={actions}, done={done}, review={review}, failed={failed}."),
        QCoreApplication.translate("ActionCvStatusModel", "CV выключен"),
        QCoreApplication.translate("ActionCvStatusModel", "Action CV consumer не запущен для этой записи."),
        QCoreApplication.translate("ActionCvStatusModel", "Готово"),
        QCoreApplication.translate("ActionCvStatusModel", "Артефакты готовы к следующему шагу обработки."),
        QCoreApplication.translate("ActionCvStatusModel", "Нужен LLM"),
        QCoreApplication.translate("ActionCvStatusModel", "Нужен активный LLM-профиль для роли CV."),
        QCoreApplication.translate("ActionCvStatusModel", "Блок privacy"),
        QCoreApplication.translate("ActionCvStatusModel", "Privacy policy заблокировала передачу изображений в LLM."),
        QCoreApplication.translate("ActionCvStatusModel", "В очереди"),
        QCoreApplication.translate("ActionCvStatusModel", "Действие ожидает обработки."),
        QCoreApplication.translate("ActionCvStatusModel", "Индексация"),
        QCoreApplication.translate("ActionCvStatusModel", "Consumer читает действия и привязанные кадры."),
        QCoreApplication.translate("ActionCvStatusModel", "Готовлю кадры"),
        QCoreApplication.translate("ActionCvStatusModel", "Consumer сохраняет durable кадры для обработки."),
        QCoreApplication.translate("ActionCvStatusModel", "LLM планирует"),
        QCoreApplication.translate("ActionCvStatusModel", "LLM выбирает методы, параметры и области применения."),
        QCoreApplication.translate("ActionCvStatusModel", "CV выполняется"),
        QCoreApplication.translate("ActionCvStatusModel", "Локальный CV runtime выполняет план разметки."),
        QCoreApplication.translate("ActionCvStatusModel", "Нужен review"),
        QCoreApplication.translate("ActionCvStatusModel", "Есть кандидаты объектов, которые нужно подтвердить или исправить."),
        QCoreApplication.translate("ActionCvStatusModel", "Принято"),
        QCoreApplication.translate("ActionCvStatusModel", "Кандидат подтвержден пользователем."),
        QCoreApplication.translate("ActionCvStatusModel", "Экспортировано"),
        QCoreApplication.translate("ActionCvStatusModel", "Принятый результат экспортирован в downstream артефакты."),
        QCoreApplication.translate("ActionCvStatusModel", "Нужен retry"),
        QCoreApplication.translate("ActionCvStatusModel", "Обработка не завершилась, но действие можно повторить."),
        QCoreApplication.translate("ActionCvStatusModel", "Ошибка"),
        QCoreApplication.translate("ActionCvStatusModel", "Обработка действия завершилась ошибкой."),
    )


_STATUS_DEFINITIONS: dict[str, tuple[str, str, str, str]] = {
    "disabled": (
        "CV выключен",
        "Action CV consumer не запущен для этой записи.",
        "muted",
        "circle-off",
    ),
    "ready": (
        "Готово",
        "Артефакты готовы к следующему шагу обработки.",
        "neutral",
        "circle",
    ),
    "blocked_llm": (
        "Нужен LLM",
        "Нужен активный LLM-профиль для роли CV.",
        "warning",
        "plug-zap",
    ),
    "blocked_privacy": (
        "Блок privacy",
        "Privacy policy заблокировала передачу изображений в LLM.",
        "warning",
        "shield-alert",
    ),
    "queued": (
        "В очереди",
        "Действие ожидает обработки.",
        "info",
        "list-ordered",
    ),
    "indexing": (
        "Индексация",
        "Consumer читает действия и привязанные кадры.",
        "info",
        "search",
    ),
    "materializing_frames": (
        "Готовлю кадры",
        "Consumer сохраняет durable кадры для обработки.",
        "info",
        "image",
    ),
    "llm_planning": (
        "LLM планирует",
        "LLM выбирает методы, параметры и области применения.",
        "info",
        "sparkles",
    ),
    "cv_running": (
        "CV выполняется",
        "Локальный CV runtime выполняет план разметки.",
        "info",
        "scan-search",
    ),
    "needs_review": (
        "Нужен review",
        "Есть кандидаты объектов, которые нужно подтвердить или исправить.",
        "accent",
        "badge-check",
    ),
    "accepted": (
        "Принято",
        "Кандидат подтвержден пользователем.",
        "success",
        "check-circle",
    ),
    "exported": (
        "Экспортировано",
        "Принятый результат экспортирован в downstream артефакты.",
        "success",
        "send",
    ),
    "failed_retryable": (
        "Нужен retry",
        "Обработка не завершилась, но действие можно повторить.",
        "danger",
        "rotate-ccw",
    ),
    "failed_final": (
        "Ошибка",
        "Обработка действия завершилась ошибкой.",
        "danger",
        "x-circle",
    ),
}
