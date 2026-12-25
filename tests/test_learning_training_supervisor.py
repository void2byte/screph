from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from queue import Queue
from types import SimpleNamespace

import psutil
import pytest

from learning_workspace.training_controller import ImageTrainingController
from project_core import ArtifactStore
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    load_training_run_result,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.resume_checkpoint import (
    resume_checkpoint_paths,
    write_resume_checkpoint_metadata,
)
from training_experiments.run_control import (
    AttemptState,
    ProcessIdentity,
    WindowsProcessBirth,
    RunControlStore,
    RunState,
)
from training_experiments.run_control.recovery import reconcile_expired_supervisor
from screph_process.windows_process_tree_contracts import (
    WindowsProcessBirth as NativeWindowsBirth, WindowsProcessTreeIdentity,
    WindowsProcessTreeExitReceipt, WindowsProcessTreeTargetStatus,
)
from training_experiments.run_control.execution_contracts import ExecutionActivation, ExecutionCleanupEvidence
from training_experiments.run_control.supervisor import (
    TrainingSupervisorError,
    TrainingSupervisorSpec,
    attempt_spec_paths,
    run_supervisor,
    write_supervisor_spec,
)
from training_experiments.training_output_verification import (
    write_training_output_verification,
)


@pytest.fixture(autouse=True)
def _windows_job_protocol_identity(monkeypatch):
    """The fake Job fixtures exercise the Windows supervisor protocol on any host.

    Native platform identity dispatch is covered in test_learning_linux_recovery;
    real Job process-tree tests below still require Windows.
    """
    monkeypatch.setattr(
        "training_experiments.run_control.supervisor._supervisor_identity",
        lambda spec: ProcessIdentity(
            birth=WindowsProcessBirth(
                pid=os.getpid(), process_create_time=psutil.Process(os.getpid()).create_time(),
            ),
            launch_nonce=spec.launch_nonce, attempt_id=spec.attempt_id,
        ),
    )
    monkeypatch.setattr(
        "training_experiments.run_control.recovery.os", SimpleNamespace(name="nt"),
    )


def test_attached_supervisor_reads_nothing_before_owner_activation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    class _Input:
        buffer = io.BytesIO(b"wrong-token\n")

    monkeypatch.setattr(
        "training_experiments.run_control.supervisor.sys.stdin",
        _Input(),
    )

    with pytest.raises(TrainingSupervisorError, match="not activated"):
        run_supervisor(
            tmp_path / "must-not-be-read.json",
            owner_activation_token="expected-token",
        )


def _publication_request(
    tmp_path: Path,
) -> tuple[TrainingResultPublicationRequest, Path]:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    work_dir = tmp_path / "run_work" / "test"
    work_dir.mkdir(parents=True)
    artifacts = ArtifactStore(artifact_root)
    from tests.learning_training_fixtures import freeze_synthetic_dataset
    from training_experiments import VisionExperimentRequest, publish_vision_experiment
    dataset, summary = freeze_synthetic_dataset(
        tmp_path, artifacts, token="supervisor", task_ref="classification.single_label.v1",
        samples_per_class=2,
    )
    prepared = work_dir / "prepared-base.pt"
    prepared.write_bytes(b"base model")
    experiment = publish_vision_experiment(VisionExperimentRequest(
        task_ref="classification.single_label.v1", artifact_root=str(artifacts.root_dir),
        run_token="test", run_id="run:test",
        dataset_version_ref=dataset.version_ref, dataset_version_digest=dataset.version_digest,
        training_view_ref=dataset.training_view_ref, training_view_digest=dataset.training_view_digest,
        split_ref=dataset.split_ref, split_digest=dataset.split_digest,
        architecture="mobilenet_v3_small", pretrained=False, base_checkpoint_path=str(prepared),
        torch_version="2.7.0+cpu", backend_ref="backend:torchvision", backend_version="0.22.0+cpu",
        python_version="3.12.10", resolved_device="cpu", upstream_weights_digest=None,
        upstream_weights_filename=None, epochs=2, batch_size=2, learning_rate=.001,
        image_size=64, seed=7, augmentation=False,
    ))
    request = TrainingResultPublicationRequest(
        artifact_root=str(artifact_root),
        work_dir=str(work_dir),
        run_token="test",
        run_id="run:test",
        task_ref="classification.single_label.v1",
        draft_id=summary.draft_id,
        draft_revision=summary.revision,
        experiment_spec_ref=experiment.experiment_ref,
        experiment_spec_digest=experiment.experiment_digest,
        base_model_ref=experiment.base_model_ref,
        base_model_digest=experiment.base_model_digest,
        architecture="mobilenet_v3_small",
        backend_ref="backend:torchvision",
        pretrained=False,
        epochs=2,
        batch_size=2,
        learning_rate=0.001,
        image_size=64,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=7,
        augmentation=False,
        requested_device="cpu",
        dataset_version_ref=dataset.version_ref,
        dataset_version_digest=dataset.version_digest,
        parent_dataset_version_ref=None,
        dataset_version_diff_ref=None,
        dataset_version_diff_digest=None,
        version_diff_summary=(),
        class_ids=("class:cat", "class:dog"),
        class_names=("Cat", "Dog"),
        execution=TrainingExecutionEvidence(
            executor="local",
            world_size=1,
            batch_size_semantics="per_worker",
            per_worker_batch_size=2,
            effective_global_batch_size=2,
        ),
    )
    return request, work_dir


