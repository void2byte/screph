"""Acknowledged document I/O, user decisions and real queued Qt ownership."""

import json
from pathlib import Path
from threading import Event
from types import MethodType, SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QObject, QThread
from PySide6.QtWidgets import QFileDialog, QMessageBox

from ide_interaction.codegen.editor_documents import file_io as disk_io
from ide_interaction.codegen.editor_documents.save_operations import (
    DocumentSavePlan,
    document_file_identity,
)
from ide_interaction.codegen.editor_documents.write_guards import (
    EditorFileOperationError,
    editor_write_guard,
)
from ide_interaction.codegen.gui import editor_io_worker
from tests.test_codegen_editor_session_controller import _controller

pytestmark = pytest.mark.usefixtures("qt_application")


@pytest.fixture
def session(monkeypatch, tmp_path, qtbot):
    controller, store, tabs, active = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    errors = []
    monkeypatch.setattr(controller, "_show_error", errors.append)
    controller.test_errors = errors
    yield controller
    if shiboken6.isValid(controller):
        controller.cancel_pending()
    qtbot.waitUntil(
        lambda: not editor_io_worker.editor_io_dispatcher().requests, timeout=6000
    )


def _last_command(session, kind):
    return next(
        command
        for command in reversed(session.host.editor.commands)
        if command["type"] == kind
    )


def _post(session, kind, payload):
    session.host.qt_bridge.postEvent(json.dumps({"type": kind, "payload": payload}))


def _capture(session, texts=None):
    command = _last_command(session, "checkpointDocuments")
    documents = [
        {
            **binding,
            "text": (texts or {}).get(
                binding["documentId"],
                session.document_store.document_snapshot(
                    binding["documentId"]
                ).current_text,
            ),
        }
        for binding in command["documents"]
    ]
    _post(
        session,
        "documentsCheckpointed",
        {"requestId": command["requestId"], "success": True, "documents": documents},
    )
    return command


def _finish(session, qtbot, *, text=None, success=True):
    qtbot.waitUntil(
        lambda: (session.workflow.checkpoint is not None
        and session.workflow.checkpoint.phase == "finishing") or bool(session.test_errors),
        timeout=5000,
    )
    assert not session.test_errors, session.test_errors
    command = _last_command(session, "finishCheckpoint")
    for action in command["actions"]:
        if "document" in action:
            document = action["document"]
            _post(
                session,
                "snapshot",
                {**document, "text": text if text is not None else document["text"]},
            )
    _post(
        session,
        "checkpointFinished",
        {"requestId": command["requestId"], "success": success},
    )


def _file(session, tmp_path, name="script.py", text="saved"):
    target = tmp_path / name
    target.write_text(text, encoding="utf-8")
    return target, session.open_path(target)


def test_save_waits_for_browser_text_and_keeps_newer_text_during_disk_io(
    session, tmp_path, monkeypatch, qtbot
):
    target, snapshot = _file(session, tmp_path)
    entered, release = Event(), Event()
    original = disk_io._atomic_write_editor_file
    threads = []

    def slow_write(*args, **kwargs):
        threads.append(QThread.currentThread())
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(disk_io, "_atomic_write_editor_file", slow_write)
    done = []
    session.save(done=done.append)
    assert target.read_text(encoding="utf-8") == "saved" and not done
    _capture(session, {snapshot.document_id: "last browser edit"})
    try:
        qtbot.waitUntil(lambda: entered.is_set() or bool(session.test_errors))
        assert entered.is_set(), session.test_errors
        assert threads[0] != session.thread()
        # This GUI model publication must not wait for the slow disk worker.
        session.document_store.update_document_text(snapshot.document_id, "newer text")
        assert session.document_store.active_text() == "newer text"
        with pytest.raises(EditorFileOperationError):
            with editor_write_guard(target):
                pytest.fail("Another writer must not enter this path")
    finally:
        release.set()
    _finish(session, qtbot)
    assert target.read_text(encoding="utf-8") == "last browser edit"
    assert session.active_snapshot().saved_text == "last browser edit"
    assert session.active_text() == "newer text" and session.active_snapshot().dirty
    assert done == [True] and not session.test_errors


