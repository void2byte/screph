"""Three ways of an agent's call: stop at once, reads beside a running change, changes one at a time.

The test's own thread is the window thread. It is busy whenever the test does
not serve events, so an answer received by ``Call.answer`` came without it.
"""

import json
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QObject, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import ToolExecution
from ai_agent.external import change_queue
from ai_agent.external.access import ACCESS_KEY, set_connected_agents_access
from ai_agent.external.bootstrap import ApplicationControl
from ai_agent.external.control_catalog import WITHOUT_ACCESS, control_catalog
from ai_agent.external.control_tasks import ControlledTaskRecord
from ai_agent.external.session import ExternalAgentSession, external_catalog
from ai_agent.external.task_conversation import TaskConversation
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpCall, McpClient, McpToolResult

WINDOW_THREAD = threading.get_ident()
ACCESS_OFF = "agent.connected_agents_disabled"
SOON = 30.0  # an answer without the window thread: at once, many seconds later on a loaded machine


def serve(until, seconds=90.0):
    """The window thread works: it delivers what the callers gave to it."""
    app = QApplication.instance()
    deadline = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < deadline, "nothing happened"
        app.processEvents()
        time.sleep(.002)


def client(agent):
    return McpClient(agent, (agent.encode().hex() + "0" * 32)[:32])


class Call:
    """One call of an agent, in a thread of its own as in the MCP server."""

    def __init__(self, target, agent, name, arguments):
        self.received = McpCall(client(agent))
        self.reply = None
        self.raised = None

        def run():
            try:
                self.reply = target(name, arguments, self.received)
            except Exception as exc:
                self.raised = exc
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def answer(self, seconds=SOON):
        """The answer while the window thread does nothing."""
        self.thread.join(seconds)
        assert not self.thread.is_alive(), f"no answer within {seconds} s"
        return self.outcome()

    def served(self):
        """The answer while the window thread works."""
        serve(lambda: not self.thread.is_alive())
        return self.outcome()

    def outcome(self):
        if self.raised is not None:
            raise self.raised
        reply = self.reply
        return json.loads(reply.content[0]["text"]) if isinstance(reply, McpToolResult) else reply


class TaskWindow:
    """The Agent window of a controlled task, reduced to what the broker asks of it."""

    def __init__(self, session=None):
        self.store = SimpleNamespace(session_id="history")
        self.session, self.status, self.stop_requested = session, "running", threading.Event()

    @property
    def controlled_session(self):
        return self.session

    def controlled_task_status(self):
        busy = self.status == "running"
        return {"status": self.status, "task_id": "task", "session_id": "history", "busy": busy, "drained": not busy,
                "control_released": not busy, "task": {"phase": self.status}}

    view_closed = False

    def controlled_workspace_ready(self):
        return {"drained": self.status != "running", "draft_pending": False, "window_closed": self.view_closed}

    def close_controlled_view(self):
        self.view_closed = True

    def request_controlled_stop(self):
        self.stop_requested.set()
        if self.session is not None:
            self.session.request_stop()

    def cancel_controlled_task(self):
        assert threading.get_ident() == WINDOW_THREAD
        self.status = "cancelled"
        if self.session is not None:
            self.session.cancel()

    def retire_controlled_task(self):
        return self.controlled_task_status()

    def detach_controlled_task(self):
        pass

    def isVisible(self):
        return False


class Tools:
    """The tools of one turn. ``during`` runs in the window thread as a part of the named action."""

    catalog = ({"name": "test.read", "risk": "read_only"}, {"name": "test.apply", "risk": "medium"},
               {"name": "test.change", "risk": "medium"}, {"name": "agent.chats.wait", "risk": "read_only"})

    def __init__(self):
        self.done, self.during, self.withdrawn, self.waiting = [], {}, 0, True
        self.images, self.previews_dropped = (), 0

    def invoke(self, kind, arguments):
        assert threading.get_ident() == WINDOW_THREAD
        self.done.append((kind, dict(arguments)))
        self.during.get(kind, lambda: None)()
        payload = {"kind": kind, "status": "preview" if kind == "test.change" else "applied",
                   "output": {"waiting": True} if kind == "agent.chats.wait" else {}}
        return ToolExecution(payload, ({"action_kind": kind},) if kind == "test.change" else (), images=self.images)

    def resolve_pending_read(self, execution):
        return None if self.waiting else ToolExecution({**execution.payload, "output": {"state": "completed"}})

    def withdraw_call(self):
        self.withdrawn += 1

    def discard_previews(self):
        self.previews_dropped += 1

    def cancel(self):
        self.withdraw_call()


