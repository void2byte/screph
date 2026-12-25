"""A message of the person on its way to a connected agent and back.

The broker, its server, the message service and the session of a task are real, the agents call over HTTP.
Only the Agent window is reduced to what the broker asks of it.
"""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from ai_agent.conversations.message_log import ANSWERED, DONE, QUESTION, QUEUED, RECEIVED, WITHDRAWN
from ai_agent.conversations.service import MessageImage
from ai_agent.external import change_queue
from ai_agent.external.access import set_connected_agents_access
from ai_agent.external.client import ScrephClient
from project_core.locking import LockUnavailableError
from tests.test_agent_call_paths import WINDOW_THREAD, Call, Program, TaskWindow, Tools, client, serve


class Agent:
    """A chat of an external agent with a connection of its own."""

    def __init__(self, program, name):
        self.name, self.program = name, program
        self.session = client(name).session
        self.connection = ScrephClient(program.broker.descriptor)
        self.connection.client_name, self.connection.session = name, self.session

    def start(self, tool, /, **arguments):
        """The thread of a call and the list which gets its raw answer."""
        answers = []
        thread = threading.Thread(target=lambda: answers.append(self.connection.tool(tool, arguments)), daemon=True)
        thread.start()
        return thread, answers

    def raw(self, tool, /, **arguments):
        thread, answers = self.start(tool, **arguments)
        serve(lambda: not thread.is_alive(), 60)
        assert not answers[0].get("isError"), answers[0]
        return answers[0]["content"]

    def __call__(self, tool, /, **arguments):
        return json.loads(self.raw(tool, **arguments)[0]["text"])

    def open(self, key="task", **named):
        return self("screph_app_open_task", idempotency_key=key, objective="Mark the buttons",
                    execution="external", mode="delegated", artifact_consent=False, **named)

    def act(self, task, action):
        return self("screph_app_task_tool", task_id=task["control_task_id"], tool="screph_call",
                    arguments={"name": action, "arguments": {}})


class Window(TaskWindow):
    """Shows the dialogue it is given and has the real session of the task."""

    def __init__(self, site, store):
        super().__init__()
        self.site, self.store = site, store
        self.failure = self.refused = self.conversation = None

    def controlled_view_free(self, _session_id):
        return self.status != "running"

    def prepare_controlled_session(self, *, store, **_context):
        self.store = store

    def start_controlled_task(self, _objective, *, execution, conversation, **_options):
        assert threading.get_ident() == WINDOW_THREAD
        if self.failure:
            raise ValueError(self.failure)
        if self.refused:
            self.status = "blocked"
            return {**self.controlled_task_status(), "error_code": self.refused}
        self.stop_requested = threading.Event()
        self.conversation = conversation
        self.session = self.site.session(self.site.tools, conversation) if execution == "external" else None
        self.status = "running"
        return self.controlled_task_status()

    def finish(self):
        self.status = "completed"
        self.site.broker._refresh_tasks()


class Site(Program):
    """Screph with one Agent window and the person at it."""

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.tools, self.window = Tools(), None
        self.person = self.broker._conversations
        self.broker._task_window = self._window
        self.broker.start_transport()

    def _window(self, _surface, store, _state_store):
        if self.window is None:
            self.window = Window(self, store)
        self.window.store = store
        return self.window

    def writes_to(self, agent, text="Поправь рамку", **attached):
        """(code of the conversation, number of the message)"""
        code = next((row["conversation_id"] for row in self.person.conversations()
                     if row["client_session"] == agent.session), None)
        code = code or self.person.create(session=agent.session, agent=agent.name)
        return code, self.person.send(code, text, **attached)

    def state(self, message):
        return self.person.state(message.partition("-")[0])["messages"][message]["state"]


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "data"))
    for limit in ("QUEUE_SECONDS", "START_SECONDS", "FINISH_SECONDS"):  # a loaded machine must not refuse a call
        monkeypatch.setattr(change_queue, limit, 60.0)
    site = Site(tmp_path)
    try:
        yield site
    finally:
        site.close()


