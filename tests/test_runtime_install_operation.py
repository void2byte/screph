from dataclasses import replace
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import threading
import sys
from types import SimpleNamespace
import zipfile

import pytest

from runtime.dependencies.artifacts import RuntimeArtifactRequirement, RuntimeArtifactSpec
from runtime.dependencies.installer import RuntimeDependencyInstaller, RuntimeDependencyInstallTarget, sha256_file
from runtime.dependencies.install_log import RuntimeDependencyInstallLog
from runtime.dependencies.install_operation import RuntimeDependencyInstallOperation
from runtime.dependencies.install_process import InstallProcessError, InstallProcessResult
from runtime.dependencies.manifest import DependencyComponent, DependencyPackage, RuntimeDependencyManifest
from runtime.dependencies.state_store import RuntimeDependencyComponentState
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET as TARGET
from runtime.pack_target import PackTargetError
from test_pack_interpreter import observation


@pytest.fixture(autouse=True)
def synthetic_windows_policy(monkeypatch):
    # These are Windows catalog fixtures; the fake native owners separately
    # exercise Linux cleanup without qualifying live Linux delivery.
    monkeypatch.setattr("screph_process.platform_support.current_platform", lambda: "windows")


def wheel(path, name, version="1.0", requires=(), requires_python=None):
    dist = f"{name.replace('-', '_')}-{version}.dist-info"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(dist + "/METADATA", "Metadata-Version: 2.1\nName: " + name + "\nVersion: " + version + "\n" +
                         ("Requires-Python: " + requires_python + "\n" if requires_python else "") +
                         "".join("Requires-Dist: " + requirement + "\n" for requirement in requires))
        archive.writestr(dist + "/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")


def state(name, path):
    return RuntimeDependencyComponentState(name, name, "test", "test", "local", "local", "missing", "missing", "missing",
                                           path=str(path), local_path=str(path), platform="windows")


