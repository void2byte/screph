from pathlib import Path
import os
import shutil
import uuid

import pytest

from ide_interaction.codegen.editor_documents import (
    DocumentConflictError,
    DocumentStore,
    EditorDocumentController,
    atomic_write_editor_file,
)
from ide_interaction.codegen.editor_documents import file_io as editor_disk_io
from ide_interaction.codegen.editor_host import MonacoEditorHost
from ide_interaction.codegen.editor_documents.save_operations import DocumentSavePlan, document_file_identity, write_document
from ide_interaction.codegen.editor_documents.write_guards import reserve_file_operation, release_file_operation


class _FakeMonacoEditor:
    def __init__(self) -> None:
        self.commands = []
        self.qt_bridge = None

    def dispatch_command(self, command):
        self.commands.append(command)

    def set_qt_bridge(self, qt_bridge) -> None:
        self.qt_bridge = qt_bridge


def _make_workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _controller(monkeypatch):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    store = DocumentStore()
    host = MonacoEditorHost(editor=_FakeMonacoEditor(), document_store=store)
    return EditorDocumentController(host=host, store=store)


def test_editor_document_controller_reuses_open_file_and_preserves_dirty_text(monkeypatch):
    root = _make_workspace_temp_dir("document-controller-open-")
    target = root / "script.py"
    target.write_text("saved", encoding="utf-8")
    controller = _controller(monkeypatch)
    try:
        opened = controller.open_path(target)
        controller.store.update_active_text("dirty")
        reopened = controller.open_path(target)

        assert reopened.document_id == opened.document_id
        assert reopened.current_text == "dirty"
        assert reopened.dirty is True
        assert len(controller.documents()) == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_editor_document_controller_saves_atomically_and_rebinds_virtual_tab(monkeypatch):
    root = _make_workspace_temp_dir("document-controller-save-")
    target = root / "nested" / "script.py"
    controller = _controller(monkeypatch)
    try:
        virtual = controller.show_text("print('ok')\n", clean=False)
        lease = reserve_file_operation([target])
        try:
            write_document(DocumentSavePlan(virtual, target, None), reservation=lease)
            controller.store.update_active_text("newer text")
            saved = controller.store.mark_document_saved(virtual.document_id, file_path=target, text=virtual.current_text)
        finally:
            release_file_operation(lease)

        assert target.read_text(encoding="utf-8") == "print('ok')\n"
        assert saved.file_path == str(target.resolve())
        assert saved.dirty is True
        assert saved.current_text == "newer text"
        assert saved.saved_text == "print('ok')\n"
        assert controller.store.document_snapshot(virtual.document_id) is None
        assert len(controller.documents()) == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_document_save_rejects_replaced_destination(monkeypatch):
    root = _make_workspace_temp_dir("document-controller-conflict-")
    first = root / "first.py"
    second = root / "second.py"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    controller = _controller(monkeypatch)
    try:
        snapshot = controller.open_path(first)
        plan = DocumentSavePlan(snapshot, first, document_file_identity(first))
        second.replace(first)
        lease = reserve_file_operation([first])
        try:
            with pytest.raises(DocumentConflictError):
                write_document(plan, reservation=lease)
        finally:
            release_file_operation(lease)
        assert first.read_text(encoding="utf-8") == "second"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _sharing_denied(code):
    error = PermissionError("injected Windows sharing denial")
    error.winerror = code
    return error


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing semantics")
@pytest.mark.parametrize("code", [5, 32])
def test_editor_save_retries_transient_sharing_denial(tmp_path, monkeypatch, code):
    target = tmp_path / "main.py"
    target.write_text("old", encoding="utf-8")
    original = os.replace
    attempts = []

    def replace(source, destination):
        attempts.append((source, destination))
        if len(attempts) == 1:
            assert target.read_text(encoding="utf-8") == "old"
            raise _sharing_denied(code)
        return original(source, destination)

    monkeypatch.setattr(editor_disk_io.os, "replace", replace)
    atomic_write_editor_file(target, "new")
    assert len(attempts) == 2
    assert target.read_text(encoding="utf-8") == "new"
    assert list(tmp_path.glob(".main.py.*.tmp")) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing semantics")
