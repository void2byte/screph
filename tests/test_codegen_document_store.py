from pathlib import Path
import shutil
import uuid

import pytest

from ide_interaction.codegen.editor_documents import DirtyDocumentError, DocumentStore


def _make_workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_document_store_tracks_dirty_file_state():
    root = _make_workspace_temp_dir("document-store-")
    file_path = root / "script.py"
    store = DocumentStore()

    try:
        snapshot = store.open_document("print('ok')\n", file_path=file_path, clean=True)

        assert snapshot.file_path == str(file_path.resolve())
        assert snapshot.language == "python"
        assert snapshot.dirty is False
        assert store.active_text() == "print('ok')\n"

        changed = store.update_active_text("print('changed')\n")

        assert changed.dirty is True
        assert changed.version > snapshot.version

        saved = store.mark_active_clean(text=changed.current_text)

        assert saved.dirty is False
        assert saved.saved_text == "print('changed')\n"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_document_store_handles_virtual_documents_and_selection():
    store = DocumentStore()

    snapshot = store.open_document("artifact text", clean=False)
    selection = store.set_active_selection(selected_text="artifact", start=0, end=8)

    assert snapshot.file_path is None
    assert snapshot.dirty is True
    assert snapshot.uri.startswith("screph-codegen://documents/")
    assert selection is not None
    assert selection.selected_text == "artifact"
    assert selection.start == 0
    assert selection.end == 8


def test_document_store_rebinds_virtual_document_to_file():
    root = _make_workspace_temp_dir("document-rebind-")
    target = Path(root / "new.py")
    store = DocumentStore()
    try:
        store.open_document("print('ok')", clean=False)

        rebound = store.mark_active_clean(file_path=target, text="print('ok')")

        assert rebound.file_path == str(target.resolve())
        assert rebound.language == "python"
        assert rebound.dirty is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_document_store_keeps_multiple_documents_and_switches_without_losing_dirty_text():
    root = _make_workspace_temp_dir("document-tabs-")
    first = root / "first.py"
    second = root / "second.py"
    store = DocumentStore()
    try:
        first_snapshot = store.open_document("first", file_path=first, clean=True)
        store.update_active_text("first changed")
        second_snapshot = store.open_document("second", file_path=second, clean=True)

        assert [item.document_id for item in store.snapshots()] == [
            first_snapshot.document_id,
            second_snapshot.document_id,
        ]
        restored = store.activate_document(first_snapshot.document_id)
        assert restored.current_text == "first changed"
        assert restored.dirty is True
        assert store.snapshot().document_id == first_snapshot.document_id
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_document_store_requires_explicit_discard_before_closing_dirty_tab():
    store = DocumentStore()
    dirty = store.open_document("draft", clean=False)

    with pytest.raises(DirtyDocumentError):
        store.close_document(dirty.document_id)

    closed, active = store.close_document(dirty.document_id, discard_dirty=True)
    assert closed.document_id == dirty.document_id
    assert active is None
    assert store.snapshots() == ()


def test_document_store_owns_annotations_and_diff_preview():
    store = DocumentStore()
    document = store.open_document("print('ok')", clean=True)

    annotated = store.set_diagnostics(
        document.document_id,
        [{"message": "problem", "startLineNumber": 1}],
    )
    decorated = store.set_decorations(
        document.document_id,
        [{"range": [1, 1, 1, 6], "options": {"inlineClassName": "changed"}}],
    )
    preview = store.open_diff_preview(
        original_text="old",
        modified_text="new",
        file_path="demo.py",
        title="Builder change",
    )

    assert annotated.diagnostics[0]["message"] == "problem"
    assert decorated.decorations[0]["range"] == [1, 1, 1, 6]
    assert preview.language == "python"
    assert preview.original_uri != preview.modified_uri
    assert store.diff_preview == preview
    assert store.close_diff_preview().document_id == document.document_id
