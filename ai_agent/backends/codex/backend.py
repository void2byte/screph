"""Native Codex conversation execution; no custom LLM planning loop."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import re
import queue
import secrets
import time
import traceback

from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.service import connect

from ..contracts import CODEX
from ...chat.contracts import AgentChatResult
from ...chat.image_payload import prepare_image_payload
from ...chat.transient_images import approved_image_refs
from ...chat.llm_handoff import build_llm_handoff_payload
from ...chat.application_guidance import MCP_DOMAIN_GUIDANCE
from ...conversations.native_history import require_image_history_access
from ...redaction import redact_context_payload
from ...tools.service import AgentApplicationToolService
from .messages import error_answer
from llm.core.native_execution import NativeAgentExecution

logger = logging.getLogger(__name__)


def _cleanup_phase(request_id, stage, confirmed=None):
    identity = re.sub(r"[^a-zA-Z0-9_.:-]", "_", str(request_id)[:96])
    logger.info("agent.codex.cleanup request=%s stage=%s confirmed=%s", identity, stage, confirmed)


@contextmanager
def _logged_mcp_lease(server, request_id):
    try:
        with server:
            try:
                yield server
            finally:
                _cleanup_phase(request_id, "mcp_drain_started")
    finally:
        _cleanup_phase(request_id, "mcp_lifetime_returned")


INSTRUCTIONS = "You are the embedded Screph application agent using native Codex.\n" + MCP_DOMAIN_GUIDANCE + "\n" + (
    "Do not use filesystem, shell, external MCP servers, web browsing or account operations. "
    "Stop after preparing a proposal; Screph owns continuation under its captured policy."
)


class _AddedText:
    """What the person writes or withdraws during a turn, until the model has read it.

    Codex answers ``turn/steer`` once the text is queued. It becomes a ``userMessage`` item before the next
    request to the model, or when the turn ends without one. Calls the model made earlier still run meanwhile.
    """

    def __init__(self, messages):
        self.messages, self.queued, self.unanswered = messages, "", False

    def send(self, client, execution, policy, cancelled):
        if self.messages is None or self.queued or not (written := self.messages.take(policy)):
            return
        try:
            client.request("turn/steer", {"threadId": execution.thread_id, "expectedTurnId": execution.turn_id,
                                          "input": [{"type": "text", "text": written}]}, cancelled=cancelled)
        except CodexError:
            self.messages.refused()  # the turn has ended meanwhile; its last events say how
        else:
            self.queued = written

    def observe(self, method, payload):
        item = payload.get("item") or {}
        if method == "item/completed" and item.get("type") == "userMessage":
            if self.queued and any(part.get("text") == self.queued for part in item.get("content") or ()):
                self.queued, self.unanswered = "", True
                self.messages.accepted()
        elif method.startswith("item/"):
            self.unanswered = False

    def turn_ended(self):
        if self.queued or self.unanswered:
            self.messages.refused(also_accepted=self.unanswered)
        self.queued, self.unanswered = "", False


class CodexBackend:
    descriptor = CODEX

    def run(self, request, *, runtime, context=None, progress_callback=None,
            stream_delta_callback=None, usage_callback=None, should_stop=None, tool_dispatcher=None):
        from llm.core.codex_routes import reasoning_effort, resolve_route
        from ...settings_access import AIAgentSettingsAccess
        from ...tools.mcp_server import ApplicationMcpServer

        binding = request.backend_context
        if binding is None or binding.conversation is None:
            raise ValueError("Codex requires an application conversation binding")
        execution = NativeAgentExecution(should_stop, usage_callback)
        cancelled = execution.cancelled
        handoff = build_llm_handoff_payload(request)
        tools = AgentApplicationToolService(tool_dispatcher, policy=handoff.policy, should_stop=cancelled)
        result = dict(status="failed", answer="", proposed_actions=(), diagnostics={}, usage={}, metadata={})
        delivered_images = {}
        client = None
        try:
            with binding.conversation.lock(), ExitStack() as resources:
                route = resolve_route(runtime.settings_manager, source=binding.profile_id or "chatgpt",
                                      model_id=binding.model_id, cancelled=cancelled)
                model = route.model
                row = binding.conversation.read()
                from ..skill_scope import skill_project_path

                project = skill_project_path(request, context)
                scope_project = binding.conversation.project_scope_path(project)
                scope = sha256(json.dumps([str(route.home), route.identity, scope_project]).encode()).hexdigest()
                if row["scope"] and row["scope"] != scope:
                    raise CodexError("This conversation belongs to another account or project; open a new chat",
                                     code="conversation_scope_changed")
                require_image_history_access(row, request, handoff.policy, vision="image" in model.modalities)
                if request.transient_images:
                    tools.validate_images()
                image_path, manifest = resources.enter_context(prepare_image_payload(request, should_stop=cancelled))
                image_refs = approved_image_refs(request.as_dict()["attachment_context"]) if image_path else ()
                require_image_history_access(row, request, handoff.policy,
                                             vision="image" in model.modalities, new_images=bool(image_path))
                manifest = redact_context_payload(manifest, policy=handoff.policy).payload
                from runtime.agent_skills import SkillLibrary, task_kind_for_competence

                skills = SkillLibrary(runtime.settings_manager, project_path=project, backend="codex", agent="assistant",
                                      task_kind=task_kind_for_competence(request.invocation_context.get("competence", ""))).prepare_turn(
                    request.text, selected_paths=request.selected_skill_paths, should_stop=cancelled)
                resources.callback(skills.close)
                tools.skills = skills
                instructions = INSTRUCTIONS + "\n" + skills.prompt_catalog()
                skill_bytes = len(skills.selected_text().encode("utf-8"))
                mcp = resources.enter_context(_logged_mcp_lease(ApplicationMcpServer(tools), request.request_id))
                # Native history owns earlier messages. Send only the current
                # task, refreshed context and authoritative application receipts.
                prompt = {key: value for key, value in handoff.payload.items()
                          if key not in {"recent_messages", "session_summary", "task_memory"}}
                prompt["application_receipts"] = handoff.payload.get("task_memory", {}).get("decisions", [])
                if manifest:
                    prompt["delivered_images"] = manifest
                prompt_text = json.dumps(prompt, ensure_ascii=False)
                execution.admit(model=model.id, prompt=prompt_text, source=route.source,
                    startup_bytes=len(instructions.encode("utf-8")) + skill_bytes +
                                  len(json.dumps(tools.catalog, ensure_ascii=False).encode("utf-8")) +
                                  (8192 if image_path else 0), has_history=bool(row["native_thread_id"]),
                    native_thread_id=row["native_thread_id"])
                client = connect(**route.connect_arguments, role="agent", cancelled=cancelled)
                client.observe(execution.observe)
                mcp_name = "screph_" + secrets.token_hex(6) if route.inherit_user_config else "screph"
                params = {"model": model.id, "modelProvider": route.model_provider, "cwd": str(route.home / "work"),
                          "config": {"mcp_servers": {mcp_name: mcp.config}}, "baseInstructions": instructions}
                if row["native_thread_id"]:
                    method = "thread/resume"
                    params["threadId"] = row["native_thread_id"]
                else:
                    method = "thread/start"
                    params.update(ephemeral=False, allowProviderModelFallback=False, dynamicTools=[])
                with client.events() as events:
                    native = client.request(method, params, cancelled=cancelled)
                    tid = native["thread"]["id"]
                    execution.thread_id = tid
                    binding.conversation.bind_native(tid, scope, images=image_refs, project_path=project)
                    if native.get("model") != model.id:
                        raise CodexError("Codex changed the selected model", code="model_rerouted")
                    items = [{"type": "text", "text": prompt_text}]
                    items.extend(skills.native_inputs())
                    if image_path:
                        items.append({"type": "localImage", "path": image_path})
                    if cancelled():
                        raise CodexError("Native Agent dispatch cancelled", code="cancelled")
                    execution.dispatch()
                    turn = client.request("turn/start", {"threadId": tid, "input": items, "model": model.id,
                        "effort": reasoning_effort(
                            model, AIAgentSettingsAccess(runtime.settings_manager).codex_reasoning_effort()),
                        "clientUserMessageId": request.request_id}, cancelled=cancelled)["turn"]["id"]
                    delivered_images = manifest
                    execution.bind_turn(turn)
                    if request.messages is not None:
                        request.messages.accepted()
                    result = self._collect(request, client, events, tools, mcp, execution, model.id,
                                           cancelled, progress_callback, stream_delta_callback)
                    result["metadata"].update(backend="codex", connection=route.source,
                        native_thread_id=tid, native_turn_id=execution.turn_id, model_id=model.id)
                # Proposals are only delivered after precise native cleanup.
                _cleanup_phase(request.request_id, "native_cleanup_started")
                confirmed = client.close()
                _cleanup_phase(request.request_id, "native_cleanup_returned", confirmed)
                if not confirmed:
                    raise CodexError("Codex has not confirmed stopping this conversation", code="stop_unconfirmed")
        except Exception as exc:
            code = "cancelled" if should_stop and should_stop() else str(getattr(exc, "code", "agent.codex_failed"))
            if execution.ticket and execution.ticket.cancelled() and not (should_stop and should_stop()):
                code = "budget_exceeded"
            from runtime.agent_skills import SkillError
            result.update(status="cancelled" if code == "cancelled" else "blocked" if isinstance(exc, SkillError) else "failed", answer=error_answer(code),
                          proposed_actions=(), diagnostics={"code": code})
            if code == "agent.codex_failed":
                frames = traceback.extract_tb(exc.__traceback__)
                result["diagnostics"]["failure_type"] = type(exc).__name__
                if frames:
                    from pathlib import Path
                    result["diagnostics"]["failure_location"] = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}"
        finally:
            tools.close()
            if client is not None:
                try:
                    _cleanup_phase(request.request_id, "final_native_cleanup_started")
                    confirmed = client.close()
                    _cleanup_phase(request.request_id, "final_native_cleanup_returned", confirmed)
                    if not confirmed:
                        result.update(status="failed", answer=error_answer("stop_unconfirmed"), proposed_actions=(), diagnostics={"code": "stop_unconfirmed"})
                except CodexError:
                    result.update(status="failed", answer=error_answer("runtime_disconnected"), proposed_actions=(), diagnostics={"code": "runtime_disconnected"})
            if execution.ticket and execution.ticket.cancelled() and result["status"] in {"completed", "awaiting_confirmation"}:
                result.update(status="failed", answer=error_answer("budget_exceeded"), proposed_actions=(),
                              diagnostics={"code": "budget_exceeded"})
            result["metadata"].update(tool_calls=tools.calls, observations=tuple(tools.observations))
            if execution.latest_usage:
                result["usage"] = dict(execution.latest_usage)
            result["diagnostics"].update(backend="codex", native_thread_id=execution.thread_id,
                                        native_turn_id=execution.turn_id, tool_calls=tools.calls,
                                        delivered_images=delivered_images)
            _cleanup_phase(request.request_id, "ticket_finish_started")
            execution.finish(result, tools.calls)
            _cleanup_phase(request.request_id, "ticket_finish_returned")
        return AgentChatResult(request_id=request.request_id, session_id=request.session_id,
                                   created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), **result)

    def _collect(self, request, client, events, tools, mcp, execution, model, cancelled, progress, delta):
        messages, usage = {}, {}
        begun = ""  # ``turn/start`` answers before the turn can be steered
        added = _AddedText(request.messages)
        deadline = None
        if execution.ticket is not None:
            configured_timeout = float(getattr(
                getattr(getattr(execution.ticket, "budget", None), "limits", None),
                "native_request_seconds"))
            deadline = time.monotonic() + configured_timeout

        def consume(method, payload, *, reviewing=False):
            nonlocal usage, begun
            if payload.get("threadId") != execution.thread_id:
                return None
            if payload.get("turnId") not in (None, execution.turn_id):
                return None
            added.observe(method, payload)
            if method == "model/rerouted":
                raise CodexError("Codex rerouted the model", code="model_rerouted")
            if method == "item/agentMessage/delta":
                text = str(payload.get("delta") or "")
                if delta:
                    delta(text)
            elif method == "item/completed":
                item = payload.get("item") or {}
                if item.get("type") == "agentMessage":
                    if item.get("phase") == "commentary":
                        if progress:
                            progress(str(item.get("text") or ""))
                    else:
                        messages[(execution.turn_id, item["id"])] = str(item.get("text") or "")
                elif item.get("type") in {"commandExecution", "fileChange"}:
                    raise CodexError("Unexpected native execution in the application agent", code="unsupported_permission")
            elif method == "thread/tokenUsage/updated":
                usage = dict(execution.latest_usage)
            elif method == "turn/started":
                begun = payload["turn"]["id"]
            elif method == "turn/completed" and payload.get("turn", {}).get("id") == execution.turn_id:
                status = payload["turn"].get("status")
                added.turn_ended()
                if reviewing:
                    return status
                if status != "completed":
                    error = payload["turn"].get("error") or {}
                    info = error.get("codexErrorInfo")
                    error_code = info if isinstance(info, str) else next(iter(info or {}), "")
                    if status != "interrupted" and error_code in {"contextWindowExceeded", "context_length_exceeded", "context_window_exceeded"}:
                        raise CodexError("Codex model context window exceeded", code="context_window_exceeded")
                    raise CodexError("Codex task did not complete",
                                     code="cancelled" if status == "interrupted" else "native_turn_failed")
                return status
            return None

        while True:
            if execution.review_requested():
                review = execution.pause_for_review(client, events,
                    cancel_requested=execution.should_stop,
                    suspend_tools=mcp.suspend, resume_tools=mcp.resume)
                terminal = None
                for method, payload in review.events:
                    terminal = consume(method, payload, reviewing=True) or terminal
                if not review.continue_required:
                    if terminal == "completed":
                        return {"status": "completed", "answer": next(reversed(messages.values()), ""),
                                "proposed_actions": (), "usage": usage,
                                "diagnostics": {}, "metadata": {}}
                    raise CodexError("Codex task did not complete", code="native_turn_failed")
                execution.start_continuation(client, model=model)
                continue
            if cancelled and cancelled():
                raise CodexError("Codex task cancelled", code="cancelled")
            if not client.running:
                raise CodexError("Codex disconnected; reopen the conversation to resume", code="runtime_disconnected")
            if tools.proposals:
                return {"status": "awaiting_confirmation", "answer": tools.proposal_message,
                        "proposed_actions": tools.proposals, "usage": usage,
                        "diagnostics": {"code": "agent.tool_action_prepared"}, "metadata": {}}
            if deadline is not None and time.monotonic() >= deadline + execution.paused_seconds:
                raise CodexError("Codex task reached its time limit", code="timeout")
            if begun == execution.turn_id:
                added.send(client, execution, tools.policy, cancelled)
            try:
                method, payload = events.get(timeout=.1)
            except queue.Empty:
                continue
            if method in {"screph/overflow", "screph/disconnected"}:
                raise CodexError("Codex event delivery failed; reopen the conversation to resume",
                                 code=payload.get("code", "runtime_disconnected"))
            if method == "screph/serverRequest":
                # Agent tools use scoped MCP, never native shell/permission
                # escalation. Native questions use the same host-only response
                # boundary as MCP questions; closing releases the native request.
                raw = payload.get("params", {})
                if payload.get("method") == "item/tool/requestUserInput":
                    questions = []
                    for index, question in enumerate(raw.get("questions", [])[:3]):
                        row = {"id": f"question_{index + 1}", "question": str(question.get("question") or "")[:500]}
                        options = question.get("options") or []
                        if 2 <= len(options) <= 3:
                            row["options"] = [{"id": f"option_{i + 1}", "label": str(option.get("label") or "")[:100]}
                                              for i, option in enumerate(options)]
                        questions.append(row)
                    tools.invoke("agent.request_user_input", {"questions": questions})
                    if not tools.proposals:
                        raise CodexError("Native question could not be prepared", code="native_question_invalid")
                    return {"status": "awaiting_confirmation", "answer": tools.proposal_message,
                            "proposed_actions": tools.proposals, "usage": usage,
                            "diagnostics": {"code": "agent.tool_action_prepared"}, "metadata": {}}
                raise CodexError("Codex requested an unsupported native permission", code="unsupported_permission")
            if method == "account/updated":
                raise CodexError("Codex account changed during the task", code="conversation_scope_changed")
            if consume(method, payload) == "completed":
                return {"status": "completed", "answer": next(reversed(messages.values()), ""), "proposed_actions": (),
                        "usage": usage, "diagnostics": {}, "metadata": {}}
