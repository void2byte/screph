"""Role-routed bridge for generic agent workspace chat."""

from __future__ import annotations

import json
from contextlib import ExitStack
from dataclasses import replace
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from PySide6.QtCore import QCoreApplication
from llm.core.errors import LLMCancelledError
from runtime.agent_skills import SkillError

from .contracts import AgentChatRequest, AgentChatResult
from .llm_handoff import build_llm_handoff_payload
from .tool_session import ToolCallCancelled
from .roles import llm_feature_for_role
from .answer_stream import AgentAnswerStream
from .application_guidance import APPLICATION_WORK_GUIDANCE
from .image_payload import AgentImageError, prepare_image_payload
from ..redaction import redact_context_payload
from .prompt_payload import render_chat_prompt
from .run_ledger import AgentRunLedger
from ..semantic_intent import (
    DEFAULT_LLM_ACTION_CONFIDENCE_THRESHOLD,
    llm_intent_allows_actions,
    semantic_intent_from_payload,
)

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str], None]
StreamDeltaCallback = Callable[[str], None]
ShouldStopCallback = Callable[[], bool]


def run_agent_llm_chat_request(
    request: AgentChatRequest,
    *,
    settings_manager: Any,
    action_registry: Any = None,
    progress_callback: ProgressCallback | None = None,
    stream_delta_callback: StreamDeltaCallback | None = None,
    usage_callback: Callable[[Mapping[str, Any]], None] | None = None,
    should_stop: ShouldStopCallback | None = None,
    tool_dispatcher: Any = None,
    skill_turn: Any = None,
) -> AgentChatResult:
    (
        LLMConnectionService,
        LLMError,
        LLMInvokeRequest,
        LLMProfileService,
        LLMRuntimeRouter,
    ) = _load_llm_primitives()
    agent_role = _mapping(_mapping(request.metadata).get("agent_role"))
    llm_feature = _llm_feature_for_request(request, agent_role=agent_role)
    progress = _progress(progress_callback)
    ledger = AgentRunLedger.for_request(request, usage_callback=usage_callback)
    resources = ExitStack()
    try:
        progress(QCoreApplication.translate("AgentMessages", "Агент проверяет handoff payload."))
        handoff = build_llm_handoff_payload(request)
        if handoff.has_redactions:
            compact_report = handoff.compact_report()
            logger.warning(
                "agent.llm_handoff_redaction_applied request_id=%s reasons=%s",
                request.request_id,
                compact_report.get("by_reason"),
            )
            progress(QCoreApplication.translate(
                "AgentMessages",
                "Агент скрывает чувствительные поля перед отправкой модели.",
            ))
        progress(QCoreApplication.translate("AgentMessages", "Агент готовит запрос к модели."))
        profile_service = LLMProfileService(settings_manager=settings_manager)
        connection_service = LLMConnectionService(profile_service=profile_service)
        pinned_route = dict(request.metadata.get("task_model_route") or {})
        role_selection = pinned_route or _ensure_llm_role(
            profile_service,
            connection_service,
            role=llm_feature,
        )
        if pinned_route:
            llm_feature = str(pinned_route["feature"])
        if not str(role_selection.get("profile_id") or "").strip():
            return _blocked_result(
                request,
                code="agent.llm_role_not_configured",
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "LLM role '{llm_feature}' не настроена для AI agent. Укажите "
                        "profile/model в настройках LLM.",
                    ).format(llm_feature=llm_feature)
                ),
                diagnostics={
                    "llm_feature": llm_feature,
                    "agent_role": agent_role,
                },
            )
        progress(
            QCoreApplication.translate(
                "AgentMessages",
                "LLM role '{llm_feature}' готова: {profile_id}.",
            ).format(llm_feature=llm_feature, profile_id=role_selection.get('profile_id') or '')
        )
        if request.transient_images:
            if tool_dispatcher is None or not callable(getattr(tool_dispatcher, "validate_images", None)):
                raise AgentImageError("agent.image_source_guard_unavailable")
            tool_dispatcher.validate_images()
        image_path, image_manifest = resources.enter_context(
            prepare_image_payload(request, should_stop=should_stop)
        )
        if image_manifest:
            handoff = replace(handoff, payload={**handoff.payload, "delivered_images":
                redact_context_payload(image_manifest, policy=handoff.policy).payload})
        system_prompt = _system_prompt(request, agent_role=agent_role, action_registry=action_registry)
        if skill_turn is not None:
            system_prompt += "\n" + skill_turn.prompt_catalog()
            handoff = replace(handoff, payload={**handoff.payload,
                "selected_skill_instructions": skill_turn.selected_text()})
        response_format = _agent_response_format()
        tool_mode = tool_dispatcher is not None and tool_dispatcher.catalog
        prompt_measurements = {}
        user_prompt = ""
        if not tool_mode:
            user_prompt, prompt_measurements = render_chat_prompt(
                handoff.payload, system=system_prompt,
                response_format=response_format, render=_user_prompt,
            )
        invoke_request = LLMInvokeRequest(
            profile_id=str(role_selection.get("profile_id") or ""),
            model_id=str(role_selection.get("model_id") or ""),
            feature=llm_feature,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_format=response_format,
            image_path=image_path,
            preserve_image_resolution=bool(image_path),
            stream=True,
            on_stream_delta=_stream_delta_callback(
                progress_callback,
                stream_delta_callback,
            ),
            cancel_requested=should_stop,
            client_request_id=f"agent-chat-{uuid.uuid4()}",
        )
        runtime = LLMRuntimeRouter(profile_service=profile_service)
        if tool_mode:
            from .tool_agent import run_tool_agent

            return run_tool_agent(
                request, llm_runtime=runtime, invoke_request=invoke_request, handoff=handoff,
                dispatcher=tool_dispatcher, progress=progress, should_stop=should_stop,
                ledger=ledger, stream_delta_callback=stream_delta_callback, skill_turn=skill_turn,
            )
        progress(QCoreApplication.translate("AgentMessages", "Агент отправляет запрос модели."))
        response = ledger.invoke(runtime, invoke_request, should_stop=should_stop)
        if should_stop and should_stop():
            raise ToolCallCancelled("Agent cancelled after provider completion.")
        if request.transient_images:
            tool_dispatcher.validate_images()
        if getattr(response, "error_code", None):
            return AgentChatResult(request_id=request.request_id, session_id=request.session_id,
                status="failed", answer=QCoreApplication.translate("AgentLLMBridge", "Поставщик модели не смог выполнить запрос."),
                usage=ledger.usage(), diagnostics={"code": "agent.llm_provider_failed", "llm_error_code": response.error_code},
                created_at=_now_iso())
        if request.messages is not None:
            request.messages.accepted()
        progress(QCoreApplication.translate("AgentMessages", "Агент разбирает ответ модели."))
        parsed = _parse_agent_response_payload(response.text)
        normalized = _normalize_response_payload(
            parsed,
            request=request,
            action_registry=action_registry,
        )
        diagnostics = {
            "code": "agent.llm_chat_completed",
            "llm_feature": llm_feature,
            "profile_id": response.profile_id,
            "model": response.model,
            "latency_ms": int(response.latency_ms or 0),
            "request_id": str(response.request_id or ""),
            "warnings_from_provider": list(response.warnings or ()),
            "invalid_proposed_action_count": int(
                normalized["invalid_proposed_action_count"]
            ),
            "semantic_intent": dict(normalized["semantic_intent"]),
            "semantic_intent_actions_allowed": bool(
                normalized["semantic_intent_actions_allowed"]
            ),
            "semantic_intent_confidence_threshold": float(
                normalized["semantic_intent_confidence_threshold"]
            ),
            "llm_handoff_redaction": handoff.compact_report(),
            "prompt": prompt_measurements,
            "delivered_images": handoff.payload.get("delivered_images", {}),
        }
        warnings = list(normalized["warnings"])
        warnings.extend(str(item) for item in tuple(response.warnings or ()) if str(item))
        if handoff.has_redactions:
            warnings.append("agent.llm_handoff_redaction_applied")
        return AgentChatResult(
            request_id=request.request_id,
            session_id=request.session_id,
            status="completed",
            answer=str(normalized["answer"] or ""),
            proposed_actions=tuple(normalized["proposed_actions"]),
            diagnostics=diagnostics,
            warnings=tuple(warnings),
            usage=ledger.usage(),
            metadata={
                "runtime": "AgentLLMBridge",
                "execution_identity": {"model": response.model, "backend": "custom"},
                "bridge": "LLMRuntimeRouter",
                "agent_role": agent_role,
                "llm_feature": llm_feature,
                "llm_handoff_redaction": handoff.compact_report(),
            },
            created_at=_now_iso(),
        )
    except SkillError as exc:
        return AgentChatResult(
            request_id=request.request_id, session_id=request.session_id,
            status="cancelled" if exc.code == "cancelled" else "blocked",
            answer=str(exc), diagnostics={"code": exc.code},
            usage=ledger.usage(), created_at=_now_iso())
    except AgentImageError as exc:
        if str(exc).startswith("canvas.frame_") or str(exc) == "agent.images_disabled":
            message = QCoreApplication.translate("AgentLLMBridge", "Кадр Canvas изменился или недоступен для передачи. Прикрепите актуальный кадр и проверьте настройки изображений.")
        else:
            message = QCoreApplication.translate("AgentLLMBridge", "Не удалось подготовить изображения. Проверьте файлы и повторите запрос.")
        return AgentChatResult(request_id=request.request_id, session_id=request.session_id,
            status="blocked", answer=message,
            diagnostics={"code": str(exc)}, usage=ledger.usage(), created_at=_now_iso())
    except (ToolCallCancelled, LLMCancelledError):
        return AgentChatResult(
            request_id=request.request_id, session_id=request.session_id, status="cancelled",
            answer=QCoreApplication.translate("AgentMessages", "Запрос агенту отменён."), usage=ledger.usage(),
            diagnostics={"code": "agent.tool_call_cancelled", "tool_trace": ledger.trace},
            created_at=_now_iso(),
        )
    except LLMError as exc:
        if getattr(exc, "code", "") == "context_window_exceeded":
            return AgentChatResult(
                request_id=request.request_id, session_id=request.session_id,
                status="blocked",
                answer=QCoreApplication.translate("AgentLLMBridge", "Превышено контекстное окно выбранной модели. Откройте новый чат, уменьшите вложения или выберите модель с большим контекстом. Текст запроса сохранён без усечения."),
                usage=ledger.usage(), diagnostics={
                    "code": "agent.model_context_limit", "llm_feature": llm_feature,
                    "llm_error_code": "context_window_exceeded",
                }, created_at=_now_iso(),
            )
        logger.exception(
            "agent.llm_bridge.invoke_failed request_id=%s feature=%s",
            request.request_id,
            llm_feature,
        )
        return AgentChatResult(
            request_id=request.request_id,
            session_id=request.session_id,
            status="failed",
            answer=str(exc),
            usage=ledger.usage(),
            diagnostics={
                "code": "agent.llm_invoke_failed",
                "llm_feature": llm_feature,
                "llm_error_code": str(getattr(exc, "code", "") or ""),
                "error": str(exc),
            },
            metadata={"runtime": "AgentLLMBridge", "bridge": "LLMRuntimeRouter"},
            created_at=_now_iso(),
        )
    except Exception as exc:
        logger.exception(
            "agent.llm_bridge.unexpected_failure request_id=%s",
            request.request_id,
        )
        return AgentChatResult(
            request_id=request.request_id,
            session_id=request.session_id,
            status="failed",
            answer=str(exc),
            usage=ledger.usage(),
            diagnostics={
                "code": "agent.llm_bridge_failed",
                "error": str(exc),
                "llm_feature": llm_feature,
            },
            metadata={"runtime": "AgentLLMBridge", "bridge": "LLMRuntimeRouter"},
            created_at=_now_iso(),
        )

    finally:
        resources.close()


