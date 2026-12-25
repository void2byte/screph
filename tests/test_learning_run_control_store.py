from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import training_experiments.run_control.snapshot as snapshot_module

from project_core import ArtifactStore, canonical_json_bytes, sha256_bytes
from training_execution_fixtures import (
    activation_for_worker, admit_execution, completion_permit, interrupt_after_cleanup, record_cleanup,
)
from training_experiments.run_control import (
    AttemptState,
    CommandState,
    FinalizationKind,
    ProcessIdentity,
    WindowsProcessBirth,
    LinuxProcessBirth,
    RunControlConflictError,
    RunControlSchemaError,
    RunControlStore,
    RunControlStoreError,
    RunState,
    TRAINING_RUN_SNAPSHOT_FORMAT,
    export_training_run_snapshot,
)

_DIGEST = "sha256:" + "1" * 64


def test_run_control_create_reserves_one_run_under_concurrent_creation(tmp_path, monkeypatch):
    path = tmp_path / "run#control%.sqlite3"
    entered, release = threading.Event(), threading.Event()
    original_connect = sqlite3.connect

    def connect(*args, **kwargs):
        if threading.current_thread() is not threading.main_thread():
            entered.set()
            assert release.wait(3)
        return original_connect(*args, **kwargs)

    def create(run_id):
        return RunControlStore.create(
            path, run_id=run_id, experiment_id="experiment:test",
            spec_ref="experiments/test.json", spec_digest=_DIGEST, attempt_id="attempt:test",
        )

    monkeypatch.setattr(sqlite3, "connect", connect)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(create, "run:first")
        try:
            assert entered.wait(3)
            with pytest.raises(FileExistsError):
                create("run:second")
        finally:
            release.set()
        assert first.result(timeout=3).run_id == "run:first"
    assert RunControlStore.open(path).snapshot().run_id == "run:first"


def test_failed_run_control_initialization_removes_its_partial_database(tmp_path, monkeypatch):
    path = tmp_path / "control.sqlite3"

    def fail_schema(connection):
        connection.execute("CREATE TABLE incomplete(value)")
        raise RuntimeError("schema initialization failed")

    monkeypatch.setattr("training_experiments.run_control.store.apply_run_control_schema", fail_schema)
    with pytest.raises(RuntimeError, match="schema initialization failed"):
        RunControlStore.create(
            path, run_id="run:test", experiment_id="experiment:test",
            spec_ref="experiments/test.json", spec_digest=_DIGEST, attempt_id="attempt:test",
        )
    assert not list(tmp_path.iterdir())


def _running_store(tmp_path: Path) -> tuple[RunControlStore, str]:
    store = RunControlStore.create(
        tmp_path / "control.sqlite3",
        run_id="run:test-001",
        experiment_id="experiment:test-001",
        spec_ref="experiments/runs/test-001/experiment-spec.json",
        spec_digest=_DIGEST,
        attempt_id="attempt:test-001",
    )
    identity = ProcessIdentity(
        birth=WindowsProcessBirth(pid=4321, process_create_time=1787479200.125),
        launch_nonce="launch:test-001",
        attempt_id="attempt:test-001",
    )
    store.activate_supervisor(
        identity,
        lease_nonce="lease:test-001",
        owner_id="supervisor:test-001",
    )
    admit_execution(store, "lease:test-001")
    store.mark_training_started(lease_nonce="lease:test-001")
    return store, "lease:test-001"


def test_run_control_store_persists_progress_and_completed_result(
    tmp_path: Path,
) -> None:
    store, lease_nonce = _running_store(tmp_path)

    progress = store.append_progress(
        lease_nonce=lease_nonce,
        completed_epochs=2,
        total_epochs=5,
        eta_seconds=12.5,
    )
    completed = store.complete(
        completion_permit(store, lease_nonce),
        output_manifest_ref="experiments/runs/test-001/run-output.json",
        output_manifest_digest=_DIGEST,
    )

    assert progress["event_type"] == "progress_reported"
    assert completed.run_state is RunState.COMPLETED
    assert completed.attempt_state is AttemptState.COMPLETED
    assert completed.lease_nonce is None
    reopened = RunControlStore.open(tmp_path / "control.sqlite3")
    assert reopened.snapshot() == completed
    events = reopened.events_since()
    assert [event["event_type"] for event in events] == [
        "attempt_started",
        "phase_changed",
        "progress_reported",
        "run_completed",
    ]
    assert events[-1]["payload"] == {
        "kind": "run_completed",
        "output_manifest_ref": "experiments/runs/test-001/run-output.json",
        "output_manifest_digest": _DIGEST,
    }


