"""Destination authority with fake install children and real temporary OS locks."""
from dataclasses import replace
import errno
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from runtime.dependencies import destination_lease as module
from runtime.dependencies.destination_lease import DestinationMutationLease
from runtime.dependencies.install_log import RuntimeDependencyInstallLog
from runtime.dependencies.assets import RuntimeManagedAssetSpec
from runtime.dependencies.install_process import InstallProcessError
from runtime.dependencies.installer import RuntimeDependencyInstaller
from runtime.dependencies.state_store import RuntimeDependencySnapshot
from test_runtime_install_authority import operation
from test_runtime_install_operation import setup_package


@pytest.fixture
def leases():
    owners = []

    def create(root):
        owner = DestinationMutationLease(root)
        owners.append(owner)
        return owner

    yield create
    for owner in reversed(owners):
        assert owner.release() is True


def test_same_root_excludes_other_instances_but_distinct_roots_do_not(tmp_path, leases):
    first = leases(tmp_path).acquire()
    other = leases(tmp_path)
    with pytest.raises(InstallProcessError, match="install_destination_busy"):
        other.acquire()
    assert leases(tmp_path / "independent").acquire().is_held
    assert first.is_held
    assert first.release()
    assert first.path.exists()  # Never unlink the shared coordination inode.
    assert leases(tmp_path).acquire().is_held


@pytest.mark.skipif(os.name != "nt", reason="Windows native sharing/pinned-chain contract")
def test_windows_root_parent_and_lock_cannot_be_replaced_while_held(tmp_path, leases):
    root = tmp_path / "data"
    root.mkdir()
    lease = leases(root).acquire()
    for source in (root, lease.directory, tmp_path):
        with pytest.raises(OSError):
            source.rename(source.with_name(source.name + "-replaced"))
    with pytest.raises(OSError):
        lease.path.unlink()
    lease.revalidate()


def test_existing_foreign_hardlink_is_rejected(tmp_path, leases):
    first = leases(tmp_path).acquire()
    assert first.release()
    os.link(first.path, tmp_path / "foreign-link")
    with pytest.raises(InstallProcessError, match="install_destination_lease_changed"):
        leases(tmp_path).acquire()


@pytest.mark.skipif(os.name == "nt", reason="POSIX cooperating-writer replacement detection")
def test_posix_known_root_and_coordination_replacement_refuse_revalidation(tmp_path, leases):
    root = tmp_path / "data"
    root.mkdir()
    owner = leases(root).acquire()
    root.rename(tmp_path / "previous")
    root.mkdir()
    with pytest.raises(InstallProcessError, match="install_destination_changed"):
        owner.revalidate()


@pytest.mark.skipif(os.name != "nt", reason="Windows native BOOL close contract")
def test_failed_native_close_retains_original_gate_for_retry(tmp_path, monkeypatch, leases):
    owner = leases(tmp_path).acquire()
    native_close = module._close_handle
    with monkeypatch.context() as scoped:
        scoped.setattr(module, "_close_handle", lambda handle: False if handle == owner._file else native_close(handle))
        assert owner.release() is False
        assert owner.is_held
        with pytest.raises(InstallProcessError, match="install_destination_busy"):
            leases(tmp_path).acquire()
    assert owner.release()
    assert leases(tmp_path).acquire().is_held


@pytest.mark.parametrize("host", ["posix", "nt"])
def test_ambiguous_close_is_sticky_and_never_retries_native_number(monkeypatch, host):
    # Synthetic native numbers: no leaked real handle/fd in this failure proof.
    owner = DestinationMutationLease(Path.cwd())
    owner._directories = [(Path.cwd(), 42, (1, 2))]
    owner._file = 43
    owner._held = True
    calls = []

    def failed_close(native):
        calls.append(native)
        raise OSError(errno.EBADF, "injected post-close uncertainty")

    with monkeypatch.context() as scoped:
        scoped.setattr(module, "os", SimpleNamespace(name=host, close=failed_close))
        scoped.setattr(module, "_close_handle", failed_close, raising=False)
        assert owner.release() is False
        assert owner.release() is False
    assert calls == [42]
    assert owner._file == 43 and owner.is_held


