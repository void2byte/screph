"""The Screph Code to Desktop bridge keeps editor and composer state intact."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QWidget

from ide_interaction.codegen.gui import desktop_transition as module


class FakeController(QObject):
    launch_accepted = Signal(object)
    failed = Signal(str)
    running_changed = Signal(bool)

    def __init__(self, *, settings, parent=None):
        super().__init__(parent)
        self.requests = []
        self.refusal = None
        self.shutdown_count = 0

    def open_new_draft(self, request):
        if self.refusal is not None:
            raise self.refusal
        self.requests.append(request)
        self.running_changed.emit(True)

    def shutdown(self):
        self.shutdown_count += 1

    def complete(self):
        self.launch_accepted.emit(SimpleNamespace(turn_submitted=False))
        self.running_changed.emit(False)


class FakeCheckpoint:
    def __init__(self, snapshots=(), *, stale=False):
        self.snapshots = snapshots
        self.stale = stale
        self.assert_count = 0
        self.release_count = 0

    def assert_current(self):
        self.assert_count += 1
        if self.stale:
            raise RuntimeError("editor changed")

    def release(self):
        self.release_count += 1


class FakeCaptures:
    def __init__(self, checkpoint):
        self.checkpoint = checkpoint
        self.callback = None
        self.mode = "deferred"
        self.error = ""
        self.calls = []

    def capture(self, ids, callback, *, owner):
        self.calls.append((ids, owner))
        if self.mode == "raise":
            raise RuntimeError("capture unavailable")
        self.callback = callback
        if self.mode == "sync":
            callback(self.checkpoint, self.error)
        return self.checkpoint

    def acknowledge(self, error=""):
        self.callback(self.checkpoint, error)


class Host(QWidget):
    CONTROL_NAMES = (
        "open_codex_desktop_btn", "chat_composer_card", "code_panel", "project_panel",
        "save_file_btn", "save_as_btn", "reload_file_btn", "open_file_btn", "run_btn",
        "restart_run_btn", "select_output_btn", "select_json_btn",
    )

    def __init__(self, workspace, *, documents=(), captures=None):
        super().__init__()
        self.settings_manager = object()
        self._output_dir = workspace
        self._project_json = workspace / "project.json" if workspace else None
        self._tasks = SimpleNamespace(any_running=lambda: False)
        self._file_runner_manager = SimpleNamespace(active_status=lambda: {"is_running": False})
        self.editor_session_controller = SimpleNamespace(document_operation_busy=False)
        self.chat_input = QPlainTextEdit(self)
        self.chat_input.setPlainText("Keep this exact draft")
        self.chat_attachment_controller = SimpleNamespace(pending_paths=())
        self._documents = tuple(documents)
        self._captures = captures
        self.statuses = []
        self.update_count = 0
        self.refresh_count = 0
        for name in self.CONTROL_NAMES:
            setattr(self, name, QPushButton(self))
        self.reload_file_btn.setEnabled(False)

    def _ensure_document_store(self):
        return SimpleNamespace(snapshots=lambda: self._documents)

    def _ensure_editor_host(self):
        return SimpleNamespace(checkpoints=self._captures)

    def _set_status_message(self, text, *, color):
        self.statuses.append((text, color))

    def _update_generate_button(self):
        self.update_count += 1

    def _refresh_runtime_controls(self):
        self.refresh_count += 1


@pytest.fixture
def transition(monkeypatch, qtbot, tmp_path):
    monkeypatch.setattr(module, "CodexDesktopController", FakeController)
    document = SimpleNamespace(document_id="doc-1", file_path=str(tmp_path / "one.py"), dirty=False)
    checkpoint = FakeCheckpoint((document,))
    captures = FakeCaptures(checkpoint)
    host = Host(tmp_path, documents=(document,), captures=captures)
    qtbot.addWidget(host)
    flow = module.CodegenDesktopTransition(host)
    return SimpleNamespace(host=host, flow=flow, checkpoint=checkpoint, captures=captures)


def test_acknowledged_capture_holds_controls_until_launch_finishes(transition):
    t = transition
    t.flow.open()
    assert "Модель выбирайте" in t.host.statuses[-1][0]
    assert "сообщения отправляйте вручную" in t.host.statuses[-1][0]
    assert "автоматически в Screph не возвращаются" in t.host.statuses[-1][0]
    assert t.flow.busy and t.captures.calls[0][0] == ["doc-1"]
    assert not t.host.open_codex_desktop_btn.isEnabled()
    assert t.flow.controller.requests == []
    t.captures.acknowledge()
    assert t.checkpoint.assert_count == 1
    request = t.flow.controller.requests[0]
    assert request.draft == "Keep this exact draft"
    assert request.dirty_editor_paths == ()
    assert t.checkpoint.release_count == 0
    t.flow.controller.complete()
    assert "Выберите модель" in t.host.statuses[-1][0]
    assert "скопируйте итог вручную" in t.host.statuses[-1][0]
    assert not t.flow.busy and t.checkpoint.release_count == 1
    assert t.host.open_codex_desktop_btn.isEnabled()
    assert not t.host.reload_file_btn.isEnabled()
    assert t.host.chat_input.toPlainText() == "Keep this exact draft"
    assert t.host.chat_attachment_controller.pending_paths == ()


def test_synchronous_capture_error_releases_returned_handle(transition):
    t = transition
    t.captures.mode, t.captures.error = "sync", "capture failed"
    t.flow.open()
    assert t.flow.controller.requests == []
    assert not t.flow.busy and t.flow._checkpoint is None
    assert t.checkpoint.release_count == 1
    assert t.host.open_codex_desktop_btn.isEnabled()
    assert t.host.statuses[-1] == ("capture failed", "red")


def test_synchronous_capture_then_controller_refusal_releases_checkpoint(transition):
    t = transition
    t.captures.mode = "sync"
    t.flow.controller.refusal = RuntimeError("cannot start")
    t.flow.open()
    assert t.checkpoint.assert_count == 1
    assert t.checkpoint.release_count == 1
    assert not t.flow.busy and t.flow._checkpoint is None
    assert t.host.statuses[-1] == ("cannot start", "red")


def test_capture_exception_restores_controls(transition):
    t = transition
    t.captures.mode = "raise"
    t.flow.open()
    assert not t.flow.busy and t.flow._checkpoint is None
    assert t.host.open_codex_desktop_btn.isEnabled()
    assert t.host.statuses[-1] == ("capture unavailable", "red")


def test_background_failure_releases_snapshot_and_preserves_draft(transition):
    t = transition
    t.flow.open()
    t.captures.acknowledge()
    t.flow.controller.failed.emit("Desktop unavailable")
    t.flow.controller.running_changed.emit(False)
    assert t.checkpoint.release_count == 1
    assert not t.flow.busy
    assert t.host.statuses[-1] == ("Desktop unavailable", "red")
    assert t.host.chat_input.toPlainText() == "Keep this exact draft"


def test_dirty_editor_cannot_launch(transition):
    t = transition
    t.checkpoint.snapshots = (SimpleNamespace(document_id="doc-1", file_path="one.py", dirty=True),)
    t.flow.open()
    t.captures.acknowledge()
    assert t.flow.controller.requests == []
    assert t.checkpoint.release_count == 1
    assert not t.flow.busy


def test_stale_editor_cannot_launch(transition):
    t = transition
    t.checkpoint.stale = True
    t.flow.open()
    t.captures.acknowledge()
    assert t.flow.controller.requests == []
    assert t.checkpoint.release_count == 1
    assert t.host.statuses[-1] == ("editor changed", "red")


def test_file_runner_starting_during_capture_blocks_launch(transition):
    t = transition
    t.flow.open()
    t.host._file_runner_manager.active_status = lambda: {"is_running": True}
    t.captures.acknowledge()
    assert t.flow.controller.requests == []
    assert t.checkpoint.release_count == 1


@pytest.mark.parametrize("busy_source", ["tasks", "files", "documents"])
def test_existing_local_work_blocks_capture(transition, busy_source):
    t = transition
    if busy_source == "tasks":
        t.host._tasks.any_running = lambda: True
    elif busy_source == "files":
        t.host._file_runner_manager.active_status = lambda: {"is_running": True}
    else:
        t.host.editor_session_controller.document_operation_busy = True
    t.flow.open()
    assert t.captures.calls == [] and t.flow.controller.requests == []
    assert not t.flow.busy
    assert t.host.statuses[-1][1] == "red"


def test_project_change_during_capture_blocks_launch(transition):
    t = transition
    t.flow.open()
    t.host._project_json = Path("different.json")
    t.captures.acknowledge()
    assert t.flow.controller.requests == []
    assert t.checkpoint.release_count == 1
    assert not t.flow.busy


def test_missing_workspace_and_pending_attachments_block_without_capture(transition):
    t = transition
    t.host._output_dir = None
    t.flow.open()
    assert t.captures.calls == []
    t.host._output_dir = Path("workspace")
    pending = (Path("image.png"),)
    t.host.chat_attachment_controller.pending_paths = pending
    t.flow.open()
    assert t.captures.calls == [] and t.flow.controller.requests == []
    assert t.host.chat_attachment_controller.pending_paths is pending
    assert t.host.chat_input.toPlainText() == "Keep this exact draft"


def test_shutdown_releases_checkpoint_and_ignores_late_capture(transition):
    t = transition
    t.flow.open()
    t.flow.shutdown()
    assert t.flow.controller.shutdown_count == 1
    assert t.checkpoint.release_count == 1
    assert not t.flow.busy and t.flow._closed
    t.captures.acknowledge()
    assert t.flow.controller.requests == []
    assert t.checkpoint.release_count == 2
