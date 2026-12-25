from __future__ import annotations

from types import SimpleNamespace

import pytest

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.selector.application.undo.history_adapters import (
    CVHistoryAdapter,
    MethodFlowHistoryAdapter,
    QUndoStackHistoryAdapter,
    TimelineHistoryAdapter,
    SnapshotHistoryAdapter,
)
from screen_selector.selector.application.undo.process_history import (
    ActionCvCheckpointHistoryAdapter,
)
from screen_selector.selector.application.undo.history_contracts import (
    HistoryKey,
    HistoryMoveStatus,
    HistoryText,
)
from screen_selector.cv.history.manager import HistoryManager, HistoryState
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.cv.pipeline.method_graph_ui.history import MethodFlowHistory
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec
from screen_selector.cv.timeline.selection.controller import IntervalSelectionController
from screen_selector.selector.application.undo.snapshot_history import SnapshotHistoryStore
from screen_selector.selector.application.undo.undo_context_registry import (
    UndoContextRegistry,
)
from screen_selector.selector.main_window import MainWindow


_APP = QApplication.instance() or QApplication([])


class _ActionCvPanel(QObject):
    local_history_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._session_status = SimpleNamespace(
            items=(
                SimpleNamespace(
                    action_id="act-1",
                    label="Готово",
                    status="accepted",
                ),
                SimpleNamespace(
                    action_id="act-2",
                    label="Нужен review",
                    status="needs_review",
                ),
                SimpleNamespace(
                    action_id="act-running",
                    label="Выполняется",
                    status="cv_running",
                ),
            )
        )
        self.current = "act-1"

    def selected_action_id(self) -> str:
        return self.current

    def select_action(self, action_id: str) -> bool:
        if action_id not in {item.action_id for item in self._session_status.items}:
            return False
        self.current = action_id
        return True


class _AppendCommand(QUndoCommand):
    def __init__(self, target: list[str], value: str) -> None:
        super().__init__(f"Добавить {value}")
        self._target = target
        self._value = value

    def redo(self) -> None:
        self._target.append(self._value)

    def undo(self) -> None:
        assert self._target.pop() == self._value


def _adapter(stack: QUndoStack) -> QUndoStackHistoryAdapter:
    return QUndoStackHistoryAdapter(
        stack,
        key=HistoryKey(
            owner_kind="measurement",
            owner_instance_id="pane-a",
            project_generation=2,
            context_fingerprint="source:42",
        ),
        context_label=HistoryText.translated("HistoryContext", "Измерения · A"),
    )


def test_qt_stack_adapter_exposes_states_and_moves_to_stable_entry() -> None:
    target: list[str] = []
    stack = QUndoStack()
    adapter = _adapter(stack)

    stack.push(_AppendCommand(target, "a"))
    stack.push(_AppendCommand(target, "b"))
    entries = adapter.entries()

    assert target == ["a", "b"]
    assert [entry.index for entry in entries] == [0, 1, 2]
    assert entries[0].state_kind == "initial"
    assert entries[1].label == "Добавить a"
    assert adapter.current_entry_id() == entries[2].entry_id
    assert adapter.previous_label() == "Добавить b"

    result = adapter.move_to(entries[0].entry_id)
    assert result.status is HistoryMoveStatus.MOVED
    assert result.restored_entry_id == entries[0].entry_id
    assert target == []
    assert adapter.can_move_next()

    result = adapter.move_to(entries[1].entry_id)
    assert result.ok and result.changed
    assert target == ["a"]
    assert adapter.current_entry_id() == entries[1].entry_id


def test_qt_stack_adapter_invalidates_only_removed_redo_branch() -> None:
    target: list[str] = []
    stack = QUndoStack()
    adapter = _adapter(stack)
    stack.push(_AppendCommand(target, "a"))
    stack.push(_AppendCommand(target, "b"))
    removed_entry_id = adapter.entries()[2].entry_id

    assert adapter.move_previous().ok
    stack.push(_AppendCommand(target, "c"))

    assert target == ["a", "c"]
    assert removed_entry_id not in {entry.entry_id for entry in adapter.entries()}
    result = adapter.move_to(removed_entry_id)
    assert result.status is HistoryMoveStatus.NOT_FOUND
    assert target == ["a", "c"]


