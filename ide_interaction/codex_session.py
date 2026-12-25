"""Managed native coding turns using a scoped connection to the shared Codex host.

This owner observes Codex writes/results; it does not claim to enforce the
task's path allow-list on arbitrary shell commands. Usage is provider-reported,
and interruption is best effort rather than an account billing cap.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import queue
import stat
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from runtime.agent_hosts.codex.rpc import CodexRpcClient
from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, general_stop, stopped_text
from llm.core.errors import LLMCancelledError, LLMError, LLMTimeoutError
from llm.core.native_execution import NativeAgentExecution
from runtime.dependencies import codex
from .codex_context import code_project_overrides
from .codex_workspace_check import verify_coding_workspace

_sessions = {}
_registry_lock = threading.RLock()


def sessions():
    with _registry_lock:
        return tuple(_sessions.values())


def stop_all():
    owned = sessions()
    for session in owned:
        session.stop()
    for session in owned:
        session.join(4)


atexit.register(stop_all)


def require_agents_allowed():
    if general_stop().active():
        raise codex.CodexRuntimeError(stopped_text(), ALL_STOPPED)


def resolve_coding_model(settings):
    return resolve_coding_route(settings).model.id


def resolve_coding_route(settings, model="", *, cancelled=None):
    from llm.core.codex_routes import resolve_route
    from runtime.agent_hosts.codex.settings import selected_source

    return resolve_route(settings, source=selected_source(settings),
        model_id=model or str(settings.get_setting("codex_cli.model", "") or "").strip(), cancelled=cancelled)


class CodexSession:
    def __init__(self, *, workspace, settings, model, preparation, claimed, prompt,
                 cancelled=None, on_usage=None, on_delta=None, timeout=900,
                 client_factory=CodexRpcClient, approve=None, ticket=None, before_turn=lambda: None, route=None,
                 admit_on_start=None):
        self.workspace = Path(workspace).resolve(strict=True)
        self.settings, self.model = settings, model
        from runtime.agent_hosts.codex.permission_policy import capture_permission_policy
        self.permission_policy = capture_permission_policy(settings)
        self.route = route
        self.preparation, self.claimed, self.prompt = preparation, claimed, prompt
        self._owns_terminal = claimed is not None
        self._cancelled, self._on_usage, self._on_delta = cancelled, on_usage, on_delta
        self._factory, self._approve, self.timeout = client_factory, approve, timeout
        self._ticket = ticket
        self._execution = NativeAgentExecution(self._external_cancelled,
                                               feature="codegen", ticket=ticket)
        self._before_turn = before_turn
        self._admit_on_start = admit_on_start
        self._approval_answered = False
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._done = threading.Event()
        self._thread = None
        self._response = queue.Queue(maxsize=1)
        self.state = {"status": "starting", "model": model, "thread_id": "", "turn_id": "",
                      "permission_mode": self.permission_policy.mode,
                      "sandbox": None, "workspace_check": None,
                      "usage": None, "message": "", "changes": [], "approval": None,
                      "error_code": "", "result": "", "tool_count": 0}
        self.error = None
        self._accepted = False
        self._primary_file = str(preparation.intent.task.target.get("primary_file") or "")
        self._primary_before = self._primary_snapshot()

    @property
    def done(self):
        return self._done.is_set()

    def snapshot(self):
        with self._lock:
            return json.loads(json.dumps(self.state))

    def _update(self, **values):
        with self._lock:
            self.state.update(values)

    def start(self, *, wait_until_ready=True):
        key = str(self.workspace).casefold()
        if self._thread is not None or self.done:
            raise RuntimeError("A coding session can only be started once")
        if self.state["status"] == "draft":
            require_agents_allowed()  # The draft stays for the person to start it after the lift.
        try:
            with _registry_lock:
                if key in _sessions and _sessions[key] is not self and not _sessions[key].done:
                    raise codex.CodexRuntimeError("Codex is already working in this workspace", "coding_session_active")
                # Keep a bounded set of completed sessions for the status UI.
                for old_key in tuple(_sessions):
                    if len(_sessions) < 32:
                        break
                    if _sessions[old_key].done:
                        del _sessions[old_key]
                _sessions[key] = self
            self._thread = threading.Thread(target=self._run, name="screph-codex-coding", daemon=True)
            self._update(status="starting", message="")
            self._thread.start()
        except Exception as exc:
            self.error = exc
            self._update(status="failed", error_code=getattr(exc, "code", "coding_start_failed"), message=str(exc)[:1024])
            try:
                self._fail_owned_attempt()
            finally:
                self._finalize(False)
            raise
        if not wait_until_ready:
            return self
        if not self._ready.wait(75):
            self.stop()
            raise LLMTimeoutError("Native coding turn did not acknowledge startup")
        if self.error is not None and not self._accepted:
            raise self.error
        return self

    def stop(self):
        self._stop.set()
        if self._thread is None and self.state["status"] == "draft" and not self.done:
            self._update(status="cancelled", message="Draft cancelled before dispatch")
            self._fail_owned_attempt()
            self._finalize(False)

    def stage(self):
        """Retain a verified task for an explicit UI Start; never contact a model."""
        if self._thread is not None or self.done:
            raise RuntimeError("A coding session can only be staged once")
        try:
            key = str(self.workspace).casefold()
            with _registry_lock:
                if key in _sessions and not _sessions[key].done:
                    raise codex.CodexRuntimeError("Codex already owns this workspace", "coding_session_active")
                for old_key in tuple(_sessions):
                    if len(_sessions) < 32:
                        break
                    if _sessions[old_key].done:
                        del _sessions[old_key]
                if len(_sessions) >= 32:
                    raise codex.CodexRuntimeError("Too many coding drafts", "coding_session_limit")
                _sessions[key] = self
            self._update(status="draft", message=self.prompt)
        except Exception as exc:
            self.error = exc
            self._update(status="failed", error_code=getattr(exc, "code", "coding_stage_failed"), message=str(exc)[:1024])
            try:
                self._fail_owned_attempt()
            finally:
                self._finalize(False)
            raise
        return self

    def join(self, timeout=None):
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join(timeout)

    def answer_approval(self, approved, *, request_id, thread_id, turn_id):
        with self._lock:
            pending = self.state["approval"]
            if (pending is None or self._approval_answered or self._external_cancelled()
                    or pending["request_id"] != request_id
                    or pending["thread_id"] != thread_id or pending["turn_id"] != turn_id):
                return False
            self._approval_answered = True
            self._response.put_nowait((request_id, thread_id, turn_id, bool(approved)))
            return True

    def _checkpoint(self, deadline):
        if self._external_cancelled() or (self._ticket and self._ticket.cancelled()):
            raise LLMCancelledError()
        if time.monotonic() >= deadline + self._execution.paused_seconds:
            raise LLMTimeoutError("Native coding session deadline reached")

    def _external_cancelled(self):
        return bool(self._stop.is_set() or general_stop().active() or (self._cancelled and self._cancelled()))

    def _native_tools_quiescent(self, client, timeout):
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            if self._external_cancelled():
                raise LLMCancelledError()
            result = client.request("thread/backgroundTerminals/list", {
                "threadId": self.state["thread_id"],
            }, cancelled=self._external_cancelled)
            if not (result.get("data") or ()):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)

    def _evidence(self, kind, summary):
        store = self.preparation.control_store
        store.record_external_evidence(delivery_id=self.preparation.intent.delivery.delivery_id,
            kind=kind, producer="screph/codex-session", strength="runtime", summary=summary,
            transport_request_id=self.state["turn_id"])

    def _permission(self, client, message, deadline):
        method, params = message["method"], message["params"]
        if params.get("threadId") != self.state["thread_id"] or params.get("turnId") != self.state["turn_id"]:
            raise LLMError("Uncorrelated Codex permission request", code="protocol_error")
        allowed = {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}
        if method not in allowed:
            # Unsupported dynamic tools, permission extensions and interactive
            # forms cannot be silently approved by a filesystem coding adapter.
            raise LLMError("Codex requested an unsupported interactive tool", code="unsupported_capability")
        approval = {"method": method, "request_id": message["request_id"],
            "thread_id": self.state["thread_id"], "turn_id": self.state["turn_id"], "command": json.dumps(
            {k: params[k] for k in ("command", "cwd", "reason", "grantRoot") if k in params},
            ensure_ascii=False)[:4096]}
        with self._lock:
            while not self._response.empty():
                self._response.get_nowait()
            self._approval_answered = False
            self.state.update(status="waiting_approval", approval=approval)
        try:
            if self._approve is not None:
                approved = bool(self._approve(approval))
            else:
                while True:
                    self._checkpoint(deadline)
                    try:
                        request_id, thread_id, turn_id, approved = self._response.get(timeout=0.1)
                        if (request_id != approval["request_id"] or thread_id != approval["thread_id"]
                                or turn_id != approval["turn_id"]):
                            raise LLMError("Uncorrelated Codex approval response", code="protocol_error")
                        break
                    except queue.Empty:
                        continue
            self._checkpoint(deadline)
            client.respond(message["request_id"], {"decision": "accept" if approved else "decline"})
            if not approved:
                raise LLMError("Codex action was declined; the coding session stopped without retrying it",
                               code="coding_permission_declined")
        finally:
            self._update(status="running", approval=None)

    def _run(self):
        store, delivery_id = self.preparation.control_store, self.preparation.intent.delivery.delivery_id
        client = None
        committed = False
        deadline = time.monotonic() + self.timeout
        try:
            with ExitStack() as resources:
                self._checkpoint(deadline)
                self._before_turn()
                if self.claimed is None:
                    self.claimed = store.claim_delivery(delivery_id, lease_owner=f"codex_cli:{delivery_id}")
                    self._owns_terminal = True
                store.assert_dispatch_lease(self.claimed)
                if self._admit_on_start is not None:
                    self._ticket = self._admit_on_start()
                    self._admit_on_start = None
                    self._execution = NativeAgentExecution(self._external_cancelled, feature="codegen", ticket=self._ticket)
                if self.route:
                    connection = self.route.connect_arguments
                else:
                    from runtime.agent_hosts.codex.account_profile import selected_account_profile
                    profile = selected_account_profile(self.settings)
                    connection = {"executable": codex.selected_executable(self.settings), "home": profile.home,
                                  "inherit_user_config": profile.inherit_user_config}
                from runtime.agent_hosts.codex.service import connect
                client = connect(**connection, role="coding",
                                 client_factory=self._factory, cancelled=lambda: self._checkpoint(deadline))
                resources.callback(self._close_client, client)
                client.claim_workspace(self.workspace)
                client.observe(self._execution.observe)
                with client.events() as events:
                    thread = client.request("thread/start", {
                        "model": self.model, "modelProvider": self.route.model_provider if self.route else "openai", "cwd": str(self.workspace),
                        "sandbox": self.permission_policy.sandbox, "approvalPolicy": self.permission_policy.approval_policy, "approvalsReviewer": "user",
                        "allowProviderModelFallback": False, "dynamicTools": [],
                        "config": code_project_overrides(self.workspace),
                    }, cancelled=lambda: self._checkpoint(deadline))
                    self._update(thread_id=thread["thread"]["id"])
                    self._execution.thread_id = self.state["thread_id"]
                    if thread.get("model") != self.model:
                        raise LLMError("Codex changed the requested coding model", code="model_not_allowed")
                    sandbox = thread.get("sandbox")
                    if not isinstance(sandbox, dict) or sandbox.get("type") != self.permission_policy.sandbox_type:
                        raise LLMError("Codex did not grant the requested coding permission mode. Check the selected runtime before sending a coding task.",
                                       code="coding_workspace_unavailable")
                    if not self.permission_policy.full_access:
                        sandbox = {**sandbox, "writableRoots": list(dict.fromkeys([
                            *sandbox.get("writableRoots", []), str(self.workspace)]))}
                    self._update(sandbox=sandbox)
                    self._update(workspace_check=verify_coding_workspace(client, self.workspace, sandbox,
                        checkpoint=lambda: self._checkpoint(deadline)))
                    self._checkpoint(deadline)
                    self._before_turn()
                    store.assert_dispatch_lease(self.claimed)
                    if self._ticket:
                        self._ticket.mark_dispatched()
                    self._execution.dispatch()
                    turn = client.request("turn/start", {"threadId": self.state["thread_id"],
                        "sandboxPolicy": sandbox, "approvalPolicy": self.permission_policy.approval_policy,
                        "model": self.model, "input": [{"type": "text", "text": self.prompt}]})
                    self._update(turn_id=turn["turn"]["id"], status="running")
                    self._execution.bind_turn(self.state["turn_id"])
                    identity = {"thread_id": self.state["thread_id"], "turn_id": self.state["turn_id"], "model": self.model,
                                "connection": self.route.source if self.route else "chatgpt",
                                "permission_mode": self.permission_policy.mode}
                    store.add_evidence(claimed=self.claimed, kind="turn_started", producer="screph/codex-session",
                                       strength="runtime", summary=identity)
                    store.complete_attempt(self.claimed, delivery_state="running", transport_request_id=self.state["turn_id"])
                    committed = True
                    self._accepted = True
                    self._ready.set()
                    self._consume(client, events, deadline)
                    self._evidence("turn_completed", {**identity, "status": self.state["status"]})
        except BaseException as exc:
            self.error = exc
            self._update(status="cancelled" if getattr(exc, "code", "") == "cancelled" else "failed",
                         error_code=str(getattr(exc, "code", "coding_session_failed")), message=str(exc)[:1024])
            if not committed:
                self._fail_owned_attempt()
        finally:
            self._finalize(committed)

    def _fail_owned_attempt(self):
        store = self.preparation.control_store
        if self.claimed is None:
            self._owns_terminal = store.cancel_pending_delivery(self.preparation.intent.delivery.delivery_id)
        else:
            store.fail_attempt(self.claimed, error_code=self.state["error_code"] or "cancelled",
                               error_message=self.state["message"], retryable=False)

    def _close_client(self, client):
        # The shared host retains the workspace lock until this turn and every
        # background writer are stopped. A window never owns process shutdown.
        if not client.close():
            self._update(status="failed", error_code="stop_unconfirmed",
                         message="Codex cleanup is pending; the workspace remains locked.")

    def _finalize(self, committed):
        from .agent_handoff_v2.receipts import export_delivery_receipt
        store, delivery_id = self.preparation.control_store, self.preparation.intent.delivery.delivery_id
        try:
            if not self._owns_terminal:
                return
            report = self.snapshot()
            report.pop("approval", None)
            report["success"] = report["status"] == "completed"
            report["workspace_changes"] = self._primary_change(report)
            store.record_agent_result(delivery_id=delivery_id, completion_status=report["status"],
                                      result_observability="runtime", result=report)
            if committed:
                self._evidence("result_collected", {"status": report["status"], "usage": report["usage"]})
            export_delivery_receipt(store, delivery_id)
        except Exception as exc:
            self.error = self.error or exc
            self._update(status="failed", error_code="session_receipt_failed")
        finally:
            try:
                if self._ticket:
                    self._ticket.finish(self.snapshot())
            finally:
                self._done.set()
                self._ready.set()

    def _primary_snapshot(self):
        """Hash only the task's bounded primary file inside the coding workspace."""
        relative = Path(self._primary_file)
        if (not self._primary_file or relative.is_absolute()
                or ".." in relative.parts):
            return None
        candidate = self.workspace / relative
        current = self.workspace
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                return None
        try:
            path = candidate.resolve(strict=False)
            if not path.is_relative_to(self.workspace):
                return None
            info = candidate.stat()
        except FileNotFoundError:
            return {"path": str(path), "exists": False, "sha256": ""}
        except OSError:
            return None
        reparse = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
        if (not stat.S_ISREG(info.st_mode) or info.st_size > 16 * 1024 * 1024
                or (reparse and int(getattr(info, "st_file_attributes", 0) or 0) & reparse)):
            return None
        try:
            with candidate.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                finished = os.fstat(stream.fileno())
            current_info = candidate.stat()
        except OSError:
            return None
        identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
        if (candidate.is_symlink() or identity(info) != identity(opened)
                or identity(opened) != identity(finished)
                or identity(finished) != identity(current_info)):
            return None
        return {"path": str(path), "exists": True, "sha256": digest}

    def _primary_change(self, report):
        before = self._primary_before
        after = self._primary_snapshot()
        if before is None or after is None or before == after:
            return []
        primary = Path(after["path"])
        events = report.get("changes") or ()
        event_observed = any((self.workspace / Path(value)).resolve(strict=False) == primary
                             for value in events)
        return [{"path": str(primary), "change_status": "observed_changed",
                 "before_exists": before["exists"], "before_sha256": before["sha256"],
                 "after_exists": after["exists"], "after_sha256": after["sha256"],
                 "file_change_event_observed": event_observed}]

    def _consume(self, client, events, deadline):
        def consume(method, payload, *, reviewing=False):
            if method == "screph/serverRequest":
                if not reviewing:
                    self._permission(client, payload, deadline)
                return None
            if method == "account/updated":
                raise LLMError("Coding account changed", code="account_changed")
            if payload.get("threadId") != self.state["thread_id"]:
                return None
            if payload.get("turnId") not in (None, self.state["turn_id"]):
                return None
            if method == "model/rerouted":
                raise LLMError("Coding model was rerouted", code="model_not_allowed")
            if method == "thread/tokenUsage/updated":
                usage = self._execution.latest_usage
                if usage.get("usage_complete"):
                    public = {"inputTokens": usage["prompt_tokens"],
                              "outputTokens": usage["completion_tokens"],
                              "totalTokens": usage["total_tokens"]}
                    self._update(usage=public)
                    if self._on_usage:
                        self._on_usage(dict(public))
            elif method == "item/agentMessage/delta":
                delta = str(payload.get("delta") or "")
                self._update(message=(self.state["message"] + delta).encode("utf-8")[-8192:].decode("utf-8", errors="ignore"))
                if self._on_delta:
                    self._on_delta(delta)
            elif method == "item/completed":
                item = payload.get("item") or {}
                if item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                    self._update(result=str(item.get("text") or "").encode("utf-8")[:16384].decode("utf-8", errors="ignore"))
                if item.get("type") in {"commandExecution", "fileChange"}:
                    count = self.state["tool_count"] + 1
                    self._update(tool_count=count)
                    if count > 64:
                        raise LLMError("Native coding tool limit reached", code="coding_tool_limit")
                if item.get("type") == "fileChange":
                    paths = self._bounded_paths(change.get("path") for change in item.get("changes", []))
                    self._update(changes=self._bounded_paths((*self.state["changes"], *paths)))
                    self._evidence("change_observed", {"paths": paths, "observation": "Codex fileChange event"})
            elif method == "turn/completed":
                turn = payload.get("turn") or {}
                if turn.get("id") != self.state["turn_id"]:
                    return None
                status = turn.get("status")
                if reviewing:
                    return status
                if status == "interrupted":
                    raise LLMCancelledError()
                if status != "completed":
                    from llm.core.chatgpt_runtime import _turn_error
                    raise _turn_error(turn.get("error") or {})
                self._update(status="completed")
                return status
            return None

        while True:
            if self._execution.review_requested():
                review = self._execution.pause_for_review(
                    client, events, cancel_requested=self._external_cancelled,
                    suspend_tools=lambda timeout: self._native_tools_quiescent(client, timeout))
                terminal = None
                for method, payload in review.events:
                    terminal = consume(method, payload, reviewing=True) or terminal
                if not review.continue_required:
                    if terminal == "completed":
                        self._update(status="completed")
                        return
                    raise LLMError("Native coding turn did not complete", code="native_turn_failed")
                turn_id = self._execution.start_continuation(client, model=self.model,
                    extra_params={"sandboxPolicy": self.state["sandbox"],
                                  "approvalPolicy": self.permission_policy.approval_policy})
                self._update(turn_id=turn_id, status="running")
                identity = {"thread_id": self.state["thread_id"], "turn_id": turn_id,
                            "model": self.model,
                            "connection": self.route.source if self.route else "chatgpt"}
                self.preparation.control_store.add_evidence(
                    claimed=self.claimed, kind="turn_started",
                    producer="screph/codex-session", strength="runtime", summary=identity)
                continue
            self._checkpoint(deadline)
            if not client.running:
                raise LLMError("Native Codex disconnected", code="runtime_disconnected")
            try:
                method, payload = events.get(timeout=0.1)
            except queue.Empty:
                continue
            if consume(method, payload) == "completed":
                return

    @staticmethod
    def _bounded_paths(paths):
        result, size = [], 0
        for value in paths:
            path = str(value or "")[:1024]
            if path in result:
                continue
            size += len(path.encode("utf-8"))
            if size > 8192 or len(result) >= 128:
                break
            result.append(path)
        return result
