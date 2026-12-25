from types import SimpleNamespace

from ide_interaction.codegen.gui.agent_turn_dispatcher import (
    CodegenAgentTurnDispatcher,
)


class _Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)


class _Worker:
    def __init__(self, *, request, parent):
        self.request = request
        self.parent = parent
        self.progress = _Signal()
        self.token = _Signal()
        self.finished_signal = _Signal()
        self.started = False

    def start(self):
        self.started = True


class _TaskController:
    def __init__(self):
        self.calls = []

    def begin(self, *args, **kwargs):
        self.calls.append((args, kwargs))


class _TaskManager:
    def __init__(self):
        self.calls = []

    def set_worker(self, name, worker):
        self.calls.append((name, worker))


class _TaskUi:
    def __init__(self):
        self.busy = False

    def set_busy(self, busy):
        self.busy = bool(busy)


def test_agent_turn_dispatcher_registers_and_starts_worker():
    task_controller = _TaskController()
    task_manager = _TaskManager()
    task_ui = _TaskUi()
    progress = lambda value: None
    finished = lambda value: None
    token = lambda value: None

    worker = CodegenAgentTurnDispatcher(worker_factory=_Worker).start(
        request=SimpleNamespace(user_message="inspect"),
        parent=object(),
        task_controller=task_controller,
        task_manager=task_manager,
        task_ui=task_ui,
        on_progress=progress,
        on_token=token,
        on_finished=finished,
    )

    assert worker.started is True
    assert task_controller.calls == [
        (("chat", worker), {"show_progress": False, "reset_progress": None})
    ]
    assert worker.progress.callbacks == [progress]
    assert worker.token.callbacks == [token]
    assert worker.finished_signal.callbacks == [finished]
    assert task_manager.calls == []
    assert task_ui.busy is False


def test_agent_turn_dispatcher_supports_task_manager_without_controller():
    task_manager = _TaskManager()
    task_ui = _TaskUi()

    worker = CodegenAgentTurnDispatcher(worker_factory=_Worker).start(
        request=SimpleNamespace(user_message="inspect"),
        parent=object(),
        task_controller=None,
        task_manager=task_manager,
        task_ui=task_ui,
        on_progress=lambda value: None,
        on_token=lambda value: None,
        on_finished=lambda value: None,
    )

    assert task_manager.calls == [("chat", worker)]
    assert task_ui.busy is True
    assert worker.started is True
