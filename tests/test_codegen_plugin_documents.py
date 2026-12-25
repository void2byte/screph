"""Plugin scoping over the existing acknowledged editor owner."""
from types import SimpleNamespace
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtWidgets import QTextEdit

from ide_interaction.codegen.plugin_ports import CodeWorkspaceOwner, CodeDocumentsPort
from tests.test_codegen_editor_session_controller import _controller
from tests.test_agent_editor_documents import _capture, _command, _post
from tests.test_codegen_document_workflow import _finish


@pytest.fixture
def documents(monkeypatch, tmp_path, qtbot):
    controller, store, _tabs, _ = _controller(monkeypatch, tmp_path)
    widget = controller.parent
    qtbot.addWidget(widget)
    controller.test_errors = []
    monkeypatch.setattr(controller, "_show_error", controller.test_errors.append)
    widget._output_dir, widget._project_json = tmp_path, None
    widget.chat_input = QTextEdit(widget)
    widget.editor_session_controller = controller
    widget._tasks = SimpleNamespace(any_running=lambda: False)
    widget._file_runner_manager = SimpleNamespace(active_status=lambda: {"is_running": False})
    controller.initialize()
    snapshot = controller.set_text("original", file_path=tmp_path / "owned.py", clean=True)
    workspace = CodeWorkspaceOwner(widget, tmp_path).port()
    return CodeDocumentsPort(workspace), controller, store, snapshot


def _dirty_file(documents):
    port, controller, store, snapshot = documents
    target = Path(snapshot.file_path)
    target.write_text("original", encoding="utf-8")
    binding = controller.host.bridge.document_binding(snapshot.document_id)
    _post(controller, "documentChanged", {**binding, "text": "reviewed plugin draft"})
    return port, controller, store, store.document_snapshot(snapshot.document_id), target


def test_plugin_save_writes_real_file_on_worker_and_waits_for_monaco_ack(documents, qtbot):
    port, controller, store, snapshot, target = _dirty_file(documents)
    receipt = port.save(snapshot.document_id, expected_revision=controller.agent_documents.revision(snapshot))
    assert receipt["state"] == "pending" and not receipt["mutation_applied"]
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, "reviewed plugin draft")
    qtbot.waitUntil(lambda: controller.workflow.checkpoint.phase == "finishing")
    assert target.read_text(encoding="utf-8") == "reviewed plugin draft"
    assert port.operation_status(receipt["operation_ref"])["state"] == "pending"
    _finish(controller, qtbot)
    result = port.operation_status(receipt["operation_ref"])
    assert result["state"] == "completed" and result["mutation_applied"]
    assert not store.snapshot().dirty
    assert not controller.test_errors


@pytest.mark.parametrize("change", ["revoke", "owner"])
def test_pending_real_save_rejects_revocation_before_atomic_publication(documents, monkeypatch, qtbot, change):
    from ide_interaction.codegen.editor_documents import file_io as disk_io
    from ide_interaction.codegen.gui.editor_io_worker import editor_io_dispatcher

    port, controller, _store, snapshot, target = _dirty_file(documents)
    entered, release = Event(), Event()
    original = disk_io._replace_staged_file

    def before_publish(temporary, destination, authorize, **kwargs):
        entered.set()
        assert release.wait(5), "Test did not release staged writer"
        return original(temporary, destination, authorize, **kwargs)

    monkeypatch.setattr(disk_io, "_replace_staged_file", before_publish)
    receipt = port.save(snapshot.document_id, expected_revision=controller.agent_documents.revision(snapshot))
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    try:
        _capture(controller, "reviewed plugin draft")
        qtbot.waitUntil(entered.is_set)
        assert target.read_text(encoding="utf-8") == "original"
        if change == "revoke":
            port.revoke()
        else:
            port._workspace.owner.invalidate()
    finally:
        release.set()
    _finish(controller, qtbot)
    qtbot.waitUntil(lambda: not editor_io_dispatcher().requests)
    result = controller.agent_documents.operation_status(receipt["operation_ref"])
    assert result["state"] == ("cancelled" if change == "revoke" else "failed")
    assert result["mutation_applied"] in (False, None)
    assert target.read_text(encoding="utf-8") == "original"
    assert not list(target.parent.glob(".owned.py.*.tmp"))