def test_run_control_event_pages_are_bounded_and_ordered(tmp_path: Path) -> None:
    store, lease_nonce = _running_store(tmp_path)
    for completed in range(1, 6):
        store.append_progress(
            lease_nonce=lease_nonce,
            completed_epochs=completed,
            total_epochs=5,
        )

    first = store.events_page(after_sequence=0, limit=3)
    second = store.events_page(
        after_sequence=int(first[-1]["sequence"]),
        limit=3,
    )
    latest = store.latest_events(limit=2)

    assert [item["sequence"] for item in first] == [1, 2, 3]
    assert [item["sequence"] for item in second] == [4, 5, 6]
    assert [item["sequence"] for item in latest] == [6, 7]

    with pytest.raises(ValueError, match="limit"):
        store.events_page(limit=0)
    with pytest.raises(ValueError, match="limit"):
        store.latest_events(limit=1_001)


def test_run_control_cancel_is_one_typed_command_with_two_acknowledgements(
    tmp_path: Path,
) -> None:
    store, lease_nonce = _running_store(tmp_path)

    requested = store.request_cancel()
    repeated = store.request_cancel()
    assert repeated.command_id == requested.command_id
    assert requested.state is CommandState.PENDING
    assert store.pending_commands() == (requested,)

    accepted = store.accept_cancel(requested.command_id, lease_nonce=lease_nonce)
    assert accepted.state is CommandState.ACCEPTED
    assert store.snapshot().attempt_state is AttemptState.CANCELLING
    record_cleanup(store, lease_nonce, exit_code=1)
    permit = store.reserve_finalization(FinalizationKind.CANCELLED,
        expected_snapshot=store.snapshot(), lease_nonce=lease_nonce)
    terminal = store.finish_cancel(requested.command_id, permit)

    assert terminal.run_state is RunState.CANCELLED
    assert terminal.attempt_state is AttemptState.CANCELLED
    assert terminal.lease_nonce is None
    events = store.events_since()
    assert [event["event_type"] for event in events[-3:]] == [
        "command_acknowledged",
        "command_acknowledged",
        "run_cancelled",
    ]
    assert events[-3]["payload"]["command_state"] == "accepted"
    assert events[-2]["payload"]["command_state"] == "applied"


def test_run_control_reader_rejects_event_bytes_changed_outside_protocol(
    tmp_path: Path,
) -> None:
    store, lease_nonce = _running_store(tmp_path)
    store.append_progress(
        lease_nonce=lease_nonce,
        completed_epochs=1,
        total_epochs=2,
    )
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE events SET canonical_payload = ? WHERE event_type = 'progress_reported'",
            (sqlite3.Binary(b"{}"),),
        )

    with pytest.raises(RunControlStoreError, match="digest"):
        store.events_since()


def test_live_run_exports_standalone_online_backup(tmp_path: Path) -> None:
    store, lease_nonce = _running_store(tmp_path)
    store.append_progress(
        lease_nonce=lease_nonce,
        completed_epochs=1,
        total_epochs=3,
    )
    store.request_cancel()
    before = store.snapshot()

    bundle = export_training_run_snapshot(
        store.path,
        tmp_path / "exported-run",
    )

    exported = RunControlStore.open(bundle.database_path)
    exported_snapshot = exported.snapshot()
    manifest = json.loads(Path(bundle.manifest_path).read_text(encoding="utf-8"))
    assert exported_snapshot.run_revision == before.run_revision
    assert exported_snapshot.last_event_sequence == before.last_event_sequence
    assert exported_snapshot.last_command_sequence == before.last_command_sequence
    assert manifest["format"] == TRAINING_RUN_SNAPSHOT_FORMAT
    assert manifest["run_id"] == before.run_id
    assert manifest["database"]["content_sha256"] == bundle.database_digest
    assert not Path(bundle.database_path + "-wal").exists()
    assert not Path(bundle.database_path + "-shm").exists()

    store.append_progress(
        lease_nonce=lease_nonce,
        completed_epochs=2,
        total_epochs=3,
    )
    assert RunControlStore.open(bundle.database_path).snapshot() == exported_snapshot