@pytest.fixture
def claude(site):
    return Agent(site, "Claude Code")


def test_a_message_reaches_the_agent_and_its_answer_the_person(site, claude):
    assert "pending" not in claude("screph_app_status")
    code, message = site.writes_to(claude, objects=[{"number": 1, "label": "Рамка 3"}])
    assert claude("screph_app_status")["pending"] == {"new": 1, "working": 0, "events": 0, "tool": "screph_app_inbox"}
    inbox = claude("screph_app_inbox")
    assert [(event["text"], event["message_id"]) for event in inbox["events"]] == [("Поправь рамку", message)]
    assert "pending" not in inbox

    task = claude.open(message_id=message)
    assert task["status"] == "running" and task["conversation_id"] == code
    assert site.window.store.session_id == site.person.session_id(code)
    assert claude.act(task, "test.apply")["status"] == "applied"
    assert site.state(message) == RECEIVED
    serve(lambda: claude("screph_app_inbox")["events"][0]["tasks"][0]["changes"] == [
        {"action": "test.apply", "status": "applied", "count": 1}])

    said = claude("screph_app_reply", idempotency_key="1", outcome=DONE, message_id=message, text="Готово",
                  results=[{"object": 1, "status": "done"}])
    assert said["status"] == "completed" and site.state(message) == ANSWERED
    assert "pending" not in claude("screph_app_task_status", task_id=task["control_task_id"])


def test_closed_access_keeps_the_messages_of_the_person_back(site, claude):
    _code, message = site.writes_to(claude)
    settings = {"ai_agent.connected_agents.enabled": False}
    site.application.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **_options: settings.get(key, default))
    for refused in (claude("screph_app_inbox"), claude.open(message_id=message),
                    claude("screph_app_reply", idempotency_key="1", outcome=DONE, message_id=message, text="Готово")):
        assert refused["error_code"] == "agent.connected_agents_disabled" and "person" in refused["message"]
    assert site.state(message) == QUEUED
    assert claude("screph_app_status")["pending"]["new"] == 1  # the agent can tell the person that it is kept out
    settings.clear()
    assert claude("screph_app_inbox")["events"][0]["message_id"] == message


def test_closing_the_access_stops_the_work_as_the_button_does_and_opening_begins_nothing(site, claude):
    settings = {}
    site.application.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **_options: settings.get(key, default),
        set_setting=lambda key, value: settings.update({key: value}) or True)
    reader, idle = Agent(site, "Reader"), Agent(site, "Idle")
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)
    _code, later = site.writes_to(claude, "И подпись")
    works, taken = site.writes_to(reader)
    reader("screph_app_inbox")
    reader("screph_app_reply", idempotency_key="1", outcome="working", message_id=taken)
    waits, unread = site.writes_to(idle)

    assert set_connected_agents_access(site.application.settings_manager, False)
    serve(lambda: site.window.status == "cancelled" and site.person.state(works)["stopped"])
    assert site.person.state(code)["stopped"] and not site.person.state(waits)["stopped"]
    assert site.state(message) == site.state(taken) == WITHDRAWN  # what the agents had taken
    assert site.state(later) == site.state(unread) == QUEUED  # what waits for them
    assert claude("screph_app_task_status", task_id=task["control_task_id"])["status"] == "cancelled"

    assert set_connected_agents_access(site.application.settings_manager, True)
    assert idle("screph_app_inbox")["events"][0]["message_id"] == unread
    assert site.window.status == "cancelled" and claude.open("again")["error_code"] == "agent.control.agent_stopped"
    site.person.resume(code)
    assert later in [event.get("message_id") for event in claude("screph_app_inbox")["events"]]


