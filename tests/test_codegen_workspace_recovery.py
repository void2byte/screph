from types import SimpleNamespace

import pytest

from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService

from ide_interaction.codegen.agent_core.workspace_recovery import (
    WorkspaceChangeJournal,
)
from ide_interaction.codegen.gui.tasks.task_manager import TaskManager
from ide_interaction.codegen.gui.codegen_widget import CodegenWidget


def _execute_and_record(service, journal, **request):
    result = service.execute({"tool": "file", **request})
    journal.record_observation(
        tool_name="screph_file",
        observation=SimpleNamespace(is_error=result.is_error, **result.data),
    )
    return result


def test_workspace_change_journal_rolls_back_update_and_create(tmp_path):
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path, request_id="req-1")
    existing = tmp_path / "existing.py"
    existing.write_bytes(b"before\n")
    assert not _execute_and_record(
        service, journal, command="str_replace", path=existing.name,
        old_str="before", new_str="after",
    ).is_error
    assert not _execute_and_record(
        service, journal, command="create", path="created.py", file_text="new\n",
    ).is_error
    assert [item["change_kind"] for item in journal.applied_payload()] == ["updated", "created"]
    rollback = journal.rollback()
    assert rollback.success
    assert existing.read_bytes() == b"before\n"
    assert not (tmp_path / "created.py").exists()
    assert {item["change_status"] for item in journal.rollback_payload(rollback)} == {"rolled_back"}


def test_workspace_change_journal_refuses_to_overwrite_external_change(tmp_path):
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path, request_id="req-conflict")
    path = tmp_path / "main.py"
    path.write_bytes(b"before\n")
    assert not _execute_and_record(
        service, journal, command="str_replace", path=path.name,
        old_str="before", new_str="builder",
    ).is_error
    path.write_bytes(b"user edit\n")
    rollback = journal.rollback()
    assert not rollback.success
    assert rollback.conflicts == (str(path),)
    assert path.read_bytes() == b"user edit\n"
    assert journal.rollback_payload(rollback)[0]["change_status"] == "rollback_conflict"


class _CooperativeWorker:
    cooperative_stop_only = True

    def __init__(self):
        self.running = True
        self.interruption_requested = False
        self.quit_called = False
        self.terminate_called = False

    def isRunning(self):
        return self.running

    def requestInterruption(self):
        self.interruption_requested = True

    def wait(self, _wait_ms):
        return False

    def quit(self):
        self.quit_called = True

    def terminate(self):
        self.terminate_called = True


def test_task_manager_never_force_terminates_recoverable_worker():
    manager = TaskManager()
    worker = _CooperativeWorker()
    manager.set_worker("chat", worker)

    result = manager.stop_worker("chat", wait_ms=1)

    assert result.requested is True
    assert result.stopped is False
    assert worker.interruption_requested is True
    assert worker.quit_called is False
    assert worker.terminate_called is False
    assert manager.is_running("chat") is True


class _HistoryRestoreHarness:
    _restore_history_entry = CodegenWidget._restore_history_entry
    _restore_history_entry_locked = CodegenWidget._restore_history_entry_locked

    def __init__(self):
        self.editor_updates = []
        self.current_displays = []
        self._current_code_file = None

    def tr(self, text):
        return text

    def _set_editor_code_text(self, text, *, file_path, clean):
        self.editor_updates.append((text, file_path, clean))

    def _set_current_file_display(self, path, *, color):
        self.current_displays.append((path, color))


def test_history_undo_removes_request_created_file_only_when_unchanged(tmp_path):
    path = tmp_path / "created.py"
    path.write_bytes(b"builder\n")
    harness = _HistoryRestoreHarness()
    entry = {
        "file_path": str(path),
        "before_exists": False,
        "before_code": "",
        "after_exists": True,
        "after_code": "builder\n",
    }

    restored, error = harness._restore_history_entry(entry)

    assert restored is True
    assert error == ""
    assert not path.exists()

    path.write_text("user edit\n", encoding="utf-8")
    restored, error = harness._restore_history_entry(entry)

    assert restored is False
    assert "Содержимое файла изменилось" in error
    assert path.read_text(encoding="utf-8") == "user edit\n"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("external_newline_change", [False, True])
def test_real_tool_receipt_through_edit_history_preserves_exact_bytes(tmp_path, newline, external_newline_change):
    from ide_interaction.codegen.gui.edit_history import EditHistory
    from ide_interaction.codegen.gui.workspace_change_presenter import CodegenWorkspaceChangePresenter

    path = tmp_path / "main.py"
    before = ("before" + newline).encode("utf-8")
    path.write_bytes(before)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _execute_and_record(service, journal, command="str_replace",
        path=path.name, old_str="before", new_str="after").is_error
    history = EditHistory()
    presenter = CodegenWorkspaceChangePresenter(
        translate=lambda text: text, add_change_entry=lambda **kwargs: None,
        record_edit=history.record_edit, save_state=lambda: None,
        append_chat=lambda *args, **kwargs: None,
    )
    presenter.present({"workspace_changes": journal.applied_payload()})
    entry = history.peek_last()
    assert entry["before_code"].encode("utf-8") == before
    if external_newline_change:
        newline = "\n" if newline == "\r\n" else "\r\n"
        path.write_bytes(("after" + newline).encode("utf-8"))
    current = path.read_bytes()
    restored, error = _HistoryRestoreHarness()._restore_history_entry(entry)
    assert restored is (not external_newline_change)
    assert bool(error) is external_newline_change
    assert path.read_bytes() == (current if external_newline_change else before)