def test_live_run_snapshot_retries_transient_windows_publish_denial(
    tmp_path: Path,
    monkeypatch,
) -> None:
    if snapshot_module.os.name != "nt":
        pytest.skip("Windows directory publication contract")
    store, _lease_nonce = _running_store(tmp_path)
    real_replace = snapshot_module.os.replace
    attempts = 0

    def transient_replace(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PermissionError(13, "synthetic Windows sharing denial")
        return real_replace(source, destination)

    monkeypatch.setattr(snapshot_module.os, "replace", transient_replace)

    bundle = export_training_run_snapshot(
        store.path,
        tmp_path / "exported-after-retry",
    )

    assert attempts == 2
    assert Path(bundle.manifest_path).is_file()


def test_run_snapshot_exports_digest_addressed_artifact_closure(
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifacts = ArtifactStore(artifact_root.resolve())
    media = artifacts.write_bytes(
        "datasets/media/sample.png",
        b"portable-image-evidence",
        media_type="image/png",
        file_ext="png",
    )
    media_manifest = artifacts.write_bytes(
        "datasets/versions/v1/media-manifest.jsonl",
        canonical_json_bytes(
            {
                "sample_id": "sample:test-001",
                "artifact_ref": media.artifact_ref,
                "content_sha256": media.content_sha256,
            }
        )
        + b"\n",
        media_type="application/x-ndjson",
        file_ext="jsonl",
    )
    dataset = artifacts.write_json(
        "datasets/versions/v1/manifest.json",
        {
            "format": "test.dataset-version.v1",
            "media_manifest_ref": media_manifest.artifact_ref,
            "media_manifest_digest": media_manifest.content_sha256,
        },
    )
    runtime_profile = artifacts.write_json(
        "experiments/runs/test-001/runtime-profile.json",
        {"format": "test.runtime-profile.v1"},
    )
    experiment = artifacts.write_json(
        "experiments/runs/test-001/experiment-spec.json",
        {
            "format": "test.experiment-spec.v1",
            "dataset_version_ref": dataset.artifact_ref,
            "dataset_version_digest": dataset.content_sha256,
            "backend": {
                "runtime_profile_artifact_ref": runtime_profile.artifact_ref,
                "runtime_profile_digest": runtime_profile.content_sha256,
            },
        },
    )
    store = RunControlStore.create(
        tmp_path / "control.sqlite3",
        run_id="run:test-001",
        experiment_id="experiment:test-001",
        spec_ref=experiment.artifact_ref,
        spec_digest=experiment.content_sha256,
        attempt_id="attempt:test-001",
    )

    bundle = export_training_run_snapshot(
        store.path,
        tmp_path / "portable-run",
        artifact_root=artifact_root,
    )

    expected = {
        experiment.artifact_ref: experiment.content_sha256,
        dataset.artifact_ref: dataset.content_sha256,
        media_manifest.artifact_ref: media_manifest.content_sha256,
        media.artifact_ref: media.content_sha256,
        runtime_profile.artifact_ref: runtime_profile.content_sha256,
    }
    assert {
        item.artifact_ref: item.content_sha256 for item in bundle.artifacts
    } == expected
    for artifact_ref in expected:
        assert (Path(bundle.directory) / "artifacts" / artifact_ref).is_file()
    manifest = json.loads(Path(bundle.manifest_path).read_text(encoding="utf-8"))
    assert {
        item["artifact_ref"]: item["content_sha256"] for item in manifest["artifacts"]
    } == expected
    assert not (Path(bundle.directory) / ".screph-locks").exists()


def test_run_control_records_failure_before_supervisor_activation(
    tmp_path: Path,
) -> None:
    store = RunControlStore.create(
        tmp_path / "control.sqlite3",
        run_id="run:test-001",
        experiment_id="experiment:test-001",
        spec_ref="experiments/runs/test-001/experiment-spec.json",
        spec_digest=_DIGEST,
        attempt_id="attempt:test-001",
    )

    snapshot = store.fail_before_activation(
        expected_snapshot=store.snapshot(),
        failure_code="training.worker_failed",
        reconciler_lease_nonce="lease:reconcile:test-001",
        owner_id="reconciler:test-001",
    )

    assert snapshot.run_state is RunState.FAILED
    assert snapshot.attempt_state is AttemptState.FAILED
    assert [event["event_type"] for event in store.events_since()] == ["run_failed"]


def test_expired_missing_supervisor_becomes_resumable_new_attempt(
    tmp_path: Path,
) -> None:
    store, lease_nonce = _running_store(tmp_path)
    original = store.snapshot()
    pending_cancel = store.request_cancel()
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE leases SET expires_at = '2000-01-01T00:00:00Z' "
            "WHERE run_id = ? AND nonce = ?",
            (store.run_id, lease_nonce),
        )

    interrupted = interrupt_after_cleanup(
        store, lease_nonce, reconciler_nonce="lease:reconcile:test-001",
        checkpoint_ref="experiments/runs/test-001/checkpoints/last.pt",
        checkpoint_digest=_DIGEST, epoch=2,
    )

    assert interrupted.run_state is RunState.INTERRUPTED
    assert interrupted.attempt_state is AttemptState.INTERRUPTED
    assert interrupted.lease_nonce is None
    assert [event["event_type"] for event in store.events_since()[-2:]] == [
        "checkpoint_published",
        "run_interrupted",
    ]

    resumed = store.prepare_resume_attempt(
        attempt_id="attempt:test-002",
        checkpoint_ref="experiments/runs/test-001/checkpoints/last.pt",
        checkpoint_digest=_DIGEST,
    )
    assert resumed.run_state is RunState.QUEUED
    assert resumed.attempt_number == 2
    assert resumed.resume_checkpoint_ref.endswith("/last.pt")
    assert resumed.resume_checkpoint_digest == _DIGEST
    assert store.pending_commands() == ()

    store.activate_supervisor(
        ProcessIdentity(
            birth=WindowsProcessBirth(pid=5432, process_create_time=1787479300.25),
            launch_nonce="launch:test-002",
            attempt_id="attempt:test-002",
        ),
        lease_nonce="lease:test-002",
        owner_id="supervisor:test-002",
    )
    admit_execution(store, "lease:test-002")
    running = store.mark_training_started(lease_nonce="lease:test-002")

    assert running.run_state is RunState.RUNNING
    assert running.attempt_number == 2
    assert pending_cancel.command_id not in {
        command.command_id for command in store.pending_commands()
    }


def _unactivated_store(path: Path) -> RunControlStore:
    return RunControlStore.create(
        path, run_id="run:identity", experiment_id="experiment:identity",
        spec_ref="experiments/identity.json", spec_digest=_DIGEST, attempt_id="attempt:identity",
    )


def _platform_identity(platform: str, *, pid: int = 4321, attempt_id="attempt:identity", launch_nonce="launch:identity"):
    birth = (
        WindowsProcessBirth(pid, 1787479200.125)
        if platform == "windows"
        else LinuxProcessBirth(pid, 12345 + pid, "1" * 32, "2" * 32, 789)
    )
    return ProcessIdentity(birth, launch_nonce, attempt_id)


@pytest.mark.parametrize("platform", ["windows", "linux"])
@pytest.mark.parametrize("substitution", ["digest", "attempt", "nonce"])
def test_store_rejects_process_identity_digest_or_binding_substitution(tmp_path, platform, substitution):
    store = _unactivated_store(tmp_path / "control.sqlite3")
    identity = _platform_identity(platform)
    store.activate_supervisor(identity, lease_nonce="lease:identity", owner_id="supervisor:identity")
    document = identity.to_document()
    if substitution == "attempt":
        document["attempt_id"] = "attempt:stale"
    elif substitution == "nonce":
        document["launch_nonce"] = "launch:stale"
    else:
        document["birth"]["pid"] += 1
    encoded = canonical_json_bytes(document)
    digest = sha256_bytes(encoded) if substitution != "digest" else sha256_bytes(canonical_json_bytes(identity.to_document()))
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE attempts SET process_identity_payload = ?, process_identity_sha256 = ? WHERE attempt_id = ?",
            (sqlite3.Binary(encoded), digest, identity.attempt_id),
        )
    with pytest.raises(RunControlStoreError):
        store.snapshot()
    with pytest.raises(RunControlStoreError):
        RunControlStore.open(store.path)
    with pytest.raises(RunControlStoreError):
        store.mark_training_started(lease_nonce="lease:identity")


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_snapshot_preserves_platform_supervisor_and_worker_identity(tmp_path, platform):
    store = _unactivated_store(tmp_path / "control.sqlite3")
    supervisor, worker = _platform_identity(platform), _platform_identity(platform, pid=5432)
    store.record_supervisor_launch(supervisor)
    store.activate_supervisor(supervisor, lease_nonce="lease:identity", owner_id="supervisor:identity")
    activation = admit_execution(store, "lease:identity", worker=worker)
    store.record_execution_activation(activation, lease_nonce="lease:identity")
    store.mark_training_started(lease_nonce="lease:identity")
    bundle = export_training_run_snapshot(store.path, tmp_path / "exported")
    reopened = RunControlStore.open(bundle.database_path)
    assert reopened.snapshot().process_identity == supervisor
    assert reopened.snapshot().worker_identity == worker
    event = reopened.events_since()[0]
    assert event["schema_version"] == "2.0.0"
    assert event["payload"]["process_identity"] == {
        **supervisor.to_document(), "supervisor_version": "1.0.0",
    }
    assert json.loads(Path(bundle.manifest_path).read_text("utf-8"))["format"] == "screph.image-training-run-snapshot.v3"


