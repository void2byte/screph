"""Keep the physical interfaces usable without installing the program's control loop."""

from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

from scripts.dev.build_executor_node import _WINDOW_PLAN_MODULES, build, build_process


def _import_from(root, workdir, *modules, forbidden=()):
    # A fresh interpreter avoids incidental imports by pytest and the application checkout.
    code = """
import importlib, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
for name in sys.argv[2:]:
    module = importlib.import_module(name)
    assert pathlib.Path(module.__file__).resolve().is_relative_to(root), name
"""
    code += f"for name in {forbidden!r}:\n    assert name not in sys.modules, name\n"
    subprocess.run([sys.executable, "-B", "-I", "-c", code, str(root), *modules],
                   cwd=workdir, check=True, timeout=40)


def test_port_imports_no_pilot_plan_session_or_device(tmp_path):
    _import_from(
        Path(__file__).resolve().parents[1], tmp_path, "runtime.host_execution.window_port",
        forbidden=("runtime.host_execution.application", "runtime.host_execution.window_plan",
                   "runtime.host_execution.run", "runtime.program.session", "runtime.workbench",
                   "screph_capture", "screph_input", "ai_agent"),
    )


@pytest.mark.parametrize(("role", "modules"), [
    ("window", ("window_service", "window_resource_node", "window_device", "exit_node")),
    ("process", ("process_node", "reconcile")),
    ("practice", ("console", "practice_device")),
])
def test_owner_kit_uses_command_values_without_program_loop(tmp_path, role, modules):
    archive = tmp_path / "source.zip"
    if role == "process":
        build_process(archive)
    else:
        build(archive, window=role == "window")
    root = tmp_path / "node"
    with ZipFile(archive) as kit:
        files = {path for path in kit.namelist() if path.startswith("runtime/program/")}
        allowed = {"runtime/program/__init__.py", "runtime/program/commands.py"}
        if role == "process":
            allowed.add("runtime/program/history.py")
        assert files == allowed
        if role == "window":
            # A normal connection has no dependency on a published program or a continuation.
            excluded = {f"runtime/host_execution/{name}.py" for name in _WINDOW_PLAN_MODULES}
            isolated = tmp_path / "resource"
            kit.extractall(isolated, members=[f for f in kit.namelist() if f not in excluded])
            _import_from(isolated, tmp_path,
                         "runtime.host_execution.window_service", "runtime.host_execution.window_console",
                         "runtime.host_execution.window_resource_node", "runtime.host_execution.window_device",
                         "runtime.host_execution.reservation",
                         forbidden=tuple("runtime.host_execution." + name for name in _WINDOW_PLAN_MODULES))
        kit.extractall(root)
    if role != "process":
        _import_from(root, tmp_path, "screph_input.input_devices.track_preparation",
                     "screph_input.input_devices.relative_input")
    _import_from(root, tmp_path, "runtime.program.commands",
                 *("runtime.host_execution." + name for name in modules),
                 forbidden=("runtime.program.session", "runtime.host_execution.application"))
