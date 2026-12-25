"""Training uses exact platform target receipts and retains failed owners."""
from dataclasses import replace
import io
import threading
from types import SimpleNamespace

import pytest

from screph_process.linux_process_identity import LinuxProcessBirth
from screph_process.linux_scope_contracts import (
    LinuxScopeTargetIdentity, LinuxScopeTargetExitReceipt, LinuxScopeTargetStatus,
)
from screph_process.windows_process_tree_contracts import (
    WindowsProcessBirth as NativeWindowsBirth, WindowsProcessTreeIdentity,
    WindowsProcessTreeTargetStatus,
)
from training_experiments.run_control.contracts import ProcessIdentity, WindowsProcessBirth
from training_experiments.run_control import worker_process as module


LINUX_TARGET = LinuxScopeTargetIdentity(321, 432, "a" * 32)
WINDOWS_TARGET = WindowsProcessTreeIdentity(
    NativeWindowsBirth(321, 116444748000000000), "a" * 32, "b" * 32,
)


class Owner:
    def __init__(self, platform):
        self.platform = platform
        self.stdin, self.stdout = io.BytesIO(), io.BytesIO()
        self.process = SimpleNamespace(stdin=self.stdin, stdout=self.stdout, returncode=0)
        self.target_status = (LinuxScopeTargetStatus(LINUX_TARGET) if platform == "linux"
                              else WindowsProcessTreeTargetStatus(WINDOWS_TARGET))
        self.released = False
        self.cancelled = False
        self.activated = False
        self.finish_results = [True]
        self.calls = []

    def start(self, command, **kwargs):
        self.calls.append((command, kwargs["cwd"], kwargs["env"], kwargs["stderr"]))
        kwargs["before_activate"]("owned-containment")
        if self.cancelled:
            raise RuntimeError("cancelled before activation")
        self.activated = True

    def request_stop(self):
        self.cancelled = True

    def signal_stop(self):
        self.calls.append("stop")

    def poll_target_status(self):
        return self.target_status

    def finish(self, **kwargs):
        self.calls.append(kwargs)
        result = self.finish_results.pop(0)
        if result is True:
            self.released = True
        return result


def facade(monkeypatch, platform="linux"):
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux" if platform == "linux" else "win32"))
    birth = (LinuxProcessBirth(12, 23, "c" * 32, "d" * 32, 456) if platform == "linux"
             else WindowsProcessBirth(12, 500))
    identity = ProcessIdentity(birth, "launch:domain", "attempt:one")
    owner = Owner(platform)
    worker = module.TrainingWorkerProcess(identity, owner_factory=lambda: owner)
    return worker, owner


def start(worker, callback=lambda identity: None):
    worker.start(["/selected/python", "-m", "selected.worker"], cwd="/run", env={"A": "B"},
                 stderr="borrowed-log", before_activate=callback)


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_selected_command_admission_and_birth_use_one_original_owner(monkeypatch, platform):
    worker, owner = facade(monkeypatch, platform)
    admitted = []
    start(worker, admitted.append)
    assert owner.calls == [(["/selected/python", "-m", "selected.worker"], "/run", {"A": "B"}, "borrowed-log")]
    assert admitted == ["owned-containment"]
    assert owner.activated
    observed = worker.worker_identity()
    assert observed.pid == 321 and observed.launch_nonce == "launch:domain"
    if platform == "linux":
        assert observed.birth == LinuxProcessBirth(321, 432, "c" * 32, "d" * 32, 456)
    else:
        assert observed.birth.process_create_time == 1200.0
    assert worker.stdin is owner.stdin and worker.stdout is owner.stdout


def test_guardian_zero_exit_is_not_a_target_receipt(monkeypatch):
    worker, owner = facade(monkeypatch)
    start(worker)
    assert owner.process.returncode == 0
    assert worker.poll() is None
    owner.target_status = LinuxScopeTargetStatus(
        LINUX_TARGET, LinuxScopeTargetExitReceipt(LINUX_TARGET, exit_code=7),
    )
    assert worker.poll() == 7


@pytest.mark.parametrize("fault", ["error", "identity", "receipt"])
def test_inconsistent_target_status_never_becomes_completion(monkeypatch, fault):
    worker, owner = facade(monkeypatch)
    start(worker)
    other = replace(LINUX_TARGET, pid=999)
    owner.target_status = LinuxScopeTargetStatus(
        other if fault == "identity" else LINUX_TARGET,
        LinuxScopeTargetExitReceipt(other if fault == "receipt" else LINUX_TARGET, exit_code=0),
        "target_status_unknown" if fault == "error" else None,
    )
    with pytest.raises(module.TrainingWorkerProcessError):
        worker.poll()


