"""Industrial draft application, restoration and workspace refresh through CV owners."""

from __future__ import annotations

from ai_agent.adapters.cv_modes.verification import draft_state, verify_draft_state

from ai_agent.contracts import ActionResult, ActionSpec
from typing import Any, Mapping
from ai_agent.adapters.cv_payloads import _failed
from ai_agent.adapters.cv_action_kinds import (
    CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION,
    CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION,
    CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
)

import logging

logger = logging.getLogger(__name__)


def _current_industrial_plan(cv: object) -> object | None:
    for attr in (
        "industrial_cv_plan",
        "industrial_plan",
        "current_industrial_plan",
        "active_industrial_plan",
    ):
        value = getattr(cv, attr, None)
        if value is not None:
            return value
    for getter_name in ("get_industrial_plan", "get_current_industrial_plan"):
        getter = getattr(cv, getter_name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception(
                "agent.cv.industrial_plan_getter_failed getter=%s", getter_name
            )
            continue
        if value is not None:
            return value
    return None


def _apply_industrial_plan_draft(
    cv: object,
    spec: ActionSpec,
    outcome: object,
    *,
    previous_plan: object | None,
    adapter_key: str,
) -> ActionResult | None:
    payload = dict(getattr(outcome, "payload", {}) or {})
    draft_payload = payload.get("draft_plan")
    if not isinstance(draft_payload, Mapping):
        return _failed(
            spec,
            "agent.cv.industrial.plan_invalid",
            "Industrial CV plan draft action did not return a draft_plan.",
            {"adapter_key": adapter_key},
        )
    try:
        from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan

        draft_plan = IndustrialCvPlan.from_dict(dict(draft_payload))
    except Exception as exc:
        return _failed(
            spec,
            "agent.cv.industrial.plan_invalid",
            f"Industrial CV plan draft cannot be applied: {exc}",
            {"adapter_key": adapter_key, "draft_plan": dict(draft_payload)},
        )
    return _set_industrial_plan(cv, draft_plan, spec)


def _attach_industrial_preset_plan_dry_run(
    cv: object,
    outcome: object,
) -> object:
    raw_status = str(getattr(outcome, "status", "") or "").strip().lower()
    if raw_status in {"blocked", "failed"}:
        return outcome
    payload = dict(getattr(outcome, "payload", {}) or {})
    diagnostics = tuple(getattr(outcome, "diagnostics", ()) or ())
    draft_payload = payload.get("draft_plan")
    if not isinstance(draft_payload, Mapping):
        return outcome

    from screen_selector.cv.agent_contracts import CVModeAgentOutcome

    try:
        from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
        from screen_selector.cv.industrial.dry_run import (
            resolve_industrial_input_bundle,
            run_industrial_plan_dry_run,
        )

        plan = IndustrialCvPlan.from_dict(dict(draft_payload))
        inputs = resolve_industrial_input_bundle(cv)
        dry_run = run_industrial_plan_dry_run(
            plan,
            inputs,
            task_card=(
                payload.get("task_card")
                if isinstance(payload.get("task_card"), Mapping)
                else None
            ),
            preset=(
                payload.get("preset")
                if isinstance(payload.get("preset"), Mapping)
                else None
            ),
        ).to_dict()
    except (TypeError, ValueError) as exc:
        logger.error(
            "agent.cv.industrial.preset_dry_run_blocked error=%s",
            exc,
        )
        diagnostic = {
            "code": "agent.cv.industrial.dry_run_input_invalid",
            "message": f"Industrial preset dry-run cannot start: {exc}",
            "severity": "error",
            "safe_action": (
                "Load the source frame referenced by the task card and preview "
                "the preset again."
            ),
        }
        dry_run = _industrial_preset_dry_run_failure_payload(
            payload,
            state="blocked",
            diagnostics=[diagnostic],
        )
        setattr(cv, "industrial_cv_plan_dry_run_preview", dry_run)
        _refresh_industrial_workspace(cv)
        return CVModeAgentOutcome(
            status="blocked",
            payload={**payload, "dry_run": dry_run},
            diagnostics=(*diagnostics, diagnostic),
        )
    except Exception as exc:
        logger.exception("agent.cv.industrial.preset_dry_run_failed")
        diagnostic = {
            "code": "agent.cv.industrial.dry_run_failed",
            "message": f"Industrial preset dry-run failed: {exc}",
            "severity": "error",
            "safe_action": "Inspect the Industrial diagnostics and correct the preset inputs.",
        }
        dry_run = _industrial_preset_dry_run_failure_payload(
            payload,
            state="failed",
            diagnostics=[diagnostic],
        )
        setattr(cv, "industrial_cv_plan_dry_run_preview", dry_run)
        _refresh_industrial_workspace(cv)
        return CVModeAgentOutcome(
            status="failed",
            payload={**payload, "dry_run": dry_run},
            diagnostics=(*diagnostics, diagnostic),
        )

    setattr(cv, "industrial_cv_plan_dry_run_preview", dry_run)
    _refresh_industrial_workspace(cv)
    if not bool(dry_run.get("can_apply_plan")):
        dry_run_diagnostics = tuple(
            dict(item)
            for item in list(dry_run.get("diagnostics") or [])
            if isinstance(item, Mapping)
        )
        if not dry_run_diagnostics:
            dry_run_diagnostics = (
                {
                    "code": "agent.cv.industrial.dry_run_blocked",
                    "message": "Industrial preset dry-run did not reach a runnable state.",
                    "severity": "error",
                },
            )
        return CVModeAgentOutcome(
            status="blocked",
            payload={**payload, "dry_run": dry_run},
            diagnostics=(*diagnostics, *dry_run_diagnostics),
        )
    return CVModeAgentOutcome(
        status=raw_status,
        payload={**payload, "dry_run": dry_run},
        diagnostics=diagnostics,
    )


def _industrial_preset_dry_run_failure_payload(
    payload: Mapping[str, Any],
    *,
    state: str,
    diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    draft = payload.get("draft_plan")
    draft_mapping = dict(draft) if isinstance(draft, Mapping) else {}
    task_card = payload.get("task_card")
    task_mapping = dict(task_card) if isinstance(task_card, Mapping) else {}
    preset = payload.get("preset")
    preset_mapping = dict(preset) if isinstance(preset, Mapping) else {}
    return {
        "schema_version": "industrial-plan-dry-run.v1",
        "state": state,
        "can_apply_plan": False,
        "cv_mode": "industrial",
        "plan_id": str(draft_mapping.get("plan_id") or ""),
        "plan": draft_mapping,
        "run_id": "",
        "run_status": "not_started",
        "task_id": str(task_mapping.get("task_id") or ""),
        "preset_id": str(preset_mapping.get("preset_id") or ""),
        "source_refs": [],
        "candidate_count": 0,
        "candidates": [],
        "diagnostic_count": len(diagnostics),
        "diagnostics": diagnostics,
        "effects": {
            "side_effect_steps_allowed": False,
            "run_persisted": False,
            "plan_applied": False,
            "canonical_markup_mutated": False,
        },
    }


def _set_industrial_plan(
    cv: object,
    plan: object,
    spec: ActionSpec,
) -> ActionResult | None:
    expected = draft_state(plan)
    setattr(cv, "industrial_cv_plan_dry_run_preview", None)
    for setter_name in (
        "set_industrial_cv_plan",
        "set_industrial_plan",
        "apply_industrial_plan_draft",
    ):
        setter = getattr(cv, setter_name, None)
        if not callable(setter):
            continue
        try:
            setter(plan)
        except Exception as exc:
            logger.exception(
                "agent.cv.industrial_plan_setter_failed setter=%s", setter_name
            )
            return _failed(
                spec,
                "agent.cv.industrial.apply_plan_failed",
                f"Industrial CV plan setter failed: {exc}",
                {"setter": setter_name},
            )
        _refresh_industrial_workspace(cv)
        return verify_draft_state(
            spec,
            expected,
            _current_industrial_plan(cv),
            error_code="agent.cv.industrial.apply_plan_rejected",
        )
    setattr(cv, "industrial_cv_plan", plan)
    _refresh_industrial_workspace(cv)
    return verify_draft_state(
        spec,
        expected,
        _current_industrial_plan(cv),
        error_code="agent.cv.industrial.apply_plan_rejected",
    )


def _clear_industrial_plan(cv: object) -> None:
    clearer = getattr(cv, "clear_industrial_plan", None)
    if callable(clearer):
        clearer()
        _refresh_industrial_workspace(cv)
        return
    for attr in (
        "industrial_cv_plan",
        "industrial_plan",
        "current_industrial_plan",
        "active_industrial_plan",
    ):
        if hasattr(cv, attr):
            setattr(cv, attr, None)
            _refresh_industrial_workspace(cv)
            return


def _current_industrial_aux_draft(cv: object, kind: str) -> object | None:
    for attr in _industrial_aux_draft_attrs(kind):
        value = getattr(cv, attr, None)
        if value is not None:
            return value
    for getter_name in _industrial_aux_draft_getters(kind):
        getter = getattr(cv, getter_name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception(
                "agent.cv.industrial_aux_draft_getter_failed getter=%s",
                getter_name,
            )
            continue
        if value is not None:
            return value
    return None


def _apply_industrial_aux_draft(
    cv: object,
    spec: ActionSpec,
    outcome: object,
    *,
    adapter_key: str,
) -> ActionResult | None:
    payload = dict(getattr(outcome, "payload", {}) or {})
    draft_key = _industrial_aux_draft_payload_key(spec.kind)
    draft_payload = payload.get(draft_key)
    if not isinstance(draft_payload, Mapping):
        return _failed(
            spec,
            "agent.cv.industrial.draft_invalid",
            f"Industrial CV draft action did not return {draft_key}.",
            {"adapter_key": adapter_key},
        )
    try:
        draft = _coerce_industrial_aux_draft(spec.kind, draft_payload)
    except Exception as exc:
        return _failed(
            spec,
            "agent.cv.industrial.draft_invalid",
            f"Industrial CV draft cannot be applied: {exc}",
            {"adapter_key": adapter_key, draft_key: dict(draft_payload)},
        )
    return _set_industrial_aux_draft(cv, spec.kind, draft, spec)


def _set_industrial_aux_draft(
    cv: object,
    kind: str,
    draft: object | None,
    spec: ActionSpec,
) -> ActionResult | None:
    expected = draft_state(draft)
    for setter_name in _industrial_aux_draft_setters(kind):
        setter = getattr(cv, setter_name, None)
        if not callable(setter):
            continue
        try:
            setter(draft)
        except Exception as exc:
            logger.exception(
                "agent.cv.industrial_aux_draft_setter_failed setter=%s",
                setter_name,
            )
            return _failed(
                spec,
                "agent.cv.industrial.apply_draft_failed",
                f"Industrial CV draft setter failed: {exc}",
                {"setter": setter_name},
            )
        _refresh_industrial_workspace(cv)
        return verify_draft_state(
            spec, expected, _current_industrial_aux_draft(cv, kind)
        )
    setattr(cv, _industrial_aux_draft_attrs(kind)[0], draft)
    _refresh_industrial_workspace(cv)
    return verify_draft_state(spec, expected, _current_industrial_aux_draft(cv, kind))


def _industrial_aux_draft_payload_key(kind: str) -> str:
    if kind == CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION:
        return "review_draft"
    if kind == CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return "promotion_patch"
    if kind == CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION:
        return "export_draft"
    return "draft"


def _industrial_aux_draft_attrs(kind: str) -> tuple[str, ...]:
    if kind == CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION:
        return ("industrial_cv_review_draft", "industrial_review_draft")
    if kind == CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "industrial_cv_markup_promotion_patch",
            "industrial_markup_promotion_patch",
        )
    if kind == CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION:
        return ("industrial_cv_export_draft", "industrial_export_draft")
    return ("industrial_cv_draft",)


def _industrial_aux_draft_getters(kind: str) -> tuple[str, ...]:
    if kind == CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION:
        return ("get_industrial_review_draft", "get_current_industrial_review_draft")
    if kind == CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "get_industrial_markup_promotion_patch",
            "get_current_industrial_markup_promotion_patch",
        )
    if kind == CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION:
        return ("get_industrial_export_draft", "get_current_industrial_export_draft")
    return ()


def _industrial_aux_draft_setters(kind: str) -> tuple[str, ...]:
    if kind == CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION:
        return ("set_industrial_review_draft", "apply_industrial_review_draft")
    if kind == CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "set_industrial_markup_promotion_patch",
            "apply_industrial_markup_promotion_patch",
        )
    if kind == CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION:
        return ("set_industrial_export_draft", "apply_industrial_export_draft")
    return ()


def _refresh_industrial_workspace(cv: object) -> None:
    try:
        from screen_selector.cv.panel.industrial_workspace import (
            refresh_industrial_cv_workspace,
        )

        refresh_industrial_cv_workspace(cv)
    except Exception:
        logger.exception("agent.cv.industrial_workspace_refresh_failed")


def _coerce_industrial_aux_draft(kind: str, payload: Mapping[str, Any]) -> object:
    if kind == CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION:
        from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision

        return IndustrialReviewDecision.from_dict(dict(payload))
    if kind == CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return dict(payload)
    if kind == CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION:
        from screen_selector.cv.industrial.domain.exports import (
            IndustrialExportManifest,
        )

        return IndustrialExportManifest.from_dict(dict(payload))
    raise ValueError(f"Unsupported industrial draft action kind: {kind}")
