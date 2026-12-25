"""Linux birth observations never stand in for durable tree cleanup."""

from datetime import UTC, datetime, timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from screph_process.linux_process_identity import (
    LinuxProcessBirth,
    LinuxProcessBirthState,
)
from training_experiments.run_control import (
    ProcessIdentity,
    RunControlStore,
    RunState,
    WindowsProcessBirth,
)
from training_experiments.run_control import recovery, supervisor


def _birth():
    return LinuxProcessBirth(
        pid=4301, start_ticks=48002, machine_id="1" * 32,
        boot_id="2" * 32, pid_namespace_inode=4026531836,
    )


def _run(tmp_path, *, activated):
    store = RunControlStore.create(
        tmp_path / "control.sqlite3", run_id="run:linux",
        experiment_id="experiment:linux", spec_ref="experiments/linux/spec.json",
        spec_digest="sha256:" + "3" * 64, attempt_id="attempt:linux",
    )
    identity = ProcessIdentity(
        birth=_birth(), launch_nonce="launch:linux", attempt_id="attempt:linux",
    )
    lease = "lease:linux"
    if activated:
        store.activate_supervisor(identity, lease_nonce=lease, owner_id="supervisor:linux")
        with sqlite3.connect(store.path) as connection:
            connection.execute("UPDATE leases SET expires_at = '2000-01-01T00:00:00Z'")
    else:
        store.record_supervisor_launch(identity)
    snapshot = store.snapshot()
    spec = SimpleNamespace(
        attempt_id=identity.attempt_id, launch_nonce=identity.launch_nonce,
        lease_nonce=lease, publication=SimpleNamespace(
            run_id=snapshot.run_id, experiment_spec_ref=snapshot.spec_ref,
            experiment_spec_digest=snapshot.spec_digest,
        ),
    )
    return store, identity, spec


def _forbidden(*_args, **_kwargs):
    raise AssertionError("Linux recovery must not acquire PID signalling or publication authority")


@pytest.mark.parametrize("state, expected", [
    (LinuxProcessBirthState.MATCHED, "active"),
    (LinuxProcessBirthState.ABSENT, "supervisor_unreachable"),
    (LinuxProcessBirthState.UNKNOWN, "supervisor_unreachable"),
])
def test_expired_linux_lease_needs_containment_proof(tmp_path, monkeypatch, state, expected):
    store, identity, spec = _run(tmp_path, activated=True)
    before = store.snapshot()
    observed = []

    def probe(birth):
        observed.append(birth)
        return SimpleNamespace(state=state)

    monkeypatch.setattr("screph_process.linux_process_identity.probe_process_birth", probe)
    monkeypatch.setattr(recovery, "psutil", SimpleNamespace(Process=_forbidden))
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)
    monkeypatch.setattr(store, "claim_reconciliation", _forbidden)
    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == expected
    assert result.checkpoint is None
    assert observed == [identity.birth]
    assert store.snapshot() == before


@pytest.mark.parametrize("elapsed, expected", [(1, "awaiting_activation"), (31, "supervisor_unreachable")])
def test_unactivated_matching_linux_process_is_never_stopped_by_pid(
    tmp_path, monkeypatch, elapsed, expected,
):
    store, identity, spec = _run(tmp_path, activated=False)
    before = store.snapshot()
    monkeypatch.setattr(
        "screph_process.linux_process_identity.probe_process_birth",
        lambda birth: SimpleNamespace(state=LinuxProcessBirthState.MATCHED),
    )
    monkeypatch.setattr(recovery, "psutil", SimpleNamespace(Process=_forbidden))
    created = datetime.fromisoformat(before.attempt_created_at.replace("Z", "+00:00"))
    result = recovery.reconcile_expired_supervisor(
        store, spec, now=created + timedelta(seconds=elapsed),
    )

    assert result.status == expected
    assert store.snapshot() == before


def test_absent_unactivated_linux_process_can_fail_before_any_lease(tmp_path, monkeypatch):
    store, _identity, spec = _run(tmp_path, activated=False)
    monkeypatch.setattr(
        "screph_process.linux_process_identity.probe_process_birth",
        lambda birth: SimpleNamespace(state=LinuxProcessBirthState.ABSENT),
    )
    monkeypatch.setattr(recovery, "psutil", SimpleNamespace(Process=_forbidden))
    result = recovery.reconcile_expired_supervisor(store, spec, now=datetime.now(UTC))

    assert result.status == "terminal"
    assert result.snapshot.run_state is RunState.FAILED
    assert result.snapshot.lease_nonce is None


def test_windows_snapshot_is_not_process_authority_on_posix(monkeypatch):
    identity = ProcessIdentity(
        birth=WindowsProcessBirth(pid=4301, process_create_time=1000.5),
        launch_nonce="launch:windows", attempt_id="attempt:windows",
    )
    monkeypatch.setattr(recovery, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(recovery, "psutil", SimpleNamespace(Process=_forbidden))

    assert recovery._exact_process(identity) == ("unreachable", None)


def test_supervisor_records_native_linux_birth_without_psutil_time(monkeypatch):
    birth = _birth()
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(supervisor, "psutil", SimpleNamespace(Process=_forbidden))
    monkeypatch.setattr(
        "screph_process.linux_process_identity.capture_current_process_birth", lambda: birth,
    )
    identity = supervisor._supervisor_identity(
        SimpleNamespace(launch_nonce="launch:linux", attempt_id="attempt:linux"),
    )

    assert identity.birth == birth
    assert identity.pid == birth.pid


def test_supervisor_records_explicit_windows_birth(monkeypatch):
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(supervisor, "os", SimpleNamespace(name="nt", getpid=lambda: 4301))
    monkeypatch.setattr(
        supervisor, "psutil", SimpleNamespace(Process=lambda pid: SimpleNamespace(create_time=lambda: 1000.5)),
    )
    monkeypatch.setattr("screph_process.linux_process_identity.capture_current_process_birth", _forbidden)
    identity = supervisor._supervisor_identity(
        SimpleNamespace(launch_nonce="launch:windows", attempt_id="attempt:windows"),
    )

    assert identity.birth == WindowsProcessBirth(pid=4301, process_create_time=1000.5)


def test_supervisor_rejects_unsupported_process_identity_platform(monkeypatch):
    monkeypatch.setattr(supervisor, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(supervisor, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(supervisor, "psutil", SimpleNamespace(Process=_forbidden))

    with pytest.raises(supervisor.TrainingSupervisorError, match="unsupported"):
        supervisor._supervisor_identity(
            SimpleNamespace(launch_nonce="launch:other", attempt_id="attempt:other"),
        )