@pytest.mark.parametrize("field", ["machine_id", "boot_id", "pid_namespace_inode", "platform", "attempt_id", "launch_nonce"])
def test_worker_binding_rejects_changed_process_environment_or_attempt(tmp_path, field):
    store = _unactivated_store(tmp_path / "control.sqlite3")
    supervisor = _platform_identity("linux")
    store.activate_supervisor(supervisor, lease_nonce="lease:identity", owner_id="supervisor:identity")
    document = _platform_identity("linux", pid=5432).to_document()
    if field == "platform":
        document["platform"] = "windows"
        document["birth"] = WindowsProcessBirth(5432, 1787479200.125).to_document()
    elif field in {"attempt_id", "launch_nonce"}:
        document[field] = "stale:identity"
    else:
        document["birth"][field] = 790 if field == "pid_namespace_inode" else "3" * 32
    admit_execution(store, "lease:identity", worker=_platform_identity("linux", pid=5432))
    before = store.snapshot()
    with pytest.raises(RunControlConflictError):
        store.record_execution_activation(activation_for_worker(store, ProcessIdentity.from_document(document)), lease_nonce="lease:identity")
    assert store.snapshot() == before


@pytest.mark.parametrize("version", [2, 3, 4])
def test_obsolete_schema_marker_is_rejected_without_repair(tmp_path, version):
    store = _unactivated_store(tmp_path / "control.sqlite3")
    with sqlite3.connect(store.path) as connection:
        connection.execute(f"PRAGMA user_version = {version}")
    with pytest.raises(RunControlSchemaError):
        RunControlStore.open(store.path)
    with pytest.raises(RunControlStoreError):
        store.snapshot()
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (version,)


