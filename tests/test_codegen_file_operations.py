"""Real workspace entries, document state and queued GUI delivery; no user files."""

from ui_common import notifications

from pathlib import Path
from threading import Event

import pytest
import shiboken6
from PySide6.QtCore import QPoint, QThread, QTimer, Qt
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QVBoxLayout, QWidget

from ide_interaction.codegen.editor_documents import DocumentStore, atomic_write_editor_file
from ide_interaction.codegen.editor_documents.file_operations import WorkspaceFileOperations
from ide_interaction.codegen.editor_documents.write_guards import (
    EditorFileOperationError, editor_write_guard, release_file_operation, reserve_file_operation,
)
from ide_interaction.codegen.editor_host.monaco_bridge import MonacoBridge
from ide_interaction.codegen.gui.explorer.file_explorer_widget import FileExplorerWidget
from ide_interaction.codegen.gui.shell_services import CodegenProjectStateStore
from tests.test_codegen_editor_session_controller import _controller

pytestmark = pytest.mark.usefixtures("qt_application")


@pytest.fixture
def explorer(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    FileExplorerWidget._SHARED_LOCAL_STATE = None
    parent = QWidget()
    qtbot.addWidget(parent)
    layout = QVBoxLayout(parent)
    widget = FileExplorerWidget(parent)
    layout.addWidget(widget)
    root = tmp_path / "workspace"
    root.mkdir()
    widget.set_root_path(root)
    parent.show()
    unexpected_warnings = []
    monkeypatch.setattr(notifications, "warning", lambda *args: unexpected_warnings.append(args))
    yield widget
    if shiboken6.isValid(widget):
        widget.cancel_file_operation()
    FileExplorerWidget._SHARED_LOCAL_STATE = None
    assert not unexpected_warnings


def _no_trash(_path):
    pytest.fail("No trash call is expected")


def test_names_root_and_scope_cannot_redirect_file_operations(tmp_path):
    owner = WorkspaceFileOperations()
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("preserve", encoding="utf-8")
    for name in ("../outside.txt", str(outside), "..", "a/b", "a\\b", "a:stream", "NUL.txt", "CON", "name.", "name "):
        with pytest.raises(EditorFileOperationError):
            owner.prepare(root, "create_file", root, name=name)
    for operation in ("rename", "trash"):
        with pytest.raises(EditorFileOperationError, match="root"):
            owner.prepare(root, operation, root, name="other")
        with pytest.raises(EditorFileOperationError, match="outside"):
            owner.prepare(root, operation, outside, name="other")
    assert outside.read_text(encoding="utf-8") == "preserve"
    assert list(root.iterdir()) == []


def test_exclusive_create_and_rename_preserve_racing_destination(tmp_path):
    owner = WorkspaceFileOperations()
    for operation in ("create_file", "create_folder", "rename"):
        root = tmp_path / operation
        root.mkdir()
        source = root / "original.txt"
        source.write_text("original", encoding="utf-8")
        plan = owner.prepare(root, operation, source, name="destination")
        if operation == "create_folder":
            plan.destination.mkdir()
            survivor = plan.destination / "keep.txt"
        else:
            survivor = plan.destination
        survivor.write_text("racing writer", encoding="utf-8")
        result = owner.execute(plan, move_to_trash=_no_trash)
        assert not result.success and result.code == "destination_exists"
        assert survivor.read_text(encoding="utf-8") == "racing writer"
        assert source.read_text(encoding="utf-8") == "original"


def test_replaced_entry_and_replaced_parent_invalidate_prepared_action(tmp_path):
    owner = WorkspaceFileOperations()
    folder = tmp_path / "folder"
    folder.mkdir()
    source = folder / "source.txt"
    source.write_text("original", encoding="utf-8")
    captured = owner.capture(tmp_path, source)
    plan = owner.prepare(tmp_path, "rename", source, name="renamed.txt")
    source.rename(folder / "preserved.txt")
    source.write_text("replacement", encoding="utf-8")
    with pytest.raises(EditorFileOperationError) as error:
        owner.prepare(tmp_path, "rename", source, name="renamed.txt", captured=captured)
    assert error.value.code == "stale_path"
    assert owner.execute(plan, move_to_trash=_no_trash).code == "stale_path"
    plan = owner.prepare(tmp_path, "trash", source)
    folder.rename(tmp_path / "old-folder")
    folder.mkdir()
    source.write_text("new parent", encoding="utf-8")
    assert owner.execute(plan, move_to_trash=_no_trash).code == "stale_path"
    assert source.read_text(encoding="utf-8") == "new parent"


def test_linked_parent_is_not_followed_for_mutations(tmp_path):
    owner = WorkspaceFileOperations()
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Host cannot create a test symlink: {exc}")
    with pytest.raises(EditorFileOperationError) as error:
        owner.prepare(tmp_path, "create_file", link, name="escaped.txt")
    assert error.value.code == "linked_path"
    assert not (real / "escaped.txt").exists()


def test_dirty_descendants_block_trash_but_survive_rename(tmp_path):
    owner = WorkspaceFileOperations()
    folder = tmp_path / "source"
    folder.mkdir()
    target = folder / "draft.py"
    target.write_text("saved", encoding="utf-8")
    store = DocumentStore()
    opened = store.open_document("saved", file_path=target)
    store.update_document_text(opened.document_id, "unsaved")
    result = owner.execute(owner.prepare(tmp_path, "trash", folder), move_to_trash=_no_trash)
    assert result.code == "dirty_buffer" and target.exists()
    plan = owner.prepare(tmp_path, "rename", folder, name="renamed")
    assert owner.execute(plan, move_to_trash=_no_trash).success
    changes = store.reconcile_file_operation(folder, plan.destination)
    rebound = store.find_by_file_path(plan.destination / target.name)
    assert len(changes) == 1 and rebound.current_text == "unsaved"
    assert rebound.saved_text == "saved" and rebound.dirty
    assert (plan.destination / target.name).read_text(encoding="utf-8") == "saved"


def test_reservation_blocks_controlled_writes_without_blocking_buffer_updates(tmp_path):
    target = tmp_path / "file.py"
    target.write_text("saved", encoding="utf-8")
    store = DocumentStore()
    store.open_document("saved", file_path=target)
    reservation = reserve_file_operation([target])
    try:
        with pytest.raises(EditorFileOperationError) as error:
            atomic_write_editor_file(target, "overwrite")
        assert error.value.code == "busy"
        with pytest.raises(EditorFileOperationError):
            reserve_file_operation([tmp_path])
        store.update_active_text("typed during operation")
        assert store.active_dirty()
        assert target.read_text(encoding="utf-8") == "saved"
    finally:
        release_file_operation(reservation)
    with editor_write_guard(target) as dirty:
        assert dirty


def test_cancel_before_commit_and_trash_failure_do_not_delete(tmp_path):
    owner = WorkspaceFileOperations()
    source = tmp_path / "source.txt"
    source.write_text("keep", encoding="utf-8")
    plan = owner.prepare(tmp_path, "trash", source)
    assert owner.execute(plan, move_to_trash=_no_trash, should_stop=lambda: True).code == "cancelled"
    def unavailable(_path):
        raise EditorFileOperationError("trash_failed", "not supported")
    assert owner.execute(plan, move_to_trash=unavailable).code == "trash_failed"
    assert source.read_text(encoding="utf-8") == "keep"


def test_explorer_f2_renames_dirty_tab_through_owner(explorer, qtbot, monkeypatch, tmp_path):
    root = explorer.root_path()
    source = root / "file.py"
    source.write_text("saved", encoding="utf-8")
    controller, store, tabs, active = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    controller.open_path(source)
    store.update_active_text("unsaved")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a: ("renamed.py", True))
    explorer.show()
    explorer.activateWindow()
    qtbot.waitUntil(lambda: explorer._model.index(str(source)).isValid())
    explorer._view.setCurrentIndex(explorer._model.index(str(source)))
    explorer._view.setFocus()
    qtbot.waitUntil(explorer._view.hasFocus)
    with qtbot.waitSignal(explorer.file_operation_completed, timeout=5000) as done:
        qtbot.keyClick(explorer._view, Qt.Key.Key_F2)
    assert done.args[0].success
    assert (root / "renamed.py").read_text(encoding="utf-8") == "saved"
    assert active[-1].file_path == str(root / "renamed.py")
    assert store.active_text() == "unsaved" and store.active_dirty()
    assert tabs.tabText(tabs.currentIndex()) == "renamed.py *"
    assert explorer._model.isReadOnly()
    assert explorer._model.supportedDragActions() == Qt.DropAction.CopyAction


