"""Authenticated local broker; application effects execute on the GUI thread."""
from __future__ import annotations

from dataclasses import dataclass
from collections import OrderedDict, deque
from copy import deepcopy
import hashlib
import json
import logging
import os
from pathlib import Path
import re
from threading import Event, Lock, Thread
import time
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, Signal, Slot, QTimer

from ai_agent.chat.gui_call import GuiCall
from ai_agent.chat.task_grant import DEFAULT_TASK_MODE
from ai_agent.conversations.message_log import MessageRefused
from ai_agent.conversations.service import conversation_service
from . import change_queue, refusals
from .connection import write_connection, remove_connection
from .control_catalog import VCS_READS, WITHOUT_ACCESS, changes_application, control_catalog
from .control_tasks import (ControlledTaskRecord, MAX_ARCHIVED_TASK_RECEIPTS, MAX_CONTROL_TASKS,
                            archived_receipt, evictable, terminal_receipt)
from .message_tools import INBOX, REPLY, RESOLVE, MessageTools, marked, refusal as message_refusal
from .server_instructions import APPLICATION_MCP_INSTRUCTIONS
from .task_conversation import TaskConversation, leader_last_seen
from ..settings_access import AIAgentSettingsAccess
from project_core.locking import LockUnavailableError
from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, general_stop
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpCall, McpClient
from ui_common.agents_stop import agents_stop_port

logger = logging.getLogger(__name__)

# These name a task, and a task is driven by the client which leads its conversation.
_TASK_TOOLS = frozenset({
    "screph_app_task_tool", "screph_app_task_status", "screph_app_cancel_task", "screph_app_close_task"})
# Starting new work is refused while the application closes.
_NEW_WORK_TOOLS = frozenset({
    "screph_app_open_document", "screph_app_new_document", "screph_app_open_task",
    "screph_app_task_tool", "screph_app_open_code_context", "screph_app_show_projects",
})


class _GuiCall(GuiCall):
    """A tool by its name, or ``run``: a step of a call which goes on in its worker."""

    def __init__(self, name, arguments, client=McpClient(), stopped=None, *, run=None):
        super().__init__(stopped)
        self.name, self.arguments, self.client, self.run = name, arguments, client, run


class _Halt:
    """``stopped`` as the event which ends a waiting call."""

    def __init__(self, stopped):
        self._stopped = stopped

    def is_set(self):
        return bool(self._stopped())


@dataclass(frozen=True)
class _TaskAdmission:
    """The GUI thread lets a task open. Its conversation is a file, so the worker finds it next."""

    task_id: str
    key: tuple[str, str]  # the session of the client and the key of its call
    digest: str
    coding_scope: Any


@dataclass(frozen=True)
class _TaskWindow:
    surface: str
    owner: Any
    runtime: Any
    window: Any


# Project branch operations (Selector persistence ``project_vcs``). Reads run on
# the MCP worker; mutations run as document operations on their own thread.
# These rewrite project files: the project must not be this instance's document.
_VCS_RELEASE_REQUIRED = frozenset({"merge", "resolve", "abort_merge"})
_VCS_REQUIRED_ARGUMENTS = {"preview_merge": "ref", "merge": "ref", "commit": "message"}
_READ_OPERATION = "Read screph_app_document_operation_status until state is completed."
_VCS_RELEASE_HINT = ("Save the project, finish its task (screph_app_close_task after a terminal status), "
                     "release it with screph_app_new_document, then repeat. Reopen the result afterwards "
                     "with screph_app_inspect_project and screph_app_open_document.")


@dataclass(frozen=True)
class _VcsRead:
    operation: str
    arguments: dict
    document_path: str
    document_dirty: bool


def _open_arguments(args):
    return {"surface": "selector", "output_root": "", "mode": DEFAULT_TASK_MODE, **args}


