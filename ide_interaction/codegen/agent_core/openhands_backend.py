from __future__ import annotations

import logging
import re
import time
import traceback
import uuid
from contextlib import ExitStack
from dataclasses import replace
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator

from llm.core.adapters.codegen import build_codegen_secret_reader, get_codegen_status
from llm.core.catalog import LLMModelCatalogService
from llm.core.adapters.openhands import build_openhands_llm
from runtime.agent_hosts.openhands.conversation import scoped_local_conversation_class
from runtime.agent_hosts.openhands.events import stream_chunk_text
from runtime.agent_hosts.openhands.governed_llm import require_governed_openhands_agent
from llm.core.profiles import LLMProfileService, profile_secret_key
from llm.core.usage import LLMUsageEvent, LLMUsageStore
from runtime.agent_skills import SkillLibrary
from runtime.agent_skills.tools import SKILL_GUIDANCE

from .contracts import (
    CodegenChatRequest,
    CodegenChatResult,
)
from .workspace_context import CodegenWorkspaceContext
from .openhands_probe import load_openhands_runtime_primitives
from .openhands_project_context import (
    build_openhands_agent_context,
    register_openhands_full_mode_subagents,
)
from .runtime_paths import (
    apply_openhands_runtime_environment,
    build_openhands_runtime_paths,
)
from .openhands_security import (
    OpenHandsConfirmationState,
    configure_openhands_native_security,
    ensure_openhands_confirmation_request,
    pending_openhands_actions,
    reject_openhands_pending_actions,
)
from .openhands_workspace_runtime import (
    OpenHandsWorkspaceConfiguration,
    create_remote_shared_workspace,
    load_openhands_workspace_configuration,
    verify_remote_shared_workspace,
)
from .workspace_recovery import WorkspaceChangeJournal, WorkspaceJournalError
from screph_process.messages import translate


logger = logging.getLogger(__name__)