def test_qt_stack_adapter_reports_clean_entry_without_changing_it_on_navigation() -> None:
    target: list[str] = []
    stack = QUndoStack()
    adapter = _adapter(stack)
    stack.push(_AppendCommand(target, "a"))
    stack.setClean()
    clean_entry_id = adapter.current_entry_id()
    stack.push(_AppendCommand(target, "b"))

    assert next(entry for entry in adapter.entries() if entry.is_clean).entry_id == clean_entry_id
    adapter.move_previous()
    assert stack.isClean()
    adapter.move_next()
    assert not stack.isClean()


def _cv_state(context: SelectionContextToken, mode: str) -> HistoryState:
    return HistoryState(
        mode=mode,
        description=mode,
        selection_element_id=context.element_id,
        context_token=context.to_dict(),
    )


def test_cv_adapter_keeps_interleaved_roi_histories_independent() -> None:
    manager = HistoryManager()
    context_a = SelectionContextToken(
        project_ref="project",
        element_id="a",
        source_revision=1,
    )
    context_b = SelectionContextToken(
        project_ref="project",
        element_id="b",
        source_revision=1,
    )
    state_a1 = _cv_state(context_a, "A1")
    state_b1 = _cv_state(context_b, "B1")
    state_a2 = _cv_state(context_a, "A2")
    manager.push(state_a1)
    manager.push(state_b1)
    manager.push(state_a2)
    adapter = CVHistoryAdapter(
        manager,
        context=context_a,
        key=HistoryKey(
            owner_kind="cv",
            owner_instance_id="main-roi",
            project_generation=2,
            context_fingerprint=context_a.stable_key,
        ),
        context_label=HistoryText.translated("HistoryContext", "CV · a"),
    )

    assert [entry.entry_id for entry in adapter.entries()] == [
        state_a1.id,
        state_a2.id,
    ]
    assert adapter.current_entry_id() == state_a2.id
    assert adapter.previous_label() == "A1"
    assert adapter.move_previous().restored_entry_id == state_a1.id
    assert manager.get_current() is state_a1
    assert state_b1 in manager.get_history()
    assert adapter.move_next().restored_entry_id == state_a2.id


def test_cv_adapter_refuses_foreign_or_stale_context_state() -> None:
    manager = HistoryManager()
    context_a = SelectionContextToken(element_id="a")
    context_b = SelectionContextToken(element_id="b")
    state_a = _cv_state(context_a, "A")
    state_b = _cv_state(context_b, "B")
    manager.push(state_a)
    manager.push(state_b)
    manager.restore_latest_for_context(context_a)
    adapter = CVHistoryAdapter(
        manager,
        context=context_a,
        key=HistoryKey(
            owner_kind="cv",
            owner_instance_id="main-roi",
            project_generation=2,
            context_fingerprint=context_a.stable_key,
        ),
        context_label=HistoryText.translated("HistoryContext", "CV · a"),
    )

    assert adapter.move_to(state_b.id).status is HistoryMoveStatus.NOT_FOUND
    manager.set_active_context(context_b)
    assert adapter.move_previous().status is HistoryMoveStatus.STALE
    assert manager.get_current() is state_a


