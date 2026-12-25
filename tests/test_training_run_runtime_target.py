from __future__ import annotations

import pytest

import time
from pathlib import Path

from project_core import ArtifactStore
from runtime.workbench import (
    RuntimeCatalogContext,
    RunInspectionController,
)
from runtime.workbench.composition import build_run_inspection_controller
from training_experiments.run_control import FinalizationKind, WindowsProcessBirth, ProcessIdentity, RunControlStore
from training_execution_fixtures import admit_execution, completion_permit, record_cleanup
from runtime.ml.training_observer_target import (
    TRAINING_ARTIFACTS_CHANNEL,
    TRAINING_LOGS_CHANNEL,
    TRAINING_METRICS_CHANNEL,
    TRAINING_OBSERVER_TARGET_ID,
    TRAINING_PROGRESS_CHANNEL,
    TRAINING_RESULT_CHANNEL,
    TRAINING_SPEC_CHANNEL,
    TRAINING_SUMMARY_CHANNEL,
    TrainingRunObserverRuntimeTargetProvider,
    build_training_run_observer_ref,
)


def _running_training_run(
    tmp_path: Path,
) -> tuple[RunControlStore, str, ArtifactStore]:
    artifact_root = tmp_path / "artifacts"
    artifacts = ArtifactStore(artifact_root.resolve())
    experiment = artifacts.write_json(
        "experiments/runs/runtime-observer/experiment-spec.json",
        {
            "experiment_id": "experiment:runtime-observer",
            "run_id": "run:runtime-observer",
            "task_ref": "classification.single_label.v1",
            "recipe": {"epochs": 4},
        },
        producer="tests.training-observer",
    )
    work_dir = tmp_path / "run_work" / "runtime-observer"
    work_dir.mkdir(parents=True)
    store = RunControlStore.create(
        work_dir / "control.sqlite3",
        run_id="run:runtime-observer",
        experiment_id="experiment:runtime-observer",
        spec_ref=experiment.artifact_ref,
        spec_digest=experiment.content_sha256,
        attempt_id="attempt:runtime-observer",
    )
    lease_nonce = "lease:runtime-observer"
    store.activate_supervisor(
        ProcessIdentity(
            birth=WindowsProcessBirth(pid=4321, process_create_time=1787479200.125),
            launch_nonce="launch:runtime-observer",
            attempt_id="attempt:runtime-observer",
        ),
        lease_nonce=lease_nonce,
        owner_id="supervisor:runtime-observer",
    )
    admit_execution(store, lease_nonce)
    store.mark_training_started(lease_nonce=lease_nonce)
    return store, lease_nonce, artifacts


def _samples(controller: RunInspectionController):
    inspection = controller.state.inspection_snapshot
    assert inspection is not None
    return {item.channel_id: item for item in inspection.latest_samples}


