"""Ground Robotics draft application, restoration and workspace refresh through CV owners."""

from __future__ import annotations

from ai_agent.adapters.cv_modes.verification import draft_state, verify_draft_state

from ai_agent.contracts import ActionResult, ActionSpec
from typing import Mapping
from ai_agent.adapters.cv_payloads import _failed
from ai_agent.adapters.cv_action_kinds import (
    CV_GROUND_ROBOTICS_CREATE_PLAN_DRAFT_ACTION,
)
from ai_agent.adapters.cv_modes.generic import (
    _refresh_generic_mode_workspace,
)

import logging

logger = logging.getLogger(__name__)


def _current_ground_robotics_plan(cv: object) -> object | None:
    for attr in (
        "ground_robotics_cv_plan",
        "ground_robotics_plan",
        "current_ground_robotics_plan",
        "active_ground_robotics_plan",
    ):
        value = getattr(cv, attr, None)
        if value is not None:
            return value
    for getter_name in (
        "get_ground_robotics_plan",
        "get_current_ground_robotics_plan",
    ):
        getter = getattr(cv, getter_name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception(
                "agent.cv.ground_robotics_plan_getter_failed getter=%s",
                getter_name,
            )
            continue
        if value is not None:
            return value
    return None


def _apply_ground_robotics_plan_draft(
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
            "agent.cv.ground_robotics.plan_invalid",
            "Ground robotics CV plan draft action did not return a draft_plan.",
            {"adapter_key": adapter_key},
        )
    try:
        from screen_selector.cv.ground_robotics.domain.plans import (
            GroundRobotCvPlan,
        )

        draft_plan = GroundRobotCvPlan.from_dict(dict(draft_payload))
    except Exception as exc:
        return _failed(
            spec,
            "agent.cv.ground_robotics.plan_invalid",
            f"Ground robotics CV plan draft cannot be applied: {exc}",
            {"adapter_key": adapter_key, "draft_plan": dict(draft_payload)},
        )
    return _set_ground_robotics_plan(cv, draft_plan, spec)


def _set_ground_robotics_plan(
    cv: object,
    plan: object | None,
    spec: ActionSpec,
) -> ActionResult | None:
    expected = draft_state(plan)
    for setter_name in (
        "set_ground_robotics_cv_plan",
        "set_ground_robotics_plan",
        "apply_ground_robotics_plan_draft",
    ):
        setter = getattr(cv, setter_name, None)
        if not callable(setter):
            continue
        try:
            setter(plan)
        except Exception as exc:
            logger.exception(
                "agent.cv.ground_robotics_plan_setter_failed setter=%s",
                setter_name,
            )
            return _failed(
                spec,
                "agent.cv.ground_robotics.apply_plan_failed",
                f"Ground robotics CV plan setter failed: {exc}",
                {"setter": setter_name},
            )
        _refresh_generic_mode_workspace(cv, spec.kind)
        return verify_draft_state(
            spec,
            expected,
            _current_ground_robotics_plan(cv),
            error_code="agent.cv.ground_robotics.apply_plan_rejected",
        )
    setattr(cv, "ground_robotics_cv_plan", plan)
    _refresh_generic_mode_workspace(cv, spec.kind)
    return verify_draft_state(
        spec,
        expected,
        _current_ground_robotics_plan(cv),
        error_code="agent.cv.ground_robotics.apply_plan_rejected",
    )


def _clear_ground_robotics_plan(cv: object) -> None:
    clearer = getattr(cv, "clear_ground_robotics_plan", None)
    if callable(clearer):
        clearer()
        _refresh_generic_mode_workspace(
            cv,
            CV_GROUND_ROBOTICS_CREATE_PLAN_DRAFT_ACTION,
        )
        return
    for attr in (
        "ground_robotics_cv_plan",
        "ground_robotics_plan",
        "current_ground_robotics_plan",
        "active_ground_robotics_plan",
    ):
        if hasattr(cv, attr):
            setattr(cv, attr, None)
            _refresh_generic_mode_workspace(
                cv,
                CV_GROUND_ROBOTICS_CREATE_PLAN_DRAFT_ACTION,
            )
            return
