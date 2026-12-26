"""Bounded application-owned coordination of ordinary independent chat owners.

Session files remain owned by AgentWorkspaceStore and each window retains its
normal submission/review/result pipeline. Historical messages are untrusted
text, never capabilities or an executable continuation.
"""
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from hashlib import sha256
import json
import logging
from pathlib import Path
import sys
import time
from uuid import uuid4
import weakref

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from ai_agent.backends.contracts import API_KEY
from ai_agent.chat.session_storage import owning_dialogue
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.external.activity import client_title
from ai_agent.runtime_session import same_history_scope
from ai_agent.settings_access import agent_refusal
from .message_queue import INTERRUPTED, STOPPED, messages_for_model
from .message_rows import MessageRows
from .roi_sessions import in_history, with_connected_agent
from .store import ConversationStore
from .coordination_execution import ATTACHMENT_NAMES, independent_owner, owner_drained

logger = logging.getLogger(__name__)

MAX_ACTIVE = 4
MAX_DEPTH = 2
MAX_OPERATIONS = 16
ANSWER_LIMIT = 18000
LABEL_LIMIT = 160
DEADLINE_SECONDS = 1800
TERMINAL = frozenset({"completed", "failed", "blocked", "cancelled"})
ACTIVE = frozenset({"running", "awaiting_confirmation", "awaiting_user_input", "awaiting_job", "ready_to_resume"})


def _key(window, session_id=None):
    return str(window.store.sessions_root.resolve()), session_id or window.store.session_id


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _metadata(store):
    return store.load_session_metadata()


def _family(window):
    return str(getattr(window, "_coordination_root_session", "") or
               _metadata(window.store).get("root_session_id") or window.store.session_id)


def _family_root(window):
    return str(Path(_metadata(window.store).get("root_sessions_root") or window.store.sessions_root).resolve())


def _depth(window):
    return int(getattr(window, "_coordination_depth", None)
               if hasattr(window, "_coordination_depth") else
               _metadata(window.store).get("coordination_depth", 0))


def _scope(window):
    context = window.context
    project = str(context.project_path or "")
    project = str(Path(project).resolve()) if project else ""
    roi = dict(context.metadata.get("roi_target") or {})
    live = sorted((name, id(owner)) for name, owner in window.runtime._attachments.items()
                  if owner is not None and name in ATTACHMENT_NAMES)
    selector = window.runtime.action_router.adapters.get("selector_commands")
    canvas = getattr(selector, "canvas", None)
    source = {}
    if canvas is not None:
        try:
            history = canvas.main_window_logic.project_undo_service
            generation = history.project_generation
            revision = canvas.source_revision
            token = canvas.geometry_source_revision_token()
            if type(generation) is not int or generation < 0 or type(revision) is not int or revision < 0 or not token:
                raise ValueError("chat.scope_unavailable")
            actual_project = str(canvas.current_project_file_path or "")
            source = {"canvas": id(canvas), "history": id(history), "generation": generation,
                      "project": str(Path(actual_project).resolve()) if actual_project else "",
                      "source_revision": revision, "source_token": str(token)}
        except Exception:
            raise ValueError("chat.scope_unavailable") from None
    return {"settings": id(window.runtime.settings_manager), "project": project,
            "competence": context.competence,
            "roi": {key: roi.get(key) for key in ("project_key", "element_uuid")} if roi else {},
            "live": live, "selector_source": source}


def _reads_only(window):
    """Such a window shows an ROI history. It does not own the dialogue and never writes to it."""
    return bool(getattr(window, "history_read_only", False))


def _busy(window):
    return (not owner_drained(window) or window._task_state.phase in {
        "running", "awaiting_confirmation", "awaiting_user_input", "awaiting_job", "ready_to_resume"})


def _external(store, binding):
    return binding["backend_id"] == "external" or with_connected_agent(_metadata(store))


def _chat_action_allowed(origin, kind):
    return kind in origin.allowed_actions and origin.runtime.action_router.policy.is_action_enabled(kind)


def _queue_state(store, target):
    """Do not open a dormant queue: reopening can close an interrupted task."""
    queue = target.queued_messages._queue if target else None
    if queue is not None and queue.store is target.store:
        return queue.waiting, queue.held
    rows = MessageRows(store, store.session_id, keep=lambda _row: False)
    rows.refresh()
    waiting = sum(item.open for item in rows.log.messages.values())
    if rows.log.stopped:
        return waiting, STOPPED
    return waiting, INTERRUPTED if waiting and not rows.log.all_stopped else ""


@dataclass(frozen=True)
class ChatOrigin:
    owner: object
    session_id: str
    task_id: str
    request_id: str
    generation: int
    scope: str
    runtime: object
    sessions_root: str
    allowed_actions: tuple

    @property
    def window(self):
        return self.owner()