def _write_verified_outputs(
    request: TrainingResultPublicationRequest,
    work_dir: Path,
) -> Path:
    torch = pytest.importorskip("torch")
    state_dict = {"weight": torch.ones(2, 2)}
    checkpoint_path = work_dir / "best-model.pt"
    torch.save(
        {
            "format": "screph.torchvision-classifier.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.22.0+cpu",
            "architecture": request.architecture,
            "class_ids": list(request.class_ids),
            "class_names": list(request.class_names),
            "image_size": request.image_size,
            "experiment_spec_ref": request.experiment_spec_ref,
            "experiment_spec_digest": request.experiment_spec_digest,
            "state_dict": state_dict,
        },
        checkpoint_path,
    )
    metrics_path = work_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(
            {
                "task_ref": request.task_ref,
                "backend_ref": request.backend_ref,
                "backend_version": "0.22.0+cpu",
                "epoch": 2,
                "training_sample_count": 2,
                "validation_sample_count": 2,
                "train_loss": 0.4,
                "validation_loss": 0.5,
                "accuracy": 0.75,
                "macro_f1": 0.7,
                "class_names": list(request.class_names),
                "errors": [],
            },
            sort_keys=True,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    return write_training_output_verification(
        torch_module=torch,
        spec={
            "architecture": request.architecture,
            "class_ids": list(request.class_ids),
            "class_names": list(request.class_names),
            "image_size": request.image_size,
            "experiment_spec_ref": request.experiment_spec_ref,
            "experiment_spec_digest": request.experiment_spec_digest,
        },
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref=request.task_ref,
        backend_ref=request.backend_ref,
        backend_version="0.22.0+cpu",
        expected_state_dict=state_dict,
        training_sample_count=2,
        validation_sample_count=2,
    )


def _create_supervisor_spec(
    request: TrainingResultPublicationRequest,
    work_dir: Path,
) -> tuple[TrainingSupervisorSpec, Path, RunControlStore]:
    control_path = work_dir / "control.sqlite3"
    store = RunControlStore.create(
        control_path,
        run_id=request.run_id,
        experiment_id="experiment:test",
        spec_ref=request.experiment_spec_ref,
        spec_digest=request.experiment_spec_digest,
        attempt_id="attempt:test",
    )
    worker_spec_path, supervisor_spec_path = attempt_spec_paths(
        work_dir,
        "attempt:test",
    )
    worker_spec_path.write_text("{}", encoding="utf-8")
    spec = TrainingSupervisorSpec(
        control_database_path=str(control_path),
        worker_spec_path=str(worker_spec_path),
        attempt_id="attempt:test",
        launch_nonce="launch:test",
        lease_nonce="lease:test",
        max_wall_seconds=60,
        publication=request,
    )
    spec_path = write_supervisor_spec(supervisor_spec_path, spec)
    return spec, spec_path, store


class _ActivationPipe(io.BytesIO):
    written = b""

    def close(self):
        if not self.closed:
            self.written = self.getvalue()
        super().close()


class _CompletedProcess:
    def __init__(self, lines: bytes) -> None:
        self.pid = os.getpid()
        self.stdin = _ActivationPipe()
        self.stdout = io.BytesIO(lines)
        self.returncode = 0
        self.start_failure = None
        self.on_stop = lambda: None
        self.on_finish = lambda: True
        self.native_identity = None
        self.cleanup_complete = False
        self.cleanup_status_error = None

    def start(self, command, *, cwd, env, stderr, before_activate):
        if self.start_failure is not None:
            raise self.start_failure
        self.native_identity = WindowsProcessTreeIdentity(
            NativeWindowsBirth(self.pid, 116444736000000000 + round(self.parent.birth.process_create_time * 10_000_000)),
            "1" * 32, "2" * 32,
        )
        before_activate(self.native_identity)

    def worker_identity(self):
        return ProcessIdentity(
            WindowsProcessBirth(self.pid, (self.native_identity.birth.creation_time_ticks - 116444736000000000) / 10_000_000),
            self.parent.launch_nonce, self.parent.attempt_id,
        )

    @property
    def target_status(self):
        receipt = None
        if self.native_identity is not None and self.returncode is not None:
            receipt = WindowsProcessTreeExitReceipt(self.native_identity, self.returncode)
        return WindowsProcessTreeTargetStatus(
            self.native_identity, receipt,
            self.cleanup_status_error if self.cleanup_complete else None,
        )

    def signal_stop(self):
        self.on_stop()
        if self.returncode is None:
            self.terminate()

    def finish(self, *, timeout):
        self.signal_stop()
        self.cleanup_complete = self.on_finish() is True
        return self.cleanup_complete

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 1

    def kill(self) -> None:
        self.returncode = 1

    def wait(self, timeout=None):
        return self.returncode


class _RunningProcess(_CompletedProcess):
    def __init__(self) -> None:
        super().__init__(b'{"event":"phase","phase":"training","message":"Training"}\n')
        self.returncode = None
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 1


def _use_fake_worker(monkeypatch, process):
    def factory(parent):
        process.parent = parent
        return process
    monkeypatch.setattr("training_experiments.run_control.worker_execution.TrainingWorkerProcess", factory)


def _mark_fake_training(store, spec, worker_identity=None):
    parent = store.snapshot().process_identity
    worker_identity = worker_identity or parent
    native = WindowsProcessTreeIdentity(
        NativeWindowsBirth(worker_identity.pid, 116444736000000000 + round(worker_identity.birth.process_create_time * 10_000_000)),
        "3" * 32, "4" * 32,
    )
    admitted = store.record_execution_containment(
        native, expected_snapshot=store.snapshot(), lease_nonce=spec.lease_nonce,
    )
    store.record_execution_activation(
        ExecutionActivation(admitted.execution.containment_digest, native, worker_identity),
        lease_nonce=spec.lease_nonce,
    )
    store.mark_training_started(lease_nonce=spec.lease_nonce)


def _record_fake_cleanup(store, spec):
    execution = store.snapshot().execution
    store.record_execution_cleanup(ExecutionCleanupEvidence(
        execution.containment_digest, execution.activation_digest,
        WindowsProcessTreeExitReceipt(execution.activation.native_identity, 0),
        None, True, True, True, None,
    ), lease_nonce=spec.lease_nonce)


def test_worker_stdout_reader_bounds_lines_before_enqueueing(monkeypatch):
    from training_experiments.run_control import worker_execution

    monkeypatch.setattr(worker_execution, "MAX_WORKER_EVENT_BYTES", 64)
    stream = io.BytesIO(b"x" * 4096)
    output = Queue(maxsize=2)
    completion = worker_execution.WorkerReaderCompletion()
    worker_execution.read_worker_stdout(stream, output, threading.Event(), completion)
    assert output.get_nowait() == b"x" * 65
    assert output.get_nowait() is None
    assert stream.closed
    assert completion.close_complete is True


def test_worker_stdout_reader_cancel_releases_a_full_queue():
    from training_experiments.run_control import worker_execution

    entered = threading.Event()

    class Stream(io.BytesIO):
        def readline(self, size=-1):
            entered.set()
            return super().readline(size)

    stream = Stream(b"next event\n")
    output = Queue(maxsize=1)
    output.put(b"queued event")
    stopped = threading.Event()
    completion = worker_execution.WorkerReaderCompletion()
    reader = threading.Thread(target=worker_execution.read_worker_stdout, args=(stream, output, stopped, completion))
    reader.start()
    try:
        assert entered.wait(2)
    finally:
        stopped.set()
        reader.join(timeout=2)
    assert not reader.is_alive()
    assert stream.closed
    assert output.get_nowait() == b"queued event"
    assert completion.close_complete is True


def test_supervisor_closes_exited_worker_tree_before_waiting_for_pipe_eof(tmp_path, monkeypatch):
    job_closed = threading.Event()
    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)

    class Stream(io.BytesIO):
        saw_owner_close = False

        def readline(self, size=-1):
            line = super().readline(size)
            if not line:
                self.saw_owner_close = job_closed.wait(2)
            return line

    process = _CompletedProcess(b"")
    process.stdout = Stream(b'{"event":"phase","phase":"training"}\n')
    process.on_stop = job_closed.set
    _use_fake_worker(monkeypatch, process)
    assert run_supervisor(spec_path) == 1  # No completion event was emitted.
    assert process.stdout.saw_owner_close
    assert process.stdout.closed
    assert store.snapshot().run_state is RunState.FAILED


