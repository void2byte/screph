"""Model-directed multi-step Agent planning through the shared LLM runtime.

Tools are typed application reads/previews and requested demonstration playback.
The model never receives a Python, shell, filesystem or UI evaluation surface.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from dataclasses import replace
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable
import uuid

from .contracts import AgentChatResult
from .tool_session import ToolCallCancelled
from .answer_stream import AgentAnswerStream
from .prompt_payload import final_prompt_chars
from .run_ledger import AgentRunLedger
from .application_guidance import APPLICATION_WORK_GUIDANCE
from ..redaction import redact_context_payload


def run_tool_agent(request, *, llm_runtime, invoke_request, handoff, dispatcher,
                   progress: Callable[[str], None], should_stop=None, ledger=None,
                   stream_delta_callback=None, skill_turn=None) -> AgentChatResult:
    with TemporaryDirectory(prefix="screph-agent-crops-") as image_directory:
        return _run_tool_agent(request, llm_runtime=llm_runtime, invoke_request=invoke_request,
            handoff=handoff, dispatcher=dispatcher, progress=progress, should_stop=should_stop,
            ledger=ledger, stream_delta_callback=stream_delta_callback, image_directory=image_directory,
            skill_turn=skill_turn)


def _run_tool_agent(request, *, llm_runtime, invoke_request, handoff, dispatcher,
                    progress, should_stop, ledger, stream_delta_callback, image_directory, skill_turn=None):
    invoke_request = replace(invoke_request, preserve_image_resolution=bool(invoke_request.image_path))
    ledger = ledger or AgentRunLedger.for_request(request)
    from ..tools.service import AgentApplicationToolService

    dispatcher = AgentApplicationToolService(dispatcher, policy=handoff.policy, should_stop=should_stop)
    catalog = dispatcher.catalog
    names = {item["name"] for item in catalog}
    prompt_sizes = []
    tool_payload_sizes = []
    protocol_overheads = []
    system_prefix = "\n".join((
        "You are the embedded Screph application agent.",
        APPLICATION_WORK_GUIDANCE,
        "Use answer when finished explaining or blocked. Use tool for exactly one tool invocation; arguments is a JSON object string.",
        'For an answer, set tool to "", arguments to "{}", and answer to the user-facing text. For a tool call, set answer to "".',
        "Return only JSON matching the supplied schema. Respond to the user in their language.",
        "Available tools:",
    ))
    conversation = []
    trace = ledger.trace
    responses = []
    observations = []
    omitted_observations = 0

    def result(status, answer, *, proposals=(), code="agent.tool_agent_completed"):
        usage = ledger.usage()
        return AgentChatResult(
            request_id=request.request_id, session_id=request.session_id, status=status, answer=answer,
            proposed_actions=tuple(proposals), usage=usage,
            diagnostics={"code": code, "tool_trace": trace, "llm_calls": len(responses),
                         "llm_feature": invoke_request.feature, "profile_id": invoke_request.profile_id,
                         "model": responses[-1].model if responses else invoke_request.model_id,
                         "prompt": {"chars": prompt_sizes, "payload_chars": tool_payload_sizes,
                                    "protocol_overhead_chars": protocol_overheads},
                         "llm_handoff_redaction": handoff.compact_report(),
                         "delivered_images": handoff.payload.get("delivered_images", {})},
            warnings=tuple(str(warning) for response in responses for warning in response.warnings),
            metadata={"runtime": "AgentToolAgent", "bridge": "LLMRuntimeRouter", "llm_feature": invoke_request.feature,
                      "execution_identity": {"model": responses[-1].model if responses else "", "backend": "custom"},
                      "observations": deepcopy(observations),
                      "omitted_observations": omitted_observations,
                      "model_route": {"profile_id": invoke_request.profile_id, "model_id": invoke_request.model_id, "feature": invoke_request.feature}},
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )

    step = 0
    while True:
        if should_stop and should_stop():
            raise ToolCallCancelled(QCoreApplication.translate("AgentToolAgent", 'Запрос агенту отменён.'))
        if request.transient_images:
            dispatcher.validate_images()
        if request.messages is not None and (written := request.messages.take(handoff.policy)):
            conversation.append({"user_message": written})
        from .catalog_projection import compact_tool_catalog
        system = system_prefix + "\n" + _json(compact_tool_catalog(catalog))
        step_payload = handoff.payload
        if skill_turn is not None:
            # Refresh admission and body reads before every model call. Stored
            # observations never re-authorize a disabled or changed skill.
            system += "\n" + skill_turn.prompt_catalog()
            step_payload = {**handoff.payload, "selected_skill_instructions": skill_turn.selected_text()}
        response_format = _response_format(names)
        protocol_overhead = final_prompt_chars(system, "", response_format)
        prompt = _tool_prompt(step_payload, conversation)
        total_chars = final_prompt_chars(system, prompt, response_format)
        prompt_sizes.append(total_chars)
        tool_payload_sizes.append(len(prompt))
        protocol_overheads.append(protocol_overhead)
        progress(QCoreApplication.translate("AgentToolAgent", "Агент выбирает следующий шаг ({step}).").format(step=ledger.usage()["llm_calls"] + 1))
        response = ledger.invoke(llm_runtime, replace(
            invoke_request, system_prompt=system, user_prompt=prompt, response_format=response_format,
            stream=True, on_stream_delta=AgentAnswerStream(stream_delta_callback, tool_reply=True),
            client_request_id=f"agent-tool-{uuid.uuid4().hex}",
        ), should_stop=should_stop)
        responses.append(response)
        if should_stop and should_stop():
            raise ToolCallCancelled(QCoreApplication.translate("AgentToolAgent", 'Запрос агенту отменён.'))
        if request.transient_images:
            dispatcher.validate_images()
        if response.error_code:
            return result("failed", QCoreApplication.translate("AgentToolAgent", 'Поставщик модели не смог выполнить запрос. Изменения не применены.'),
                          code="agent.tool_provider_failed")
        if request.messages is not None:
            request.messages.accepted()
        try:
            choice = _parse_choice(response.text, names)
        except (ValueError, TypeError):
            return result("failed", QCoreApplication.translate("AgentToolAgent", 'Модель вернула неверный вызов инструмента. Изменения не применены.'),
                          code="agent.invalid_tool_response")
        if choice["type"] == "answer":
            if request.messages is not None and (written := request.messages.take(handoff.policy)):
                conversation += [{"unsent_answer": choice["answer"]}, {"user_message": written}]
                continue
            return result("completed", choice["answer"])
        kind, arguments = choice["tool"], choice["arguments"]
        title = next(item["title"] for item in catalog if item["name"] == kind)
        progress(QCoreApplication.translate("AgentToolAgent", "Агент вызывает {tool}.").format(tool=title))
        execution = dispatcher.invoke(kind, arguments)
        if execution.images:
            from .tool_images import tool_image_png
            from .transient_images import AgentImageError

            if not handoff.policy.allow_images or len(execution.images) != 1:
                raise AgentImageError("agent.images_disabled")
            dispatcher.validate_images()
            image = execution.images[0]
            manifest = dict(execution.payload.get("output") or {}).get("delivered_images")
            if not isinstance(manifest, dict) or manifest.get("items") != [image.reference()]:
                raise AgentImageError("agent.tool_image_manifest_invalid")
            image_path = Path(image_directory) / "tool-image.png"
            image_path.write_bytes(tool_image_png(image))
            invoke_request = replace(invoke_request, image_path=str(image_path), preserve_image_resolution=True)
            # The Custom runtime accepts one image. Replace its manifest together
            # with the pixels, retaining original-image references in task context.
            handoff.payload["delivered_images"] = deepcopy(manifest)
        observations.extend(getattr(execution, "observations", ()))
        omitted_observations += getattr(execution, "omitted_observations", 0)
        if getattr(execution, "catalog", None) is not None:
            catalog = execution.catalog
            names = {item["name"] for item in catalog}
        payload = redact_context_payload(dict(execution.payload), policy=handoff.policy).payload
        trace.append({"step": step + 1, "kind": kind, "status": payload.get("status"),
                      "error_code": payload.get("error_code", ""),
                      "total_count": dict(payload.get("output") or {}).get("total_count")})
        if payload.get("error_code") in {"agent.canvas.turn_stale", "agent.tool_owner_changed",
                                         "agent.cv.param_patch_stale", "agent.cv.preview_owner_changed",
                                         "agent.disabled", "agent.competence_disabled"}:
            return result("blocked", str(payload.get("message") or QCoreApplication.translate("AgentToolAgent", 'Запрос остановлен.')),
                          code=str(payload["error_code"]))
        if execution.proposed_actions:
            # No further LLM call can turn a preview into a claim of execution.
            return result("awaiting_confirmation", str(execution.payload["message"]), proposals=execution.proposed_actions,
                          code="agent.tool_action_prepared")
        conversation.append({"tool": kind, "arguments": redact_context_payload(arguments, policy=handoff.policy).payload,
                             "result": payload})
        step += 1


def _response_format(names: set[str]) -> dict[str, Any]:
    return {"type": "json_schema", "json_schema": {"name": "agent_tool_step", "strict": True,
        "schema": {"type": "object", "additionalProperties": False,
                   "properties": {"type": {"type": "string", "enum": ["tool", "answer"]},
                                  "tool": {"type": "string", "enum": ["", *sorted(names)]},
                                  "arguments": {"type": "string", "pattern": r"^\s*\{[\s\S]*\}\s*$"},
                                  "answer": {"type": "string"}},
                   "required": ["type", "tool", "arguments", "answer"]}}}


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _tool_prompt(context: dict, conversation: list) -> str:
    """Preserve the admitted task context and every observed tool result."""
    payload = {"task_context": deepcopy(context), "tool_conversation": deepcopy(conversation)}
    return _json(payload)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON property")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"Non-finite JSON constant: {value}")


def _parse_choice(text: str, names: set[str]) -> dict:
    if not isinstance(text, str):
        raise ValueError("Invalid tool reply type")
    choice = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    if not isinstance(choice, dict) or set(choice) != {"type", "tool", "arguments", "answer"}:
        raise ValueError("Invalid tool reply shape")
    if any(not isinstance(value, str) for value in choice.values()):
        raise TypeError("Tool reply fields must be strings")
    arguments = json.loads(choice["arguments"], object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    json.dumps(arguments, allow_nan=False)
    if choice["type"] == "answer":
        if choice["tool"] or arguments or not choice["answer"].strip():
            raise ValueError("Invalid final answer")
    elif choice["type"] != "tool" or choice["tool"] not in names:
        raise ValueError("Unknown tool")
    return {**choice, "arguments": arguments}
