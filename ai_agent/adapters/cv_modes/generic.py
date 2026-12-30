"""Shared general, GUI automation and robotics auxiliary draft owner access."""

from __future__ import annotations

from ai_agent.adapters.cv_modes.verification import draft_state, verify_draft_state

from ai_agent.contracts import ActionResult, ActionSpec
from typing import Mapping
from ai_agent.adapters.cv_payloads import _failed
from ai_agent.adapters.cv_action_kinds import (
    CV_GENERAL_CREATE_REVIEW_DRAFT_ACTION,
    CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
    CV_GROUND_ROBOTICS_CREATE_REVIEW_DRAFT_ACTION,
    CV_GROUND_ROBOTICS_PREPARE_EXPORT_DRAFT_ACTION,
    CV_GROUND_ROBOTICS_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
    CV_GUI_AUTOMATION_CREATE_REVIEW_DRAFT_ACTION,
    CV_GUI_AUTOMATION_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
)

import logging

logger = logging.getLogger(__name__)


def _current_generic_mode_aux_draft(cv: object, kind: str) -> object | None:
    if kind == CV_GUI_AUTOMATION_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return getattr(cv, "gui_automation_cv_markup_promotion_patch", None)
    for attr in _generic_mode_aux_draft_attrs(kind):
        value = getattr(cv, attr, None)
        if value is not None:
            return value
    for getter_name in _generic_mode_aux_draft_getters(kind):
        getter = getattr(cv, getter_name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception(
                "agent.cv.generic_mode_aux_draft_getter_failed getter=%s",
                getter_name,
            )
            continue
        if value is not None:
            return value
    return None


def _apply_generic_mode_aux_draft(
    cv: object,
    spec: ActionSpec,
    outcome: object,
    *,
    adapter_key: str,
    owner_expected_state: Mapping | None = None,
    approval_revision: str = "",
) -> ActionResult | None:
    payload = dict(getattr(outcome, "payload", {}) or {})
    draft_key = _generic_mode_aux_draft_payload_key(spec.kind)
    draft_payload = payload.get(draft_key)
    if not isinstance(draft_payload, Mapping):
        return _failed(
            spec,
            "agent.cv.mode_draft_invalid",
            f"CV mode draft action did not return {draft_key}.",
            {"adapter_key": adapter_key},
        )
    if spec.kind == CV_GUI_AUTOMATION_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return _write_gui_promotion_draft(spec, cv, dict(draft_payload),
            outcome={"status": outcome.status, "payload": payload, "diagnostics": list(outcome.diagnostics)},
            expected_current=owner_expected_state, approval_revision=approval_revision)
    if spec.kind == CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        from screen_selector.cv.panel.general_image_workspace import set_general_image_cv_agent_promotion_draft
        try:
            set_general_image_cv_agent_promotion_draft(
                cv, dict(draft_payload),
                expected_context_revision=str(payload.get("context_revision") or ""),
                expected_current=dict(owner_expected_state or {}))
        except (ValueError, TypeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.cv.general.owner_draft_rejected", message=str(exc))
        return verify_draft_state(spec, draft_state(draft_payload), _current_generic_mode_aux_draft(cv, spec.kind))
    return _set_generic_mode_aux_draft(cv, spec.kind, dict(draft_payload), spec)


def _write_gui_promotion_draft(
    spec: ActionSpec, cv: object, patch: Mapping | None, *, outcome: Mapping | None,
    expected_current: Mapping | None, approval_revision: str | None = None,
) -> ActionResult | None:
    from screen_selector.cv.panel.gui_automation_workspace import (
        PromotionDraftWriteError, set_gui_automation_cv_promotion_draft,
    )
    try:
        set_gui_automation_cv_promotion_draft(
            cv, patch=patch, outcome=outcome, expected_current=expected_current or {},
            expected_context_revision=approval_revision,
        )
    except (ValueError, TypeError) as exc:
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
            code="agent.cv.gui_automation.owner_draft_rejected", message=str(exc))
    except PromotionDraftWriteError as exc:
        return _failed(spec, "agent.cv.mode_draft_postcondition_failed", str(exc),
                       {"verification": {"reason": "owner_state_mismatch"}})
    except Exception as exc:
        logger.exception("GUI automation promotion draft write failed")
        return _failed(spec, "agent.cv.mode_apply_draft_failed", str(exc), {})
    return None


def _set_generic_mode_aux_draft(
    cv: object,
    kind: str,
    draft: object | None,
    spec: ActionSpec,
) -> ActionResult | None:
    expected = draft_state(draft)
    for setter_name in _generic_mode_aux_draft_setters(kind):
        setter = getattr(cv, setter_name, None)
        if not callable(setter):
            continue
        try:
            setter(draft)
        except Exception as exc:
            logger.exception(
                "agent.cv.generic_mode_aux_draft_setter_failed setter=%s",
                setter_name,
            )
            return _failed(
                spec,
                "agent.cv.mode_apply_draft_failed",
                f"CV mode draft setter failed: {exc}",
                {"setter": setter_name},
            )
        _refresh_generic_mode_workspace(cv, kind)
        return verify_draft_state(
            spec, expected, _current_generic_mode_aux_draft(cv, kind)
        )
    setattr(cv, _generic_mode_aux_draft_attrs(kind)[0], draft)
    _refresh_generic_mode_workspace(cv, kind)
    return verify_draft_state(spec, expected, _current_generic_mode_aux_draft(cv, kind))


def _generic_mode_aux_draft_payload_key(kind: str) -> str:
    if kind in {
        CV_GENERAL_CREATE_REVIEW_DRAFT_ACTION,
        CV_GUI_AUTOMATION_CREATE_REVIEW_DRAFT_ACTION,
        CV_GROUND_ROBOTICS_CREATE_REVIEW_DRAFT_ACTION,
    }:
        return "review_draft"
    if kind in {
        CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
        CV_GUI_AUTOMATION_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
        CV_GROUND_ROBOTICS_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
    }:
        return "promotion_patch"
    if kind == CV_GROUND_ROBOTICS_PREPARE_EXPORT_DRAFT_ACTION:
        return "export_draft"
    return "draft"


def _generic_mode_aux_draft_attrs(kind: str) -> tuple[str, ...]:
    if kind == CV_GENERAL_CREATE_REVIEW_DRAFT_ACTION:
        return ("general_image_cv_review_draft",)
    if kind == CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return ("general_image_cv_markup_promotion_patch",)
    if kind == CV_GUI_AUTOMATION_CREATE_REVIEW_DRAFT_ACTION:
        return ("gui_automation_cv_review_draft", "gui_automation_review_draft")
    if kind == CV_GROUND_ROBOTICS_CREATE_REVIEW_DRAFT_ACTION:
        return ("ground_robotics_cv_review_draft", "ground_robotics_review_draft")
    if kind == CV_GROUND_ROBOTICS_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "ground_robotics_cv_markup_promotion_patch",
            "ground_robotics_markup_promotion_patch",
        )
    if kind == CV_GROUND_ROBOTICS_PREPARE_EXPORT_DRAFT_ACTION:
        return ("ground_robotics_cv_export_draft", "ground_robotics_export_draft")
    return ("cv_mode_draft",)