class OpenHandsCodegenChatBackend(CodegenWorkspaceContext):
    backend_name = "openhands"

    def __init__(
        self,
        *,
        project_json: Path | None,
        output_dir: Path | None,
        settings_manager: Any,
    ) -> None:
        if settings_manager is None:
            raise ValueError(
                "OpenHandsCodegenChatBackend requires an injected settings_manager"
            )
        super().__init__(
            project_json=project_json,
            output_dir=output_dir,
            settings_manager=settings_manager,
        )
        self._usage_store = LLMUsageStore()

    @staticmethod
    def _read_secret(key: str, default: str = "") -> str:
        from llm.core.profiles import read_profile_secret

        return read_profile_secret(key, default)

    @classmethod
    def _cancel_result(
        cls,
        status: dict[str, Any],
        *,
        journal: WorkspaceChangeJournal | None = None,
        policy_violations: list[dict[str, str]] | None = None,
        handoff_delivery_id: str = "",
        request: CodegenChatRequest | None = None,
    ) -> dict[str, Any]:
        recovery_payload: dict[str, Any] = {}
        workspace_changes: list[dict[str, Any]] = []
        details = "Отменено пользователем"
        if journal is not None and journal.changes():
            rollback = journal.rollback()
            recovery_payload = rollback.as_payload()
            workspace_changes = journal.rollback_payload(rollback)
            details += ". " + rollback.summary()
        recovery_payload["policy_violations"] = list(
            policy_violations or []
        )
        return CodegenChatResult(
            success=False,
            details=details,
            details_full="",
            profile_id=str(status.get("profile_id") or ""),
            profile_label=str(status.get("profile_label") or status.get("provider") or ""),
            provider=str(status.get("provider") or ""),
            model=str(status.get("model") or ""),
            model_canonical_name=str(status.get("model_canonical_name") or ""),
            runtime_backend=cls.backend_name,
            request_id=(journal.request_id if journal is not None else ""),
            handoff_delivery_id=str(handoff_delivery_id or ""),
            workspace_changes=workspace_changes,
            recovery=recovery_payload,
            conversation_id=(str(request.conversation_id or "") if request else ""),
            pending_action_requests=(
                cls._pending_action_requests(request) if request else []
            ),
        ).as_payload()


    def _load_runtime_primitives(self) -> dict[str, Any]:
        return load_openhands_runtime_primitives()

    def _load_codegen_status(self) -> dict[str, Any]:
        read_codegen_secret = build_codegen_secret_reader(self._read_secret)
        return get_codegen_status(
            read_codegen_secret,
            settings_manager=self.settings_manager,
            preferred_backend="openhands",
        )

    def _build_runtime_paths(self, request: CodegenChatRequest):
        return build_openhands_runtime_paths(
            workspace_root=self._resolve_workspace_root(request),
            runtime_tag="backend",
        )

    def _openhands_workspace_configuration(
        self,
    ) -> OpenHandsWorkspaceConfiguration:
        return load_openhands_workspace_configuration(
            settings_manager=self.settings_manager
        )




    def _runtime_environment(self, runtime_paths):
        return apply_openhands_runtime_environment(runtime_paths)








    @staticmethod
    def _load_screph_context_tool_name() -> str:
        from .openhands_screph_tools import ScrephContextTool

        return ScrephContextTool.name

    @staticmethod
    def _load_screph_native_tool_names() -> dict[str, str]:
        from .openhands_action_request_tool import ScrephActionRequestTool
        from .openhands_screph_native_tools import (
            ScrephCommandTool,
            ScrephFileTool,
            ScrephSearchTool,
            ScrephWorkspaceTool,
        )

        return {
            "workspace": ScrephWorkspaceTool.name,
            "search": ScrephSearchTool.name,
            "file": ScrephFileTool.name,
            "command": ScrephCommandTool.name,
            "action_request": ScrephActionRequestTool.name,
        }










    def _build_tools(
        self,
        *,
        primitives: dict[str, Any],
        request: CodegenChatRequest,
        runtime_paths,
    ) -> list[Any]:
        request = self._with_validated_project_handoff(request)
        tool_items: list[Any] = []
        native_tool_names = self._load_screph_native_tool_names()
        handoff_write_policy = self._handoff_write_policy(request)
        tool_policy = self._validated_tool_policy(request)
        tool_keys = ["workspace", "search"]
        if tool_policy in {"edit", "full"}:
            tool_keys.append("file")
        if tool_policy == "full":
            tool_keys.append("command")
        for key in tool_keys:
            params: dict[str, Any] = {}
            if key == "command" and request.project_handoff:
                params["handoff_commands"] = True
            if key == "file" and handoff_write_policy is not None:
                params["write_policy"] = handoff_write_policy
            if key == "file":
                if request.action_request_store_path:
                    params["owner_reserved_roots"] = [str(request.action_request_store_path)]
                dirty_buffer_guards = self._dirty_buffer_write_guards(
                    request,
                    runtime_paths,
                )
                if dirty_buffer_guards:
                    params["dirty_buffer_guards"] = dirty_buffer_guards
            tool_items.append(
                primitives["Tool"](
                    name=native_tool_names[key],
                    params=params,
                )
            )
        tool_items.append(
            primitives["Tool"](
                name=self._load_screph_context_tool_name(),
                params={
                    "context": self._build_screph_context_payload(
                        request,
                        runtime_paths,
                    )
                },
            )
        )
        if (
            request.action_request_store_path is not None
            and str(request.session_id or "").strip()
            and str(request.conversation_id or "").strip()
        ):
            tool_items.append(
                primitives["Tool"](
                    name=native_tool_names["action_request"],
                    params={
                        "store_path": str(request.action_request_store_path),
                        "session_id": str(request.session_id),
                        "conversation_id": str(request.conversation_id),
                    },
                )
            )
        tool_items.append(
            primitives["Tool"](name=primitives["TaskTrackerTool"].name)
        )
        if self._openhands_workspace_configuration().mode == "local":
            from runtime.agent_skills.openhands_tools import SkillTool
            tool_items.append(primitives["Tool"](name=SkillTool.name))
        if (
            tool_policy == "full"
            and self._openhands_workspace_configuration().mode == "local"
            and not request.project_handoff
        ):
            tool_items.append(
                primitives["Tool"](name=primitives["TaskToolSet"].name)
            )
        return tool_items

    def _resolve_model_canonical_name(self, status: dict[str, Any]) -> str:
        canonical = str(status.get("model_canonical_name") or "").strip()
        if canonical:
            return canonical

        profile_id = str(status.get("profile_id") or "").strip()
        model_id = str(status.get("model") or status.get("model_id") or "").strip()
        if not profile_id or not model_id:
            return ""

        profile_service = LLMProfileService(
            settings_manager=self.settings_manager,
            read_secret=self._read_secret,
        )
        catalog_service = LLMModelCatalogService(profile_service)
        try:
            profile = profile_service.get_profile(profile_id)
        except Exception:
            return ""

        try:
            for item in catalog_service.list_models(profile):
                if str(item.id or "").strip() != model_id:
                    continue
                metadata = item.metadata if isinstance(item.metadata, dict) else {}
                return str(
                    metadata.get("model_canonical_name")
                    or metadata.get("canonical_model")
                    or metadata.get("canonical_model_name")
                    or ""
                ).strip()
        except Exception:
            return ""
        return ""

    def _build_llm(self, primitives: dict[str, Any], status: dict[str, Any]):
        profile_id = str(status.get("profile_id") or status.get("provider") or "").strip()
        api_key = self._read_secret(profile_secret_key(profile_id), "").strip() if profile_id else ""
        return build_openhands_llm(
            primitives["LLM"], status, api_key=api_key, usage_id="screph-codegen",
            canonical_name=self._resolve_model_canonical_name(status),
        )

    def _create_agent(
        self,
        *,
        primitives: dict[str, Any],
        llm: Any,
        request: CodegenChatRequest,
        runtime_paths,
    ):
        workspace_configuration = self._openhands_workspace_configuration()
        agent_context, _diagnostics = build_openhands_agent_context(
            primitives=primitives,
            workspace_root=Path(runtime_paths.workspace_root),
            system_prompt=request.system_prompt,
            remote_working_dir=(
                workspace_configuration.remote_working_dir
                if workspace_configuration.mode == "remote_shared"
                else None
            ),
        )
        return primitives["Agent"](
            llm=llm,
            tools=self._build_tools(
                primitives=primitives,
                request=request,
                runtime_paths=runtime_paths,
            ),
            system_prompt_kwargs={"cli_mode": True},
            agent_context=agent_context,
        )

    def _create_conversation(
        self,
        *,
        primitives: dict[str, Any],
        agent: Any,
        request: CodegenChatRequest,
        runtime_paths: Any,
        callbacks: list[Any],
        token_callbacks: list[Any],
    ):
        conversation_id = self._native_conversation_id(request.conversation_id)
        persistence_dir = request.persistence_dir
        if persistence_dir is not None:
            Path(persistence_dir).mkdir(parents=True, exist_ok=True)
        workspace_configuration = self._openhands_workspace_configuration()
        if (
            self._validated_tool_policy(request) == "full"
            and workspace_configuration.mode == "local"
            and not request.project_handoff
        ):
            register_openhands_full_mode_subagents(
                primitives=primitives,
                workspace_root=Path(runtime_paths.workspace_root),
            )
        if workspace_configuration.mode == "local":
            conversation_class = scoped_local_conversation_class(
                primitives["LocalConversation"]
            )
            return conversation_class(
                agent=agent,
                workspace=runtime_paths.workspace_root,
                callbacks=callbacks,
                token_callbacks=token_callbacks,
                visualizer=None,
                persistence_dir=persistence_dir,
                conversation_id=conversation_id,
                delete_on_close=(persistence_dir is None),
                tags={"host": "screph", "surface": "codegen"},
            )

        remote_workspace = create_remote_shared_workspace(
            primitives=primitives,
            configuration=workspace_configuration,
            secret_reader=self._read_secret,
        )
        diagnostics = verify_remote_shared_workspace(
            workspace=remote_workspace,
            local_workspace_root=Path(runtime_paths.workspace_root),
        )
        logger.info(
            "codegen.openhands.remote_workspace.ready host=%s working_dir=%s "
            "server_info=%s",
            diagnostics.host,
            diagnostics.working_dir,
            dict(diagnostics.server_info),
        )
        if token_callbacks:
            logger.info(
                "OpenHands RemoteConversation does not expose token callbacks; "
                "typed action/message events remain available over WebSocket."
            )
        return primitives["RemoteConversation"](
            agent=agent,
            workspace=remote_workspace,
            callbacks=callbacks,
            visualizer=None,
            conversation_id=conversation_id,
            delete_on_close=False,
            tags={
                "host": "screph",
                "surface": "codegen",
                "workspace": "remote_shared",
            },
        )

    @staticmethod
    def _native_conversation_id(value):
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            return uuid.UUID(raw)
        except ValueError:
            return uuid.uuid5(uuid.NAMESPACE_URL, f"screph-codegen:{raw}")

    def _configure_conversation_security(
        self,
        *,
        conversation: Any,
        primitives: Mapping[str, Any],
        request: CodegenChatRequest,
    ) -> None:
        configure_openhands_native_security(
            conversation=conversation,
            primitives=primitives,
            tool_policy=self._validated_tool_policy(request),
            permission_mode=request.permission_mode,
        )

    @staticmethod
    def _pending_native_confirmation_actions(
        *,
        conversation: Any,
        primitives: Mapping[str, Any],
    ) -> tuple[Any, ...]:
        return pending_openhands_actions(
            conversation=conversation,
            primitives=primitives,
        )

    @staticmethod
    def _ensure_native_confirmation(
        *,
        request: CodegenChatRequest,
        pending_actions: tuple[Any, ...],
    ) -> OpenHandsConfirmationState:
        return ensure_openhands_confirmation_request(
            request=request,
            pending_actions=pending_actions,
        )

    @staticmethod
    def _reject_native_confirmation(
        *,
        conversation: Any,
        confirmation: OpenHandsConfirmationState,
    ) -> None:
        reject_openhands_pending_actions(
            conversation=conversation,
            confirmation=confirmation,
        )






    @staticmethod
    def _event_to_step(event: object, primitives: dict[str, Any]) -> dict[str, str] | None:
        action_cls = primitives["ActionEvent"]
        error_cls = primitives["AgentErrorEvent"]
        if isinstance(event, action_cls) and str(getattr(event, "source", "") or "") == "agent":
            tool_name = str(getattr(event, "tool_name", "") or "").strip()
            summary = str(getattr(event, "summary", "") or tool_name).strip()
            if tool_name:
                return {
                    "kind": "action",
                    "tool_name": tool_name,
                    "summary": summary or tool_name,
                }
        if isinstance(event, error_cls):
            summary = str(getattr(event, "text", "") or "").strip() or "agent_error"
            return {
                "kind": "error",
                "tool_name": "agent_error",
                "summary": summary[:240],
            }
        return None

    @staticmethod
    def _observation_preview(observation: object | None, *, limit: int = 240) -> str:
        value = str(getattr(observation, "text", "") or "").strip()
        value = " ".join(value.split())
        if len(value) <= int(limit):
            return value
        return value[: int(limit) - 3].rstrip() + "..."

    @classmethod
    def _event_to_timeline_entry(
        cls,
        event: object,
        primitives: dict[str, Any],
    ) -> dict[str, Any] | None:
        action_cls = primitives.get("ActionEvent")
        observation_cls = primitives.get("ObservationEvent")
        error_cls = primitives.get("AgentErrorEvent")
        message_cls = primitives.get("MessageEvent")
        task_tracker_name = str(
            getattr(primitives.get("TaskTrackerTool"), "name", "") or "task_tracker"
        ).strip()
        if action_cls is not None and isinstance(event, action_cls) and str(getattr(event, "source", "") or "") == "agent":
            tool_name = str(getattr(event, "tool_name", "") or "").strip()
            summary = str(getattr(event, "summary", "") or tool_name).strip()
            if not tool_name:
                return None
            return {
                "kind": "tool_call",
                "tool_name": tool_name,
                "summary": summary or tool_name,
            }
        if observation_cls is not None and isinstance(event, observation_cls):
            tool_name = str(getattr(event, "tool_name", "") or "").strip()
            observation = getattr(event, "observation", None)
            is_error = bool(getattr(observation, "is_error", False))
            if tool_name == task_tracker_name:
                tasks: list[dict[str, str]] = []
                for item in list(getattr(observation, "task_list", []) or []):
                    title = str(getattr(item, "title", "") or "").strip()
                    if not title:
                        continue
                    tasks.append(
                        {
                            "title": title,
                            "notes": str(getattr(item, "notes", "") or "").strip(),
                            "status": str(getattr(item, "status", "") or "todo").strip(),
                        }
                    )
                return {
                    "kind": "task_update",
                    "tool_name": tool_name or task_tracker_name,
                    "command": str(getattr(observation, "command", "") or "view").strip(),
                    "tasks": tasks,
                    "summary": cls._observation_preview(observation),
                    "is_error": is_error,
                }
            preview = cls._observation_preview(observation)
            if not preview and not is_error:
                return None
            result = {
                "kind": "tool_result",
                "tool_name": tool_name,
                "summary": preview,
                "is_error": is_error,
            }
            error_code = str(
                getattr(observation, "error_code", "") or ""
            ).strip()
            if error_code:
                result["error_code"] = error_code
            return result
        if error_cls is not None and isinstance(event, error_cls):
            summary = (
                str(getattr(event, "error", "") or "").strip()
                or str(getattr(event, "text", "") or "").strip()
                or "agent_error"
            )
            return {
                "kind": "agent_error",
                "tool_name": str(getattr(event, "tool_name", "") or "agent_error").strip(),
                "summary": summary[:240],
            }
        if message_cls is not None and isinstance(event, message_cls):
            source = getattr(event, "source", "")
            source_value = str(getattr(source, "value", source) or "").lower()
            if source_value != "agent":
                return None
            text = cls._message_event_text(event)
            if not text:
                return None
            return {
                "kind": "agent_message",
                "tool_name": "",
                "summary": text[:1000],
            }
        return None

    @staticmethod
    def _message_event_text(event: object) -> str:
        direct = str(getattr(event, "text", "") or "").strip()
        if direct:
            return direct
        message = getattr(event, "llm_message", None) or getattr(
            event,
            "message",
            None,
        )
        content = getattr(message, "content", None)
        if isinstance(content, str):
            return content.strip()
        parts: list[str] = []
        for item in list(content or ()):
            value = str(getattr(item, "text", "") or "").strip()
            if value:
                parts.append(value)
        return "\n".join(parts).strip()


    def _confirmation_required_result(
        self,
        *,
        status: Mapping[str, Any],
        request: CodegenChatRequest,
        journal: WorkspaceChangeJournal,
        confirmation: OpenHandsConfirmationState,
        steps: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        policy_violations: list[dict[str, str]],
        handoff_delivery_id: str,
    ) -> dict[str, Any]:
        action_request_id = confirmation.record.request.request_id
        workspace_changes = journal.applied_payload()
        recovery_payload = {
            "checkpointed": False,
            "coverage": "screph_file_only",
            "tool_policy": str(request.tool_policy or ""),
            "terminal_access": True,
            "native_confirmation": "pending",
            "native_confirmation_request_id": action_request_id,
            "workspace_mode": self._openhands_workspace_configuration().mode,
            "policy_violations": list(policy_violations),
        }
        observability_error = self._persist_turn_observability(
            request=request,
            outcome="confirmation_required",
            tool_policy=str(request.tool_policy or ""),
            steps=steps,
            timeline=timeline,
            usage={},
            cost={},
            workspace_changes=workspace_changes,
            recovery=recovery_payload,
        )
        if observability_error:
            recovery_payload["observability_error"] = observability_error
        return CodegenChatResult(
            success=False,
            details=(
                translate(
                    "CodeIntegrationMessages",
                    "confirmation_required: OpenHands ожидает подтверждения опасного "
                    "действия.",
                )
            ),
            details_full=confirmation.record.request.prompt,
            steps=steps,
            timeline=timeline,
            profile_id=str(status.get("profile_id") or ""),
            profile_label=str(
                status.get("profile_label") or status.get("provider") or ""
            ),
            provider=str(status.get("provider") or ""),
            model=str(status.get("model") or ""),
            model_canonical_name=(
                str(status.get("model_canonical_name") or "").strip()
                or self._resolve_model_canonical_name(dict(status))
            ),
            runtime_backend=self.backend_name,
            request_id=journal.request_id,
            handoff_delivery_id=handoff_delivery_id,
            workspace_changes=workspace_changes,
            recovery=recovery_payload,
            conversation_id=str(request.conversation_id or ""),
            pending_action_requests=self._pending_action_requests(request),
        ).as_payload()

    @staticmethod
    def _extract_metrics_payload(conversation: object | None) -> tuple[dict[str, Any], dict[str, Any], int]:
        stats = getattr(conversation, "conversation_stats", None)
        if stats is None or not hasattr(stats, "get_combined_metrics"):
            return ({}, {}, 0)
        try:
            metrics = stats.get_combined_metrics()
        except Exception:
            return ({}, {}, 0)

        accumulated = getattr(metrics, "accumulated_token_usage", None)
        usage = {
            "prompt_tokens": int(getattr(accumulated, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(accumulated, "completion_tokens", 0) or 0),
            "total_tokens": int(
                (getattr(accumulated, "prompt_tokens", 0) or 0)
                + (getattr(accumulated, "completion_tokens", 0) or 0)
            ),
            "cache_read_tokens": int(getattr(accumulated, "cache_read_tokens", 0) or 0),
            "cache_write_tokens": int(getattr(accumulated, "cache_write_tokens", 0) or 0),
            "reasoning_tokens": int(getattr(accumulated, "reasoning_tokens", 0) or 0),
        }
        cost = {
            "usd": float(getattr(metrics, "accumulated_cost", 0.0) or 0.0),
        }
        max_budget = getattr(metrics, "max_budget_per_task", None)
        if max_budget is not None:
            try:
                cost["max_budget_per_task"] = float(max_budget)
            except Exception:
                pass
        latencies = list(getattr(metrics, "response_latencies", []) or [])
        latency_ms = int(
            round(
                sum(float(getattr(item, "latency", 0.0) or 0.0) for item in latencies) * 1000
            )
        )
        return (usage, cost, latency_ms)

    def _append_usage_event(
        self,
        *,
        status: dict[str, Any],
        usage: dict[str, Any],
        cost: dict[str, Any],
        latency_ms: int,
        event_status: str,
        error_code: str = "",
    ) -> None:
        profile_id = str(status.get("profile_id") or "").strip()
        model = str(status.get("model") or "").strip()
        if not profile_id or not model:
            return
        try:
            self._usage_store.append(
                LLMUsageEvent(
                    timestamp=time.time(),
                    feature="codegen",
                    profile_id=profile_id,
                    model=model,
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                    total_tokens=int(usage.get("total_tokens") or 0),
                    cost_usd=(
                        float(cost.get("usd"))
                        if cost.get("usd") is not None
                        else None
                    ),
                    latency_ms=int(latency_ms or 0),
                    status=str(event_status or "ok"),
                    error_code=str(error_code or ""),
                )
            )
        except Exception:
            pass

    def execute_chat(
        self,
        *,
        request: CodegenChatRequest,
        on_progress=None,
        on_token=None,
        should_stop=None,
    ) -> dict[str, Any]:
        try:
            request = self._with_validated_project_handoff(request)
            self._validated_tool_policy(request)
            workspace = self._resolve_workspace_root(request)
            handoff_write_policy = self._handoff_write_policy(request)
            journal_policy = (WritePolicyEvaluator.from_payload(
                workspace_root=workspace, write_policy=handoff_write_policy)
                if handoff_write_policy is not None else None)
        except Exception as exc:
            return CodegenChatResult(
                success=False,
                details=f"invalid_contract: {exc}",
                details_full=traceback.format_exc(),
                runtime_backend=self.backend_name,
                conversation_id=str(request.conversation_id or ""),
                pending_action_requests=self._pending_action_requests(request),
            ).as_payload()
        handoff_delivery_id = self._validated_delivery_id(request)
        journal = WorkspaceChangeJournal(workspace, write_policy=journal_policy)
        policy_violations: list[dict[str, str]] = []
        steps: list[dict[str, Any]] = []
        timeline: list[dict[str, Any]] = []
        status = self._load_codegen_status()
        if ((request.selected_profile_id and request.selected_profile_id != status.get("profile_id"))
                or (request.selected_model_id and request.selected_model_id != status.get("model"))):
            return CodegenChatResult(success=False, runtime_backend=self.backend_name,
                details="Selected connection or model changed before dispatch; submit again",
                conversation_id=request.conversation_id).as_payload()
        if not status.get("available"):
            return CodegenChatResult(
                success=False,
                details=str(status.get("details") or translate(
                    "CodeIntegrationMessages",
                    "LLM недоступен",
                )),
                details_full=str(status.get("details_full") or ""),
                profile_id=str(status.get("profile_id") or ""),
                profile_label=str(status.get("profile_label") or status.get("provider") or ""),
                provider=str(status.get("provider") or ""),
                model=str(status.get("model") or ""),
                model_canonical_name=str(status.get("model_canonical_name") or ""),
                runtime_backend=self.backend_name,
                handoff_delivery_id=handoff_delivery_id,
                conversation_id=str(request.conversation_id or ""),
                pending_action_requests=self._pending_action_requests(request),
            ).as_payload()

        if should_stop is not None and should_stop():
            return self._cancel_result(
                status,
                journal=journal,
                policy_violations=policy_violations,
                handoff_delivery_id=handoff_delivery_id,
                request=request,
            )

        skill_resources = ExitStack()
        skill_turn = None
        try:
            self._accept_handoff_delivery(
                request,
                runtime_request_id=journal.request_id,
            )
            self._record_handoff_started(request)
            primitives = self._load_runtime_primitives()
            runtime_paths = self._build_runtime_paths(request)
            prepared_request = self._prepare_workspace_request(request, runtime_paths)
            if not prepared_request.conversation_id:
                prepared_request = replace(prepared_request, conversation_id=str(uuid.uuid4()))
            local_skills = self._openhands_workspace_configuration().mode == "local"
            if (local_skills or prepared_request.selected_skill_paths
                    or re.search(r"(?<![\w$])\$[A-Za-z0-9][A-Za-z0-9_.:-]*", prepared_request.user_message)):
                skill_turn = SkillLibrary(
                    self.settings_manager, project_path=str(runtime_paths.workspace_root), backend="openhands", agent="code"
                ).prepare_turn(prepared_request.user_message,
                    selected_paths=prepared_request.selected_skill_paths, should_stop=should_stop)
                skill_resources.callback(skill_turn.close)
                if not local_skills:
                    if skill_turn.native_inputs():
                        raise ValueError("unsupported_remote_skills: Skills require a local Code workspace.")
                else:
                    from runtime.agent_skills.openhands_tools import skill_tool_lease
                    skill_resources.enter_context(skill_tool_lease(
                        self._native_conversation_id(prepared_request.conversation_id), skill_turn))
                    prepared_request = replace(prepared_request,
                        system_prompt=prepared_request.system_prompt + "\n" + SKILL_GUIDANCE,
                        user_message="\n\n".join(part for part in (
                            prepared_request.user_message, skill_turn.prompt_catalog(), skill_turn.selected_text()
                        ) if part),
                    )
            with self._runtime_environment(runtime_paths):
                llm = self._build_llm(primitives, status)
                agent = self._create_agent(
                    primitives=primitives,
                    llm=llm,
                    request=prepared_request,
                    runtime_paths=runtime_paths,
                )
                require_governed_openhands_agent(agent)

                conversation_holder: dict[str, object] = {}
                pause_requested = {"value": False}
                integrity_failure = {"error": None}
                conversation = None
                search_cancel_lease = None
                handoff_command_lease = None

                def on_event(event) -> None:
                    if prepared_request.project_handoff and prepared_request.tool_policy == "full":
                        from .handoff_command_authority import validate_handoff_command_grant
                        if str(getattr(event, "tool_name", "")) == "screph_command":
                            try:
                                validate_handoff_command_grant(prepared_request)
                            except Exception as error:
                                integrity_failure["error"] = error
                                raise
                    if should_stop is not None and should_stop() and not pause_requested["value"]:
                        pause_requested["value"] = True
                        convo = conversation_holder.get("conversation")
                        if convo is not None:
                            try:
                                convo.pause()
                            except Exception:
                                pass
                    observation_cls = primitives.get("ObservationEvent")
                    if observation_cls is not None and isinstance(event, observation_cls):
                        try:
                            journal.record_observation(
                                tool_name=str(getattr(event, "tool_name", "") or ""),
                                observation=getattr(event, "observation", None),
                            )
                        except WorkspaceJournalError as error:
                            integrity_failure['error'] = error
                            timeline.append(dict(kind='tool_result', tool_name='screph_file',
                                summary=str(error), is_error=True, error_code=error.code,
                                mutation_applied=True))
                            raise
                    timeline_entry = self._event_to_timeline_entry(event, primitives)
                    if isinstance(timeline_entry, dict):
                        timeline.append(timeline_entry)
                        if (
                            on_progress is not None
                            and timeline_entry.get("kind") == "agent_message"
                            and timeline_entry.get("summary")
                        ):
                            on_progress(
                                "Builder: "
                                + str(timeline_entry.get("summary") or "")
                            )
                        if (
                            timeline_entry.get("error_code")
                            == "write_policy_violation"
                        ):
                            policy_violations.append(
                                {
                                    "error_code": "write_policy_violation",
                                    "tool_name": str(
                                        timeline_entry.get("tool_name") or ""
                                    ),
                                    "summary": str(
                                        timeline_entry.get("summary") or ""
                                    ),
                                }
                            )
                    step = self._event_to_step(event, primitives)
                    if step is None:
                        return
                    steps.append(step)
                    if on_progress is not None and step.get("summary"):
                        on_progress("Builder: " + str(step.get("summary") or ""))

                def on_stream_chunk(chunk: object) -> None:
                    if on_token is None:
                        return
                    delta = stream_chunk_text(chunk)
                    if delta:
                        on_token(delta)

                try:
                    conversation = self._create_conversation(
                        primitives=primitives,
                        agent=agent,
                        request=prepared_request,
                        runtime_paths=runtime_paths,
                        callbacks=[on_event],
                        token_callbacks=(
                            [on_stream_chunk] if on_token is not None else []
                        ),
                    )
                    conversation_holder["conversation"] = conversation
                    from .workspace_search_control import SearchCancellationLease
                    search_cancel_lease = SearchCancellationLease(conversation, should_stop)
                    if prepared_request.project_handoff and prepared_request.tool_policy == "full":
                        from .handoff_command_authority import HandoffCommandIntegrityLease
                        handoff_command_lease = HandoffCommandIntegrityLease(conversation, prepared_request)
                    self._configure_conversation_security(
                        conversation=conversation,
                        primitives=primitives,
                        request=prepared_request,
                    )
                    # SDK persistence can reconstruct a base LLM and discard
                    # private governor state.  Check the effective agent again
                    # immediately before either native loop can dispatch.
                    require_governed_openhands_agent(
                        getattr(conversation, "agent", agent)
                    )

                    pending_before_message = (
                        self._pending_native_confirmation_actions(
                            conversation=conversation,
                            primitives=primitives,
                        )
                    )
                    if pending_before_message:
                        confirmation = self._ensure_native_confirmation(
                            request=prepared_request,
                            pending_actions=pending_before_message,
                        )
                        if confirmation.decision == "pending":
                            return self._confirmation_required_result(
                                status=status,
                                request=prepared_request,
                                journal=journal,
                                confirmation=confirmation,
                                steps=steps,
                                timeline=timeline,
                                policy_violations=policy_violations,
                                handoff_delivery_id=handoff_delivery_id,
                            )
                        if confirmation.decision == "rejected":
                            self._reject_native_confirmation(
                                conversation=conversation,
                                confirmation=confirmation,
                            )
                        else:
                            conversation.run()
                            pending_after_approval = (
                                self._pending_native_confirmation_actions(
                                    conversation=conversation,
                                    primitives=primitives,
                                )
                            )
                            if pending_after_approval:
                                next_confirmation = (
                                    self._ensure_native_confirmation(
                                        request=prepared_request,
                                        pending_actions=pending_after_approval,
                                    )
                                )
                                return self._confirmation_required_result(
                                    status=status,
                                    request=prepared_request,
                                    journal=journal,
                                    confirmation=next_confirmation,
                                    steps=steps,
                                    timeline=timeline,
                                    policy_violations=policy_violations,
                                    handoff_delivery_id=handoff_delivery_id,
                                )

                    from .handoff_command_authority import fresh_handoff, validate_handoff_command_grant
                    fresh_handoff(prepared_request)
                    if prepared_request.tool_policy == "full":
                        validate_handoff_command_grant(prepared_request)
                    if skill_turn is not None:
                        # Refresh skill admission after native conversation setup.
                        skill_turn.native_inputs()
                    conversation.send_message(self._compose_workspace_message(prepared_request))
                    conversation.run()
                    if handoff_command_lease is not None and handoff_command_lease.failure is not None:
                        raise handoff_command_lease.failure
                    if integrity_failure["error"] is not None:
                        raise integrity_failure["error"]
                    fresh_handoff(prepared_request)
                    if prepared_request.tool_policy == "full":
                        validate_handoff_command_grant(prepared_request)

                    if pause_requested["value"] or (
                        should_stop is not None and should_stop()
                    ):
                        return self._cancel_result(
                            status,
                            journal=journal,
                            policy_violations=policy_violations,
                            handoff_delivery_id=handoff_delivery_id,
                            request=prepared_request,
                        )

                    pending_after_run = self._pending_native_confirmation_actions(
                        conversation=conversation,
                        primitives=primitives,
                    )
                    if pending_after_run:
                        confirmation = self._ensure_native_confirmation(
                            request=prepared_request,
                            pending_actions=pending_after_run,
                        )
                        return self._confirmation_required_result(
                            status=status,
                            request=prepared_request,
                            journal=journal,
                            confirmation=confirmation,
                            steps=steps,
                            timeline=timeline,
                            policy_violations=policy_violations,
                            handoff_delivery_id=handoff_delivery_id,
                        )

                    text = str(
                        primitives["get_agent_final_response"](conversation.state.events) or ""
                    )
                    if not text.strip() and journal.changes():
                        text = (
                            translate(
                                "CodeIntegrationMessages",
                                "Screph Code изменил файлов: {count}. Изменения добавлены "
                                "в Changes и историю отката.",
                            ).format(count=len(journal.changes()))
                        )
                    verification_results = list(
                        self._run_handoff_verification(prepared_request)
                    )
                    usage, cost, latency_ms = self._extract_metrics_payload(conversation)
                    self._append_usage_event(
                        status=status,
                        usage=usage,
                        cost=cost,
                        latency_ms=latency_ms,
                        event_status="ok",
                    )
                    tool_policy = self._validated_tool_policy(prepared_request)
                    recovery_payload = {
                        "checkpointed": tool_policy != "full",
                        "coverage": (
                            "read_only"
                            if tool_policy == "read_only"
                            else (
                                "screph_file_only"
                                if tool_policy == "full"
                                else "screph_file"
                            )
                        ),
                        "tool_policy": tool_policy,
                        "permission_mode": prepared_request.permission_mode,
                        "terminal_access": tool_policy == "full",
                        "command_write_policy_enforced": False,
                        "command_rollback_covered": False,
                        "workspace_mode": (
                            self._openhands_workspace_configuration().mode
                        ),
                        "policy_violations": policy_violations,
                        "verification": verification_results,
                    }
                    required_verification_failed = any(
                        bool(item.get("required"))
                        and not bool(item.get("passed"))
                        for item in verification_results
                        if item.get("kind") == "command_result"
                    )
                    workspace_changes = journal.applied_payload()
                    observability_error = self._persist_turn_observability(
                        request=prepared_request,
                        outcome=(
                            "verification_failed"
                            if required_verification_failed
                            else "success"
                        ),
                        tool_policy=tool_policy,
                        steps=steps,
                        timeline=timeline,
                        usage=usage,
                        cost=cost,
                        workspace_changes=workspace_changes,
                        recovery=recovery_payload,
                    )
                    if observability_error:
                        recovery_payload["observability_error"] = (
                            observability_error
                        )
                    if required_verification_failed:
                        return CodegenChatResult(
                            success=False,
                            text=text,
                            details=(
                                "Host verification failed. Workspace changes "
                                "were preserved for inspection."
                            ),
                            details_full=text,
                            steps=steps,
                            timeline=timeline,
                            profile_id=str(status.get("profile_id") or ""),
                            profile_label=str(
                                status.get("profile_label")
                                or status.get("provider")
                                or ""
                            ),
                            provider=str(status.get("provider") or ""),
                            model=str(status.get("model") or ""),
                            model_canonical_name=(
                                str(
                                    status.get("model_canonical_name") or ""
                                ).strip()
                                or self._resolve_model_canonical_name(status)
                            ),
                            usage=usage,
                            cost=cost,
                            runtime_backend=self.backend_name,
                            request_id=journal.request_id,
                            handoff_delivery_id=handoff_delivery_id,
                            workspace_changes=workspace_changes,
                            recovery=recovery_payload,
                            conversation_id=str(prepared_request.conversation_id or ""),
                            pending_action_requests=self._pending_action_requests(
                                prepared_request
                            ),
                        ).as_payload()
                    return CodegenChatResult(
                        success=True,
                        text=text,
                        steps=steps,
                        timeline=timeline,
                        profile_id=str(status.get("profile_id") or ""),
                        profile_label=str(status.get("profile_label") or status.get("provider") or ""),
                        provider=str(status.get("provider") or ""),
                        model=str(status.get("model") or ""),
                        model_canonical_name=(
                            str(status.get("model_canonical_name") or "").strip()
                            or self._resolve_model_canonical_name(status)
                        ),
                        usage=usage,
                        cost=cost,
                        runtime_backend=self.backend_name,
                        request_id=journal.request_id,
                        handoff_delivery_id=handoff_delivery_id,
                        workspace_changes=workspace_changes,
                        recovery=recovery_payload,
                        conversation_id=str(prepared_request.conversation_id or ""),
                        pending_action_requests=self._pending_action_requests(
                            prepared_request
                        ),
                    ).as_payload()
                finally:
                    if handoff_command_lease is not None:
                        handoff_command_lease.close()
                    if search_cancel_lease is not None:
                        search_cancel_lease.close()
                    if conversation is not None:
                        try:
                            conversation.close()
                        except Exception:
                            pass
        except Exception as exc:
            if request.handoff_command_grant is not None:
                from .handoff_command_authority import HandoffIntegrityError, validate_handoff_command_grant
                try:
                    validate_handoff_command_grant(request)
                except HandoffIntegrityError as integrity_error:
                    exc = integrity_error
            if getattr(exc, "code", "") == "cancelled" and should_stop is not None and should_stop():
                # Skill discovery polls the same stop request and raises instead of returning.
                return self._cancel_result(
                    status,
                    journal=journal,
                    policy_violations=policy_violations,
                    handoff_delivery_id=handoff_delivery_id,
                    request=request,
                )
            rollback = journal.rollback()
            details = str(exc)
            if journal.changes():
                details += "\n\n" + rollback.summary()
            self._append_usage_event(
                status=status,
                usage={},
                cost={},
                latency_ms=0,
                event_status="error",
                error_code=type(exc).__name__,
            )
            recovery = rollback.as_payload()
            recovery.update(command_write_policy_enforced=False, command_rollback_covered=False)
            recovery["policy_violations"] = list(policy_violations)
            observability_error = self._persist_turn_observability(
                request=request,
                outcome="error",
                tool_policy=str(request.tool_policy or ""),
                steps=steps,
                timeline=timeline,
                usage={},
                cost={},
                workspace_changes=journal.rollback_payload(rollback),
                recovery=recovery,
            )
            if observability_error:
                recovery["observability_error"] = observability_error
            return CodegenChatResult(
                success=False,
                details=details,
                details_full=traceback.format_exc(),
                profile_id=str(status.get("profile_id") or ""),
                profile_label=str(status.get("profile_label") or status.get("provider") or ""),
                provider=str(status.get("provider") or ""),
                model=str(status.get("model") or ""),
                model_canonical_name=str(status.get("model_canonical_name") or ""),
                runtime_backend=self.backend_name,
                request_id=journal.request_id,
                handoff_delivery_id=handoff_delivery_id,
                workspace_changes=journal.rollback_payload(rollback),
                recovery=recovery,
                conversation_id=str(request.conversation_id or ""),
                pending_action_requests=self._pending_action_requests(request),
            ).as_payload()
        finally:
            skill_resources.close()
