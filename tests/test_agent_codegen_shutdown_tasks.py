"""Owner warnings and native thread retirement without external model calls."""
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from shiboken6 import delete, isValid

from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.chat.session_worker import create_agent_chat_worker
from ai_agent.ui.workspace import AgentWorkspaceWindow
from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
from ide_interaction.codegen.gui.workers import CodegenChatWorker
from ide_interaction.codegen.terminal.panel import TerminalPanel
from ide_interaction.codegen.terminal.session import TerminalSession
from ui_common.application_shutdown import ApplicationShutdownBarrier


@pytest.fixture
def private_barrier(qapp, monkeypatch):
    exits = []
    barrier = ApplicationShutdownBarrier(qapp, exit_callback=lambda: exits.append(True))
    monkeypatch.setattr(qapp, "_application_shutdown_barrier", barrier, raising=False)
    yield barrier, exits
    qapp.removeEventFilter(barrier)
    barrier._timer.stop()
    delete(barrier)


def test_agent_owner_destruction_and_quit_wait_for_provider_unwind(
    private_barrier, qtbot, monkeypatch,
):
    barrier, exits = private_barrier
    entered, finish = Event(), Event()

    def run(_runtime, request, **_kwargs):
        entered.set()
        assert finish.wait(5)
        return AgentChatResult(request_id=request.request_id, session_id=request.session_id,
                               status="completed", answer="done")

    monkeypatch.setattr("ai_agent.chat.session_worker.AgentChatSessionRuntime.run", run)
    owner = QObject()
    handle = create_agent_chat_worker(
        runtime=object(), request=AgentChatRequest("request", "session", "test"), parent=owner,
    )
    handle.start()
    try:
        qtbot.waitUntil(entered.is_set)
        delete(owner)
        assert handle.worker._cancel_requested.is_set()
        assert handle.thread.parent() is barrier
        barrier._begin_shutdown()
        barrier._poll()
        assert not exits and barrier.snapshot()["resource_count"] == 1
        finish.set()
        qtbot.waitUntil(lambda: exits == [True])
        assert handle.finished.is_set()
        assert barrier.snapshot()["resource_count"] == 0
    finally:
        finish.set()
        if isValid(handle.thread):
            handle.thread.wait(5000)


def test_codegen_owner_destruction_and_quit_allow_cooperative_rollback(
    private_barrier, qtbot,
):
    barrier, exits = private_barrier
    entered, finish, rolled_back = Event(), Event(), Event()

    class GatedWorker(CodegenChatWorker):
        def run(self):
            entered.set()
            if finish.wait(5) and self.isInterruptionRequested():
                rolled_back.set()

    owner = QObject()
    worker = GatedWorker(request=object(), parent=owner)
    worker.start()
    try:
        qtbot.waitUntil(entered.is_set)
        delete(owner)
        assert isValid(worker) and worker.isRunning()
        assert worker.parent() is barrier and worker.isInterruptionRequested()
        barrier._begin_shutdown()
        barrier._poll()
        assert not exits and not rolled_back.is_set()
        finish.set()
        qtbot.waitUntil(lambda: exits == [True])
        assert rolled_back.is_set() and barrier.snapshot()["resource_count"] == 0
    finally:
        finish.set()
        if isValid(worker):
            worker.wait(5000)