class ApplicationControl(QObject):
    """The broker of one Screph process for any number of external agents.

    An MCP worker carries each call: a stop needs no GUI thread, a read enters
    it beside a running change, a change first waits for its turn in ``CHANGES``.
    """

    requested = Signal(object)
    _stop_requested = Signal()
    _access_switched = Signal()
    _file_read = Signal(object)

    def __init__(self, application, directory, *, start_transport=True):
        super().__init__(application)
        self.application = application
        self.directory = Path(directory).resolve(strict=True)
        if self.directory.is_symlink() or any(path.name != "launch.log" for path in self.directory.iterdir()):
            raise ValueError("agent.control.new_empty_directory_required")
        self.instance_id = uuid4().hex
        self.ui_ready = False
        self.closed = Event()
        self._access_was_closed = self._access_closed()
        # (monotonic time, status()) as the GUI thread last saw it; replaced whole.
        self._last_status = (0.0, {})
        self._clients = {}  # by session: whom this access has seen
        self._tasks = {}
        # Tasks which a worker has stopped and the GUI thread has not cancelled yet.
        self._stops = deque()
        self._opening_task = False
        # Evicted terminal receipts, oldest first; their keys stay idempotent.
        self._archived_tasks = OrderedDict()
        self._keys = {}
        self._code_context_receipts = {}
        self._windows: list[_TaskWindow] = []
        self._refreshing_tasks = False
        self._task_close_timer = QTimer(self)
        self._task_close_timer.setInterval(25)
        self._task_close_timer.timeout.connect(self._refresh_tasks)
        self._document_owner = None
        self._shutdown_requested_at = None
        self._shutdown_outcome = ""
        self._document_operations = OrderedDict()
        self._pending_document_operation = None
        # Finished project-VCS outcomes from worker threads; merged on the GUI thread.
        self._vcs_results_lock = Lock()
        self._vcs_results = {}
        # The thread which reads the file of the pending open_document operation.
        self._reader = None
        self._cleanup = None
        self._cleanup_drained = False
        self._transport_lock = Lock()
        self._transport_starting = False
        self._transport_ready = Event()
        self.descriptor = self.directory / "connection.json"
        self.metadata = self.directory / "application.json"
        self.requested.connect(self._dispatch, Qt.ConnectionType.QueuedConnection)
        self._stop_requested.connect(self._apply_stops, Qt.ConnectionType.QueuedConnection)
        self._file_read.connect(self._open_read_file, Qt.ConnectionType.QueuedConnection)
        self._observe_status()  # A client may call before the event loop runs.
        from .activity import external_agent_activity
        self._conversations = conversation_service()
        self._conversations.connected = external_agent_activity().connected
        self._conversations.subscribe(self._conversation_changed)
        from .codex_wake import CodexWake
        self._codex_wake = CodexWake(self._conversations, self.instance_id, self._closed_to,
                                     getattr(application, "settings_manager", None))
        agents_stop_port().changed.connect(self._follow_general_stop)
        if general_stop().active():
            self._follow_general_stop()  # The program which was told of the stop may have ended at once.
        self._messages = MessageTools(self._conversations, self._run_on_gui)
        self.server = None
        if start_transport:
            try:
                self.start_transport()
                self._write_metadata()
            except BaseException:
                if self.server is not None:
                    self.server.__exit__()
                remove_connection(self.descriptor)
                raise
        external_agent_activity().access_changed.connect(self._access_changed)
        self._access_switched.connect(external_agent_activity().access_changed, Qt.ConnectionType.QueuedConnection)
        from ui_common.application_shutdown import application_shutdown_barrier
        self.barrier = application_shutdown_barrier()
        # The broker observes the shutdown itself. With an application that
        # finalizes it, it outlives the event loop and closes as the last step
        # of the final teardown, so an agent can read and answer every
        # close-time dialog (also those raised by tray/window cleanup).
        finalized = bool(getattr(application, "finalizes_agent_control", False))
        self.barrier.retain(self, request_stop=self.close,
            is_stopped=lambda: self.cleanup_complete, stops_after_exit=finalized)
        if not finalized:
            # Hosts without an ordered finalization close the broker here.
            application.app.aboutToQuit.connect(self.close)

    def start_transport(self):
        """Worker-safe startup port; never reads or writes a Qt owner.

        UI onboarding constructs the QObject on the GUI thread, then starts
        HTTP through this port. CLI bootstrap keeps its synchronous startup
        before the event loop. Stop can arrive before or during either path.
        """
        with self._transport_lock:
            if self.closed.is_set():
                self._transport_ready.set()
                return
            if self._transport_starting:
                raise RuntimeError("agent.control.transport_already_started")
            self._transport_starting = True
        try:
            from .discovery import publish_catalog
            self.server = AuthenticatedLoopbackMcpServer(
                server_name="screph_application", catalog=control_catalog, call_tool=self.call,
                instructions=APPLICATION_MCP_INSTRUCTIONS,
                pass_call=True, client_signal=self._client_signal)
            self.server.__enter__()
            if not self.closed.is_set():
                write_connection(self.descriptor, self.server.config)
                publish_catalog(self.directory, APPLICATION_MCP_INSTRUCTIONS, control_catalog())
        except BaseException:
            if self.server is not None:
                self.server.__exit__()
            remove_connection(self.descriptor)
            raise
        finally:
            self._transport_ready.set()

    def _client_signal(self, client, kind):
        """Server thread. A late signal must not bring back a client which ``close`` has reported gone."""
        from .activity import external_agent_activity
        with self._transport_lock:
            if not self.closed.is_set():
                self._clients[client.session] = client
                external_agent_activity().client_signal(client, kind)

    def status(self):
        from settings_core.issues import get_settings_issue_reporter
        from ui_common.agent_dialogs import dialog_registry
        from ai_agent.adapters.dialogs import input_safety_notification
        issues = [{"key": item.key, "reason": item.reason,
                   "severity": str(getattr(item.severity, "value", item.severity))}
                  for item in get_settings_issue_reporter().issues()]
        registry = dialog_registry()
        dialogs = registry.compact_snapshot() if registry is not None else {"available": False, "dialogs": [], "count": 0}
        shutdown = self._shutdown_state(dialogs)
        self._collect_vcs_results()
        status = "shutting_down" if shutdown else "ready" if self.ui_ready else "starting"
        outcome = {} if shutdown or not self._shutdown_outcome else {"last_shutdown": self._shutdown_outcome}
        return {"status": status, "ui_ready": self.ui_ready, **({"shutdown": shutdown} if shutdown else {}),
                **outcome,
                "instance_id": self.instance_id, "pid": os.getpid(), "discovery_version": 1,
                "descriptor": str(self.descriptor), "control_dir": str(self.directory),
                "recommended_next": ["screph_app_instructions", "screph_app_skills"],
                "task_count": len(self._tasks), "task_limit": MAX_CONTROL_TASKS,
                "archived_task_count": len(self._archived_tasks),
                "settings_issues": issues, "application_dialogs": dialogs,
                "input_safety": input_safety_notification(),
                **({"all_agents_stopped": refusals.explanation(ALL_STOPPED)} if general_stop().active() else {}),
                "document_operations": [{key: row.get(key) for key in
                    ("operation_id", "kind", "state", "status", "committed", "error_code")}
                    for row in self._document_operations.values()]}

    def _shutdown_state(self, dialogs):
        """A requested exit stays observable until the process is gone.

        Closing windows may stop at a modal question (for example a failed
        autosave). Exit then waits for that answer; the client reads and
        answers it with the ordinary dialog tools instead of assuming exit.
        """
        barrier = getattr(self, "barrier", None)
        quitting = bool(barrier is not None and (barrier.quitting or barrier.quit_admission_in_progress))
        if self._shutdown_requested_at is None:
            if not quitting:
                return None
            # Exit started elsewhere (Close of the last window, tray Quit).
            self._shutdown_requested_at = time.monotonic()
            self._shutdown_outcome = ""
        elapsed = time.monotonic() - self._shutdown_requested_at
        if (not quitting and getattr(self.application, "exit_pending", True) is False
                and elapsed > 2.0):
            # A window declined the exit (for example "Stay in the application").
            self._shutdown_requested_at = None
            self._shutdown_outcome = "declined"
            return None
        blocking = [{"dialog_id": row["dialog_id"], "revision": row["revision"], "title": row["title"],
                     "human_only": row["human_only"]}
                    for row in dialogs.get("dialogs", ()) if row.get("modal")]
        human_only = any(row["human_only"] for row in blocking)
        return {"requested_seconds_ago": round(elapsed, 1),
                "phase": "waiting_for_dialog" if blocking else "closing",
                "blocking_dialogs": blocking,
                "next": ("Wait: only the person at the computer answers the blocking human_only dialog."
                         if human_only else
                         "Answer the blocking dialog with screph_app_dialog_inspect and "
                         "screph_app_dialog_respond; exit continues after it closes."
                         if blocking else "Read screph_app_status until the connection disappears.")}

    def mark_ready(self):
        self.ui_ready = True
        self._write_metadata()

    def _write_metadata(self):
        temporary = self.metadata.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._shown_status(self._observed_status()), indent=2), encoding="utf-8")
        temporary.replace(self.metadata)

    def _observed_status(self):
        """The state now; workers answer with it while the GUI thread is busy."""
        state = self.status()
        self._last_status = (time.monotonic(), state)
        return state

    def _shown_status(self, state):
        """Any thread: what agents see of it. With the access closed: that windows wait, but not what they say."""
        if "application_dialogs" not in state or not self._access_closed():
            return state
        dialogs = state["application_dialogs"]
        rows = [{"modal": row["modal"], "human_only": row["human_only"]} for row in dialogs["dialogs"]]
        shown = {**state, "application_dialogs": {
            "available": dialogs["available"], "count": dialogs["count"], "dialogs": rows}}
        if state.get("shutdown", {}).get("blocking_dialogs"):
            shown["shutdown"] = {**state["shutdown"], "blocking_dialogs": [row for row in rows if row["modal"]],
                                 "next": "Wait: only the person at the computer answers the blocking dialog."}
        return shown

    def _observe_status(self):
        try:
            self._observed_status()
        except Exception:  # An older state is no reason to fail the work it follows.
            logger.warning("agent.control.status_not_observed", exc_info=True)

    def call(self, name, arguments, received: McpCall | None = None):
        """MCP worker thread: one tool call of one client. Its answer also tells whether the person waits."""
        received = received or McpCall(McpClient())
        if received.client.session:
            self._clients[received.client.session] = received.client
        if self._access_closed() != self._access_was_closed:
            # Another Screph with the same settings file has switched it, and nobody was told of that here.
            self._access_was_closed = not self._access_was_closed
            self._access_switched.emit()
        answer = self._answer(name, arguments, received)
        if name in {"screph_app_open_task", "screph_app_task_tool", INBOX, REPLY,
                    "screph_app_inspect_document", "screph_app_open_document", "screph_app_inspect_project"}:
            self._codex_wake.observe(name, arguments, received.client, answer,
                                     self._conversation_of(arguments.get("task_id")))
        return answer if name == INBOX else marked(
            answer, self._conversations, received.client, self._conversation_of(arguments.get("task_id")))

    def _access_closed(self):
        """Any thread: whether the person has closed Screph to connected agents."""
        settings = getattr(self.application, "settings_manager", None)  # None while the program starts.
        return settings is not None and not AIAgentSettingsAccess(settings).connected_agents_enabled()

    @Slot()
    def _access_changed(self):
        self._access_was_closed = self._access_closed()
        if self._closed_to() == "agent.connected_agents_disabled":
            self._conversations.post_stop_working()

    def _closed_to(self, name=""):
        """Any thread: why this tool, or without a name any change, does not begin any more, as a refusal code."""
        return ("agent.control.closed" if self.closed.is_set() else
                "agent.connected_agents_disabled" if name not in WITHOUT_ACCESS and self._access_closed() else "")

    def _answer(self, name, arguments, received: McpCall):
        from .activity import call_label, external_agent_activity
        operation, client = call_label(name, arguments), received.client
        changes = changes_application(name, arguments)
        # An answer to a window can carry out a change; the view of an ended task may still be closed.
        works = changes and name != "screph_app_close_task" or name == "screph_app_dialog_respond"

        def stopped():
            return self._closed_to(name) or (
                "agent.control.cancelled" if received.cancelled.is_set() else
                ALL_STOPPED if works and general_stop().active() else "")

        if name != "screph_app_task_tool" and not (name == INBOX and arguments.get("notify") is True):
            # The session records its own calls. Background notifications are not user activity.
            external_agent_activity().record_call(operation, client)
        if name == "screph_app_input_emergency_stop":
            from automation_runtime import request_input_emergency_stop
            return {"status": "stop_requested", "safety": request_input_emergency_stop(
                arguments.get("reason", "external_operator_stop")).to_dict()}
        try:
            if code := self._closed_to(name):
                raise refusals.ControlRefusal(code)
            if name in (INBOX, REPLY, RESOLVE):
                answer = self._messages.call(name, arguments, McpCall(client, received.call_id, _Halt(stopped)))
                if isinstance(answer, dict) and answer.get("events") == [] and (code := self._closed_to(name)):
                    raise refusals.ControlRefusal(code)  # It was waiting for a message meanwhile.
                return answer
            if name in _TASK_TOOLS:
                self._require_leader(client, self._conversation_of(arguments["task_id"]))
            elif name == "screph_app_open_task":  # Whose dialogue it is matters more than what runs now.
                opened = self._keys.get((client.session, arguments["idempotency_key"]))
                self._require_leader(client, self._conversation_of(opened[0]) if opened else (
                    arguments.get("conversation_id") or arguments.get("message_id", "").rpartition("-")[0]))
            if name == "screph_app_cancel_task":
                return self._stop_task(arguments["task_id"])
            if name == "screph_app_status":
                return self._shown_status(self._status_or_snapshot(client, stopped))
            if not changes:
                return self._perform(name, arguments, received, stopped)
            with change_queue.CHANGES.turn(operation, client.name, stopped) as turn:
                return self._perform(name, arguments, received, stopped, turn)
        except refusals.ControlRefusal as exc:
            seen = (leader_last_seen(self._conversations, exc.details["conversation_id"])
                    if str(exc) == "agent.control.conversation_in_use" else {})
            return refusals.refusal(str(exc), **exc.details, **seen)
        except LockUnavailableError:
            return refusals.refusal("agent.control.busy", **refusals.held_file())
        except Exception as exc:
            # The transport answers with one general failure; the reason stays in the log.
            logger.warning("agent.control.call_failed tool=%s error=%s", name, type(exc).__name__, exc_info=True)
            raise

    def _conversation_of(self, task_id):
        """The conversation of a task, live or archived; "" when there is no such task."""
        record = self._tasks.get(task_id)
        if record is not None:
            return record.conversation_id
        return self._archived_tasks.get(task_id, {}).get("conversation_id", "")

    def _require_leader(self, client, conversation_id):
        if not conversation_id:
            return  # The tool itself says that there is no such task.
        try:
            self._conversations.use(client, conversation_id)
        except MessageRefused as refused:
            if refused.code != "conversation_unknown":  # The dialogue was deleted, its receipts are still here.
                raise message_refusal(refused) from refused

    def _perform(self, name, arguments, received, stopped, turn=None):
        if name in {"screph_app_code_instances", "screph_app_code_request_shutdown"}:
            # This route uses only the optional-feature RPC client and
            # immutable references, never Qt owners. Keep subprocess/file
            # IO on the MCP callback worker, outside the GUI dispatcher.
            return self._execute_code_control(name, dict(arguments))
        result = self._on_gui(name, arguments, received.client, stopped, turn)
        if isinstance(result, dict):
            return result
        if self.closed.is_set():
            raise refusals.ControlRefusal("agent.control.closed")
        if isinstance(result, _TaskAdmission):
            return self._open_task(result, arguments, received.client, stopped, turn)
        # The GUI thread supplied only what the rest needs. Task tools need that
        # thread again; files, git and project JSON must not occupy it.
        if isinstance(result, AuthenticatedLoopbackMcpServer):
            from .control_task_bridge import call_task
            return call_task(result, arguments["tool"], arguments["arguments"], received)
        if name in {"screph_app_list_projects", "screph_app_inspect_project"}:
            from screen_selector.selector.project_io.library import ProjectLibrary
            if isinstance(result, ProjectLibrary):
                if name == "screph_app_list_projects":
                    return result.list_projects(**arguments)
                return result.inspect_project(**arguments)
        if isinstance(result, _VcsRead):
            return self._read_project_vcs(result)
        if name == "screph_app_skills":
            from runtime.agent_skills.builtin_access import BuiltinSkillAccess
            from runtime.agent_skills.models import SkillError
            if isinstance(result, BuiltinSkillAccess):
                try:
                    return result.call(**arguments)
                except SkillError as exc:
                    return {"status": "blocked", "error_code": "skills." + exc.code}
        return result

    def _on_gui(self, name, arguments, client, stopped, turn=None, *, finish_within=None):
        call = _GuiCall(name, dict(arguments), client, stopped)
        self.requested.emit(call)
        change_queue.finish_on_gui(call, stopped, turn, finish_within=finish_within)
        return call.result

    def _run_on_gui(self, step, stopped=None, turn=None):
        """Worker thread: ``step`` in the GUI thread. A failure comes back as ``ControlRefusal``."""
        stopped = stopped or (lambda: "agent.control.closed" if self.closed.is_set() else "")
        call = _GuiCall("", {}, stopped=stopped, run=step)
        self.requested.emit(call)
        change_queue.finish_on_gui(call, stopped, turn)
        if call.error is not None:
            raise refusals.ControlRefusal(call.result["error_code"], **refusals.details(call.error))
        return call.result

    def _status_or_snapshot(self, client, stopped):
        try:
            return self._on_gui("screph_app_status", {}, client, stopped,
                                finish_within=change_queue.START_SECONDS)
        except refusals.ControlRefusal:
            if stopped():
                raise
        from ai_agent.adapters.dialogs import input_safety_notification
        observed_at, state = self._last_status
        running = change_queue.CHANGES.running()
        return {**state, "ui_busy": True, "snapshot_age_seconds": round(time.monotonic() - observed_at, 1),
                "input_safety": input_safety_notification(), **({"running_change": running} if running else {})}

    def _stop_task(self, task_id):
        """The mark is set in this thread; the GUI thread then cancels the task."""
        record = self._tasks.get(task_id)
        if record is None:
            archived = self._archived_tasks.get(task_id)
            if archived is None:
                raise refusals.ControlRefusal("agent.control.task_unknown")
            return deepcopy(archived)
        identity = {"control_task_id": task_id, "instance_id": self.instance_id}
        window = record.window  # Read before terminal: a receipt precedes the loss of the view.
        if record.terminal is not None:
            return {**deepcopy(record.terminal), **identity}
        self._stop(task_id, window)
        return {**refusals.stop_requested(), **identity}

    def _stop(self, task_id, window):
        window.request_controlled_stop()
        self._stops.append(task_id)
        self._stop_requested.emit()

    def _conversation_changed(self, conversation_id):
        """Any thread, while the change is written: the person may have ended a task in the conversation."""
        for task_id, record in tuple(self._tasks.items()):
            window = record.window  # Read before terminal: a receipt precedes the loss of the view.
            if (record.conversation_id == conversation_id and record.terminal is None and not self.closed.is_set()
                    and not self._conversations.task_open(task_id)):
                self._stop(task_id, window)

    @Slot()
    def _follow_general_stop(self):
        """The stop already refuses every change by itself; here the tasks end and the dialogues learn of it."""
        if general_stop().active():
            for task_id, record in tuple(self._tasks.items()):
                if self._active(record):
                    self._stop(task_id, record.window)
        self._conversations.post(self._conversations.follow_general_stop)
        self._observe_status()

    @Slot()
    def _apply_stops(self):
        if not self._stops or self._opening_task or self.closed.is_set():
            return  # _start_task repeats this when the task is complete; close() cancels every task.
        while self._stops:
            record = self._tasks.get(self._stops.popleft())
            if record is not None and self._active(record):
                record.window.cancel_controlled_task()
        self._refresh_tasks()
        self._observe_status()

    @Slot(object)
    def _dispatch(self, call):
        """GUI thread, also inside the event loop of a window which a running change opened."""
        if not call.start():
            return
        try:
            call.result = (call.run() if call.run is not None else
                           self._execute(call.name, call.arguments, client=call.client))
        except Exception as exc:
            logger.exception("agent.control.operation_failed")
            code = str(exc)
            safe_code = code if re.fullmatch(r"(?:agent\.control|document|dialogs)\.[a-z0-9_.]+", code) else "agent.control.operation_failed"
            call.error = exc
            call.result = refusals.refusal(safe_code, **refusals.details(exc))
        finally:
            call.finish()
        if call.name != "screph_app_status":
            self._observe_status()

    def _selector(self):
        window = self.application.tray_app.selector_window
        if window is None:
            window = self.application.tray_app.show_selector_window()
        if window is None:
            raise ValueError("agent.control.selector_unavailable")
        return window

    def _document(self):
        from screen_selector.selector.application.document_access import DocumentAccess
        window = self._selector()
        if self._document_owner is None or self._document_owner[0] is not window:
            self._document_owner = (window, DocumentAccess(window))
        return self._document_owner[1]

    def _exiting(self):
        barrier = getattr(self, "barrier", None)
        return bool(self._shutdown_requested_at is not None or (barrier is not None and (
            barrier.quitting or barrier.quit_admission_in_progress)))

    def _execute(self, name, args, *, client=McpClient()):
        self._refresh_tasks()
        self._collect_vcs_results()
        if name in _NEW_WORK_TOOLS and self._exiting():
            # While the application closes only observation, dialogs, cancel
            # and input safety stay available; nothing new may start.
            raise ValueError("agent.control.shutting_down")
        if name == "screph_app_status":
            return self._observed_status()
        if name == "screph_app_instructions":
            from ai_agent.chat.application_guidance import EXTERNAL_MCP_GUIDANCE
            return {"role": "external_mcp_client", "instructions": APPLICATION_MCP_INSTRUCTIONS + "\n\n" + EXTERNAL_MCP_GUIDANCE}
        if name == "screph_app_input_safety":
            from ai_agent.adapters.dialogs import input_safety_snapshot
            return input_safety_snapshot()
        if name.startswith("screph_app_dialog"):
            from ui_common.agent_dialogs import dialog_registry
            registry = dialog_registry()
            if registry is None:
                raise ValueError("agent.control.dialog_registry_unavailable")
            if name == "screph_app_dialogs":
                from ai_agent.adapters.dialogs import input_safety_notification
                return {**registry.list_dialogs(), "input_safety": input_safety_notification()}
            if name == "screph_app_dialog_inspect":
                return registry.inspect_dialog(**args)
            if name == "screph_app_dialog_respond":
                return registry.respond(**args)
            if name == "screph_app_dialog_operation_status":
                return registry.operation_status(**args)
            raise ValueError("agent.control.tool_unknown")
        if not self.ui_ready:
            raise ValueError("agent.control.application_starting")
        if name == "screph_app_view":
            from screen_selector.selector.application.workspace_view import workspace_view
            tray = getattr(self.application, "tray_app", None)
            return workspace_view(getattr(tray, "selector_window", None))
        if name == "screph_app_skills":
            from runtime.agent_skills.builtin_access import BuiltinSkillAccess
            return BuiltinSkillAccess.capture(self.application.settings_manager)
        if name == "screph_app_open_code_context":
            from .code_context import open_code_context
            return open_code_context(self, args, client)
        if name == "screph_app_open_task":
            return self._admit_task(args, client)
        if name == "screph_app_task_tool":
            record = self._tasks.get(args["task_id"])
            if record is None:
                if args["task_id"] in self._archived_tasks:
                    raise ValueError("agent.control.task_inactive")
                raise ValueError("agent.control.task_unknown")
            state = self._task_status(args["task_id"])
            if record.terminal is not None or record.window is None or state.get("control_released"):
                if general_stop().active():
                    raise refusals.ControlRefusal(ALL_STOPPED)
                # A receipt says why only when the person's refusal ended the task.
                raise refusals.ControlRefusal("agent.control.task_inactive", **{
                    key: state[key] for key in ("message", "next") if key in state})
            session = record.window.controlled_session
            if session is None:
                raise ValueError("agent.control.task_connection_unavailable")
            return session.server
        if name == "screph_app_list_tasks":
            return self._list_tasks(client)
        if name == "screph_app_close_task":
            if args["task_id"] in self._archived_tasks:
                return deepcopy(self._archived_tasks[args["task_id"]])
            return self._close_task(args["task_id"])
        if name == "screph_app_save_document":
            return self._schedule_save_document(**args, client=client)
        if name == "screph_app_inspect_document":
            return self._document().inspect()
        if name == "screph_app_program_mode":
            # Observation only: a change goes through the reviewed task action
            # application.set_program_mode, the same owner as the header switch.
            from ai_agent.adapters.application_program_mode import selector_program_mode_summary
            selector = self._selector()
            try:
                return {"status": "observed", **selector_program_mode_summary(selector, choices=True)}
            except ValueError as exc:
                return {"status": "blocked", "error_code": "agent.control.program_mode_unavailable",
                        "reason": str(exc)[:240]}
        if name in {"screph_app_list_projects", "screph_app_inspect_project"}:
            from screen_selector.selector.project_io.service import project_library
            return project_library(self._selector().action_handler)
        if name == "screph_app_show_projects":
            from screen_selector.selector.project_io.service import open_project_manager
            from screen_selector.selector.project_io.library import ProjectLibrary
            root = args.get("root", "")
            if root:
                root = str(ProjectLibrary._path(root))
                if not Path(root).is_dir():
                    raise ValueError("agent.control.project_folder_missing")
            handler = self._selector().action_handler
            dialog = open_project_manager(handler, default_project_dir=handler.default_save_dir,
                                          browse_dir=root)
            return {"status": "shown", "root": dialog.root_dir_edit.text()}
        if name == "screph_app_new_document":
            return self._schedule_new_document(**args, client=client)
        if name == "screph_app_project_vcs":
            return self._project_vcs(args)
        if name == "screph_app_document_operation_status":
            operation = self._document_operations.get(args["operation_id"])
            if operation is None:
                raise ValueError("document.operation_unknown")
            return deepcopy(operation)
        if name == "screph_app_open_document":
            return self._schedule_open_document(**args, client=client)
        if name == "screph_app_task_status":
            if args["task_id"] not in self._tasks:
                if args["task_id"] in self._archived_tasks:
                    return deepcopy(self._archived_tasks[args["task_id"]])
                raise ValueError("agent.control.task_unknown")
            return self._task_status(args["task_id"])
        if name == "screph_app_shutdown":
            refusal = self._shutdown_refusal(args)
            if refusal is not None:
                return refusal
            for record in self._tasks.values():
                if record.window is not None:
                    record.window.cancel_controlled_task()
            QTimer.singleShot(250, self.application.request_exit)
            self._shutdown_requested_at = time.monotonic()
            self._shutdown_outcome = ""
            return {"status": "shutdown_requested", "instance_id": self.instance_id,
                    "next": ("Exit is not confirmed yet. Read screph_app_status: status "
                             "'shutting_down' with shutdown.blocking_dialogs means a modal "
                             "question (for example a failed autosave) waits for an answer "
                             "through screph_app_dialog_respond. The instance has exited "
                             "when its connection no longer answers.")}
        raise ValueError("agent.control.tool_unknown")

    def _execute_code_control(self, name, args):
        from optional_features import codegen
        from optional_features.pro_agent import ProAgentCodegenInstance, ProAgentError
        if self.closed.is_set():
            return {"status": "blocked", "error_code": "agent.control.closed"}
        if not self.ui_ready:
            return {"status": "blocked", "error_code": "agent.control.application_starting"}
        try:
            if name == "screph_app_code_instances":
                if args:
                    raise ProAgentError("Codegen discovery accepts no arguments")
                availability = codegen.get_codegen_runtime_status()
                if not availability.available:
                    raise ProAgentError(availability.reason or "Codegen discovery is unavailable")
                instances = codegen.list_codegen_instances(clean_stale=False)
                if len(instances) > 256:
                    raise ProAgentError("Codegen registry exceeds the application-control limit")
                return {"status": "observed", "source": "live_codegen_registry",
                        "instances": [{"reference": item.reference(), "status": "registered",
                                       "started_at": item.started_at,
                                       "executable": item.executable, "cwd": item.cwd}
                                      for item in instances],
                        "detached_dialogs_accessible": False}
            if name != "screph_app_code_request_shutdown":
                raise ProAgentError("Unknown Codegen control operation")
            if set(args) - {"instances", "reason"} or "instances" not in args:
                raise ProAgentError("Complete explicit Codegen references are required")
            payloads = args["instances"]
            if not isinstance(payloads, list) or not 1 <= len(payloads) <= 32:
                raise ProAgentError("Shutdown requires 1..32 complete Codegen references")
            instances = [ProAgentCodegenInstance.from_reference(item) for item in payloads]
            if any(item.pid == os.getpid() for item in instances):
                raise ProAgentError("The application process cannot be a Codegen shutdown target")
            result = codegen.request_codegen_instances_shutdown(instances, reason=args.get("reason", ""))
            return {**result, "detached_dialogs_accessible": False,
                    "status_source": "live_codegen_registry",
                    "message": "Publication does not prove close. Code may await its local unsaved-document decision; inspect the live registry without automatic retry."}
        except ProAgentError as exc:
            return {"status": "blocked", "error_code": "agent.control.codegen_owner_error",
                    "owner_error": str(exc)[:2000], "closure_status": "unknown"}

    def _shutdown_refusal(self, args):
        """Exit never silently drops an unsaved Selector document.

        Closing writes only the recovery autosave, not the project. Without
        discard_unsaved and the exact revision the client saw, shutdown is
        refused while the document is dirty or a document operation runs.
        """
        discard = args.get("discard_unsaved", False)
        expected = args.get("expected_revision")
        if not isinstance(discard, bool) or (discard and expected is None):
            raise ValueError("agent.control.shutdown_arguments_invalid")
        if self._pending_document_operation is not None:
            return self._operation_pending()
        tray = getattr(self.application, "tray_app", None)
        if getattr(tray, "selector_window", None) is None:
            return None
        document = self._document().inspect()
        if not document["dirty"]:
            return None
        if discard:
            if expected != document["revision"]:
                return {"status": "blocked", "error_code": "document.stale", "document": document}
            return None
        return {"status": "blocked", "error_code": "agent.control.document_unsaved",
                "document": document,
                "next": ("The Selector document has unsaved changes; exit would keep only the "
                         "recovery autosave. Finish or cancel the task, then call "
                         "screph_app_save_document with document.revision and read "
                         "screph_app_document_operation_status. To exit without saving, "
                         "repeat shutdown with discard_unsaved=true and expected_revision.")}

    def _schedule_save_document(self, expected_revision, client):
        """Save the current project in place, without a task or file dialog."""
        if not isinstance(expected_revision, str) or re.fullmatch(r"[0-9a-f]{64}", expected_revision) is None:
            raise ValueError("document.invalid_revision")
        if self._exiting():
            raise ValueError("agent.control.shutting_down")
        self._require_no_active_task(client)
        if self._pending_document_operation is not None:
            return self._operation_pending()
        document = self._document()
        self._require_current_document(document)
        before = document.inspect()
        if before["revision"] != expected_revision:
            return document._blocked("document.stale", before)
        if before["quarantined"]:
            return document._blocked("document.quarantined", before)
        from screen_selector.selector.application.project_lifecycle_service import new_project_in_progress
        if new_project_in_progress(document.window):
            return document._blocked("document.new_project_busy", before)
        refusal = document.save_refusal()
        if refusal:
            return document._blocked(refusal, before)
        operation = self._reserve_document_operation(kind="save_project", expected_revision=expected_revision)
        operation_id = operation["operation_id"]
        QTimer.singleShot(0, self, lambda: self._run_document_operation(
            operation_id, document, before, lambda: document.save(before["revision"])))
        return {**deepcopy(operation), "next": _READ_OPERATION}

    def _run_document_operation(self, operation_id, document, before, run):
        operation = self._document_operations[operation_id]
        if operation["state"] != "scheduled":
            return
        try:
            self._require_current_document(document)
            if document.inspect() != before:
                raise ValueError("document.stale")
            operation.update(state="running", status="running", dispatched=True)
            self._observe_status()  # The GUI thread may now be busy for seconds.
            operation.update(run(), state="completed")
        except Exception as exc:
            self._fail_document_operation(operation, exc)
        finally:
            if self._pending_document_operation == operation_id:
                self._pending_document_operation = None
            self._observe_status()

    @staticmethod
    def _fail_document_operation(operation, exc):
        code = str(exc)
        safe_code = code if re.fullmatch(r"(?:agent|document)\.[a-z0-9_.]+", code) else "document.operation_failed"
        operation.update(refusals.details(exc), state="completed",
                         status="failed" if operation["dispatched"] else "blocked",
                         error_code=safe_code, error_type=type(exc).__name__,
                         committed=None if operation["dispatched"] else False)

    def _require_current_document(self, document):
        from shiboken6 import isValid
        if code := self._closed_to():
            raise ValueError(code)
        if general_stop().active():  # An operation asks again right before it changes the document.
            raise refusals.ControlRefusal(ALL_STOPPED, **refusals.explanation(ALL_STOPPED))
        if (self._document_owner is None or self._document_owner[1] is not document
                or self.application.tray_app.selector_window is not document.window
                or not isValid(document.window) or not isValid(document.canvas)):
            raise ValueError("document.owner_changed")
        self._require_no_active_task()

    def _require_no_active_task(self, client=McpClient()):
        for record in self._tasks.values():
            if self._active(record):
                raise refusals.ControlRefusal("agent.control.task_active", **refusals.occupied(
                    record, record.window.controlled_task_status(), own=self._leads(client, record.conversation_id)))

    def _leads(self, client, conversation_id):
        return bool(client.session) and self._conversations.holder(conversation_id)["session"] == client.session

    def _require_no_pending_operation(self):
        if self._pending_document_operation is not None:
            raise refusals.ControlRefusal("document.operation_pending", **refusals.document_operation(
                self._document_operations[self._pending_document_operation]))

    def _operation_pending(self):
        return {"status": "blocked", "error_code": "document.operation_pending", "committed": False,
                **refusals.document_operation(self._document_operations[self._pending_document_operation])}

    def _schedule_new_document(self, expected_revision, client):
        if not isinstance(expected_revision, str) or re.fullmatch(r"[0-9a-f]{64}", expected_revision) is None:
            raise ValueError("document.invalid_revision")
        self._require_no_active_task(client)
        if self._pending_document_operation is not None:
            return self._operation_pending()
        document = self._document()
        self._require_current_document(document)
        before = document.inspect()
        if before["revision"] != expected_revision:
            return document._blocked("document.stale", before)
        if before["quarantined"]:
            return document._blocked("document.quarantined", before)
        from screen_selector.selector.application.project_lifecycle_service import new_project_in_progress
        if new_project_in_progress(document.window):
            return document._blocked("document.new_project_busy", before)
        operation = self._reserve_document_operation(kind="new_project", expected_revision=expected_revision)
        operation_id = operation["operation_id"]
        QTimer.singleShot(0, self, lambda: self._run_document_operation(
            operation_id, document, before, lambda: document.new(
                before["revision"], check_current=lambda: self._require_current_document(document))))
        return deepcopy(operation)

    def _schedule_open_document(self, path, kind, expected_revision, sha256, client):
        self._require_no_active_task(client)
        self._require_no_pending_operation()
        document = self._document()
        before = document.inspect()
        refusal = document.open_refusal(path, kind, expected_revision, sha256)
        if refusal is not None:
            return refusal
        operation = self._reserve_document_operation(
            kind="open_document", document_kind=kind, path=path, expected_revision=expected_revision)

        def read():
            """Disk, hash and image decoding need no GUI thread; close() waits for this one."""
            from screen_selector.selector.application.document_access import read_document_file
            try:
                outcome = read_document_file(path, kind, sha256)
            except Exception as exc:
                outcome = exc
            self._file_read.emit((operation["operation_id"], document, before, outcome))
        self._reader = Thread(target=read, name="screph-document-read", daemon=True)
        self._reader.start()
        return {**deepcopy(operation), "next": _READ_OPERATION}

    @Slot(object)
    def _open_read_file(self, read):
        operation_id, document, before, outcome = read
        operation = self._document_operations[operation_id]
        if operation["state"] != "scheduled":
            return
        if isinstance(outcome, Exception):
            self._fail_document_operation(operation, outcome)
            self._pending_document_operation = None
            self._observe_status()
            return
        self._run_document_operation(operation_id, document, before,
                                     lambda: document.open(outcome, before["revision"]))

    def _reserve_document_operation(self, **fields):
        """One document operation at a time; its receipt stays readable by ID.

        Bounded instance-local receipts survive a lost/abandoned transport
        response and remain discoverable through status without retrying.
        """
        while len(self._document_operations) >= 128:
            expired = next((key for key, row in self._document_operations.items()
                            if row["state"] == "completed"), None)
            if expired is None:
                raise ValueError("document.operation_limit")
            self._document_operations.pop(expired)
        operation_id = uuid4().hex
        operation = {"operation_id": operation_id, "state": "scheduled", "status": "scheduled",
                     "dispatched": False, "committed": False, **fields}
        self._document_operations[operation_id] = operation
        self._pending_document_operation = operation_id
        return operation

    # --- project branches (Git) ---------------------------------------------------
    def _document_state(self):
        """This instance's Selector document path and unsaved state; never opens a window."""
        tray = getattr(self.application, "tray_app", None)
        if getattr(tray, "selector_window", None) is None:
            return "", False
        state = self._document().inspect()
        return state["project_path"], bool(state["dirty"])

    def _project_vcs(self, args):
        from screen_selector.selector.persistence.project_vcs import operations as vcs
        operation = args.get("operation")
        required = _VCS_REQUIRED_ARGUMENTS.get(operation)
        if required and not args.get(required):
            raise ValueError("agent.control.vcs_argument_missing")
        document_path, dirty = self._document_state()
        if operation in VCS_READS:
            return _VcsRead(operation, dict(args), document_path, dirty)
        if self._exiting():
            raise ValueError("agent.control.shutting_down")
        if self._pending_document_operation is not None:
            return self._operation_pending()
        try:
            root, _canonical = vcs.locate(args["path"])
        except vcs.ProjectVcsError as exc:
            return {"status": "blocked", "error_code": exc.code, "message": exc.message, "committed": False}
        open_here = vcs.contains(root, document_path)
        if operation in _VCS_RELEASE_REQUIRED and open_here:
            return {"status": "blocked", "error_code": "agent.control.vcs_document_open",
                    "committed": False, "next": _VCS_RELEASE_HINT}
        if operation == "commit" and open_here and dirty:
            return {"status": "blocked", "error_code": "agent.control.vcs_document_unsaved",
                    "committed": False, "next": "Save the project (project.save_current) and commit again."}
        record = self._reserve_document_operation(
            kind="project_vcs." + operation, path=str(root), state="running", status="running",
            dispatched=True, committed=None)
        Thread(target=self._run_project_vcs, args=(record["operation_id"], operation, dict(args)),
               name="project-vcs", daemon=True).start()
        return {**deepcopy(record), "next": _READ_OPERATION}

    def _read_project_vcs(self, read):
        from screen_selector.selector.persistence.project_vcs import operations as vcs
        try:
            if read.operation == "status":
                result = vcs.project_status(read.arguments["path"], document_path=read.document_path,
                                            document_dirty=read.document_dirty)
            else:
                result = vcs.preview_merge(read.arguments["path"], read.arguments["ref"])
            return {"status": "observed", **result}
        except vcs.ProjectVcsError as exc:
            return {"status": "blocked", "error_code": exc.code, "message": exc.message}
        except Exception as exc:
            logger.exception("agent.control.vcs_read_failed")
            return {"status": "blocked", "error_code": "agent.control.vcs_operation_failed",
                    "error_type": type(exc).__name__}

    def _run_project_vcs(self, operation_id, operation, args):
        """Worker thread: one git mutation; the outcome is merged on the GUI thread."""
        from screen_selector.selector.persistence.project_vcs import operations as vcs
        path = args["path"]
        try:
            if operation == "init":
                result = vcs.initialize(path, textconv_command=vcs.source_textconv_command())
            elif operation == "commit":
                result = vcs.commit(path, args["message"])
            elif operation == "merge":
                result = vcs.merge(path, args["ref"], resolutions=args.get("resolutions"))
            elif operation == "resolve":
                result = vcs.resolve(path, resolutions=args.get("resolutions"),
                                     dry_run=bool(args.get("dry_run", False)))
            elif operation == "abort_merge":
                result = vcs.abort_merge(path)
            else:
                raise vcs.ProjectVcsError("agent.control.vcs_operation_unknown")
            outcome = {"status": "completed", "result": result, "committed": bool(result.get("committed"))}
        except vcs.ProjectVcsError as exc:
            outcome = {"status": "failed" if exc.started else "blocked", "error_code": exc.code,
                       "message": exc.message, "committed": None if exc.started else False}
        except Exception as exc:
            logger.exception("agent.control.vcs_operation_failed")
            outcome = {"status": "failed", "error_code": "agent.control.vcs_operation_failed",
                       "error_type": type(exc).__name__, "committed": None}
        with self._vcs_results_lock:
            self._vcs_results[operation_id] = outcome

    def _collect_vcs_results(self):
        with self._vcs_results_lock:
            finished, self._vcs_results = self._vcs_results, {}
        for operation_id, outcome in finished.items():
            operation = self._document_operations.get(operation_id)
            if operation is not None:
                operation.update(outcome, state="completed")
            if self._pending_document_operation == operation_id:
                self._pending_document_operation = None

    @staticmethod
    def _active(record):
        if record.terminal is not None or record.window is None:
            return False
        window = record.window
        state = window.controlled_task_status()
        return state["busy"] or (not state.get("control_released", False)
            and state["status"] in {"running", "awaiting_confirmation", "blocked", "awaiting_job", "ready_to_resume"})

    def _task_status(self, task_id, *, summary=False):
        record = self._tasks[task_id]
        state = deepcopy(record.terminal) if record.terminal is not None else record.window.controlled_task_status()
        if summary:
            state = {key: state.get(key) for key in ("status", "error_code", "session_id", "task_id",
                     "busy", "drained", "control_released", "history_ref")}
        window = record.window
        view = {"state": record.view_state, "visible": bool(window and window.isVisible()),
                "close_requested": record.close_requested,
                "closed": record.view_state == "closed",
                "close_outcome": ("closed" if record.view_state == "closed" else
                                  "no_attached_view" if record.view_state == "detached" else
                                  "pending" if record.close_requested else None)}
        return {**state, "control_task_id": task_id, "conversation_id": record.conversation_id,
                "instance_id": self.instance_id, "view": view}

    def _list_tasks(self, client):
        """In full only what the client leads: a number gives control, and who has none asks the person for it."""
        mine, others = [], []
        for task_id, record in self._tasks.items():
            state = self._task_status(task_id, summary=True)
            if self._leads(client, record.conversation_id):
                mine.append(state)
            else:
                others.append({"agent": record.client, "status": state["status"], "started_at": record.started_at})
        # Archived receipts are counted, not listed: read one by its ID.
        archived = [task_id for task_id, receipt in self._archived_tasks.items()
                    if self._leads(client, receipt["conversation_id"])]
        return {"instance_id": self.instance_id, "task_limit": MAX_CONTROL_TASKS,
                "tasks": mine, "tasks_of_other_agents": others,
                "archived_task_limit": MAX_ARCHIVED_TASK_RECEIPTS,
                "archived_task_count": len(self._archived_tasks),
                "recent_archived_task_ids": archived[-32:][::-1]}

    def _refresh_tasks(self):
        # A window asks the person something while its task opens, and reads go on
        # meanwhile: the unfinished task must not be retired as an idle one.
        if self._refreshing_tasks or self._opening_task:
            return
        self._refreshing_tasks = True
        pending_close = False
        try:
            for task_id, record in self._tasks.items():
                window = record.window
                if window is None:
                    continue
                if record.terminal is not None and (
                        window.store.session_id != record.terminal["session_id"]
                        or window.controlled_task_status()["task_id"] != record.terminal["task_id"]):
                    record.window, record.view_state = None, "detached"
                    continue
                # Nobody can go on with a blocked task after its window is closed.
                if record.terminal is None and (not self._active(record)
                                                or window.controlled_workspace_ready()["window_closed"]):
                    state = window.retire_controlled_task()
                    if state["drained"]:
                        record.terminal = terminal_receipt(state)
                        self._conversations.post(self._conversations.end_task, task_id, state["status"])
                        window.detach_controlled_task()
                ready = window.controlled_workspace_ready()
                if record.close_requested and ready["drained"] and not ready["draft_pending"]:
                    window.close_controlled_view()
                if ready["drained"] and window.controlled_workspace_ready()["window_closed"]:
                    record.window, record.view_state = None, "closed"
                elif record.close_requested:
                    pending_close = True
            for shown in tuple(self._windows):
                ready = shown.window.controlled_workspace_ready()
                if ready["drained"] and ready["window_closed"]:
                    self._windows.remove(shown)
                    shown.window.deleteLater()
            if pending_close:
                self._task_close_timer.start()
            else:
                self._task_close_timer.stop()
            self._publish_activity()
        finally:
            self._refreshing_tasks = False

    def _publish_activity(self):
        """Display-only summary for the header chip; never affects the broker."""
        from .activity import ExternalTaskSummary, external_agent_activity
        rows = []
        try:
            for task_id, record in self._tasks.items():
                if record.terminal is not None:
                    status = record.terminal.get("status")
                elif record.window is not None:
                    status = record.window.controlled_task_status().get("status")
                else:
                    status = ""
                rows.append(ExternalTaskSummary(task_id, record.objective, record.execution, record.mode,
                                                str(status or "closed")))
            external_agent_activity().update_tasks(tuple(rows))
        except Exception:
            logger.warning("agent.control.activity_publish_failed", exc_info=True)

    def _close_task(self, task_id):
        record = self._tasks.get(task_id)
        if record is None:
            raise ValueError("agent.control.task_unknown")
        if self._active(record):
            raise refusals.ControlRefusal("agent.control.task_active",
                **refusals.still_running(record, record.window.controlled_task_status()))
        if record.window is not None and record.window.controlled_workspace_ready()["draft_pending"]:
            raise refusals.ControlRefusal("agent.control.workspace_draft_pending", **refusals.draft_pending())
        record.close_requested = True
        if record.window is not None:
            record.view_state = "closing"
        self._refresh_tasks()
        return self._task_status(task_id)

    def _archive_viewless_tasks(self):
        """Free live slots from the oldest terminal receipts that hold no view.

        Their compact receipts move to a bounded journal and keep answering
        status, cancel, close and idempotent open. Running tasks and terminal
        ones with an attached view are never evicted. Only the oldest archived
        receipts leave the journal; their idempotency keys are forgotten too.
        """
        for task_id in [task_id for task_id, record in self._tasks.items() if evictable(record)]:
            if len(self._tasks) < MAX_CONTROL_TASKS:
                break
            # A worker which looks for the task finds it in one of the two tables.
            self._archived_tasks[task_id] = archived_receipt(self._tasks[task_id], task_id, self.instance_id)
            self._tasks.pop(task_id)
        while len(self._archived_tasks) > MAX_ARCHIVED_TASK_RECEIPTS:
            expired, _receipt = self._archived_tasks.popitem(last=False)
            for key in [key for key, (task_id, _digest) in self._keys.items() if task_id == expired]:
                self._keys.pop(key)

    def _require_room(self, client):
        """Whether a task may open now. Two tasks would race for one project; the conversations which they
        belong to know nothing of this limit."""
        if self._exiting():
            raise ValueError("agent.control.shutting_down")
        self._require_no_pending_operation()
        self._require_no_active_task(client)
        if any(record.terminal is None for record in self._tasks.values()):
            raise ValueError("agent.control.task_draining")

    def _admit_task(self, args, client):
        """GUI thread. A repeated call gets the state of the task which the first one opened."""
        args = _open_arguments(args)
        key = client.session, args["idempotency_key"]
        digest = hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()
        if key in self._keys:
            task_id, previous = self._keys[key]
            if previous != digest:
                raise ValueError("agent.control.idempotency_conflict")
            return self._execute("screph_app_task_status", {"task_id": task_id}, client=client)
        self._require_room(client)
        if not args["objective"].strip():
            raise ValueError("agent.control.objective_required")
        if args["output_root"] and not Path(args["output_root"]).is_absolute():
            raise ValueError("agent.control.output_root_absolute_required")
        coding_scope = None
        if "code_scope" in args:
            if not args["output_root"] or args["surface"] != "selector":
                raise ValueError("agent.control.code_scope_requires_selector_output_root")
            from ide_interaction.agent_handoff_v2.coding_scope import CodingScope
            coding_scope = CodingScope.from_payload(args["code_scope"],
                                                    authority_root=Path(args["output_root"]))
        self._archive_viewless_tasks()
        if len(self._tasks) >= MAX_CONTROL_TASKS:
            raise ValueError("agent.control.task_receipt_limit")
        return _TaskAdmission(uuid4().hex, key, digest, coding_scope)

    def _open_task(self, admission, args, client, stopped, turn):
        """Worker thread: find or begin the conversation, then start the task in the GUI thread."""
        self._conversations.flush()  # What the window has said of the previous task: its end, a refused action.
        try:
            conversation_id, store = self._conversations.open_task(
                client, admission.task_id, conversation_id=args.get("conversation_id", ""),
                message_id=args.get("message_id", ""))
        except MessageRefused as refused:
            raise message_refusal(refused) from refused
        conversation = TaskConversation(self._conversations, conversation_id, admission.task_id, on_work=self._codex_wake.work)
        try:
            return self._run_on_gui(
                lambda: self._start_task(admission, _open_arguments(args), client, conversation, store), stopped, turn)
        except refusals.ControlRefusal as refused:
            if str(refused) != "agent.control.dispatch_timeout":  # Otherwise it may still start.
                self._conversations.end_task(admission.task_id, "not_started")
            raise

    def _start_task(self, admission, args, client, conversation, dialogue):
        """GUI thread again: the person may have done something meanwhile."""
        from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
        from ai_agent.chat.workspace_store import AgentWorkspaceStore
        task_id = admission.task_id
        try:
            self._require_room(client)
            if not self._conversations.task_open(task_id):  # Stopped or withdrawn since it was admitted.
                raise conversation.change_refusal()
            if not self._conversations.project.owns(metadata := dialogue.load_session_metadata()):
                raise message_refusal(MessageRefused("other_project", project_path=metadata.get("project_path", "")))
            if args["execution"] == "external":  # The window writes the same dialogue through a store of its own.
                store = AgentWorkspaceStore(sessions_root=dialogue.sessions_root, session_id=dialogue.session_id,
                                            mirror_project_history=False)
            else:  # The model of Screph works in a dialogue of its own.
                store = AgentWorkspaceStore(mirror_project_history=False)
            window = self._task_window(args["surface"], store, AgentWorkspaceStateStore(
                store.paths.session_dir / "control-workspace-state.json"))
            self._tasks[task_id] = ControlledTaskRecord(
                window, args["surface"], conversation.id, objective=" ".join(str(args["objective"]).split())[:300],
                execution=str(args["execution"]), mode=str(args["mode"]), client=client.name,
                started_at=refusals.now())
            self._keys[admission.key] = task_id, admission.digest
            self._opening_task = True
            try:
                result = window.start_controlled_task(args["objective"], execution=args["execution"],
                    mode=args["mode"], artifact_consent=args["artifact_consent"], output_root=args["output_root"],
                    code_scope=admission.coding_scope, conversation=conversation)
            finally:
                self._opening_task = False
                self._conversation_changed(conversation.id)  # A stop could find no record of this task yet.
                self._stop_requested.emit()
        except BaseException:
            self._keys.pop(admission.key, None)  # The agent may repeat this very call.
            self._conversations.post(self._conversations.end_task, task_id, "not_started")
            raise
        if result.get("control_released"):  # The window could not begin, so the agent may repeat this very call.
            self._keys.pop(admission.key, None)
            self._refresh_tasks()
        else:
            self._publish_activity()
        return {**result, "control_task_id": task_id, "conversation_id": conversation.id,
                "instance_id": self.instance_id,
                "view": {"state": "attached", "visible": window.isVisible(),
                         "close_requested": False, "closed": False}}

    def _task_window(self, surface, store, state_store):
        """The window which already shows the dialogue, a hidden one without work, or a new one."""
        if surface == "selector":
            from ai_agent.ui.selector_integration import ensure_selector_agent_runtime, build_selector_context
            owner = self._selector()
            runtime, context = ensure_selector_agent_runtime(owner), build_selector_context(owner)
        else:
            from ai_agent.ui.settings_integration import ensure_settings_agent_runtime
            from ai_agent.context_builder import build_context_snapshot
            owner = self.application.main_window
            runtime = ensure_settings_agent_runtime(owner)
            context = build_context_snapshot(source="settings", competence="settings_dependencies",
                                            subject_type="settings_window", subject_id="main")
        free = []
        for shown in tuple(self._windows):
            if shown.surface != surface or not shown.window.controlled_view_free(store.session_id) or any(
                    record.window is shown.window and record.close_requested for record in self._tasks.values()):
                continue
            if shown.owner is owner and shown.runtime is runtime:
                free.append(shown.window)
            else:  # The window which it belonged to was replaced.
                shown.window.close()
        if free:
            window = next((item for item in free if item.store.session_id == store.session_id), free[0])
            window.prepare_controlled_session(context=context, store=store, state_store=state_store)
            for record in self._tasks.values():
                if record.window is window:
                    record.window, record.view_state = None, "detached"
            return window
        from ai_agent.ui.workspace import AgentWorkspaceWindow
        window = AgentWorkspaceWindow(runtime=runtime, context=context, store=store,
                                      state_store=state_store, application_control_owned=True)
        window.controlled_lifecycle_changed.connect(self._refresh_tasks)
        self._windows.append(_TaskWindow(surface, owner, runtime, window))
        return window

    def close(self):
        if self.closed.is_set():
            return
        with self._transport_lock:
            self.closed.set()
            if not self._transport_starting:
                # A cancelled Qt job may never enter its startup callback.
                self._transport_ready.set()
        if self._pending_document_operation is not None:
            operation = self._document_operations[self._pending_document_operation]
            if operation["state"] == "scheduled":
                operation.update(state="completed", status="cancelled", committed=False,
                                 error_code="agent.control.closed")
                self._pending_document_operation = None
            else:
                operation["cancel_requested"] = True
        remove_connection(self.descriptor)
        from .activity import external_agent_activity
        for client in tuple(self._clients.values()):
            external_agent_activity().client_signal(client, "bye")
        self._task_close_timer.stop()
        self._codex_wake.close()
        self._conversations.unsubscribe(self._conversation_changed)
        agents_stop_port().changed.disconnect(self._follow_general_stop)
        for task_id, record in self._tasks.items():
            if record.window is not None:
                record.window.cancel_controlled_task()
            if record.terminal is None:
                self._conversations.post(self._conversations.end_task, task_id, "connection_closed")
        def stop_transport():
            self._transport_ready.wait()
            try:
                if self.server is not None:
                    self.server.__exit__()
            finally:
                # Startup may have passed its closed check just before Stop.
                remove_connection(self.descriptor)
        self._cleanup = Thread(target=stop_transport, name="screph-control-cleanup", daemon=True)
        self._cleanup.start()
        def drained():
            if self._cleanup.is_alive() or self._reader is not None and self._reader.is_alive() or any(
                    record.window is not None and not record.window.controlled_workspace_ready()["drained"]
                    for record in self._tasks.values()):
                QTimer.singleShot(25, self, drained)
            else:
                self._cleanup_drained = True
                self.barrier.release(self)
        QTimer.singleShot(25, self, drained)

    @property
    def cleanup_complete(self):
        """No new broker may replace this owner while its task effects drain."""
        return self._cleanup_drained