def _ensure_llm_role(
    profile_service: Any,
    connection_service: Any,
    *,
    role: str,
) -> dict[str, str]:
    try:
        connection_service.ensure_role_profile(role)
    except Exception:
        logger.exception("agent.llm_bridge.ensure_role_failed role=%s", role)
    selection = profile_service.get_role_selection(role)
    return {
        "role": str(getattr(selection, "role", role) or role),
        "profile_id": str(getattr(selection, "profile_id", "") or ""),
        "model_id": str(getattr(selection, "model_id", "") or ""),
    }


def _system_prompt(
    request: AgentChatRequest,
    *,
    agent_role: Mapping[str, Any],
    action_registry: Any,
) -> str:
    action_contracts = _action_contract_lines(action_registry, request)
    role_title = str(agent_role.get("title") or "Screph agent")
    role_purpose = str(
        agent_role.get("purpose") or "General agent for runtime program work."
    )
    role_guidance = _role_guidance(agent_role)
    return "\n".join(
        (
            f"You are {role_title}.",
            role_purpose,
            "You are embedded inside the Screph desktop application.",
            *role_guidance,
            "Use the provided context only; do not invent unseen project state.",
            "Only describe pixels when delivered_images lists them. Image references alone are metadata.",
            APPLICATION_WORK_GUIDANCE,
            "If the request cannot be completed safely from current context, explain the blocker plainly.",
            "Only propose actions from the allowlisted contracts below.",
            "Every proposed action requires semantic_intent with confidence and the same candidate_action_kind.",
            "When uncertain, return no actions and ask one concrete follow-up question.",
            "Proposed actions have not been executed. Never claim that proposing an action applied it.",
            "Encode proposed_actions[].input_payload as a JSON object string; use \"{}\" when empty.",
            "Encode semantic_intent.extracted_slots as a JSON object string; use \"{}\" when empty.",
            "Return strict JSON that matches the provided schema.",
            "",
            "Allowlisted actions:",
            *action_contracts,
        )
    )