def test_an_agent_which_waits_for_a_message_learns_that_the_access_is_closed(site, claude):
    settings = {}
    site.application.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **_options: settings.get(key, default),
        set_setting=lambda key, value: settings.update({key: value}) or True)
    thread, answers = claude.start("screph_app_inbox", timeout_seconds=25)
    serve(lambda: len(site.person._waiting) == 1)
    assert set_connected_agents_access(site.application.settings_manager, False)
    serve(lambda: not thread.is_alive(), 60)
    answer = json.loads(answers[0]["content"][0]["text"])
    assert answer["error_code"] == "agent.connected_agents_disabled"


def test_a_dialogue_goes_on_after_its_task_and_the_next_one_joins_it(site, claude):
    code, message = site.writes_to(claude)
    assert claude.open("early", message_id=message)["error_code"] == "agent.control.message_not_read"
    read = claude("screph_app_inbox")
    first = claude.open("one", message_id=message)
    site.window.finish()
    _code, second = site.writes_to(claude, "И подпись")
    receipt = claude("screph_app_task_status", task_id=first["control_task_id"])
    assert receipt["status"] == "completed" and receipt["pending"]["new"] == 1
    claude("screph_app_inbox", cursor=read["cursor"])
    task = claude.open("two", message_id=second)
    assert task["conversation_id"] == code and task["session_id"] == first["session_id"]
    assert site.person.state(code)["task_id"] == task["control_task_id"]


def test_withdrawing_the_message_of_a_task_ends_the_task_after_the_running_change(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)

    def withdrawn_meanwhile():
        site.person.withdraw(code, message)
        time.sleep(.3)  # the change goes on, and the thread of the call sees the stop
    site.tools.during["test.apply"] = withdrawn_meanwhile
    assert claude.act(task, "test.apply")["status"] == "applied"  # what has begun is finished and reported
    refused = claude.act(task, "test.apply")
    assert refused["status"] == "blocked" and refused["pending"]["events"] == 1
    assert [kind for kind, _arguments in site.tools.done] == ["test.apply"]
    serve(lambda: site.window.status == "cancelled")
    assert claude.open("again", message_id=message)["error_code"] == "agent.control.message_withdrawn"
    assert claude("screph_app_inbox")["events"] == [
        {"event": "withdrawn", "reason": "user", "closed_task_id": task["control_task_id"], "message_ids": [message]}]
    assert claude.open("own idea")["status"] == "running"


def test_after_a_withdrawal_a_task_reads_on_and_changes_nothing_until_the_agent_knows(site, claude):
    code, message = site.writes_to(claude)
    read = claude("screph_app_inbox")
    task = claude.open(message_id=message)
    _code, second = site.writes_to(claude, "И подпись")
    read = claude("screph_app_inbox", cursor=read["cursor"])
    assert claude("screph_app_reply", idempotency_key="1", outcome="working", message_id=second,
                  task_id=task["control_task_id"])["status"] == "completed"
    site.person.withdraw(code, second)
    assert site.person.task_open(task["control_task_id"])
    refused = claude.act(task, "test.apply")
    assert refused["error_code"] == "agent.control.message_withdrawn" and refused["next"]
    assert claude.act(task, "test.read")["status"] == "applied"
    read = claude("screph_app_inbox", cursor=read["cursor"])
    assert [event["event"] for event in read["events"]] == ["withdrawn"]
    assert claude.act(task, "test.apply")["error_code"] == "agent.control.message_withdrawn"
    claude("screph_app_inbox", cursor=read["cursor"])
    assert claude.act(task, "test.apply")["status"] == "applied"
    assert [kind for kind, _arguments in site.tools.done] == ["test.read", "test.apply"]


def test_a_stopped_agent_opens_no_task_until_the_person_continues(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)
    assert site.person.stop(code) == task["control_task_id"]
    serve(lambda: site.window.status == "cancelled")
    assert site.state(message) == WITHDRAWN
    refused = claude.open("again")
    assert refused["error_code"] == "agent.control.agent_stopped" and refused["next"]
    read = claude("screph_app_inbox")
    assert read["stopped"] and "Continue" in read["next"]
    site.person.resume(code)
    assert claude.open("again")["status"] == "running"