def test_task_summaries_only_report_active_owner_work():
    agent = SimpleNamespace(
        tr=lambda text: text, is_chat_busy=lambda: False,
        _delegated_execution=SimpleNamespace(waiter=SimpleNamespace(active=False)),
    )
    assert AgentWorkspaceWindow.describe_active_shutdown_tasks(agent) == []
    agent.is_chat_busy = lambda: True
    assert len(AgentWorkspaceWindow.describe_active_shutdown_tasks(agent)) == 1
    agent._delegated_execution.waiter.active = True
    assert len(AgentWorkspaceWindow.describe_active_shutdown_tasks(agent)) == 2

    code = SimpleNamespace(
        tr=lambda text: text, _tasks=SimpleNamespace(any_running=lambda: False),
        _file_runner_manager=SimpleNamespace(active_status=lambda: {"is_running": False}),
        debug_controller=SimpleNamespace(active=False),
    )
    assert CodegenWidget.describe_active_shutdown_tasks(code) == []
    code._tasks.any_running = lambda: True
    code._file_runner_manager.active_status = lambda: {"is_running": True}
    assert len(CodegenWidget.describe_active_shutdown_tasks(code)) == 2
    code.debug_controller.active = True
    assert len(CodegenWidget.describe_active_shutdown_tasks(code)) == 3

    terminal = SimpleNamespace(tr=lambda text: text, _entries={})
    assert TerminalPanel.describe_active_shutdown_tasks(terminal) == []
    terminal._entries["shell"] = SimpleNamespace(started=False, state="starting")
    assert TerminalPanel.describe_active_shutdown_tasks(terminal) == []
    terminal._entries["shell"].started = True
    assert len(TerminalPanel.describe_active_shutdown_tasks(terminal)) == 1
    terminal._entries["shell"].state = "exited"
    assert TerminalPanel.describe_active_shutdown_tasks(terminal) == []


def test_terminal_cleanup_requires_session_thread_and_process_tree_proof():
    session = TerminalSession.__new__(TerminalSession)
    session._done = Event()
    alive = [True]
    session._thread = SimpleNamespace(is_alive=lambda: alive[0])
    session.receipt = None
    assert not session.cleanup_complete
    session._done.set()
    assert not session.cleanup_complete
    alive[0] = False
    assert session.cleanup_complete
    session.receipt = SimpleNamespace(process_tree_cleanup_error="not confirmed")
    assert not session.cleanup_complete


def test_terminal_window_retirement_waits_for_cleanup_receipt(
    private_barrier, qtbot, monkeypatch, tmp_path,
):
    from tests.test_codegen_terminal_panel import FakeSession, FakeView
    from ide_interaction.codegen.terminal import panel as terminal_panel
    from ide_interaction.codegen.terminal.session import ShellProfile

    barrier, exits = private_barrier
    complete = Event()

    class GatedSession(FakeSession):
        @property
        def cleanup_complete(self):
            return complete.is_set()

    monkeypatch.setattr(terminal_panel, "readiness_error", lambda: "")
    monkeypatch.setattr(terminal_panel, "shell_profiles", lambda: (
        ShellProfile("test", "Test shell", "test.exe"),
    ))
    panel = TerminalPanel(tmp_path, session_factory=GatedSession, view_factory=FakeView)
    qtbot.addWidget(panel)
    entry = panel.new_terminal()
    entry.view.ready.emit()
    qtbot.waitUntil(lambda: entry.state == "running")
    assert barrier.active_task_descriptions() == panel.describe_active_shutdown_tasks()
    panel.shutdown()
    assert entry.session.closed and not barrier.active_task_descriptions()
    barrier._begin_shutdown()
    barrier._poll()
    assert not exits
    complete.set()
    qtbot.waitUntil(lambda: exits == [True])