class Program:
    """A running Screph without its windows: the real broker and the agents which call it."""

    def __init__(self, tmp_path):
        self.app = QApplication.instance() or QApplication([])
        application = QObject(self.app)
        application.app = self.app
        application.tray_app = SimpleNamespace(selector_window=None, show_selector_window=lambda: None)
        directory = tmp_path / "control"
        directory.mkdir()
        self.application = application
        self.broker = ApplicationControl(application, directory, start_transport=False)
        self.broker.mark_ready()
        self.executed, self.actions, self.sessions = [], {}, []
        self.execute = self.broker._execute
        self.broker._execute = self._execute

    def _execute(self, name, arguments, **options):
        assert threading.get_ident() == WINDOW_THREAD
        self.executed.append(name)
        action = self.actions.get(name)
        return action() if action is not None else self.execute(name, arguments, **options)

    def call(self, agent, name, **arguments):
        return Call(self.broker.call, agent, name, arguments)

    def session(self, tools, conversation):
        """The real session of an external agent."""
        runtime = SimpleNamespace(create_tool_session=lambda request, context: tools, settings_manager=None)
        session = ExternalAgentSession(runtime, status_provider=lambda: {"phase": "running"}, conversation=conversation)
        session.begin_turn(AgentChatRequest("turn", "history", "Mark the buttons"), None)
        session.server = AuthenticatedLoopbackMcpServer(
            server_name="task", catalog=external_catalog, call_tool=session._serve, pass_call=True)
        session.bundle = SimpleNamespace(remove_connection=lambda: None)
        self.sessions.append(session)
        return session

    def task(self, tools=None, agent="Codex"):
        """A running task ``task`` of this agent."""
        conversations = self.broker._conversations
        conversation_id, _store = conversations.open_task(client(agent), "task")
        window = TaskWindow(self.session(tools, TaskConversation(conversations, conversation_id, "task"))
                            if tools is not None else None)
        self.broker._tasks["task"] = ControlledTaskRecord(
            window, "selector", conversation_id, objective="Mark the buttons", client=agent,
            started_at="2026-12-24T10:00:00+03:00")
        return window

    def act(self, agent, action, **arguments):
        """A call of an application action through the task."""
        return self.call(agent, "screph_app_task_tool", task_id="task", tool="screph_call",
                         arguments={"name": action, "arguments": arguments})

    def close(self):
        self.broker.close()
        for session in self.sessions:
            session.cancel()
        serve(lambda: self.broker.cleanup_complete
              and not any(session._cleanup_thread.is_alive() for session in self.sessions))
        self.broker._conversations.close()


@pytest.fixture
def program(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "data"))
    # A loaded machine must not turn a served call into a refused one; a test of a limit shortens it.
    monkeypatch.setattr(change_queue, "START_SECONDS", 60.0)
    monkeypatch.setattr(change_queue, "FINISH_SECONDS", 90.0)
    monkeypatch.setattr(change_queue, "QUEUE_SECONDS", 60.0)
    program = Program(tmp_path)
    try:
        yield program
    finally:
        program.close()


class Modal:
    """An action which keeps an event loop of its own while ``inside`` runs, as an open modal window does."""

    def __init__(self, inside):
        self.inside, self.error = inside, None

    def __call__(self):
        loop = QEventLoop()

        def run():
            try:
                self.inside()
            except BaseException as exc:
                self.error = exc
            finally:
                loop.quit()
        QTimer.singleShot(0, run)
        loop.exec()
        return {"status": "shown"}

    def check(self):
        if self.error is not None:
            raise self.error


# --- the window thread is busy -------------------------------------------------------------------

def test_stop_and_short_status_answer_while_the_window_thread_is_busy(program, monkeypatch):
    import automation_runtime
    stops = []

    def latch(reason):
        stops.append((reason, threading.get_ident()))
        return SimpleNamespace(to_dict=lambda: {"state": "latched"})
    monkeypatch.setattr(automation_runtime, "request_input_emergency_stop", latch)
    monkeypatch.setattr(change_queue, "START_SECONDS", .5)
    window = program.task()
    stopped = program.call("Codex", "screph_app_cancel_task", task_id="task").answer()
    assert stopped["status"] == "stop_requested" and stopped["control_task_id"] == "task" and stopped["next"]
    assert window.stop_requested.is_set() and window.status == "running"
    emergency = program.call("Codex", "screph_app_input_emergency_stop", reason="wrong window").answer()
    assert emergency == {"status": "stop_requested", "safety": {"state": "latched"}}
    assert stops[0][0] == "wrong window" and stops[0][1] != WINDOW_THREAD
    state = program.call("Codex", "screph_app_status").answer()
    assert state["ui_busy"] is True and state["snapshot_age_seconds"] >= 0
    assert (state["instance_id"], state["status"], state["ui_ready"]) == (program.broker.instance_id, "ready", True)
    # The window thread is free: the stop reaches the task and the status is the full one again.
    serve(lambda: window.status == "cancelled")
    monkeypatch.setattr(change_queue, "START_SECONDS", 60.0)
    assert "ui_busy" not in program.call("Codex", "screph_app_status").served()


