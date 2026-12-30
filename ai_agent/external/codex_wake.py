"""Route new submissions to the last Codex thread that worked in this Screph dialogue."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
import tempfile
import threading
from uuid import uuid4

from runtime.agent_hosts.mcp_server import McpToolResult

from .message_tools import INBOX, REPLY

logger = logging.getLogger(__name__)


def _queue(settings, thread, notice, pictures):
    from runtime.agent_hosts.chats import codex_executable
    from runtime.agent_hosts.codex.account_profile import existing_account_home
    from runtime.agent_hosts.codex.errors import CodexError
    from runtime.agent_hosts.codex.policy import child_environment
    from runtime.agent_hosts.codex.rpc import CodexRpcClient

    executable = codex_executable(settings)
    home = existing_account_home()
    if not executable or not home.is_dir():
        logger.warning("agent.codex.queue_unavailable")
        return
    inputs = [{"type": "text", "text": notice}]
    inputs.extend({"type": "image", "url": url} for url in pictures)
    # Prefer the live daemon. If it is absent, use the same persistent Codex queue
    # over stdio. Never run a second turn on an independent app server.
    for daemon in (True, False):
        command = [str(executable), "app-server"] + (["proxy"] if daemon else [])
        client = CodexRpcClient(command, cwd=tempfile.gettempdir(), env=child_environment(home))
        try:
            try:
                client.request("initialize", {
                    "clientInfo": {"name": "screph", "title": "Screph", "version": "1.0.0"},
                    "capabilities": {"experimentalApi": True}}, timeout=5)
                client.notify("initialized")
            except CodexError:
                if daemon:
                    continue
                raise
            if daemon:
                # A loaded idle thread can consume the submission immediately.
                # A running turn keeps its order; there is no interrupt or steer.
                client.request("thread/resume", {"threadId": thread})
            token = str(uuid4())
            result = client.request("thread/queue/add", {
                "threadId": thread, "clientUserMessageId": token, "input": inputs})
            if result["queuedSubmission"]["clientUserMessageId"] != token:
                logger.warning("agent.codex.queue_unconfirmed")
            else:
                logger.info("agent.codex.queued daemon=%s", daemon)
            return
        finally:
            client.close()


class CodexWake:
    """One per ApplicationControl. No route survives its instance or confers access."""

    def __init__(self, service, instance, closed_to, settings):
        self._service = service
        self._instance = instance
        self._closed_to = closed_to
        self._settings = settings
        self._routes = {}
        self._sessions = {}  # new dialogue addressed to an already selected MCP session
        self._named = set()  # dialogues whose chat has been looked up, with that chat
        self._guard = threading.Lock()
        self._closed = False
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="codex-notice")
        service.subscribe_sent(self._sent)

    def observe(self, name, args, client, answer, task_conversation=""):
        if name in ("screph_app_inspect_document", "screph_app_open_document", "screph_app_inspect_project"):
            if client.session and isinstance(answer, dict) and not answer.get("error_code"):
                with self._guard:
                    if not self._closed:
                        self._remember_session(client)
            return
        if name == "screph_app_task_tool":
            self.work(task_conversation, client, answer)
            return
        if name == INBOX and isinstance(answer, McpToolResult) and not answer.is_error:
            try:
                answer = json.loads(answer.content[0]["text"])
            except (TypeError, KeyError, ValueError, IndexError):
                return
        if not isinstance(answer, dict):
            return
        read_message = name == INBOX and not args.get("notify") and answer.get("events")
        if read_message or (name in ("screph_app_open_task", REPLY) and not answer.get("control_released")):
            self.work(answer.get("conversation_id"), client, answer)

    def _remember_session(self, client):
        if client.session:
            if thread := getattr(client, "codex_thread", ""):
                self._sessions[client.session] = thread
            else:
                self._sessions.pop(client.session, None)

    def work(self, conversation, client, answer):
        if not conversation or getattr(answer, "is_error", False) or (
                isinstance(answer, dict) and (answer.get("error_code") or answer.get("status") in
                                               ("blocked", "failed", "error"))):
            return
        # An application can have several selected agents. Honour the owner of the
        # actual dialogue, even for an authenticated task-only connection.
        if self._service.holder(conversation)["session"] != client.session:
            return
        with self._guard:
            if self._closed:
                return
            self._remember_session(client)
            if thread := getattr(client, "codex_thread", ""):
                self._routes[conversation] = (client.session, thread)
                if (conversation, thread) not in self._named:
                    self._named.add((conversation, thread))
                    self._worker.submit(self._remember_chat, conversation, thread)
            else:
                self._routes.pop(conversation, None)

    def _remember_chat(self, conversation, thread):
        """The person finds the chat by its name later; a chat that gives none is still found by its number."""
        from runtime.agent_hosts.chats import CODEX, ChatsUnavailable, codex_chat

        try:
            self._service.remember_chat(conversation, {"program": CODEX, "id": thread})
            chat = codex_chat(self._settings, thread)
            self._service.remember_chat(conversation, {
                "program": CODEX, "id": thread, "name": chat.name, "folder": chat.folder})
        except ChatsUnavailable:
            pass  # the reader has logged it
        except Exception as exc:
            logger.warning("agent.codex.chat_not_remembered type=%s", type(exc).__name__)

    def _sent(self, conversation, message):
        with self._guard:
            if self._closed:
                return
            route = self._routes.get(conversation)
            if not route:
                # The UI can create the first dialogue only when the person writes.
                # Never guess an agent by name or by the last shell in the process.
                session = self._service.holder(conversation)["session"]
                if not session or session not in self._sessions:
                    return
                route = self._routes[conversation] = (session, self._sessions[session])
            self._worker.submit(self._deliver, conversation, message, route)

    def _deliver(self, conversation, message, route):
        try:
            session, thread = route
            if self._closed_to() or not re.fullmatch(r"[a-z0-9]{6}-[1-9][0-9]*", message):
                return
            pending = self._service.notifications(session, conversation, message_id=message)
            if len(pending) != 1:
                return
            row = pending[0]
            with self._guard:
                if self._closed or self._routes.get(conversation) != route:
                    return
            notice = (f"Screph MCP {self._instance}, {message}. Before acting, check screph_app_inbox "
                      f"with conversation_id={conversation} in this instance. Reply through screph_app_reply."
                      f"\n\n{row['text']}")
            if row["attachments"]:
                notice += "\n\nScreph attachments (screph_app_resolve)\n" + row["attachments"]
            _queue(self._settings, thread, notice, row["pictures"])
        except Exception as exc:
            # Unknown receipt: leave the original in Screph. Never enqueue it twice.
            logger.warning("agent.codex.queue_error type=%s", type(exc).__name__)

    def close(self):
        self._service.unsubscribe_sent(self._sent)
        with self._guard:
            self._closed = True
            self._routes.clear()
            self._sessions.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)
