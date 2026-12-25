"""Synthetic destination/lock authority; never run Python, pip or a provider."""
from dataclasses import replace
from pathlib import Path

import pytest

from runtime.dependencies.install_locks import InstallHashLockSnapshot, SourceHashLock
from runtime.dependencies.install_operation import RuntimeDependencyInstallOperation
from runtime.dependencies.install_process import InstallProcessError, InstallProcessResult
from test_pack_interpreter import observation
from test_runtime_install_operation import Probe, setup_package


@pytest.fixture(autouse=True)
def windows_catalog(monkeypatch):
    monkeypatch.setattr("screph_process.platform_support.current_platform", lambda: "windows")


def operation(installer, target, states, *, clean=True, dispatch=None):
    commands, probes = [], []

    class Child:
        cleanup_complete = clean
        cleanup_error_code = None if clean else "install_tree_cleanup_incomplete"

        def __init__(self, command, **kwargs):
            self.command = command

        def run(self):
            commands.append(self.command)
            if dispatch:
                dispatch(self.command)
            return InstallProcessResult(0, b"", b"", False, None, self.cleanup_complete)

        def request_stop(self):
            pass

        def finish_cleanup(self):
            self.cleanup_complete = True
            self.cleanup_error_code = None
            return True

    owner = RuntimeDependencyInstallOperation(
        installer, (target,), states, process_factory=Child,
        probe_factory=lambda command, **kwargs: Probe(
            command, observations=[observation()], seen=probes, **kwargs))
    return owner, commands, probes


@pytest.mark.parametrize("defect,code", [
    ("foreign", "install_destination_outside_runtime"),
    ("mismatch", "install_destination_mismatch"),
    ("global", "install_destination_not_managed"),
    ("custom", "install_destination_not_managed"),
    ("disabled", "install_destination_not_managed"),
    ("layout", "install_destination_invalid"),
    ("relative", "install_destination_invalid"),
])
def test_rejected_destination_precedes_payload_cache_probe_and_command(tmp_path, monkeypatch, defect, code):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    state = states[target.component_id]
    if defect in {"global", "custom"}:
        state = replace(state, selected_source=defect)
    elif defect == "disabled":
        state = replace(state, enabled=False)
    else:
        path = {
            "foreign": tmp_path.parent / "foreign" / "Scripts" / "python.exe",
            "mismatch": tmp_path / "other" / "Scripts" / "python.exe",
            "layout": tmp_path / "venv" / "python.exe",
            "relative": Path("venv/Scripts/python.exe"),
        }[defect]
        state = replace(state, path=str(path), local_path=str(path))
        if defect != "mismatch":
            target = replace(target, target_path=str(path))
    states[target.component_id] = state
    monkeypatch.setattr(installer, "validate_target_payloads", lambda *a: pytest.fail("payload effect"))
    owner, commands, probes = operation(installer, target, states)
    result = owner.run()
    assert result.cleanup_complete and result.result.code == code
    assert commands == probes == []
    assert not (tmp_path / "runtime").exists()


@pytest.mark.parametrize("source", ["global", "custom"])
def test_external_base_python_is_source_for_managed_destination(tmp_path, monkeypatch, source):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    states["python.automation"] = replace(states["python.automation"], selected_source=source)
    owner, commands, probes = operation(installer, target, states)
    result = owner.run()
    assert result.cleanup_complete and result.result.ok
    assert commands[0][0] == states["python.automation"].path
    assert commands[0][1:4] == ("-I", "-m", "venv")
    assert commands[1][1:5] == ("-I", "-m", "pip", "install")
    assert len(probes) == 2
    assert not list((tmp_path / "runtime/dependencies/install_locks").iterdir())