def test_native_other_process_busy_then_admitted_after_original_release(tmp_path, leases):
    owner = leases(tmp_path).acquire()
    code = """
import sys
from runtime.dependencies.destination_lease import DestinationMutationLease
from runtime.dependencies.install_process import InstallProcessError
owner=DestinationMutationLease(sys.argv[1])
try:
    owner.acquire()
except InstallProcessError as error:
    print(error.code)
else:
    print('admitted')
finally:
    if owner.release() is not True:
        raise RuntimeError('native cleanup incomplete')
"""

    def child():
        completed = subprocess.run([sys.executable, "-I", "-c",
                                    "import sys;sys.path.insert(0,sys.argv.pop(1));" + code,
                                    str(Path.cwd()), str(tmp_path)],
                                   capture_output=True, text=True, timeout=15)
        assert completed.returncode == 0, completed.stderr
        return completed.stdout.strip()

    assert child() == "install_destination_busy"
    assert owner.release()
    assert child() == "admitted"


@pytest.fixture
def package(tmp_path, monkeypatch):
    monkeypatch.setattr("screph_process.platform_support.current_platform", lambda: "windows")
    return setup_package(tmp_path, monkeypatch)


def another(installer, tmp_path):
    return RuntimeDependencyInstaller(manifest=installer.manifest,
                                     log=RuntimeDependencyInstallLog(tmp_path / "second.log"))


def test_two_installer_dispatches_and_remove_contend_before_effects(package, tmp_path, monkeypatch):
    first, target, states = package
    second = another(first, tmp_path)
    entered, finish = threading.Event(), threading.Event()
    venv = Path(target.target_path).parent.parent
    venv.mkdir()
    marker = venv / "keep"
    marker.write_bytes(b"owned fixture")

    def dispatch(command):
        if command[1:4] == ("-I", "-m", "venv"):
            entered.set()
            assert finish.wait(5)

    original, commands, _ = operation(first, target, states, dispatch=dispatch)
    outcomes, failures = [], []

    def execute():
        try:
            outcomes.append(original.run())
        except BaseException as error:
            failures.append(error)

    worker = threading.Thread(target=execute)
    worker.start()
    try:
        assert entered.wait(5)
        monkeypatch.setattr(second, "validate_target_payloads", lambda *args: pytest.fail("busy preflight effect"))
        blocked, other_commands, probes = operation(second, target, states)
        assert blocked.run().result.code == "install_destination_busy"
        assert other_commands == probes == []
        # Same Installer contention must not clear or replace the first pointer.
        same, same_commands, _ = operation(first, target, states)
        assert same.run().result.code == "install_destination_busy"
        assert first._operation is original and same_commands == []
        with pytest.raises(InstallProcessError, match="install_operation_wrong_thread"):
            original.command(("foreign dispatch",), cwd=tmp_path)
        removed = second.remove_targets((target,), snapshot=RuntimeDependencySnapshot(tuple(states.values())))
        assert removed.code == "install_destination_busy" and marker.exists()
    finally:
        finish.set()
        worker.join(7)
    assert not worker.is_alive() and not failures
    assert outcomes[0].result.ok and outcomes[0].cleanup_complete
    assert commands[0][1:4] == ("-I", "-m", "venv")
    assert commands[1][1:5] == ("-I", "-m", "pip", "install")
    assert first._operation is None


def test_pending_child_and_lock_cleanup_keep_destination_and_installer(package, tmp_path):
    first, target, states = package
    second = another(first, tmp_path)
    owner, _, _ = operation(first, target, states, clean=False)
    assert not owner.run().cleanup_complete
    assert first._operation is owner
    blocked, _, _ = operation(second, target, states)
    assert blocked.run().result.code == "install_destination_busy"
    assert owner.finish_cleanup()
    assert first._operation is None
    assert not owner.outcome().result.ok
    successor, _, _ = operation(second, target, states)
    assert successor.run().result.ok