def test_saved_fixture_document_closes_without_an_unsaved_changes_dialog(
    session, tmp_path, monkeypatch, qtbot
):
    target, snapshot = _file(session, tmp_path, "main.py")
    session.set_text("fixture edit", file_path=target, clean=False)
    assert session.active_snapshot().dirty

    saved = []
    session.save(done=saved.append)
    _capture(session, {snapshot.document_id: "fixture edit"})
    _finish(session, qtbot)
    assert saved == [True]
    assert not session.active_snapshot().dirty
    assert target.read_text(encoding="utf-8") == "fixture edit"

    def unexpected_dialog(*args, **kwargs):
        pytest.fail("A saved fixture must close without an unsaved-changes dialog")

    monkeypatch.setattr(session.workflow, "_ask_changes", unexpected_dialog)
    closed = []
    session.request_close(closed.append)
    _capture(session)
    _finish(session, qtbot)
    assert closed == [True] and not session.test_errors


def test_reentrant_edit_during_snapshot_acceptance_never_starts_disk_write(
    session, tmp_path, monkeypatch, qtbot
):
    target, snapshot = _file(session, tmp_path)
    bridge = session.host.bridge
    original = bridge.accept_document_snapshot

    def accept_then_edit(payload):
        accepted = original(payload)
        session.document_store.update_document_text(snapshot.document_id, "newer edit")
        return accepted

    monkeypatch.setattr(bridge, "accept_document_snapshot", accept_then_edit)
    done = []
    session.save(done=done.append)
    _capture(session, {snapshot.document_id: "browser edit"})

    qtbot.waitUntil(lambda: bool(done))
    assert done == [False]
    assert "changed while its editor snapshot was accepted" in session.test_errors[0]
    assert target.read_text(encoding="utf-8") == "saved"
    assert session.active_text() == "newer edit"
    assert not editor_io_worker.editor_io_dispatcher().requests


def test_save_as_retains_original_document_when_active_tab_changes(
    session, tmp_path, monkeypatch, qtbot
):
    draft = session.set_text("draft", clean=False)
    target = tmp_path / "new.py"
    other_path, other = _file(session, tmp_path, "other.py")
    session.host.activate_document(draft.document_id)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    session.save_as()
    session.host.activate_document(other.document_id)
    _capture(session, {draft.document_id: "fresh draft"})
    _finish(session, qtbot)
    assert target.read_text(encoding="utf-8") == "fresh draft"
    assert session.document_store.active_document_id == other.document_id
    assert session.document_store.document_snapshot(draft.document_id) is None
    assert not session.document_store.find_by_file_path(target).dirty
    assert other_path.read_text(encoding="utf-8") == "saved"


def test_close_all_collects_decisions_before_any_file_write(
    session, tmp_path, monkeypatch
):
    first_path, first = _file(session, tmp_path, "first.py")
    second_path, second = _file(session, tmp_path, "second.py")
    choices = iter([QMessageBox.StandardButton.Save, QMessageBox.StandardButton.Cancel])
    monkeypatch.setattr(
        session.workflow, "_ask_changes", lambda *args, **kwargs: next(choices)
    )
    done = []
    session.request_close(done.append)
    _capture(
        session, {first.document_id: "first edit", second.document_id: "second edit"}
    )
    assert done == [False]
    assert (
        first_path.read_text(encoding="utf-8")
        == second_path.read_text(encoding="utf-8")
        == "saved"
    )
    assert len(session.document_store.snapshots()) == 2
    assert not any(c["type"] == "closeDocument" for c in session.host.editor.commands)