@dataclass(frozen=True)
class LiveDialogue:
    """A dialogue of the Screph agent that has a window now, as the list of agents shows it.

    Its window makes it from memory: the list asks for it several times a second.
    """

    key: str
    window: object
    title: str
    show: Callable
    payment: str = API_KEY       # who pays for its model
    state: str = "free"          # free, working, decision, question, stopped, failed
    detail: str = ""             # the action, the question or the title of the action that waits
    acted_at: datetime | None = None  # when that action began; None when the detail is the task itself
    waiting: int = 0             # messages that a stopped dialogue holds
    hint: str = ""               # when a free agent reads a message
    answered_at: str = ""
    failed_at: str = ""          # its last work broke off then, and no message waits behind it
    conversation_id: str = ""    # the task of this connected agent works in the window
    stop: Callable | None = None
    resume: Callable | None = None
    parent: object = None        # the window whose agent ordered this work
    needs_model: bool = False    # a free agent whose hint explains a connection issue

    @property
    def live(self) -> bool:
        return self.state in ("working", "decision", "question")


@dataclass
class _Owner:
    window: object
    generation: int = 0


@dataclass
class _Operation:
    operation_id: str
    parent_session: str
    parent_task: str
    parent_generation: int
    root_session: str
    session_id: str
    window: object
    store: object
    request_id: str = ""
    deadline: float = field(default_factory=lambda: time.monotonic() + DEADLINE_SECONDS)
    state: str = "running"
    answer: str = ""
    answer_message_id: str = ""
    receipt: dict = field(default_factory=dict)
    cancelled: bool = False
    child_task: str = ""
    child_generation: int = 0
    previous_attributes: dict = field(default_factory=dict)
    parent_root: str = ""
    parent_window: object = None
    private_child: bool = False
    family_root: str = ""
    created_owner: bool = False
    parent_scope: str = ""
    label: str = ""