def _generic_mode_aux_draft_getters(kind: str) -> tuple[str, ...]:
    if kind == CV_GENERAL_CREATE_REVIEW_DRAFT_ACTION:
        return ("get_general_image_review_draft",)
    if kind == CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "get_general_image_markup_promotion_draft",
        )
    if kind == CV_GUI_AUTOMATION_CREATE_REVIEW_DRAFT_ACTION:
        return (
            "get_gui_automation_review_draft",
            "get_current_gui_automation_review_draft",
        )
    if kind == CV_GROUND_ROBOTICS_CREATE_REVIEW_DRAFT_ACTION:
        return (
            "get_ground_robotics_review_draft",
            "get_current_ground_robotics_review_draft",
        )
    if kind == CV_GROUND_ROBOTICS_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "get_ground_robotics_markup_promotion_patch",
            "get_current_ground_robotics_markup_promotion_patch",
        )
    if kind == CV_GROUND_ROBOTICS_PREPARE_EXPORT_DRAFT_ACTION:
        return (
            "get_ground_robotics_export_draft",
            "get_current_ground_robotics_export_draft",
        )
    return ()


def _generic_mode_aux_draft_setters(kind: str) -> tuple[str, ...]:
    if kind == CV_GENERAL_CREATE_REVIEW_DRAFT_ACTION:
        return ("set_general_image_review_draft",)
    if kind == CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "set_general_image_markup_promotion_draft",
        )
    if kind == CV_GUI_AUTOMATION_CREATE_REVIEW_DRAFT_ACTION:
        return (
            "set_gui_automation_review_draft",
            "apply_gui_automation_review_draft",
        )
    if kind == CV_GROUND_ROBOTICS_CREATE_REVIEW_DRAFT_ACTION:
        return (
            "set_ground_robotics_review_draft",
            "apply_ground_robotics_review_draft",
        )
    if kind == CV_GROUND_ROBOTICS_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        return (
            "set_ground_robotics_markup_promotion_patch",
            "apply_ground_robotics_markup_promotion_patch",
        )
    if kind == CV_GROUND_ROBOTICS_PREPARE_EXPORT_DRAFT_ACTION:
        return ("set_ground_robotics_export_draft",)
    return ()


def _refresh_generic_mode_workspace(cv: object, kind: str) -> None:
    try:
        if kind.startswith("cv.general."):
            from screen_selector.cv.panel.general_image_workspace import (
                refresh_general_image_cv_workspace,
            )

            refresh_general_image_cv_workspace(cv)
            return
        if kind.startswith("cv.gui_automation."):
            from screen_selector.cv.panel.gui_automation_workspace import (
                refresh_gui_automation_cv_workspace,
            )

            refresh_gui_automation_cv_workspace(cv)
            return
        if kind.startswith("cv.ground_robotics."):
            from screen_selector.cv.panel.ground_robotics_workspace import (
                refresh_ground_robotics_cv_workspace,
            )

            refresh_ground_robotics_cv_workspace(cv)
            return
    except Exception:
        logger.exception(
            "agent.cv.generic_mode_workspace_refresh_failed kind=%s",
            kind,
        )
