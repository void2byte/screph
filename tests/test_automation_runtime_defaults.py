from automation_runtime.manager_gui.gui_automation import projects
from automation_runtime.manager_gui.gui_automation.defaults import (
    DEFAULT_MATCH_THRESHOLD,
)


def test_project_element_loader_import_does_not_load_input_runtime():
    import subprocess
    import sys

    code = """
import sys
from automation_runtime import load_project_elements
blocked = [
    name for name in sys.modules
    if name == "screph_input.input_controller"
    or name.endswith("input_devices.arduino_protocol")
    or name == "PySide6.QtSerialPort"
]
if blocked:
    raise SystemExit("loaded input runtime: " + ", ".join(blocked))
assert callable(load_project_elements)
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_automation_runtime_utility_exports_stay_lazy_and_resolve():
    import subprocess
    import sys

    code = """
import sys
import automation_runtime
import automation_runtime.manager_gui.gui_automation as gui_automation

module_name = "automation_runtime.manager_gui.gui_automation.utils"
assert module_name not in sys.modules
assert callable(automation_runtime.retry)
assert module_name in sys.modules
assert gui_automation.retry is automation_runtime.retry
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_automation_runtime_default_match_threshold_is_98_percent(monkeypatch):
    monkeypatch.delenv("AM_THRESHOLD", raising=False)
    monkeypatch.delenv("AUTOPILOT_THRESHOLD", raising=False)

    threshold, timeout, interval = projects.get_am_parameters()

    assert DEFAULT_MATCH_THRESHOLD == 0.98
    assert threshold == 0.98
    assert timeout == 30.0
    assert interval == 0.5
    assert projects._resolve_threshold(None) == 0.98
