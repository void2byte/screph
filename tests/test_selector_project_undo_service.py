from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from contextlib import nullcontext

import pytest
from PySide6.QtCore import QObject
from shiboken6 import delete, isValid

from screen_selector.selector.application.undo.project_command import (
    CommandMetadata,
    ProjectCommand,
    TransitionDirection,
    TransitionPreparationError,
)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectOperationStatus,
    ProjectUndoService,
)
from screen_selector.selector.application.undo.artifact_project_commands import (
    record_applied_file_replace,
    record_applied_file_set,
)
from screen_selector.selector.application.undo.snapshot_project_commands import SnapshotProjectMutationGateway


@dataclass
class _Behavior:
    reject_direction: TransitionDirection | None = None
    fail_direction: TransitionDirection | None = None


class _SetValueCommand(ProjectCommand):
    def __init__(
        self,
        model: dict[str, int],
        *,
        before: int,
        after: int,
        label: str,
        generation: int = 1,
        behavior: _Behavior | None = None,
        prepare_log: list[tuple[str, TransitionDirection]] | None = None,
        apply_log: list[tuple[str, TransitionDirection]] | None = None,
    ) -> None:
        super().__init__(CommandMetadata(label=label, project_generation=generation))
        self._model = model
        self._before = before
        self._after = after
        self._behavior = behavior or _Behavior()
        self._prepare_log = prepare_log
        self._apply_log = apply_log

    def _prepare_transition(self, direction: TransitionDirection):
        if self._prepare_log is not None:
            self._prepare_log.append((self.text(), direction))
        if self._behavior.reject_direction is direction:
            raise TransitionPreparationError(f"reject {self.text()}")
        return self._after if direction is TransitionDirection.REDO else self._before

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        if self._apply_log is not None:
            self._apply_log.append((self.text(), direction))
        self._model["value"] = prepared_payload
        if self._behavior.fail_direction is direction:
            raise RuntimeError(f"apply failed {self.text()}")

    def _rollback_failed_transition(self, direction, error) -> None:
        del error
        self._model["value"] = (
            self._before
            if direction is TransitionDirection.REDO
            else self._after
        )