def _user_prompt(compact: Mapping[str, Any]) -> str:
    return (
        "Resolve the user's task using the current workspace context.\n"
        "Prefer explanation first; propose actions only when they are concrete and justified.\n\n"
        f"{json.dumps(dict(compact or {}), ensure_ascii=False, separators=(',', ':'), default=str)}"
    )


def _agent_response_format() -> dict[str, Any]:
    schema = {
        "name": "agent_workspace_reply",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "answer": {"type": "string"},
                "warnings": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "proposed_actions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "kind": {"type": "string"},
                            "human_title": {"type": "string"},
                            "human_summary": {"type": "string"},
                            "input_payload": {
                                "type": "string",
                                "description": "JSON object string with action input fields.",
                            },
                        },
                        "required": [
                            "kind",
                            "human_title",
                            "human_summary",
                            "input_payload",
                        ],
                    },
                },
                "semantic_intent": {
                    "anyOf": [
                        {"type": "null"},
                        {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "raw_text": {"type": "string"},
                                "normalized_text": {"type": "string"},
                                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                                "target_feature": {"type": "string"},
                                "candidate_action_kind": {"type": "string"},
                                "extracted_slots": {
                                    "type": "string",
                                    "description": "JSON object string with extracted slot values.",
                                },
                                "requires_confirmation": {"type": "boolean"},
                            },
                            "required": [
                                "raw_text", "normalized_text", "confidence",
                                "target_feature", "candidate_action_kind",
                                "extracted_slots", "requires_confirmation"
                            ],
                        },
                    ]
                },
            },
            "required": ["answer", "warnings", "proposed_actions", "semantic_intent"],
        },
    }
    return {"type": "json_schema", "json_schema": schema}