@pytest.mark.parametrize("moment", ["before", "after"])
def test_cancel_around_acquire_dispatches_nothing(package, monkeypatch, moment):
    installer, target, states = package
    owner, commands, probes = operation(installer, target, states)
    if moment == "before":
        owner.request_stop()
    else:
        acquire = DestinationMutationLease.acquire

        def cancel(self):
            result = acquire(self)
            owner.request_stop()
            return result

        monkeypatch.setattr(DestinationMutationLease, "acquire", cancel)
    outcome = owner.run()
    assert outcome.cleanup_complete and outcome.result.code == "install_cancelled"
    assert commands == probes == [] and installer._operation is None


def test_remove_cleanup_failure_retains_same_operation_and_busy_gate(package, tmp_path, monkeypatch):
    installer, target, states = package
    second = another(installer, tmp_path)
    snapshot = RuntimeDependencySnapshot(tuple(states.values()))
    release = DestinationMutationLease.release
    with monkeypatch.context() as scoped:
        scoped.setattr(DestinationMutationLease, "release", lambda self: False)
        with pytest.raises(InstallProcessError, match="install_cleanup_pending") as caught:
            installer.remove_targets((target,), snapshot=snapshot)
        owner = caught.value.operation
        assert installer._operation is owner and not owner.cleanup_complete
    blocked, _, _ = operation(second, target, states)
    assert blocked.run().result.code == "install_destination_busy"
    assert owner.finish_cleanup()
    assert owner.outcome().result.code == "removed" and installer._operation is None
    assert release is DestinationMutationLease.release


def test_runtime_root_provider_retarget_is_rejected_before_preflight(package, tmp_path, monkeypatch):
    installer, target, states = package
    selected = [tmp_path]
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: selected[0])
    write = installer.log.write

    def retarget(text):
        write(text)
        if text.startswith("Targets:"):
            selected[0] = tmp_path / "other-root"

    monkeypatch.setattr(installer.log, "write", retarget)
    monkeypatch.setattr(installer, "validate_target_payloads", lambda *a: pytest.fail("retargeted preflight"))
    owner, commands, probes = operation(installer, target, states)
    result = owner.run()
    assert result.cleanup_complete and result.result.code == "install_destination_changed"
    assert commands == probes == []


def test_declared_root_alias_retarget_is_rejected(tmp_path, monkeypatch, leases):
    alias = tmp_path / "alias"
    destination = [tmp_path]
    native_resolve = Path.resolve

    def resolve(path, *args, **kwargs):
        return destination[0] if path == alias else native_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    owner = leases(alias).acquire()
    destination[0] = tmp_path / "other"
    with pytest.raises(InstallProcessError, match="install_destination_changed"):
        owner.revalidate()


def test_changed_installer_owner_does_not_release_original_destination(package, tmp_path):
    installer, target, states = package
    owner, _, _ = operation(installer, target, states, clean=False)
    assert not owner.run().cleanup_complete
    installer._operation = object()  # Unexpected corruption must fail closed.
    try:
        assert not owner.finish_cleanup()
        assert owner.cleanup_error_code == "install_operation_owner_changed"
        contender, _, _ = operation(another(installer, tmp_path), target, states)
        assert contender.run().result.code == "install_destination_busy"
    finally:
        installer._operation = owner
        assert owner.finish_cleanup()