class ConversationCoordinator(QObject):
    changed = Signal()
    dialogues_changed = Signal()  # ``dialogues()`` may say something new; comes often

    def __init__(self, parent):
        super().__init__(parent)
        self.changed.connect(self.dialogues_changed)
        self._owners = {}
        self._windows = weakref.WeakSet()  # with those that only show a history
        self._assistants = weakref.WeakSet()  # agent work with a window of another kind
        self._operations = {}
        self._counts = {}
        self._history_owners = {}
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._settle)

    def _gui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("chat.gui_thread_required")

    def register(self, window):
        self._gui()
        self._windows.add(window)
        if _reads_only(window):
            return
        key = _key(window)
        previous = self._owners.get(key)
        existing = previous.window() if previous else None
        if existing is not None and isValid(existing) and existing is not window:
            raise ValueError("chat.session_busy")
        if existing is window:
            return
        self._owners[key] = _Owner(weakref.ref(window))
        self.dialogues_changed.emit()

    def unregister(self, window):
        self._gui()
        self._windows.discard(window)
        self.cancel_descendants(window)
        for sid, entry in tuple(self._owners.items()):
            if entry.window() is window:
                entry.generation += 1
                self._owners.pop(sid, None)
                self._history_owners.pop(sid, None)
        self.dialogues_changed.emit()

    def window_switched(self, window, old_session_id):
        self._gui()
        old_key = _key(window, old_session_id)
        old = self._owners.get(old_key)
        if old and old.window() is window:
            old.generation += 1
            self._owners.pop(old_key, None)
        self.cancel_descendants(window, session_id=old_session_id)
        self.register(window)

    def _window(self, session_id, sessions_root):
        entry = self._owners.get((str(Path(sessions_root).resolve()), session_id))
        window = entry.window() if entry else None
        return window if window is not None and isValid(window) else None

    def project_saved(self, previous, path, *, whole):
        """The windows follow at once: the next message must already carry the new file."""
        self._gui()
        for window in tuple(self._windows):
            if isValid(window):
                try:
                    window.follow_project(previous, path, whole=whole)
                except (OSError, ValueError):
                    logger.exception("agent.conversation.not_moved session=%s", window.store.session_id)

    def windows(self):
        """The windows that lead a dialogue, hidden ones too."""
        self._gui()
        return [window for entry in self._owners.values() if (window := entry.window()) is not None and isValid(window)]

    def on_screen(self):
        """The sessions and the numbers of the dialogues which the person can see now."""
        self._gui()
        return {name for window in tuple(self._windows) if isValid(window)
                and (window.compact or window.on_screen())
                for name in window.conversations.shown if name}

    def shown_elsewhere(self, window):
        """The person sees the dialogue of ``window`` in another one now."""
        self._gui()
        return any(item is not window and isValid(item) and item.on_screen()
                   and item.conversations.shown[0] == window.store.session_id for item in tuple(self._windows))

    def add_assistant(self, assistant):
        """Agent work without an agent window: ``assistant.live_dialogue()`` gives its row or None."""
        self._gui()
        self._assistants.add(assistant)

    def dialogues(self):
        """What the windows of the Screph agent do now, hidden ones too; reads nothing from the disk."""
        self._gui()
        orders = {op.window: op for op in self._operations.values() if op.private_child and not self._complete(op)}
        rows = []
        for window in self.windows():
            order = orders.get(window)
            if order is not None:
                rows.append(replace(
                    window.live_dialogue(), title=order.label, parent=order.parent_window,
                    show=partial(order.parent_window.show_subagent, order.operation_id),
                    stop=partial(self.cancel_child, order.parent_window, order.operation_id), resume=None))
            elif not getattr(window, "_coordination_history_read_only", False):
                rows.append(window.live_dialogue())
        return rows + [row for assistant in tuple(self._assistants) if isValid(assistant)
                       and (row := assistant.live_dialogue()) is not None]

    def owner_window(self, session_id, sessions_root):
        """The only window that may write to this dialogue; a closed one stays until it has stopped."""
        self._gui()
        return self._window(session_id, sessions_root)

    def _may_navigate(self, window):
        return _reads_only(window) or self._window(window.store.session_id, window.store.sessions_root) is window

    def scope_for(self, runtime, session_id):
        """Actual source identity without task authority or full markup snapshots."""
        self._gui()
        candidates = [entry.window() for key, entry in self._owners.items()
                      if key[1] == session_id and entry.window() is not None
                      and isValid(entry.window()) and entry.window().runtime is runtime]
        if len(candidates) != 1:
            return None
        return _scope(candidates[0])

    def _request_origin(self, runtime, sid, request_id):
        self._gui()
        candidates = [entry for key, entry in self._owners.items() if key[1] == sid
                      and entry.window() is not None and isValid(entry.window())
                      and entry.window().runtime is runtime]
        entry = candidates[0] if len(candidates) == 1 else None
        window = entry.window() if entry else None
        current = getattr(getattr(window, "_task_state", None), "request", None)
        if (window is None or window.runtime is not runtime or current is None
                or window._task_state.phase not in ACTIVE
                or not (request_id == current.request_id or request_id.startswith(current.request_id + ":"))):
            raise ValueError("chat.origin_unavailable")
        return ChatOrigin(weakref.ref(window), sid, window._task_state.task_id,
                          current.request_id, entry.generation, _digest(_scope(window)), runtime,
                          str(window.store.sessions_root.resolve()), ())

    def has_delegation(self, runtime, request):
        """Check the current parent without creating a tool session from inside its constructor."""
        self._gui()
        if not any(op.parent_session == request.session_id for op in self._operations.values()):
            return False
        origin = self._request_origin(runtime, request.session_id, request.request_id)
        return origin.request_id == request.request_id and any(
            self._belongs(op, origin) for op in self._operations.values())

    def origin(self, runtime, request):
        sid = str(getattr(request.context, "session_id", "") or "")
        origin = self._request_origin(runtime, sid, request.request_id)
        window = origin.window
        current = window._task_state.request
        dispatcher = None
        execution = window._chat_execution
        for handle in execution._handles.values():
            if handle.worker.request.request_id == current.request_id:
                dispatcher = handle.worker.tool_dispatcher
        if execution.external is not None and execution.external.request is current:
            dispatcher = execution.external.dispatcher
        temporary = None
        if dispatcher is not None:
            tools = dispatcher.session
        else:
            temporary = tools = runtime.create_tool_session(current, window.context)
        try:
            available = tuple(tools._available_specs) if tools is not None else ()
            allowed = tuple(current.invocation_context.get("allowed_actions") or ())
            enforced = bool(dict(current.invocation_context.get("policy_gates") or {}).get("enforce_allowed_actions"))
            allowed = tuple(name for name in available if name in allowed) if allowed or enforced else available
        finally:
            if temporary is not None:
                temporary.cancel()
        return replace(origin, allowed_actions=allowed)

    def _current(self, origin):
        self._gui()
        window = origin.owner() if isinstance(origin, ChatOrigin) else None
        entry = self._owners.get((origin.sessions_root, origin.session_id)) if window is not None else None
        request = getattr(getattr(window, "_task_state", None), "request", None)
        if (entry is None or entry.window() is not window or entry.generation != origin.generation
                or request is None or request.request_id != origin.request_id
                or window._task_state.task_id != origin.task_id
                or window._task_state.phase not in ACTIVE
                or window.runtime is not origin.runtime
                or _digest(_scope(window)) != origin.scope):
            raise ValueError("chat.origin_changed")
        return window

    def _store(self, source, session_id):
        if not isinstance(session_id, str):
            raise ValueError("chat.session_unavailable")
        related = next((op for op in reversed(tuple(self._operations.values()))
                        if op.session_id == session_id and op.root_session == _family(source)
                        and op.family_root == _family_root(source)), None)
        try:
            store = AgentWorkspaceStore(sessions_root=source.store.sessions_root,
                session_id=session_id, mirror_project_history=False)
        except ValueError:
            raise ValueError("chat.session_unavailable") from None
        if related is not None:
            store = related.store
        elif not store.paths.session_json.is_file():
            private = self._private_stores(source)
            store = next((candidate for candidate in private if candidate.session_id == session_id), store)
        if not store.paths.session_json.is_file():
            raise ValueError("chat.session_unavailable")
        meta, scope = _metadata(store), _scope(source)
        if not same_history_scope(source._session_metadata(), meta):
            raise ValueError("chat.scope_mismatch")
        binding = ConversationStore(store).read()
        if binding.get("native_thread_id"):
            bound = str(binding.get("project_path") or "")
            bound = str(Path(bound).resolve()) if bound else ""
            if bound != scope["project"]:
                raise ValueError("chat.scope_mismatch")
        target = self._window(session_id, store.sessions_root)
        if target is not None:
            if _digest(_scope(target)) != _digest(scope):
                raise ValueError("chat.scope_mismatch")
            if target.context.source == "runtime_workbench":
                # A retired window is still registered while its workers drain.
                # It must not be reactivated even if the controller reused IDs.
                target.runtime.action_router.adapters["runtime_workbench"].require_task_context(target.context)
        else:
            project = str(meta.get("project_path") or "")
            project = str(Path(project).resolve()) if project else ""
            if (meta.get("competence", "agent") != scope["competence"]
                    or project != scope["project"]):
                raise ValueError("chat.scope_mismatch")
            if not project and meta.get("root_session_id") != _family(source):
                raise ValueError("chat.scope_mismatch")
            if scope["roi"]:
                roi = meta.get("roi_target") or {}
                if any(roi.get(key) != value for key, value in scope["roi"].items()):
                    raise ValueError("chat.scope_mismatch")
            elif meta.get("category") == "image_processing":
                raise ValueError("chat.scope_mismatch")
        return store

    def _delegation_limit(self, source, origin):
        root_task = str(getattr(source, "_coordination_root_task", "") or origin.task_id)
        active = sum(not self._complete(op) for op in self._operations.values())
        if active >= MAX_ACTIVE:
            return "chat.active_limit", active
        if _depth(source) >= MAX_DEPTH:
            return "chat.depth_limit", active
        if self._counts.get((_family_root(source), _family(source), root_task), 0) >= MAX_OPERATIONS:
            return "chat.operation_limit", active
        return agent_refusal(source.runtime.settings_access.load()), active

    def _availability(self, origin, store, binding, refusal):
        if _external(store, binding):
            return {"can_read": False, "can_send": False, "send_blocked_by": "chat.external_owner"}
        source = origin.window
        target = self._window(store.session_id, store.sessions_root)
        busy = bool(target and _busy(target))
        waiting, held = _queue_state(store, target)
        if store.session_id in {source.store.session_id, _family(source), _metadata(source.store).get("parent_session_id")}:
            refusal = "chat.cycle_blocked"
        elif busy:
            refusal = "chat.target_busy"
        elif target and target.runtime is source.runtime:
            refusal = "chat.target_owner_required"
        return {"busy": busy, "can_read": _chat_action_allowed(origin, "agent.chats.read"),
                "can_send": not refusal, "send_blocked_by": refusal,
                "waiting": waiting, "queue_held": held, "before_waiting": bool(waiting and not refusal)}

    def send_availability(self, origin, session_id):
        source = self._current(origin)
        store = self._store(source, session_id)
        refusal, _ = self._delegation_limit(source, origin)
        return self._availability(origin, store, ConversationStore(store).read(), refusal)

    def list_chats(self, origin, query="", limit=50, cursor=""):
        source = self._current(origin)
        refusal, _ = self._delegation_limit(source, origin)
        can_read = _chat_action_allowed(origin, "agent.chats.read")
        if not _chat_action_allowed(origin, "agent.chats.send"):
            refusal = "agent.tool_not_allowed"
        query = query.casefold()
        limit = min(max(int(limit), 1), 50)

        # A session ID is stable even when a new message changes the index order.
        def position(sid):
            return _digest((origin.sessions_root, origin.session_id, origin.task_id, origin.generation,
                            origin.scope, query, sid))

        rows = []
        next_cursor = None
        ids = sorted((row["session_id"] for row in source.store.list_sessions(limit=sys.maxsize)), reverse=True)
        for sid in ids:
            if cursor:
                if cursor == position(sid):
                    cursor = ""
                continue
            try:
                store = self._store(source, sid)
            except ValueError:
                continue
            binding = ConversationStore(store).read()
            external = _external(store, binding)
            if external and not binding.get("agent"):
                continue
            label = client_title(binding["agent"]) if external else _metadata(store).get("label")
            if not label and can_read and not external:
                label = next((row["content"] for row in reversed(messages_for_model(store, limit=20))), "")
            label = str(label or sid)[:LABEL_LIMIT]
            if query not in label.casefold():
                continue
            if len(rows) == limit:
                next_cursor = position(rows[-1]["session_id"])
                break
            rows.append({"session_id": sid, "label": label, "untrusted_text": True,
                         **self._availability(origin, store, binding, refusal),
                         **({"external_agent": binding["agent"]} if external else {})})
        if cursor:
            raise ValueError("chat.cursor_invalid")
        return {"chats": rows, "untrusted_text": True, "next_cursor": next_cursor, "truncated": bool(next_cursor)}

    def read_chat(self, origin, session_id, limit=30, offset=0, text_offset=0, *, operation_id="", message_id=""):
        source = self._current(origin)
        if operation_id or message_id:
            op = self._owned(origin, operation_id)
            if (not self._complete(op) or not message_id or op.answer_message_id != message_id
                    or op.session_id != session_id or offset or op.cancelled):
                raise ValueError("chat.answer_changed")
        store = self._store(source, session_id)
        if _external(store, ConversationStore(store).read()):
            # Only the person passes on what a connected agent was told.
            raise ValueError("chat.external_owner")
        if int(offset) < 0 or int(text_offset) < 0:
            raise ValueError("chat.offset_invalid")
        messages = self._messages(store)
        if message_id:
            messages = [row for row in messages if row["id"] == message_id and row["role"] == "assistant"]
            if len(messages) != 1 or messages[0]["content"] != op.answer:
                raise ValueError("chat.answer_changed")
        rows, budget, next_offset, next_text = [], ANSWER_LIMIT, int(offset), int(text_offset)
        for index in range(int(offset), min(len(messages), int(offset) + min(max(int(limit), 1), 30))):
            row = messages[index]
            full = row["content"]
            start = int(text_offset) if index == int(offset) else 0
            content = full[start:start + min(6000, budget)]
            cut = start + len(content) < len(full)
            rows.append({"message_id": str(row.get("id", "")), "role": row["role"], "text": content,
                         "truncated": cut, "text_offset": start})
            budget -= len(content)
            next_offset, next_text = (index, start + len(content)) if cut else (index + 1, 0)
            if cut or budget <= 0:
                break
        return {"session_id": session_id, "messages": rows, "untrusted_text": True,
                "revision": _digest(messages), "next_offset": next_offset,
                "next_text_offset": next_text, "truncated": next_offset < len(messages)}

    @staticmethod
    def _messages(store):
        return [{"id": row.get("id", ""), "role": row["role"], "content": row.get("content", "")}
                for row in messages_for_model(store, limit=sys.maxsize) if row.get("role") in {"user", "assistant"}]

    def _private_stores(self, source):
        # Only this parent's private tree is traversed, never an ambient index.
        found, pending = [], [(source.store, 0)]
        while pending and len(found) < 128:
            parent, depth = pending.pop(0)
            if depth >= MAX_DEPTH:
                continue
            directory = parent.paths.session_dir / "subagents"
            if not directory.is_dir() or directory.is_symlink():
                continue
            active_ids = {op.session_id for op in self._operations.values()
                          if op.store.sessions_root.resolve() == directory.resolve() and not self._complete(op)}
            def priority(child):
                try:
                    modified = child.stat().st_mtime_ns
                except OSError:
                    modified = 0
                return (child.name not in active_ids, -modified, child.name)
            for child in sorted(directory.iterdir(), key=priority):
                if len(found) >= 128:
                    break
                if not child.is_dir() or child.is_symlink():
                    continue
                try:
                    store = AgentWorkspaceStore(sessions_root=directory, session_id=child.name, mirror_project_history=False)
                    meta = _metadata(store)
                    if (meta.get("parent_session_id") != parent.session_id
                            or meta.get("root_session_id") != _family(source)
                            or not meta.get("coordination_child")):
                        continue
                except ValueError:
                    continue
                found.append(store)
                pending.append((store, depth + 1))
        return found

    def preview(self, origin, operation, args):
        source = self._current(origin)
        if operation == "cancel":
            op = self._owned(origin, args.get("operation_id"))
            return {"operation_id": op.operation_id, "parent_session_id": op.parent_session,
                    "parent_task_id": op.parent_task, "session_id": op.session_id}
        if operation not in {"spawn", "send"}:
            raise ValueError("chat.operation_invalid")
        message = args.get("message")
        if not isinstance(message, str) or not message.strip() or len(message) > 32000:
            raise ValueError("chat.message_invalid")
        refusal, active = self._delegation_limit(source, origin)
        if refusal:
            raise ValueError(refusal)
        result = {"origin_session_id": origin.session_id, "origin_request_id": origin.request_id,
                  "scope": origin.scope, "operation": operation, "active": active}
        if operation == "spawn":
            result.update(depth=_depth(source), binding=ConversationStore(source.store).read())
        else:
            sid = args.get("session_id")
            store = self._store(source, sid)
            binding = ConversationStore(store).read()
            availability = self._availability(origin, store, binding, refusal)
            if not availability["can_send"]:
                raise ValueError(availability["send_blocked_by"])
            result.update(session_id=sid, availability=availability, binding=binding,
                          revision=_digest(self._messages(store)))
        return result

    def submit(self, origin, operation, args):
        scope = self.preview(origin, operation, args)
        source = self._current(origin)
        root = _family(source)
        root_task = str(getattr(source, "_coordination_root_task", "") or origin.task_id)
        new = operation == "spawn"
        if new:
            store = AgentWorkspaceStore(sessions_root=source.store.paths.session_dir / "subagents",
                                        mirror_project_history=False)
            meta = dict(source._session_metadata())
            meta.update(parent_session_id=origin.session_id, root_session_id=root,
                        coordination_child=True,
                        root_sessions_root=_family_root(source),
                        root_task_id=root_task,
                        coordination_depth=scope["depth"] + 1, label=args.get("label", "")[:LABEL_LIMIT])
            store.ensure_session(meta)
        else:
            store = self._store(source, args["session_id"])
        allowed = origin.allowed_actions
        if getattr(source, "_coordination_allowed_actions", None) is not None:
            allowed = tuple(set(allowed) & set(source._coordination_allowed_actions))
        target = self._window(store.session_id, store.sessions_root)
        created_owner = target is None or any(
            previous.created_owner and previous.window is target for previous in self._operations.values())
        previous = ({name: (hasattr(target, name), getattr(target, name, None))
                     for name in ("_coordination_managed", "_coordination_allowed_actions",
                                  "_coordination_root_session", "_coordination_root_task", "_coordination_depth")}
                    if target is not None else {})
        if target is None:
            target = independent_owner(source, store, new_chat=new, allowed_actions=allowed)
            self.register(target)
            previous = {name: (False, None) for name in (
                "_coordination_managed", "_coordination_allowed_actions", "_coordination_root_session",
                "_coordination_root_task", "_coordination_depth")}
        elif target.runtime is source.runtime:
            raise ValueError("chat.target_owner_required")
        target._coordination_managed = True
        target._coordination_allowed_actions = allowed
        target._coordination_root_session = root
        target._coordination_root_task = root_task
        target._coordination_depth = _depth(source) + 1
        op = _Operation(uuid4().hex, origin.session_id, origin.task_id, origin.generation,
                        root, store.session_id, target, store)
        op.parent_root = str(source.store.sessions_root.resolve())
        op.parent_window = source
        child = _metadata(store)
        op.private_child = new or bool(child.get("coordination_child"))
        op.label = str(child.get("label", ""))[:LABEL_LIMIT]
        op.family_root = _family_root(source)
        op.created_owner = created_owner
        op.parent_scope = origin.scope
        enclosing = next((parent for parent in self._operations.values()
                          if parent.window is source and parent.child_task == origin.task_id
                          and parent.session_id == origin.session_id
                          and parent.store.sessions_root.resolve() == source.store.sessions_root.resolve()), None)
        if enclosing is not None:
            op.deadline = min(op.deadline, enclosing.deadline)
        if op.private_child:
            target._coordination_child_private = True
            target._coordination_history_read_only = False
        self._history_owners.pop(_key(target), None)
        op.previous_attributes = previous
        self._operations[op.operation_id] = op
        count_key = (_family_root(source), root, root_task)
        self._counts[count_key] = self._counts.get(count_key, 0) + 1
        try:
            target.submit_task_text(args["message"], input_channel="coordination")
            started = target._task_state.request
            if started is None or started.session_id != store.session_id or target._task_state.phase != "running":
                raise ValueError("chat.submission_not_accepted")
            op.request_id = started.request_id
            op.child_task = target._task_state.task_id
            op.child_generation = self._owners[_key(target)].generation
        except BaseException:
            op.cancelled = True
            op.receipt = {"status": "failed"}
            op.window.stop_task()
            self._timer.start()
            raise
        self._timer.start()
        self.changed.emit()
        return {"operation_id": op.operation_id, "session_id": op.session_id, "state": "running"}

    @staticmethod
    def _belongs(op, origin):
        return (op.parent_window is origin.window and op.parent_session == origin.session_id
                and op.parent_task == origin.task_id and op.parent_root == origin.sessions_root
                and op.parent_scope == origin.scope and op.parent_generation == origin.generation)

    def _owned(self, origin, operation_id):
        self._current(origin)
        op = self._operations.get(operation_id)
        if op is None or not self._belongs(op, origin):
            raise ValueError("chat.operation_not_owned")
        return op

    def status(self, origin, operation_id):
        op = self._owned(origin, operation_id)
        self._settle()
        complete = self._complete(op)
        truncated = complete and len(op.answer) > ANSWER_LIMIT
        reference = {"session_id": op.session_id, "operation_id": op.operation_id,
                     "message_id": op.answer_message_id, "text_offset": ANSWER_LIMIT} if truncated else None
        return {"operation_id": op.operation_id, "session_id": op.session_id,
                "state": op.state, "terminal": complete,
                "cleanup_complete": complete, "answer": op.answer[:ANSWER_LIMIT] if complete else "",
                "answer_truncated": truncated, "read_ref": reference,
                "untrusted_text": True}

    def _children(self, op):
        return tuple(child for child in self._operations.values()
                     if child.parent_session == op.session_id and child.parent_task == op.child_task
                     and child.parent_root == str(op.store.sessions_root.resolve()))

    def _complete(self, op, seen=None):
        seen = set() if seen is None else seen
        if op.operation_id in seen:
            return False
        seen.add(op.operation_id)
        return (op.state in TERMINAL
                and all(self._complete(child, set(seen)) for child in self._children(op)))

    def cancel(self, origin, operation_id):
        op = self._owned(origin, operation_id)
        self._cancel(op)
        return self.status(origin, operation_id)

    def _cancel(self, op, seen=None):
        seen = set() if seen is None else seen
        if op.operation_id in seen:
            return
        seen.add(op.operation_id)
        # A completed middle task may still own a running grandchild.
        for child in self._children(op):
            self._cancel(child, seen)
        if op.state in TERMINAL or op.cancelled:
            self._timer.start()
            return
        op.cancelled, op.state = True, "cancelling"
        if (op.window.store.session_id == op.session_id
                and op.window._task_state.task_id == op.child_task):
            op.window.stop_task()
        self._timer.start()
        self.changed.emit()

    def cancel_descendants(self, window, *, session_id=None):
        self._gui()
        sid = session_id or window.store.session_id
        for op in tuple(self._operations.values()):
            if (op.parent_session == sid and op.parent_root == str(window.store.sessions_root.resolve())
                    # A window that only reads the dialogue must not stop the work of its live owner.
                    and (op.parent_window is window or not isValid(op.parent_window))):
                self._cancel(op)

    def observe_result(self, window, result):
        self._gui()
        for op in self._operations.values():
            owner = self._owners.get(_key(window, op.session_id))
            current = window._task_state.request
            if (op.window is not window or op.session_id != result.session_id
                    or owner is None or owner.generation != op.child_generation
                    or window._task_state.task_id != op.child_task
                    or current is None or current.request_id != result.request_id
                    or op.state in TERMINAL or op.cancelled):
                continue
            op.request_id = result.request_id
            if result.status not in TERMINAL:
                op.state = result.status
                if not op.private_child and result.status in {"awaiting_confirmation", "awaiting_user_input"}:
                    window.bring_to_person(activate=False)
                self.changed.emit()
                continue
            saved = next((row for row in reversed(op.store.load_messages(limit=30))
                          if row.get("role") == "assistant"
                          and row.get("metadata", {}).get("chat_request_id") == result.request_id), None)
            if saved is None:
                continue
            op.receipt = {"status": result.status}
            op.answer_message_id = saved["id"]
            op.answer = saved["content"]
        self._timer.start()

    def _settle(self):
        self._gui()
        active = False
        changed = []
        for op in tuple(self._operations.values()):
            if op.state in TERMINAL:
                continue
            if time.monotonic() >= op.deadline:
                self._cancel(op)
            if (op.cancelled or op.receipt) and owner_drained(op.window):
                op.state = "cancelled" if op.cancelled else op.receipt["status"]
                if op.cancelled:
                    op.answer = ""
                for name, (existed, value) in op.previous_attributes.items():
                    if existed:
                        setattr(op.window, name, value)
                    elif hasattr(op.window, name):
                        delattr(op.window, name)
                op.previous_attributes.clear()
                if op.private_child:
                    op.window._coordination_managed = True
                    op.window._coordination_allowed_actions = ()
                    op.window._coordination_history_read_only = True
                changed.append(op)
            else:
                active = True
        if not active:
            self._timer.stop()
        for op in changed:
            for window in (op.parent_window,
                           self._window(op.session_id, op.store.sessions_root)):
                if window is not None and isValid(window):
                    window.conversations.refresh()
        if changed:
            self.changed.emit()
        self._evict()

    def _evict(self, *, protected_window=None):
        # Retain active receipts and their task quotas. Old drained private
        # owners may be reconstructed from their durable private transcript.
        for key, op in tuple(self._operations.items()):
            if len(self._operations) <= 128:
                break
            if (op.window is protected_window or not self._complete(op)
                    or (isValid(op.window) and op.window.isVisible())
                    or (op.created_owner and isValid(op.window) and not owner_drained(op.window))
                    or any(not self._complete(other) and other.root_session == op.root_session
                           and other.family_root == op.family_root for other in self._operations.values())):
                continue
            self._operations.pop(key)
            retained = any(other.window is op.window for other in self._operations.values())
            if (op.created_owner and not retained and isValid(op.window)
                    and owner_drained(op.window)):
                self._owners.pop(_key(op.window), None)
                op.window.close()
                op.window.deleteLater()
        live_counts = {(op.family_root, op.root_session, str(_metadata(op.store).get("root_task_id") or op.parent_task))
                       for op in self._operations.values()}
        for owner in self._owners.values():
            window = owner.window()
            if window is not None and isValid(window) and window._task_state.phase in ACTIVE:
                live_counts.add((_family_root(window), _family(window),
                                 str(getattr(window, "_coordination_root_task", "") or window._task_state.task_id)))
        self._counts = {key: value for key, value in self._counts.items() if key in live_counts}
        for key, window in tuple(self._history_owners.items()):
            if len(self._history_owners) <= 32:
                break
            if window is not protected_window and not window.isVisible() and owner_drained(window):
                self._history_owners.pop(key)
                self._owners.pop(key, None)
                window.close()
                window.deleteLater()

    def subagents(self, parent):
        self._gui()
        if self._window(parent.store.session_id, parent.store.sessions_root) is not parent:
            return []
        rows = []
        operations = {op.session_id: op for op in self._operations.values()
                      if op.parent_session == parent.store.session_id
                      and op.parent_root == str(parent.store.sessions_root.resolve()) and op.private_child}
        for store in self._private_stores(parent):
            meta = _metadata(store)
            if meta.get("parent_session_id") != parent.store.session_id:
                continue
            op = operations.get(store.session_id)
            persisted = str(store.load_task_memory().get("phase") or "")
            rows.append({"operation_id": op.operation_id if op else "history:" + store.session_id,
                         "session_id": store.session_id, "label": str(meta.get("label", ""))[:LABEL_LIMIT],
                         "state": op.state if op else persisted if persisted in TERMINAL else "interrupted",
                         "terminal": self._complete(op) if op else True,
                         "cleanup_complete": self._complete(op) if op else True})
        return rows

    def open_child(self, parent, operation_id):
        self._gui()
        row = next((row for row in self.subagents(parent) if row["operation_id"] == operation_id), None)
        if row is None:
            raise ValueError("chat.operation_not_owned")
        store = self._store(parent, row["session_id"])
        target = self._window(store.session_id, store.sessions_root)
        if target is None:
            target = independent_owner(parent, store, new_chat=False, allowed_actions=())
            target._coordination_child_private = True
            target._coordination_history_read_only = True
            self.register(target)
            self._history_owners[_key(target)] = target
            self._evict(protected_window=target)
        if row["cleanup_complete"]:
            target._coordination_history_read_only = True
        return target

    def release_child(self, parent, operation_id):
        self._gui()
        row = next((row for row in self.subagents(parent) if row["operation_id"] == operation_id), None)
        if row is None:
            raise ValueError("chat.operation_not_owned")
        store = self._store(parent, row["session_id"])
        target = self._window(store.session_id, store.sessions_root)
        if target is not None:
            target.hide()
        self._evict()

    def cancel_child(self, parent, operation_id):
        self._gui()
        op = self._operations.get(operation_id)
        if (self._window(parent.store.session_id, parent.store.sessions_root) is not parent
                or op is None or op.parent_window is not parent or op.parent_session != parent.store.session_id
                or op.parent_root != str(parent.store.sessions_root.resolve())):
            raise ValueError("chat.operation_not_owned")
        self._cancel(op)
        return {"operation_id": op.operation_id, "state": op.state, "terminal": self._complete(op)}

    def protected_session_ids(self, sessions_root):
        self._gui()
        root = Path(sessions_root).resolve()
        protected = set()
        for op in self._operations.values():
            if self._complete(op):
                continue
            if op.store.sessions_root.resolve() == root:
                protected.add(op.session_id)
            if op.parent_root == str(root):
                protected.add(op.parent_session)
            if op.family_root == str(root):
                protected.add(op.root_session)
        return tuple(sorted(protected))

    def sessions_in_use(self, sessions_root):
        """Whole dialogues with a live owner: a window, even a hidden or a subagent's one, or an unfinished
        operation. Such a dialogue does not age."""
        root = Path(sessions_root).resolve()
        used = set(self.protected_session_ids(root))
        for (owner_root, session_id), entry in self._owners.items():
            window = entry.window()
            if window is not None and isValid(window):
                whole_root, whole_id = owning_dialogue(owner_root, session_id)
                if whole_root == root:
                    used.add(whole_id)
        return used

    def focus(self, session_id, requester):
        self._gui()
        source = self._current(requester) if isinstance(requester, ChatOrigin) else requester
        if source is None or not self._may_navigate(source):
            return False
        try:
            self._store(source, session_id)
        except ValueError:
            return False
        target = self._window(session_id, source.store.sessions_root)
        if target is None:
            return False
        target.bring_to_person()
        return True

    def history_projection(self, session_id, *, requester):
        self._gui()
        if self._window(requester.store.session_id, requester.store.sessions_root) is not requester:
            raise ValueError("chat.origin_unavailable")
        store = self._store(requester, session_id)
        meta = _metadata(store)
        operation = next((op for op in reversed(tuple(self._operations.values()))
                          if op.session_id == session_id), None)
        if operation is None and not meta.get("parent_session_id"):
            return {}
        return {"parent_session_id": str(meta.get("parent_session_id") or ""),
                "root_session_id": str(meta.get("root_session_id") or session_id),
                "label": str(meta.get("label", ""))[:LABEL_LIMIT],
                "status": operation.state if operation is not None else "idle"}

    def can_open_history(self, session_id, *, requester, read_only=False):
        """Whether a person may switch the window to this dialogue. Agents only have _store()."""
        self._gui()
        if not self._may_navigate(requester):
            return False
        target = self._window(session_id, requester.store.sessions_root)
        if target is not None and target is not requester and not read_only:
            return False
        try:
            store = AgentWorkspaceStore(sessions_root=requester.store.sessions_root,
                session_id=session_id, mirror_project_history=False)
        except ValueError:
            return False
        current, meta = requester._session_metadata(), _metadata(store)
        processing, connected = meta.get("category") == "image_processing", with_connected_agent(meta)
        # The chat of the ROI continues its dialogue; any other window only reads it.
        if read_only != (connected or processing and current.get("category") != "image_processing"):
            return False
        if processing or connected:
            return in_history(current, meta)
        try:
            self._store(requester, session_id)
        except ValueError:
            # A direct human navigation gesture may bind an ordinary inactive
            # projectless history to the current owner. Agent reads do not use
            # this exception and cannot treat all empty project paths as equal.
            if requester.context.project_path or requester.context.metadata.get("roi_target"):
                return False
            try:
                binding = ConversationStore(store).read()
            except ValueError:
                return False
            if (not store.paths.session_json.is_file() or meta.get("project_path")
                    or not same_history_scope(current, meta)
                    or meta.get("competence", "agent") != requester.context.competence
                    or meta.get("parent_session_id") or binding.get("project_path")):
                return False
        return True


def conversation_coordinator():
    app = QApplication.instance()
    if not isinstance(app, QApplication) or QThread.currentThread() != app.thread():
        raise RuntimeError("chat.gui_thread_required")
    coordinator = getattr(app, "_screph_conversation_coordinator", None)
    if coordinator is None:
        coordinator = ConversationCoordinator(app)
        app._screph_conversation_coordinator = coordinator
    return coordinator