@pytest.mark.parametrize("late_change", ["new_document", "same_text_new_publication"])
def test_close_all_rejects_state_created_while_awaiting_editor_ack(
    session, tmp_path, qtbot, late_change
):
    target, snapshot = _file(session, tmp_path)
    done = []
    session.request_close(done.append)
    _capture(session)
    assert not done and session.active_snapshot() is not None
    if late_change == "new_document":
        session.set_text("new draft", clean=False)
    else:
        session.set_text("saved", file_path=target, clean=True)
    _finish(session, qtbot)
    assert done == [False] and session.test_errors
    assert session.document_store.document_snapshot(snapshot.document_id) is not None
    assert not any(c["type"] == "closeDocument" for c in session.host.editor.commands)


def test_partial_save_failure_never_closes_documents(
    session, tmp_path, monkeypatch, qtbot
):
    first_path, first = _file(session, tmp_path, "first.py")
    second_path, second = _file(session, tmp_path, "second.py")
    second_path.write_text("external edit", encoding="utf-8")
    monkeypatch.setattr(
        session.workflow,
        "_ask_changes",
        lambda *args, **kwargs: QMessageBox.StandardButton.Save,
    )
    done = []
    session.request_close(done.append)
    _capture(
        session, {first.document_id: "first edit", second.document_id: "second edit"}
    )
    _finish(session, qtbot)
    assert done == [False] and session.test_errors
    assert first_path.read_text(encoding="utf-8") == "first edit"
    assert second_path.read_text(encoding="utf-8") == "external edit"
    assert not session.document_store.document_snapshot(first.document_id).dirty
    assert session.document_store.document_snapshot(second.document_id).dirty
    assert len(session.document_store.snapshots()) == 2


def test_postcommit_cleanup_failure_binds_saved_draft_stops_batch_and_keeps_documents(
    session, tmp_path, monkeypatch, qtbot
):
    draft = session.set_text("virtual draft", clean=False)
    target = tmp_path / "committed.py"
    second_path, second = _file(session, tmp_path, "second.py")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    monkeypatch.setattr(session.workflow, "_ask_changes",
                        lambda *args, **kwargs: QMessageBox.StandardButton.Save)
    unlink = Path.unlink

    def deny_owned_stage(item, *args, **kwargs):
        if item.parent == tmp_path and item.name.startswith(".committed.py.") and target.exists():
            raise PermissionError("injected post-publication cleanup denial")
        return unlink(item, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", deny_owned_stage)
    done = []
    session.request_close(done.append)
    _capture(session, {draft.document_id: "actual saved browser text", second.document_id: "second draft"})
    _finish(session, qtbot)
    assert done == [False] and session.workflow.file_writes_applied
    assert "Файл сохранён, но очистка временного файла не завершена" in session.test_errors[0]
    assert "injected post-publication cleanup denial" in session.test_errors[0]
    assert target.read_bytes() == b"actual saved browser text"
    saved = session.document_store.find_by_file_path(target)
    assert saved is not None and saved.saved_text == "actual saved browser text" and not saved.dirty
    assert session.document_store.document_snapshot(draft.document_id) is None
    assert second_path.read_bytes() == b"saved"
    assert session.document_store.document_snapshot(second.document_id).dirty
    assert len(session.document_store.snapshots()) == 2
    assert not any(command["type"] == "closeDocument" for command in session.host.editor.commands)


def test_precommit_save_failure_returns_no_written_receipt(session, tmp_path, monkeypatch, qtbot):
    draft = session.set_text("unsaved draft", clean=False)
    target = tmp_path / "not-created.py"

    def deny_link(*args, **kwargs):
        raise PermissionError("injected prepublication failure")

    monkeypatch.setattr(disk_io.os, "link", deny_link)
    delivered = []
    editor_io_worker.editor_io_dispatcher().submit(
        [DocumentSavePlan(draft, target, None)], lambda *args: delivered.append(args), owner=session)
    qtbot.waitUntil(lambda: bool(delivered))
    assert delivered[0][0] == () and "prepublication failure" in delivered[0][1]
    assert not target.exists() and not list(tmp_path.glob(".not-created.py.*.tmp"))
    assert session.document_store.document_snapshot(draft.document_id).dirty


def test_timeout_and_late_snapshot_do_not_save_cached_text(session, tmp_path, qtbot):
    target, snapshot = _file(session, tmp_path)
    session.host.checkpoints.timeout_ms = 40
    done = []
    session.save(done=done.append)
    command = _last_command(session, "checkpointDocuments")
    qtbot.waitUntil(lambda: bool(done))
    _post(
        session,
        "documentsCheckpointed",
        {
            "requestId": command["requestId"],
            "success": True,
            "documents": [{**command["documents"][0], "text": "late text"}],
        },
    )
    assert done == [False] and session.test_errors
    assert target.read_text(encoding="utf-8") == session.active_text() == "saved"
    assert not session.host.checkpoints.pending


def test_destroying_checkpoint_owner_revokes_request_without_callback(
    session, tmp_path, qtbot
):
    _, snapshot = _file(session, tmp_path)
    owner = QObject()
    called = []
    request = session.host.checkpoints.capture(
        [snapshot.document_id], lambda *args: called.append(args), owner=owner
    )
    command = _last_command(session, "checkpointDocuments")
    owner.deleteLater()
    qtbot.waitUntil(lambda: not shiboken6.isValid(owner))
    _post(
        session,
        "documentsCheckpointed",
        {
            "requestId": command["requestId"],
            "success": True,
            "documents": [{**command["documents"][0], "text": "late text"}],
        },
    )
    assert not called and not session.host.checkpoints.pending
    assert session.active_text() == "saved"


def test_save_as_rejects_another_open_document_before_io(
    session, tmp_path, monkeypatch
):
    first_path, first = _file(session, tmp_path, "first.py")
    second_path, second = _file(session, tmp_path, "second.py")
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *args: (str(first_path), "")
    )
    done = []
    session.save_as(done=done.append)
    _capture(session, {second.document_id: "do not overwrite first"})
    assert done == [False] and session.test_errors
    assert first_path.read_text(encoding="utf-8") == "saved"
    assert session.active_snapshot().document_id == second.document_id


