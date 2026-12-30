"""Process-wide projection of external MCP use for application chrome.

The authenticated broker and external task sessions report what an external
client does; Qt chrome (the Selector header indicator) only reads this
projection. It holds no grants, tokens or descriptors and never authorizes
anything. MCP over streamable HTTP is stateless here, so "in use" means a
recent authenticated call or a live controlled task, not an open socket.
Whether a client is still there is told by the signal of Screph's stdio wrapper.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from threading import Lock
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot

from runtime.agent_hosts.chats import CLAUDE_CODE, CODEX

from .chat_names import ChatNames

if TYPE_CHECKING:
    from runtime.agent_hosts.mcp_server import McpClient

# Agents think for minutes between calls; keep the indicator visible meanwhile.
RECENT_CALL_SECONDS = 600
CONNECTED_SECONDS = 45  # the wrapper signals every 15 seconds
MAX_CLIENTS = 32
CHAT_STATE_SECONDS = 90  # older news about a chat say nothing about this moment


@dataclass(frozen=True)
class ExternalTaskSummary:
    task_id: str
    objective: str
    execution: str
    mode: str
    status: str


@dataclass(frozen=True)
class ExternalClientRecord:
    """One client process by the name it gave itself; display only.

    A client without Screph's stdio wrapper has no ``session``: its processes of
    one name are one record, and it never counts as connected.
    """

    name: str
    session: str
    first_seen: datetime
    last_seen: datetime  # its last call or signal
    last_call: datetime | None
    requests: int
    connected: bool
    working: bool  # called a tool lately
    last_tool: str = ""
    # Its chat, as Claude Code itself names it, or the number alone in Codex; empty when nobody knows.
    chat_id: str = ""
    chat_name: str = ""
    chat_folder: str = ""
    chat_state: str = ""  # busy, idle or waiting; empty also when the news are old


class _Client:
    def __init__(self, client: McpClient, now: float, wall: datetime):
        self.client = client
        self.first_seen = self.last_seen = wall
        self.seen_at = now
        self.last_call: datetime | None = None
        self.called_at = float("-inf")
        self.last_tool = ""
        self.requests = 0
        self.gone = not client.session
        self.codex_thread = ""  # its calls name the chat, its signs of life do not

    def seen(self, client: McpClient, now: float, wall: datetime) -> None:
        self.client, self.seen_at, self.last_seen = client, now, wall
        self.codex_thread = client.codex_thread or self.codex_thread
        self.gone = not client.session

    def connected(self, now: float) -> bool:
        return not self.gone and now - self.seen_at <= CONNECTED_SECONDS

    def record(self, now: float, names: ChatNames) -> ExternalClientRecord:
        connected = self.connected(now)
        known = (names.find(self.client.session, self.client.process)
                 if connected and self.client.process and client_title(self.client.name) == CLAUDE_CODE else None)
        chat = known.chat if known is not None else None
        # A call tells more about the agent than what its chat was doing before it.
        fresh = known is not None and now - known.read_at <= CHAT_STATE_SECONDS and self.called_at < known.read_at
        return ExternalClientRecord(self.client.name, self.client.session, self.first_seen, self.last_seen,
                                    self.last_call, self.requests, connected,
                                    now - self.called_at <= RECENT_CALL_SECONDS, self.last_tool,
                                    chat.chat_id if chat else self.codex_thread, chat.name if chat else "",
                                    chat.folder if chat else "",
                                    chat.state if fresh else "")


class ExternalAgentActivity(QObject):
    changed = Signal()
    access_changed = Signal()  # the person has opened or closed Screph to connected agents
    _call_recorded = Signal()
    _connection_changed = Signal()
    _names_changed = Signal()  # from the thread which has read them

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._lock = Lock()
        self._last_call_at: float | None = None
        self._last_tool = ""
        self._calls = 0
        self._clients: dict[str, _Client] = {}  # by session, or by name without one
        self._names = ChatNames(self._names_changed.emit)
        self._names_changed.connect(self.changed)
        self._tasks: tuple[ExternalTaskSummary, ...] = ()
        self._interrupted_presentations = 0
        self._last_interrupted = ""
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.timeout.connect(self.changed)
        self._call_recorded.connect(self._after_call)
        # A client which is killed says nothing: only its silence tells.
        self._silence = QTimer(self)
        self._silence.setInterval(CONNECTED_SECONDS * 1000 // 3)
        self._silence.timeout.connect(self._watch_connections)
        self._connected: frozenset[str] = frozenset()
        self._connection_changed.connect(self._watch_connections)

    def record_call(self, tool: str, client: McpClient | None = None) -> None:
        """Thread-safe: MCP callbacks run on transport worker threads."""
        if tool == "screph_app_status" and client is not None and not (client.session or client.name):
            return  # the search for running instances and the check of the recorded command, not an agent
        now, wall = time.monotonic(), datetime.now()
        with self._lock:
            self._last_call_at = now
            self._last_tool = str(tool or "")[:120]
            self._calls += 1
            row = self._see(client, now, wall) if client is not None else None
            if row is not None:
                row.called_at, row.last_call, row.last_tool = now, wall, self._last_tool
                row.requests += 1
                # The clock may stand still between two calls: the order of the rows tells the later one.
                key = client.session or client.name
                self._clients[key] = self._clients.pop(key)
        self._call_recorded.emit()

    def client_signal(self, client: McpClient, kind: str) -> None:
        """Thread-safe: a sign of life or a goodbye of the wrapper. Neither is a call."""
        now, wall = time.monotonic(), datetime.now()
        with self._lock:
            known = self._clients.get(client.session)
            before = known is not None and known.connected(now)
            row = self._see(client, now, wall)
            if row is None:
                return
            row.gone = kind == "bye"
            after = row.connected(now)
        if before != after:
            self._connection_changed.emit()

    def connected(self, session: str) -> bool:
        with self._lock:
            row = self._clients.get(session)
            return row is not None and row.connected(time.monotonic())

    def sessions(self) -> tuple[ExternalClientRecord, ...]:
        """Client processes which this program has seen, the last to call first."""
        with self._lock:
            return tuple(row for row in self._history(time.monotonic()) if row.session)

    def _see(self, client: McpClient, now: float, wall: datetime) -> _Client | None:
        key = client.session or client.name
        if not key:
            return None  # a single command, not an agent at work
        row = self._clients.get(key)
        if row is None:
            row = self._clients[key] = _Client(client, now, wall)
            if len(self._clients) > MAX_CLIENTS:
                self._clients.pop(min((name for name in self._clients if name != key), key=lambda name: (
                    self._clients[name].connected(now), self._clients[name].seen_at)))
        row.seen(client, now, wall)
        return row

    def _history(self, now: float) -> tuple[ExternalClientRecord, ...]:
        rows = sorted(reversed(self._clients.values()), key=lambda row: (row.called_at, row.seen_at), reverse=True)
        return tuple(row.record(now, self._names) for row in rows)

    @Slot()
    def _watch_connections(self) -> None:
        now = time.monotonic()
        with self._lock:
            connected = frozenset(key for key, row in self._clients.items() if row.connected(now))
        if bool(connected) != self._silence.isActive():
            self._silence.start() if connected else self._silence.stop()
        if connected != self._connected:
            self._connected = connected
            self.changed.emit()

    @Slot()
    def _after_call(self) -> None:
        self._expiry.start(RECENT_CALL_SECONDS * 1000 + 50)
        self.changed.emit()

    def update_tasks(self, tasks: tuple[ExternalTaskSummary, ...]) -> None:
        tasks = tuple(tasks)
        with self._lock:
            if tasks == self._tasks:
                return
            self._tasks = tasks
        self.changed.emit()

    def record_interrupted_presentation(self, kind: str) -> None:
        with self._lock:
            self._interrupted_presentations += 1
            self._last_interrupted = str(kind or "")[:120]
        self.changed.emit()

    def snapshot(self) -> dict:
        with self._lock:
            age = None if self._last_call_at is None else max(0.0, time.monotonic() - self._last_call_at)
            live = tuple(task for task in self._tasks if task.status not in {"completed", "failed", "cancelled"})
            history = self._history(time.monotonic())
            clients = tuple(record.name for record in history if record.working and record.name)
            in_use = bool(live) or (age is not None and age <= RECENT_CALL_SECONDS)
            return {
                "in_use": in_use,
                "clients": clients,
                # Most recent first; kept after the agent goes idle.
                "client_history": history,
                # The agent working with this instance now: the latest client in use.
                "current_client": clients[0] if in_use and clients else "",
                "last_client": next((record.name for record in history if record.requests), ""),
                "seconds_since_last_call": age,
                "last_tool": self._last_tool,
                "calls": self._calls,
                "tasks": live,
                "interrupted_presentations": self._interrupted_presentations,
                "last_interrupted": self._last_interrupted,
            }


_activity: ExternalAgentActivity | None = None


_activity_lock = Lock()


def external_agent_activity() -> ExternalAgentActivity:
    """One projection per process; its slots and timer live on the GUI thread."""
    global _activity
    with _activity_lock:
        if _activity is None:
            activity = ExternalAgentActivity()
            app = QCoreApplication.instance()
            if app is not None and activity.thread() is not app.thread():
                activity.moveToThread(app.thread())
            _activity = activity
        return _activity


def client_title(name: str) -> str:
    """The name people know the agent by; a client calls itself ``claude-code``."""
    for prefix, title in (("claude-code", CLAUDE_CODE), ("codex", CODEX)):
        if name.lower().startswith(prefix):
            return title
    return name or QCoreApplication.translate("ExternalAgentActivity", "Агент")


def call_label(name: str, arguments: dict | None) -> str:
    """Name the domain operation behind task relays, never their arguments."""
    arguments = arguments if isinstance(arguments, dict) else {}
    if name == "screph_app_task_tool":
        name = str(arguments.get("tool") or name)
        arguments = arguments.get("arguments") if isinstance(arguments.get("arguments"), dict) else {}
    if name == "screph_call":
        return str(arguments.get("name") or name)
    return str(name)
