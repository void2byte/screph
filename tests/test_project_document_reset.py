"""Prepared document/history acceptance preserves the exact old Qt owners."""
import threading

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from screen_selector.selector.application.undo.history_contracts import HistoryMoveStatus
from screen_selector.selector.application.undo.project_command import TransitionPreparationError
from screen_selector.selector.application.undo.project_undo_service import ProjectOperationStatus, ProjectUndoService
from screen_selector.selector.application.undo.undo_context_registry import UndoContextRegistry
from test_selector_project_undo_service import _SetValueCommand
from test_selector_undo_context_registry import _adapter


@pytest.fixture(autouse=True)
def application(qapp):
    return qapp


def history():
    service = ProjectUndoService(project_generation=1)
    model = {"value": 0}
    for before, after in ((0, 1), (1, 2)):
        assert service.execute(_SetValueCommand(model, before=before, after=after, label=str(after))).ok
    assert service.undo().ok
    service.mark_saved()
    return service, model


def state(service):
    return (service.stack, service.adapter, service.project_generation,
            service.stack.index(), service.stack.count(), service.stack.cleanIndex(),
            service.is_clean, tuple(entry.entry_id for entry in service.entries()),
            service._forced_dirty, service.is_quarantined)


def watch(service):
    events = []
    service.state_changed.connect(lambda: events.append("state"))
    service.clean_changed.connect(lambda *_: events.append("clean"))
    service.history_replaced.connect(lambda *_: events.append("replaced"))
    return events


@pytest.mark.parametrize("commit", [False, True])
def test_abort_preserves_exact_stack_redo_clean_and_adapter_without_signals(commit):
    service, model = history()
    before = state(service)
    events = watch(service)
    plan = service.prepare_document_reset(2, initially_clean=False)
    candidate = plan._after.stack
    assert state(service) == before and events == []
    if commit:
        plan.commit()
        plan.commit()
        assert service.project_generation == 2 and service.stack.count() == 0
        assert not service.can_undo and events == []
        assert before[1].move_next().status is HistoryMoveStatus.CONFLICT
        assert service.execute(_SetValueCommand(model, before=1, after=8, label="blocked", generation=2)).status is ProjectOperationStatus.REJECTED
    plan.rollback()
    plan.rollback()
    assert state(service) == before and events == [] and model == {"value": 1}
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(candidate) and isValid(before[0])
    assert service.redo().ok and model["value"] == 2


def test_publish_is_terminal_idempotent_and_stale_adapter_cannot_control_b():
    service, _ = history()
    old_adapter, old_stack = service.adapter, service.stack
    events = watch(service)
    plan = service.prepare_document_reset(2, initially_clean=True)
    plan.commit()
    assert events == []
    assert plan.publish() == ()
    assert plan.publish() == ()
    plan.commit()  # Accepted generation is not reset a second time.
    assert events.count("replaced") == 1 and events.count("state") == 1
    model_b = {"value": 0}
    assert service.execute(_SetValueCommand(model_b, before=0, after=3, label="B", generation=2)).ok
    assert isValid(old_stack)  # deleteLater has not run yet: this is the stale window.
    assert old_adapter.move_previous().status is HistoryMoveStatus.CONFLICT
    assert not old_adapter.can_move_previous() and old_adapter.entries() == ()
    with pytest.raises(TransitionPreparationError, match="no longer current"):
        old_adapter.reset()
    with pytest.raises(TransitionPreparationError, match="cannot be rolled back"):
        plan.rollback()
    assert model_b["value"] == 3 and service.project_generation == 2
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(old_stack)
    assert old_adapter.move_previous().status is HistoryMoveStatus.CONFLICT
    assert model_b["value"] == 3


@pytest.mark.parametrize("change", ["clean", "forced_dirty", "quarantine"])
def test_owner_state_drift_invalidates_prepared_plan_without_rebasing(change):
    service, _ = history()
    assert service.redo().ok  # Dirty at index 2, clean marker still index 1.
    plan = service.prepare_document_reset(2, initially_clean=True)
    if change == "clean":
        service.mark_saved()
    elif change == "forced_dirty":
        service.mark_external_dirty()
    else:
        service.quarantine_document("A diagnostic")
    current = state(service)
    with pytest.raises(TransitionPreparationError, match="changed"):
        plan.commit()
    plan.rollback()
    assert state(service) == current and service.project_generation == 1


def test_busy_and_foreign_thread_preparation_create_no_candidate():
    service, _ = history()
    with service.transaction("busy"):
        with pytest.raises(TransitionPreparationError, match="busy"):
            service.prepare_document_reset(2, initially_clean=True)
    children = tuple(service.children())
    failures = []

    def prepare():
        try:
            service.prepare_document_reset(2, initially_clean=True)
        except Exception as error:
            failures.append(error)

    worker = threading.Thread(target=prepare)
    worker.start()
    worker.join(3)
    assert not worker.is_alive() and len(failures) == 1
    assert isinstance(failures[0], TransitionPreparationError)
    assert tuple(service.children()) == children