def test_closed_access_answers_the_state_and_own_tasks_and_nothing_else(program, monkeypatch):
    """Every tool of the catalogue: a new one is closed until somebody names it in ``WITHOUT_ACCESS``."""
    import automation_runtime
    monkeypatch.setattr(automation_runtime, "request_input_emergency_stop",
                        lambda reason: SimpleNamespace(to_dict=lambda: {"state": "latched"}))
    settings = {ACCESS_KEY: False}
    program.application.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **_options: settings.get(key, default))
    window = program.task(Tools())
    arguments = {"screph_app_task_status": {"task_id": "task"}, "screph_app_cancel_task": {"task_id": "task"},
                 "screph_app_close_task": {"task_id": "task"}}
    names = [tool.name for tool in control_catalog()]
    assert set(names) > WITHOUT_ACCESS
    # The task is asked, stopped and closed last, in the order in which an agent leaves its work.
    for name in [*(name for name in names if name not in arguments), *arguments]:
        answer = program.call("Codex", name, **arguments.get(name, {})).served()
        if name in WITHOUT_ACCESS:
            assert answer.get("error_code") != ACCESS_OFF, name
        else:
            assert (answer["status"], answer["error_code"]) == ("blocked", ACCESS_OFF), name
            assert "person" in answer["message"] and "Agents section" in answer["next"]
        if name == "screph_app_cancel_task":
            serve(lambda: window.status == "cancelled")
    assert not set(program.executed) - WITHOUT_ACCESS


def test_closed_access_tells_that_a_window_waits_and_not_what_it_says(program, monkeypatch):
    from ui_common.agent_dialogs import install_agent_dialogs
    install_agent_dialogs(program.app)
    settings = {}
    program.application.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **_options: settings.get(key, default))
    box = QMessageBox(QMessageBox.Icon.Question, "Orchid title", "Save the Orchid project?",
                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard)
    box.setModal(True)
    box.show()
    program.broker._shutdown_requested_at = time.monotonic()  # the exit waits for the answer to this window
    try:
        opened = program.call("Codex", "screph_app_status").served()
        assert "Orchid project" in json.dumps(opened["application_dialogs"])
        assert "Orchid title" in json.dumps(opened["shutdown"])
        settings[ACCESS_KEY] = False
        closed = program.call("Codex", "screph_app_status").served()
        program.broker._write_metadata()
        monkeypatch.setattr(change_queue, "START_SECONDS", .5)
        snapshot = program.call("Codex", "screph_app_status").answer()  # the window thread is busy
        assert snapshot["ui_busy"] is True
        for state in (closed, snapshot, json.loads(program.broker.metadata.read_text(encoding="utf-8"))):
            assert "Orchid" not in json.dumps(state)
            assert state["application_dialogs"]["count"] == opened["application_dialogs"]["count"]
            assert {"modal": True, "human_only": False} in state["application_dialogs"]["dialogs"]
            assert state["shutdown"]["phase"] == "waiting_for_dialog" and "person" in state["shutdown"]["next"]
    finally:
        program.broker._shutdown_requested_at = None
        box.close()
        box.deleteLater()


def test_a_change_which_waits_for_its_turn_does_not_begin_after_the_access_is_closed(program):
    """The change which runs is finished and answered; the next one is refused and its task stopped."""
    settings = {}
    program.application.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **_options: settings.get(key, default),
        set_setting=lambda key, value: settings.update({key: value}) or True)
    tools = Tools()
    window = program.task(tools)
    waiting = []

    def the_person_closes_it():
        waiting.append(program.act("Codex", "test.apply", number=2))
        time.sleep(.3)  # the second change has joined the queue
        assert set_connected_agents_access(program.application.settings_manager, False)
    tools.during["test.apply"] = the_person_closes_it
    assert program.act("Codex", "test.apply", number=1).served()["status"] == "applied"
    refused = waiting[0].served()
    assert refused["status"] == "blocked"
    assert [arguments for _kind, arguments in tools.done] == [{"number": 1}]
    serve(lambda: window.status == "cancelled")
    assert set_connected_agents_access(program.application.settings_manager, True)
    assert "error_code" not in program.call("Codex", "screph_app_status").served()
    assert window.status == "cancelled" and len(tools.done) == 1