class _DirtyNotifyingCommand(_SetValueCommand):
    def __init__(self, service: ProjectUndoService, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._service = service

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        super()._apply_prepared_transition(direction, prepared_payload)
        self._service.mark_external_dirty()


def test_document_stack_destruction_disconnects_deleted_qobject_receiver(qapp):
    owner = QObject()
    service = ProjectUndoService(project_generation=1, parent=owner)
    model = {"value": 0}
    assert service.execute(_SetValueCommand(model, before=0, after=1, label="Edit")).ok
    observed = []
    service.state_changed.connect(lambda: observed.append(True))
    stack = service.stack
    # QObject deletes the service before its child stack. The stack destructor
    # emits index/clean changes; Qt must detach the receiver automatically.
    delete(owner)
    assert not isValid(service) and not isValid(stack)
    assert not observed


def test_snapshot_undo_failure_restores_the_state_before_attempt():
    service = ProjectUndoService(project_generation=1)
    visible = {"value": 2}
    failed = False
    def restore(payload):
        nonlocal failed
        visible.update(payload)
        if payload["value"] == 1 and not failed:
            failed = True
            raise RuntimeError("restore failed")
    gateway = SnapshotProjectMutationGateway(service, restore_callback=restore)
    assert gateway.record_applied({"value": 1}, {"value": 2}, label="Snapshot")
    result = service.undo()
    assert result.status is ProjectOperationStatus.FAILED
    assert service.is_quarantined
    assert visible == {"value": 2}


def test_file_set_history_owns_callback_state_snapshots():
    service = ProjectUndoService(project_generation=1)
    before, after = {"values": [1]}, {"values": [2]}
    visible = deepcopy(after)
    def restore(payload):
        visible.clear()
        visible.update(deepcopy(payload))
        payload["values"].append(99)
    result = record_applied_file_set(
        service, {}, {}, label="Files", restore_state=restore,
        before_state=before, after_state=after,
    )
    assert result.ok
    before["values"].append(88)
    after["values"].append(77)
    assert service.undo().ok and visible == {"values": [1]}
    assert service.redo().ok and visible == {"values": [2]}
    assert service.undo().ok and visible == {"values": [1]}


def test_project_service_executes_and_navigates_only_prepared_commands() -> None:
    model = {"value": 0}
    prepare_log: list[tuple[str, TransitionDirection]] = []
    apply_log: list[tuple[str, TransitionDirection]] = []
    service = ProjectUndoService(project_generation=1)
    first = _SetValueCommand(
        model,
        before=0,
        after=1,
        label="Первое",
        prepare_log=prepare_log,
        apply_log=apply_log,
    )
    second = _SetValueCommand(
        model,
        before=1,
        after=2,
        label="Второе",
        prepare_log=prepare_log,
        apply_log=apply_log,
    )

    assert service.execute(first).status is ProjectOperationStatus.EXECUTED
    assert service.execute(second).status is ProjectOperationStatus.EXECUTED
    assert model["value"] == 2
    assert service.undo_text == "Второе"

    result = service.move_to(0)
    assert result.status is ProjectOperationStatus.MOVED
    assert model["value"] == 0
    assert prepare_log[-2:] == [
        ("Второе", TransitionDirection.UNDO),
        ("Первое", TransitionDirection.UNDO),
    ]
    assert apply_log[-2:] == [
        ("Второе", TransitionDirection.UNDO),
        ("Первое", TransitionDirection.UNDO),
    ]


def test_move_to_preflights_whole_path_before_first_mutation() -> None:
    model = {"value": 0}
    apply_log: list[tuple[str, TransitionDirection]] = []
    service = ProjectUndoService(project_generation=1)
    first = _SetValueCommand(
        model,
        before=0,
        after=1,
        label="Первое",
        behavior=_Behavior(reject_direction=TransitionDirection.UNDO),
        apply_log=apply_log,
    )
    second = _SetValueCommand(
        model,
        before=1,
        after=2,
        label="Второе",
        apply_log=apply_log,
    )
    service.execute(first)
    service.execute(second)
    applied_before_move = list(apply_log)

    result = service.move_to(0)

    assert result.status is ProjectOperationStatus.REJECTED
    assert service.stack.index() == 2
    assert model["value"] == 2
    assert apply_log == applied_before_move
    # The token prepared for the later command was discarded, so a regular
    # one-step undo can prepare and consume it normally.
    assert service.undo().status is ProjectOperationStatus.MOVED
    assert model["value"] == 1


@pytest.mark.parametrize("macro", [False, True])
def test_history_path_tracks_successive_replacements_of_the_same_file(tmp_path, macro):
    service = ProjectUndoService(project_generation=1)
    path = tmp_path / "artifact.json"
    path.write_bytes(b"A")
    with service.transaction("Replace twice") if macro else nullcontext():
        path.write_bytes(b"BB")
        assert record_applied_file_replace(
            service, path, before=b"A", after=b"BB", label="First",
        ).ok
        path.write_bytes(b"CCC")
        assert record_applied_file_set(
            service, {path: b"BB"}, {path: b"CCC"}, label="Second",
        ).ok
    end = service.stack.index()
    assert service.move_to(0).ok
    assert path.read_bytes() == b"A"
    assert service.move_to(end).ok
    assert path.read_bytes() == b"CCC"


def test_history_path_conflict_leaves_all_files_untouched(tmp_path):
    service = ProjectUndoService(project_generation=1)
    other, path = tmp_path / "other", tmp_path / "artifact"
    other.write_bytes(b"after")
    assert record_applied_file_replace(
        service, other, before=b"before", after=b"after", label="Other",
    ).ok
    for before, after in [(b"A", b"B"), (b"B", b"C")]:
        path.write_bytes(after)
        assert record_applied_file_replace(
            service, path, before=before, after=after, label="Replace",
        ).ok
    other.write_bytes(b"outside")
    assert service.move_to(0).status is ProjectOperationStatus.REJECTED
    assert service.stack.index() == 3
    assert other.read_bytes() == b"outside"
    assert path.read_bytes() == b"C"
    assert service.undo().ok
    assert path.read_bytes() == b"B"


@pytest.mark.parametrize("macro", [False, True])
def test_failed_callback_stops_later_mutations_in_history_path(macro):
    service = ProjectUndoService(project_generation=1)
    model = {"value": 0}
    applied = []
    with service.transaction("Both") if macro else nullcontext():
        assert service.execute(_SetValueCommand(
            model, before=0, after=1, label="First", apply_log=applied,
        )).ok
        assert service.execute(_SetValueCommand(
            model, before=1, after=2, label="Second", apply_log=applied,
            behavior=_Behavior(fail_direction=TransitionDirection.UNDO),
        )).ok
    applied.clear()
    result = service.move_to(0)
    assert result.status is ProjectOperationStatus.FAILED
    assert service.is_quarantined
    assert model == {"value": 2}
    assert applied == [("Second", TransitionDirection.UNDO)]
    assert "apply failed Second" in result.message


def test_unexpected_apply_failure_rolls_back_and_quarantines_history() -> None:
    model = {"value": 0}
    service = ProjectUndoService(project_generation=1)
    command = _SetValueCommand(
        model,
        before=0,
        after=1,
        label="Сбой",
        behavior=_Behavior(fail_direction=TransitionDirection.REDO),
    )

    result = service.execute(command)

    assert result.status is ProjectOperationStatus.FAILED
    assert model["value"] == 0
    assert service.is_quarantined
    assert not service.is_clean
    assert service.undo().status is ProjectOperationStatus.QUARANTINED


def test_clean_index_and_generation_reset_replace_history_identity() -> None:
    model = {"value": 0}
    service = ProjectUndoService(project_generation=1)
    service.execute(
        _SetValueCommand(model, before=0, after=1, label="Изменить")
    )
    assert not service.is_clean
    service.mark_saved()
    assert service.is_clean
    clean_id = service.current_entry_id()
    service.undo()
    assert not service.is_clean
    service.redo()
    assert service.is_clean
    assert service.current_entry_id() == clean_id

    old_adapter = service.adapter
    service.reset_for_document(2, initially_clean=False)
    assert service.adapter is not old_adapter
    assert service.adapter.key.project_generation == 2
    assert service.stack.count() == 0
    assert not service.is_clean


def test_external_dirty_bridge_can_be_suppressed_during_command_refresh() -> None:
    service = ProjectUndoService(project_generation=1)
    assert service.is_clean

    with service.suppress_external_dirty():
        service.mark_external_dirty()

    assert service.is_clean
    service.mark_external_dirty()
    assert not service.is_clean


def test_tracked_command_does_not_erase_older_external_dirty_state() -> None:
    model = {"value": 0}
    service = ProjectUndoService(project_generation=1)
    service.mark_external_dirty()

    result = service.execute(
        _SetValueCommand(model, before=0, after=1, label="Изменить")
    )

    assert result.ok
    assert service.undo().ok
    assert model["value"] == 0
    assert not service.is_clean


def test_command_owned_dirty_notifications_do_not_survive_undo() -> None:
    model = {"value": 0}
    service = ProjectUndoService(project_generation=1)
    command = _DirtyNotifyingCommand(
        service,
        model,
        before=0,
        after=1,
        label="Изменить",
    )

    assert service.execute(command).ok
    assert not service.is_clean
    assert service.undo().ok
    assert model["value"] == 0
    assert service.is_clean


def test_foreign_generation_command_is_rejected_without_mutation() -> None:
    model = {"value": 0}
    service = ProjectUndoService(project_generation=2)
    command = _SetValueCommand(
        model,
        before=0,
        after=1,
        label="Старое действие",
        generation=1,
    )

    result = service.execute(command)

    assert result.status is ProjectOperationStatus.REJECTED
    assert model["value"] == 0
    assert service.stack.count() == 0


def test_project_service_transaction_groups_commands_and_rolls_back_body_errors() -> None:
    model = {"value": 0}
    service = ProjectUndoService(project_generation=1)
    with service.transaction("Изменить пакет"):
        assert service.execute(
            _SetValueCommand(model, before=0, after=1, label="Шаг 1")
        ).ok
        assert service.execute(
            _SetValueCommand(model, before=1, after=2, label="Шаг 2")
        ).ok
    assert model["value"] == 2
    assert service.stack.count() == 1
    assert service.undo().ok
    assert model["value"] == 0

    try:
        with service.transaction("Откатить пакет"):
            assert service.execute(
                _SetValueCommand(model, before=0, after=3, label="Шаг A")
            ).ok
            raise RuntimeError("abort")
    except RuntimeError as error:
        assert str(error) == "abort"
    assert model["value"] == 0
    assert not service.can_redo
    assert service.stack.count() == 0


def test_aborted_transaction_with_rejected_rollback_quarantines_history():
    service = ProjectUndoService(project_generation=1)
    model = {"value": 0}
    with pytest.raises(RuntimeError, match="abort"):
        with service.transaction("Abort"):
            assert service.execute(_SetValueCommand(
                model, before=0, after=1, label="Blocked undo",
                behavior=_Behavior(reject_direction=TransitionDirection.UNDO),
            )).ok
            raise RuntimeError("abort")
    assert service.is_quarantined
    assert not service.can_undo and not service.can_redo
    assert model == {"value": 1}


def test_artifact_file_replace_is_reversible_and_rejects_external_edits(tmp_path) -> None:
    artifact = tmp_path / "result.bin"
    artifact.write_bytes(b"before")
    service = ProjectUndoService(project_generation=1)

    artifact.write_bytes(b"after")
    result = record_applied_file_replace(
        service,
        artifact,
        before=b"before",
        after=b"after",
        label="Изменить артефакт",
    )

    assert result is not None and result.ok
    assert service.undo().ok
    assert artifact.read_bytes() == b"before"
    assert service.redo().ok
    assert artifact.read_bytes() == b"after"

    artifact.write_bytes(b"external")
    rejected = service.undo()
    assert rejected.status is ProjectOperationStatus.REJECTED
    assert artifact.read_bytes() == b"external"
    assert service.stack.index() == 1


def test_artifact_file_set_restores_related_files_and_runtime_state(tmp_path) -> None:
    registry = tmp_path / "project.json"
    module = tmp_path / "modules" / "demo" / "module.json"
    task = tmp_path / "modules" / "demo" / "agent_task.md"
    registry.write_bytes(b"before-registry")
    module.parent.mkdir(parents=True)
    module.write_bytes(b"before-module")
    before = {registry: b"before-registry", module: b"before-module", task: None}

    registry.write_bytes(b"after-registry")
    module.write_bytes(b"after-module")
    task.write_bytes(b"after-task")
    state = {"value": "after"}
    service = ProjectUndoService(project_generation=1)
    result = record_applied_file_set(
        service,
        before,
        {
            registry: b"after-registry",
            module: b"after-module",
            task: b"after-task",
        },
        label="Обновить tree-модуль",
        restore_state=lambda payload: state.update(payload),
        before_state={"value": "before"},
        after_state={"value": "after"},
    )

    assert result is not None and result.ok
    assert service.undo().ok
    assert registry.read_bytes() == b"before-registry"
    assert module.read_bytes() == b"before-module"
    assert not task.exists()
    assert state["value"] == "before"
    assert service.redo().ok
    assert task.read_bytes() == b"after-task"
    assert state["value"] == "after"


def test_artifact_file_set_can_record_runtime_state_without_file_changes() -> None:
    state = {"value": "after"}
    service = ProjectUndoService(project_generation=1)

    result = record_applied_file_set(
        service,
        {},
        {},
        label="Обновить контекст изображения",
        restore_state=lambda payload: state.update(payload),
        before_state={"value": "before"},
        after_state={"value": "after"},
    )

    assert result is not None and result.ok
    assert service.undo().ok
    assert state["value"] == "before"
    assert service.redo().ok
    assert state["value"] == "after"