def _same_process_instance_is_running(pid: int, create_time: float) -> bool:
    try:
        process = psutil.Process(pid)
        return process.create_time() == create_time and process.is_running()
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False


def _wait_for_process_instance_exit(
    pid: int,
    create_time: float,
    *,
    timeout: float = 10.0,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _same_process_instance_is_running(pid, create_time):
            return True
        time.sleep(0.02)
    return not _same_process_instance_is_running(pid, create_time)


def _kill_process_instance(pid: int, create_time: float) -> None:
    try:
        process = psutil.Process(pid)
        if process.create_time() != create_time:
            return
        process.kill()
        process.wait(timeout=5)
    except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.TimeoutExpired):
        pass


@pytest.mark.skipif(os.name != "nt", reason="Windows worker fence is Windows-only")
def test_worker_activation_pipe_fails_closed_if_owner_dies_before_assignment(
    tmp_path: Path,
) -> None:
    """No spec/checkpoint work may start before the supervisor sends activation."""

    owner_script = tmp_path / "uncontained_owner.py"
    worker_pid_path = tmp_path / "uncontained-worker.pid"
    worker_log_path = tmp_path / "uncontained-worker.log"
    missing_spec_path = tmp_path / "must-not-be-read.json"
    repository_root = Path(__file__).resolve().parents[1]
    owner_script.write_text(
        "from pathlib import Path\n"
        "import os, subprocess, sys\n"
        "log = Path(sys.argv[2]).open('wb')\n"
        "worker = subprocess.Popen([sys.executable, '-m', "
        "'training_experiments.classification_worker', '--spec', sys.argv[3], "
        "'--activation-token', 'launch:test'], cwd=sys.argv[4], stdin=subprocess.PIPE, "
        "stdout=log, stderr=subprocess.STDOUT, "
        "creationflags=int(getattr(subprocess, 'CREATE_NO_WINDOW', 0)))\n"
        "Path(sys.argv[1]).write_text(str(worker.pid), encoding='ascii')\n"
        "os._exit(0)\n",
        encoding="utf-8",
    )
    owner = subprocess.Popen(
        [
            sys.executable,
            str(owner_script),
            str(worker_pid_path),
            str(worker_log_path),
            str(missing_spec_path),
            str(repository_root),
        ],
        cwd=str(repository_root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
    )
    worker_identity: tuple[int, float] | None = None
    try:
        owner.wait(timeout=5)
        assert worker_pid_path.exists()
        worker_pid = int(worker_pid_path.read_text(encoding="ascii"))
        try:
            worker_create_time = psutil.Process(worker_pid).create_time()
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            worker_create_time = None
        if worker_create_time is not None:
            worker_identity = (worker_pid, worker_create_time)
            assert _wait_for_process_instance_exit(*worker_identity, timeout=15.0)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if worker_log_path.exists() and worker_log_path.stat().st_size:
                break
            time.sleep(0.02)
        output = worker_log_path.read_text(encoding="utf-8")
        assert "was not activated by its exact supervisor" in output
        assert "No such file" not in output
        assert not missing_spec_path.exists()
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        if worker_identity is not None:
            _kill_process_instance(*worker_identity)


def test_supervisor_cleans_failed_native_start_without_activating_worker(
    tmp_path: Path,
    monkeypatch,
) -> None:
    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    process = _RunningProcess()
    process.start_failure = RuntimeError("atomic native creation refused")
    _use_fake_worker(monkeypatch, process)

    assert run_supervisor(spec_path) == 1
    assert process.terminated is True
    assert process.stdin.closed
    assert process.stdin.written == b""
    assert store.snapshot().run_state is RunState.FAILED


def test_supervisor_completes_and_publishes_reloadable_result(
    tmp_path: Path,
    monkeypatch,
    qtbot,
) -> None:
    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    verification_path = _write_verified_outputs(request, work_dir)
    lines = (
        b'{"event":"epoch","epoch":1,"epochs":2,"progress":0.5}\n'
        b'{"event":"epoch","epoch":2,"epochs":2,"progress":1.0}\n'
        + json.dumps(
            {
                "event": "completed",
                "checkpoint_path": str(work_dir / "best-model.pt"),
                "metrics_path": str(work_dir / "metrics.json"),
                "verification_path": str(verification_path),
            }
        ).encode("utf-8")
        + b"\n"
    )
    process = _CompletedProcess(lines)
    _use_fake_worker(monkeypatch, process)
    from training_experiments.run_control import supervisor
    from training_experiments.run_control.execution_contracts import FinalizationKind
    from training_experiments.run_control.store import RunControlConflictError
    original_publish = supervisor.publish_training_result

    def publish_after_cleanup(publication):
        current = store.snapshot()
        assert current.execution.reservation.kind is FinalizationKind.COMPLETED
        assert current.execution.cleanup_proven is True
        assert current.run_state is RunState.EVALUATING
        assert process.stdin.closed and process.stdout.closed
        with pytest.raises(RunControlConflictError):
            store.request_cancel()
        return original_publish(publication)

    monkeypatch.setattr(supervisor, "publish_training_result", publish_after_cleanup)

    assert run_supervisor(spec_path) == 0

    snapshot = store.snapshot()
    assert snapshot.run_state is RunState.COMPLETED
    completed = store.events_since()[-1]
    payload = completed["payload"]
    result = load_training_run_result(
        artifact_root=request.artifact_root,
        output_manifest_ref=payload["output_manifest_ref"],
        output_manifest_digest=payload["output_manifest_digest"],
    )
    assert result.run_id == "run:test"
    assert dict(result.metrics)["accuracy"] == 0.75
    candidate_document = ArtifactStore(Path(request.artifact_root)).load_json(
        result.candidate_manifest_ref
    )
    assert candidate_document["recipe"] == {
        "draft_id": request.draft_id,
        "draft_revision": request.draft_revision,
        "epochs": request.epochs,
        "batch_size": request.batch_size,
        "learning_rate": request.learning_rate,
        "image_size": request.image_size,
        "validation_fraction": request.validation_fraction,
        "test_fraction": request.test_fraction,
        "seed": request.seed,
        "augmentation": request.augmentation,
        "requested_device": request.requested_device,
    }
    assert [event["event_type"] for event in store.events_since()] == [
        "attempt_started",
        "phase_changed",
        "progress_reported",
        "progress_reported",
        "run_completed",
    ]
    controller = ImageTrainingController(workspace_root=tmp_path)
    recovered = []
    controller.completed.connect(recovered.append)

    assert controller.reattach_existing_run() is False
    assert len(recovered) == 1
    assert recovered[0].candidate_manifest_digest == result.candidate_manifest_digest
    controller.shutdown()


def test_supervisor_rejects_missing_output_verification_receipt(
    tmp_path: Path,
    monkeypatch,
) -> None:
    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    (work_dir / "best-model.pt").write_bytes(b"unverified checkpoint")
    (work_dir / "metrics.json").write_bytes(b"{}")
    lines = (
        json.dumps(
            {
                "event": "completed",
                "checkpoint_path": str(work_dir / "best-model.pt"),
                "metrics_path": str(work_dir / "metrics.json"),
                "verification_path": str(work_dir / "output-verification.json"),
            }
        ).encode("utf-8")
        + b"\n"
    )
    _use_fake_worker(monkeypatch, _CompletedProcess(lines))

    assert run_supervisor(spec_path) == 1
    assert store.snapshot().run_state is RunState.FAILED
    assert store.events_since()[-1]["payload"]["failure_code"] == (
        "training.output_integrity_failed"
    )


@pytest.mark.parametrize("cleanup_fails", [False, True])
@pytest.mark.parametrize("status_error", [False, True])
def test_supervisor_applies_typed_cancel_command(
    tmp_path: Path,
    monkeypatch,
    cleanup_fails,
    status_error,
) -> None:
    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    process = _RunningProcess()
    if status_error:
        process.cleanup_status_error = "windows_tree_target_status_failed"
    cleanup_states = []

    def finish():
        cleanup_states.append(store.snapshot().attempt_state)
        assert store.snapshot().execution.cleanup is None
        assert not store.snapshot().is_terminal
        return not cleanup_fails or len(cleanup_states) > 1
    process.on_finish = finish
    _use_fake_worker(monkeypatch, process)

    def request_cancel() -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if store.snapshot().run_state is RunState.RUNNING:
                store.request_cancel()
                return
            time.sleep(0.01)
        raise AssertionError("Supervisor did not enter running state")

    requester = threading.Thread(target=request_cancel)
    requester.start()
    try:
        assert run_supervisor(spec_path) == (1 if status_error else 0)
    finally:
        requester.join(timeout=5)

    assert cleanup_states == [AttemptState.CANCELLING] * (2 if cleanup_fails else 1)
    expected_state = RunState.FAILED if status_error else RunState.CANCELLED
    assert store.snapshot().run_state is expected_state
    event_types = [event["event_type"] for event in store.events_since()]
    if cleanup_fails:
        assert event_types.count("execution_cleanup_pending") == 1
    if status_error:
        assert event_types[-1] == "run_failed"
        assert store.snapshot().execution.cleanup.primary_failure_code == "training.protocol_incompatible"
    else:
        outcome_events = [name for name in event_types if name != "execution_cleanup_pending"]
        assert outcome_events[-3:] == [
            "command_acknowledged",
            "command_acknowledged",
            "run_cancelled",
        ]


def test_cancel_committed_before_finalization_prevents_result_publication(tmp_path, monkeypatch):
    from training_experiments.run_control import supervisor
    from training_experiments.run_control.execution_contracts import FinalizationKind

    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    verification = _write_verified_outputs(request, work_dir)
    process = _CompletedProcess(json.dumps({
        "event": "completed", "checkpoint_path": str(work_dir / "best-model.pt"),
        "metrics_path": str(work_dir / "metrics.json"), "verification_path": str(verification),
    }).encode() + b"\n")
    _use_fake_worker(monkeypatch, process)
    reserve = RunControlStore.reserve_finalization
    publication_calls = []

    def race_cancel(self, kind, **kwargs):
        if kind is FinalizationKind.COMPLETED:
            self.request_cancel()
        return reserve(self, kind, **kwargs)

    monkeypatch.setattr(RunControlStore, "reserve_finalization", race_cancel)
    monkeypatch.setattr(supervisor, "publish_training_result", lambda request: publication_calls.append(request))
    assert run_supervisor(spec_path) == 0
    assert store.snapshot().run_state is RunState.CANCELLED
    assert not publication_calls


def test_protocol_failure_survives_cancel_arriving_during_cleanup(tmp_path, monkeypatch):
    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    process = _CompletedProcess(b"not a JSON event\n")
    _use_fake_worker(monkeypatch, process)

    def finish():
        store.request_cancel()
        return True

    process.on_finish = finish
    assert run_supervisor(spec_path) == 1
    current = store.snapshot()
    assert current.run_state is RunState.FAILED
    assert current.execution.cleanup.primary_failure_code == "training.protocol_incompatible"
    assert store.events_since()[-1]["payload"]["failure_code"] == "training.protocol_incompatible"


@pytest.mark.parametrize("fault", ["snapshot", "receipt", "receipt_committed"])
def test_cleanup_proof_survives_transient_store_failure_before_terminal(tmp_path, monkeypatch, fault):
    from training_experiments.run_control import worker_execution

    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    process = _CompletedProcess(b"not a JSON event\n")
    creations = []

    def factory(parent):
        creations.append(parent)
        process.parent = parent
        return process

    monkeypatch.setattr(worker_execution, "TrainingWorkerProcess", factory)
    monkeypatch.setattr(worker_execution, "CLEANUP_RETRY_SECONDS", 0)
    original_snapshot = RunControlStore.snapshot
    original_record = RunControlStore.record_execution_cleanup
    injected, receipts = [], []

    def snapshot(self):
        if fault == "snapshot" and process.cleanup_complete and not injected:
            assert not original_snapshot(self).is_terminal
            assert original_snapshot(self).execution.cleanup is None
            injected.append(True)
            raise sqlite3.OperationalError("transient cleanup read failure")
        return original_snapshot(self)

    def record(self, evidence, **kwargs):
        assert not original_snapshot(self).is_terminal
        receipts.append(evidence)
        if fault in {"receipt", "receipt_committed"} and not injected:
            assert original_snapshot(self).execution.cleanup is None
            injected.append(True)
            if fault == "receipt_committed":
                original_record(self, evidence, **kwargs)
            raise sqlite3.OperationalError("transient cleanup publication failure")
        return original_record(self, evidence, **kwargs)

    monkeypatch.setattr(RunControlStore, "snapshot", snapshot)
    monkeypatch.setattr(RunControlStore, "record_execution_cleanup", record)
    assert run_supervisor(spec_path) == 1
    assert injected == [True] and len(creations) == 1
    assert receipts and all(receipt == receipts[0] for receipt in receipts)
    current = original_snapshot(store)
    assert current.run_state is RunState.FAILED
    assert current.execution.cleanup.primary_failure_code == "training.protocol_incompatible"
    assert process.stdin.closed and process.stdout.closed


def test_reader_still_alive_withholds_cleanup_and_terminal_publication(tmp_path, monkeypatch):
    from training_experiments.run_control import worker_execution

    request, work_dir = _publication_request(tmp_path)
    _spec, spec_path, store = _create_supervisor_spec(request, work_dir)
    release = threading.Event()
    readers = []
    original_thread = threading.Thread

    class HeldStream(io.BytesIO):
        def readline(self, size=-1):
            release.wait(5)
            return super().readline(size)

    def thread_factory(*args, **kwargs):
        reader = original_thread(*args, **kwargs)
        readers.append(reader)
        return reader

    process = _CompletedProcess(b"")
    process.stdout = HeldStream(b"")
    _use_fake_worker(monkeypatch, process)
    monkeypatch.setattr(worker_execution, "CLEANUP_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(worker_execution, "COMMAND_POLL_SECONDS", 0.01)
    monkeypatch.setattr(worker_execution, "Thread", thread_factory)
    results = []
    supervisor = original_thread(target=lambda: results.append(run_supervisor(spec_path)))
    supervisor.start()
    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if any(event["event_type"] == "execution_cleanup_pending" for event in store.events_since()):
                break
            time.sleep(0.01)
        else:
            raise AssertionError("Supervisor did not retain pending reader")
        assert supervisor.is_alive()
        assert process.cleanup_complete is True
        assert store.snapshot().execution.cleanup is None
        assert not store.snapshot().is_terminal
    finally:
        release.set()
        supervisor.join(timeout=3)
        for reader in readers:
            reader.join(timeout=2)
            assert not reader.is_alive()
    assert not supervisor.is_alive()
    assert results == [1]
    assert store.snapshot().run_state is RunState.FAILED
    assert store.snapshot().execution.cleanup.reader_stopped is True


def test_gui_reattaches_without_taking_ownership_or_stopping_run(
    tmp_path: Path,
    qtbot,
) -> None:
    request, work_dir = _publication_request(tmp_path)
    spec, _spec_path, store = _create_supervisor_spec(request, work_dir)
    store.activate_supervisor(
        ProcessIdentity(
            birth=WindowsProcessBirth(
                pid=os.getpid(),
                process_create_time=psutil.Process(os.getpid()).create_time(),
            ),
            launch_nonce=spec.launch_nonce,
            attempt_id=spec.attempt_id,
        ),
        lease_nonce=spec.lease_nonce,
        owner_id="supervisor:test",
    )
    _mark_fake_training(store, spec)
    store.append_metrics(
        lease_nonce=spec.lease_nonce,
        step=1,
        metrics={"accuracy": 0.5, "train_loss": 0.75},
    )
    store.append_progress(
        lease_nonce=spec.lease_nonce,
        completed_epochs=1,
        total_epochs=2,
    )
    controller = ImageTrainingController(workspace_root=tmp_path)
    running = []
    progress = []
    controller.running_changed.connect(running.append)
    controller.progress_changed.connect(
        lambda fraction, event: progress.append((fraction, event))
    )

    assert controller.reattach_existing_run() is True
    assert running == [True]
    qtbot.waitUntil(lambda: bool(progress))
    assert progress == [
        (
            0.5,
            {
                "epoch": 1,
                "epochs": 2,
                "accuracy": 0.5,
                "train_loss": 0.75,
            },
        )
    ]

    controller.shutdown()
    qtbot.waitUntil(lambda: controller.cleanup_complete is True)

    assert store.snapshot().run_state is RunState.RUNNING


def test_gui_initial_launch_failure_persists_failure_and_keeps_original_cause(tmp_path, monkeypatch, qtbot):
    request, work_dir = _publication_request(tmp_path)
    controller = ImageTrainingController(workspace_root=tmp_path)
    controller._run_id = request.run_id
    controller._run_token = request.run_token
    controller._work_dir = work_dir
    controller._request = SimpleNamespace(
        task_ref=request.task_ref, architecture=request.architecture,
        artifact_root=request.artifact_root, epochs=request.epochs,
        batch_size=request.batch_size, learning_rate=request.learning_rate,
        image_size=request.image_size, seed=request.seed, augmentation=request.augmentation,
        execution=SimpleNamespace(executor="local", local_lifecycle="detached"),
    )
    controller._frozen = SimpleNamespace(
        version_ref=request.dataset_version_ref, version_digest=request.dataset_version_digest,
        training_view_ref="datasets/test/versions/v1/training-view.jsonl",
        training_view_digest="sha256:" + "1" * 64,
        class_ids=request.class_ids, class_names=request.class_names,
    )
    controller._experiment = SimpleNamespace(
        experiment_id="experiment:launch-error", experiment_ref=request.experiment_spec_ref,
        experiment_digest=request.experiment_spec_digest, base_model_ref=request.base_model_ref,
        base_model_digest=request.base_model_digest, resolved_device="cpu",
        max_output_bytes=1024 * 1024, max_wall_seconds=60,
    )
    monkeypatch.setattr(controller, "_training_result_publication_request", lambda: request)

    def fail_launch(_path):
        raise RuntimeError("original process launch failure")

    monkeypatch.setattr(controller, "_start_detached_supervisor", fail_launch)
    failed = []
    controller.failed.connect(failed.append)
    try:
        controller._launch_training_supervisor()

        snapshot = RunControlStore.open(work_dir / "control.sqlite3").snapshot()
        assert snapshot.run_state is RunState.FAILED
        assert snapshot.lease_nonce is None
        assert failed == ["original process launch failure"]
    finally:
        controller.shutdown()


@pytest.mark.parametrize("launch_outcome", ["started", "failed", "activated_then_failed"])
def test_missing_supervisor_publishes_checkpoint_and_gui_resumes_new_attempt(
    tmp_path: Path,
    monkeypatch,
    qtbot,
    launch_outcome,
) -> None:
    request, work_dir = _publication_request(tmp_path)
    spec, _spec_path, store = _create_supervisor_spec(request, work_dir)
    identity = ProcessIdentity(
        birth=WindowsProcessBirth(
            pid=987654321,
            process_create_time=1787479200.125,
        ),
        launch_nonce=spec.launch_nonce,
        attempt_id=spec.attempt_id,
    )
    store.activate_supervisor(
        identity,
        lease_nonce=spec.lease_nonce,
        owner_id="supervisor:test",
    )
    _mark_fake_training(store, spec)
    _record_fake_cleanup(store, spec)
    checkpoint_path, _metadata_path = resume_checkpoint_paths(
        work_dir,
        spec.attempt_id,
    )
    checkpoint_path.write_bytes(b"epoch checkpoint")
    metadata = write_resume_checkpoint_metadata(
        output_dir=work_dir,
        task_ref=request.task_ref,
        run_id=request.run_id,
        attempt_id=spec.attempt_id,
        experiment_spec_ref=request.experiment_spec_ref,
        experiment_spec_digest=request.experiment_spec_digest,
        completed_epoch=1,
        total_epochs=2,
    )
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE leases SET expires_at = '2000-01-01T00:00:00Z' "
            "WHERE run_id = ? AND nonce = ?",
            (store.run_id, spec.lease_nonce),
        )

    def missing_process(_pid: int):
        raise psutil.NoSuchProcess(_pid)

    monkeypatch.setattr(
        "training_experiments.run_control.recovery.psutil.Process",
        missing_process,
    )
    reconciled = reconcile_expired_supervisor(store, spec)

    assert reconciled.status == "interrupted"
    assert reconciled.checkpoint is not None
    assert reconciled.checkpoint.content_sha256 == metadata.checkpoint_digest
    artifacts = ArtifactStore(request.artifact_root)
    assert artifacts.current_digest(reconciled.checkpoint.artifact_ref) == (
        metadata.checkpoint_digest
    )

    controller = ImageTrainingController(workspace_root=tmp_path)
    available = []
    controller.resume_available.connect(available.append)
    assert controller.reattach_existing_run() is False
    assert len(available) == 1
    assert available[0].can_resume is True
    assert available[0].completed_epoch == 1
    history = controller.refresh_run_history()
    assert len(history) == 1
    assert history[0].state == "interrupted"
    assert history[0].can_resume is True

    monkeypatch.setattr(
        controller._runtime_dependency_service,
        "python_command_for_component",
        lambda _component: ("python",),
    )
    launched = []
    failures = []
    controller.failed.connect(failures.append)

    def launch(path):
        launched.append(path)
        if launch_outcome == "activated_then_failed":
            current_spec = controller._supervisor_spec
            store.activate_supervisor(
                ProcessIdentity(
                    birth=WindowsProcessBirth(pid=5432, process_create_time=1787479300.25),
                    launch_nonce=current_spec.launch_nonce,
                    attempt_id=current_spec.attempt_id,
                ),
                lease_nonce=current_spec.lease_nonce,
                owner_id="supervisor:resumed",
            )
        if launch_outcome != "started":
            raise RuntimeError("original launch failure")

    monkeypatch.setattr(
        controller,
        "_start_detached_supervisor",
        launch,
    )
    controller.resume_interrupted()

    resumed = store.snapshot()
    if launch_outcome != "started":
        assert failures == ["original launch failure"]
        assert resumed.attempt_number == 2
        if launch_outcome == "failed":
            assert resumed.run_state is RunState.INTERRUPTED
            assert resumed.attempt_state is AttemptState.INTERRUPTED
            assert resumed.lease_nonce is None
        else:
            assert resumed.run_state is RunState.QUEUED
            assert resumed.attempt_state is AttemptState.PREPARING
            assert resumed.lease_nonce is not None
        controller.shutdown()
        return
    assert resumed.run_state is RunState.QUEUED
    assert resumed.attempt_number == 2
    assert resumed.attempt_id != spec.attempt_id
    assert resumed.resume_checkpoint_ref == reconciled.checkpoint.artifact_ref
    assert len(launched) == 1
    resumed_spec = json.loads(
        Path(controller._supervisor_spec.worker_spec_path).read_text("utf-8")
    )
    assert resumed_spec["attempt_id"] == resumed.attempt_id
    assert resumed_spec["resume_checkpoint_digest"] == metadata.checkpoint_digest
    resumed_history = controller.refresh_run_history()
    assert resumed_history[0].state == "queued"
    assert resumed_history[0].attempt_number == 2
    controller.shutdown()


def test_recovery_waits_for_job_teardown_before_interrupting_attempt(
    tmp_path: Path,
    monkeypatch,
) -> None:
    request, work_dir = _publication_request(tmp_path)
    spec, _spec_path, store = _create_supervisor_spec(request, work_dir)
    supervisor_identity = ProcessIdentity(
        birth=WindowsProcessBirth(
            pid=987654320,
            process_create_time=1787479200.125,
        ),
        launch_nonce=spec.launch_nonce,
        attempt_id=spec.attempt_id,
    )
    worker_identity = ProcessIdentity(
        birth=WindowsProcessBirth(
            pid=987654321,
            process_create_time=1787479201.25,
        ),
        launch_nonce=spec.launch_nonce,
        attempt_id=spec.attempt_id,
    )
    store.activate_supervisor(
        supervisor_identity,
        lease_nonce=spec.lease_nonce,
        owner_id="supervisor:test",
    )
    _mark_fake_training(store, spec, worker_identity)
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE leases SET expires_at = '2000-01-01T00:00:00Z' "
            "WHERE run_id = ? AND nonce = ?",
            (store.run_id, spec.lease_nonce),
        )

    class ExactWorker:
        def create_time(self) -> float:
            return worker_identity.birth.process_create_time

        def terminate(self) -> None:
            raise AssertionError("Recovery must not terminate a Job-owned worker")

    def observed_process(pid: int):
        if pid == supervisor_identity.pid:
            raise psutil.NoSuchProcess(pid)
        if pid == worker_identity.pid:
            return ExactWorker()
        raise AssertionError(f"Unexpected process lookup: {pid}")

    monkeypatch.setattr(
        "training_experiments.run_control.recovery.psutil.Process",
        observed_process,
    )

    reconciled = reconcile_expired_supervisor(store, spec)

    assert reconciled.status == "supervisor_unreachable"
    assert reconciled.checkpoint is None
    assert reconciled.snapshot.run_state is RunState.RUNNING
    assert store.snapshot().attempt_id == spec.attempt_id
