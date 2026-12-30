"""Dispatch and restore CV mode commands through their existing domain providers."""

from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
from ai_agent.adapters.cv_transactions import CVPreviewTransactions
from screen_selector.cv.promotion_draft_identity import with_reviewed_constructor_fields

from PySide6.QtCore import QCoreApplication

from ai_agent.adapters.cv_modes.verification import verify_draft_state

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from typing import Any, Mapping
from ai_agent.adapters.cv_payloads import _failed, _mapping, canonical_json
from ai_agent.adapters.cv_action_kinds import (
    CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
    CV_GUI_AUTOMATION_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
    CV_GENERIC_MODE_DRAFT_MUTATION_ACTIONS,
    CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS,
    CV_INDUSTRIAL_CREATE_PRESET_PLAN_DRAFT_ACTION,
    CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION,
    CV_INDUSTRIAL_DRAFT_MUTATION_ACTIONS,
    CV_INDUSTRIAL_PLAN_MUTATION_ACTIONS,
    CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION,
    CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
    CV_UAV_CREATE_PRESET_PLAN_DRAFT_ACTION,
    CV_UAV_CREATE_REVIEW_DRAFT_ACTION,
    CV_UAV_DRAFT_MUTATION_ACTIONS,
    CV_UAV_PLAN_MUTATION_ACTIONS,
    CV_UAV_PREPARE_EXPORT_DRAFT_ACTION,
    CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
)
from ai_agent.adapters.cv_modes.context import (
    _is_cv_mode_action,
    _mode_command_payload,
    _mode_from_action_kind,
)
from ai_agent.adapters.cv_modes.generic import (
    _apply_generic_mode_aux_draft,
    _current_generic_mode_aux_draft,
    _set_generic_mode_aux_draft,
    _write_gui_promotion_draft,
)
from ai_agent.adapters.cv_modes.ground_robotics import (
    _apply_ground_robotics_plan_draft,
    _clear_ground_robotics_plan,
    _current_ground_robotics_plan,
    _set_ground_robotics_plan,
)
from ai_agent.adapters.cv_modes.industrial import (
    _apply_industrial_aux_draft,
    _apply_industrial_plan_draft,
    _attach_industrial_preset_plan_dry_run,
    _clear_industrial_plan,
    _current_industrial_aux_draft,
    _current_industrial_plan,
    _set_industrial_aux_draft,
    _set_industrial_plan,
)
from ai_agent.adapters.cv_modes.results import (
    _mode_outcome_to_action_result,
)
from ai_agent.adapters.cv_modes.uav import (
    _apply_uav_aux_draft,
    _apply_uav_plan_draft,
    _attach_uav_preset_plan_dry_run,
    _clear_uav_plan,
    _current_uav_aux_draft,
    _current_uav_plan,
    _set_uav_aux_draft,
    _set_uav_plan,
)
from ai_agent.adapters.cv_state import (
    _cv_program_runtime_summary,
    build_cv_state_snapshot,
)

import logging

logger = logging.getLogger(__name__)