def test_throwing_child_cleanup_keeps_live_same_worker_for_explicit_retry(package, monkeypatch):
    installer, target, states = package
    owner, _, _ = operation(installer, target, states, clean=False)
    constructed = owner._process_factory
    failed = threading.Event()
    finished = threading.Event()
    attempts, results, errors = [], [], []

    def factory(*args, **kwargs):
        child = constructed(*args, **kwargs)
        native_finish = child.finish_cleanup

        def cleanup():
            attempts.append(threading.get_ident())
            if len(attempts) == 1:
                failed.set()
                raise OSError("injected native cleanup observation failure")
            return native_finish()

        child.finish_cleanup = cleanup
        return child

    monkeypatch.setattr(owner, "_process_factory", factory)

    def run():
        try:
            results.append(owner.run(wait_for_cleanup=True))
        except BaseException as error:
            errors.append(error)
        finally:
            finished.set()

    worker = threading.Thread(target=run)
    worker.start()
    try:
        # First retry can be requested before the worker reaches its wait.
        owner.retry_cleanup()
        assert failed.wait(5)
        assert not finished.is_set() and installer._operation is owner
        owner.retry_cleanup()
        assert finished.wait(5)
    finally:
        owner.retry_cleanup()
        worker.join(7)
    assert not worker.is_alive() and not errors
    assert results[0].cleanup_complete and not results[0].result.ok
    assert len(attempts) == 2 and len(set(attempts)) == 1
    assert attempts[0] != threading.get_ident() and installer._operation is None


def test_path_cleanup_failure_keeps_gate_until_original_owner_retry(package, tmp_path):
    installer, target, states = package
    cleanup_allowed = [False]

    def cleanup(_path):
        if not cleanup_allowed[0]:
            raise OSError("injected owned staging cleanup failure")

    def dispatch(command):
        if command[1:4] == ("-I", "-m", "venv"):
            owner.retain_path(tmp_path / "synthetic-owned-stage", cleanup=cleanup)

    owner, _, _ = operation(installer, target, states, dispatch=dispatch)
    try:
        assert not owner.run().cleanup_complete
        assert owner.cleanup_error_code == "install_lease_cleanup_incomplete"
        contender, _, _ = operation(another(installer, tmp_path), target, states)
        assert contender.run().result.code == "install_destination_busy"
    finally:
        cleanup_allowed[0] = True
        assert owner.finish_cleanup()
    assert owner.outcome().result.ok and installer._operation is None


def test_cancel_from_remove_log_preserves_target(package, tmp_path, monkeypatch):
    installer, target, states = package
    venv = Path(target.target_path).parent.parent
    venv.mkdir()
    marker = venv / "keep"
    marker.write_text("fixture")
    owner = installer.create_remove_operation((target,), snapshot=RuntimeDependencySnapshot(tuple(states.values())))
    write = installer.log.write

    def cancel(text):
        write(text)
        if "] removing " in text:
            owner.request_stop()

    monkeypatch.setattr(installer.log, "write", cancel)
    outcome = owner.run()
    assert outcome.cleanup_complete and outcome.result.code == "install_cancelled"
    assert marker.exists() and installer._operation is None


def test_non_python_path_guard_rejects_runtime_root_retarget(package, tmp_path, monkeypatch):
    installer, target, states = package
    selected = [tmp_path]
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: selected[0])
    owner, _, _ = operation(installer, target, states, clean=False)
    assert not owner.run().cleanup_complete
    selected[0] = tmp_path / "other-root"
    selected[0].mkdir()
    foreign = selected[0] / "foreign-publication"
    foreign.write_text("preserve")
    try:
        with pytest.raises(InstallProcessError, match="install_destination_changed"):
            installer._remove_path(foreign)
        assert foreign.read_text() == "preserve"
    finally:
        selected[0] = tmp_path
        assert owner.finish_cleanup()


def test_cancelled_cleanup_still_removes_original_owned_staging(package, tmp_path):
    installer, target, states = package
    owner, _, _ = operation(installer, target, states, clean=False)
    assert not owner.run().cleanup_complete
    staging = tmp_path / "owned-staging"
    staging.mkdir()
    (staging / "fixture").write_text("owned")
    owner.retain_path(staging)
    owner.request_stop()
    assert owner.finish_cleanup()
    assert not staging.exists() and installer._operation is None