def _wait_until(predicate, *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("training Runtime observer did not refresh")
        time.sleep(0.02)


def test_training_run_observer_streams_owner_state_and_routes_cancel(tmp_path):
    store, lease_nonce, artifacts = _running_training_run(tmp_path)
    store.append_progress(
        lease_nonce=lease_nonce,
        completed_epochs=1,
        total_epochs=4,
        eta_seconds=9.5,
    )
    store.append_metrics(
        lease_nonce=lease_nonce,
        step=1,
        metrics={"train_loss": 0.75, "accuracy": 0.5},
    )
    work_dir = Path(store.path).parent
    (work_dir / "supervisor.log").write_text(
        "padding-line\n" * 6_000 + "supervisor-ready\n",
        encoding="utf-8",
    )
    (work_dir / "worker-stderr.log").write_text(
        "worker-note\n",
        encoding="utf-8",
    )
    observer_ref = build_training_run_observer_ref(
        control_database_path=store.path,
        artifact_root=artifacts.root_dir,
        project_id="project:runtime-observer",
        project_revision="revision:3",
    )
    controller = build_run_inspection_controller(
        program_mode="general",
        project_id="project:runtime-observer",
        project_revision="revision:3",
        training_run_observer_ref=observer_ref,
    )

    descriptor = next(
        item
        for item in controller.state.targets
        if item.target_id == TRAINING_OBSERVER_TARGET_ID
    )
    assert descriptor.target_id == TRAINING_OBSERVER_TARGET_ID
    assert descriptor.ready
    assert descriptor.metadata["run_state"] == "running"
    controller.select_target(TRAINING_OBSERVER_TARGET_ID)
    controller.open_selected(configuration={})

    samples = _samples(controller)
    assert samples[TRAINING_SUMMARY_CHANNEL].inline_payload["state"] == "running"
    assert samples[TRAINING_PROGRESS_CHANNEL].inline_payload[
        "completed_epochs"
    ] == 1
    metric_series = samples[TRAINING_METRICS_CHANNEL].inline_payload["series"]
    assert {item["metric_ref"] for item in metric_series} == {
        "metric:accuracy",
        "metric:train_loss",
    }
    logs = samples[TRAINING_LOGS_CHANNEL].inline_payload["items"]
    assert "supervisor-ready" in logs[0]["tail"]
    assert logs[0]["truncated"] is True
    assert len(logs[0]["tail"].encode("utf-8")) <= 64 * 1024
    assert "worker-note" in logs[1]["tail"]
    spec_sample = samples[TRAINING_SPEC_CHANNEL]
    assert spec_sample.payload_ref.artifact_id == observer_ref.spec_ref
    assert spec_sample.payload_ref.digest == observer_ref.spec_digest

    store.append_progress(
        lease_nonce=lease_nonce,
        completed_epochs=2,
        total_epochs=4,
        eta_seconds=4.0,
    )
    _wait_until(
        lambda: _samples(controller)[TRAINING_PROGRESS_CHANNEL].inline_payload[
            "completed_epochs"
        ]
        == 2
    )

    ack = controller.submit_action("stop")
    assert ack.status.value == "accepted"
    assert ack.owner_result_ref.startswith("command:")
    assert len(store.pending_commands()) == 1
    _wait_until(
        lambda: controller.state.control_snapshot.state["cancel_pending"] is True
    )

    owner_command = store.pending_commands()[0]
    store.accept_cancel(owner_command.command_id, lease_nonce=lease_nonce)
    record_cleanup(store, lease_nonce, exit_code=1)
    permit = store.reserve_finalization(FinalizationKind.CANCELLED,
        expected_snapshot=store.snapshot(), lease_nonce=lease_nonce)
    store.finish_cancel(owner_command.command_id, permit)
    _wait_until(
        lambda: controller.state.control_snapshot.state["state"] == "cancelled"
    )
    assert not controller.action_availability()["stop"][0]
    controller.close()


def test_training_run_observer_publishes_verified_terminal_result(tmp_path):
    store, lease_nonce, artifacts = _running_training_run(tmp_path)
    output = artifacts.write_json(
        "experiments/runs/runtime-observer/run-output.json",
        {
            "format": "screph.image-training-run-output.v2",
            "run_id": "run:runtime-observer",
        },
        producer="tests.training-observer",
    )
    observer_ref = build_training_run_observer_ref(
        control_database_path=store.path,
        artifact_root=artifacts.root_dir,
        project_id="project:runtime-observer",
        project_revision="revision:3",
    )
    controller = build_run_inspection_controller(
        program_mode="general",
        project_id="project:runtime-observer",
        project_revision="revision:3",
        training_run_observer_ref=observer_ref,
    )
    controller.select_target(TRAINING_OBSERVER_TARGET_ID)
    controller.open_selected(configuration={})

    store.complete(
        completion_permit(store, lease_nonce),
        output_manifest_ref=output.artifact_ref,
        output_manifest_digest=output.content_sha256,
    )
    _wait_until(
        lambda: controller.state.control_snapshot.state["state"] == "completed"
    )

    samples = _samples(controller)
    result = samples[TRAINING_RESULT_CHANNEL].payload_ref
    assert result.artifact_id == output.artifact_ref
    assert result.digest == output.content_sha256
    artifact_items = samples[TRAINING_ARTIFACTS_CHANNEL].inline_payload["items"]
    assert any(
        item["artifact_ref"] == output.artifact_ref
        and item["status"] == "available"
        for item in artifact_items
    )
    controller.close()


def test_training_run_observer_rejects_project_or_spec_drift(tmp_path):
    store, _lease_nonce, artifacts = _running_training_run(tmp_path)
    observer_ref = build_training_run_observer_ref(
        control_database_path=store.path,
        artifact_root=artifacts.root_dir,
        project_id="project:runtime-observer",
        project_revision="revision:3",
    )
    provider = TrainingRunObserverRuntimeTargetProvider(observer_ref)

    mismatch = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:runtime-observer",
            project_revision="revision:4",
        )
    )[0]
    assert not mismatch.ready
    assert "project binding" in mismatch.blocking_reason

    artifacts.resolve_ref(observer_ref.spec_ref).write_text(
        '{"tampered":true}',
        encoding="utf-8",
    )
    drifted = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:runtime-observer",
            project_revision="revision:3",
        )
    )[0]
    assert not drifted.ready
    assert "digest changed" in drifted.blocking_reason


@pytest.mark.parametrize("mode", ["general", "gui_automation", "industrial", "uav", "ground_robotics", "unknown"])
def test_exact_training_observer_retains_subject_outside_current_new_task_mode(tmp_path, mode):
    store, _lease_nonce, artifacts = _running_training_run(tmp_path)
    observer_ref = build_training_run_observer_ref(
        control_database_path=store.path, artifact_root=artifacts.root_dir,
        project_id="project:runtime-observer", project_revision="revision:3",
    )
    provider = TrainingRunObserverRuntimeTargetProvider(observer_ref)
    descriptor = provider.descriptors(RuntimeCatalogContext(
        program_mode=mode, project_id="project:runtime-observer", project_revision="revision:3",
    ))[0]
    assert descriptor.available
    assert descriptor.ready
    assert descriptor.metadata["owner_cancel"]