def test_editor_save_permanent_denial_preserves_destination(tmp_path, monkeypatch):
    target = tmp_path / "main.py"
    target.write_text("old", encoding="utf-8")
    attempts = []

    def replace(source, destination):
        attempts.append((source, destination))
        raise _sharing_denied(5)

    monkeypatch.setattr(editor_disk_io.os, "replace", replace)
    monkeypatch.setattr(editor_disk_io.time, "sleep", lambda _seconds: None)
    with pytest.raises(PermissionError):
        atomic_write_editor_file(target, "new")
    assert len(attempts) == 11
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.glob(".main.py.*.tmp")) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing semantics")
def test_editor_save_refuses_concurrent_destination_change_during_retry(tmp_path, monkeypatch):
    target = tmp_path / "main.py"
    target.write_text("old", encoding="utf-8")
    attempts = []

    def replace(source, destination):
        attempts.append((source, destination))
        raise _sharing_denied(32)

    monkeypatch.setattr(editor_disk_io.os, "replace", replace)
    monkeypatch.setattr(editor_disk_io.time, "sleep", lambda _seconds: target.write_text("foreign writer", encoding="utf-8"))
    with pytest.raises(DocumentConflictError, match="changed during save"):
        atomic_write_editor_file(target, "new")
    assert len(attempts) == 1
    assert target.read_text(encoding="utf-8") == "foreign writer"
    assert list(tmp_path.glob(".main.py.*.tmp")) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing semantics")
def test_editor_save_preserves_replacement_of_staged_file(tmp_path, monkeypatch):
    target = tmp_path / "main.py"
    target.write_text("old", encoding="utf-8")
    attempts = []

    def replace(source, destination):
        attempts.append((Path(source), destination))
        raise _sharing_denied(32)

    def replace_stage(_seconds):
        staged = attempts[0][0]
        staged.unlink()
        staged.write_text("another writer's staged content", encoding="utf-8")

    monkeypatch.setattr(editor_disk_io.os, "replace", replace)
    monkeypatch.setattr(editor_disk_io.time, "sleep", replace_stage)
    with pytest.raises(DocumentConflictError, match="changed during save"):
        atomic_write_editor_file(target, "new")
    assert len(attempts) == 1
    assert target.read_text(encoding="utf-8") == "old"
    assert attempts[0][0].read_text(encoding="utf-8") == "another writer's staged content"


def test_direct_editor_writer_reports_committed_target_when_link_cleanup_fails(tmp_path, monkeypatch):
    target = tmp_path / "new.py"
    unlink = Path.unlink

    def deny_owned_stage(item, *args, **kwargs):
        if item.parent == tmp_path and item.name.startswith(".new.py.") and target.exists():
            raise PermissionError("injected post-publication cleanup denial")
        return unlink(item, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", deny_owned_stage)
    with pytest.raises(editor_disk_io.EditorFilePublicationError) as failure:
        atomic_write_editor_file(target, "saved bytes\n", exclusive=True)
    assert failure.value.target == target
    assert isinstance(failure.value.__cause__, PermissionError)
    assert "post-publication cleanup denial" in failure.value.cleanup_error
    assert target.read_bytes() == b"saved bytes\n"
    staged, = tmp_path.glob(".new.py.*.tmp")
    assert staged.read_bytes() == target.read_bytes()


def test_editor_writer_does_not_unlink_foreign_stage_before_publication(tmp_path, monkeypatch):
    target = tmp_path / "new.py"

    def replace_stage():
        staged, = tmp_path.glob(".new.py.*.tmp")
        staged.rename(tmp_path / "original-owned-stage")
        staged.write_bytes(b"foreign staging bytes")

    with pytest.raises(DocumentConflictError, match="staged file changed"):
        atomic_write_editor_file(target, "saved bytes\n", exclusive=True, before_publish=replace_stage)
    assert not target.exists()
    staged, = tmp_path.glob(".new.py.*.tmp")
    assert staged.read_bytes() == b"foreign staging bytes"


def test_editor_replace_never_adopts_foreign_stage_before_retry_snapshot(tmp_path, monkeypatch):
    target = tmp_path / "main.py"
    target.write_bytes(b"old target")
    replace = editor_disk_io._replace_staged_file

    def replace_before_identity_capture(temporary, destination, before_publish, **kwargs):
        temporary.rename(tmp_path / "original-owned-stage")
        temporary.write_bytes(b"foreign staging bytes")
        return replace(temporary, destination, before_publish, **kwargs)

    monkeypatch.setattr(editor_disk_io, "_replace_staged_file", replace_before_identity_capture)
    with pytest.raises(DocumentConflictError, match="changed during save"):
        atomic_write_editor_file(target, "new target")
    assert target.read_bytes() == b"old target"
    staged, = tmp_path.glob(".main.py.*.tmp")
    assert staged.read_bytes() == b"foreign staging bytes"