def test_codegen_repeated_turn_releases_finished_wrapper_without_clearing_next_turn(
    private_barrier, qtbot,
):
    from PySide6.QtWidgets import QTextEdit, QWidget
    from ide_interaction.codegen.agent_core import CodegenChatRequest
    from ide_interaction.codegen.agent_ide import CodegenWorkerResult
    from ide_interaction.codegen.gui.agent_chat_controller import AgentChatState, CodegenAgentChatController
    from ide_interaction.codegen.gui.agent_turn_dispatcher import CodegenAgentTurnDispatcher
    from ide_interaction.codegen.gui.tasks.task_manager import TaskManager

    barrier, _exits = private_barrier
    workers = []
    entered = [Event(), Event()]
    result_ready = [Event(), Event()]
    retired = [Event(), Event()]

    class GatedWorker(CodegenChatWorker):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.index = len(workers)
            workers.append(self)

        def run(self):
            entered[self.index].set()
            assert result_ready[self.index].wait(5)
            self.finished_signal.emit(CodegenWorkerResult.failed("Отменено пользователем"))
            assert retired[self.index].wait(5)

    host = QWidget()
    qtbot.addWidget(host)
    controller = CodegenAgentChatController.__new__(CodegenAgentChatController)
    QObject.__init__(controller, host)
    controller.state = AgentChatState()
    controller._parent = host
    controller._translate = lambda text: text
    controller._chat_input = QTextEdit(host)
    controller._external_handoff = SimpleNamespace(state=SimpleNamespace(auto_pending=False))
    controller._tool_policy_combo = SimpleNamespace(currentData=lambda: "edit")
    controller._attachments = SimpleNamespace(pending_count=0, consume=lambda: (), last_consumed_stale_paths=())
    controller.build_request = lambda **kwargs: CodegenChatRequest(system_prompt="test", user_message=kwargs["user_message"], mode="agent")
    controller._agent_activity = SimpleNamespace(replace_plan=lambda _: None, replace_steps=lambda _: None)
    controller._chat_view = SimpleNamespace(set_streaming_text=lambda _: None, clear_streaming=lambda: None)
    controller._history_controller = None
    controller._backend_combo = controller._model_combo = None
    controller._ports = SimpleNamespace(get_task_controller=lambda: None, set_status=lambda *a, **k: None)
    controller._task_manager = TaskManager()
    controller._task_ui = SimpleNamespace(set_busy=lambda _: None)
    controller._turn_dispatcher = CodegenAgentTurnDispatcher(worker_factory=GatedWorker)
    controller._chat = SimpleNamespace(add=lambda **kwargs: None)
    controller.append_chat = lambda *args, **kwargs: None
    controller.refresh_action_requests = lambda: None
    try:
        controller._chat_input.setPlainText("first")
        controller.send()
        qtbot.waitUntil(entered[0].is_set)
        result_ready[0].set()
        qtbot.waitUntil(lambda: controller.worker is None)
        assert workers[0].isRunning()  # Logical completion precedes native retirement.
        controller._chat_input.setPlainText("second")
        controller.send()
        qtbot.waitUntil(entered[1].is_set)
        retired[0].set()
        qtbot.waitUntil(lambda: not isValid(workers[0]))
        assert controller.worker is workers[1]
        result_ready[1].set()
        qtbot.waitUntil(lambda: controller.worker is None)
        retired[1].set()
        qtbot.waitUntil(lambda: not isValid(workers[1]))
        assert not controller._task_manager.any_running()
        assert barrier.snapshot()["resource_count"] == 0
    finally:
        for gate in result_ready + retired:
            gate.set()
        for worker in workers:
            if isValid(worker):
                worker.wait(5000)


def test_deleted_codegen_controller_does_not_receive_late_worker_callbacks(
    private_barrier, qtbot,
):
    from PySide6.QtWidgets import QWidget
    from ide_interaction.codegen.agent_ide import CodegenWorkerResult
    from ide_interaction.codegen.gui.agent_chat_controller import AgentChatState, CodegenAgentChatController

    entered, release = Event(), Event()
    callbacks = []
    host = QWidget()
    controller = CodegenAgentChatController.__new__(CodegenAgentChatController)
    QObject.__init__(controller, host)
    controller.state = AgentChatState()
    controller._ports = SimpleNamespace(set_status=lambda *a, **k: callbacks.append("progress"))
    controller._chat_view = SimpleNamespace(set_streaming_text=lambda _: callbacks.append("token"))

    class LateWorker(CodegenChatWorker):
        def run(self):
            entered.set()
            assert release.wait(5)
            self.progress.emit("late status")
            self.token.emit("late token")
            self.finished_signal.emit(CodegenWorkerResult.failed("late result"))

    worker = LateWorker(request=object(), parent=host)
    worker.progress.connect(controller.on_progress)
    worker.token.connect(controller.on_token)
    worker.finished_signal.connect(controller.on_finished)
    worker.start()
    try:
        qtbot.waitUntil(entered.is_set)
        delete(host)
        assert not isValid(controller) and worker.isRunning()
        release.set()
        qtbot.waitUntil(lambda: not isValid(worker))
        assert callbacks == []
    finally:
        release.set()
        if isValid(worker):
            worker.wait(5000)