class CVModeActions:
    """Mode commands share one panel owner; no cached CV domain state."""

    key = "cv"
    competence = "cv"

    def __init__(self, cv_controller: object, *, provider_registry=None, previews=None):
        self.cv = cv_controller
        self.provider_registry = provider_registry
        self.previews = previews if previews is not None else CVPreviewTransactions()

    def revert(self, revert_token: Mapping[str, Any]) -> ActionResult:
        kind = str(revert_token.get("kind") or "cv.revert")
        if kind in CV_INDUSTRIAL_PLAN_MUTATION_ACTIONS:
            return self._revert_industrial_plan_action(revert_token, kind=kind)
        if kind in {
            CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION,
            CV_INDUSTRIAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
            CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION,
        }:
            return self._revert_industrial_aux_draft_action(revert_token, kind=kind)
        if kind in CV_GENERIC_MODE_DRAFT_MUTATION_ACTIONS:
            return self._revert_generic_mode_aux_draft_action(revert_token, kind=kind)
        if kind in CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS:
            return self._revert_ground_robotics_plan_action(revert_token, kind=kind)
        if kind in CV_UAV_PLAN_MUTATION_ACTIONS:
            return self._revert_uav_plan_action(revert_token, kind=kind)
        if kind in {
            CV_UAV_CREATE_REVIEW_DRAFT_ACTION,
            CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
            CV_UAV_PREPARE_EXPORT_DRAFT_ACTION,
        }:
            return self._revert_uav_aux_draft_action(revert_token, kind=kind)
        if _is_cv_mode_action(kind):
            return ActionResult.unsupported_action(
                kind=kind,
                competence=self.competence,
                adapter_key=self.key,
            )
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def dispatch(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        mode = _mode_from_action_kind(spec.kind)
        from .projection import domain_action_available
        if not domain_action_available(self.cv, spec.kind):
            return ActionResult.blocked(
                kind=spec.kind, competence=spec.competence,
                code="agent.cv.domain_action_unavailable",
                message=QCoreApplication.translate(
                    "CVAgentAdapter", "Новая задача недоступна в текущем режиме программы."
                ),
            )
        if not mode:
            logger.error("agent.cv.mode_context_missing kind=%s", spec.kind)
            return _failed(
                spec,
                "agent.cv.mode_context_missing",
                "CV mode-specific action kind does not declare a mode.",
                {"kind": spec.kind},
            )
        registry = self.provider_registry
        if registry is None:
            try:
                from screen_selector.cv.agent_provider_registry import (
                    get_cv_mode_agent_provider_registry,
                )

                registry = get_cv_mode_agent_provider_registry()
            except Exception as exc:
                logger.exception("agent.cv.mode_provider_registry_failed")
                return _failed(
                    spec,
                    "agent.cv.mode_provider_missing",
                    f"CV mode provider registry is unavailable: {exc}",
                    {"cv_mode": mode},
                )
        require = getattr(registry, "require", None)
        if not callable(require):
            logger.error("agent.cv.mode_provider_registry_invalid")
            return _failed(
                spec,
                "agent.cv.mode_provider_missing",
                "CV mode provider registry does not implement require().",
                {"cv_mode": mode},
            )
        try:
            provider = require(mode)
        except Exception as exc:
            logger.exception("agent.cv.mode_provider_missing mode=%s", mode)
            return _failed(
                spec,
                "agent.cv.mode_provider_missing",
                str(exc),
                {"cv_mode": mode},
            )
        handler = getattr(
            provider,
            "preview" if status is ActionStatus.PREVIEW else "apply",
            None,
        )
        if not callable(handler):
            logger.error(
                "agent.cv.mode_provider_contract_invalid mode=%s kind=%s",
                mode,
                spec.kind,
            )
            return _failed(
                spec,
                "agent.cv.mode_contract_invalid",
                "CV mode provider does not implement the agent command contract.",
                {"cv_mode": mode, "kind": spec.kind},
            )
        program_runtime_summary: dict[str, Any] = {}
        if mode in {"industrial", "uav", "ground_robotics"}:
            try:
                program_runtime_summary = _cv_program_runtime_summary(
                    build_cv_state_snapshot(self.cv)
                )
            except Exception as exc:
                logger.exception(
                    "agent.cv.program_runtime_snapshot_failed kind=%s",
                    spec.kind,
                )
                return _failed(
                    spec,
                    "agent.cv.program_runtime_snapshot_failed",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось собрать runtime готовности программы для CV mode "
                        "action: {exc}",
                    ).format(exc=exc),
                    {"cv_mode": mode, "kind": spec.kind},
                )
        try:
            from screen_selector.cv.agent_contracts import (
                CVModeAgentCommand,
            )

            command_payload = _mode_command_payload(
                self.cv,
                request,
                cv_mode=mode,
            )
            sequence_context = _mapping(
                _mapping(command_payload.get("workspace_context")).get("sequence")
            )
            command = CVModeAgentCommand(
                kind=spec.kind, payload=command_payload,
                expected_context_revision=str(request.input_payload.get(
                    "expected_context_revision") or ""),
            )
            approval_revision = ""
            owner_state = None
            if spec.permission_required:
                if status is ActionStatus.APPLIED:
                    # Readiness and stale-input failures remain informative even
                    # before approval. This provider call cannot write state.
                    checked = provider.preview(command)
                    if str(getattr(checked, "status", "")) != "preview":
                        return _mode_outcome_to_action_result(
                            spec, ActionStatus.PREVIEW, checked, adapter_key=self.key,
                            cv_mode=mode, program_runtime_summary=program_runtime_summary,
                            sequence_context=sequence_context)
                    frozen, error, _ = self.previews.resolve(
                        request, spec, status, lambda: (None, None), owner=self.cv)
                    if error is not None:
                        return error
                    approval_revision = frozen["context_revision"]
                    owner_state = frozen.get("owner_state")
                else:
                    approval_revision = str(provider.command_snapshot(command)["context_revision"])
                    if spec.kind == CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
                        from screen_selector.cv.panel.general_image_workspace import general_image_cv_promotion_draft_state
                        owner_state = general_image_cv_promotion_draft_state(self.cv)
                    elif spec.kind == CV_GUI_AUTOMATION_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
                        from screen_selector.cv.panel.gui_automation_workspace import gui_automation_cv_promotion_draft_state
                        owner_state = gui_automation_cv_promotion_draft_state(self.cv)
                command = replace(command, expected_context_revision=(
                    command.expected_context_revision or approval_revision))
            outcome = handler(command)
        except Exception as exc:
            logger.exception("agent.cv.mode_action_failed kind=%s", spec.kind)
            return _failed(
                spec,
                "agent.cv.mode_contract_invalid",
                f"CV mode provider failed: {exc}",
                {"cv_mode": mode, "kind": spec.kind},
            )
        if spec.kind == CV_INDUSTRIAL_CREATE_PRESET_PLAN_DRAFT_ACTION:
            outcome = _attach_industrial_preset_plan_dry_run(self.cv, outcome)
        if spec.kind == CV_UAV_CREATE_PRESET_PLAN_DRAFT_ACTION:
            outcome = _attach_uav_preset_plan_dry_run(self.cv, outcome)
        if (status is ActionStatus.APPLIED and spec.permission_required
                and str(getattr(outcome, "status", "")) == "applied"):
            approved = frozen["preview_payload"]
            proposed = dict(getattr(outcome, "payload", {}) or {})
            for key in ("draft_plan", "review_draft", "promotion_patch", "export_draft"):
                if key not in approved:
                    continue
                candidate = proposed.get(key)
                try:
                    if key == "promotion_patch":
                        candidate = with_reviewed_constructor_fields(candidate, approved[key])
                    changed = canonical_json(approved[key]) != canonical_json(candidate)
                except (TypeError, ValueError):
                    changed = True
                if changed:
                    return ActionResult.blocked(
                        kind=spec.kind, competence=spec.competence,
                        code="agent.cv.mode_proposal_changed",
                        message=QCoreApplication.translate(
                            "CVAgentAdapter", "Черновик CV изменился после предпросмотра. Подготовьте действие заново."))
                # The provider has revalidated source/review and revision. Store
                # exactly the reviewed authoring record, including its identity.
                proposed[key] = deepcopy(approved[key])
            outcome = replace(outcome, payload=proposed)
        previous_plan = None
        previous_aux_draft = None
        if spec.kind in CV_INDUSTRIAL_PLAN_MUTATION_ACTIONS:
            previous_plan = _current_industrial_plan(self.cv)
            outcome_status = str(getattr(outcome, "status", "") or "").strip().lower()
            if status is ActionStatus.APPLIED and outcome_status == "applied":
                apply_error = _apply_industrial_plan_draft(
                    self.cv,
                    spec,
                    outcome,
                    previous_plan=previous_plan,
                    adapter_key=self.key,
                )
                if apply_error is not None:
                    return apply_error
        elif spec.kind in CV_UAV_PLAN_MUTATION_ACTIONS:
            previous_plan = _current_uav_plan(self.cv)
            outcome_status = str(getattr(outcome, "status", "") or "").strip().lower()
            if status is ActionStatus.APPLIED and outcome_status == "applied":
                apply_error = _apply_uav_plan_draft(
                    self.cv,
                    spec,
                    outcome,
                    adapter_key=self.key,
                )
                if apply_error is not None:
                    return apply_error
        elif spec.kind in CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS:
            previous_plan = _current_ground_robotics_plan(self.cv)
            outcome_status = str(getattr(outcome, "status", "") or "").strip().lower()
            if status is ActionStatus.APPLIED and outcome_status == "applied":
                apply_error = _apply_ground_robotics_plan_draft(
                    self.cv,
                    spec,
                    outcome,
                    adapter_key=self.key,
                )
                if apply_error is not None:
                    return apply_error
        elif spec.kind in CV_INDUSTRIAL_DRAFT_MUTATION_ACTIONS:
            previous_aux_draft = _current_industrial_aux_draft(self.cv, spec.kind)
            outcome_status = str(getattr(outcome, "status", "") or "").strip().lower()
            if status is ActionStatus.APPLIED and outcome_status == "applied":
                apply_error = _apply_industrial_aux_draft(
                    self.cv,
                    spec,
                    outcome,
                    adapter_key=self.key,
                )
                if apply_error is not None:
                    return apply_error
        elif spec.kind in CV_GENERIC_MODE_DRAFT_MUTATION_ACTIONS:
            previous_aux_draft = _current_generic_mode_aux_draft(self.cv, spec.kind)
            outcome_status = str(getattr(outcome, "status", "") or "").strip().lower()
            if status is ActionStatus.APPLIED and outcome_status == "applied":
                apply_error = _apply_generic_mode_aux_draft(
                    self.cv,
                    spec,
                    outcome,
                    adapter_key=self.key,
                    owner_expected_state=owner_state,
                    approval_revision=approval_revision,
                )
                if apply_error is not None:
                    return apply_error
        elif spec.kind in CV_UAV_DRAFT_MUTATION_ACTIONS:
            previous_aux_draft = _current_uav_aux_draft(self.cv, spec.kind)
            outcome_status = str(getattr(outcome, "status", "") or "").strip().lower()
            if status is ActionStatus.APPLIED and outcome_status == "applied":
                apply_error = _apply_uav_aux_draft(
                    self.cv,
                    spec,
                    outcome,
                    adapter_key=self.key,
                )
                if apply_error is not None:
                    return apply_error
        result = _mode_outcome_to_action_result(
            spec,
            status,
            outcome,
            adapter_key=self.key,
            cv_mode=mode,
            previous_plan=previous_plan,
            previous_aux_draft=previous_aux_draft,
            program_runtime_summary=program_runtime_summary,
            sequence_context=sequence_context,
        )
        if spec.permission_required and result.status is ActionStatus.PREVIEW:
            frozen, error, token = self.previews.resolve(
                request, spec, status, lambda: ({
                    "context_revision": approval_revision,
                    "preview_payload": dict(result.preview_payload),
                    "owner_state": owner_state,
                }, None), owner=self.cv)
            if error is not None:
                return error
            return replace(result, preview_token=token)
        if owner_state is not None and result.status is ActionStatus.APPLIED:
            if spec.kind == CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
                from screen_selector.cv.panel.general_image_workspace import general_image_cv_promotion_draft_state
                applied_state = general_image_cv_promotion_draft_state(self.cv)
            else:
                from screen_selector.cv.panel.gui_automation_workspace import gui_automation_cv_promotion_draft_state
                applied_state = gui_automation_cv_promotion_draft_state(self.cv)
            payload = dict(result.output_payload)
            payload["revert_token"] = {**dict(payload["revert_token"]),
                "previous_owner_state": deepcopy(owner_state),
                "applied_owner_state": applied_state}
            return replace(result, output_payload=payload)
        return result

    def _revert_industrial_plan_action(
        self,
        revert_token: Mapping[str, Any],
        *,
        kind: str,
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert industrial CV plan action",
        )
        previous_payload = revert_token.get("previous_plan")
        if previous_payload is None:
            _clear_industrial_plan(self.cv)
            error = verify_draft_state(spec, None, _current_industrial_plan(self.cv))
            if error is not None:
                return error
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=kind,
                competence=self.competence,
                message="Industrial CV plan draft removed.",
                output_payload={"adapter_key": self.key, "reverted_to_empty": True},
            )
        if not isinstance(previous_payload, Mapping):
            return _failed(
                spec,
                "agent.cv.industrial.invalid_revert_token",
                "Industrial CV plan revert token is invalid.",
                {"revert_token": dict(revert_token or {})},
            )
        try:
            from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan

            previous_plan = IndustrialCvPlan.from_dict(dict(previous_payload))
        except Exception as exc:
            return _failed(
                spec,
                "agent.cv.industrial.invalid_revert_token",
                f"Industrial CV plan revert token contains invalid plan: {exc}",
                {"revert_token": dict(revert_token or {})},
            )
        setter_error = _set_industrial_plan(self.cv, previous_plan, spec)
        if setter_error is not None:
            return setter_error
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=kind,
            competence=self.competence,
            message="Industrial CV plan draft reverted.",
            output_payload={
                "adapter_key": self.key,
                "reverted_plan": previous_plan.to_dict(),
            },
        )

    def _revert_industrial_aux_draft_action(
        self,
        revert_token: Mapping[str, Any],
        *,
        kind: str,
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert industrial CV draft action",
        )
        previous_payload = revert_token.get("previous_draft")
        error = _set_industrial_aux_draft(self.cv, kind, previous_payload, spec)
        if error is not None:
            return error
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=kind,
            competence=self.competence,
            message="Industrial CV draft reverted.",
            output_payload={
                "adapter_key": self.key,
                "reverted_to_empty": previous_payload is None,
                "reverted_draft": previous_payload,
            },
        )

    def _revert_uav_plan_action(
        self,
        revert_token: Mapping[str, Any],
        *,
        kind: str,
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert UAV CV plan action",
        )
        previous_payload = revert_token.get("previous_plan")
        if previous_payload is None:
            _clear_uav_plan(self.cv)
            error = verify_draft_state(spec, None, _current_uav_plan(self.cv))
            if error is not None:
                return error
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=kind,
                competence=self.competence,
                message="UAV CV plan draft removed.",
                output_payload={"adapter_key": self.key, "reverted_to_empty": True},
            )
        if not isinstance(previous_payload, Mapping):
            return _failed(
                spec,
                "agent.cv.uav.invalid_revert_token",
                "UAV CV plan revert token is invalid.",
                {"revert_token": dict(revert_token or {})},
            )
        try:
            from screen_selector.cv.uav.domain.plans import UavCvPlan

            previous_plan = UavCvPlan.from_dict(dict(previous_payload))
        except Exception as exc:
            return _failed(
                spec,
                "agent.cv.uav.invalid_revert_token",
                f"UAV CV plan revert token contains invalid plan: {exc}",
                {"revert_token": dict(revert_token or {})},
            )
        setter_error = _set_uav_plan(self.cv, previous_plan, spec)
        if setter_error is not None:
            return setter_error
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=kind,
            competence=self.competence,
            message="UAV CV plan draft reverted.",
            output_payload={
                "adapter_key": self.key,
                "reverted_plan": previous_plan.to_dict(),
            },
        )

    def _revert_uav_aux_draft_action(
        self,
        revert_token: Mapping[str, Any],
        *,
        kind: str,
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert UAV CV draft action",
        )
        previous_payload = revert_token.get("previous_draft")
        error = _set_uav_aux_draft(self.cv, kind, previous_payload, spec)
        if error is not None:
            return error
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=kind,
            competence=self.competence,
            message="UAV CV draft reverted.",
            output_payload={
                "adapter_key": self.key,
                "reverted_to_empty": previous_payload is None,
                "reverted_draft": previous_payload,
            },
        )

    def _revert_ground_robotics_plan_action(
        self,
        revert_token: Mapping[str, Any],
        *,
        kind: str,
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert ground robotics CV plan action",
        )
        previous_payload = revert_token.get("previous_plan")
        if previous_payload is None:
            _clear_ground_robotics_plan(self.cv)
            error = verify_draft_state(
                spec, None, _current_ground_robotics_plan(self.cv)
            )
            if error is not None:
                return error
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=kind,
                competence=self.competence,
                message="Ground robotics CV plan draft removed.",
                output_payload={"adapter_key": self.key, "reverted_to_empty": True},
            )
        if not isinstance(previous_payload, Mapping):
            return _failed(
                spec,
                "agent.cv.ground_robotics.invalid_revert_token",
                "Ground robotics CV plan revert token is invalid.",
                {"revert_token": dict(revert_token or {})},
            )
        try:
            from screen_selector.cv.ground_robotics.domain.plans import (
                GroundRobotCvPlan,
            )

            previous_plan = GroundRobotCvPlan.from_dict(dict(previous_payload))
        except Exception as exc:
            return _failed(
                spec,
                "agent.cv.ground_robotics.invalid_revert_token",
                f"Ground robotics CV plan revert token contains invalid plan: {exc}",
                {"revert_token": dict(revert_token or {})},
            )
        setter_error = _set_ground_robotics_plan(self.cv, previous_plan, spec)
        if setter_error is not None:
            return setter_error
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=kind,
            competence=self.competence,
            message="Ground robotics CV plan draft reverted.",
            output_payload={
                "adapter_key": self.key,
                "reverted_plan": previous_plan.to_dict(),
            },
        )

    def _revert_generic_mode_aux_draft_action(
        self,
        revert_token: Mapping[str, Any],
        *,
        kind: str,
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert CV mode draft action",
        )
        previous_payload = revert_token.get("previous_draft")
        if kind == CV_GENERAL_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
            from screen_selector.cv.panel.general_image_workspace import restore_general_image_cv_promotion_draft
            try:
                restore_general_image_cv_promotion_draft(self.cv,
                    previous=dict(revert_token.get("previous_owner_state") or {}),
                    expected_current=dict(revert_token.get("applied_owner_state") or {}))
            except (ValueError, TypeError) as exc:
                return ActionResult.blocked(kind=kind, competence=spec.competence,
                    code="agent.cv.general.revert_stale", message=str(exc))
            return ActionResult(status=ActionStatus.APPLIED, kind=kind,
                competence=spec.competence, output_payload={"reverted_draft": previous_payload})
        if kind == CV_GUI_AUTOMATION_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
            previous = revert_token.get("previous_owner_state")
            current = revert_token.get("applied_owner_state")
            if (not isinstance(previous, Mapping) or not isinstance(current, Mapping)
                    or previous.get("binding") != current.get("binding")
                    or previous.get("patch") != previous_payload):
                return ActionResult.blocked(kind=kind, competence=spec.competence,
                    code="agent.cv.gui_automation.revert_stale", message="GUI automation draft token is stale.")
            error = _write_gui_promotion_draft(spec, self.cv, previous_payload,
                outcome=previous.get("outcome"), expected_current=current)
        else:
            error = _set_generic_mode_aux_draft(self.cv, kind, previous_payload, spec)
        if error is not None:
            return error
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=kind,
            competence=self.competence,
            message="CV mode draft reverted.",
            output_payload={
                "adapter_key": self.key,
                "reverted_to_empty": previous_payload is None,
                "reverted_draft": previous_payload,
            },
        )