def test_candidate_prepare_failure_disposes_partial_qt_owner_without_history_change(monkeypatch):
    service, _ = history()
    before, events = state(service), watch(service)
    children = tuple(service.children())

    def fail(*args):
        raise RuntimeError("candidate adapter construction failed")

    monkeypatch.setattr(service, "_configure_document_stack", fail)
    with pytest.raises(RuntimeError, match="candidate adapter"):
        service.prepare_document_reset(2, initially_clean=True)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert tuple(service.children()) == children
    assert state(service) == before and events == []


def test_post_accept_observer_failure_keeps_b_and_retains_failed_disposal_owner(monkeypatch):
    service, _ = history()
    old = service.stack
    plan = service.prepare_document_reset(2, initially_clean=True)
    plan.commit()

    def fail():
        raise RuntimeError("injected observer/disposal failure")

    monkeypatch.setattr(service, "_publish_state", fail)
    monkeypatch.setattr(old, "deleteLater", fail)
    errors = plan.publish()
    assert len(errors) == 2 and all(isinstance(error, RuntimeError) for error in errors)
    assert old in service._retired_document_stacks
    assert service.project_generation == 2 and service.is_clean and service.stack is not old
    assert plan.publish() is errors
    with pytest.raises(TransitionPreparationError):
        plan.rollback()


def test_registry_and_history_silent_acceptance_can_roll_back_exact_context_on_failure():
    service, model = history()
    registry = UndoContextRegistry(project_generation=1)
    shell, panel = QWidget(), QWidget()
    local = _adapter("panel", generation=1)
    registry.register(service.adapter, root_widget=shell, project_fallback=True)
    registry.register(local, root_widget=panel)
    registry.activate(local.key)
    before_history = state(service)
    before_map, before_keys = registry._registrations, registry.keys()
    events = watch(service)
    registry.registry_changed.connect(lambda: events.append("registry"))
    registry.active_context_changed.connect(lambda *_: events.append("focus"))
    registry.active_history_changed.connect(lambda: events.append("routed"))
    history_plan = service.prepare_document_reset(2, initially_clean=True)
    registry_plan = registry.prepare_project_generation_reset(2)
    history_plan.commit()
    registry_plan.commit()
    assert registry.active_adapter is None and not registry.activate(local.key)
    with pytest.raises(RuntimeError, match="awaiting publication"):
        registry.register(local, root_widget=panel)
    # Simulate a later DataManager/Canvas apply failure, before public acceptance.
    registry_plan.rollback()
    history_plan.rollback()
    assert registry._registrations is before_map and registry.keys() == before_keys
    assert registry.active_adapter is local and registry.project_adapter is service.adapter
    assert state(service) == before_history and model["value"] == 1 and events == []
    local.history_changed.emit()
    assert events == ["routed"]  # Original receiver connections were retained.


def test_registry_publish_then_history_publish_registers_only_b_generation():
    service, _ = history()
    registry = UndoContextRegistry(project_generation=1)
    shell = QWidget()
    old_adapter = service.adapter
    registry.register(old_adapter, root_widget=shell, project_fallback=True)
    service.history_replaced.connect(lambda adapter: registry.register(adapter, root_widget=shell, project_fallback=True))
    history_plan = service.prepare_document_reset(2, initially_clean=True)
    registry_plan = registry.prepare_project_generation_reset(2)
    history_plan.commit()
    registry_plan.commit()
    assert registry_plan.publish() == () and history_plan.publish() == ()
    assert registry.project_generation == 2 and registry.active_adapter is service.adapter
    assert registry.adapter(old_adapter.key) is None and not registry.activate(old_adapter.key)
    assert old_adapter.move_previous().status is HistoryMoveStatus.CONFLICT


def test_registry_focus_drift_and_same_generation_reset():
    registry = UndoContextRegistry(project_generation=1)
    a, b = _adapter("A", generation=1), _adapter("B", generation=1)
    registry.register(a)
    registry.register(b)
    registry.activate(a.key)
    plan = registry.prepare_project_generation_reset(2)
    registry.activate(b.key)
    with pytest.raises(RuntimeError, match="changed"):
        plan.commit()
    plan.rollback()
    before = registry._registrations
    notifications = []
    registry.active_history_changed.connect(lambda: notifications.append(True))
    noop = registry.prepare_project_generation_reset(1)
    noop.commit()
    b.history_changed.emit()
    assert notifications == []
    assert noop.publish() == ()
    assert registry._registrations is before and registry.active_adapter is b
    b.history_changed.emit()
    assert notifications == [True]
