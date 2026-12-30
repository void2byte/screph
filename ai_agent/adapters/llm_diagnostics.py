"""Read-only diagnostics for the shared LLM runtime."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from llm.core.access import LLMAccessService, direct_profile_requires_key
from llm.core.profiles import LLMProfileService, profile_to_dict
from llm.settings_schema import ROLE_KEYS
from llm.core.usage import LLMUsageStore

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner
from screph_process.messages import translate

LLM_EXPLAIN_SELECTED_PROFILE_ACTION = "llm.explain_selected_profile"
LLM_EXPLAIN_ROLE_SELECTION_ACTION = "llm.explain_role_selection"
LLM_SUMMARIZE_USAGE_ACTION = "llm.summarize_usage"
LLM_CHECK_AGENT_READINESS_ACTION = "llm.check_agent_readiness"
LLM_OPEN_SETTINGS_ACTION = "llm.open_settings"
LLM_OPEN_ROLE_SELECTOR_ACTION = "llm.open_role_selector"
LLM_OPEN_USAGE_PANEL_ACTION = "llm.open_usage_panel"
LLM_START_ACCESS_CHECK_ACTION = "llm.start_access_check"
LLM_GET_ACCESS_CHECK_ACTION = "llm.get_access_check"
LLM_ASSIGN_ROLE_PROFILE_ACTION = "llm.assign_role_profile"
LLM_ASSIGN_ROLE_MODEL_ACTION = "llm.assign_role_model"

logger = logging.getLogger(__name__)


class LLMDiagnosticsAgentAdapter(PlatformActionPreviewOwner):
    key = "llm_diagnostics"
    competence = "llm_diagnostics"

    def __init__(
        self,
        *,
        settings_manager: Any,
        usage_path: str | Path | None = None,
        profile_service: LLMProfileService | None = None,
        host_main_window: Any | None = None,
        access_service: LLMAccessService | None = None,
    ) -> None:
        self._init_action_previews()
        self.profile_service = profile_service or LLMProfileService(
            settings_manager=settings_manager
        )
        self.usage_store = LLMUsageStore(path=usage_path)
        self.host_main_window = host_main_window
        self.access_service = access_service or LLMAccessService(self.profile_service)
        self._access_jobs: dict[str, dict[str, Any]] = {}
        self._access_jobs_lock = threading.Lock()

    def attach_host_main_window(self, host_main_window: Any | None) -> None:
        self.host_main_window = host_main_window

    def _preview_scope(self, request, spec):
        role = str(request.input_payload.get("role") or "agent").strip().lower()
        selection = self.profile_service.get_role_selection(role)
        profiles = self.profile_service.list_profiles()
        # Only configuration identities participate; API keys never enter scope.
        return {"host": id(self.host_main_window), "service": id(self.profile_service),
                "selection": {"role": role, "profile_id": selection.profile_id, "model_id": selection.model_id},
                "profiles": [{"id": item.id, "model": item.model, "kind": item.kind,
                              "enabled": item.enabled, "api_base": item.api_base} for item in profiles]}

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.PREVIEW)

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.APPLIED)

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        del context
        kind = str(revert_token.get("kind") or "")
        if kind in {LLM_ASSIGN_ROLE_PROFILE_ACTION, LLM_ASSIGN_ROLE_MODEL_ACTION}:
            return self._revert_role_assignment(revert_token, kind=kind)
        return ActionResult.unsupported_action(
            kind=kind or "llm.revert",
            competence=self.competence,
            adapter_key=self.key,
        )

    def _dispatch(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        if spec.kind == LLM_EXPLAIN_SELECTED_PROFILE_ACTION:
            return self._explain_role(request, spec, status=status, include_all=False)
        if spec.kind == LLM_EXPLAIN_ROLE_SELECTION_ACTION:
            return self._explain_role(request, spec, status=status, include_all=True)
        if spec.kind == LLM_CHECK_AGENT_READINESS_ACTION:
            return self._explain_role(request, spec, status=status, include_all=False)
        if spec.kind == LLM_SUMMARIZE_USAGE_ACTION:
            return self._summarize_usage(request, spec, status=status)
        if spec.kind in {
            LLM_OPEN_SETTINGS_ACTION,
            LLM_OPEN_ROLE_SELECTOR_ACTION,
            LLM_OPEN_USAGE_PANEL_ACTION,
        }:
            return self._open_settings(request, spec, status=status)
        if spec.kind == LLM_START_ACCESS_CHECK_ACTION:
            return self._start_access_check(request, spec, status=status)
        if spec.kind == LLM_GET_ACCESS_CHECK_ACTION:
            return self._get_access_check(request, spec, status=status)
        if spec.kind in {LLM_ASSIGN_ROLE_PROFILE_ACTION, LLM_ASSIGN_ROLE_MODEL_ACTION}:
            return self._assign_role(request, spec, status=status)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _explain_role(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
        include_all: bool,
    ) -> ActionResult:
        role = str(request.input_payload.get("role") or "agent").strip().lower()
        if role not in ROLE_KEYS:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.invalid_role",
                message=translate("AgentMessages", "Неизвестная LLM role: {role}").format(role=role),
                details={"allowed_roles": list(ROLE_KEYS)},
            )
        roles = ROLE_KEYS if include_all else (role,)
        rows = [self._role_row(item) for item in roles]
        selected = next(row for row in rows if row["role"] == role)
        payload = {
            "adapter_key": self.key,
            "role": role,
            "ready": bool(selected["ready"]),
            "reason": selected["reason"],
            "selection": selected,
            "roles": rows,
            "network_probe_performed": False,
        }
        message = (
            translate(
                "AgentMessages",
                "LLM role '{role}' готова: profile={profile_id}, model={effective_model}.",
            ).format(
                role=role,
                profile_id=selected['profile_id'],
                effective_model=selected['effective_model'],
            )
            if selected["ready"]
            else translate(
                "AgentMessages",
                "LLM role '{role}' не готова: {reason}",
            ).format(role=role, reason=selected['reason'])
        )
        return _result(status, spec, message, payload)

    def _assign_role(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        role = str(request.input_payload.get("role") or "").strip().lower()
        if role not in ROLE_KEYS:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.invalid_role",
                message=translate("AgentMessages", "Неизвестная LLM role: {role}").format(role=role),
                details={"allowed_roles": list(ROLE_KEYS)},
            )
        current = self.profile_service.get_role_selection(role)
        profile_id = str(request.input_payload.get("profile_id") or "").strip()
        model_id = str(request.input_payload.get("model_id") or "").strip()
        if spec.kind == LLM_ASSIGN_ROLE_MODEL_ACTION:
            profile_id = profile_id or current.profile_id
        if not profile_id:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.profile_required",
                message=translate(
                    "AgentMessages",
                    "Для LLM role '{role}' не указан profile_id.",
                ).format(role=role),
            )
        try:
            profile = self.profile_service.get_profile(profile_id)
        except Exception as exc:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.profile_unavailable",
                message=translate("AgentMessages", "LLM profile недоступен: {exc}").format(exc=exc),
                details={"role": role, "profile_id": profile_id},
            )
        if spec.kind == LLM_ASSIGN_ROLE_PROFILE_ACTION and not model_id:
            model_id = str(profile.model or "").strip()
        if not model_id:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.model_required",
                message=translate(
                    "AgentMessages",
                    "Для LLM role '{role}' не указан model_id.",
                ).format(role=role),
            )
        payload = {
            "adapter_key": self.key,
            "role": role,
            "before": {
                "profile_id": current.profile_id,
                "model_id": current.model_id,
            },
            "after": {"profile_id": profile_id, "model_id": model_id},
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    translate(
                        "AgentMessages",
                        "Назначить LLM role '{role}': profile={profile_id}, "
                        "model={model_id}.",
                    ).format(role=role, profile_id=profile_id, model_id=model_id)
                ),
                preview_payload=payload,
                requires_confirmation=True,
            )
        try:
            self.profile_service.set_role_selection(role, profile_id, model_id)
        except Exception as exc:
            logger.exception("agent.llm.role_assignment_failed role=%s", role)
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.role_assignment_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось назначить LLM role: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        payload["revert_token"] = {
            "kind": spec.kind,
            "role": role,
            "profile_id": current.profile_id,
            "model_id": current.model_id,
        }
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=translate(
                "AgentMessages",
                "LLM role '{role}' назначена: profile={profile_id}, model={model_id}.",
            ).format(role=role, profile_id=profile_id, model_id=model_id),
            output_payload=payload,
        )

    def _revert_role_assignment(
        self,
        revert_token: Mapping[str, Any],
        *,
        kind: str,
    ) -> ActionResult:
        role = str(revert_token.get("role") or "").strip().lower()
        profile_id = str(revert_token.get("profile_id") or "").strip()
        model_id = str(revert_token.get("model_id") or "").strip()
        if role not in ROLE_KEYS:
            return ActionResult.failed(
                kind=kind,
                competence=self.competence,
                code="agent.llm.invalid_revert_token",
                message=translate("AgentMessages", "Revert token содержит неизвестную LLM role."),
            )
        try:
            self.profile_service.set_role_selection(role, profile_id, model_id)
        except Exception as exc:
            logger.exception("agent.llm.role_assignment_revert_failed role=%s", role)
            return ActionResult.failed(
                kind=kind,
                competence=self.competence,
                code="agent.llm.role_assignment_revert_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось откатить LLM role: {exc}",
                ).format(exc=exc),
            )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=kind,
            competence=self.competence,
            message=translate(
                "AgentMessages",
                "Назначение LLM role '{role}' восстановлено.",
            ).format(role=role),
            output_payload={
                "role": role,
                "profile_id": profile_id,
                "model_id": model_id,
                "reverted": True,
            },
        )

    def _start_access_check(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        role = str(request.input_payload.get("role") or "agent").strip().lower()
        if role not in ROLE_KEYS:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.invalid_role",
                message=translate("AgentMessages", "Неизвестная LLM role: {role}").format(role=role),
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=translate(
                    "AgentMessages",
                    "Будет выполнена сетевая проверка LLM role '{role}'.",
                ).format(role=role),
                preview_payload={
                    "adapter_key": self.key,
                    "role": role,
                    "network_request": True,
                    "background": True,
                },
                requires_confirmation=True,
            )
        job_id = f"llm_access_{uuid4().hex}"
        job = {
            "job_id": job_id,
            "role": role,
            "status": "running",
            "started_at": _now_iso(),
            "completed_at": "",
            "result": {},
            "error": "",
        }
        with self._access_jobs_lock:
            self._access_jobs[job_id] = job
        thread = threading.Thread(
            target=self._run_access_check,
            args=(job_id, role),
            name=f"AgentLLMAccess-{role}",
            daemon=True,
        )
        thread.start()
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=translate(
                "AgentMessages",
                "Сетевая проверка LLM запущена: job_id={job_id}",
            ).format(job_id=job_id),
            output_payload={
                "adapter_key": self.key,
                "job_id": job_id,
                "role": role,
                "job_status": "running",
                "network_request": True,
                "background": True,
            },
        )

    def _run_access_check(self, job_id: str, role: str) -> None:
        try:
            access = self.access_service.check_role(role)
            update = {
                "status": "completed",
                "completed_at": _now_iso(),
                "result": asdict(access),
                "error": "",
            }
        except Exception as exc:
            logger.exception("agent.llm.access_check_failed role=%s job_id=%s", role, job_id)
            update = {
                "status": "failed",
                "completed_at": _now_iso(),
                "result": {},
                "error": str(exc),
            }
        with self._access_jobs_lock:
            current = self._access_jobs.get(job_id)
            if current is not None:
                current.update(update)

    def _get_access_check(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        job_id = str(request.input_payload.get("job_id") or "").strip()
        with self._access_jobs_lock:
            job = dict(self._access_jobs.get(job_id) or {})
        if not job:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.access_check_not_found",
                message=translate(
                    "AgentMessages",
                    "LLM access-check job не найдена: {job_id}",
                ).format(job_id=job_id),
            )
        message = f"LLM access check: job_id={job_id}, status={job['status']}"
        return _result(status, spec, message, {"adapter_key": self.key, **job})

    def _open_settings(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        section = {
            LLM_OPEN_SETTINGS_ACTION: "profiles",
            LLM_OPEN_ROLE_SELECTOR_ACTION: "roles",
            LLM_OPEN_USAGE_PANEL_ACTION: "usage",
        }[spec.kind]
        role = str(request.input_payload.get("role") or "agent").strip().lower()
        host = self.host_main_window
        open_settings = getattr(host, "open_llm_settings", None)
        tab = getattr(host, "llm_settings_tab", None)
        focus_section = getattr(tab, "focus_agent_section", None)
        if not callable(open_settings) or not callable(focus_section):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.llm.settings_navigation_unavailable",
                message=translate(
                    "AgentMessages",
                    "Раздел «Подключения к моделям» недоступен в среде выполнения агента.",
                ),
                details={"section": section, "role": role},
            )
        if status is ActionStatus.APPLIED:
            try:
                open_settings()
                if focus_section(section, role=role) is not True:
                    raise RuntimeError(f"Model connections section is unavailable: {section}")
            except Exception as exc:
                logger.exception(
                    "agent.llm.settings_navigation_failed section=%s role=%s",
                    section,
                    role,
                )
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.llm.settings_navigation_failed",
                    message=translate(
                        "AgentMessages",
                        "Не удалось открыть раздел «Подключения к моделям»: {exc}",
                    ).format(exc=exc),
                    details={"section": section, "role": role},
                )
        payload = {
            "adapter_key": self.key,
            "section": section,
            "role": role,
        }
        return _result(
            status,
            spec,
            translate(
                "AgentMessages",
                "Открыть подключения к моделям: section={section}, assignment={role}.",
            ).format(section=section, role=role),
            payload,
        )

    def _role_row(self, role: str) -> dict[str, Any]:
        selection = self.profile_service.get_role_selection(role)
        profiles = {item.id: item for item in self.profile_service.list_profiles()}
        profile = profiles.get(selection.profile_id)
        reason = ""
        if not selection.profile_id:
            reason = "profile is not selected"
        elif profile is None:
            reason = "selected profile does not exist"
        elif not profile.enabled:
            reason = "selected profile is disabled"
        effective_model = str(selection.model_id or getattr(profile, "model", "") or "")
        if not reason and not effective_model:
            reason = "model is not selected"
        has_api_key = bool(
            profile and profile.kind != "chatgpt" and self.profile_service.profile_has_api_key(profile.id)
        )
        if not reason and profile is not None:
            if profile.kind == "chatgpt":
                from llm.core.chatgpt import account_models_for_role, get_chatgpt_service

                account = get_chatgpt_service(self.profile_service.settings_manager).snapshot
                if not account.authenticated:
                    reason = "ChatGPT sign-in is not confirmed"
                elif not any(model.id == effective_model for model in account_models_for_role(account, role)):
                    reason = "selected model is unavailable in the ChatGPT account"
            elif profile.kind == "proxy" and not profile.api_base:
                reason = "proxy URL is not configured"
            elif not has_api_key and (
                profile.kind == "proxy"
                or (profile.kind == "direct" and direct_profile_requires_key(profile, effective_model))
            ):
                reason = "API key is not configured"
        profile_payload = profile_to_dict(profile) if profile is not None else {}
        profile_payload.pop("api_key", None)
        return {
            "role": role,
            "profile_id": selection.profile_id,
            "model_id": selection.model_id,
            "effective_model": effective_model,
            "ready": not reason,
            "reason": reason or "local configuration is complete",
            "has_api_key": has_api_key,
            "profile": profile_payload,
        }

    def _summarize_usage(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        role = str(request.input_payload.get("role") or "").strip().lower()
        feature = str(request.input_payload.get("feature") or role).strip()
        profile_id = str(request.input_payload.get("profile_id") or "").strip()
        if role:
            if role not in ROLE_KEYS:
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.llm.invalid_role",
                    message=translate(
                        "AgentMessages",
                        "Неизвестная LLM role: {role}",
                    ).format(role=role),
                )
            profile_id = profile_id or self.profile_service.get_role_profile_id(role)
        summary = asdict(
            self.usage_store.summarize(profile_id=profile_id, feature=feature)
        )
        payload = {
            "adapter_key": self.key,
            "filters": {"role": role, "profile_id": profile_id, "feature": feature},
            "summary": summary,
        }
        message = (
            "LLM usage: "
            f"events={summary['event_count']} | tokens={summary['total_tokens']} | "
            f"errors={summary['error_count']} | cost_usd={summary['cost_usd']:.6f}"
        )
        return _result(status, spec, message, payload)


def _result(
    status: ActionStatus,
    spec: ActionSpec,
    message: str,
    payload: Mapping[str, Any],
) -> ActionResult:
    return ActionResult(
        status=status,
        kind=spec.kind,
        competence=spec.competence,
        message=message,
        preview_payload=dict(payload) if status is ActionStatus.PREVIEW else {},
        output_payload=dict(payload) if status is ActionStatus.APPLIED else {},
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
