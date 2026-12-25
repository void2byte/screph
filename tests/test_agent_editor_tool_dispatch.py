"""Worker calls await current editor text while the GUI event loop stays live."""
from threading import Thread
from types import SimpleNamespace

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QWidget

from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ui_common.editor_documents import EditorDocumentRegistry
from tests.test_agent_application_tools import runtime_for, session_for
from ai_agent.ui.task_job_wait import AgentTaskJobWait
from ai_agent.contracts import ActionResult, ActionStatus


class PendingTextOwner(QObject):
    def __init__(self):
        super().__init__()
        self.state = {"state": "pending"}
        self.cancelled = False

    def is_alive(self):
        return True

    def documents(self):
        return [{"document_id": "open", "title": "Buffer", "revision": "a" * 64,
                 "read_only": False, "can_save": True}]

    def execute(self, kind, native, **kwargs):
        assert kind == "read"
        return {"state": "pending", "operation_ref": "native-read"}

    def operation_status(self, token):
        assert token == "native-read"
        return self.state

    def cancel(self, token):
        self.cancelled = True
        self.state = {"state": "cancelled"}


def setup_read(tmp_path):
    runtime = runtime_for(tmp_path)
    owner = PendingTextOwner()
    registry = EditorDocumentRegistry()
    registry.register(owner)
    runtime.action_router.adapters["editor_documents"]._registry = registry
    session = session_for(runtime)
    ref = session.invoke("editor.list_documents", {}).payload["output"]["documents"][0]["document_ref"]
    dispatcher = AgentToolDispatcher(session)
    results = []

    def run():
        try:
            results.append(dispatcher.invoke("editor.read", {"document_ref": ref}))
        except Exception as exc:
            results.append(exc)

    worker = Thread(target=run)
    worker.start()
    return owner, dispatcher, worker, results


def test_worker_receives_acknowledged_read_without_pending_model_poll(qtbot, tmp_path):
    owner, dispatcher, worker, results = setup_read(tmp_path)
    timer_fired = []

    def acknowledge():
        timer_fired.append(True)
        owner.state = {"state": "completed", "text": "latest unsaved keystroke", "revision": "b" * 64}

    QTimer.singleShot(50, acknowledge)
    qtbot.waitUntil(lambda: bool(results))
    worker.join(timeout=1)
    assert timer_fired
    assert results[0].payload["kind"] == "editor.read"
    assert results[0].payload["output"]["text"] == "latest unsaved keystroke"
    assert not dispatcher.session._pending_editor_reads
    dispatcher.cancel()
    assert not owner.cancelled


def test_stop_cancels_only_current_pending_read_and_unblocks_worker(qtbot, tmp_path):
    owner, dispatcher, worker, results = setup_read(tmp_path)
    qtbot.waitUntil(lambda: bool(dispatcher.session._pending_editor_reads))
    dispatcher.cancel()
    qtbot.waitUntil(lambda: bool(results))
    worker.join(timeout=1)
    assert owner.cancelled
    assert isinstance(results[0], Exception)
    assert not worker.is_alive()


def test_editor_job_waits_for_terminal_receipt_and_stop_uses_exact_operation(qtbot, tmp_path):
    runtime = runtime_for(tmp_path)
    window = QWidget()
    qtbot.addWidget(window)
    window.runtime = runtime
    window.context = None
    window._task_state = SimpleNamespace(task_id="task")
    window._delegated_execution = SimpleNamespace(require_current=lambda: None)
    presented, cancelled = [], []
    state = {"state": "pending"}

    def status(request, spec):
        return ActionResult(ActionStatus.APPLIED, request.kind, spec.competence, output_payload=dict(state))

    runtime.action_router.adapters["editor_documents"] = SimpleNamespace(
        apply=status, cancel_owned_operation=cancelled.append)
    window._action_presentation = SimpleNamespace(execute=lambda request, operation: presented.append(operation()))
    waiter = AgentTaskJobWait(window)
    completed = []
    waiter.completed.connect(completed.append)
    waiter.start("editor.operation_status", {"operation_ref": "a" * 32})
    waiter._poll()
    assert not completed and not presented
    state.update(state="completed", mutation_applied=True)
    waiter._poll()
    assert len(completed) == len(presented) == 1
    assert not waiter.active
    waiter.start("editor.operation_status", {"operation_ref": "b" * 32})
    waiter.cancel(cancel_owner=True)
    assert cancelled == ["b" * 32]
