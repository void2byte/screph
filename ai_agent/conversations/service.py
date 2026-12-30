"""Conversations with connected agents, usable without a window or a task (ADR-051).

The agent broker calls this from its worker threads, the windows through a worker of
their own. Nothing here creates Qt objects. Every command reads what other programs have
added, checks the rules of ``message_log`` and writes one row, all under one lock.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any, Callable, Iterable, Iterator, Mapping
from uuid import uuid4

import psutil

from project_core.locking import LockUnavailableError
from runtime.agent_hosts.general_stop import general_stop
from ui_common.context_picker.objects import object_target

from ..chat.history_publication import BackgroundHistoryPublication
from ..chat.workspace_store import AgentWorkspaceStore, default_sessions_root
from . import inbox_pages
from .message_log import QUEUED, WITHDRAWN, WORKING, MessageLog, MessageRefused, Notice, Place, UserMessage
from .message_rows import MessageRows
from .store import ConversationStore

logger = logging.getLogger(__name__)

SESSION_PREFIX = "external_"
CODE_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"  # nothing that reads as another character
# About ten thousand tokens of mixed text: Claude Code and Codex pass that much on uncut.
MAX_ANSWER_CHARS = 24_000
MAX_TEXT_CHARS = 16_000
MAX_WAIT_SECONDS = 25.0
MAX_WAITING_CALLS = 4
MARK_SECONDS = 0.3  # how long an answer of any tool may wait for its mark
IMAGE_SUFFIXES = {"image/png": ".png", "image/jpeg": ".jpg"}
PROGRAM = f"{os.getpid()}-{psutil.Process().create_time()}"


@dataclass(frozen=True)
class ConversationProject:
    """An unsaved project has no path, so its document in this run of the program names it."""

    path: str = ""
    document: str = ""

    @classmethod
    def opened(cls, path: str, generation: int) -> ConversationProject:
        """``generation`` numbers the documents opened in this run of the program."""
        return cls(path=path) if path else cls(document=f"{PROGRAM}:{generation}")

    def owns(self, metadata: Mapping[str, Any]) -> bool:
        path = metadata.get("project_path", "")
        return path == self.path and (bool(path) or metadata.get("document", "") == self.document)


@dataclass(frozen=True)
class MessageImage:
    """A picture the person saw beside the message before sending it."""

    data: bytes
    mime_type: str
    width: int
    height: int
    kind: str = "object"  # or "overview", "file"
    objects: tuple[int, ...] = ()  # the numbers of the objects it shows
    frame: Mapping[str, Any] = field(default_factory=dict)  # the frame it was taken from


class _Conversation(MessageRows):
    """A dialogue with a connected agent, as far as this program has read it."""

    def __init__(self, store: AgentWorkspaceStore, binding: Mapping[str, Any]) -> None:
        super().__init__(store, str(binding["conversation_id"]))
        self.log.holder = {"session": binding["client_session"], "name": binding["agent"], "former": ""}
        self.chat: Mapping[str, str] = binding["chat"]
        self.halts: list[str] = []  # stops and withdrawals on their way to the file
        self.stop_not_written = False  # the file could not take the last stop; it holds all the same
        # Client processes that were refused the conversation, by session; None when the person has said no.
        self.claims: dict[str, str | None] = {}

    @property
    def stopped(self) -> bool:
        return self.log.stopped or self.stop_not_written

    @property
    def metadata(self) -> dict[str, Any]:
        return self.store.load_session_metadata()


class ConversationService:
    def __init__(self, sessions_root: str | Path | None = None, *,
                 connected: Callable[[str], bool] = lambda session: False) -> None:
        self.connected = connected
        self.root = Path(sessions_root) if sessions_root else default_sessions_root()
        # No window yet: what an agent begins now belongs to the first document of this run.
        self._project = ConversationProject.opened("", 0)
        self._project_guard = threading.Lock()  # never held while anything is read or written
        self._changed = threading.Condition(threading.RLock())
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="conversations")
        self._conversations: dict[str, _Conversation] = {}
        self._root_stamp = None
        self._tasks: dict[str, _Conversation] = {}
        self._waiting: dict[str, object] = {}
        self._waiting_calls = 0
        self._closed = False
        self._listeners: list[Callable[[str], None]] = []
        self._sent: list[Callable[[str, str], None]] = []
        self._submitted_here: set[str] = set()

    # -- the project

    @property
    def project(self) -> ConversationProject:
        """The open one. The GUI thread sets it when a project is opened or created."""
        return self._project

    @project.setter
    def project(self, value: ConversationProject) -> None:
        with self._project_guard:
            self._project = value

    def project_saved(self, previous: ConversationProject, path: str, *, whole: bool) -> None:
        """Dialogues go with their project to its new file.

        ``whole``: it is still the same project, saved for the first time or reached through
        another of its files. A copy under another name takes only what is unfinished.
        """
        with self._changed:
            self._look()
            for conversation in self._conversations.values():
                conversation.refresh()
                if previous.owns(conversation.metadata) and (whole or conversation.log.unfinished):
                    _move(conversation.store, previous.path, path)
            with self._project_guard:
                if self._project == previous:  # otherwise another project has been opened since
                    self._project = ConversationProject(path)
            self._changed.notify_all()
        if whole and self.root.is_dir():  # the embedded agent's; the unfinished ones are moved by their windows
            for entry in os.scandir(self.root):
                if entry.is_dir() and not entry.name.startswith(SESSION_PREFIX):
                    store = self._store(entry.name)
                    if previous.owns(store.load_session_metadata()):
                        _move(store, previous.path, path)

    # -- the person

    def create(self, *, session: str, agent: str) -> str:
        """A conversation with a connected client that has none in the open project.

        Without a ``session`` it waits for the first client which comes with its number.
        """
        with self._changed:
            return self._create(session, agent).id

    def remember_chat(self, conversation_id: str, chat: Mapping[str, str]) -> None:
        """The own chat of the agent: ``program``, ``id``, ``name``, ``folder`` and ``place``, as far as known.

        By it the person finds the chat and opens it again. It tells nothing about who may read the
        conversation. What is not given stays while the chat is the same one.
        """
        with self._changed:
            conversation = self._known(conversation_id)
            known, new = conversation.chat, {key: str(value) for key, value in chat.items() if value}
            other = new.get("program", known.get("program")) != known.get("program") or (
                known.get("id") and new.get("id") and known["id"] != new["id"])
            chat = new if other else {**known, **new}
            if chat != known:
                holder = conversation.log.holder
                ConversationStore(conversation.store).bind_external(
                    conversation.id, agent=holder["name"], client_session=holder["session"], chat=chat)
                conversation.chat = chat
                self._tell(conversation)

    def send(self, conversation_id: str, text: str, *, channel: str = "text", objects: Iterable[Mapping] = (),
             images: Iterable[MessageImage] = (), answers: str = "",
             expected_dialogue: tuple[str, str] | None = None) -> str:
        with self._command(conversation_id) as (conversation, log):
            # A message written over a particular step belongs to that dialogue and
            # its holder, even if a handover happened while the person was typing.
            if expected_dialogue is not None and expected_dialogue != (conversation.store.session_id, log.holder["session"]):
                raise MessageRefused("dialogue_changed")
            row = log.send(answers=answers)
            self._write(conversation, row, **_user_message(conversation.store, text, channel, objects, images))
            conversation.stop_not_written = False
            self._submitted_here.add(row["id"])
        # Only a new submission in this program instance may wake a client.
        # Edits, history reads, task status and a shared on-disk log never do.
        for listener in tuple(self._sent):
            try:
                listener(conversation_id, row["id"])
            except Exception:
                logger.warning("agent.conversation.notice_unavailable")
        return row["id"]

    def subscribe_sent(self, listener: Callable[[str, str], None]) -> None:
        self._sent.append(listener)

    def unsubscribe_sent(self, listener: Callable[[str, str], None]) -> None:
        self._sent.remove(listener)

    def edit(self, conversation_id: str, message_id: str, text: str) -> None:
        """Another text of a message which the agent has not received; what is attached to it stays."""
        with self._command(conversation_id) as (conversation, log):
            row = log.edit(message_id)
            attached = conversation.rows[message_id]["metadata"]
            check_message(text, bool(attached["objects"] or attached["images"]))
            self._write(conversation, row, role="user", content=text, kind="agent_message", metadata=attached)

    def withdraw(self, conversation_id: str, message_id: str) -> str:
        """The task that has to end with the message, if there is one."""
        with self._command(conversation_id) as (conversation, log):
            row = log.withdraw(message_id)
            self._write(conversation, row)
            return row["closes"]

    def stop(self, conversation_id: str) -> str:
        """The task that has to end, if there is one."""
        with self._command(conversation_id) as (conversation, log):
            row = log.stop()
            self._write(conversation, row)
            conversation.stop_not_written = False
            return row["closes"] if row else ""

    def resume(self, conversation_id: str) -> None:
        with self._command(conversation_id) as (conversation, log):
            self._write(conversation, log.resume())
            conversation.stop_not_written = False

    def dismiss_question(self, conversation_id: str, question_id: str) -> None:
        with self._command(conversation_id) as (conversation, log):
            self._write(conversation, log.dismiss_question(question_id))

    def hand_over(self, conversation_id: str, *, session: str, agent: str) -> None:
        """The person gives the conversation to another client process; the former cannot take it back."""
        with self._command(conversation_id) as (conversation, log):
            former = log.holder["session"]
            if session != former:
                self._take(conversation, session, agent, former=former)
            conversation.claims = {other: None for other, name in conversation.claims.items()
                                   if name is None and other != session}

    def keep(self, conversation_id: str, session: str) -> None:
        """The person leaves the conversation as it is and is not asked about this client process again."""
        with self._changed:
            self._known(conversation_id).claims[session] = None

    # -- the agent

    def inbox(self, client, *, conversation_id: str = "", cursor: str = "", timeout_seconds: float = 0,
              cancelled: threading.Event | None = None) -> dict[str, Any]:
        """What the agent has not finished, or with ``cursor`` what came after it."""
        after = None
        if cursor:
            conversation_id, after = _parse_cursor(cursor, conversation_id)
        deadline = time.monotonic() + min(max(float(timeout_seconds), 0), MAX_WAIT_SECONDS)
        token, place, named = object(), "", bool(conversation_id)
        answer = {"conversation_id": "", "events": [], "cursor": "", "has_more": False}
        with self._changed:
            waits = timeout_seconds > 0 and self._waiting_calls < MAX_WAITING_CALLS
            self._waiting_calls += waits
            try:
                while True:
                    if place and self._waiting.get(place) is not token:
                        return {**answer, "superseded": True}
                    if place and conversation_id and self.holder(conversation_id)["session"] != client.session:
                        return {**answer, "events": [{"event": "conversation_taken"}]}
                    conversation = self._find(client, conversation_id)
                    over = cancelled is not None and cancelled.is_set()
                    if conversation is not None and (not place or not over and (
                            conversation.log.events(after) or _behind_general_stop(conversation.log))):
                        conversation_id = conversation.id
                        answer = self._read(conversation, after)
                    left = deadline - time.monotonic()
                    if answer["events"] or left <= 0 or not waits or self._closed or over:
                        if not named:
                            extra = self._elsewhere(client.session)
                            if extra and inbox_pages.size(extra) > MAX_ANSWER_CHARS - inbox_pages.size(answer) - 1536:
                                extra = {"other_projects_total": len(extra["other_projects"])}
                            answer.update(extra)
                        return answer
                    here = conversation.id if conversation is not None else client.session
                    if here != place:
                        self._leave(place, token)
                        place, self._waiting[here] = here, token
                        self._changed.notify_all()
                    self._changed.wait(min(left, 1.0))
            finally:
                self._waiting_calls -= waits
                self._leave(place, token)

    def reply(self, client, *, key: str, outcome: str, conversation_id: str = "", message_id: str = "",
              text: str = "", objects: Iterable[Mapping] = (), needs: Iterable = (),
              results: Iterable[Mapping] = (), task_id: str = "") -> dict[str, Any]:
        if outcome != WORKING and not text.strip():
            raise MessageRefused("text_required")
        if len(text) > MAX_TEXT_CHARS:
            raise MessageRefused("text_too_long", limit=MAX_TEXT_CHARS)
        said = {"outcome": outcome, "message_id": message_id, "objects": list(objects), "needs": list(needs),
                "results": list(results), "task_id": task_id}
        digest = hashlib.sha256(json.dumps([said, text], sort_keys=True).encode()).hexdigest()
        with self._changed:
            conversation = self._named(client, conversation_id, message_id)
            with self._writing(conversation) as log:
                row = log.reply(outcome, key=key, digest=digest, message_id=message_id, task_id=task_id)
                if row is not None:
                    attached = conversation.rows[message_id]["metadata"]["objects"] if message_id else ()
                    _check_reply_links(said, attached)
                self._write(conversation, row, role="assistant", content=text, kind="agent_reply", metadata=said)
                message = log.messages.get(message_id)
                return {"conversation_id": conversation.id, "reply_id": log.replies[key][1],
                        "message_state": message.state if message else ""}

    def message(self, client, message_id: str) -> dict[str, Any]:
        """One message with everything the person attached to it."""
        with self._changed:
            conversation, message = self._given(client, message_id)
            row = conversation.rows[message_id]
            return {"message_id": message_id, "state": message.state, "text": row["content"],
                    **row["metadata"], "images": _images(row)}

    def read_part(self, client, ref: Mapping[str, Any]) -> dict[str, Any]:
        """Only issued messages, replies and notices of this client's conversation are addressable."""
        subject, field, offset = ref["id"], ref["field"], ref["offset"]
        with self._changed:
            owner = subject.partition(".")[0].partition("-")[0]
            if not self.project.owns(self._known(owner).metadata):
                raise MessageRefused("conversation_unknown")
            conversation = self._find(client, owner)
            if field == "questions":
                value = self._questions(conversation)
            elif field == "message_ids":
                _, place = _parse_cursor(subject, owner)
                notice = next((item for item in conversation.log.notices if item.place == place), None)
                if notice is None:
                    raise MessageRefused("cursor_invalid")
                value = list(notice.withdrawn)
            else:
                message = conversation.log.messages.get(subject)
                if message is not None and message.delivered_row and message.state != WITHDRAWN:
                    if field == "text":
                        value = conversation.rows[subject]["content"]
                    elif field in ("tasks", "images"):
                        value = self._event(conversation, message).get(field, [])
                    else:
                        raise MessageRefused("message_unknown")
                elif field == "text" and any(reply == subject for _, reply in conversation.log.replies.values()):
                    value = conversation.rows[subject]["content"]
                else:
                    raise MessageRefused("message_unknown")
            text = value if field == "text" else json.dumps(value, ensure_ascii=False)
            # A mutable list may change between calls. Never splice parts of different snapshots.
            stamp = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if offset < 0 or offset > len(text) or ref.get("revision", stamp) != stamp:
                raise MessageRefused("cursor_invalid")
            part = inbox_pages.text_page(text, offset, MAX_ANSWER_CHARS - 512)
            answer = {"format": "text" if field == "text" else "json", "text": part}
            if offset + len(part) < len(text):
                answer["next_ref"] = {**inbox_pages.reference(subject, field, offset + len(part)), "revision": stamp}
            return answer

    def image(self, client, message_id: str, number: int) -> tuple[str, bytes]:
        """Type and bytes of a picture of the message; no other picture is given without a consent."""
        with self._changed:
            conversation, _message = self._given(client, message_id)
            for image in conversation.rows[message_id]["metadata"]["images"]:
                if image["image"] == number:
                    path = message_image_path(conversation.store.paths.attachment_files_dir, image)
                    kind = next(kind for kind, suffix in IMAGE_SUFFIXES.items() if suffix == path.suffix)
                    return kind, path.read_bytes()
        raise MessageRefused("image_unknown")

    def _given(self, client, message_id: str) -> tuple[_Conversation, UserMessage]:
        conversation = self._named(client, "", message_id)
        message = conversation.log.messages.get(message_id)
        if message is None or message.state == QUEUED:
            raise MessageRefused("message_unknown")
        return conversation, message

    def notifications(self, session: str, conversation_id: str = "", *, message_id: str = "") -> list[dict]:
        """A searchable copy for the current agent, without a receipt, cursor change or claim.

        Only the instance-local queue worker can request picture bytes for a specific
        submission. An MCP channel receives text and attachment descriptions only.
        """
        with self._changed:
            if self._closed or general_stop().active():
                return []
            self._look()
            if conversation_id:
                item = self._conversations.get(conversation_id)
                candidates = [item] if item is not None else []
            else:
                candidates = self._of(session)
            notices = []
            for item in candidates:
                if not self.project.owns(item.metadata):
                    continue
                item.refresh()
                if (item.log.holder["session"] != session or item.stopped or item.log.halted or item.halts
                        or self._waits(item)):
                    continue
                for message in item.log.messages.values():
                    if (message.id not in self._submitted_here or message.state != QUEUED
                            or message_id and message_id != message.id):
                        continue
                    row = item.rows[message.id]
                    copy = {"conversation_id": item.id, "message_id": message.id, "text": row["content"],
                            "attachments": _notice_attachments(row)}
                    if message_id:
                        copy["pictures"] = _notice_pictures(item.store.paths.attachment_files_dir, row)
                    notices.append(copy)
            return notices

    def pending(self, client, conversation_id: str = "") -> dict[str, int]:
        """What waits for this agent in the open project; empty when nothing does.

        Every tool answer carries it, so it does not wait for a disk that is busy: the next answer tells.
        """
        if not self._changed.acquire(timeout=MARK_SECONDS):
            return {}
        try:
            self._look()
            if conversation_id:
                mine = [self._conversations[conversation_id]] if conversation_id in self._conversations else []
            else:
                mine = self._of(client.session)
            total = {"new": 0, "working": 0, "events": 0}
            for conversation in mine:
                conversation.refresh()
                for name, count in conversation.log.pending().items():
                    total[name] += count
        finally:
            self._changed.release()
        return total if any(total.values()) else {}

    # -- its tasks

    def open_task(self, client, task_id: str, *, conversation_id: str = "",
                  message_id: str = "") -> tuple[str, AgentWorkspaceStore]:
        """The conversation the task writes to. A task without one begins a conversation."""
        if general_stop().active():
            raise MessageRefused("all_stopped")
        with self._changed:
            conversation = self._named(client, conversation_id, message_id)
            metadata = conversation.metadata
            if not self.project.owns(metadata):
                raise MessageRefused("other_project", project_path=metadata.get("project_path", ""))
            if conversation.stopped:
                raise MessageRefused("agent_stopped")
            with self._writing(conversation) as log:
                self._write(conversation, log.open_task(task_id, message_id, program=PROGRAM))
            self._tasks[task_id] = conversation
            return conversation.id, conversation.store

    def use(self, client, conversation_id: str) -> None:
        """The tasks of a conversation belong to the client that holds it: refuse another one, or let
        it take over from a client that is gone.

        A client without a session cannot have learned the number of a task from a list, so it may.
        """
        if client.session and self.holder(conversation_id)["session"] != client.session:
            with self._changed:
                self._find(client, conversation_id)

    def task_open(self, task_id: str) -> bool:
        """Whether the task may still work. Answers without waiting for a lock."""
        conversation = self._tasks.get(task_id)
        task = conversation.log.tasks.get(task_id) if conversation is not None else None
        return task is not None and task.open

    def begin_change(self, task_id: str) -> None:
        """Before the task changes the project. A change that fails is still recorded as begun."""
        with self._changed:
            if refused := self.change_refusal(task_id):
                raise refused
            conversation = self._tasks[task_id]
            with self._writing(conversation) as log:
                log.check_change(task_id)
                self._write(conversation, log.changed(task_id))

    def change_refusal(self, task_id: str) -> MessageRefused | None:
        """The same rules without waiting for a lock: asked in the GUI thread before each change."""
        conversation = self._tasks.get(task_id)
        if conversation is None:
            return MessageRefused("task_closed")
        halts = (*("all_stopped",) * general_stop().active(), *conversation.halts,
                 *("agent_stopped",) * conversation.stop_not_written)
        if halts:
            return MessageRefused(halts[0])
        try:
            conversation.log.check_change(task_id)
        except MessageRefused as refused:
            return refused
        return None

    def record_change(self, task_id: str, action: str, status: str, *, begins: bool = False) -> None:
        """What became of a change. ``begins``: it did not come through ``begin_change``."""
        with self._changed:
            conversation = self._tasks.get(task_id)
            if conversation is not None:
                with self._writing(conversation) as log:
                    if begins:
                        self._write(conversation, log.changed(task_id))
                    self._write(conversation, log.change_result(task_id, action, status))

    def decide(self, task_id: str, *, applied: bool) -> None:
        with self._changed:
            conversation = self._task_conversation(task_id)
            with self._writing(conversation) as log:
                self._write(conversation, log.decide(task_id, applied=applied))

    def end_task(self, task_id: str, reason: str) -> None:
        with self._changed:
            conversation = self._tasks.pop(task_id, None)
            if conversation is not None:
                with self._writing(conversation) as log:
                    self._write(conversation, log.end_task(task_id, reason))

    # -- the stop of all agents

    def follow_general_stop(self) -> None:
        """The person stopped all agents or let them go on: what was in work is withdrawn, what waited is offered."""
        with self._changed:
            self._look()
            for conversation in self._conversations.values():
                try:
                    conversation.refresh()
                    if ((conversation.log.unfinished or conversation.log.all_stopped)
                            and _behind_general_stop(conversation.log)):
                        with self._writing(conversation):
                            pass  # it writes the row itself
                except OSError:  # The stop holds without the row; the next command writes it.
                    logger.exception("agent.conversation.general_stop_not_written id=%s", conversation.id)
            self._changed.notify_all()

    # -- from the GUI thread

    def post(self, command: Callable, *args: Any, **kwargs: Any) -> Future:
        """Run a command in the worker of the windows, after the ones given before it."""
        try:
            future = self._worker.submit(command, *args, **kwargs)
        except RuntimeError:  # the program is closing
            future = Future()
            future.cancel()
            return future
        future.add_done_callback(_log_failure)
        return future

    def flush(self) -> None:
        """Worker thread: what the windows have asked for so far is written when this returns."""
        try:
            self.post(lambda: None).result()
        except CancelledError:  # the program is closing
            pass

    def post_stop(self, conversation_id: str) -> Future:
        return self._post_halt("agent_stopped", self.stop, conversation_id)

    def post_stop_working(self) -> None:
        """Stop every agent with an open task or a message in work. Who only waits is not stopped."""
        for conversation_id in {conversation.id for conversation in tuple(self._tasks.values())}:
            self.post_stop(conversation_id)
        self.post(self._stop_readers)

    def _stop_readers(self) -> None:
        """An agent works on a message without a task too, and another program may have opened the task."""
        with self._changed:
            for row in self.conversations():
                messages = self._conversations[row["conversation_id"]].log.messages.values()
                if not row["stopped"] and (row["task_id"] or any(message.given for message in messages)):
                    self.post_stop(row["conversation_id"])

    def post_withdrawal(self, conversation_id: str, message_id: str) -> Future:
        conversation = self._conversations.get(conversation_id)
        message = conversation.log.messages.get(message_id) if conversation is not None else None
        if message is None or not message.given:
            return self.post(self.withdraw, conversation_id, message_id)
        return self._post_halt("message_withdrawn", self.withdraw, conversation_id, message_id)

    def _post_halt(self, code: str, command: Callable, conversation_id: str, *args: Any) -> Future:
        """No change begins from this moment on, although the row is written a little later."""
        conversation = self._conversations.get(conversation_id)
        if conversation is None:
            return self.post(command, conversation_id, *args)
        conversation.halts.append(code)

        def run():
            try:
                return command(conversation_id, *args)
            except MessageRefused:
                raise
            except Exception:
                conversation.stop_not_written |= code == "agent_stopped"
                raise
            finally:
                conversation.halts.remove(code)
        return self.post(run)

    # -- the program

    def holder(self, conversation_id: str) -> Mapping[str, str]:
        """Which client process works with the conversation: ``session`` and ``name``."""
        conversation = self._conversations.get(conversation_id)
        return conversation.log.holder if conversation is not None else MessageLog("").holder

    def session_id(self, conversation_id: str) -> str:
        """The folder of the conversation; "" when there is none."""
        conversation = self._conversations.get(conversation_id)
        return conversation.store.session_id if conversation is not None else ""

    def conversations(self) -> list[dict[str, Any]]:
        """Whom the person can write to in the open project. First comes the one they wrote to last."""
        with self._changed:
            self._look()
            mine = [{**self._summary(item), "agent": item.log.holder["name"],
                     "client_session": item.log.holder["session"], "waiting": self._waits(item),
                     "task_id": item.log.task.id if item.log.task else "",
                     "stopped": item.stopped, "unfinished": item.log.unfinished, "chat": item.chat,
                     "unanswered": sum(message.open for message in item.log.messages.values()),
                     "question": next((item.rows[question.id]["content"] for question in item.log.questions.values()
                                       if question.open), ""),
                     "answered_at": max((item.rows[row]["created_at"] for _, row in item.log.replies.values()),
                                        default="")}
                    for item in self._conversations.values() if self.project.owns(item.metadata)]
        return sorted(mine, key=lambda row: (row["written_at"], row["updated_at"]), reverse=True)

    def state(self, conversation_id: str) -> dict[str, Any]:
        """What a window shows of the conversation."""
        with self._changed:
            conversation = self._known(conversation_id)
            conversation.refresh()
            log, times = conversation.log, conversation.times
            return {
                **self._summary(conversation), "session_id": conversation.store.session_id,
                "agent": log.holder["name"], "client_session": log.holder["session"], "chat": conversation.chat,
                "waiting": self._waits(conversation), "stopped": conversation.stopped,
                "claims": dict(conversation.claims),
                "task_id": log.task.id if log.task else "",
                "rows": list(conversation.rows.values()), "files": conversation.store.paths.attachment_files_dir,
                "messages": {item.id: {"state": item.state, "reason": item.reason, "answers": item.answers,
                                       "delivered_at": times.get(item.delivered_row, ""),
                                       "taken_at": times.get(item.taken_row, ""),
                                       "changes": log.changes_for(item.id)} for item in log.messages.values()},
                "questions": {item.id: item.open for item in log.questions.values()},
            }

    def subscribe(self, listener: Callable[[str], None]) -> None:
        """``listener`` gets the number of each changed conversation, in the thread that changed it."""
        self._listeners.append(listener)

    def unsubscribe(self, listener: Callable[[str], None]) -> None:
        self._listeners.remove(listener)

    def close(self) -> None:
        """The waiting calls return; what the windows have asked for is still written."""
        with self._changed:
            self._closed = True
            self._changed.notify_all()
        self._worker.shutdown(wait=False)

    # -- finding a conversation

    def _look(self) -> None:
        """Notice conversations made or removed since; only their small binding files are read."""
        try:
            stamp = os.stat(self.root).st_mtime_ns
        except FileNotFoundError:
            return
        if stamp == self._root_stamp:
            return
        known = {conversation.store.session_id: conversation for conversation in self._conversations.values()}
        found, complete = {}, True
        for entry in os.scandir(self.root):
            if not entry.name.startswith(SESSION_PREFIX):
                continue
            conversation = known.get(entry.name)
            if conversation is None:
                store = self._store(entry.name)
                try:
                    binding = ConversationStore(store).read()
                except (OSError, ValueError):
                    logger.exception("agent.conversation.unreadable session=%s", entry.name)
                    continue
                if binding["backend_id"] != "external":
                    complete = False  # another program is still creating it
                    continue
                conversation = _Conversation(store, binding)
            found[conversation.id] = conversation
        self._conversations = found
        self._root_stamp = stamp if complete else None

    def _known(self, conversation_id: str) -> _Conversation:
        self._look()
        conversation = self._conversations.get(conversation_id)
        if conversation is None:
            raise MessageRefused("conversation_unknown")
        return conversation

    def waits(self, session: str) -> bool:
        """Whether a client that has no conversation yet is waiting for a message."""
        return bool(session) and session in self._waiting

    def _waits(self, conversation: _Conversation) -> bool:
        return conversation.id in self._waiting or self.waits(conversation.log.holder["session"])

    def _of(self, session: str) -> list[_Conversation]:
        return [item for item in self._conversations.values()
                if session and item.log.holder["session"] == session and self.project.owns(item.metadata)]

    def _elsewhere(self, session: str) -> dict[str, Any]:
        """Unfinished messages of the same client in projects that are not open now."""
        waiting: dict[str, int] = {}
        for item in self._conversations.values():
            if session and item.log.holder["session"] == session and not self.project.owns(metadata := item.metadata):
                item.refresh()
                counts = item.log.pending()
                if messages := counts["new"] + counts["working"]:
                    name = Path(metadata["project_path"]).stem
                    waiting[name] = waiting.get(name, 0) + messages
        return {"other_projects": [{"project": name, "messages": count} for name, count in waiting.items()]
                } if waiting else {}

    def _named(self, client, conversation_id: str, message_id: str) -> _Conversation:
        """The conversation of a message; without a message it may begin now."""
        if message_id and not conversation_id:
            conversation_id = message_id.rpartition("-")[0]
            if not conversation_id:
                raise MessageRefused("message_unknown")
        return self._find(client, conversation_id, create=True)

    def _find(self, client, conversation_id: str, *, create: bool = False) -> _Conversation | None:
        if conversation_id:
            conversation = self._known(conversation_id)
            conversation.refresh()
            holder = conversation.log.holder
            if holder["session"] != client.session:
                former = client.session and client.session == holder["former"]
                if former or holder["session"] and self.connected(holder["session"]):
                    if client.session and not former and client.session not in conversation.claims:
                        conversation.claims[client.session] = client.name
                        self._tell(conversation)
                    raise MessageRefused("conversation_in_use", conversation_id=conversation.id,
                                         agent=holder["name"])
                self._take(conversation, client.session, client.name)
            return conversation
        self._look()
        mine = self._of(client.session)
        if len(mine) > 1 or not client.session and not create:
            raise MessageRefused("conversation_required", conversations=[self._summary(item) for item in mine])
        if mine:
            mine[0].refresh()
            return mine[0]
        return self._create(client.session, client.name) if create else None

    def _create(self, session: str, agent: str) -> _Conversation:
        project = self.project
        self._look()
        while (code := "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))) in self._conversations:
            pass
        store = self._store(f"{SESSION_PREFIX}{time.strftime('%Y%m%d_%H%M%S', time.gmtime())}_{uuid4().hex[:10]}")
        store.ensure_session({"surface": "external_agent", "competence": "agent", "project_path": project.path,
                              **({} if project.path else {"document": project.document})})
        binding = ConversationStore(store)
        binding.bind_external(code, agent=agent, client_session=session)
        conversation = self._conversations[code] = _Conversation(store, binding.read())
        return conversation

    def _store(self, session_id: str) -> AgentWorkspaceStore:
        store = AgentWorkspaceStore(sessions_root=self.root, session_id=session_id, mirror_project_history=False)
        store.background_publication = BackgroundHistoryPublication(store.paths, lambda: None)
        return store

    def _take(self, conversation: _Conversation, session: str, agent: str, *, former: str = "") -> None:
        with self._writing(conversation) as log:
            ConversationStore(conversation.store).bind_external(conversation.id, agent=agent, client_session=session)
            self._write(conversation, log.take(session, agent, former=former))

    def _task_conversation(self, task_id: str) -> _Conversation:
        conversation = self._tasks.get(task_id)
        if conversation is None:
            raise MessageRefused("task_closed")
        return conversation

    def _leave(self, place: str, token: object) -> None:
        if self._waiting.get(place) is token:
            del self._waiting[place]

    # -- reading and writing

    @contextmanager
    def _command(self, conversation_id: str):
        with self._changed:
            conversation = self._known(conversation_id)
            with self._writing(conversation) as log:
                yield conversation, log

    @contextmanager
    def _writing(self, conversation: _Conversation) -> Iterator[MessageLog]:
        with self._changed:
            with conversation.store.writing_messages():
                conversation.refresh()
                log, before = conversation.log, conversation.log.row
                if _behind_general_stop(log):
                    row = log.resume(everyone=True) if log.all_stopped else log.stop(everyone=True)
                    self._write(conversation, row)
                task = log.task
                if task is not None and task.program != PROGRAM and not _runs(task.program):
                    self._write(conversation, log.end_task(task.id, "program_closed"))
                yield conversation.log
            if conversation.log.row != before:
                self._changed.notify_all()
                self._tell(conversation)

    def _tell(self, conversation: _Conversation) -> None:
        for key in tuple(self._submitted_here):
            if (message := conversation.log.messages.get(key)) is not None and message.state != QUEUED:
                self._submitted_here.discard(key)
        for listener in tuple(self._listeners):
            listener(conversation.id)

    @staticmethod
    def _write(conversation: _Conversation, row: dict | None, **message: Any) -> None:
        conversation.write(row, **message)

    def _read(self, conversation: _Conversation, after: Place | None) -> dict[str, Any]:
        with self._writing(conversation) as log:
            if after is not None:
                self._write(conversation, log.confirm(after))
            events, place, more = [], after or log.read, False
            answer = {"conversation_id": conversation.id, "events": events, "cursor": "", "has_more": False}
            if conversation.stopped:
                answer["stopped"] = True
            if log.all_stopped:
                answer["all_stopped"] = True
            if after is None:
                answer.update(inbox_pages.questions(self._questions(conversation), conversation.id, MAX_ANSWER_CHARS // 5))
                answer["task_id"] = log.task.id if log.task else ""
            # Cursor, tool instructions, pending counters. Picture flags are charged per event.
            left = MAX_ANSWER_CHARS - min(1536, MAX_ANSWER_CHARS // 3) - inbox_pages.size(answer)
            given = []
            for item in log.events(after):
                event = self._event(conversation, item)
                picture_flags = len(event.get("images", ())) * len(', "attached": false')
                size = inbox_pages.size(event) + 2 + picture_flags
                if size > left:
                    if events:
                        more = True
                        break
                    if picture_flags > left // 4:
                        event["images_total"] = len(event.pop("images"))
                        event["images_ref"] = inbox_pages.reference(item.id, "images")
                        picture_flags = 0
                    inbox_pages.fit_event(event, f"{conversation.id}.{item.place[0]}.{item.place[1]}",
                                          left - 2 - picture_flags)
                    size = inbox_pages.size(event) + 2 + picture_flags
                events.append(event)
                place, left = item.place, left - size
                if isinstance(item, UserMessage):
                    given.append(item.id)
            self._write(conversation, log.deliver(given))
            answer.update(cursor=f"{conversation.id}.{place[0]}.{place[1]}", has_more=more)
            return answer

    @staticmethod
    def _questions(conversation: _Conversation) -> list[dict]:
        return [{"question_id": item.id, "text": conversation.rows[item.id]["content"]}
                for item in conversation.log.questions.values() if item.open]

    def _event(self, conversation: _Conversation, item: Notice | UserMessage) -> dict[str, Any]:
        if isinstance(item, Notice):
            named = {"about": "about", "decision": "decision", "reason": "reason", "task": "task_id",
                     "question": "question_id", "closes": "closed_task_id", "everyone": "all_agents"}
            return {"event": item.kind, **{to: item.data[name] for name, to in named.items() if item.data.get(name)},
                    **({"message_ids": list(item.withdrawn)} if item.withdrawn else {})}
        log, row = conversation.log, conversation.rows[item.id]
        event = {"event": "message", "author": "user", "message_id": item.id, "number": item.number,
                 "sent_at": row["created_at"], "text": row["content"], **{name: value for name, value in (
                     ("objects", object_heads(row["metadata"]["objects"])), ("images", _images(row))) if value}}
        if item.answers:
            question = log.questions[item.answers]
            event["reply_to"] = {"question_id": question.id, "question": conversation.rows[question.id]["content"]}
            if question.message:
                event["reply_to"].update(message_id=question.message,
                                         message=conversation.rows[question.message]["content"])
        if item.state != QUEUED:
            event["previously_delivered"] = True
            if item.last_reply:
                said = conversation.rows[item.last_reply]
                event["last_reply"] = {"reply_id": item.last_reply, "outcome": said["metadata"]["outcome"],
                                       "text": said["content"]}
            event["tasks"] = []
            for task in log.tasks_since(item):
                changes = Counter(task.changes_for(item.id))
                summary = {"task_id": task.id, "open": task.open, "ended": task.reason,
                           "changes": [{"action": action, "status": status, "count": count}
                                       for (action, status), count in changes.items()]}
                if any(at > item.delivered_row and owner != item.id for at, owner in task.changed_rows):
                    summary["other_work_after_delivery"] = True
                if not task.results or task.results[-1][0] < task.changed_rows[-1][0]:
                    summary["result_unknown"] = True
                event["tasks"].append(summary)
        return event

    @staticmethod
    def _summary(conversation: _Conversation) -> dict[str, str]:
        conversation.refresh()
        rows = list(conversation.rows.values())
        title = next((row["content"] for row in rows if row["role"] == "user"), "")
        written = next(reversed(conversation.log.messages), "")
        return {"conversation_id": conversation.id, "title": " ".join(title.split())[:80],
                "written_at": conversation.rows[written]["created_at"] if written else "",
                "updated_at": rows[-1]["created_at"] if rows else ""}


def _behind_general_stop(log: MessageLog) -> bool:
    """The person has stopped all agents or let them go on, and this conversation does not say so yet."""
    return log.all_stopped != general_stop().active()


def _check_reply_links(reply: Mapping[str, Any], attached: Iterable[Mapping]) -> None:
    """Verify local numbers against the given message. Only the owner can check a live target."""
    numbers = {item["number"] for item in attached}
    addresses = [item["address"] for item in reply["objects"]]
    for result in reply["results"]:
        ref = result["object"]
        if isinstance(ref, str):
            addresses.append(ref)
        elif type(ref) is not int or ref not in numbers:
            raise MessageRefused("object_unknown", numbers=[ref])
    for address in addresses:
        try:
            object_target(address)
        except ValueError:
            raise MessageRefused("object_address_invalid", address=address) from None


def check_message(text: str, attached: bool) -> None:
    if not text.strip() and not attached:
        raise MessageRefused("text_required")
    if len(text) > MAX_TEXT_CHARS:
        raise MessageRefused("text_too_long", limit=MAX_TEXT_CHARS)


def _user_message(store: AgentWorkspaceStore, text: str, channel: str, objects: Iterable[Mapping],
                  images: Iterable[MessageImage]) -> dict[str, Any]:
    objects, images = list(objects), list(images)
    check_message(text, bool(objects or images))
    return {"role": "user", "content": text, "kind": "agent_message",
            "metadata": {"input_channel": channel, **keep_attached(store, objects, images)}}


def keep_attached(store: AgentWorkspaceStore, objects: Iterable[Mapping], images: Iterable[MessageImage],
                  ) -> dict[str, list]:
    """What goes with a message, as its row keeps it. The pictures lie in the folder of the dialogue."""
    saved = []
    for number, image in enumerate(images, 1):
        name = f"message_{uuid4().hex}{IMAGE_SUFFIXES[image.mime_type]}"
        store.paths.attachment_files_dir.mkdir(parents=True, exist_ok=True)
        (store.paths.attachment_files_dir / name).write_bytes(image.data)
        saved.append({"image": number, "kind": image.kind, "objects": list(image.objects),
                      "width": image.width, "height": image.height, **({"frame": image.frame} if image.frame else {}),
                      "file": name})
    return {"objects": list(objects), "images": saved}


def object_heads(objects: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Without what the program keeps for itself; the members of a set are read apart, a set can be large."""
    return [{name: value for name, value in item.items() if name not in ("target", "members")} for item in objects]


def _notice_attachments(row: Mapping[str, Any]) -> str:
    """Searchable labels and short excerpts only, never internal references or filenames."""
    lines = []
    remaining = 2048
    for number, obj in enumerate(row["metadata"]["objects"], 1):
        label = f'#{obj.get("number", number)} {obj.get("label", "")}'
        excerpt = obj.get("captured_text", "")
        if excerpt and len(label) + len(excerpt) + 1 <= remaining:
            label += " " + excerpt
        if len(label) > remaining:
            lines.append("… screph_app_resolve")
            break
        remaining -= len(label) + 1
        lines.append(label)
    for pic in row["metadata"]["images"]:
        lines.append(f'image #{pic["image"]} ({pic["width"]}×{pic["height"]})')
    return "\n".join(lines)


def _notice_pictures(files: Path, row: Mapping[str, Any]) -> list[str]:
    """Bound both wire size and decoded RGBA size, retaining originals in Screph."""
    from base64 import b64encode

    capacity, pixels = 128 * 1024, 1024 * 1024
    result = []
    for image in row["metadata"]["images"]:
        cost = image["width"] * image["height"] * 4
        if cost <= 0 or cost > pixels:
            continue
        try:
            path = message_image_path(files, image)
            kind = next(kind for kind, suffix in IMAGE_SUFFIXES.items() if suffix == path.suffix)
            if path.stat().st_size > capacity:
                continue
            with path.open("rb") as source:
                data = source.read(capacity + 1)
        except (OSError, ValueError, StopIteration, MessageRefused):
            continue
        if not data or len(data) > capacity:
            continue
        result.append(f"data:{kind};base64," + b64encode(data).decode("ascii"))
        pixels -= cost
        capacity -= len(data)
        if len(result) == 4:
            break
    return result


def _images(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What an agent learns of the pictures: it reads them by number and not from the disk."""
    return [{name: value for name, value in image.items() if name != "file"} for image in row["metadata"]["images"]]


def message_image_path(files: Path, image: Mapping[str, Any]) -> Path:
    """The file of a picture; an old dialogue keeps a PNG as a smaller JPEG."""
    path = files / image["file"]
    return path if path.exists() else path.with_suffix(".jpg")


def _parse_cursor(cursor: str, conversation_id: str) -> tuple[str, Place]:
    try:
        owner, row, number = cursor.split(".")
        place = int(row), int(number)
    except ValueError:
        raise MessageRefused("cursor_invalid") from None
    if conversation_id not in ("", owner):
        raise MessageRefused("cursor_invalid")
    return owner, place


def _move(store: AgentWorkspaceStore, previous_path: str, path: str) -> None:
    try:
        ConversationStore(store).accept_project_save(previous_path, path)
    except LockUnavailableError:  # the embedded agent is in a turn: its window moves the dialogue after it
        logger.warning("agent.conversation.busy_not_moved session=%s", store.session_id)
    except (OSError, ValueError):
        logger.exception("agent.conversation.not_moved session=%s", store.session_id)


def _log_failure(future: Future) -> None:
    error = future.exception()
    if error is not None and not isinstance(error, MessageRefused):  # a refusal is the window's to show
        logger.error("agent.conversation.command_failed", exc_info=error)


def _runs(program: str) -> bool:
    pid, _, created = program.partition("-")
    try:
        return str(psutil.Process(int(pid)).create_time()) == created
    except (ValueError, psutil.Error):
        return False


_services: dict[Path, ConversationService] = {}
_services_lock = threading.Lock()


def conversation_service() -> ConversationService:
    """The one service of this program for the folder where its conversations are."""
    root = default_sessions_root().absolute()
    with _services_lock:
        if root not in _services:
            _services[root] = ConversationService(root)
        return _services[root]