def test_empty_space_menu_protects_root_and_invalid_create_preserves_files(explorer, monkeypatch):
    actions = {}
    def inspect_menu():
        menu = explorer.findChildren(QMenu)[-1]
        actions.update({action.objectName():action.isEnabled() for action in menu.actions() if action.objectName()})
        menu.close()
    QTimer.singleShot(0, inspect_menu)
    explorer._open_context_menu(QPoint(-1, -1))
    assert actions == {"codegen_explorer_rename":False, "codegen_explorer_trash":False}
    monkeypatch.setattr(QInputDialog, "getText", lambda *a: ("../escape.py", True))
    warnings = []
    monkeypatch.setattr(notifications, "warning", lambda *a: warnings.append(a))
    explorer._create_file(explorer.root_path())
    assert len(warnings) == 1
    assert not (explorer.root_path().parent / "escape.py").exists()


def test_background_trash_preserves_late_text_after_view_destruction(explorer, qtbot, monkeypatch, tmp_path):
    source = explorer.root_path() / "folder"
    source.mkdir()
    path = source / "file.py"
    path.write_text("saved", encoding="utf-8")
    controller, store, tabs, active = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    controller.open_path(path)
    published = next(c["document"] for c in reversed(controller.host.editor.commands) if c["type"] == "openDocument")
    dispatcher = explorer._dispatcher
    entered, release = Event(), Event()
    worker_threads = []
    moved_to = tmp_path / "test-trash"
    def slow_trash(target):
        worker_threads.append(QThread.currentThread())
        entered.set()
        assert release.wait(5), "Test did not release the native operation"
        target.rename(moved_to)
        return str(moved_to)
    monkeypatch.setattr(dispatcher, "_trash", slow_trash)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    explorer._delete_path(source)
    try:
        qtbot.waitUntil(entered.is_set)
        assert worker_threads[0] != dispatcher.thread()
        responded = []
        QTimer.singleShot(0, lambda: responded.append(True))
        qtbot.waitUntil(lambda: bool(responded))
        with pytest.raises(EditorFileOperationError):
            atomic_write_editor_file(path, "unsafe write")
        assert CodegenProjectStateStore().save(
            project_json=path, output_dir=source, chat_messages=[],
        ) is None
        assert not (source / ".screph_codegen_state.json").exists()
        controller.host.bridge.handle_event({"type":"documentChanged", "payload":{**published, "text":"late edit"}})
        explorer.deleteLater()
        qtbot.waitUntil(lambda: not shiboken6.isValid(explorer))
        with qtbot.waitSignal(dispatcher.completed, timeout=5000) as done:
            release.set()
        assert done.args[0].success
        assert store.active_text() == "late edit" and store.active_dirty()
        assert store.active_file_path() is None
        assert (moved_to / "file.py").read_text(encoding="utf-8") == "saved"
        assert not source.exists()
        assert not dispatcher._operations
    finally:
        release.set()