def test_another_agent_neither_sees_nor_touches_the_task_until_it_gets_the_dialogue(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)
    number = {"task_id": task["control_task_id"]}
    other = Agent(site, "Codex")
    listed = other("screph_app_list_tasks")
    assert listed["tasks"] == [] and listed["tasks_of_other_agents"] == [
        {"agent": "Claude Code", "status": "running", "started_at": listed["tasks_of_other_agents"][0]["started_at"]}]
    assert task["control_task_id"] not in json.dumps([listed, other("screph_app_status")])
    for refused in (other("screph_app_task_status", **number), other("screph_app_cancel_task", **number),
                    other.act(task, "test.read"), other.open(conversation_id=code)):
        assert refused["error_code"] == "agent.control.conversation_in_use"
        assert refused["agent"] == "Claude Code" and refused["agent_last_seen"] and refused["next"]
    busy = other.open()
    assert busy["error_code"] == "agent.control.task_active" and busy["active_task"]["agent"] == "Claude Code"
    assert site.window.status == "running" and not site.tools.done

    site.person.hand_over(code, session=other.session, agent=other.name)
    assert other("screph_app_task_status", **number)["status"] == "running"
    assert other.act(task, "test.apply")["status"] == "applied"
    for refused in (claude.act(task, "test.apply"), claude.open(message_id=message)):  # also the call it made before
        assert refused["error_code"] == "agent.control.conversation_in_use" and "connection" not in refused
    assert [row["control_task_id"] for row in other("screph_app_list_tasks")["tasks"]] == [task["control_task_id"]]


def test_a_change_does_not_start_while_another_program_holds_the_messages(site, claude, monkeypatch):
    _code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)

    def held(_task_id):
        raise LockUnavailableError("backend.lock")

    with monkeypatch.context() as elsewhere:
        elsewhere.setattr(site.person, "begin_change", held)
        refused = claude.act(task, "test.apply")
    assert refused["error_code"] == "agent.control.busy" and "did nothing" in refused["message"] and refused["next"]
    assert not site.tools.done and claude.act(task, "test.apply")["status"] == "applied"
    with monkeypatch.context() as elsewhere:
        elsewhere.setattr(site.person, "reply", lambda *_args, **_said: held(message))
        answer = {"idempotency_key": "done", "message_id": message, "outcome": DONE, "text": "Готово"}
        refused = claude("screph_app_reply", **answer)
    assert refused["error_code"] == "agent.control.busy" and "idempotency_key" in refused["next"]
    assert claude("screph_app_reply", **answer)["status"] == "completed"


def test_a_change_that_waited_is_refused_to_an_agent_which_lost_the_dialogue(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)
    other = Agent(site, "Codex")
    with change_queue.CHANGES.turn("test", "Zed", lambda: ""):
        thread, answers = claude.start("screph_app_task_tool", task_id=task["control_task_id"], tool="screph_call",
                                       arguments={"name": "test.apply", "arguments": {}})
        serve(lambda: len(change_queue.CHANGES._turns) == 2)
        site.person.hand_over(code, session=other.session, agent=other.name)
    serve(lambda: not thread.is_alive())
    assert json.loads(answers[0]["content"][0]["text"])["error_code"] == "agent.control.conversation_in_use"
    assert not site.tools.done


