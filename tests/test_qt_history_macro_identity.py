"""Native Qt macro wrappers must retain stable history identity during signals."""
import gc
from weakref import ref

from PySide6.QtGui import QUndoCommand, QUndoStack
from shiboken6 import getCppPointer

from screen_selector.selector.application.undo.history_adapters import QUndoStackHistoryAdapter
from screen_selector.selector.application.undo.history_contracts import HistoryKey, HistoryText
from screen_selector.selector.application.undo.project_command import (
    CommandMetadata, ProjectCommand, SubjectRef, TransitionDirection,
)
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService


def _adapter(stack):
    return QUndoStackHistoryAdapter(stack,
        key=HistoryKey(owner_kind="project", owner_instance_id="macro-test", project_generation=1),
        context_label=HistoryText.literal("Project"))


def _macro(stack, label):
    stack.beginMacro(label)
    stack.push(QUndoCommand("Elements"))
    stack.push(QUndoCommand("Features"))
    stack.endMacro()


def test_native_macro_is_stable_in_synchronous_observer_before_adapter_slot(qapp):
    stack = QUndoStack()
    snapshots, errors, holder = [], [], []
    def observe(*_args):
        if not holder:
            return
        adapter = holder[0]
        try:
            entries = adapter.entries()
            assert adapter.current_entry_id() == entries[stack.index()].entry_id
            snapshots.append(entries)
        except Exception as error:
            errors.append(error)
    # Deliberately register before the adapter: reading must establish the same
    # complete identity snapshot even before its own indexChanged handler runs.
    stack.indexChanged.connect(observe)
    stack.cleanChanged.connect(observe)
    adapter = _adapter(stack)
    holder.append(adapter)
    adapter.history_changed.connect(observe)
    _macro(stack, "Branch visibility")
    for _ in range(8):
        gc.collect()
        observe()
    assert not errors
    entry_id = adapter.entries()[1].entry_id
    assert {snapshot[1].entry_id for snapshot in snapshots if len(snapshot) == 2} == {entry_id}

    wrapper = stack.command(0)
    native_pointer, weak_wrapper = getCppPointer(wrapper)[0], ref(wrapper)
    del wrapper
    gc.collect()
    assert weak_wrapper() is not None
    assert getCppPointer(stack.command(0))[0] == native_pointer
    assert stack.command(0) is weak_wrapper()
    stack.setClean()
    stack.undo()
    stack.redo()
    assert not errors
    assert adapter.current_entry_id() == entry_id
    assert adapter.entries()[1].is_clean
    assert adapter.entries()[1].label == "Branch visibility"


def test_native_macro_identity_is_removed_with_redo_branch_and_limit(qapp):
    stack = QUndoStack()
    stack.setUndoLimit(2)
    adapter = _adapter(stack)
    _macro(stack, "first")
    first_id = adapter.current_entry_id()
    first_wrapper = ref(stack.command(0))
    _macro(stack, "second")
    second_id = adapter.current_entry_id()
    second_wrapper = ref(stack.command(1))
    stack.undo()
    _macro(stack, "replacement")
    replacement_id = adapter.current_entry_id()
    gc.collect()
    assert second_wrapper() is None
    assert [entry.entry_id for entry in adapter.entries()][1:] == [first_id, replacement_id]
    assert replacement_id != second_id

    _macro(stack, "trim first")
    gc.collect()
    assert first_wrapper() is None
    assert first_id not in {entry.entry_id for entry in adapter.entries()}
    assert adapter.entries()[1].entry_id == replacement_id
    assert len(adapter._commands) == len(adapter._command_entry_ids) == stack.count() == 2
    adapter.reset()
    assert len(adapter.entries()) == 1
    assert not adapter._commands
    assert not adapter._command_entry_ids


class _VisibilityCommand(ProjectCommand):
    def __init__(self, state, key):
        super().__init__(CommandMetadata(label=f"Hide {key}", project_generation=1,
            affected_subjects=(SubjectRef(key, "917"),), origin="user"))
        self.state, self.key = state, key

    def _prepare_transition(self, direction):
        return direction is TransitionDirection.UNDO

    def _apply_prepared_transition(self, direction, prepared_payload):
        self.state[self.key] = prepared_payload


def test_project_macro_push_observer_keeps_ids_metadata_and_undo_state(qapp):
    service = ProjectUndoService(project_generation=1)
    state = {"elements": True, "features": True}
    commands = [_VisibilityCommand(state, key) for key in state]
    metadata = tuple(command.metadata for command in commands)
    reads, errors = [], []
    def observe():
        try:
            entries = service.entries()
            assert service.current_entry_id() == entries[service.stack.index()].entry_id
            reads.append((service._inflight_operations, tuple(e.entry_id for e in entries)))
        except Exception as error:
            errors.append(error)
    service.state_changed.connect(observe)
    with service.transaction("Hide branch 917"):
        for command in commands:
            assert service.execute(command).ok
    assert not errors
    assert any(inflight for inflight, _entries in reads)
    assert state == {"elements": False, "features": False}
    entry_id = service.current_entry_id()
    service.mark_saved()
    for _ in range(4):
        gc.collect()
        assert service.undo().ok
        assert state == {"elements": True, "features": True}
        assert service.redo().ok
        assert state == {"elements": False, "features": False}
        assert service.current_entry_id() == entry_id
        assert service.is_clean
        assert tuple(service.stack.command(0).child(i).metadata for i in range(2)) == metadata
    assert not errors
    assert service.entries()[1].label == "Hide branch 917"
