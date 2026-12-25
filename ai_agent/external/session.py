"""Revocable external front door to the existing Agent task and tool owners."""

from __future__ import annotations

from base64 import b64encode
from dataclasses import replace
from pathlib import Path
import json
import logging
import re
from time import perf_counter
from threading import Event, Lock, Thread

from PySide6.QtCore import QObject, Qt, Signal, Slot

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.llm_handoff import build_llm_handoff_payload, handoff_policy_for_request
from ai_agent.chat.application_guidance import EXTERNAL_MCP_GUIDANCE
from ai_agent.chat.gui_call import GuiCall
from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ai_agent.chat.tool_session import ToolCallCancelled, ToolCallNotStarted, ToolCallUnfinished
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.redaction import redact_context_payload
from ai_agent.tools.mcp_server import _agent_tool_catalog
from ai_agent.tools.service import AgentApplicationToolService
from runtime.agent_hosts.mcp_server import (AuthenticatedLoopbackMcpServer, McpCall, McpClient, McpToolResult,
                                            McpToolSpec)
from . import change_queue
from .refusals import ControlRefusal, ended_task, explanation, refusal
from .server_instructions import TASK_MCP_INSTRUCTIONS

# These change nothing. ``screph_call`` depends on the risk of its action.
TASK_READ_TOOLS = frozenset({"screph_status", "screph_catalog", "screph_skills", "screph_context"})


def external_catalog():
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    return (*_agent_tool_catalog(),
        McpToolSpec("screph_context", "Read at task start and each new request_id: external-access instructions, shared Screph rules, selected skills, current context, receipts and approved images.", empty),
        McpToolSpec("screph_status", "Read task state after a proposal. Wait for Screph review/job completion before continuing.", empty),
        McpToolSpec("screph_finish", "Return the final answer to Screph after checking owner receipts; does not apply changes.",
            {"type": "object", "properties": {"answer": {"type": "string", "maxLength": 1048576}},
             "required": ["answer"], "additionalProperties": False}))


def _image_refusal(error):
    """An error result which names why an image of this turn cannot be delivered.

    The owner codes are fixed identifiers without owner data. The usual cause
    is that the frame shown on Canvas is no longer the one attached to the
    turn; the transport would otherwise hide it behind one generic failure.
    """
    code = str(error)
    if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+", code):
        code = "agent.image_unavailable"
    logging.getLogger(__name__).info("agent.external_image_refused code=%s", code)
    return McpToolResult([{"type": "text", "text": json.dumps({
        "status": "blocked", "error_code": code,
        "message": "An image attached to this turn can no longer be delivered: the frame shown on Canvas "
                   "changed, or image delivery is not allowed. No application change was made. Read "
                   "screph_status: when request_id is new and ready is true, read screph_context again; "
                   "otherwise finish this task and open a new one for the frame shown now.",
        **explanation(code)})}], is_error=True)


class _GuiRead(GuiCall):
    def __init__(self, generation, stopped):
        super().__init__(stopped)
        self.generation = generation


