from dataclasses import replace
from itertools import count
from types import SimpleNamespace

import pytest

from learning_data import CLASSIFICATION_TASK_REF
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.training_controller import ImageTrainingController
from learning_workspace.workflows.datasets import create_empty_dataset
from tests.test_learning_workspace_gui import _main_window, _missing_ml_runtime_snapshot
from tests.test_program_mode_projection import composed


def _result(panel):
    return SimpleNamespace(
        request_id=panel._pending_environment_probe[0],
        task_ref=panel.training_task_ref,
        architecture=panel.training_architecture,
        pretrained_weights_status="valid",
        torch_version="test-runtime",
    )


@pytest.fixture
def workspace(qtbot, tmp_path, monkeypatch):
    calls = []
    requests = count(1)

    def probe(controller, *, task_ref, architecture):
        calls.append((task_ref, architecture))
        controller.environment_probe_started.emit(f"probe-{next(requests)}", task_ref, architecture)
        return True

    # Exercise the real dispatch/Qt path, intercept only the process-owning boundary.
    monkeypatch.setattr(ImageTrainingController, "probe_environment", probe)
    main = _main_window()
    qtbot.addWidget(main)
    current = LearningWorkspaceCoordinator(main, workspace_root=tmp_path)
    current.activate(open_canvas_sample=False)
    db, *_ = create_empty_dataset(
        current, name="Probe projection", task_ref=CLASSIFICATION_TASK_REF,
        class_names=("Object",),
    )
    current._open_dataset(db, open_canvas_sample=False)
    _, owner, service, _ = composed(monkeypatch)
    owner.learning_workspace = current
    main.program_mode_transition_service = service
    snapshot = _missing_ml_runtime_snapshot()
    snapshot = replace(snapshot, components=(replace(
        snapshot.components[0], status="valid", local_status="valid",
        version="3.12.10", path="runtime-a",
    ),))
    calls.clear()
    current._on_runtime_dependency_snapshot(snapshot)
    current._on_environment_probe_ready(_result(current.training_panel))
    calls.clear()
    try:
        yield current, service, snapshot, calls
    finally:
        current.shutdown()


def test_mode_projection_preserves_probe_readiness_without_dispatch(workspace, tmp_path):
    current, service, _, calls = workspace
    panel = current.training_panel
    architecture = panel.training_architecture
    revision = current.current_store.revision
    for mode in ("general", "gui_automation", "industrial", "uav", "general"):
        assert service.transition(mode).ok
        assert panel.training_architecture == architecture
        assert panel._environment_probe_status == "ready"
        assert panel._environment_torch_version == "test-runtime"
        assert not calls
        assert current.current_store.revision == revision
    assert not list(tmp_path.rglob("runtime-probe-spec.json"))


def test_actual_model_change_requests_one_probe_and_invalidates_readiness(workspace):
    current, _, _, calls = workspace
    panel = current.training_panel
    previous = panel.training_architecture
    groups = panel.model_selector.group_combo
    groups.setCurrentIndex(next(index for index in range(groups.count()) if index != groups.currentIndex()))
    selected = panel.training_architecture
    assert selected != previous
    assert calls == [(CLASSIFICATION_TASK_REF, selected)]
    assert panel._environment_probe_status == "running"
    assert not panel._environment_torch_version
    current._on_environment_probe_ready(_result(panel))
    assert panel._environment_probe_status == "ready"
    # Same selection/repopulation is not a second architecture change.
    panel.model_selector.select_architecture(selected)
    assert len(calls) == 1


def test_runtime_snapshot_reuses_identity_and_rechecks_real_changes(workspace):
    current, _, snapshot, calls = workspace
    current._on_runtime_dependency_snapshot(snapshot)
    assert not calls
    updated = replace(snapshot, components=(replace(snapshot.components[0], path="runtime-b"),))
    current._on_runtime_dependency_snapshot(updated)
    assert len(calls) == 1
    assert current.training_panel._environment_probe_status == "running"
    current._on_environment_probe_ready(_result(current.training_panel))
    current._on_runtime_dependency_snapshot(updated)
    assert len(calls) == 1
    updated = replace(updated, components=(replace(updated.components[0], package_overrides={"sam-2": {"enabled": True}}),))
    current._on_runtime_dependency_snapshot(updated)
    assert len(calls) == 2


@pytest.mark.parametrize("outcome", ["ready", "failed"])
def test_previous_environment_completion_cannot_restore_stale_readiness(workspace, monkeypatch, outcome):
    current, _, snapshot, calls = workspace
    panel = current.training_panel
    panel._invalidate_environment_probe()
    current._request_training_environment_probe()
    assert len(calls) == 1
    stale_result = _result(panel)
    # The real controller has a single process lane: a new request while busy
    # is not admitted. Complete the old probe after the runtime identity changed.
    controller = current._training_controller
    original = controller.probe_environment
    monkeypatch.setattr(controller, "probe_environment", lambda **kwargs: False)
    updated = replace(snapshot, components=(replace(snapshot.components[0], path="replacement-runtime"),))
    current._on_runtime_dependency_snapshot(updated)
    monkeypatch.setattr(controller, "probe_environment", original)
    if outcome == "ready":
        current._on_environment_probe_ready(stale_result)
    else:
        current._on_environment_probe_failed(stale_result.request_id, panel.training_task_ref, panel.training_architecture, "old environment failure")
    assert len(calls) == 2
    assert panel._environment_probe_status == "running"
    assert not panel._environment_torch_version
    assert not panel._environment_probe_error


