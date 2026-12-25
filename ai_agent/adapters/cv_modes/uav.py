"""Uav draft application, restoration and workspace refresh through CV owners."""

from __future__ import annotations

from ai_agent.adapters.cv_modes.verification import draft_state, verify_draft_state

from ai_agent.contracts import ActionResult, ActionSpec
from typing import Any, Mapping
from ai_agent.adapters.cv_payloads import _failed
from ai_agent.adapters.cv_action_kinds import (
    CV_UAV_CREATE_REVIEW_DRAFT_ACTION,
    CV_UAV_PREPARE_EXPORT_DRAFT_ACTION,
    CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
)

import logging

logger = logging.getLogger(__name__)


def _attach_uav_preset_plan_dry_run(cv: object, outcome: object) -> object:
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
        from screen_selector.cv.uav.domain.plans import UavCvPlan
        from screen_selector.cv.uav.dry_run import (
            resolve_uav_input_bundle,
            run_uav_plan_dry_run,
        )

        plan = UavCvPlan.from_dict(dict(draft_payload))
        dry_run = run_uav_plan_dry_run(
            plan,
            resolve_uav_input_bundle(cv),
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
        logger.error("agent.cv.uav.preset_dry_run_blocked error=%s", exc)
        diagnostic = {
            "code": "agent.cv.uav.dry_run_input_invalid",
            "message": f"UAV preset dry-run cannot start: {exc}",
            "severity": "error",
            "safe_action": (
                "Load the UAV source frame referenced by the task card and "
                "preview the preset again."
            ),
        }
        dry_run = _uav_dry_run_failure(payload, diagnostic)
        setattr(cv, "uav_cv_plan_dry_run_preview", dry_run)
        _refresh_uav_workspace(cv)
        return CVModeAgentOutcome(
            status="blocked",
            payload={**payload, "dry_run": dry_run},
            diagnostics=(*diagnostics, diagnostic),
        )
    except Exception as exc:
        logger.exception("agent.cv.uav.preset_dry_run_failed")
        diagnostic = {
            "code": "agent.cv.uav.dry_run_failed",
            "message": f"UAV preset dry-run failed: {exc}",
            "severity": "error",
        }
        dry_run = _uav_dry_run_failure(payload, diagnostic)
        setattr(cv, "uav_cv_plan_dry_run_preview", dry_run)
        _refresh_uav_workspace(cv)
        return CVModeAgentOutcome(
            status="failed",
            payload={**payload, "dry_run": dry_run},
            diagnostics=(*diagnostics, diagnostic),
        )
    setattr(cv, "uav_cv_plan_dry_run_preview", dry_run)
    _refresh_uav_workspace(cv)
    if not bool(dry_run.get("can_apply_plan")):
        dry_run_diagnostics = tuple(
            dict(item)
            for item in list(dry_run.get("diagnostics") or [])
            if isinstance(item, Mapping)
        ) or (
            {
                "code": "agent.cv.uav.dry_run_blocked",
                "message": "UAV preset dry-run did not reach a runnable state.",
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


def _uav_dry_run_failure(
    payload: Mapping[str, Any],
    diagnostic: Mapping[str, Any],
) -> dict[str, Any]:
    draft = dict(payload.get("draft_plan") or {})
    task = dict(payload.get("task_card") or {})
    preset = dict(payload.get("preset") or {})
    return {
        "schema_version": "uav-plan-dry-run.v1",
        "state": "blocked",
        "can_apply_plan": False,
        "cv_mode": "uav",
        "plan_id": str(draft.get("plan_id") or ""),
        "plan": draft,
        "run_id": "",
        "run_status": "not_started",
        "task_id": str(task.get("task_id") or ""),
        "preset_id": str(preset.get("preset_id") or ""),
        "candidate_count": 0,
        "candidates": [],
        "diagnostic_count": 1,
        "diagnostics": [dict(diagnostic)],
        "effects": {
            "side_effect_steps_allowed": False,
            "run_persisted": False,
            "plan_applied": False,
            "canonical_markup_mutated": False,
            "flight_control_invoked": False,
        },
    }


def _current_uav_plan(cv: object) -> object | None:
    for attr in (
        "uav_cv_plan",
        "uav_plan",
        "current_uav_plan",
        "active_uav_plan",
    ):
        value = getattr(cv, attr, None)
        if value is not None:
            return value
    for getter_name in ("get_uav_plan", "get_current_uav_plan"):
        getter = getattr(cv, getter_name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception(
                "agent.cv.uav_plan_getter_failed getter=%s", getter_name
            )
            continue
        if value is not None:
            return value
    return None


def _apply_uav_plan_draft(
    cv: object,
    spec: ActionSpec,
    outcome: object,
    *,
    adapter_key: str,
) -> ActionResult | None:
    payload = dict(getattr(outcome, "payload", {}) or {})
    draft_payload = payload.get("draft_plan")
    if not isinstance(draft_payload, Mapping):
        return _failed(
            spec,
            "agent.cv.uav.plan_invalid",
            "UAV CV plan draft action did not return a draft_plan.",
            {"adapter_key": adapter_key},
        )
    try:
        from screen_selector.cv.uav.domain.plans import UavCvPlan

        draft_plan = UavCvPlan.from_dict(dict(draft_payload))
    except Exception as exc:
        return _failed(
            spec,
            "agent.cv.uav.plan_invalid",
            f"UAV CV plan draft cannot be applied: {exc}",
            {"adapter_key": adapter_key, "draft_plan": dict(draft_payload)},
        )
    return _set_uav_plan(cv, draft_plan, spec)


def _set_uav_plan(
    cv: object,
    plan: object,
    spec: ActionSpec,
) -> ActionResult | None:
    expected = draft_state(plan)
    setattr(cv, "uav_cv_plan_dry_run_preview", None)
    for setter_name in (
        "set_uav_cv_plan",
        "set_uav_plan",
        "apply_uav_plan_draft",
    ):
        setter = getattr(cv, setter_name, None)
        if not callable(setter):
            continue
        try:
            setter(plan)
        except Exception as exc:
            logger.exception(
                "agent.cv.uav_plan_setter_failed setter=%s", setter_name
            )
            return _failed(
                spec,
                "agent.cv.uav.apply_plan_failed",
                f"UAV CV plan setter failed: {exc}",
                {"setter": setter_name},
            )
        _refresh_uav_workspace(cv)
        return verify_draft_state(
            spec,
            expected,
            _current_uav_plan(cv),
            error_code="agent.cv.uav.apply_plan_rejected",
        )
    setattr(cv, "uav_cv_plan", plan)
    _refresh_uav_workspace(cv)
    return verify_draft_state(
        spec,
        expected,
        _current_uav_plan(cv),
        error_code="agent.cv.uav.apply_plan_rejected",
    )


def _clear_uav_plan(cv: object) -> None:
    clearer = getattr(cv, "clear_uav_plan", None)
    if callable(clearer):
        clearer()
        _refresh_uav_workspace(cv)
        return
    for attr in (
        "uav_cv_plan",
        "uav_plan",
        "current_uav_plan",
        "active_uav_plan",
    ):
        if hasattr(cv, attr):
            setattr(cv, attr, None)
            _refresh_uav_workspace(cv)
            return


def _current_uav_aux_draft(cv: object, kind: str) -> object | None:
    for attr in _uav_aux_draft_attrs(kind):
        value = getattr(cv, attr, None)
        if value is not None:
            return value
    for getter_name in _uav_aux_draft_getters(kind):
        getter = getattr(cv, getter_name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception(
                "agent.cv.uav_aux_draft_getter_failed getter=%s",
                getter_name,
            )
            continue
        if value is not None:
            return value
    return None


def _apply_uav_aux_draft(
    cv: object,
    spec: ActionSpec,
    outcome: object,
    *,
    adapter_key: str,
) -> ActionResult | None:
    payload = dict(getattr(outcome, "payload", {}) or {})
    draft_key = _uav_aux_draft_payload_key(spec.kind)
    draft_payload = payload.get(draft_key)
    if not isinstance(draft_payload, Mapping):
        return _failed(
            spec,
            "agent.cv.uav.draft_invalid",
            f"UAV CV draft action did not return {draft_key}.",
            {"adapter_key": adapter_key},
        )
    try:
        draft = _coerce_uav_aux_draft(spec.kind, draft_payload)
    except Exception as exc:
        return _failed(
            spec,
            "agent.cv.uav.draft_invalid",
            f"UAV CV draft cannot be applied: {exc}",
            {"adapter_key": adapter_key, draft_key: dict(draft_payload)},
        )
    return _set_uav_aux_draft(cv, spec.kind, draft, spec)


def _set_uav_aux_draft(
    cv: object,
    kind: str,
    draft: object | None,
    spec: ActionSpec,
) -> ActionResult | None:
    expected = draft_state(draft)
    for setter_name in _uav_aux_draft_setters(kind):
        setter = getattr(cv, setter_name, None)
        if not callable(setter):
            continue
        try:
            setter(draft)
        except Exception as exc:
            logger.exception(
                "agent.cv.uav_aux_draft_setter_failed setter=%s",
                setter_name,
            )
            return _failed(
                spec,
                "agent.cv.uav.apply_draft_failed",
                f"UAV CV draft setter failed: {exc}",
                {"setter": setter_name},
            )
        _refresh_uav_workspace(cv)
        return verify_draft_state(spec, expected, _current_uav_aux_draft(cv, kind))
    setattr(cv, _uav_aux_draft_attrs(kind)[0], draft)
    _refresh_uav_workspace(cv)
    return verify_draft_state(spec, expected, _current_uav_aux_draft(cv, kind))


def _uav_aux_draft_payload_key(kind: str) -> str:
    if kind == CV_UAV_CREATE_REVIEW_DRAFT_ACTION:
        return "review_draft"
    if kind == CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return "promotion_patch"
    if kind == CV_UAV_PREPARE_EXPORT_DRAFT_ACTION:
        return "export_draft"
    return "draft"


def _uav_aux_draft_attrs(kind: str) -> tuple[str, ...]:
    if kind == CV_UAV_CREATE_REVIEW_DRAFT_ACTION:
        return ("uav_cv_review_draft", "uav_review_draft")
    if kind == CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return ("uav_cv_markup_promotion_patch", "uav_markup_promotion_patch")
    if kind == CV_UAV_PREPARE_EXPORT_DRAFT_ACTION:
        return ("uav_cv_export_draft", "uav_export_draft")
    return ("uav_cv_draft",)


def _uav_aux_draft_getters(kind: str) -> tuple[str, ...]:
    if kind == CV_UAV_CREATE_REVIEW_DRAFT_ACTION:
        return ("get_uav_review_draft", "get_current_uav_review_draft")
    if kind == CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "get_uav_markup_promotion_patch",
            "get_current_uav_markup_promotion_patch",
        )
    if kind == CV_UAV_PREPARE_EXPORT_DRAFT_ACTION:
        return ("get_uav_export_draft", "get_current_uav_export_draft")
    return ()


def _uav_aux_draft_setters(kind: str) -> tuple[str, ...]:
    if kind == CV_UAV_CREATE_REVIEW_DRAFT_ACTION:
        return ("set_uav_review_draft",)
    if kind == CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return ("set_uav_markup_promotion_patch",)
    if kind == CV_UAV_PREPARE_EXPORT_DRAFT_ACTION:
        return ("set_uav_export_draft",)
    return ()


def _refresh_uav_workspace(cv: object) -> None:
    try:
        from screen_selector.cv.panel.uav_workspace import refresh_uav_cv_workspace

        refresh_uav_cv_workspace(cv)
    except Exception:
        logger.exception("agent.cv.uav_workspace_refresh_failed")


def _coerce_uav_aux_draft(kind: str, payload: Mapping[str, Any]) -> object:
    if kind == CV_UAV_CREATE_REVIEW_DRAFT_ACTION:
        from screen_selector.cv.uav.domain.review import UavReviewDecision

        return UavReviewDecision.from_dict(dict(payload))
    if kind == CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return dict(payload)
    if kind == CV_UAV_PREPARE_EXPORT_DRAFT_ACTION:
        from screen_selector.cv.uav.domain.exports import UavExportManifest

        return UavExportManifest.from_dict(dict(payload))
    raise ValueError(f"Unsupported UAV draft action kind: {kind}")