def test_an_access_closed_by_another_screph_stops_the_work_here(program):
    """The two share the file of the settings, and taking it over tells no window of this one."""
    settings = {}
    program.application.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **_options: settings.get(key, default))
    window = program.task(Tools())
    settings[ACCESS_KEY] = False
    assert program.act("Codex", "test.apply", number=1).served()["error_code"] == ACCESS_OFF
    serve(lambda: window.status == "cancelled")


def test_the_limits_fit_into_the_patience_of_a_client():
    """Codex waits 35 seconds for a tool (``tool_timeout_sec``)."""
    limits = change_queue.QUEUE_SECONDS, change_queue.START_SECONDS, change_queue.FINISH_SECONDS
    assert limits == (5, 2, 25) and sum(limits) < 35


def test_a_call_which_the_window_thread_did_not_take_never_starts(program, monkeypatch):
    monkeypatch.setattr(change_queue, "START_SECONDS", .5)
    refused = [program.call("Codex", "screph_app_view"), program.call("Codex", "screph_app_show_projects")]
    for call in refused:
        reply = call.answer()
        assert (reply["status"], reply["error_code"]) == ("blocked", "agent.control.ui_busy")
        assert "nothing was done" in reply["message"].lower() and reply["next"]
    monkeypatch.setattr(change_queue, "START_SECONDS", 60.0)
    program.executed.clear()
    program.call("Codex", "screph_app_dialogs").served()
    assert program.executed == ["screph_app_dialogs"]


def test_start_and_withdrawal_of_one_call_are_one_decision():
    from ai_agent.chat.gui_call import GuiCall, GuiCallOutcome
    for attempt in range(60):
        call = GuiCall()
        started = []
        barrier = threading.Barrier(2)

        def window_thread():
            barrier.wait()
            if call.start():
                started.append(True)
                call.finish()
        thread = threading.Thread(target=window_thread)
        thread.start()
        barrier.wait()
        outcome = call.wait(start_within=0, finish_within=5)
        thread.join()
        assert (outcome is GuiCallOutcome.NOT_STARTED) == (not started), attempt
    late = GuiCall()
    assert late.wait(start_within=0, finish_within=5) is GuiCallOutcome.NOT_STARTED and not late.start()


# --- a running change ----------------------------------------------------------------------------

def test_reads_pass_a_running_change_and_a_second_change_waits_for_its_turn(program, monkeypatch):
    waiting = []

    def inside():
        # The event loop of the open window delivers the reads and the full state.
        assert "ui_busy" not in program.call("Claude", "screph_app_status").served()
        assert program.call("Claude", "screph_app_list_tasks").served()["tasks"] == []
        monkeypatch.setattr(change_queue, "QUEUE_SECONDS", 1)
        began = time.monotonic()
        refused = program.call("Claude", "screph_app_close_task", task_id="none").served()
        assert (refused["status"], refused["error_code"]) == ("blocked", "agent.control.busy")
        assert time.monotonic() - began >= 1, "the change did not wait for its turn"
        monkeypatch.setattr(change_queue, "QUEUE_SECONDS", 60)
        running = refused["running_call"]
        assert (running["agent"], running["operation"]) == ("Codex", "screph_app_show_projects")
        assert "Codex" in refused["message"] and running["started_at"] in refused["message"] and refused["next"]
        assert "screph_app_close_task" not in program.executed
        waiting.append(program.call("Claude", "screph_app_close_task", task_id="none"))
        time.sleep(.2)
        assert "screph_app_close_task" not in program.executed

    show = program.actions["screph_app_show_projects"] = Modal(inside)
    assert program.call("Codex", "screph_app_show_projects").served()["status"] == "shown"
    show.check()
    # The change of the second agent runs after the first one has ended.
    assert waiting[0].served()["error_code"] == "agent.control.task_unknown"
    assert program.executed[-1] == "screph_app_close_task"