def test_saved_file_ack_failure_reports_actual_disk_mutation(documents, qtbot):
    port, controller, _store, snapshot, target = _dirty_file(documents)
    receipt = port.save(snapshot.document_id, expected_revision=controller.agent_documents.revision(snapshot))
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, "reviewed plugin draft")
    _finish(controller, qtbot, success=False)
    result = port.operation_status(receipt["operation_ref"])
    assert result["state"] == "failed" and result["mutation_applied"] is True
    assert target.read_text(encoding="utf-8") == "reviewed plugin draft"


@pytest.mark.parametrize("outside_kind", ["absolute", "symlink"])
def test_workspace_snapshot_filters_outside_root_documents_and_active(documents, tmp_path, outside_kind):
    port, controller, _store, snapshot = documents
    target = tmp_path.parent / "outside.py"
    target.write_text("outside", encoding="utf-8")
    if outside_kind == "symlink":
        link = tmp_path / "linked.py"
        try:
            link.symlink_to(target)
        except OSError as error:
            pytest.skip(f"Symlink unavailable: {error}")
        target = link
    outside = controller.set_text("outside", file_path=target, clean=True)
    result = port._workspace.snapshot()
    assert result["active_document"] is None
    assert outside.document_id not in {item["document_id"] for item in result["documents"]}
    assert snapshot.document_id in {item["document_id"] for item in result["documents"]}
    assert outside.document_id not in {item["document_id"] for item in port.documents()}


def test_plugin_edit_uses_real_checkpoint_ack_and_one_use_preview(documents, qtbot):
    port, controller, store, snapshot = documents
    row = next(row for row in port.documents() if row["document_id"] == snapshot.document_id)
    candidate = port.preview_replace(row["document_id"], "changed", expected_revision=row["revision"])
    assert store.snapshot().current_text == "original"
    receipt = port.apply_replace(candidate["preview_token"])
    assert receipt["state"] == "pending"
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, "original")
    assert port.operation_status(receipt["operation_ref"])["state"] == "pending"
    command = _command(controller, "finishCheckpoint")
    binding = controller.host.bridge.document_binding(snapshot.document_id)
    _post(controller, "documentChanged", {**binding, "text": "changed"})
    _post(controller, "checkpointFinished", {"requestId": command["requestId"], "success": True})
    assert port.operation_status(receipt["operation_ref"])["state"] == "completed"
    assert store.snapshot().current_text == "changed" and store.snapshot().dirty
    with pytest.raises(ValueError, match="preview_unavailable"):
        port.apply_replace(candidate["preview_token"])


def test_plugin_edit_rejects_human_keystroke_after_preview(documents, qtbot):
    port, controller, store, snapshot = documents
    revision = controller.agent_documents.revision(snapshot)
    candidate = port.preview_replace(snapshot.document_id, "overwrite", expected_revision=revision)
    receipt = port.apply_replace(candidate["preview_token"])
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, "human latest")
    assert port.operation_status(receipt["operation_ref"])["error_code"] == "editor.stale_revision"
    assert store.snapshot().current_text == "human latest"


def test_plugin_editor_revoke_cancels_only_its_job_before_dispatch(documents, qtbot):
    port, controller, store, snapshot = documents
    receipt = port.read(snapshot.document_id, expected_revision=controller.agent_documents.revision(snapshot))
    port.revoke()
    qtbot.wait(1)
    assert controller.agent_documents.operation_status(receipt["operation_ref"])["state"] == "cancelled"
    assert not controller.host.checkpoints.pending
    with pytest.raises(RuntimeError, match="inactive"):
        port.documents()
    assert store.snapshot().current_text == "original"


def test_plugin_document_scope_rejects_outside_root_and_other_operation(documents, tmp_path):
    port, controller, _store, snapshot = documents
    outside = controller.set_text("secret", file_path=tmp_path.parent / "outside.py", clean=True)
    assert outside.document_id not in {row["document_id"] for row in port.documents()}
    with pytest.raises(ValueError, match="outside_workspace"):
        port.read(outside.document_id, expected_revision=controller.agent_documents.revision(outside))
    with pytest.raises(ValueError, match="operation_unavailable"):
        port.cancel("another-plugin-job")
    from ide_interaction.codegen.editor_host.configuration import MonacoEditorConfiguration
    controller.host.configure_editor(MonacoEditorConfiguration(read_only=True))
    with pytest.raises(ValueError, match="read_only"):
        port.save(snapshot.document_id, expected_revision=controller.agent_documents.revision(snapshot))