@pytest.mark.parametrize("mutation", ["record", "activate"])
def test_pre_activation_failure_cannot_overwrite_new_identity_or_active_lease(tmp_path, mutation):
    store = _unactivated_store(tmp_path / "control.sqlite3")
    stale = store.snapshot()
    identity = _platform_identity("windows")
    if mutation == "record":
        current = store.record_supervisor_launch(identity)
    else:
        current = store.activate_supervisor(identity, lease_nonce="lease:identity", owner_id="supervisor:identity")
    events = store.events_since()
    with pytest.raises(RunControlConflictError):
        store.fail_before_activation(
            expected_snapshot=stale, failure_code="training.worker_failed",
            reconciler_lease_nonce="lease:reconciler", owner_id="reconciler:identity",
        )
    assert store.snapshot() == current
    assert store.events_since() == events


def test_pre_activation_failure_rejects_snapshot_from_another_store(tmp_path):
    store = _unactivated_store(tmp_path / "first.sqlite3")
    other = _unactivated_store(tmp_path / "second.sqlite3")
    before = store.snapshot()
    with pytest.raises(RunControlConflictError):
        store.fail_before_activation(
            expected_snapshot=other.snapshot(), failure_code="training.worker_failed",
            reconciler_lease_nonce="lease:reconciler", owner_id="reconciler:identity",
        )
    assert store.snapshot() == before