def _normalize_response_payload(
    payload: Mapping[str, Any],
    *,
    request: AgentChatRequest,
    action_registry: Any,
) -> dict[str, Any]:
    answer = str(payload.get("answer") or "").strip()
    if not answer:
        raise ValueError("Agent LLM returned empty answer")
    warnings = tuple(
        str(item or "").strip()
        for item in list(payload.get("warnings") or [])
        if str(item or "").strip()
    )
    raw_actions = list(payload.get("proposed_actions") or [])
    invalid_count = 0
    enforce_allowlist, allowed_action_kinds = _enforced_action_allowlist(request)
    if enforce_allowlist:
        policy_allowed_actions: list[object] = []
        for raw_action in raw_actions:
            kind = (
                str(raw_action.get("kind") or "")
                if isinstance(raw_action, Mapping)
                else ""
            )
            if kind in allowed_action_kinds:
                policy_allowed_actions.append(raw_action)
            else:
                invalid_count += 1
                logger.error(
                    "agent.llm_bridge.action_not_allowlisted kind=%s",
                    kind,
                )
        if invalid_count:
            warnings = (*warnings, "agent.action_not_allowlisted")
        raw_actions = policy_allowed_actions
    semantic_payload = payload.get("semantic_intent")
    semantic_intent = None
    if isinstance(semantic_payload, Mapping):
        semantic_payload = dict(semantic_payload)
        semantic_payload["extracted_slots"] = _decode_json_object_field(
            semantic_payload.get("extracted_slots"),
            "semantic_intent.extracted_slots",
        )
        semantic_intent = semantic_intent_from_payload(semantic_payload)
    actions_allowed = bool(
        semantic_intent is not None
        and llm_intent_allows_actions(semantic_intent)
    )
    if raw_actions and not actions_allowed:
        warnings = (*warnings, "agent.semantic_intent_followup_required")
        answer = (
            QCoreApplication.translate(
                "AgentMessages",
                "{answer}\n\n"
                "Уточните запрос перед выполнением действия: какой результат и для какого "
                "объекта требуется?",
            ).format(answer=answer)
        )
        raw_actions = []
    normalized_actions: list[dict[str, Any]] = []
    registry = getattr(action_registry, "get", None)
    for index, raw_action in enumerate(raw_actions):
        if not isinstance(raw_action, Mapping):
            invalid_count += 1
            logger.error(
                "agent.llm_bridge.invalid_proposed_action_payload index=%s type=%s",
                index,
                type(raw_action).__name__,
            )
            continue
        spec = registry(str(raw_action.get("kind") or "")) if callable(registry) else None
        if spec is None:
            invalid_count += 1
            logger.error(
                "agent.llm_bridge.unknown_proposed_action kind=%s",
                raw_action.get("kind"),
            )
            continue
        if spec.input_schema is not None:
            # Executable tools need the owner preview prepared by the tool loop.
            invalid_count += 1
            continue
        if (
            semantic_intent is not None
            and spec.kind != semantic_intent.candidate_action_kind
        ):
            invalid_count += 1
            logger.error(
                "agent.llm_bridge.semantic_action_mismatch intent=%s action=%s",
                semantic_intent.candidate_action_kind,
                spec.kind,
            )
            continue
        try:
            input_payload = _decode_json_object_field(
                raw_action.get("input_payload"),
                f"proposed_actions[{index}].input_payload",
            )
        except ValueError:
            invalid_count += 1
            logger.exception(
                "agent.llm_bridge.invalid_proposed_action_input_payload "
                "index=%s kind=%s",
                index,
                raw_action.get("kind"),
            )
            continue
        normalized_actions.append(
            {
                "action_id": f"llm_{index}_{spec.kind}",
                "kind": spec.kind,
                "competence": spec.competence,
                "human_title": str(raw_action.get("human_title") or spec.title),
                "human_summary": str(raw_action.get("human_summary") or spec.summary),
                "input_payload": input_payload,
                "preview_payload": {
                    "source": "agent_llm_bridge",
                    "request_id": request.request_id,
                },
                "risk_level": spec.risk_level.value,
                "permission_required": bool(spec.permission_required),
                "can_apply_directly": bool(spec.can_apply_directly),
                "revert_token": "",
            }
        )
    return {
        "answer": answer,
        "warnings": warnings,
        "proposed_actions": tuple(normalized_actions),
        "invalid_proposed_action_count": invalid_count,
        "semantic_intent": semantic_intent.to_payload() if semantic_intent else {},
        "semantic_intent_actions_allowed": actions_allowed,
        "semantic_intent_confidence_threshold": DEFAULT_LLM_ACTION_CONFIDENCE_THRESHOLD,
    }