def test_stale_monaco_events_cannot_resurrect_closed_or_reopened_file(tmp_path):
    store = DocumentStore()
    bridge = MonacoBridge(document_store=store)
    source = tmp_path / "file.py"
    snapshot = store.open_document("saved", file_path=source)
    old_payload = bridge.open_document_command(snapshot)["document"]
    store.close_document(snapshot.document_id)
    bridge.close_document_command(document_id=snapshot.document_id, next_document=None)
    for event in ("documentChanged", "snapshot"):
        bridge.handle_event({"type":event,"payload":{**old_payload,"text":"late response"}})
    assert store.snapshots() == ()
    snapshot = store.open_document("reopened", file_path=source)
    current_payload = bridge.open_document_command(snapshot)["document"]
    bridge.handle_event({"type":"snapshot", "payload":{**old_payload,"text":"stale"}})
    assert store.active_text() == "reopened"
    bridge.handle_event({"type":"documentChanged", "payload":{**current_payload,"text":"current edit"}})
    assert store.active_text() == "current edit" and store.active_dirty()
    active = store.open_document("other tab", file_path=tmp_path / "other.py")
    bridge.open_document_command(active)
    bridge.handle_event({"type":"snapshot", "payload":{**current_payload,"text":"current edit", "dirty":True, "clean":False}})
    assert store.active_document_id == active.document_id
    assert store.active_text() == "other tab"