def test_the_server_of_a_task_obeys_the_agent_which_leads_the_dialogue(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    claude.open(message_id=message)
    other = Agent(site, "Codex")

    def act(name):
        return Call(site.window.session._serve, name, "screph_call", {"name": "test.apply", "arguments": {}}).served()
    assert act("Claude Code")["status"] == "applied"
    assert act("Its helper")["status"] == "applied"  # another process, to which the leader gave the address
    site.person.hand_over(code, session=other.session, agent=other.name)
    for refused in (act("Claude Code"), act("Its helper")):
        assert refused["error_code"] == "agent.control.conversation_in_use" and refused["agent"] == "Codex"
    assert act("Codex")["status"] == "applied" and len(site.tools.done) == 3


def test_the_next_task_opens_after_everything_the_window_has_said_of_the_last_one(site, claude):
    _code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    claude.open(message_id=message)
    site.person.post(time.sleep, 1)  # an earlier command is still being written
    site.window.conversation.record_decision(applied=False)
    site.window.finish()
    assert claude.open("next")["status"] == "running"
    assert site.state(message) == WITHDRAWN


def test_a_returned_agent_learns_what_the_model_of_screph_has_changed(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    claude("screph_app_open_task", idempotency_key="1", objective="Find the buttons", execution="embedded",
           mode="manual", artifact_consent=False, message_id=message)
    site.window.conversation.record_change("elements.update", "applied", begins=True)
    site.person.flush()
    assert claude("screph_app_inbox")["events"][0]["tasks"][0]["changes"] == [
        {"action": "elements.update", "status": "applied", "count": 1}]
    assert site.person.state(code)["messages"][message]["changes"] == [("elements.update", "applied")]


def test_a_task_that_did_not_start_leaves_the_dialogue_free(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    site.window = Window(site, SimpleNamespace(session_id=""))
    site.window.failure = "agent.control.workspace_unavailable"
    assert claude.open(message_id=message)["error_code"] == site.window.failure
    serve(lambda: site.person.state(code)["task_id"] == "")
    site.window.failure, site.window.refused = "", "agent.disabled"
    refused = claude.open(message_id=message)
    assert (refused["status"], refused["error_code"]) == ("blocked", site.window.refused)
    serve(lambda: site.person.state(code)["task_id"] == "")
    site.window.refused = ""
    assert claude.open(message_id=message)["status"] == "running"  # the same call again


def test_a_task_for_the_model_of_screph_belongs_to_the_dialogue_and_works_in_its_own(site, claude):
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude("screph_app_open_task", idempotency_key="1", objective="Find the buttons", execution="embedded",
                  mode="manual", artifact_consent=False, message_id=message)
    assert task["status"] == "running" and task["conversation_id"] == code
    assert site.window.store.session_id != site.person.session_id(code)
    assert site.person.state(code)["task_id"] == task["control_task_id"]
    site.person.stop(code)
    serve(lambda: site.window.status == "cancelled")


def test_an_answer_with_a_picture_tells_that_the_person_waits(site, claude):
    _code, message = site.writes_to(claude, images=[MessageImage(b"\x89PNG", "image/png", 4, 4)])
    first = claude.raw("screph_app_inbox")
    assert [part["type"] for part in first] == ["text", "text", "image"] and "pending" not in json.loads(first[0]["text"])
    again = claude.raw("screph_app_resolve", message_id=message, images=[1])
    assert [part["type"] for part in again] == ["text", "text", "image"]
    assert json.loads(again[0]["text"])["pending"]["new"] == 1


def test_a_question_of_the_agent_is_answered_in_the_same_dialogue(site, claude):
    code, message = site.writes_to(claude)
    read = claude("screph_app_inbox")
    asked = claude("screph_app_reply", idempotency_key="1", outcome=QUESTION, message_id=message, text="Какой кадр?")
    thread, answers = claude.start("screph_app_inbox", cursor=read["cursor"], timeout_seconds=20)
    site.person.send(code, "Второй", answers=asked["reply_id"])
    serve(lambda: not thread.is_alive())
    (event,) = json.loads(answers[0]["content"][0]["text"])["events"]
    assert event["text"] == "Второй" and event["reply_to"]["question"] == "Какой кадр?"


def test_waiting_agents_get_their_answers_when_the_program_closes(site):
    agents = [Agent(site, f"agent {number}") for number in range(4)]
    waits = [agent.start("screph_app_inbox", timeout_seconds=25) for agent in agents]
    serve(lambda: len(site.person._waiting) == len(agents))
    began = time.monotonic()
    site.broker.close()
    serve(lambda: site.broker.cleanup_complete)
    assert time.monotonic() - began < 10
    for thread, answers in waits:
        thread.join(10)
        assert not thread.is_alive() and len(answers) == 1