def test_stale_resume_abort_cannot_interrupt_the_next_attempt(tmp_path):
    store, lease = _running_store(tmp_path)
    identity = store.snapshot().process_identity
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE leases SET expires_at = '2000-01-01T00:00:00Z'")
    checkpoint_ref = "experiments/runs/test-001/checkpoints/last.pt"
    interrupt_after_cleanup(
        store, lease, reconciler_nonce="lease:reconcile:one", checkpoint_ref=checkpoint_ref,
        checkpoint_digest=_DIGEST, epoch=2,
    )
    stale = store.prepare_resume_attempt(
        attempt_id="attempt:two", checkpoint_ref=checkpoint_ref, checkpoint_digest=_DIGEST,
    )
    store.abort_resume_before_activation(
        expected_snapshot=stale, reconciler_lease_nonce="lease:reconcile:two", owner_id="reconciler:identity",
    )
    current = store.prepare_resume_attempt(
        attempt_id="attempt:three", checkpoint_ref=checkpoint_ref, checkpoint_digest=_DIGEST,
    )
    events = store.events_since()
    with pytest.raises(RunControlConflictError):
        store.abort_resume_before_activation(
            expected_snapshot=stale, reconciler_lease_nonce="lease:reconcile:three", owner_id="reconciler:identity",
        )
    assert store.snapshot() == current
    assert store.events_since() == events


def test_store_and_snapshot_connections_explicitly_restore_full_before_work(tmp_path, monkeypatch):
    import training_experiments.run_control.store as store_module

    original_connect = sqlite3.connect
    connections = []

    class ObservedConnection(store_module._ScopedConnection):
        configured_full = False

        def execute(self, statement, *args, **kwargs):
            if statement == "PRAGMA synchronous = FULL":
                self.configured_full = True
            if statement.startswith("BEGIN"):
                assert super().execute("PRAGMA synchronous").fetchone()[0] == 2
            return super().execute(statement, *args, **kwargs)

    def connect(*args, **kwargs):
        kwargs["factory"] = ObservedConnection
        connection = original_connect(*args, **kwargs)
        connection.execute("PRAGMA synchronous = OFF")
        connections.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    store = _unactivated_store(tmp_path / "control.sqlite3")
    store.activate_supervisor(
        _platform_identity("windows"), lease_nonce="lease:identity", owner_id="supervisor:identity",
    )
    export_training_run_snapshot(store.path, tmp_path / "exported")
    assert len(connections) > 5
    assert all(connection.configured_full is True for connection in connections)


def test_unconfirmed_full_synchronous_rejects_database_before_schema_write(tmp_path, monkeypatch):
    import training_experiments.run_control.store as store_module

    original_connect = sqlite3.connect

    class UnconfirmedConnection(store_module._ScopedConnection):
        def execute(self, statement, *args, **kwargs):
            if statement == "PRAGMA synchronous = FULL":
                return super().execute("SELECT 1")
            return super().execute(statement, *args, **kwargs)

    def connect(*args, **kwargs):
        kwargs["factory"] = UnconfirmedConnection
        connection = original_connect(*args, **kwargs)
        connection.execute("PRAGMA synchronous = OFF")
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(RunControlStoreError):
        _unactivated_store(tmp_path / "control.sqlite3")
    assert not list(tmp_path.iterdir())