class ExternalAgentSession(QObject):
    """One explicitly opened task; no model, credentials or native history owner.

    HTTP workers call the same AgentToolDispatcher as embedded engines. Only Qt
    owns turn changes, review, task state and cancellation. Concurrent calls of
    one task are rejected, not queued for execution under a later turn's
    authority; a change waits for the changes of other agents in ``CHANGES``.
    """

    result = Signal(object)
    idle = Signal(str)
    opened = Signal(str)
    tool_observed = Signal(str, object)
    _completed = Signal(int, object)
    _status_requested = Signal(object)
    _open_failed = Signal()
    _bundle_ready = Signal(int)

    def __init__(self, runtime, *, status_provider, parent=None, activate_desktop=True, conversation=None):
        """``conversation``: the ``TaskConversation`` of a task which a connected agent has opened."""
        from ui_common.application_shutdown import application_shutdown_barrier
        barrier = application_shutdown_barrier()
        super().__init__(barrier)
        if parent is not None:
            parent.destroyed.connect(self.cancel)
        self.runtime = runtime
        self.activate_desktop = bool(activate_desktop)
        self.status_provider = status_provider
        self.conversation = conversation
        self.closed = Event()  # set by any thread; ``cancel`` releases the rest
        self._cancelling = False
        self._yielded = Event()
        self._call_lock = Lock()
        self._received = McpCall(McpClient())  # the call which holds the lock
        self._generation = 0
        self.waiting = False
        self.client_name = ""  # As the agent named itself on this connection; display only.
        self.request = None
        self.dispatcher = None
        self.service = None
        self.bundle = None
        self.server = None
        self._cleanup_thread = None
        self._launch_thread = None
        self._completed.connect(self._accept_result, Qt.ConnectionType.QueuedConnection)
        self._status_requested.connect(self._read_status, Qt.ConnectionType.QueuedConnection)
        self._open_failed.connect(self._report_open_failure, Qt.ConnectionType.QueuedConnection)
        self._bundle_ready.connect(self._activate_desktop, Qt.ConnectionType.QueuedConnection)
        barrier.retain(self, request_stop=self.cancel,
                       is_stopped=lambda: self.closed.is_set() and self._cleanup_thread is not None
                       and not self._cleanup_thread.is_alive())

    def begin_turn(self, request, context):
        if self.closed.is_set():
            raise ToolCallCancelled("agent.external_session_closed")
        # A prior proposal has finished its service call before publishing its
        # result. Cancelling its dispatcher invalidates unused preview tokens.
        if self.dispatcher is not None:
            self.dispatcher.cancel()
            self.dispatcher.deleteLater()
        if self.service is not None:
            self.service.close()
        create_tools = getattr(self.runtime, "create_tool_session", None)
        session = create_tools(request, context) if callable(create_tools) else None
        dispatcher = AgentToolDispatcher(
            session, stopped=self._stopped, admit=self._admit, start_within=change_queue.START_SECONDS,
            finish_within=change_queue.FINISH_SECONDS) if session is not None else None
        if dispatcher is not None:
            dispatcher.setParent(self)
        service = AgentApplicationToolService(dispatcher, policy=handoff_policy_for_request(request),
                                              should_stop=self.closed.is_set)
        from ai_agent.backends.skill_scope import skill_project_path
        self._skill_project = skill_project_path(request, context)
        self.request = request
        self.dispatcher, self.service = dispatcher, service
        self._generation += 1
        self._delivered_images = {}
        self._yielded.clear()
        self.waiting = True

    def open(self, root):
        self._launch_thread = Thread(target=self._open, args=(root,), name="screph-external-open", daemon=True)
        self._launch_thread.start()

    def _open(self, root):
        try:
            from .handoff import create_handoff_bundle
            if self.closed.is_set():
                return
            from .activity import external_agent_activity
            self.server = AuthenticatedLoopbackMcpServer(
                server_name="screph_external", catalog=external_catalog, call_tool=self._serve,
                instructions=TASK_MCP_INSTRUCTIONS,
                pass_call=True, client_signal=external_agent_activity().client_signal)
            self.server.__enter__()
            if self.closed.is_set():
                return
            # Context and images stay behind the revocable API. The task is the
            # exact explicit user input; credentials are never part of it.
            self.bundle = create_handoff_bundle(root, self.server.config, self.request.text,
                                                settings_manager=self.runtime.settings_manager)
            if self.closed.is_set():
                return
            self._bundle_ready.emit(self._generation)
        except Exception:
            self._open_failed.emit()

    @Slot(int)
    def _activate_desktop(self, generation):
        if self.closed.is_set() or generation != self._generation:
            return
        try:
            if self.activate_desktop:
                self.reopen_desktop()
            self.opened.emit(self.request.request_id)
        except Exception:
            self._report_open_failure()

    def reopen_desktop(self):
        """Repeat only URI activation for this existing lease; never submit a turn."""
        if (self.closed.is_set() or self.bundle is None
                or not self.bundle.connection_path.is_file() or not self.bundle.workspace.is_dir()):
            raise ToolCallCancelled("agent.external_handoff_unavailable")
        from runtime.agent_hosts.codex.desktop import open_workspace
        open_workspace(self.bundle.workspace, prompt=self.bundle.desktop_prompt)

    @Slot()
    def _report_open_failure(self):
        if self.closed.is_set():
            return
        from PySide6.QtCore import QCoreApplication
        self._accept_result(self._generation, AgentChatResult(self.request.request_id, self.request.session_id,
            "failed", answer=QCoreApplication.translate("AgentWorkspaceWindow",
                "Не удалось открыть подключение Codex. Проверьте установку Codex Desktop и готовность Python для автоматизации в зависимостях. Черновик сохранён."),
            diagnostics={"code": "agent.external_open_failed"}))
        self.cancel()

    def _stopped(self) -> str:
        """Why the call in progress must not start anything, as a refusal code."""
        return ("agent.control.task_inactive" if self.closed.is_set() else
                "agent.control.cancelled" if self._received.cancelled.is_set() else "")

    def _serve(self, name, arguments, received: McpCall):
        answer = self.call(name, arguments, received)
        return answer if self.conversation is None else self.conversation.marked(answer, received.client)

    def call(self, name, arguments, received: McpCall | None = None):
        received = received or McpCall(McpClient())
        from .activity import call_label, external_agent_activity
        external_agent_activity().record_call(call_label(name, arguments), received.client)
        if not self._call_lock.acquire(blocking=False):
            return {"status": "blocked", "error_code": "agent.external_call_busy",
                    "message": "A Screph call is still running. Read its result before another call."}
        try:
            self._received = received
            if self._stopped():
                raise ControlRefusal(self._stopped())
            if self.conversation is not None:
                self.conversation.require_leader(received.client)
            self.client_name = received.client.name or self.client_name
            if name != "screph_status" and not self._accepts_work():
                return self._yielded_state(self.service, self._generation)
            if not self._changes(name, arguments):
                return self._perform(name, arguments)
            with change_queue.CHANGES.turn(call_label(name, arguments), received.client.name, self._stopped) as turn:
                try:
                    return self._perform(name, arguments)
                except ToolCallUnfinished as exc:
                    turn.hold_until(exc.finished)
                    raise
        except ControlRefusal as exc:
            return refusal(str(exc), **exc.details)
        except ToolCallNotStarted:
            return refusal(self._stopped() or "agent.control.ui_busy")
        except ToolCallUnfinished:
            return refusal("agent.control.dispatch_timeout")
        except ToolCallCancelled:
            if self._stopped():
                return refusal(self._stopped())
            raise
        except Exception as exc:
            # The transport answers with one redacted failure; the reason stays in the log.
            logging.getLogger(__name__).warning(
                "agent.external_call_failed tool=%s error=%s", name, type(exc).__name__, exc_info=True)
            raise
        finally:
            self._call_lock.release()

    def _accepts_work(self) -> bool:
        return self.waiting and not self._yielded.is_set() and not self.service.proposals

    def _changes(self, name, arguments) -> bool:
        """Whether the call takes a turn among the changes of all agents."""
        if name == "screph_call":
            return not any(row["name"] == arguments["name"] and row["risk"] == "read_only"
                           for row in self.service.catalog)
        return name not in TASK_READ_TOOLS

    def _admit(self, tool):
        """GUI thread, right before a tool runs: the person could stop the agent while its call was on the way."""
        if self.conversation is not None and self._changes("screph_call", {"name": tool}):
            refused = self.conversation.change_refusal(self._received.client)
            if refused is not None:
                raise refused

    def _perform(self, name, arguments):
        # The turn is read here: a change has waited for its place meanwhile.
        service, request, generation = self.service, self.request, self._generation
        if name == "screph_status":
            return self._status(service, generation)
        if not self._accepts_work():
            return self._yielded_state(service, generation)
        if name == "screph_context":
            started = perf_counter()
            self._prepare_skills(service, request)
            try:
                output = self._context(service, request)
            except AgentImageError as exc:
                output = _image_refusal(exc)
            self.tool_observed.emit(request.request_id, {
                "tool": name, "status": "blocked" if output.is_error else "completed",
                "elapsed_ms": round((perf_counter() - started) * 1000),
                **({"error_code": json.loads(output.content[0]["text"])["error_code"]} if output.is_error
                   else {"image_ids": [item["id"] for item in self._delivered_images.get("items", ())]}),
            })
            return output
        if name == "screph_catalog":
            return service.describe_catalog()
        if name == "screph_skills":
            from runtime.agent_skills import SkillError
            self._prepare_skills(service, request)
            try:
                return service.read_skills(dict(arguments))
            except SkillError as exc:
                return {"status": "blocked", "error_code": "skills." + exc.code, "message": str(exc)}
        if name == "screph_finish":
            service._require_active()
            result = AgentChatResult(request.request_id, request.session_id, "completed",
                answer=str(arguments["answer"]), diagnostics={"delivered_images": self._delivered_images},
                metadata={"execution_identity": {"backend": "external"},
                                                           "observations": tuple(service.observations)})
            self._yielded.set()
            self._completed.emit(generation, result)
            return {"status": "completed", "message": "Answer returned to Screph. This is not an execution receipt."}
        if name != "screph_call":
            raise ValueError("agent.external_tool_unknown")
        started = perf_counter()
        tool = str(arguments["name"])
        admitted = any(row["name"] == tool for row in service.catalog)
        recorded = self.conversation is not None and admitted and self._changes(name, arguments)
        if recorded:
            self.conversation.begin_change(self._received.client)
        try:
            output = service.call_content(tool, dict(arguments["arguments"]))
        except AgentImageError as exc:
            output = _image_refusal(exc)
        except ToolCallUnfinished:
            if recorded:
                self.conversation.record_change(tool, "unknown")
            raise
        # Only compact receipt fields leave the worker. Never enqueue the MCP body or pixels.
        receipt = json.loads(output.content[0]["text"])
        image_id = arguments["arguments"].get("image_id") or arguments["arguments"].get("seed_image_id")
        images = {image.image_id for image in request.transient_images}
        placed = {}
        if admitted and receipt.get("status") == "applied":
            result_data = receipt.get("output") or {}
            if tool == "capture.snip_status" and result_data.get("state") == "completed":
                placed = result_data.get("receipt") or {}
            elif tool == "capture.frame_layout":
                placed = result_data
        self.tool_observed.emit(request.request_id, {
            "tool": tool if admitted else "screph_call",
            "status": receipt.get("status", ""), "error_code": receipt.get("error_code", ""),
            "elapsed_ms": round((perf_counter() - started) * 1000),
            **({"image_id": image_id} if isinstance(image_id, str) and image_id in images else {}),
            **({"placed_frame": {key: placed[key] for key in ("frame_ref", "clip_id", "frame_index")
                                 if key in placed}} if placed.get("frame_ref") else {}),
        })
        if service.proposals:
            result = AgentChatResult(request.request_id, request.session_id, "awaiting_confirmation",
                answer=service.proposal_message, proposed_actions=service.proposals,
                diagnostics={"code": "agent.tool_action_prepared", "delivered_images": self._delivered_images},
                metadata={"execution_identity": {"backend": "external"}, "observations": tuple(service.observations)})
            self._yielded.set()
            self._completed.emit(generation, result)
        elif recorded:  # Of a proposed action the window tells after the decision.
            self.conversation.record_change(tool, receipt.get("status", ""))
        return output

    def _yielded_state(self, service, generation):
        """The turn waits for the host or the person, unless the task has already ended."""
        try:
            task = self._status(service, generation).get("task") or {}
        except ControlRefusal:
            if self._stopped():
                raise
            task = {}  # The GUI is busy: nothing is known beyond the yielded turn.
        return ended_task(task, in_dialogue=self.conversation is not None) or {
            "status": "awaiting_review", "message": "Read screph_status; Screph owns review and continuation."}

    def _prepare_skills(self, service, request):
        if service.skills is None:
            from runtime.agent_skills import SkillLibrary, task_kind_for_competence
            service.skills = SkillLibrary(self.runtime.settings_manager,
                project_path=self._skill_project, backend="codex", agent="assistant",
                task_kind=task_kind_for_competence(request.invocation_context.get("competence", ""))).prepare_turn(
                    request.text, selected_paths=request.selected_skill_paths, should_stop=self.closed.is_set)
            service._require_active()

    def _context(self, service, request):
        service._require_active()
        payload = build_llm_handoff_payload(request).payload
        payload["application_instructions"] = EXTERNAL_MCP_GUIDANCE
        payload["skills"] = service.skills.prompt_catalog()
        payload["selected_skill_instructions"] = service.skills.selected_text()
        from ai_agent.chat.image_payload import prepare_image_payload
        attachment = request.as_dict()["attachment_context"]
        prior = {item["id"]: item["sha256"] for item in self._delivered_images.get("items", ())}
        if prior:
            attachment["image_refs"] = [{**ref, "expected_sha256": prior.get(ref.get("id"), "")}
                                         for ref in attachment.get("image_refs", ())]
            request = replace(request, attachment_context=attachment)
        if request.transient_images:
            service.validate_images()
        with prepare_image_payload(request, should_stop=self.closed.is_set) as (image_path, manifest):
            manifest = redact_context_payload(manifest, policy=service.policy).payload
            self._delivered_images = manifest
            payload["delivered_images"] = manifest
            content = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, allow_nan=False)}]
            if image_path:
                content.append({"type": "image", "data": b64encode(Path(image_path).read_bytes()).decode("ascii"),
                                "mimeType": "image/png"})
        if request.transient_images:
            service.validate_images()
        service._require_active()
        return McpToolResult(content)

    def _status(self, service, generation):
        call = _GuiRead(generation, self._stopped)
        self._status_requested.emit(call)
        change_queue.finish_on_gui(call, self._stopped)
        if self.closed.is_set():
            raise ControlRefusal("agent.control.task_inactive")
        if call.error is not None:
            raise call.error
        if generation != self._generation or call.result is None:
            return {"status": "turn_changed", "message": "Read screph_status again for the current turn."}
        return redact_context_payload(call.result, policy=service.policy).payload

    @Slot(object)
    def _read_status(self, call):
        if not call.start():
            return
        try:
            if call.generation == self._generation:
                task = self.status_provider()
                ended = ended_task(task, in_dialogue=self.conversation is not None)
                call.result = {"session_id": self.request.session_id, "request_id": self.request.request_id,
                               "ready": self.waiting and not self.closed.is_set(), "task": task,
                               **{key: ended[key] for key in ("message", "next") if key in ended}}
        except Exception as exc:
            call.error = exc
        finally:
            call.finish()

    @Slot(int, object)
    def _accept_result(self, generation, result):
        if self.closed.is_set() or generation != self._generation or not self.waiting:
            return
        self.waiting = False
        self.result.emit(result)
        self.idle.emit(result.request_id)

    def request_stop(self):
        """Any thread: no further call starts. ``cancel`` follows in the GUI thread."""
        self.closed.set()

    def cancel(self):
        if self._cancelling:
            return
        self._cancelling = True
        self.closed.set()
        self.waiting = False
        if self.dispatcher is not None:
            try:
                self.dispatcher.cancel()
            except Exception:
                # A domain cancellation failure must not leave the external
                # server/descriptor alive or retain the shutdown barrier forever.
                logging.getLogger(__name__).error("agent.external_dispatcher_cancel_failed")
        # The GUI must not wait for an HTTP callback which is awaiting the GUI.
        # Revoke first; retain the cleanup until MCP has drained its callbacks.
        def cleanup():
            try:
                if self._launch_thread is not None:
                    self._launch_thread.join()
                if self.bundle is not None:
                    self.bundle.remove_connection()
            finally:
                try:
                    if self.server is not None:
                        self.server.__exit__()
                finally:
                    if self.service is not None:
                        self.service.close()
        self._cleanup_thread = Thread(target=cleanup, name="screph-external-cleanup", daemon=True)
        from ui_common.application_shutdown import application_shutdown_barrier
        barrier = application_shutdown_barrier()
        self._cleanup_thread.start()
        from PySide6.QtCore import QTimer
        def drained():
            if self._cleanup_thread.is_alive():
                QTimer.singleShot(25, self, drained)
            else:
                barrier.release(self)
                self.deleteLater()
        QTimer.singleShot(25, self, drained)