@pytest.mark.parametrize("retarget_at", ["log", "fsync"])
def test_file_asset_revalidates_after_callback_and_io_without_losing_staging_owner(
    package, tmp_path, monkeypatch, retarget_at,
):
    installer, target, states = package
    source = tmp_path / "source.bin"
    source.write_bytes(b"new data")
    destination = tmp_path / "assets" / "data.bin"
    destination.parent.mkdir()
    destination.write_bytes(b"previous")
    selected = [tmp_path]
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: selected[0])
    monkeypatch.setattr("runtime.dependencies.assets.get_runtime_file", lambda *p: selected[0].joinpath(*p))
    monkeypatch.setattr("runtime.dependencies.assets.get_resource_file", lambda *p: tmp_path.joinpath(*p))
    spec = RuntimeManagedAssetSpec("fixture", target.component_id, "Fixture", "file", source.name,
        hashlib.sha256(source.read_bytes()).hexdigest(), source.stat().st_size,
        (source.name,), ("assets", "data.bin"))
    target = replace(target, requirement=replace(target.requirement,
        wheelhouse_path_parts=(), lockfile_path_parts=(), managed_assets=(spec,)))
    monkeypatch.setattr(installer, "_smoke_test_target", lambda *a, **k: None)
    if retarget_at == "log":
        write = installer.log.write

        def retarget(text):
            write(text)
            if "] copying asset " in text:
                selected[0] = tmp_path / "foreign-root"

        monkeypatch.setattr(installer.log, "write", retarget)
    else:
        native_fsync = os.fsync

        def retarget(fd):
            native_fsync(fd)
            selected[0] = tmp_path / "foreign-root"

        monkeypatch.setattr(os, "fsync", retarget)
    owner, commands, probes = operation(installer, target, states)
    result = owner.run()
    try:
        assert destination.read_bytes() == b"previous"
        assert not (selected[0] / "assets").exists()
        assert commands == probes == []
        if retarget_at == "fsync":
            assert not result.cleanup_complete and result.result is None
            assert list(destination.parent.glob(".f-*"))
            assert installer._operation is owner
        else:
            assert result.cleanup_complete and result.result.code == "install_destination_changed"
    finally:
        selected[0] = tmp_path
        assert owner.finish_cleanup()
    assert not list(destination.parent.glob(".f-*"))


@pytest.mark.parametrize("action", ["install", "remove"])
def test_codex_idle_release_callback_cannot_retarget_effect(package, tmp_path, monkeypatch, action):
    installer, target, states = package
    component = replace(installer.manifest.components[0], id="codex.runtime", packages=())
    installer.manifest = replace(installer.manifest, components=(component,))
    target = replace(target, component_id=component.id, requirement=replace(target.requirement,
        component_id=component.id, wheelhouse_path_parts=(), lockfile_path_parts=()))
    states = {component.id: replace(states["script.runtime"], id=component.id)}
    selected = [tmp_path]
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: selected[0])
    monkeypatch.setattr(installer, "validate_target_payloads", lambda *a: ())
    monkeypatch.setattr("runtime.dependencies.codex.runtime_root", lambda: selected[0] / "codex")
    monkeypatch.setattr("llm.core.chatgpt.release_idle_chatgpt_runtimes",
                        lambda: selected.__setitem__(0, tmp_path / "foreign-root"))
    monkeypatch.setattr("runtime.dependencies.codex." + action,
                        lambda: pytest.fail("Codex effect after root revocation"))
    if action == "install":
        owner = installer.create_install_operation((target,), component_states=states)
    else:
        owner = installer.create_remove_operation((target,), snapshot=RuntimeDependencySnapshot(tuple(states.values())))
    result = owner.run()
    assert result.cleanup_complete and result.result.code == "install_destination_changed"