def test_an_agent_answers_the_window_which_its_running_change_opened(program):
    from ui_common.agent_dialogs import install_agent_dialogs
    install_agent_dialogs(program.app)
    answers = []

    def ask():
        box = QMessageBox(QMessageBox.Icon.Question, "Replace", "Replace the file?",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        QTimer.singleShot(80000, box.reject)  # a failure must not leave the test in the window
        answers.append(box.exec())
        return {"status": "shown"}
    program.actions["screph_app_show_projects"] = ask
    change = program.call("Codex", "screph_app_show_projects")
    replies = []

    def answer():
        """The same agent, from its second connection."""
        while not replies:
            shown = [row for row in Call(program.broker.call, "Codex", "screph_app_dialogs", {}).answer()["dialogs"]
                     if row["title"] == "Replace"]
            if not shown:
                continue
            button = next(row for row in shown[0]["actions"] if row.get("role") == "YesRole")
            replies.append(Call(program.broker.call, "Codex", "screph_app_dialog_respond", {
                "dialog_id": shown[0]["dialog_id"], "expected_revision": shown[0]["revision"],
                "action_id": button["action_id"]}).answer())
    helper = threading.Thread(target=answer, daemon=True)
    helper.start()
    assert change.served()["status"] == "shown"
    serve(lambda: not helper.is_alive())
    assert replies[0]["state"] == "scheduled"
    assert answers == [QMessageBox.StandardButton.Yes.value]


def test_a_change_which_outlives_its_call_keeps_its_turn(program, monkeypatch):
    def inside():
        monkeypatch.setattr(change_queue, "QUEUE_SECONDS", .5)
        serve(lambda: not change.thread.is_alive())
        reply = change.outcome()
        assert (reply["status"], reply["error_code"]) == ("blocked", "agent.control.dispatch_timeout")
        assert "screph_app_status" in reply["next"]
        assert program.call("Claude", "screph_app_close_task", task_id="none").served()["error_code"] == "agent.control.busy"
        monkeypatch.setattr(change_queue, "QUEUE_SECONDS", 60)
        monkeypatch.setattr(change_queue, "FINISH_SECONDS", 90)
    show = program.actions["screph_app_show_projects"] = Modal(inside)
    monkeypatch.setattr(change_queue, "FINISH_SECONDS", 6)
    change = program.call("Codex", "screph_app_show_projects")
    serve(lambda: "screph_app_show_projects" in program.executed)
    show.check()
    assert program.call("Claude", "screph_app_close_task", task_id="none").served()["error_code"] == "agent.control.task_unknown"


def test_a_call_cancelled_in_the_queue_does_not_start_and_frees_its_place(program):
    def inside():
        cancelled = program.call("Claude", "screph_app_close_task", task_id="cancelled")
        next_one = program.call("Zed", "screph_app_close_task", task_id="next")
        time.sleep(.2)
        cancelled.received.cancelled.set()
        assert cancelled.answer()["error_code"] == "agent.control.cancelled"
        waiting.append(next_one)
    waiting = []
    show = program.actions["screph_app_show_projects"] = Modal(inside)
    program.call("Codex", "screph_app_show_projects").served()
    show.check()
    assert waiting[0].served()["error_code"] == "agent.control.task_unknown"
    assert program.executed.count("screph_app_close_task") == 1


def test_everything_the_stdio_wrapper_sends_in_parallel_is_no_change_for_the_program():
    from ai_agent.external.client import ANSWER_TOOLS, READ_TOOLS, STOP_TOOLS, call_kind
    from ai_agent.external.control_catalog import changes_application
    from ai_agent.external.session import TASK_READ_TOOLS
    parallel = ANSWER_TOOLS | READ_TOOLS | STOP_TOOLS
    offered = {tool.name for tool in control_catalog()}
    assert {"screph_app_status", "screph_app_dialog_respond", "screph_app_cancel_task", "screph_app_view"} <= parallel & offered
    assert not [name for name in parallel & offered if changes_application(name, {})]
    assert parallel & {tool.name for tool in external_catalog()} == TASK_READ_TOOLS
    assert {name for name in offered if not changes_application(name, {})} == (
        (parallel & offered) | {"screph_app_task_tool"})

    def kind(name, **args):
        return call_kind({"method": "tools/call", "params": {"name": name, "arguments": args}})

    for tool in external_catalog():
        expected = "read" if tool.name in TASK_READ_TOOLS else "change"
        assert kind(tool.name) == kind("screph_app_task_tool", tool=tool.name, arguments={}) == expected
    for operation in ("status", "preview_merge", "commit", "unknown"):
        vcs = "screph_app_project_vcs"
        assert (kind(vcs, operation=operation) == "change") == changes_application(vcs, {"operation": operation})
    assert kind("screph_app_new_tool") == kind("screph_app_task_tool", tool="new") == "change"
    assert changes_application("screph_app_open_document", {}) and changes_application("screph_app_new_tool", {})
    assert not changes_application("screph_app_project_vcs", {"operation": "status"})
    assert changes_application("screph_app_project_vcs", {"operation": "commit"})


# --- the calls of a task -------------------------------------------------------------------------

def test_a_reading_action_does_not_hold_the_queue_and_a_changing_one_waits_in_it(program, monkeypatch):
    tools = Tools()
    program.task(tools, agent="Claude")
    refused = []

    def inside():
        assert program.act("Claude", "test.read").served()["status"] == "applied"
        monkeypatch.setattr(change_queue, "QUEUE_SECONDS", .5)
        refused.append(program.act("Claude", "test.change").served())
        monkeypatch.setattr(change_queue, "QUEUE_SECONDS", 60)
        wait = program.act("Claude", "agent.chats.wait")
        serve(lambda: tools.done[-1][0] == "agent.chats.wait")
        waits.append(wait)
    waits = []
    show = program.actions["screph_app_show_projects"] = Modal(inside)
    program.call("Codex", "screph_app_show_projects").served()
    show.check()
    assert refused[0]["error_code"] == "agent.control.busy" and refused[0]["running_call"]["agent"] == "Codex"
    assert [kind for kind, _arguments in tools.done] == ["test.read", "agent.chats.wait"]
    # The read of the first agent still waits; the change of another one is not held up by it.
    assert program.call("Codex", "screph_app_close_task", task_id="none").served()["error_code"] == "agent.control.task_unknown"
    assert waits[0].thread.is_alive()
    # The client withdraws the waiting read: the task answers and works on.
    waits[0].received.cancelled.set()
    waits[0].served()
    # The next action follows at once: the withdrawn read must not take its result away later.
    assert program.act("Claude", "test.change").served()["status"] == "preview"
    withdrawn = tools.withdrawn
    time.sleep(.15)
    serve(lambda: not program.app.processEvents())
    assert withdrawn == 1 and tools.withdrawn == withdrawn


def test_a_cancelled_call_does_not_start_inside_the_task(program):
    tools = Tools()
    program.task(tools, agent="Claude")
    calls = []

    def inside():
        calls.append(program.act("Claude", "test.change"))
        serve(lambda: "screph_app_task_tool" in program.executed)
        time.sleep(.2)
        calls[0].received.cancelled.set()
        assert calls[0].served()["error_code"] == "agent.control.cancelled"
    show = program.actions["screph_app_show_projects"] = Modal(inside)
    program.call("Codex", "screph_app_show_projects").served()
    show.check()
    assert not tools.done


def test_stop_ends_a_task_whose_action_is_running_and_nothing_follows_it(program):
    tools = Tools()
    window = program.task(tools)
    accepted, stops = [], []
    window.session.result.connect(accepted.append)

    def stop_by_another_call():
        stops.append(program.call("Codex", "screph_app_cancel_task", task_id="task").answer())
    tools.during["test.change"] = stop_by_another_call
    running = program.act("Codex", "test.change")
    serve(lambda: bool(stops))
    assert stops[0]["status"] == "stop_requested"
    reply = running.served()  # The change was only prepared; the stop withdraws it or comes after the answer.
    assert reply["status"] == "preview" or reply["error_code"] in {
        "agent.control.dispatch_timeout", "agent.control.task_inactive"}
    after = program.act("Codex", "test.change").served()
    assert after["status"] == "blocked" and after["error_code"] == "agent.control.task_inactive"
    serve(lambda: window.status == "cancelled")
    assert [kind for kind, _arguments in tools.done] == ["test.change"]
    assert not accepted, "a prepared change was accepted after the stop"


def test_the_task_server_refuses_after_its_end_and_waits_for_started_calls(program):
    started, release = threading.Event(), threading.Event()

    def slow(name, arguments, received):
        started.set()
        release.wait(SOON)
        return {"status": "completed"}
    server = AuthenticatedLoopbackMcpServer(server_name="task", catalog=external_catalog, call_tool=slow, pass_call=True)
    from ai_agent.external.control_task_bridge import call_task

    def call(name, arguments, received):
        return call_task(server, name, arguments, received)
    running = Call(call, "Codex", "screph_status", {})
    assert started.wait(SOON)
    closing = threading.Thread(target=server.close, daemon=True)
    closing.start()
    time.sleep(.1)
    assert closing.is_alive(), "the task was released during its call"
    assert Call(call, "Codex", "screph_status", {}).answer()["error_code"] == "agent.control.task_inactive"
    release.set()
    closing.join(SOON)
    assert running.answer()["status"] == "completed" and not closing.is_alive()


def test_an_action_which_outlived_its_call_leaves_the_task_usable(program):
    tools = Tools()
    window = program.task(tools)
    accepted = []
    window.session.result.connect(accepted.append)
    answered = threading.Event()
    window.session.dispatcher._limits["finish_within"] = 6
    tools.during["test.change"] = lambda: answered.wait(60)
    call = program.act("Codex", "test.change")
    threading.Thread(target=lambda: (call.thread.join(), answered.set()), daemon=True).start()
    reply = call.served()
    assert reply["error_code"] == "agent.control.dispatch_timeout"
    window.session.dispatcher._limits["finish_within"] = 60
    # Nobody received the prepared change: it is withdrawn and the turn goes on.
    serve(lambda: tools.withdrawn == 1)
    assert program.act("Codex", "test.read").served()["status"] == "applied"
    assert not accepted


def test_an_action_prepared_for_a_withdrawn_call_is_not_offered(program):
    tools = Tools()
    window = program.task(tools)
    accepted = []
    window.session.result.connect(accepted.append)
    tools.during["test.change"] = lambda: call.received.cancelled.set()
    call = program.act("Codex", "test.change")
    assert call.served()["error_code"] == "agent.control.cancelled"
    assert program.act("Codex", "test.read").served()["status"] == "applied"  # the turn goes on
    assert not accepted and tools.withdrawn == 1


def test_a_read_goes_on_when_an_outlived_action_ends(program):
    tools = Tools()
    window = program.task(tools)
    reads = []

    def inside():
        serve(lambda: not change.thread.is_alive())
        reads.append(program.act("Codex", "agent.chats.wait"))
        serve(lambda: tools.done[-1][0] == "agent.chats.wait")
    modal = tools.during["test.change"] = Modal(inside)
    window.session.dispatcher._limits["finish_within"] = 3
    change = program.act("Codex", "test.change")
    serve(lambda: tools.previews_dropped == 1)
    modal.check()
    assert change.outcome()["error_code"] == "agent.control.dispatch_timeout" and not tools.withdrawn
    window.session.dispatcher._limits["finish_within"] = 60
    tools.waiting = False
    assert reads[0].served()["status"] == "applied"


def test_an_unknown_skill_is_no_failure_of_the_task(program):
    from runtime.agent_skills import SkillError

    def unknown(_arguments):
        raise SkillError("There is no such skill in this turn.", code="unknown_skill")
    session = program.task(Tools()).session
    session.service.skills = SimpleNamespace(call=unknown, close=lambda: None)
    reply = program.call("Codex", "screph_app_task_tool", task_id="task", tool="screph_skills",
                         arguments={"command": "read", "skill_ref": "old"}).served()
    assert (reply["status"], reply["error_code"]) == ("blocked", "skills.unknown_skill") and reply["message"]


def test_an_action_whose_picture_cannot_be_checked_is_not_reported_as_undone(program):
    from ai_agent.chat.artifact_consent import ArtifactPolicy
    tools = Tools()
    tools.images = (object(),)
    session = program.task(tools).session
    session.service.policy = ArtifactPolicy(allow_images=True)
    tools.during["test.read"] = lambda: session.dispatcher._limits.update(start_within=.5)
    call = program.act("Codex", "test.read")
    serve(lambda: tools.done)
    assert call.answer()["error_code"] == "agent.control.dispatch_timeout"


# --- opening a task, closing the program ----------------------------------------------------------

def test_reads_and_a_stop_do_not_touch_a_task_which_is_being_opened(program, monkeypatch):
    """Its window can ask the person something before the task is complete."""
    seen = []

    class Window(TaskWindow):
        stopped_during_start = None

        def start_controlled_task(self, _objective, **_options):
            question = Modal(self.inside)
            question()
            question.check()
            self.stopped_during_start = self.status == "cancelled"
            self.status = "running"
            return self.controlled_task_status()

        def inside(self):
            tasks = program.call("Codex", "screph_app_list_tasks").served()["tasks"]
            assert [row["status"] for row in tasks] == ["idle"]
            assert next(iter(program.broker._tasks.values())).terminal is None
            seen.append(program.call("Codex", "screph_app_cancel_task", task_id=tasks[0]["control_task_id"]).answer())
            serve(lambda: not program.app.processEvents() and self.stop_requested.is_set())

    window = Window()
    window.status = "idle"
    monkeypatch.setattr(program.broker, "_task_window", lambda _surface, _store, _state_store: window)
    opened = program.call("Codex", "screph_app_open_task", idempotency_key="one", objective="Mark the buttons",
                          execution="external", mode="manual", artifact_consent=False).served()
    assert opened["status"] == "running"
    assert seen[0]["status"] == "stop_requested"
    assert window.stopped_during_start is False
    serve(lambda: window.status == "cancelled")


def test_closing_the_program_answers_the_running_and_the_waiting_change(program):
    def inside():
        waiting = program.call("Claude", "screph_app_close_task", task_id="none")
        time.sleep(.2)
        program.broker.close()
        assert waiting.answer()["error_code"] == "agent.control.closed"
        assert change.answer()["error_code"] == "agent.control.dispatch_timeout"
        assert program.call("Claude", "screph_app_status").answer()["error_code"] == "agent.control.closed"
    show = program.actions["screph_app_show_projects"] = Modal(inside)
    change = program.call("Codex", "screph_app_show_projects")
    serve(lambda: "screph_app_show_projects" in program.executed)
    show.check()
    serve(lambda: program.broker.cleanup_complete)
    assert "screph_app_close_task" not in program.executed


# --- what the person sees; opening a document -----------------------------------------------------

def test_view_reads_the_selector_window_and_never_opens_one(program, monkeypatch):
    from screen_selector.selector.application import workspace_view as module
    opened = []
    program.application.tray_app.show_selector_window = lambda: opened.append(True)
    assert program.call("Codex", "screph_app_view").served() == {"window": None}
    selector = program.application.tray_app.selector_window = object()
    program.task()  # the task of another agent does not hide the view
    monkeypatch.setattr(module, "workspace_view", lambda window: {"window": {"same": window is selector}})
    assert program.call("Claude", "screph_app_view").served() == {"window": {"same": True}}
    assert not opened


class Document:
    """The Selector document as its owner reports it; ``open`` publishes a file read before."""

    def __init__(self):
        self.window = SimpleNamespace(parent=None)
        self.state = {"revision": "a" * 64, "dirty": False, "quarantined": False, "project_path": ""}
        self.opened = []

    def inspect(self):
        return dict(self.state)

    def open_refusal(self, path, kind, expected_revision, sha256):
        if expected_revision != self.state["revision"]:
            return {"status": "blocked", "error_code": "document.stale", "committed": False}
        return None

    def open(self, file, expected_revision):
        assert threading.get_ident() == WINDOW_THREAD
        self.opened.append(file)
        return {"status": "applied", "committed": True, "requires_new_task": True}


def open_document(program, path, sha256, revision="a" * 64):
    return program.call("Codex", "screph_app_open_document", path=str(path), kind="image",
                        expected_revision=revision, sha256=sha256)


def operation_status(program, operation):
    return program.call("Codex", "screph_app_document_operation_status", operation_id=operation["operation_id"]).served()


@pytest.fixture
def picture(tmp_path):
    import hashlib
    from PySide6.QtGui import QImage
    path = tmp_path / "screen.png"
    image = QImage(31, 17, QImage.Format.Format_RGBA8888)
    image.fill(0xFF224466)
    assert image.save(str(path))
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_open_document_answers_at_once_and_its_result_is_read_later(program, picture, monkeypatch):
    from screen_selector.selector.application import document_access
    path, digest = picture
    document, release = Document(), threading.Event()
    read = document_access.read_document_file

    def slow_disk(*arguments):
        assert threading.get_ident() != WINDOW_THREAD and release.wait(30)
        return read(*arguments)
    monkeypatch.setattr(document_access, "read_document_file", slow_disk)
    monkeypatch.setattr(program.broker, "_document", lambda: document)
    monkeypatch.setattr(program.broker, "_require_current_document", lambda _document: None)
    operation = open_document(program, path, digest).served()
    assert (operation["kind"], operation["state"], operation["document_kind"]) == ("open_document", "scheduled", "image")
    assert operation["next"]
    second = open_document(program, path, digest).served()
    assert second["error_code"] == "document.operation_pending" and second["operation_id"] == operation["operation_id"]
    assert not document.opened
    release.set()
    serve(lambda: operation_status(program, operation)["state"] == "completed")
    result = operation_status(program, operation)
    assert (result["status"], result["committed"], result["kind"]) == ("applied", True, "open_document")
    assert len(document.opened) == 1 and document.opened[0].image.width() == 31


def test_open_document_refuses_before_it_starts_and_reports_a_changed_file(program, picture, monkeypatch):
    path, digest = picture
    document = Document()
    monkeypatch.setattr(program.broker, "_document", lambda: document)
    monkeypatch.setattr(program.broker, "_require_current_document", lambda _document: None)
    assert open_document(program, path, digest, revision="b" * 64).served()["error_code"] == "document.stale"
    assert not program.broker._document_operations
    operation = open_document(program, path, "0" * 64).served()
    serve(lambda: operation_status(program, operation)["state"] == "completed")
    result = operation_status(program, operation)
    assert (result["status"], result["error_code"], result["committed"]) == ("blocked", "document.content_changed", False)
    assert not result["dispatched"] and not document.opened
    # The program closes while the file is being read: the document stays.
    late = open_document(program, path, digest)
    serve(lambda: not late.thread.is_alive())
    program.broker.close()
    serve(lambda: program.broker.cleanup_complete)
    assert not document.opened
