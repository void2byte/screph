"""Map a stateless Screph inference request onto an ephemeral Codex turn."""

from __future__ import annotations

import queue
import time

from .chatgpt import CHATGPT_ROLES, ChatGPTAccountService
from .contracts import LLMInvokeRequest, LLMInvokeResponse, LLMProfile, LLMUsage
from .execution_policy import governed_request
from .image_inputs import image_input_paths
from .errors import (
    LLMAuthError, LLMCancelledError, LLMError, LLMModelNotAllowedError,
    LLMRateLimitError, LLMTimeoutError,
)


def invoke_chatgpt(service: ChatGPTAccountService, request: LLMInvokeRequest,
                   profile: LLMProfile, model_id: str) -> LLMInvokeResponse:
    with governed_request(request, profile, model_id) as (bounded, ticket):
        with service.use_runtime():
            with service.conversation(cancelled=bounded.cancel_requested) as client:
                result = _invoke_chatgpt(service, bounded, profile, model_id, client)
        if ticket is not None:
            ticket.complete(result)
        return result


def _invoke_chatgpt(service: ChatGPTAccountService, request: LLMInvokeRequest,
                    profile: LLMProfile, model_id: str, client) -> LLMInvokeResponse:
    if request.feature not in CHATGPT_ROLES:
        raise LLMModelNotAllowedError("ChatGPT account inference is not supported for this role.")
    if request.allow_tool_calls_passthrough:
        raise LLMError("ChatGPT LLM inference does not execute tools.", code="unsupported_capability")
    cancelled = request.cancel_requested
    state = service.require_account(cancelled=cancelled)
    model = next((item for item in state.models if item.id == model_id), None)
    if model is None:
        raise LLMModelNotAllowedError("The selected model is not available to this ChatGPT account.")
    if (request.image_path or request.image_paths) and "image" not in model.modalities:
        raise LLMModelNotAllowedError("The selected ChatGPT model does not accept images.")
    paths = image_input_paths(request)
    input_items = [{"type": "text", "text": request.user_prompt}]
    for path in paths:
        input_items.append({"type": "localImage", "path": str(path)})
    schema = _output_schema(request.response_format)
    warnings = []
    if request.temperature is not None or request.max_tokens is not None:
        warnings.append("ChatGPT/Codex controls generation parameters; API temperature/max_tokens do not apply.")
    started = time.monotonic()
    deadline = started + (request.timeout_seconds or profile.timeout_seconds)
    thread_id = ""
    turn_id = ""
    usage = LLMUsage()
    messages: dict[str, str] = {}
    delta_size = 0
    try:
        with client.events() as events:
            thread = client.request("thread/start", {
                "model": model_id, "modelProvider": "openai", "ephemeral": True,
                "cwd": str(service.home / "work"), "sandbox": "read-only",
                "approvalPolicy": "never", "approvalsReviewer": "user",
                "environments": [], "dynamicTools": [],
                "baseInstructions": request.system_prompt or "Answer the user's request using only the supplied input.",
                "developerInstructions": (
                    "Return the requested response content using the supplied input and output schema. "
                    "Do not invoke Codex's native tools. If the supplied application protocol requests "
                    "a tool selection as JSON, emit that JSON as your response: the application owns "
                    "execution and supplies results in a later inference request."
                ),
                "allowProviderModelFallback": False,
            }, cancelled=cancelled)
            thread_id = thread["thread"]["id"]
            if thread.get("model") != model_id:
                raise LLMModelNotAllowedError("Codex changed the requested model.")
            params = {"threadId": thread_id, "input": input_items, "model": model_id,
                      "environments": [], "approvalPolicy": "never"}
            if schema is not None:
                params["outputSchema"] = schema
            if request.client_request_id:
                params["clientUserMessageId"] = request.client_request_id
            # Once submitted, obtain the turn identity even if cancellation arrives.
            turn = client.request("turn/start", params)
            turn_id = turn["turn"]["id"]
            while True:
                if cancelled and cancelled():
                    raise LLMCancelledError()
                if time.monotonic() >= deadline:
                    raise LLMTimeoutError("ChatGPT model request timed out.")
                if not client.running:
                    raise LLMError("Codex disconnected during generation.", code="runtime_disconnected")
                try:
                    method, payload = events.get(timeout=0.1)
                except queue.Empty:
                    continue
                if method in {"screph/overflow", "screph/disconnected"}:
                    raise LLMError("Codex event delivery failed.", code=payload.get("code", "runtime_disconnected"))
                if method == "account/updated":
                    raise LLMAuthError("ChatGPT account changed during generation.")
                if method == "screph/toolRejected" and payload.get("threadId") in (None, thread_id):
                    raise LLMError("Codex requested a tool in an inference-only turn.", code="unsupported_capability")
                if payload.get("threadId") != thread_id:
                    continue
                if method == "screph/toolRejected":
                    raise LLMError("Codex requested a tool in an inference-only turn.", code="unsupported_capability")
                if method == "model/rerouted":
                    raise LLMModelNotAllowedError("Codex rerouted the requested model; select an available model explicitly.")
                if payload.get("turnId") not in (None, turn_id):
                    continue
                if method == "item/agentMessage/delta":
                    delta = str(payload.get("delta") or "")
                    delta_size += len(delta)
                    if delta_size > 4 * 1024 * 1024:
                        raise LLMError("ChatGPT response is too large.", code="response_too_large")
                    if request.stream and request.on_stream_delta:
                        request.on_stream_delta(delta)
                elif method == "item/completed":
                    item = payload.get("item") or {}
                    if item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                        messages[str(item["id"])] = str(item.get("text") or "")
                    elif item.get("type") in {"commandExecution", "fileChange", "mcpToolCall", "dynamicToolCall"}:
                        raise LLMError("Unexpected tool activity in ChatGPT inference.", code="unsupported_capability")
                elif method == "thread/tokenUsage/updated":
                    total = (payload.get("tokenUsage") or {}).get("total") or {}
                    usage = LLMUsage(prompt_tokens=int(total.get("inputTokens") or 0),
                                     completion_tokens=int(total.get("outputTokens") or 0),
                                     total_tokens=int(total.get("totalTokens") or 0),
                                     cache_read_tokens=int(total.get("cachedInputTokens") or 0),
                                     cache_write_tokens=int(total.get("cacheWriteInputTokens") or 0))
                    if request.on_usage:
                        request.on_usage(usage)
                elif method == "turn/completed":
                    completed = payload.get("turn") or {}
                    if completed.get("id") != turn_id:
                        continue
                    if completed.get("status") == "interrupted":
                        raise LLMCancelledError()
                    if completed.get("status") != "completed":
                        raise _turn_error(completed.get("error") or {})
                    break
            text = "\n".join(messages.values())
            if not text:
                raise LLMError("ChatGPT returned no answer.", code="empty_response")
            return LLMInvokeResponse(text=text, profile_id=profile.id, model=model_id, usage=usage,
                                     cost_usd=None, image_sent=bool(paths),
                                     latency_ms=int((time.monotonic() - started) * 1000),
                                     request_id=turn_id, warnings=tuple(warnings))
    except BaseException:
        if thread_id and turn_id and client.running:
            try:
                client.request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id}, timeout=2)
            except LLMError:
                pass  # The scoped conversation owner retains uncertain work until cleanup.
        elif thread_id and not turn_id:
            # Do not leave a submitted turn running when its response was lost.
            pass  # Closing this lease reconciles its own turn without stopping the host.
        raise
    finally:
        if thread_id and client.running:
            try:
                client.request("thread/unsubscribe", {"threadId": thread_id}, timeout=2)
            except LLMError:
                pass  # The scoped conversation owner retains uncertain work until cleanup.


def _output_schema(response_format: dict | None) -> dict | None:
    if not response_format or response_format.get("type") == "text":
        return None
    if response_format.get("type") == "json_schema":
        schema = (response_format.get("json_schema") or {}).get("schema")
        if isinstance(schema, dict):
            return schema
    raise LLMError("ChatGPT requires an explicit JSON schema for structured output.", code="unsupported_capability")


def _turn_error(error: dict) -> LLMError:
    info = error.get("codexErrorInfo")
    code = info if isinstance(info, str) else next(iter(info or {}), "provider_error")
    if code in {"contextWindowExceeded", "context_length_exceeded", "context_window_exceeded"}:
        return LLMError("The selected model's context window was exceeded.", code="context_window_exceeded")
    if code == "usageLimitExceeded":
        return LLMRateLimitError("ChatGPT account usage limit reached.")
    if code in {"unauthorized", "authError"}:
        return LLMAuthError("ChatGPT sign-in must be renewed.")
    return LLMError("ChatGPT generation failed.", code="codex_turn_failed")