def test_cancel_while_waiting_for_close_ack_keeps_documents(session, tmp_path, qtbot):
    _, snapshot = _file(session, tmp_path)
    done = []
    session.request_close(done.append)
    _capture(session)
    session.cancel_pending()
    _finish(session, qtbot)
    assert done == [False]
    assert session.document_store.document_snapshot(snapshot.document_id) is not None
    assert not any(c["type"] == "closeDocument" for c in session.host.editor.commands)


def test_cancellation_during_native_dialog_keeps_the_request_until_dialog_returns(
    session, tmp_path, monkeypatch
):
    target, snapshot = _file(session, tmp_path)
    done = []

    def choose(*args, **kwargs):
        session.cancel_pending()
        assert session.document_operation_busy and not done
        return QMessageBox.StandardButton.Save

    monkeypatch.setattr(session.workflow, "_ask_changes", choose)
    session.request_close(done.append)
    _capture(session, {snapshot.document_id: "unsaved"})
    assert done == [False] and not session.document_operation_busy
    assert (
        target.read_text(encoding="utf-8") == "saved"
        and session.active_snapshot().dirty
    )


def test_cancelled_reload_does_not_replace_editor_text(
    session, tmp_path, monkeypatch, qtbot
):
    target, snapshot = _file(session, tmp_path)
    target.write_text("new disk contents", encoding="utf-8")
    entered, release = Event(), Event()
    original = editor_io_worker.perform_document_io

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(editor_io_worker, "perform_document_io", blocked)
    session.reload_active()
    _capture(session)
    try:
        qtbot.waitUntil(entered.is_set)
        session.cancel_pending()
    finally:
        release.set()
    _finish(session, qtbot)
    assert session.active_text() == "saved"
    assert session.active_snapshot().saved_text == "saved"
    assert not _last_command(session, "finishCheckpoint")["actions"]


def test_reload_accepts_its_own_snapshot_and_marks_disk_text_clean(
    session, tmp_path, qtbot
):
    target, snapshot = _file(session, tmp_path)
    target.write_text("external disk text", encoding="utf-8")
    session.reload_active()
    _capture(session)
    _finish(session, qtbot)

    assert not session.document_operation_busy
    assert not session.test_errors
    assert session.active_text() == "external disk text"
    assert session.active_snapshot().saved_text == "external disk text"
    assert not session.active_snapshot().dirty
    assert target.read_text(encoding="utf-8") == "external disk text"