def test_preflight_cannot_replace_accepted_destination_identity(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    venv = Path(target.target_path).parent.parent
    venv.mkdir()

    def inspect(_):
        venv.rename(venv.with_name("old-venv"))
        venv.mkdir()
        return ()

    monkeypatch.setattr(installer, "validate_target_payloads", inspect)
    owner, commands, probes = operation(installer, target, states)
    outcome = owner.run()
    assert outcome.result.code == "install_destination_changed"
    assert commands == probes == []


@pytest.mark.parametrize("mutation", ["destination", "source", "copy"])
def test_dispatch_rechecks_after_log_callback(tmp_path, monkeypatch, mutation):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    venv = Path(target.target_path).parent.parent
    venv.mkdir()
    write = installer.log.write

    def log(text):
        if "] RUN:" in text:
            if mutation == "destination":
                venv.rename(venv.with_name("old-venv"))
                venv.mkdir()
            elif mutation == "source":
                (tmp_path / "lock.txt").write_text("changed")
            else:
                next((tmp_path / "runtime/dependencies/install_locks").glob(".l-*" )).write_text("changed")
        write(text)

    monkeypatch.setattr(installer.log, "write", log)
    owner, commands, probes = operation(installer, target, states)
    outcome = owner.run()
    assert not outcome.result.ok and commands == [] and len(probes) == 1


def test_distinct_selections_have_distinct_immutable_operation_locks(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    source = SourceHashLock.capture(tmp_path / "lock.txt")
    snapshots, owners = [], []
    for selected in ("demo", "optional"):
        owner = RuntimeDependencyInstallOperation(installer, (), {})
        installer._operation = owner
        snapshots.append(installer._effective_python_lockfile_path(
            replace(target, enabled_package_ids=(selected,)), wheelhouse=tmp_path / "wheels",
            lockfile=source, observation=observation()))
        owners.append(owner)
    assert snapshots[0].path != snapshots[1].path
    assert b"demo==" in snapshots[0].content and b"optional==" not in snapshots[0].content
    assert b"optional==" in snapshots[1].content and b"demo==" not in snapshots[1].content
    for snapshot in snapshots:
        snapshot.verify()
        assert snapshot.path.read_bytes() == snapshot.content
    assert owners[0].finish_cleanup()
    snapshots[1].verify()
    assert owners[1].finish_cleanup()


@pytest.mark.parametrize("replacement", [False, True])
def test_source_bytes_and_identity_must_remain_original(tmp_path, monkeypatch, replacement):
    installer, _, _ = setup_package(tmp_path, monkeypatch)
    path = tmp_path / "lock.txt"
    source = SourceHashLock.capture(path)
    if replacement:
        path.rename(tmp_path / "previous.txt")
        path.write_bytes(source.content)
    else:
        path.write_bytes(source.content.replace(b"a", b"c"))
    with pytest.raises(InstallProcessError, match="install_source_lock_changed"):
        InstallHashLockSnapshot.create(directory=tmp_path / "copies", content=source.content,
            source=source, operation=RuntimeDependencyInstallOperation(installer, (), {}))
    assert not (tmp_path / "copies").exists()


def test_foreign_lock_replacement_is_never_removed_by_cleanup(tmp_path, monkeypatch):
    installer, _, _ = setup_package(tmp_path, monkeypatch)
    source = SourceHashLock.capture(tmp_path / "lock.txt")
    owner = RuntimeDependencyInstallOperation(installer, (), {})
    snapshot = InstallHashLockSnapshot.create(directory=tmp_path / "copies", content=source.content,
                                             source=source, operation=owner)
    snapshot.path.rename(snapshot.path.with_suffix(".previous"))
    snapshot.path.write_bytes(source.content)
    with pytest.raises(InstallProcessError, match="install_lock_snapshot_changed"):
        snapshot.verify()
    assert owner.finish_cleanup() is False
    assert snapshot.path.read_bytes() == source.content
    assert owner.cleanup_error_code == "install_lease_cleanup_incomplete"


def test_lock_lease_survives_child_until_same_owner_drain(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    owner, commands, _ = operation(installer, target, states, clean=False)
    outcome = owner.run()
    locks = list((tmp_path / "runtime/dependencies/install_locks").glob(".l-*"))
    assert not outcome.cleanup_complete and outcome.result is None
    assert len(commands) == len(locks) == 1
    assert owner.finish_cleanup()
    assert not locks[0].exists()
    assert not owner.outcome().result.ok


def test_cancel_after_log_retains_no_child_or_lock(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    owner, commands, _ = operation(installer, target, states)
    write = installer.log.write
    monkeypatch.setattr(installer.log, "write", lambda text: (
        owner.request_stop() if "] RUN:" in text else None, write(text)))
    outcome = owner.run()
    assert outcome.result.code == "install_cancelled" and outcome.cleanup_complete
    assert commands == []
    assert not list((tmp_path / "runtime/dependencies/install_locks").iterdir())


def test_operation_does_not_reinterpret_mutated_selection_aliases(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    selected = ["demo"]
    overrides = {"demo": {"enabled": True}}
    target = replace(target, enabled_package_ids=selected, package_overrides=overrides)
    owner = RuntimeDependencyInstallOperation(installer, (target,), states)
    selected[:] = ["optional"]
    overrides["demo"]["enabled"] = False
    states.clear()
    assert owner.targets[0].enabled_package_ids == ("demo",)
    assert owner.targets[0].package_overrides == {"demo": {"enabled": True}}
    assert "script.runtime" in owner.component_states