def test_queued_cancel_releases_path_and_never_executes_after_owner_destruction(explorer, qtbot, monkeypatch, tmp_path):
    dispatcher = explorer._dispatcher
    owner = WorkspaceFileOperations()
    source = explorer.root_path() / "source.txt"
    source.write_text("keep", encoding="utf-8")
    entered, release = Event(), Event()
    completed = []
    def slow_trash(path):
        entered.set()
        assert release.wait(5)
        path.rename(tmp_path / "test-trash.txt")
        return ""
    monkeypatch.setattr(dispatcher, "_trash", slow_trash)
    record_completion = completed.append
    dispatcher.completed.connect(record_completion)
    first = owner.prepare(explorer.root_path(), "trash", source)
    queued = owner.prepare(explorer.root_path(), "create_file", explorer.root_path(), name="queued.txt")
    queued_owner = QWidget(explorer)
    try:
        dispatcher.submit(first, owner=explorer)
        qtbot.waitUntil(entered.is_set)
        dispatcher.submit(queued, owner=queued_owner)
        queued_owner.deleteLater()
        qtbot.waitUntil(lambda: len(completed) == 1)
        assert completed[0].plan == queued and completed[0].code == "cancelled"
        atomic_write_editor_file(queued.destination, "written after cancel")
        release.set()
        qtbot.waitUntil(lambda: len(completed) == 2)
        qtbot.waitUntil(lambda: dispatcher._pool.activeThreadCount() == 0)
        assert completed[1].plan == first and completed[1].success
        assert queued.destination.read_text(encoding="utf-8") == "written after cancel"
        assert not dispatcher._operations
    finally:
        release.set()
        dispatcher.completed.disconnect(record_completion)


def test_other_window_tracks_renamed_root_and_detaches_trashed_root(explorer, qtbot, monkeypatch, tmp_path):
    owner = WorkspaceFileOperations()
    root = explorer.root_path()
    nested = root / "nested"
    nested.mkdir()
    other = FileExplorerWidget(explorer.parentWidget())
    qtbot.addWidget(other)
    other.set_root_path(nested)
    other.show()
    plan = owner.prepare(root, "rename", nested, name="renamed")
    with qtbot.waitSignal(explorer._dispatcher.completed, timeout=5000):
        explorer._dispatcher.submit(plan, owner=explorer)
    assert other.root_path() == plan.destination
    assert other._model.filePath(other._view.rootIndex()) == plan.destination.as_posix()
    monkeypatch.setattr(explorer._dispatcher, "_trash", lambda path: str(path.rename(tmp_path / "test-trash")))
    plan = owner.prepare(root, "trash", plan.destination)
    with qtbot.waitSignal(explorer._dispatcher.completed, timeout=5000):
        explorer._dispatcher.submit(plan, owner=explorer)
    assert other.root_path() is None and other._view.isHidden()
    assert not other._can_mutate() and other._operation_status.text()
    other.set_root_path(root)
    assert other._can_mutate() and not other._view.isHidden()
    assert not other._operation_status.text()
