"""ADR-053: the person stops all agents at once, and only the person lets them go on.

No key is pressed for real: the presses go into the detector as the observer of the keyboard gives them.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent.action_registry import AgentActionRegistry
from ai_agent.action_router import AgentActionRouter
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.session_runtime import chat_result_from_response
from ai_agent.contracts import (
    ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus, AgentResponse,
)
from ai_agent.conversations import message_queue as queue_module, service as service_module
from ai_agent.conversations.message_log import ANSWERED, DONE, QUEUED, WITHDRAWN, MessageRefused
from ai_agent.conversations.message_queue import ALL_STOPPED, INTERRUPTED, STOPPED, MessageQueue
from ai_agent.conversations.service import ConversationService
from runtime.agent_hosts import general_stop as module
from runtime.agent_hosts.general_stop import CODE, GeneralStop
from screph_input.input_devices.emergency import CHORD_STOP, ESCAPE_STOP, EscapePressDetector
from tests.agents_stop_test_support import stop, written  # noqa: F401
from tests.input_safety_test_support import isolated_input_safety  # noqa: F401
from tests.test_agent_call_paths import client, serve
from tests.test_agent_message_delivery import claude, site  # noqa: F401
from tests.test_agent_message_queue import finish, queue, send, start, states, store  # noqa: F401
from ui_common import agents_stop

REVISION = "0" * 64


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


# --- the stop itself -----------------------------------------------------------------------------

def test_the_stop_holds_at_once_and_a_second_program_obeys_and_lifts_it(stop):
    told, second = [], GeneralStop(stop.path)
    stop.subscribe(lambda: told.append(stop.active()))
    assert not stop.active() and not second.active()
    stop.stop()
    assert stop.active() and told == [True]
    written()
    assert second.active() and GeneralStop(stop.path).active()  # another program, and this one after a restart
    stop.stop()
    written()
    assert second.release() and not stop.active() and not second.active()
    assert stop.release()  # nothing to lift


def test_a_damaged_or_unreadable_file_stops_the_agents(stop, monkeypatch):
    stop.path.write_bytes(b"\xff\x00")
    assert stop.active()
    stop.path.write_bytes(b"")
    assert stop.active() and stop.release() and not stop.active()

    def refuse(_path):
        raise PermissionError("no access")
    monkeypatch.setattr(module, "os", SimpleNamespace(stat=refuse))
    assert stop.active()


def test_a_stop_that_cannot_be_written_holds_here_and_says_so(tmp_path):
    folder = tmp_path / "data"
    folder.write_text("a file where the folder must be")
    stop, told = GeneralStop(folder / "agents_stopped.txt"), []
    stop.subscribe(lambda: told.append(bool(stop.error)))
    stop.stop()
    written()
    assert stop.active() and stop.unwritten and stop.error and told == [False, True]
    folder.unlink()
    stop.stop()  # the same command again, now it can be written
    written()
    assert GeneralStop(stop.path).active() and not stop.unwritten and not stop.error


def test_a_failed_lift_keeps_the_stop_and_the_next_one_works(stop):
    stop.path.mkdir()  # cannot be removed as a file
    assert not stop.release() and stop.active() and stop.error and not stop.unwritten
    stop.path.rmdir()
    assert stop.release() and not stop.active() and not stop.error


def test_a_stop_given_during_the_lift_wins(stop):
    class Path(type(stop.path)):
        def unlink(self, missing_ok=False):
            super().unlink(missing_ok)
            stop.stop()
    stop.stop()
    written()
    stop.path = Path(stop.path)
    assert not stop.release() and stop.active()
    written()
    assert GeneralStop(str(stop.path)).active()


def test_a_lift_before_the_file_is_written_leaves_no_file_and_a_new_stop_is_written(stop, monkeypatch):
    works = []
    monkeypatch.setattr(module, "threading", SimpleNamespace(
        Thread=lambda *, target, **_options: SimpleNamespace(start=lambda: works.append(target))))
    stop.stop()
    assert stop.release()
    works.pop()()
    assert not stop.active() and not stop.path.exists()
    stop.stop()
    assert stop.release()
    stop.stop()  # its thread is on the way already
    (work,) = works
    work()
    assert stop.path.exists() and stop.active()


def test_a_failing_listener_does_not_keep_the_stop_from_the_others(stop):
    told = []

    def broken():
        raise RuntimeError("closed window")
    stop.subscribe(broken)
    forget = stop.subscribe(lambda: told.append(1))
    stop.stop()
    forget()
    forget()
    stop.release()
    assert told == [1]


# --- connected agents ----------------------------------------------------------------------------

def test_the_stop_ends_the_tasks_and_refuses_every_change_but_no_reading(site, claude, stop):  # noqa: F811
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)
    stop.stop()
    _code, second = site.writes_to(claude, "И подпись")  # writing does not lift the stop
    for refused in (claude.act(task, "test.apply"), claude.open("again"), claude.open("mine", message_id=second),
                    claude("screph_app_new_document", expected_revision=REVISION),
                    claude("screph_app_save_document", expected_revision=REVISION),
                    claude("screph_app_project_vcs", operation="commit", path="C:/menu", message="Buttons")):
        assert refused["error_code"] == CODE and "person" in refused["message"]
        assert "Do not look for another way" in refused["next"]
    serve(lambda: site.window.status == "cancelled" and site.state(message) == WITHDRAWN)
    assert not site.tools.done and site.state(second) == QUEUED

    assert claude("screph_app_status")["all_agents_stopped"]["next"]
    for read in (claude("screph_app_list_tasks"), claude("screph_app_list_projects", root=str(site.broker.directory)),
                 claude("screph_app_project_vcs", operation="status", path=str(site.broker.directory)),
                 claude("screph_app_task_status", task_id=task["control_task_id"])):
        assert read.get("error_code") != CODE
    inbox = claude("screph_app_inbox")
    assert inbox["all_stopped"] and "stopped" not in inbox and "Разрешить продолжить" in inbox["next"]
    (event,) = inbox["events"]
    assert (event["event"], event["reason"], event["all_agents"]) == ("stopped", "stopped_by_user", True)
    said = claude("screph_app_reply", idempotency_key="1", outcome=DONE, conversation_id=code, text="Прочитал")
    assert said["status"] == "completed"


def test_after_the_lift_the_agent_gets_only_what_waited(site, claude, stop):  # noqa: F811
    _code, message = site.writes_to(claude)
    read = claude("screph_app_inbox")
    claude.open(message_id=message)
    stop.stop()
    serve(lambda: site.state(message) == WITHDRAWN)
    _code, second = site.writes_to(claude, "И подпись")
    read = claude("screph_app_inbox", cursor=read["cursor"])
    assert [event["event"] for event in read["events"]] == ["stopped"]
    thread, answers = claude.start("screph_app_inbox", cursor=read["cursor"], timeout_seconds=25)
    stop.release()
    serve(lambda: not thread.is_alive())
    assert "Разрешить" not in str(answers[0])
    read = claude("screph_app_inbox")
    assert "all_stopped" not in read and "all_agents_stopped" not in claude("screph_app_status")
    assert [event["message_id"] for event in read["events"] if "text" in event] == [second]
    task = claude.open("second", message_id=second)
    assert claude.act(task, "test.apply")["status"] == "applied" and site.state(message) == WITHDRAWN


def test_a_change_which_has_begun_finishes_and_no_other_begins(site, claude, stop):  # noqa: F811
    code, message = site.writes_to(claude)
    claude("screph_app_inbox")
    task = claude.open(message_id=message)

    def stopped_meanwhile():
        stop.stop()
        time.sleep(.3)  # the change goes on, and the thread of the call sees the stop
    site.tools.during["test.apply"] = stopped_meanwhile
    begun = claude.act(task, "test.apply")
    assert begun["status"] == "applied", begun
    assert claude.act(task, "test.apply")["error_code"] == CODE
    assert [kind for kind, _arguments in site.tools.done] == ["test.apply"]
    serve(lambda: site.state(message) == WITHDRAWN)
    assert site.person.state(code)["messages"][message]["changes"] == [("test.apply", "applied")]


def test_an_agent_stopped_alone_stays_stopped_after_the_lift(site, claude, stop):  # noqa: F811
    code, _message = site.writes_to(claude)
    claude("screph_app_inbox")
    site.person.stop(code)
    stop.stop()
    assert claude.open("one")["error_code"] == CODE
    stop.release()
    assert claude.open("two", conversation_id=code)["error_code"] == "agent.control.agent_stopped"
    assert claude("screph_app_inbox")["stopped"]
    site.person.resume(code)
    assert claude.open("three", conversation_id=code)["status"] == "running"


def test_an_agent_without_a_task_is_not_marked_as_stopped(site, claude, stop):  # noqa: F811
    code, _message = site.writes_to(claude)
    stop.stop()
    serve(lambda: agents_stop.agents_stop_port()._seen[0])
    stop.release()
    assert not site.person.state(code)["stopped"]
    events = claude("screph_app_inbox")["events"]
    assert [event["text"] for event in events if event["event"] == "message"] == ["Поправь рамку"], events


def test_the_stop_survives_a_restart_and_a_program_which_ended_at_once(tmp_path, stop, monkeypatch):
    agent, root = client("Claude Code"), tmp_path / "conversations"
    before = ConversationService(root, connected=lambda _session: True)
    code = before.create(session=agent.session, agent=agent.name)
    begun = before.send(code, "Поправь рамку")
    before.inbox(agent)
    before.open_task(agent, "task-1", message_id=begun)
    stop.stop()
    written()

    monkeypatch.setattr(module, "_shared", GeneralStop(stop.path))
    monkeypatch.setattr(service_module, "PROGRAM", "another run")
    monkeypatch.setattr(service_module, "_runs", lambda _program: False)
    after = ConversationService(root, connected=lambda _session: True)
    after.project = before.project  # the person has opened the same project again
    after.follow_general_stop()
    waits = after.send(code, "И подпись")
    state = after.state(code)
    assert not state["task_id"] and not state["stopped"]
    assert [state["messages"][item]["state"] for item in (begun, waits)] == [WITHDRAWN, QUEUED]
    with pytest.raises(MessageRefused) as refused:
        after.open_task(agent, "task-2", message_id=waits)
    assert refused.value.code == "all_stopped"
    module.general_stop().release()
    after.follow_general_stop()
    after.inbox(agent)
    assert after.open_task(agent, "task-2", message_id=waits)[0] == code


# --- the Screph agent ----------------------------------------------------------------------------

def test_the_queue_withdraws_what_was_in_work_and_goes_on_by_itself_after_the_lift(queue, stop):  # noqa: F811
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    send(queue, "Второе")
    stop.stop()
    assert queue.held == ALL_STOPPED
    queue.stop(everyone=True)
    send(queue, "Третье")
    assert states(queue) == [WITHDRAWN, QUEUED, QUEUED] and queue.next_batch() is None
    stop.release()
    assert queue.held == ""
    batch, turn = start(queue, "task-2")
    assert batch.text == "[Message 2]\nВторое\n\n[Message 3]\nТретье"
    assert "stopped your work on message 1" in " ".join(batch.notes)
    turn.accepted()
    finish(queue)
    assert states(queue) == [WITHDRAWN, ANSWERED, ANSWERED]


def test_a_dialogue_stopped_alone_stays_stopped_and_an_idle_one_does_not_become_so(queue, stop):  # noqa: F811
    stop.stop()
    queue.stop(everyone=True)
    stop.release()
    assert queue.held == ""
    send(queue, "Первое", late=False)
    start(queue)[1].accepted()
    send(queue, "Второе")
    queue.stop()
    stop.stop()
    queue.stop(everyone=True)
    assert queue.held == ALL_STOPPED
    stop.release()
    assert queue.held == STOPPED and queue.next_batch() is None
    queue.go_on()
    assert queue.next_batch().text == "Второе"


def test_after_a_restart_under_the_stop_the_waiting_message_goes_when_it_is_lifted(
        store, stop, monkeypatch):  # noqa: F811
    before = MessageQueue(store)
    send(before, "Первое", late=False)
    start(before)[1].accepted()
    send(before, "Второе")
    stop.stop()
    monkeypatch.setattr(queue_module, "PROGRAM", "another run")
    monkeypatch.setattr(queue_module, "_runs", lambda _program: False)
    after = MessageQueue(store)
    assert states(after) == [WITHDRAWN, QUEUED] and after.held == ALL_STOPPED and after.next_batch() is None
    stop.release()
    assert after.held == "" and after.next_batch().text == "Второе"


def test_work_broken_off_before_the_stop_waits_for_the_person_after_a_restart_too(store, stop):  # noqa: F811
    before = MessageQueue(store)
    send(before, "Первое", late=False)
    start(before)[1].accepted()
    before.fail("failed")
    stop.stop()
    before.stop(everyone=True)
    after = MessageQueue(store)
    assert after.held == ALL_STOPPED
    stop.release()
    assert after.held == INTERRUPTED and after.next_batch() is None
    after.go_on()
    assert after.next_batch().text == "Первое"


@pytest.mark.parametrize("works", [True, False])
def test_a_dialogue_opened_after_the_lift_goes_on_by_itself(store, stop, works):  # noqa: F811
    before = MessageQueue(store)
    if works:
        send(before, "Первое", late=False)
        start(before)[1].accepted()
    stop.stop()
    before.stop(everyone=True)
    send(before, "Второе")
    written()
    stop.release()
    after = MessageQueue(store)
    assert after.held == "" and after.next_batch().text == "Второе"
    start(after, "task-2")[1].accepted()
    after.fail("failed")
    assert MessageQueue(store).held == INTERRUPTED  # that stop is over and holds nothing any more


def test_a_request_refused_by_the_stop_is_stopped_and_not_answered():
    refused = AgentResponse(answer="Все агенты остановлены.", diagnostics={"code": CODE})
    assert chat_result_from_response(AgentChatRequest("r", "s", "Поправь"), refused).status == "cancelled"


def test_an_action_prepared_before_the_stop_does_not_change_the_project(stop):
    done = []

    class Adapter:
        def apply(self, request, spec):
            done.append(spec.kind)
            return ActionResult(kind=spec.kind, competence=spec.competence, status=ActionStatus.APPLIED)
    registry = AgentActionRegistry()
    registry.register(ActionSpec("test.read", "test", "Read"))
    registry.register(ActionSpec("test.change", "test", "Change", risk_level=ActionRiskLevel.MEDIUM))
    router = AgentActionRouter(registry=registry, adapters={"test": Adapter()})
    stop.stop()
    refused = router.apply(ActionRequest(kind="test.change", confirmed=True))
    assert (refused.status, refused.error_code) == (ActionStatus.BLOCKED, CODE)
    assert router.apply(ActionRequest(kind="test.read", confirmed=True)).status is ActionStatus.APPLIED
    stop.release()
    assert router.apply(ActionRequest(kind="test.change", confirmed=True)).status is ActionStatus.APPLIED
    assert done == ["test.read", "test.change"]


# --- results of background work ------------------------------------------------------------------

@pytest.mark.parametrize("admission", [None, object()])
def test_a_cv_result_of_an_agent_does_not_enter_the_project(stop, monkeypatch, admission):
    from screen_selector.cv.panel import apply_handler
    told, entered = [], []
    monkeypatch.setattr(apply_handler, "_publish_original_target_result", lambda *_args: entered.append(1))
    panel = SimpleNamespace(automatic_compute=SimpleNamespace(notify_completed=lambda *args: told.append(args[1:])))
    result = SimpleNamespace(status=apply_handler.JobStatus.CANCELLED, error=None, value=None)
    stop.stop()
    publication = apply_handler._handle_apply_job_result(
        panel, result, SimpleNamespace(persistence_admission=admission, initiator="agent"))
    assert (publication.accepted, publication.reason) == (False, "agents_stopped") and not entered
    assert told == ([] if admission else [("stale", False)])


@pytest.mark.parametrize("by_agent", [True, False])
@pytest.mark.parametrize("order", ["attach_image", "edit_frame_layout"])
def test_a_picture_which_waited_for_the_project_is_added_only_for_the_person(app, stop, order, by_agent):
    from PySide6.QtGui import QImage
    from ai_agent.adapters.screen_snip import _admit
    from screen_selector.selector.application.screen_snip_controller import ScreenSnipController
    window, changed, receipt = QWidget(), [], {"markup": "none"}
    window.frame_service, window.update_status_bar = SimpleNamespace(startup_pending=True), lambda _text: None
    controller = ScreenSnipController(window)
    controller.placement = SimpleNamespace(
        place=lambda *_args, **_options: changed.append("attach_image") or receipt,
        edit_layout=lambda *_args: changed.append("edit_frame_layout") or receipt, present=lambda _receipt: "")
    ordered = {"attach_image": (QImage(4, 4, QImage.Format.Format_RGB32), None, None),
               "edit_frame_layout": (0, {})}[order]
    assert getattr(controller, order)(*ordered, admit=_admit if by_agent else None) and controller.active
    stop.stop()
    window.frame_service.startup_pending = False
    controller._place_when_ready()
    assert changed == ([] if by_agent else [order]) and not controller.active
    assert controller.last_result.get("error_code") == ("agents_stopped" if by_agent else None)


def test_the_dataset_assistant_stops_and_keeps_what_is_ready(stop):
    from learning_workspace.dataset_assistant.controller import DatasetAssistantController
    calls, said = [], []
    controller = SimpleNamespace(
        stop=lambda: calls.append("stop"), invalidate=lambda: calls.append("invalidate"),
        dialog=SimpleNamespace(status=SimpleNamespace(setText=said.append)))
    stop.stop()
    DatasetAssistantController._guard(controller)
    assert calls == ["stop"] and "Разрешить продолжить" in said[0]


# --- the keys ------------------------------------------------------------------------------------

def escapes(detector):
    for _press in range(3):
        detector.feed("escape", True)
        detector.feed("escape", False)


def chord(detector):
    for down in (True, False):
        for key in ("control_left", "alt_left", "pause"):
            detector.feed(key, down)


def test_three_escapes_stop_the_agents_only_while_the_program_controls_input(isolated_input_safety):  # noqa: F811
    owner, heard = isolated_input_safety, []
    owner.subscribe_stop_keys(heard.append)
    escapes(EscapePressDetector(owner.latch_by_keys, now=lambda: 0.0))  # no input is open: Escape closes a menu
    assert heard == []


def test_the_keys_during_input_and_after_it(isolated_input_safety):  # noqa: F811
    owner, heard = isolated_input_safety, []
    owner.subscribe_stop_keys(heard.append)
    detector = EscapePressDetector(owner.latch_by_keys, now=lambda: 0.0)
    owner.capture_ticket()
    escapes(detector)
    assert heard == [ESCAPE_STOP] and owner.status().state == "latched"
    escapes(detector)  # the input has stopped already
    assert heard == [ESCAPE_STOP]
    chord(detector)
    assert heard == [ESCAPE_STOP, CHORD_STOP]


def test_the_chord_stops_the_agents_before_any_input_and_a_program_stop_does_not(isolated_input_safety):  # noqa: F811
    owner, heard = isolated_input_safety, []

    def broken(_reason):
        raise RuntimeError("closed program")
    owner.subscribe_stop_keys(broken)
    forget = owner.subscribe_stop_keys(heard.append)
    chord(EscapePressDetector(owner.latch_by_keys, now=lambda: 0.0))
    assert heard == [CHORD_STOP] and owner.status().state == "latched"
    owner.latch(CHORD_STOP)  # the words of a program, whatever they are
    forget()
    forget()
    owner.latch_by_keys(CHORD_STOP)
    assert heard == [CHORD_STOP]


# --- the windows ---------------------------------------------------------------------------------

def test_every_window_shows_the_stop_and_its_button_lifts_it(app, stop):
    window = QWidget()
    row, command = agents_stop.AgentsStoppedRow(window), agents_stop.StopAllAgentsButton(window)
    assert row.isHidden() and not command.isHidden() and "Ctrl+Alt+Pause" in command.toolTip()
    command.click()
    assert stop.active()
    serve(lambda: not row.isHidden() and command.isHidden())
    assert row.label.text() == "Все агенты остановлены. Сообщения ждут."
    written()
    row.button.click()
    assert not stop.active()
    serve(lambda: row.isHidden() and not command.isHidden())


def test_a_window_learns_of_the_stop_of_another_program_and_of_a_failed_command(app, stop):
    window, changes = QWidget(), []
    row = agents_stop.AgentsStoppedRow(window)
    agents_stop.agents_stop_port().changed.connect(lambda: changes.append(1))
    GeneralStop(stop.path).stop()
    serve(lambda: not row.isHidden())
    written()
    stop.path.unlink()
    stop.path.mkdir()
    row.button.click()
    serve(lambda: "Снять остановку не удалось" in row.label.text())
    assert not row.isHidden() and len(changes) == 2
    stop.path.rmdir()
    row.button.click()
    serve(row.isHidden)


def test_the_window_says_that_the_stop_is_not_on_the_disk(app, tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    stop = GeneralStop(tmp_path / "file" / "agents_stopped.txt")
    monkeypatch.setattr(module, "_shared", stop)
    window = QWidget()
    row = agents_stop.AgentsStoppedRow(window)
    stop.stop()
    serve(lambda: "только в этой программе" in row.label.text())
    assert not row.isHidden()


def test_a_deleted_window_and_a_deleted_port_do_not_hinder_the_stop(app, stop):
    from shiboken6 import delete
    window = QWidget()
    agents_stop.AgentsStoppedRow(window)
    port = agents_stop.agents_stop_port()
    delete(window)
    stop.stop()
    serve(lambda: port._seen[0])
    delete(port)
    stop.release()
    assert not stop.active() and agents_stop.agents_stop_port() is not port


@pytest.mark.parametrize("key", [Qt.Key.Key_Pause, Qt.Key.Key_Cancel])
@pytest.mark.parametrize("windows", [1, 2])
def test_the_chord_works_in_every_window_of_the_program(app, stop, key, windows):
    opened = [QWidget() for _number in range(windows)]
    for window in opened:
        agents_stop.watch_stop_keys(window)
        window.show()
    opened[0].activateWindow()
    serve(lambda: app.activeWindow() is opened[0])
    # keyClick ends the process: it has no letter for Cancel.
    QTest.sendKeyEvent(QTest.KeyAction.Click, opened[0], key, "",
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
    assert stop.active()
    for window in opened:
        window.close()


def test_the_chord_is_not_offered_for_other_commands():
    from screen_selector.selector.ui.tools.shortcut_definitions import reserved_definitions
    ours = {row.default: row for row in reserved_definitions() if row.default in agents_stop.STOP_KEYS}
    assert set(ours) == set(agents_stop.STOP_KEYS)


# --- Screph Code ---------------------------------------------------------------------------------

def test_the_code_agent_reads_and_writes_nothing_while_the_agents_are_stopped(tmp_path, stop):
    from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "main.py").write_text("print(1)\n", encoding="utf-8")
    tools = WorkspaceToolService(workspace_root=workspace)
    change = {"tool": "file", "command": "str_replace", "path": "main.py",
              "old_str": "print(1)", "new_str": "print(2)"}
    stop.stop()
    for request in (change, {"tool": "command", "command": "echo 1", "timeout_seconds": 5}):
        refused = tools.execute(request)
        assert refused.is_error and refused.error_code == CODE and "Do not look for another way" in refused.text
    assert (workspace / "main.py").read_text(encoding="utf-8") == "print(1)\n"
    assert "print(1)" in tools.execute({"tool": "file", "command": "view", "path": "main.py"}).text
    stop.release()
    assert not tools.execute(change).is_error
    assert (workspace / "main.py").read_text(encoding="utf-8") == "print(2)\n"