def test_failed_persistence_retains_native_owner_for_explicit_cleanup_retry(monkeypatch):
    worker, owner = facade(monkeypatch)
    owner.finish_results = [False, True]
    def refuse(identity):
        raise OSError("commit failed")
    with pytest.raises(OSError, match="commit failed"):
        start(worker, refuse)
    assert not owner.activated
    assert worker.finish(timeout=1) is False
    assert not worker.cleanup_complete
    assert worker._owner is owner
    assert worker.finish(timeout=1) is True
    assert worker._owner is owner


def test_cancel_before_start_never_constructs_a_native_owner(monkeypatch):
    worker, owner = facade(monkeypatch)
    worker.request_stop()
    with pytest.raises(module.TrainingWorkerProcessError, match="activation_cancelled"):
        start(worker)
    assert worker._owner is None and not owner.calls
    assert worker.finish(timeout=1) is True


def test_cleanup_during_factory_cannot_publish_false_completion(monkeypatch):
    worker, owner = facade(monkeypatch)
    entered, release = threading.Event(), threading.Event()
    errors = []
    def factory():
        entered.set()
        assert release.wait(3)
        return owner
    def launch():
        try:
            start(worker)
        except Exception as error:
            errors.append(error)
    worker._factory = factory
    thread = threading.Thread(target=launch)
    thread.start()
    try:
        assert entered.wait(3)
        assert worker.finish(timeout=1) is False
        assert worker.cleanup_complete is False
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    assert len(errors) == 1
    assert not owner.activated and not owner.calls
    assert worker._owner is owner
    assert worker.finish(timeout=1) is True


def test_cancel_during_persistence_does_not_activate(monkeypatch):
    worker, owner = facade(monkeypatch)
    with pytest.raises(RuntimeError, match="cancelled before activation"):
        start(worker, lambda identity: worker.request_stop())
    assert not owner.activated
    assert worker.finish(timeout=1) is True


def test_truthy_cleanup_result_is_not_exact_proof(monkeypatch):
    worker, owner = facade(monkeypatch)
    start(worker)
    owner.finish_results = [1]
    owner.released = True
    assert worker.finish(timeout=1) is False


def test_foreign_platform_identity_cannot_select_a_native_fallback(monkeypatch):
    worker, owner = facade(monkeypatch)
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(module.TrainingWorkerProcessError, match="platform_unsupported"):
        start(worker)
    assert worker._owner is None and not owner.calls


def test_linux_stop_intent_never_waits_for_native_owner_or_signals(monkeypatch):
    from screph_process.linux_scope import LinuxScopeProcessOwner
    owner = LinuxScopeProcessOwner()
    class ForbiddenLock:
        def __enter__(self):
            pytest.fail("stop intent must not acquire the native owner lock")
    owner._lock = ForbiddenLock()
    monkeypatch.setattr(owner, "_signal_group", lambda: pytest.fail("stop intent must not signal"))
    owner.request_stop()
    assert owner._stop_requested.is_set()


def test_linux_borrowed_binary_stderr_survives_early_native_rejection(tmp_path, monkeypatch):
    from screph_process import linux_scope
    admitted = []
    def native_boundary():
        admitted.append(True)
        raise linux_scope.LinuxScopeError("probe_only")
    monkeypatch.setattr(linux_scope, "require_linux_session_support", native_boundary)
    with (tmp_path / "stderr.log").open("wb") as stream:
        owner = linux_scope.LinuxScopeProcessOwner()
        with pytest.raises(linux_scope.LinuxScopeError):
            owner.start(["/selected/python"], cwd="/run", env={}, stderr=stream)
        assert admitted == [True]
        assert not stream.closed


@pytest.mark.parametrize("stream", [io.BytesIO(), io.StringIO()])
def test_linux_non_file_stderr_is_rejected_before_native_work(monkeypatch, stream):
    from screph_process import linux_scope
    monkeypatch.setattr(linux_scope, "require_linux_session_support", lambda: pytest.fail("invalid stderr reached native work"))
    with pytest.raises(linux_scope.LinuxScopeError, match="scope_stderr_invalid"):
        linux_scope.LinuxScopeProcessOwner().start(["/selected/python"], cwd="/run", env={}, stderr=stream)