def test_model_round_trip_rejects_original_probe_even_with_same_architecture(workspace, monkeypatch):
    current, _, _, calls = workspace
    panel = current.training_panel
    original_architecture = panel.training_architecture
    panel._invalidate_environment_probe()
    current._request_training_environment_probe()
    old_result = _result(panel)
    controller = current._training_controller
    dispatch = controller.probe_environment
    monkeypatch.setattr(controller, "probe_environment", lambda **kwargs: False)
    groups = panel.model_selector.group_combo
    groups.setCurrentIndex(next(index for index in range(groups.count()) if index != groups.currentIndex()))
    assert panel.training_architecture != original_architecture
    panel.model_selector.select_architecture(original_architecture)
    assert panel._environment_probe_status == "unknown"
    monkeypatch.setattr(controller, "probe_environment", dispatch)
    current._on_environment_probe_ready(old_result)
    assert len(calls) == 2
    assert panel._environment_probe_status == "running"
    pending = panel._pending_environment_probe
    assert not panel.set_environment_probe_result(old_result)
    assert panel._pending_environment_probe == pending
    assert panel.set_environment_probe_result(_result(panel))
    assert panel._environment_probe_status == "ready"


def test_unsolicited_result_cannot_establish_readiness_or_clear_current_probe(workspace):
    current, _, _, _ = workspace
    panel = current.training_panel
    panel._invalidate_environment_probe()
    unsolicited = SimpleNamespace(request_id="unsolicited", task_ref=panel.training_task_ref, architecture=panel.training_architecture)
    assert not panel.set_environment_probe_result(unsolicited)
    assert panel._environment_probe_status == "unknown"
    panel.set_environment_probe_busy("current", panel.training_task_ref, panel.training_architecture)
    pending = panel._pending_environment_probe
    assert not panel.set_environment_probe_result(unsolicited)
    assert not panel.set_environment_probe_failure("unsolicited", panel.training_task_ref, panel.training_architecture, "old failure")
    assert not panel.set_environment_probe_failure("current", panel.training_task_ref, "wrong-architecture", "wrong subject")
    assert not panel.set_environment_probe_result(SimpleNamespace(
        request_id="", task_ref=panel.training_task_ref, architecture=panel.training_architecture,
    ))
    assert panel._pending_environment_probe == pending
    assert panel._environment_probe_status == "running"


def test_unavailable_or_failed_projection_cannot_dispatch_probe(workspace):
    current, service, _, calls = workspace
    assert service.transition("uav").ok
    current.training_panel._invalidate_environment_probe()
    current._request_training_environment_probe()
    assert not calls
    assert service.transition("general").ok
    service.projection_error = "projection_rollback_failed:injected"
    current._request_training_environment_probe()
    assert not calls


@pytest.mark.parametrize("mode", ["uav", "ground_robotics", ""])
def test_controller_rejects_probe_before_runtime_lookup_or_temp_creation(qtbot, tmp_path, monkeypatch, mode):
    controller = ImageTrainingController(workspace_root=tmp_path, program_mode_provider=lambda: mode)
    lookups = []
    monkeypatch.setattr(controller._runtime_dependency_service, "python_command_for_component", lambda name: lookups.append(name))
    try:
        with pytest.raises(ValueError):
            controller.probe_environment(task_ref=CLASSIFICATION_TASK_REF, architecture="mobilenet_v3_small")
        assert not lookups
        assert not (tmp_path / "runtime_probe").exists()
        assert controller._process_lane is None
    finally:
        controller.shutdown()


def test_lab_consumers_receive_the_failure_message_after_request_identity(qtbot, tmp_path):
    from functools import partial
    from application_test_lab.learning_workers import RuntimeProbeExecution
    from application_test_lab.learning_training_scenario import LearningTrainingEvaluationExecution
    from application_test_lab.applied_learning_demo.navigation import AppliedLearningNavigation

    controller = ImageTrainingController(workspace_root=tmp_path, program_mode_provider=lambda: "general")
    failures = []
    sink = SimpleNamespace(
        _finish_failed=lambda message, details: failures.append((message, details)),
        _fail=lambda message: failures.append((message, "")),
        failure="",
    )
    try:
        controller.environment_probe_failed.connect(partial(RuntimeProbeExecution._failed, sink))
        controller.environment_probe_failed.connect(partial(LearningTrainingEvaluationExecution._probe_failed, sink))
        controller.environment_probe_failed.connect(partial(AppliedLearningNavigation.probe_failed, sink))
        controller.environment_probe_failed.emit("request-identity", "task-ref", "model-architecture", "actual failure")
        assert failures == [("actual failure", ""), ("actual failure", "")]
        assert sink.failure == "actual failure"
    finally:
        controller.shutdown()