def test_reload_rejects_a_later_edit_after_its_own_snapshot(
    session, tmp_path, qtbot
):
    target, snapshot = _file(session, tmp_path)
    target.write_text("external disk text", encoding="utf-8")
    session.reload_active()
    _capture(session)
    qtbot.waitUntil(
        lambda: session.workflow.checkpoint is not None
        and session.workflow.checkpoint.phase == "finishing"
    )
    command = _last_command(session, "finishCheckpoint")
    document = command["actions"][0]["document"]
    _post(session, "snapshot", {**document, "text": "external disk text"})
    _post(session, "documentChanged", {**document, "text": "late browser edit"})
    _post(session, "checkpointFinished", {"requestId": command["requestId"], "success": True})

    assert not session.document_operation_busy
    assert "changed before the editor acknowledged" in session.test_errors[0]
    assert session.active_text() == "late browser edit"
    assert session.active_snapshot().dirty
    assert target.read_text(encoding="utf-8") == "external disk text"


def test_queued_io_cancel_and_destroyed_owner_release_leases(
    session, tmp_path, monkeypatch, qtbot
):
    first_path, first = _file(session, tmp_path, "first.py")
    second_path, second = _file(session, tmp_path, "second.py")
    dispatcher = editor_io_worker.editor_io_dispatcher()
    entered, release = Event(), Event()
    original = editor_io_worker.perform_document_io

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(editor_io_worker, "perform_document_io", blocked)
    callbacks = []
    owner = QObject()
    first_request = dispatcher.submit(
        [DocumentSavePlan(first, first_path, document_file_identity(first_path))],
        lambda *args: callbacks.append(args),
        owner=owner,
    )
    try:
        qtbot.waitUntil(entered.is_set)
        queued = dispatcher.submit(
            [
                DocumentSavePlan(
                    second, second_path, document_file_identity(second_path)
                )
            ],
            lambda *args: callbacks.append(args),
            owner=owner,
        )
        queued.cancel()
        queued.cancel()
        assert len(callbacks) == 1 and "cancelled" in callbacks[0][1]
        with editor_write_guard(second_path):
            pass
        owner.deleteLater()
        qtbot.waitUntil(lambda: not shiboken6.isValid(owner))
    finally:
        release.set()
    qtbot.waitUntil(lambda: not dispatcher.requests)
    assert len(callbacks) == 1
    assert (
        first_path.read_text(encoding="utf-8")
        == second_path.read_text(encoding="utf-8")
        == "saved"
    )


def test_window_flow_smoke_reports_only_after_the_acknowledged_save(session, qtbot, capsys):
    from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow

    widget = SimpleNamespace(
        _open_code_path=session.open_path,
        _set_editor_code_text=session.set_text,
        _ensure_editor_host=lambda: session.host,
        _get_active_editor_snapshot=session.active_snapshot,
        _editor_session=lambda: session,
    )
    widget._save_code_file = MethodType(CodegenWidget._save_code_file, widget)
    window = SimpleNamespace(codegen_widget=widget, startup_diagnostics=lambda: {})
    window._finish_flow_smoke = MethodType(CodegenWindow._finish_flow_smoke, window)
    CodegenWindow._run_flow_smoke(window)
    try:
        assert not capsys.readouterr().out
        target = Path(window._flow_smoke_tempdir.name) / "flow_smoke.py"
        assert target.read_text(encoding="utf-8") == "print('window flow')\n"
        _capture(session)
        _finish(session, qtbot)
        report = json.loads(capsys.readouterr().out)
        assert report["saved_file_matches"] and not report["dirty"]
        assert report["selected_text"] == "print"
        assert report["selection_start"] == 0 and report["selection_end"] == 5
    finally:
        window._flow_smoke_tempdir.cleanup()
