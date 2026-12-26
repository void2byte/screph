"""Rules of the messages between a person and one agent (ADR-051, section 4).

The state is folded from the numbered rows of a conversation, so a restarted program
and a second process come to the same answer. A command checks the rules and returns
the row that records it; applying that row is the only way the state changes.

Nothing here reads files, clocks or widgets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

QUEUED, DELIVERED, RECEIVED, ANSWERED, WITHDRAWN = (
    "queued", "delivered", "received", "answered", "withdrawn")
WORKING, QUESTION, DONE, DECLINED = "working", "question", "done", "declined"
OUTCOMES = (WORKING, QUESTION, DONE, DECLINED)

# Where a reading stands: a row and, inside it, the number of a message.
Place = tuple[int, int]


class MessageRefused(ValueError):
    """The rules do not allow this now; ``code`` names the reason for the caller."""

    def __init__(self, code: str, **details: Any) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


@dataclass
class UserMessage:
    id: str
    number: int
    place: Place
    answers: str = ""       # the agent's question this message answers
    state: str = QUEUED
    delivered_row: int = 0
    taken_row: int = 0      # the agent named it: opened a task for it or said "working"
    begun: bool = False     # taken, or the project changed while nothing was named
    last_reply: str = ""
    reason: str = ""        # of the withdrawal

    @property
    def open(self) -> bool:
        return self.state not in (ANSWERED, WITHDRAWN)

    @property
    def given(self) -> bool:
        """The agent may have it and has not answered."""
        return self.state in (DELIVERED, RECEIVED)


@dataclass
class Question:
    id: str
    number: int
    message: str            # the message it closed; empty when the agent asked on its own
    open: bool = True
    closed_by: str = ""     # the answer, a later reply of the agent or a decision


@dataclass
class Task:
    id: str
    opened_for: str = ""
    current: str = ""       # the message its next change belongs to
    program: str = ""       # the run of Screph that executes it
    open: bool = True
    reason: str = ""
    changed_rows: list[tuple[int, str]] = field(default_factory=list)
    results: list[tuple[int, str, str, str]] = field(default_factory=list)  # row, message, action, status

    def changes_for(self, message_id: str) -> list[tuple[str, str]]:
        return [(action, status) for _, owner, action, status in self.results if owner == message_id]


@dataclass(frozen=True)
class Notice:
    """What the agent has to learn besides messages."""

    place: Place
    kind: str               # withdrawn, decision, task_ended, stopped, resumed
    data: Mapping[str, Any]
    withdrawn: tuple[str, ...] = ()


class MessageLog:
    """One conversation. Commands return the next row, or None when nothing changes."""

    def __init__(self, conversation_id: str) -> None:
        self.conversation_id = conversation_id
        self.row = 0
        self.number = 0
        self.messages: dict[str, UserMessage] = {}
        self.questions: dict[str, Question] = {}
        self.tasks: dict[str, Task] = {}
        self.notices: list[Notice] = []
        self.replies: dict[str, tuple[str, str]] = {}  # idempotency key: digest, reply
        self.read: Place = (0, 0)
        self.stopped = False  # this agent alone, by the person
        self.all_stopped = False  # with everyone: the last word of the general stop recorded here
        # The client process that works with it, and the one the person has taken it from.
        self.holder: Mapping[str, str] = {"session": "", "name": "", "former": ""}

    # -- what the state says

    @property
    def task(self) -> Task | None:
        return next((task for task in self.tasks.values() if task.open), None)

    @property
    def unanswered(self) -> bool:
        """Somebody waits: a message has no answer yet or a question is open."""
        return any(item.open for item in (*self.messages.values(), *self.questions.values()))

    @property
    def unfinished(self) -> bool:
        return self.task is not None or self.unanswered

    @property
    def halted(self) -> bool:
        return self.stopped or self.all_stopped

    def pending(self) -> dict[str, int]:
        """Counts for the mark in every tool answer; a message is in one of them only."""
        live = [] if self.halted else [item for item in self.messages.values() if item.open]
        taken = sum(item.taken_row > 0 for item in live)
        return {"new": len(live) - taken, "working": taken,
                "events": sum(item.place > self.read and item.kind in ("withdrawn", "decision", "stopped")
                              for item in self.notices)}

    def events(self, after: Place | None = None) -> list[Notice | UserMessage]:
        """What to read next, oldest first; without a cursor, everything unfinished."""
        since = self.read if after is None else after
        rows: list[Notice | UserMessage] = [item for item in self.notices if item.place > since]
        if not self.halted:
            rows += [item for item in self.messages.values()
                     if item.open and (after is None or item.place > after)]
        return sorted(rows, key=lambda item: item.place)

    def tasks_since(self, message: UserMessage) -> list[Task]:
        """Tasks that changed the project after the message was given to the agent."""
        return [task for task in self.tasks.values() if message.delivered_row
                and any(row > message.delivered_row for row, _ in task.changed_rows)]

    def changes_for(self, message_id: str) -> list[tuple[str, str]]:
        """Action and outcome of each change the agent made while it worked on this message."""
        return [change for task in self.tasks.values() for change in task.changes_for(message_id)]

    # -- the person

    def send(self, *, answers: str = "", all_stopped: bool = False) -> dict:
        """A new message. It also lets a stopped agent go on; ``all_stopped``: as soon as all agents may."""
        if answers:
            question = self.questions.get(answers)
            if question is None:
                raise MessageRefused("question_unknown")
            if not question.open:
                raise MessageRefused("question_closed")
        number = self.number + 1
        return self._next("message", id=self._id(number), number=number,
                          answers=answers, resumes=self.stopped, all_stopped=all_stopped)

    def edit(self, message_id: str) -> dict:
        message = self._message(message_id)
        if message.state != QUEUED:
            raise MessageRefused("message_" + message.state)
        return self._next("edited", id=message.id)

    def withdraw(self, message_id: str, reason: str = "user") -> dict:
        message = self._message(message_id)
        if not message.open:
            raise MessageRefused("message_" + message.state)
        # A task that already works on something else outlives the withdrawal.
        task = self.task
        closes = task is not None and task.opened_for == message.id and task.current in ("", message.id)
        return self._next("withdrawn", messages=[message.id], reason=reason, closes=task.id if closes else "")

    def stop(self, *, everyone: bool = False) -> dict | None:
        """``everyone``: with all agents. It ends when that stop is lifted and leaves a stop of this agent alone."""
        if self.all_stopped if everyone else self.stopped:
            return None
        # What still waits after the first stop was not in work then.
        given = [] if self.halted else [item for item in self.messages.values() if item.given]
        # With nothing named the program cannot tell which message is in work.
        begun = [item for item in given if item.begun] or given
        return self._next("stopped", messages=[item.id for item in begun], reason="stopped_by_user",
                          closes=self.task.id if self.task else "", everyone=everyone)

    def resume(self, *, everyone: bool = False) -> dict | None:
        held = self.all_stopped if everyone else self.stopped
        return self._next("resumed", everyone=everyone) if held else None

    def decide(self, task_id: str, *, applied: bool) -> dict:
        """The person answered a proposed action; a refusal ends its task and message."""
        task = self._open_task(task_id)
        messages = []
        if not applied:
            named = task.current or task.opened_for
            messages = [item.id for item in self.messages.values()
                        if item.given and (item.id == named if named else item.begun)]
        return self._next("decision", about="action", decision="applied" if applied else "rejected", task=task.id,
                          messages=messages, reason="" if applied else "rejected", closes="" if applied else task.id)

    def dismiss_question(self, question_id: str) -> dict:
        question = self.questions.get(question_id)
        if question is None:
            raise MessageRefused("question_unknown")
        if not question.open:
            raise MessageRefused("question_closed")
        return self._next("decision", about="question", decision="dismissed", question=question.id)

    # -- the agent

    def take(self, session: str, name: str, *, former: str = "") -> dict:
        """This client process works with the conversation from now on."""
        return self._next("taken", session=session, name=name, former=former)

    def deliver(self, message_ids) -> dict | None:
        """The program is about to return these messages to the agent."""
        fresh = [item for item in message_ids if self.messages[item].state == QUEUED]
        return self._next("delivered", messages=fresh) if fresh else None

    def confirm(self, place: Place) -> dict | None:
        """The agent came back with the cursor of an earlier answer."""
        if place[0] > self.row:
            raise MessageRefused("cursor_invalid")
        return self._next("read", place=list(place)) if place > self.read else None

    def reply(self, outcome: str, *, key: str, digest: str, message_id: str = "", task_id: str = "") -> dict | None:
        """None repeats an answer already recorded under this key: see ``replies``."""
        if outcome not in OUTCOMES:
            raise MessageRefused("outcome_invalid")
        if key in self.replies:
            if self.replies[key][0] != digest:
                raise MessageRefused("idempotency_conflict")
            return None
        if message_id and self._message(message_id).state == QUEUED:
            raise MessageRefused("message_not_read")
        if task_id and (self.task is None or self.task.id != task_id):
            raise MessageRefused("task_closed")
        number = self.number + 1
        return self._next("reply", id=self._id(number), number=number, message=message_id,
                          outcome=outcome, key=key, digest=digest)

    def answer(self, message_ids) -> dict | None:
        """The final answer of a turn of the embedded agent closes every message given to it in that turn."""
        given = [item for item in message_ids if self.messages[item].given]
        return self._next("answered", messages=given) if given else None

    def open_task(self, task_id: str, message_id: str = "", *, program: str = "") -> dict:
        self._check_halt()
        if self.task is not None:
            raise MessageRefused("task_active", task_id=self.task.id)
        if message_id:
            message = self._message(message_id)
            if not message.given:
                raise MessageRefused("message_not_read" if message.state == QUEUED
                                     else "message_" + message.state)
        return self._next("task", task=task_id, message=message_id, program=program)

    def check_change(self, task_id: str) -> None:
        """Raise unless this task may change the project now."""
        self._check_halt()
        unread = [item for notice in self.notices if notice.place > self.read for item in notice.withdrawn]
        if unread:
            raise MessageRefused("message_withdrawn", messages=unread)
        self._open_task(task_id)

    def changed(self, task_id: str) -> dict | None:
        """Mark the start, even if a previous action on the same message already has a receipt."""
        task = self.tasks[task_id]
        since, message = task.changed_rows[-1] if task.changed_rows else (0, "")
        pending = since and (not task.results or task.results[-1][0] < since)
        if pending and message == task.current and not any(
                item.given and item.delivered_row > since for item in self.messages.values()):
            return None
        return self._next("changed", task=task_id, message=task.current)

    def change_result(self, task_id: str, action: str, status: str) -> dict | None:
        """For an agent that comes back and has to know what it has already done."""
        return self._next("result", task=task_id, action=action, status=status) if task_id in self.tasks else None

    def end_task(self, task_id: str, reason: str) -> dict | None:
        task = self.tasks.get(task_id)
        return self._next("task_ended", task=task_id, reason=reason) if task and task.open else None

    # -- rows

    def apply(self, row: Mapping[str, Any]) -> None:
        self.row = int(row["row"])
        handler = getattr(self, "_on_" + str(row["event"]), None)
        if handler is not None:  # a newer program can record what this one does not know
            handler(row)

    def _next(self, event: str, **data: Any) -> dict:
        return {"row": self.row + 1, "event": event, **data}

    def _on_message(self, row) -> None:
        if row.get("all_stopped"):
            self._halt(True, True)
        if row.get("resumes"):
            self._go_on(everyone=False)
        self.number = row["number"]
        self.messages[row["id"]] = UserMessage(row["id"], row["number"], (self.row, row["number"]),
                                               answers=row["answers"])
        if row["answers"]:
            self._close_question(row["answers"], row["id"])

    def _on_withdrawn(self, row) -> None:
        self._withdraw(row, "withdrawn")

    def _on_stopped(self, row) -> None:
        self._withdraw(row, "stopped")
        self._halt(row.get("everyone", False), True)

    def _on_decision(self, row) -> None:
        if row["about"] == "question":
            self._close_question(row["question"], "decision")
            self._notice("decision", row)
        else:
            self._withdraw(row, "decision")

    def _on_resumed(self, row) -> None:
        self._go_on(everyone=row.get("everyone", False))

    def _on_taken(self, row) -> None:
        self.holder = {name: row[name] for name in ("session", "name", "former")}

    def _on_delivered(self, row) -> None:
        for item in row["messages"]:
            message = self.messages[item]
            message.state, message.delivered_row = DELIVERED, self.row

    def _on_read(self, row) -> None:
        self.read = tuple(row["place"])
        for message in self.messages.values():
            if message.state == DELIVERED and message.place <= self.read:
                message.state = RECEIVED

    def _on_reply(self, row) -> None:
        self.number = row["number"]
        self.replies[row["key"]] = row["digest"], row["id"]
        message, outcome = self.messages.get(row["message"]), row["outcome"]
        if outcome == QUESTION and (message is None or message.state != WITHDRAWN):
            self.questions[row["id"]] = Question(row["id"], row["number"], row["message"])
        if message is None:
            return
        message.last_reply = row["id"]
        task = self.task
        if outcome == WORKING:
            if message.given:
                self._take_up(message)
                if task is not None:
                    task.current = message.id
            return
        for question in self.questions.values():
            if question.message == message.id and question.id != row["id"]:
                self._close_question(question.id, row["id"])
        if message.given:
            message.state = ANSWERED
        if task is not None and task.current == message.id:
            task.current = ""

    def _on_answered(self, row) -> None:
        for item in row["messages"]:
            self.messages[item].state = ANSWERED

    def _on_task(self, row) -> None:
        self.tasks[row["task"]] = Task(row["task"], opened_for=row["message"], current=row["message"],
                                       program=row["program"])
        if row["message"]:
            self._take_up(self.messages[row["message"]])

    def _on_changed(self, row) -> None:
        self.tasks[row["task"]].changed_rows.append((self.row, row["message"]))
        if not row["message"]:
            for message in self.messages.values():
                message.begun = message.begun or message.given

    def _on_result(self, row) -> None:
        task = self.tasks[row["task"]]
        # A reply arriving during the operation can change task.current.
        owner = task.changed_rows[-1][1] if task.changed_rows else ""
        task.results.append((self.row, owner, row["action"], row["status"]))

    def _on_task_ended(self, row) -> None:
        self._close(row["task"], row["reason"])
        self._notice("task_ended", row)

    def _take_up(self, message: UserMessage) -> None:
        message.state, message.begun = RECEIVED, True
        message.taken_row = message.taken_row or self.row

    def _withdraw(self, row, kind: str) -> None:
        known = []
        for item in row["messages"]:
            message = self.messages[item]
            if message.given:
                known.append(item)
            question = self.questions.get(message.answers)
            if question is not None and question.closed_by == item and message.state != RECEIVED:
                question.open, question.closed_by = True, ""  # the agent never read the answer
            message.state, message.reason = WITHDRAWN, row["reason"]
        if row["closes"]:
            self._close(row["closes"], row["reason"])
        if known or kind != "withdrawn":  # what was never given needs no notice
            self._notice(kind, row, tuple(known))

    def _halt(self, everyone: bool, held: bool) -> None:
        if everyone:
            self.all_stopped = held
        else:
            self.stopped = held

    def _check_halt(self) -> None:
        if self.halted:
            raise MessageRefused("all_stopped" if self.all_stopped else "agent_stopped")

    def _go_on(self, *, everyone: bool) -> None:
        """What waited is offered again, after everything the agent has already read."""
        self._halt(everyone, False)
        if self.halted:
            return  # the other stop still holds
        self._notice("resumed", {})
        for message in self.messages.values():
            if message.open:
                message.place = (self.row, message.number)

    def _notice(self, kind: str, row: Mapping[str, Any], withdrawn: tuple[str, ...] = ()) -> None:
        self.notices.append(Notice((self.row, 0), kind, dict(row), withdrawn))

    def _close_question(self, question_id: str, closed_by: str) -> None:
        question = self.questions[question_id]
        question.open, question.closed_by = False, closed_by

    def _close(self, task_id: str, reason: str) -> None:
        task = self.tasks[task_id]
        task.open, task.reason, task.current = False, reason, ""

    def _id(self, number: int) -> str:
        return f"{self.conversation_id}-{number}"

    def _message(self, message_id: str) -> UserMessage:
        message = self.messages.get(message_id)
        if message is None:
            raise MessageRefused("message_unknown")
        return message

    def _open_task(self, task_id: str) -> Task:
        task = self.tasks.get(task_id)
        if task is None or not task.open:
            raise MessageRefused("task_closed")
        return task