def setup_package(tmp_path, monkeypatch, *, requires=(), subset=False):
    monkeypatch.setattr("runtime.dependencies.installer.get_resource_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: tmp_path)
    wheelhouse = tmp_path / "wheels"
    wheelhouse.mkdir()
    wheel(wheelhouse / "demo-1.0-py3-none-any.whl", "demo", requires=requires)
    wheel(wheelhouse / "optional-1.0-py3-none-any.whl", "optional")
    lock = tmp_path / "lock.txt"
    lock.write_text("demo==1.0 --hash=sha256:" + "a"*64 + "\noptional==1.0 --hash=sha256:" + "b"*64 + "\n")
    component = DependencyComponent("script.runtime", "test", "test", "test", estimated_local_size_mb=1,
                                    packages=(DependencyPackage("demo", "demo", "demo", ("demo",), 1),
                                              DependencyPackage("optional", "optional", "optional", ("optional",), 1)))
    installer = RuntimeDependencyInstaller(manifest=RuntimeDependencyManifest((component,)),
                                           log=RuntimeDependencyInstallLog(tmp_path / "install.log"))
    target = RuntimeDependencyInstallTarget("script.runtime", "test", "missing",
                  RuntimeArtifactRequirement("script.runtime", wheelhouse_path_parts=("wheels",),
                                             lockfile_path_parts=("lock.txt",), pack_target=TARGET),
                  enabled_package_ids=("demo",) if subset else ("demo", "optional"))
    base = tmp_path / "base" / "python.exe"
    base.parent.mkdir()
    base.write_bytes(b"selected fixture")
    venv = tmp_path / "venv" / "Scripts" / "python.exe"
    target = replace(target, target_path=str(venv))
    return installer, target, {"python.automation": state("python.automation", base), "script.runtime": state("script.runtime", venv)}


class Probe:
    def __init__(self, command, *, cwd, observations, seen):
        seen.append(tuple(command))
        self.observation = observations.pop(0)
        self.cleanup_complete = True
        self.cleanup_error_code = None
    def run(self):
        return self.observation
    def request_stop(self):
        pass
    def finish_cleanup(self):
        return True


def operation(installer, target, states, observations, seen):
    return RuntimeDependencyInstallOperation(installer, (target,), states,
        probe_factory=lambda command, **kwargs: Probe(command, observations=observations, seen=seen, **kwargs))


def test_selected_base_and_new_venv_observed_before_pip(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    calls, seen = [], []
    monkeypatch.setattr(installer, "_run", lambda args, **kwargs: calls.append(tuple(args)))
    result = operation(installer, target, states, [observation(), observation()], seen).run().result
    assert result.ok
    assert seen == [(states["python.automation"].path,), (states["script.runtime"].path,)]
    assert calls[0][1:4] == ("-I", "-m", "venv")
    assert calls[1][1:5] == ("-I", "-m", "pip", "install")
    assert "--require-hashes" in calls[1] and "--no-index" in calls[1]


def test_venv_and_pip_have_frozen_isolated_environment(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    for key in ("PIP_TARGET", "PIP_PREFIX", "PIP_CONFIG_FILE", "PYTHONHOME", "PYTHONPATH"):
        monkeypatch.setenv(key, "hostile")
    monkeypatch.setenv("SCREPH_TEST_OS_VARIABLE", "preserved")
    before = dict(os.environ)
    calls = []
    monkeypatch.setattr(installer, "_run", lambda args, **kwargs: calls.append((tuple(args), kwargs)))
    assert operation(installer, target, states, [observation(), observation()], []).run().result.ok
    for command, kwargs in calls[:2]:
        environment = kwargs["environment"]
        assert command[1] == "-I"
        assert {key for key in environment if key.upper().startswith("PIP_")} == {"PIP_CONFIG_FILE"}
        assert environment["PIP_CONFIG_FILE"] == os.devnull
        assert "PYTHONHOME" not in environment and "PYTHONPATH" not in environment
        assert environment["SCREPH_TEST_OS_VARIABLE"] == "preserved"
    assert dict(os.environ) == before


def setup_compute_package(tmp_path, monkeypatch, *, include_vision):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    component = replace(installer.manifest.components[0], packages=(
        DependencyPackage("torch", "torch", "torch", ("torch",), 1),
        DependencyPackage("torchvision", "torchvision", "torchvision", ("torchvision",), 1),
    ))
    installer.manifest = RuntimeDependencyManifest((component,))
    torch_path = tmp_path / "wheels" / "torch-2.6.0+cpu-py3-none-any.whl"
    wheel(torch_path, "torch", "2.6.0+cpu")
    with zipfile.ZipFile(torch_path, "a") as archive:
        archive.writestr("torch/version.py", "__version__='2.6.0+cpu'\ncuda=None\nhip=None\nxpu=None\n")
    wheel(tmp_path / "wheels" / "torchvision-0.21.0-py3-none-any.whl", "torchvision", "0.21.0",
          requires=("torch==2.6.0+cpu",))
    (tmp_path / "lock.txt").write_text(
        "torch==2.6.0+cpu --hash=sha256:" + "a" * 64
        + "\ntorchvision==0.21.0 --hash=sha256:" + "b" * 64 + "\n")
    target = replace(target, enabled_package_ids=("torch", "torchvision") if include_vision else ("torch",))
    return installer, target, states


def fake_compute_commands(installer, states, monkeypatch, *, include_vision, mutation=None):
    torch = SimpleNamespace(__version__="2.6.0+cpu", version=SimpleNamespace(cuda=None, hip=None, xpu=None),
                            cuda=SimpleNamespace(is_available=lambda: pytest.fail("build facts must not select hardware")))
    vision = SimpleNamespace(__version__="0.21.0")
    if mutation is not None:
        field, value = mutation
        if field == "torch_version":
            torch.__version__ = value
        elif field == "torchvision_version":
            vision.__version__ = value
        else:
            setattr(torch.version, field, value)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torchvision", vision)
    builds = []
    def run(command, **kwargs):
        output = b""
        if "-c" in command and "screph.installed-compute-build.v2" in command[-1]:
            assert command[:3] == [states["script.runtime"].path, "-I", "-c"]
            assert kwargs["timeout"] == 60 and kwargs["max_stdout_bytes"] == 32768
            assert ("import torchvision\n" in command[-1]) is include_vision
            stream = io.StringIO()
            with redirect_stdout(stream):
                exec(command[-1], {})  # Only the explicitly supplied fake modules.
            output = stream.getvalue().encode("utf-8")
            builds.append(json.loads(output))
        return SimpleNamespace(returncode=0, stdout=output, stderr=b"")
    monkeypatch.setattr(installer, "_run", run)
    return builds


@pytest.mark.parametrize("include_vision", [False, True])
def test_installed_compute_binding_runs_for_torch_before_receipt(tmp_path, monkeypatch, include_vision):
    installer, target, states = setup_compute_package(tmp_path, monkeypatch, include_vision=include_vision)
    builds = fake_compute_commands(installer, states, monkeypatch, include_vision=include_vision)
    mark = installer._mark_target_installed
    def after_build(*args, **kwargs):
        assert len(builds) == 1
        mark(*args, **kwargs)
    monkeypatch.setattr(installer, "_mark_target_installed", after_build)
    outcome = operation(installer, target, states, [observation(), observation()], []).run()
    assert outcome.cleanup_complete and outcome.result.ok
    assert builds[0]["torchvision_version"] == ("0.21.0" if include_vision else None)
    installed = next(item for item in outcome.result.refreshed_snapshot.components if item.id == target.component_id)
    assert installed.installed_by_screph is True


@pytest.mark.parametrize("mutation", [
    ("torch_version", "2.6.0+cu124"),
    ("torchvision_version", "0.20.0"),
    ("cuda", "12.4"),
    ("hip", "6.0"),
    ("xpu", "1.0"),
])
def test_installed_compute_mismatch_has_no_installed_receipt(tmp_path, monkeypatch, mutation):
    installer, target, states = setup_compute_package(tmp_path, monkeypatch, include_vision=True)
    fake_compute_commands(installer, states, monkeypatch, include_vision=True, mutation=mutation)
    outcome = operation(installer, target, states, [observation(), observation()], []).run()
    assert outcome.cleanup_complete and outcome.result.code == "installed_compute_build_mismatch"
    installed = next(item for item in outcome.result.refreshed_snapshot.components if item.id == target.component_id)
    assert installed.installed_by_screph is False and installed.status == "missing"


def test_reused_installer_drops_previous_compute_binding(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    installer._compute_bindings[target.component_id] = (None, None)
    monkeypatch.setattr(installer, "_run", lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=b"", stderr=b""))
    assert operation(installer, target, states, [observation(), observation()], []).run().result.ok
    assert target.component_id not in installer._compute_bindings


@pytest.mark.parametrize("mismatch", ["base", "venv"])
def test_interpreter_mismatch_prevents_next_mutation(tmp_path, monkeypatch, mismatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    calls, seen = [], []
    monkeypatch.setattr(installer, "_run", lambda args, **kwargs: calls.append(tuple(args)))
    bad = replace(observation(), debug=True)
    observations = [bad] if mismatch == "base" else [observation(), bad]
    outcome = operation(installer, target, states, observations, seen).run()
    assert outcome.cleanup_complete and outcome.result.code == "interpreter_python_unsupported"
    assert len(calls) == (0 if mismatch == "base" else 1)
    assert not any("pip" in command for command in calls)


def test_new_venv_patch_identity_must_equal_selected_base(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch)
    environment = dict(observation().marker_environment)
    environment.update(python_full_version="3.12.11", implementation_version="3.12.11")
    other = replace(observation(), marker_environment=tuple(environment.items()))
    calls = []
    monkeypatch.setattr(installer, "_run", lambda args, **kwargs: calls.append(tuple(args)))
    outcome = operation(installer, target, states, [observation(), other], []).run()
    assert outcome.result.code == "interpreter_venv_mismatch" and len(calls) == 1


def test_actual_markers_control_closure_not_desktop(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch,
            requires=('optional; sys_platform == "linux"',), subset=True)
    monkeypatch.setattr("packaging.markers.default_environment", lambda: {"sys_platform": "linux"})
    locks = []
    def run(command, **kwargs):
        if "-r" in command:
            locks.append(Path(command[command.index("-r") + 1]).read_text())
    monkeypatch.setattr(installer, "_run", run)
    outcome = operation(installer, target, states, [observation(), observation()], []).run()
    assert outcome.result.ok
    filtered, = locks
    assert "demo==1.0" in filtered and "optional==" not in filtered


@pytest.mark.parametrize("subset", [False, True])
def test_dependency_version_constraint_blocks_venv(tmp_path, monkeypatch, subset):
    installer, target, states = setup_package(tmp_path, monkeypatch, requires=("optional>=2",), subset=subset)
    calls = []
    monkeypatch.setattr(installer, "_run", lambda *args, **kwargs: calls.append(args))
    outcome = operation(installer, target, states, [observation()], []).run()
    assert outcome.result.code == "wheel_dependency_version_mismatch" and not calls


def test_structural_preflight_never_observes_selected_interpreter(tmp_path, monkeypatch):
    installer, target, _states = setup_package(tmp_path, monkeypatch, requires=('optional; sys_platform == "linux"',), subset=True)
    monkeypatch.setattr("runtime.dependencies.install_operation.SelectedInterpreterProbe",
                        lambda *args, **kwargs: pytest.fail("structural preflight must not spawn"))
    assert installer.validate_target_payloads((target,)) == ()


def test_full_selection_propagates_dependency_extras_before_venv(tmp_path, monkeypatch):
    installer, target, states = setup_package(tmp_path, monkeypatch, requires=("optional[feature]>=1",))
    wheel(tmp_path / "wheels" / "optional-1.0-py3-none-any.whl", "optional", requires=('missing; extra == "feature"',))
    calls = []
    monkeypatch.setattr(installer, "_run", lambda *args, **kwargs: calls.append(args))
    outcome = operation(installer, target, states, [observation()], []).run()
    assert outcome.result.code == "wheel_dependency_missing" and not calls


@pytest.mark.parametrize("subset", [False, True])
def test_only_selected_closure_requires_python_before_venv(tmp_path, monkeypatch, subset):
    installer, target, states = setup_package(tmp_path, monkeypatch, subset=subset)
    wheel(tmp_path / "wheels" / "optional-1.0-py3-none-any.whl", "optional", requires_python=">=3.13")
    calls = []
    locks = []
    def run(command, **kwargs):
        calls.append(command)
        if "-r" in command:
            locks.append(Path(command[command.index("-r") + 1]).read_text())
    monkeypatch.setattr(installer, "_run", run)
    outcome = operation(installer, target, states, [observation(), observation()], []).run()
    if subset:
        assert outcome.result.ok and calls
        filtered, = locks
        assert "demo==1.0" in filtered and "optional==" not in filtered
    else:
        assert outcome.result.code == "wheel_python_incompatible" and not calls


def test_python_staging_lease_retained_when_probe_cleanup_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: tmp_path)
    archive = tmp_path / "python.zip"
    with zipfile.ZipFile(archive, "w") as stream:
        for member in ("python.exe", "Lib/venv/__init__.py", "Lib/ensurepip/__init__.py"):
            stream.writestr(member, b"fixture")
    spec = RuntimeArtifactSpec("fixture", archive.name, sha256_file(archive), archive.stat().st_size, ())
    monkeypatch.setattr("runtime.dependencies.installer.verify_artifact", lambda _spec: archive)
    target = RuntimeDependencyInstallTarget("python.automation", "python", "missing",
                        RuntimeArtifactRequirement("python.automation", artifacts=(spec,), pack_target=TARGET))
    installer = RuntimeDependencyInstaller(log=RuntimeDependencyInstallLog(tmp_path / "install.log"))
    probes = []
    class Pending:
        cleanup_complete = False
        cleanup_error_code = "install_tree_cleanup_incomplete"
        def __init__(self, command, **kwargs):
            self.command = command
            probes.append(self)
        def run(self):
            raise InstallProcessError("install_cleanup_pending")
        def finish_cleanup(self):
            self.cleanup_complete = True
            return True
        def request_stop(self):
            pass
    destination = tmp_path / "installed" / "python.exe"
    op = RuntimeDependencyInstallOperation(installer, (target,), {"python.automation": state("python.automation", destination)},
                                         probe_factory=Pending)
    outcome = op.run()
    staging = Path(probes[0].command[0]).parent
    assert outcome.result is None and outcome.cleanup_complete is False
    assert staging.exists() and not destination.exists()
    assert op.finish_cleanup() is True
    assert not staging.exists() and op.outcome().result.ok is False


def test_pending_native_failure_survives_same_owner_retry(tmp_path):
    installer = RuntimeDependencyInstaller(log=RuntimeDependencyInstallLog(tmp_path / "install.log"))
    children = []
    class Child:
        cleanup_complete = False
        cleanup_error_code = "install_tree_cleanup_incomplete"
        def __init__(self, *args, **kwargs):
            children.append(self)
        def request_stop(self):
            pass
        def run(self):
            return InstallProcessResult(7, b"", b"", False, "install_command_failed", False)
        def finish_cleanup(self):
            self.cleanup_complete = True
            return True
    op = RuntimeDependencyInstallOperation(installer, (), {}, process_factory=Child)
    installer._install_targets_owned = lambda *args, **kwargs: op.command((str(tmp_path / "python.exe"),), cwd=tmp_path)
    outcome = op.run()
    assert outcome.result is None
    assert op.finish_cleanup()
    assert op.outcome().result.code == "install_command_failed" and len(children) == 1


def test_cli_pending_cleanup_retries_original_once_without_refresh(monkeypatch):
    from runtime.dependencies import cli
    from runtime.dependencies.manifest import default_runtime_dependency_manifest
    from runtime.dependencies.state_store import RuntimeDependencySnapshot
    snapshot = RuntimeDependencySnapshot.empty()
    calls = []
    original = SimpleNamespace(cleanup_error_code="install_tree_cleanup_incomplete")
    def retry():
        calls.append(("retry", original))
        return False
    original.finish_cleanup = retry
    class Service:
        manifest = default_runtime_dependency_manifest()
        def refresh_status(self, **kwargs):
            calls.append(("refresh", kwargs))
            return snapshot
    class Installer:
        def __init__(self, **kwargs):
            self.log = SimpleNamespace(path="fixture.log")
        def build_targets(self, *args, **kwargs):
            return (SimpleNamespace(component_id="script.runtime", to_dict=lambda: {}),)
        def validate_target_payloads(self, *args):
            return ()
        def install_group_summary(self, *args):
            return ()
        def install_targets(self, *args, **kwargs):
            error = InstallProcessError("install_cleanup_pending")
            error.operation = original
            raise error
    monkeypatch.setattr(cli, "_service_for_args", lambda *args, **kwargs: Service())
    monkeypatch.setattr(cli, "RuntimeDependencyInstaller", Installer)
    args = SimpleNamespace(component=["script.runtime"], repair=False, dry_run=False)
    code, payload = cli._install(args)
    assert code == 3 and payload["code"] == "install_cleanup_pending"
    assert payload["cleanup_complete"] is False and "snapshot" not in payload
    assert calls == [("refresh", {"save": True}), ("retry", original)]
    assert args._retained_install_operation is original


def test_gui_install_dispatch_retains_deleted_owner_for_retry(qtbot, tmp_path, monkeypatch):
    from gui import runtime_dependencies_tab as module
    from runtime.dependencies.installer import RuntimeDependencyInstallResult
    from runtime.dependencies.install_operation import InstallOperationOutcome
    from runtime.qt_jobs import _job_registry
    from shiboken6 import isValid
    from test_runtime_dependencies import _FakeSettingsManager
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    entered, retried = threading.Event(), threading.Event()
    worker_threads = []
    class Resource:
        cleanup_complete = False
        cleanup_error_code = None
        stopped = False
        def run(self, *, wait_for_cleanup):
            worker_threads.append(threading.get_ident())
            entered.set()
            self.cleanup_error_code = "install_tree_cleanup_incomplete"
            assert retried.wait(5)
            self.cleanup_error_code = None
            self.cleanup_complete = True
            return InstallOperationOutcome(RuntimeDependencyInstallResult(False, "install_cancelled", "cancelled", "fixture.log"), True, None)
        def request_stop(self):
            self.stopped = True
        def retry_cleanup(self):
            retried.set()
    resource = Resource()
    class Installer:
        def __init__(self, **kwargs):
            pass
        def build_targets(self, *args, **kwargs):
            return (SimpleNamespace(component_id="script.runtime"),)
        def create_install_operation(self, *args, **kwargs):
            return resource
    monkeypatch.setattr(module, "RuntimeDependencyInstaller", Installer)
    tab = module.RuntimeDependenciesTab(_FakeSettingsManager())
    # This regression deliberately destroys the C++ widget before teardown;
    # pytest-qt's later close() must not hold its deleted Python wrapper.
    monkeypatch.setattr(tab, "_selected_component_ids", lambda: {"script.runtime"})
    monkeypatch.setattr(tab._service, "refresh_status", lambda *args, **kwargs: pytest.fail("native refresh on GUI"))
    tab.show()
    qtbot.mouseClick(tab.install_local_button, module.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(entered.is_set)
    assert worker_threads[0] != threading.get_ident()
    job = tab._install_job
    qtbot.waitUntil(lambda: job.cleanup_error_code is not None)
    assert "Повторить" in tab.install_local_button.text()
    tab.deleteLater()
    registry = _job_registry()
    qtbot.waitUntil(lambda: not isValid(tab) and resource.stopped and bool(registry.notices))
    assert resource.stopped and not resource.cleanup_complete
    notice = next(iter(registry.notices.values()))
    qtbot.mouseClick(notice.dialog.retry_button, module.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: resource.cleanup_complete and not registry.jobs)