def _parse_agent_response_payload(text: str) -> Mapping[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("Agent LLM returned empty payload")
    candidates = [raw]
    if "```" in raw:
        stripped = raw.replace("```json", "```").replace("```JSON", "```")
        parts = stripped.split("```")
        candidates.extend(part.strip() for part in parts if part.strip())
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        candidates.append(raw[start : end + 1])
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except Exception:
            continue
        if isinstance(payload, Mapping):
            return dict(payload)
    raise ValueError("Agent LLM response is not valid JSON")


def _decode_json_object_field(value: Any, field_name: str) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if value is None:
        return {}
    text = str(value or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except Exception as exc:
        raise ValueError(
            f"Agent LLM returned invalid {field_name}: expected JSON object string"
        ) from exc
    if not isinstance(parsed, Mapping):
        raise ValueError(
            f"Agent LLM returned invalid {field_name}: expected JSON object string"
        )
    return dict(parsed)


def _action_contract_lines(action_registry: Any, request: AgentChatRequest) -> list[str]:
    specs_fn = getattr(action_registry, "specs", None)
    specs = tuple(specs_fn() if callable(specs_fn) else ())
    invocation = _mapping(request.invocation_context)
    competence = str(invocation.get("competence") or "").strip().lower()
    enforce_allowlist, allowed_action_kinds = _enforced_action_allowlist(request)
    allowed: list[str] = []
    for spec in specs:
        spec_competence = str(getattr(spec, "competence", "") or "").strip().lower()
        if competence and spec_competence not in {"agent", competence}:
            continue
        if spec.input_schema is not None:
            continue
        if enforce_allowlist and str(getattr(spec, "kind", "")) not in (
            allowed_action_kinds
        ):
            continue
        allowed.append(
            "- "
            + json.dumps(
                {
                    "kind": getattr(spec, "kind", ""),
                    "description": getattr(spec, "summary", "") or getattr(spec, "title", ""),
                    "required_input_keys": list(
                        getattr(spec, "required_input_keys", ()) or ()
                    ),
                },
                ensure_ascii=False,
                separators=(",", ":"),
                default=str,
            )
        )
    return allowed or ["- No actions are allowlisted for this competence; explain only."]


def _llm_feature_for_request(
    request: AgentChatRequest,
    *,
    agent_role: Mapping[str, Any],
) -> str:
    role_key = str(agent_role.get("key") or "").strip().lower()
    invocation = _mapping(request.invocation_context)
    competence = str(invocation.get("competence") or "").strip().lower()
    return llm_feature_for_role(role_key, competence)


def _role_guidance(agent_role: Mapping[str, Any]) -> tuple[str, ...]:
    if str(agent_role.get("key") or "").strip().lower() != "model_training":
        return ()
    return (
        "This model-training workspace is read-only: return no proposed actions.",
        "Explain readiness and the next step from stable blocker and next-step codes.",
        "Treat Recipe Advisor output as deterministic evidence, not as a command or a completed training run.",
        "Do not request or infer raw images, annotations, weights, absolute paths, secrets, or locked-test rows.",
        "Do not claim that runtime, a dataset, or a model is ready unless the supplied readiness fields say so.",
    )


def _enforced_action_allowlist(
    request: AgentChatRequest,
) -> tuple[bool, set[str]]:
    invocation = _mapping(request.invocation_context)
    gates = _mapping(invocation.get("policy_gates"))
    enforce = bool(gates.get("enforce_allowed_actions"))
    allowed = {
        str(kind).strip()
        for kind in list(invocation.get("allowed_actions") or [])
        if str(kind).strip()
    }
    return enforce, allowed


def _blocked_result(
    request: AgentChatRequest,
    *,
    code: str,
    answer: str,
    diagnostics: Mapping[str, Any],
) -> AgentChatResult:
    return AgentChatResult(
        request_id=request.request_id,
        session_id=request.session_id,
        status="blocked",
        answer=answer,
        diagnostics={"code": code, **dict(diagnostics or {})},
        metadata={"runtime": "AgentLLMBridge", "bridge": "LLMRuntimeRouter"},
        created_at=_now_iso(),
    )


def _stream_delta_callback(
    progress_callback: ProgressCallback | None,
    stream_delta_callback: StreamDeltaCallback | None = None,
) -> Callable[[str], None] | None:
    if progress_callback is None and stream_delta_callback is None:
        return None
    def emit(text: str) -> None:
        if stream_delta_callback is not None:
            stream_delta_callback(text)
    return AgentAnswerStream(emit)


def _progress(callback: ProgressCallback | None) -> Callable[[str], None]:
    def emit(message: str) -> None:
        if callback is not None:
            callback(str(message or "").strip())

    return emit


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _load_llm_primitives() -> tuple[Any, ...]:
    from llm.core import (
        LLMConnectionService,
        LLMError,
        LLMInvokeRequest,
        LLMProfileService,
        LLMRuntimeRouter,
    )

    return (
        LLMConnectionService,
        LLMError,
        LLMInvokeRequest,
        LLMProfileService,
        LLMRuntimeRouter,
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
