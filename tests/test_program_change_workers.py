"""Separate processes run with the same received changes, and nobody but the person can add one."""

from __future__ import annotations

import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from runtime.program_changes.paths import WORKER_ENTRIES
from runtime.program_changes.startup import PINNED
from runtime.program_changes.store import ChangeStore
from settings_modules.agent_settings import AgentSettingError, AgentSettingsService
from tests.program_change_support import requested
from tests.test_agent_settings_owner import Manager

REPOSITORY = Path(__file__).resolve().parents[1]
WITHOUT_CHANGES = {
    "project_core/lock_probe_helper.py": "only takes a file lock; project_core may not depend on the program",
    "runtime/host_execution/window_console.py": "runs from a separately approved kit without received changes",
    "screph_storage/__main__.py": "a standalone package that is loaded whole before this module",
    "training_experiments/worker_identity.py": "reads the identity of the installed worker package",
    "vision/sequence_models/worker.py": "runs from the installed worker package in a closed environment",
}
# ``python -m package.module`` imports the packages first. What they load can no longer be replaced,
# so a change of those modules is refused in that process and it runs the original code.
EAGER_PACKAGES = {
    "project_core", "runtime/ml/streaming_inference", "screph_storage", "training_experiments",
    "training_experiments/run_control", "vision/sequence_models"}


def _tree(path):
    return ast.parse((REPOSITORY / path).read_text("utf-8"))


def _is_main_check(node):
    return isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'"


def _imports(nodes):
    return [node for node in nodes if isinstance(node, (ast.Import, ast.ImportFrom))]


def _is_foreign(node):
    """A module of the program is loaded by name; the standard library cannot be changed."""
    if isinstance(node, ast.ImportFrom):
        return node.level > 0 or node.module.partition(".")[0] not in sys.stdlib_module_names
    return any(item.name.partition(".")[0] not in sys.stdlib_module_names for item in node.names)


@pytest.mark.parametrize("entry", WORKER_ENTRIES)
def test_worker_applies_changes_before_anything_else_of_the_program(entry):
    body = _tree(entry).body
    calls = [index for index, node in enumerate(body)
             if _is_main_check(node) and "activate_worker()" in ast.unparse(node)]
    if entry in WITHOUT_CHANGES:
        assert not calls, "the exception is no longer needed"
        return
    assert len(calls) == 1
    assert not [ast.unparse(node) for node in _imports(body[:calls[0]]) if _is_foreign(node)]
    assert [ast.unparse(node) for node in ast.walk(body[calls[0]]) if isinstance(node, ast.ImportFrom)] == [
        "from runtime.program_changes.startup import activate_worker"]


def test_exceptions_name_only_listed_workers():
    assert WITHOUT_CHANGES.keys() <= set(WORKER_ENTRIES)


def test_packages_that_load_modules_before_a_worker_are_known():
    packages = {parent.as_posix() for entry in WORKER_ENTRIES for parent in Path(entry).parents
                if parent != Path(".") and (REPOSITORY / parent / "__init__.py").is_file()}
    eager = {package for package in packages
             if any(_is_foreign(node) for node in _imports(_tree(f"{package}/__init__.py").body))}
    assert eager == EAGER_PACKAGES


def _run(arguments, *, cwd=REPOSITORY, **environment):
    result = subprocess.run([sys.executable, *arguments], cwd=cwd, capture_output=True, text=True, timeout=60,
                            env={**os.environ, "PYTHONUTF8": "1", **environment})
    return result


def test_worker_without_received_changes_only_looks_for_one_file(tmp_path):
    result = _run(["-c", "import sys; from pathlib import Path; opened = []\n"
                         "sys.addaudithook(lambda name, args: opened.append(str(args[0])) if name == 'open' else None)\n"
                         "from runtime.program_changes.startup import activate_worker\n"
                         "activation = activate_worker()\n"
                         "assert not activation.packages and not activation.problem, activation\n"
                         "loaded = {name for name in sys.modules if name.startswith(('runtime.', 'cryptography'))}\n"
                         "assert loaded == {'runtime.program_changes', 'runtime.program_changes.startup',"
                         " 'runtime.program_changes.places'}, loaded\n"
                         "assert not [name for name in opened if 'changes' in name and not name.endswith(('.py', '.pyc'))]"],
                  SCREPH_CONFIG_DIR=str(tmp_path / "data"))
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "data").exists()


def test_capture_library_worker_starts_without_the_program(tmp_path):
    for package in ("screph_capture", "screph_process"):
        shutil.copytree(REPOSITORY / package, tmp_path / package, ignore=shutil.ignore_patterns("__pycache__"))
    name = "win32_window_worker" if sys.platform == "win32" else "x11_window_worker"
    # Its input is closed at once, so the worker ends as soon as it has started.
    result = _run(["-c", "import runpy, sys; sys.path.insert(0, sys.argv[1])\n"
                         "runpy.run_module(sys.argv[2], run_name='__main__')", str(tmp_path), f"screph_capture.{name}"],
                  cwd=tmp_path)
    assert "ModuleNotFoundError" not in result.stderr and "activate_worker" not in result.stderr, result.stderr


def test_calibration_worker_receives_what_it_needs_to_find_the_changes():
    from camera_calibration.application.jobs import WORKER_ENVIRONMENT

    assert {PINNED, "SCREPH_CONFIG_DIR", "LOCALAPPDATA", "XDG_DATA_HOME"} <= set(WORKER_ENVIRONMENT)


# --- What an agent cannot do ---------------------------------------------------------------------


@pytest.fixture(scope="module")
def registry():
    from settings_modules.settings_registry import build_settings_registry

    return build_settings_registry()


@pytest.mark.parametrize("name", ["connections", "view_adjustments"])
@pytest.mark.parametrize("spelling", ["application_plugins.{}", " application_plugins.{} "])
def test_agent_cannot_connect_a_plugin_or_change_the_view_through_settings(registry, name, spelling):
    manager, key = Manager(), spelling.format(name)
    assert registry.get(key) is not None, "the setting has another name now"
    owner = AgentSettingsService(manager, registry)
    snapshot = owner.read(key)
    assert (snapshot["editable"], snapshot["editability_reason"]) == (False, "permission_preference_requires_user_ui")
    for operation in (owner.prepare, owner.apply):
        with pytest.raises(AgentSettingError, match="owner_controlled_preference"):
            operation({key: snapshot["value"]}, {key: snapshot["revision"]})
    assert manager.writes == []


# --- What is kept on this computer ----------------------------------------------------------------


def test_folder_of_changes_is_counted_and_never_read_or_created(tmp_path, monkeypatch):
    from data_privacy_center.composition import build_default_data_privacy_service
    from data_privacy_center.contracts import CleanupCapability, InventoryRequest
    from runtime.program_changes_privacy import build_program_changes_data_provider

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "data"))
    provider = build_program_changes_data_provider()
    empty, = provider.inventory(InventoryRequest())
    assert empty.file_count == 0 and not (tmp_path / "data").exists()

    store = ChangeStore(tmp_path / "copy")
    requested(store, text="private words of the person")
    result, = provider.inventory(InventoryRequest())
    files = [path for path in (tmp_path / "data" / "changes").rglob("*") if path.is_file()]
    assert result.file_count == len(files) and result.byte_count == sum(path.stat().st_size for path in files)
    assert "private words" not in str(result.to_dict())
    descriptor = build_default_data_privacy_service().registry.descriptor("program.changes")
    assert descriptor.cleanup_capability is CleanupCapability.INVENTORY_ONLY and descriptor.sensitivity == "sensitive"