def test_active_cv_route_survives_adapter_replacement_for_new_roi() -> None:
    manager = HistoryManager()
    context_a = SelectionContextToken(element_id="a")
    context_b = SelectionContextToken(element_id="b")
    manager.set_active_context(context_a)
    panel = QWidget()
    panel._history_manager = manager
    panel.execution_context = SimpleNamespace(owner_id="main-roi")
    registry = UndoContextRegistry(project_generation=2)
    host = SimpleNamespace(
        cv_panel_widget=panel,
        undo_context_registry=registry,
        tr=lambda text: text,
    )
    host._register_main_cv_history = (
        lambda *_args: MainWindow._register_main_cv_history(host)
    )

    host._register_main_cv_history()
    first = host.main_cv_history_adapter
    assert registry.activate(first.key)

    manager.set_active_context(context_b)

    second = host.main_cv_history_adapter
    assert second is not first
    assert registry.active_key == second.key
    assert second.key.context_fingerprint == context_b.stable_key
    panel.close()


def test_method_flow_adapter_navigates_and_restores_arbitrary_snapshot() -> None:
    history = MethodFlowHistory()
    first = GraphSpec(metadata={"name": "first"})
    second = GraphSpec(metadata={"name": "second"})
    history.record(first, message="Первый граф")
    history.record(second, message="Второй граф")
    restored: list[tuple[str, str]] = []
    adapter = MethodFlowHistoryAdapter(
        history,
        restore_callback=lambda spec, status_message: restored.append(
            (spec.metadata["name"], status_message)
        ),
        key=HistoryKey(
            owner_kind="method-flow",
            owner_instance_id="main",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Граф обработки"),
    )
    entries = adapter.entries()

    assert [entry.label for entry in entries] == [
        "Начальное состояние графа",
        "Первый граф",
        "Второй граф",
    ]
    assert adapter.move_to(entries[1].entry_id).ok
    assert restored == [("first", "History")]
    assert adapter.current_entry_id() == entries[1].entry_id
    assert adapter.move_next().ok
    assert restored[-1] == ("second", "Redo")


def test_method_flow_adapter_can_delegate_atomic_entry_restore() -> None:
    history = MethodFlowHistory()
    history.record(GraphSpec(metadata={"name": "first"}), message="first")
    history.record(GraphSpec(metadata={"name": "second"}), message="second")
    observations = []

    def restore_entry(entry_id, *, status_message):
        old_id = history.current_entry_id()
        target = history.target(entry_id)
        observations.append(
            (old_id, target.entry_id, status_message)
        )
        history.activate(
            entry_id,
            expected_current_entry_id=old_id,
        )

    adapter = MethodFlowHistoryAdapter(
        history,
        restore_callback=lambda *_args, **_kwargs: None,
        restore_entry_callback=restore_entry,
        key=HistoryKey(
            owner_kind="method-flow",
            owner_instance_id="main",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Граф обработки"),
    )
    old_id = history.current_entry_id()
    target_id = history.previous_target().entry_id

    result = adapter.move_previous()

    assert result.ok
    assert observations == [(old_id, target_id, "Undo")]
    assert history.current_entry_id() == target_id


def test_method_flow_adapter_exposes_layout_only_history_impact() -> None:
    history = MethodFlowHistory()
    first = GraphSpec()
    history.reset(first)
    layout_edit = GraphSpec(
        spec_id=first.spec_id,
        revision=first.revision,
    )
    layout_edit.nodes = list(first.nodes)
    layout_edit.metadata = dict(first.metadata)
    layout_edit.metadata["comment_frames"] = [
        {
            "id": "frame-1",
            "title": "Layout",
            "position": [10.0, 20.0],
            "size": [100.0, 80.0],
        }
    ]
    assert history.record(layout_edit, message="layout")
    adapter = MethodFlowHistoryAdapter(
        history,
        restore_callback=lambda *_args, **_kwargs: None,
        key=HistoryKey(
            owner_kind="method-flow",
            owner_instance_id="main",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Граф обработки"),
    )

    assert adapter.entries()[-1].impact_summary == (
        "Граф обработки: только раскладка"
    )


def test_method_flow_adapter_rolls_back_cursor_and_host_after_restore_failure() -> None:
    history = MethodFlowHistory()
    history.record(GraphSpec(metadata={"name": "first"}), message="first")
    history.record(GraphSpec(metadata={"name": "second"}), message="second")
    visible = {"name": "second"}

    def restore(spec, status_message):
        del status_message
        visible["name"] = spec.metadata.get("name", "initial")
        if visible["name"] == "first":
            visible["name"] = "partial"
            raise RuntimeError("restore failed")

    adapter = MethodFlowHistoryAdapter(
        history,
        restore_callback=restore,
        key=HistoryKey(
            owner_kind="method-flow",
            owner_instance_id="main",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Граф обработки"),
    )
    old_id = adapter.current_entry_id()

    result = adapter.move_previous()

    assert result.status is HistoryMoveStatus.FAILED
    assert adapter.current_entry_id() == old_id
    assert visible == {"name": "second"}


def test_action_cv_checkpoint_adapter_navigates_completed_local_process_states() -> None:
    panel = _ActionCvPanel()
    adapter = ActionCvCheckpointHistoryAdapter(
        panel,
        key=HistoryKey(
            owner_kind="action-cv-checkpoints",
            owner_instance_id="session",
            project_generation=2,
            context_fingerprint="session",
        ),
        context_label=HistoryText.translated("HistoryContext", "Action CV"),
    )

    entries = adapter.entries()
    assert [entry.entry_id for entry in entries] == ["act-1", "act-2"]
    assert adapter.can_move_next()
    assert adapter.move_next().ok
    assert panel.current == "act-2"
    assert adapter.move_previous().ok
    assert panel.current == "act-1"
    assert adapter.move_to("missing").status is HistoryMoveStatus.NOT_FOUND


def test_method_flow_adapter_invalidates_redo_entry_after_new_edit() -> None:
    history = MethodFlowHistory()
    history.record(GraphSpec(metadata={"name": "first"}), message="first")
    history.record(GraphSpec(metadata={"name": "removed"}), message="removed")
    adapter = MethodFlowHistoryAdapter(
        history,
        restore_callback=lambda *_args, **_kwargs: None,
        key=HistoryKey(
            owner_kind="method-flow",
            owner_instance_id="main",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Граф обработки"),
    )
    removed_id = adapter.current_entry_id()
    adapter.move_previous()
    history.record(GraphSpec(metadata={"name": "replacement"}), message="replacement")
    adapter.notify_source_changed()

    assert removed_id not in {entry.entry_id for entry in adapter.entries()}
    assert adapter.move_to(removed_id).status is HistoryMoveStatus.NOT_FOUND


def test_timeline_commit_undo_restores_state_before_preview_gesture() -> None:
    controller = IntervalSelectionController()
    controller.begin_interval(2, additive=False)
    controller.preview_interval(2, 8, additive=False)
    committed = controller.commit_interval(2, 8, additive=False)

    assert len(committed.selections) == 1
    restored = controller.undo()
    assert restored.selections == ()
    assert restored.active is None
    assert all(not selection.is_draft for selection in restored.display_selections)


def test_timeline_adapter_moves_to_arbitrary_local_state_and_restores_host() -> None:
    controller = IntervalSelectionController()
    controller.begin_interval(1, additive=False)
    controller.commit_interval(1, 3, additive=False)
    controller.begin_interval(5, additive=True)
    controller.commit_interval(5, 7, additive=True)
    restored_counts: list[int] = []
    adapter = TimelineHistoryAdapter(
        controller,
        restore_callback=lambda snapshot: restored_counts.append(
            len(snapshot.selections)
        ),
        key=HistoryKey(
            owner_kind="timeline-selection",
            owner_instance_id="main",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Интервалы"),
    )
    entries = adapter.entries()

    assert len(entries) == 3
    assert adapter.move_to(entries[0].entry_id).ok
    assert restored_counts == [0]
    assert controller.snapshot().selections == ()
    assert adapter.move_next().ok
    assert restored_counts[-1] == 1
    assert adapter.current_entry_id() == entries[1].entry_id


def test_timeline_adapter_rolls_back_cursor_and_host_after_restore_failure() -> None:
    controller = IntervalSelectionController()
    controller.begin_interval(1, additive=False)
    controller.commit_interval(1, 3, additive=False)
    controller.begin_interval(5, additive=True)
    controller.commit_interval(5, 7, additive=True)
    visible = {"count": 2}

    def restore(snapshot) -> None:
        visible["count"] = len(snapshot.selections)
        if visible["count"] == 1:
            visible["count"] = -1
            raise RuntimeError("restore failed")

    adapter = TimelineHistoryAdapter(
        controller,
        restore_callback=restore,
        key=HistoryKey(
            owner_kind="timeline-selection",
            owner_instance_id="main",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Интервалы"),
    )
    old_id = adapter.current_entry_id()

    result = adapter.move_previous()

    assert result.status is HistoryMoveStatus.FAILED
    assert adapter.current_entry_id() == old_id
    assert len(controller.snapshot().selections) == 2
    assert visible == {"count": 2}


def test_snapshot_adapter_branches_and_rolls_back_failed_restore() -> None:
    store = SnapshotHistoryStore({"mode": "initial"})
    store.record(
        {"mode": "first"},
        label=HistoryText.translated("HistoryContext", "Первый режим"),
    )
    store.record(
        {"mode": "second"},
        label=HistoryText.translated("HistoryContext", "Второй режим"),
    )
    visible = {"mode": "second"}

    def restore(payload) -> None:
        if payload["mode"] == "initial":
            visible["mode"] = "partial"
            raise RuntimeError("cannot restore initial")
        visible.clear()
        visible.update(payload)

    adapter = SnapshotHistoryAdapter(
        store,
        restore_callback=restore,
        key=HistoryKey(
            owner_kind="presentation-processing",
            owner_instance_id="view-b",
            project_generation=2,
        ),
        context_label=HistoryText.translated("HistoryContext", "Представление B"),
    )
    entries = adapter.entries()

    assert adapter.move_to(entries[1].entry_id).ok
    assert visible == {"mode": "first"}
    failed = adapter.move_to(entries[0].entry_id)
    assert failed.status is HistoryMoveStatus.FAILED
    assert adapter.current_entry_id() == entries[1].entry_id
    assert visible == {"mode": "first"}

    store.record(
        {"mode": "replacement"},
        label=HistoryText.translated("HistoryContext", "Замена"),
    )
    assert entries[2].entry_id not in {
        entry.entry_id for entry in adapter.entries()
    }


def test_snapshot_adapter_dispose_is_idempotent_across_deferred_deletion(qapp):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid

    store = SnapshotHistoryStore({"mode": "initial"})
    adapter = SnapshotHistoryAdapter(
        store, restore_callback=lambda _: None,
        key=HistoryKey(owner_kind="presentation-processing", owner_instance_id="view", project_generation=2),
        context_label=HistoryText.literal("View"),
    )
    notifications = []
    adapter.history_changed.connect(lambda: notifications.append(True))
    store.record({"mode": "edit"}, label=HistoryText.literal("Edit"))
    assert notifications == [True]

    adapter.dispose()
    adapter.dispose()
    assert adapter._restore_callback is None
    store.record({"mode": "later"}, label=HistoryText.literal("Later"))
    assert notifications == [True]  # The live store no longer forwards to the adapter.
    QCoreApplication.sendPostedEvents(adapter, QEvent.Type.DeferredDelete)
    assert not isValid(adapter)
    adapter.dispose()
    assert isValid(store)


def test_snapshot_adapter_dispose_after_native_parent_destruction(qapp):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid

    owner = QObject()
    store = SnapshotHistoryStore({"mode": "initial"}, parent=owner)
    adapter = SnapshotHistoryAdapter(
        store, restore_callback=lambda _: None,
        key=HistoryKey(owner_kind="presentation-processing", owner_instance_id="view", project_generation=2),
        context_label=HistoryText.literal("View"), parent=owner,
    )
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(owner, QEvent.Type.DeferredDelete)
    assert not isValid(owner) and not isValid(store) and not isValid(adapter)
    adapter.dispose()
    adapter.dispose()
    assert adapter._restore_callback is None


def test_presentation_history_drops_deleted_panel_and_routes_next_generation(qapp, caplog):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid

    registry = UndoContextRegistry(project_generation=2)
    host = SimpleNamespace(undo_context_registry=registry)
    host._register_presentation_history_unchecked = lambda panel, **kwargs: (
        MainWindow._register_presentation_history_unchecked(host, panel, **kwargs))
    panel = QWidget()
    panel.state = {"mode": "initial"}
    panel.presentation_local_state_snapshot = lambda: dict(panel.state)
    panel.restore_presentation_local_state = lambda payload: setattr(panel, "state", dict(payload))
    assert MainWindow._register_presentation_history(host, panel, presentation_id="processed-old")
    previous = panel._unified_history_adapter
    store = panel._presentation_snapshot_history
    assert registry.activate(previous.key)

    panel.deleteLater()
    QCoreApplication.sendPostedEvents(panel, QEvent.Type.DeferredDelete)
    assert not isValid(panel) and not isValid(previous) and not isValid(store)
    assert panel not in host._routed_presentation_panels
    assert not registry.keys()
    # A caller may retain a wrapper obtained before DeferredDelete was handled.
    host._routed_presentation_panels.add(panel)
    assert not MainWindow._register_presentation_history(
        host, panel, presentation_id="processed-old", reset_history=True)
    assert panel not in host._routed_presentation_panels

    registry.reset_for_project_generation(3)
    replacement = QWidget()
    replacement.state = {"mode": "initial"}
    replacement.presentation_local_state_snapshot = lambda: dict(replacement.state)
    replacement.restore_presentation_local_state = lambda payload: setattr(replacement, "state", dict(payload))
    assert MainWindow._register_presentation_history(host, replacement, presentation_id="processed-new")
    adapter = replacement._unified_history_adapter
    assert adapter.key.project_generation == 3
    assert registry.activate(adapter.key)
    replacement.state = {"mode": "changed"}
    replacement._presentation_snapshot_history.record(replacement.state, label=HistoryText.literal("Edit"))
    assert registry.active_adapter.move_previous().ok
    assert replacement.state == {"mode": "initial"}
    assert not any("Presentation history unavailable" in record.message for record in caplog.records)
    replacement.deleteLater()
    QCoreApplication.sendPostedEvents(replacement, QEvent.Type.DeferredDelete)
    assert not registry.keys() and not host._routed_presentation_panels


@pytest.mark.parametrize("rollback_fails", [False, True])
def test_method_flow_host_propagates_rollback_failure_to_history_adapter(rollback_fails):
    from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.navigation_tools import MethodFlowNavigationMethods
    from screen_selector.cv.pipeline.method_graph_ui.history import MethodFlowHistoryRestoreError
    history = MethodFlowHistory()
    history.record(GraphSpec(metadata={"name": "first"}), message="first")
    history.record(GraphSpec(metadata={"name": "second"}), message="second")
    attempts = []
    def apply(spec, *, status_message, publish):
        attempts.append(status_message)
        if status_message == "Undo" or rollback_fails:
            raise RuntimeError(f"apply {status_message}")
        return spec
    host = SimpleNamespace(
        _history=history, get_graph_spec=history.current,
        _apply_history_snapshot=apply,
    )
    adapter = MethodFlowHistoryAdapter(
        history, restore_callback=None,
        restore_entry_callback=lambda entry_id, **kwargs: MethodFlowNavigationMethods._restore_history_entry(host, entry_id, **kwargs),
        key=HistoryKey(owner_kind="method-flow", owner_instance_id="host", project_generation=1),
        context_label=HistoryText.literal("Graph"),
    )
    old_id = adapter.current_entry_id()
    result = adapter.move_previous()
    assert result.status is HistoryMoveStatus.FAILED
    assert attempts == ["Undo", "History rollback"]
    assert history.current_entry_id() == old_id
    assert result.restored_entry_id == (None if rollback_fails else old_id)
    assert adapter.can_move_previous() is (not rollback_fails)
    if rollback_fails:
        with pytest.raises(MethodFlowHistoryRestoreError, match="rollback failed"):
            MethodFlowNavigationMethods._restore_history_entry(host, old_id, status_message="Retry")
        assert len(attempts) == 2


@pytest.mark.parametrize("kind", ["snapshot", "timeline", "method_flow"])
def test_failed_local_history_rollback_blocks_navigation_until_context_replacement(kind):
    attempts = []
    def restore(*args, **kwargs):
        attempts.append((args, kwargs))
        raise RuntimeError(f"restore failure {len(attempts)}")
    common = dict(
        restore_callback=restore,
        key=HistoryKey(owner_kind=kind, owner_instance_id="broken", project_generation=1),
        context_label=HistoryText.literal("Panel"),
    )
    if kind == "snapshot":
        source = SnapshotHistoryStore({"value": 0})
        source.record({"value": 1}, label=HistoryText.literal("Edit"))
        adapter = SnapshotHistoryAdapter(source, **common)
    elif kind == "timeline":
        source = IntervalSelectionController()
        source.begin_interval(1, additive=False)
        source.commit_interval(1, 3, additive=False)
        adapter = TimelineHistoryAdapter(source, **common)
    else:
        source = MethodFlowHistory()
        source.record(GraphSpec(metadata={"name": "first"}), message="first")
        source.record(GraphSpec(metadata={"name": "second"}), message="second")
        adapter = MethodFlowHistoryAdapter(source, **common)
    current = adapter.current_entry_id()
    notifications = []
    adapter.history_changed.connect(lambda: notifications.append(True))
    result = adapter.move_previous()
    assert result.status is HistoryMoveStatus.FAILED
    assert result.restored_entry_id is None
    assert "restore failure 1" in result.message and "restore failure 2" in result.message
    assert adapter.current_entry_id() is None
    assert not adapter.can_move_previous() and not adapter.can_move_next()
    assert not adapter.move_to(current).ok
    assert len(attempts) == 2
    assert notifications
    with pytest.raises(RuntimeError, match="restore failure"):
        adapter.reset()


def test_snapshot_store_accepts_array_like_ambiguous_equality() -> None:
    class _AmbiguousTruth:
        def __bool__(self):
            raise ValueError("ambiguous truth value")

    class _ArrayLike:
        def __init__(self, value: int) -> None:
            self.value = value

        def __eq__(self, _other):
            return _AmbiguousTruth()

        def __repr__(self) -> str:
            return f"ArrayLike({self.value})"

    store = SnapshotHistoryStore({"thresholds": _ArrayLike(1)})

    assert store.record(
        {"thresholds": _ArrayLike(1)},
        label=HistoryText.translated("HistoryContext", "Без изменений"),
    )
    assert store.record(
        {"thresholds": _ArrayLike(2)},
        label=HistoryText.translated("HistoryContext", "Изменить параметры"),
    )
    assert len(store.entries()) == 3


def test_snapshot_history_compares_full_arrays_and_exposes_only_entry_metadata():
    import numpy as np
    before = {"matrix": np.zeros(2048)}
    after = {"matrix": before["matrix"].copy()}
    after["matrix"][1024] = 1
    assert repr(before) == repr(after)
    store = SnapshotHistoryStore(before)
    label = HistoryText.literal("Matrix")
    assert not store.record(before, label=label)
    assert store.record(after, label=label)
    before["matrix"][:] = 3
    payload = store.undo()
    assert not payload["matrix"].any()
    payload["matrix"][:] = 4
    assert not store.current_payload()["matrix"].any()
    assert all(not hasattr(entry, "payload") for entry in store.entries())
    assert store.redo()["matrix"][1024] == 1
