"""Focused process-boundary checks for Qt IFW maintenance launch."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

from utils import update_launcher, update_service


def _events(log_dir: Path) -> list[dict[str, object]]:
    logs = list(log_dir.glob("maintenance-launch-*.jsonl"))
    assert len(logs) == 1
    return [json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines()]


def test_service_entrypoints_delegate_to_verified_launcher(monkeypatch):
    tool = Path("C:/Screph/MaintenanceTool.exe")
    calls = []

    def launch(path, arguments, **kwargs):
        calls.append((path, arguments, kwargs))
        return True, "verified"

    checkpoint = lambda: None
    monkeypatch.setattr(update_service, "find_maintenance_tool", lambda: tool)
    monkeypatch.setattr(update_service, "launch_maintenance_tool", launch)

    assert update_service.launch_update_manager(checkpoint=checkpoint) == (True, "verified")
    assert update_service.open_update_manager() == (True, "verified")
    assert calls == [
        (tool, ["--start-updater"], {"checkpoint": checkpoint}),
        (tool, ["--start-updater"], {}),
    ]


@pytest.mark.skipif(os.name != "nt", reason="Windows GUI process options")
def test_direct_launch_preserves_arguments_and_shows_gui_without_console(tmp_path, monkeypatch):
    tool = tmp_path / "Тест O'Brien" / "Updater Tool.exe"
    tool.parent.mkdir()
    tool.touch()
    arguments = ["--input", "C:/a path/O'Brien.txt"]
    calls = []

    class Child:
        pid = 1234

        def wait(self, timeout):
            raise subprocess.TimeoutExpired("standin", timeout)

        def poll(self):
            return None

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return Child()

    monkeypatch.setattr(update_launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(update_launcher, "_launch_log_dir", lambda: tmp_path / "logs")

    success, message = update_launcher.launch_maintenance_tool(
        tool, arguments, observation_seconds=0.1
    )

    assert success, message
    assert len(calls) == 1
    command, options = calls[0]
    assert command == [str(tool.resolve()), *arguments]
    assert not options.get("shell")
    assert options["cwd"] == str(tool.parent.resolve())
    assert options["creationflags"] & subprocess.CREATE_NO_WINDOW
    assert options["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP
    assert options["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW
    assert options["startupinfo"].wShowWindow == 1
    assert [item["event"] for item in _events(tmp_path / "logs")] == [
        "requested", "process_started", "verified"
    ]


def test_external_environment_removes_embedded_qt_and_python_paths(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM_PLUGIN_PATH", "C:/embedded/plugins")
    monkeypatch.setenv("QML2_IMPORT_PATH", "C:/embedded/qml")
    monkeypatch.setenv("PYTHONPATH", "C:/embedded/python")
    monkeypatch.setenv("SCREPH_PRESERVE", "yes")
    environment = update_launcher._clean_external_environment()
    assert "QT_QPA_PLATFORM_PLUGIN_PATH" not in environment
    assert "QML2_IMPORT_PATH" not in environment
    assert "PYTHONPATH" not in environment
    assert environment["SCREPH_PRESERVE"] == "yes"
    assert os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] == "C:/embedded/plugins"


@pytest.mark.skipif(os.name != "nt", reason="Windows system command search path")
def test_external_environment_keeps_system_shell_for_ifw_package_operations(monkeypatch):
    monkeypatch.setenv("PATH", "C:/embedded/python;C:/embedded/Qt/bin")
    monkeypatch.setenv("SystemRoot", "C:/Windows")

    environment = update_launcher._clean_external_environment()

    paths = [Path(part) for part in environment["PATH"].split(os.pathsep)]
    assert Path("C:/Windows/System32/WindowsPowerShell/v1.0") in paths
    assert Path("C:/Windows/System32") in paths
    assert Path("C:/embedded/Qt/bin") not in paths
    assert os.environ["PATH"] == "C:/embedded/python;C:/embedded/Qt/bin"


@pytest.fixture
def spawned_processes(monkeypatch):
    processes = []
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(update_launcher.subprocess, "Popen", popen)
    yield processes
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)


@pytest.mark.skipif(os.name != "nt", reason="Windows direct GUI process smoke")
def test_windows_launch_survives_startup_and_records_pid(tmp_path, monkeypatch, spawned_processes):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    assert pythonw.is_file()
    marker = tmp_path / "standin_started"
    sleeper = tmp_path / "скрипт с пробелом и 'кавычкой'.py"
    sleeper.write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('started')\n"
        "import time\ntime.sleep(15)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(update_launcher, "_launch_log_dir", lambda: tmp_path / "logs")

    success, message = update_launcher.launch_maintenance_tool(
        pythonw, [str(sleeper)], observation_seconds=0.3
    )
    assert success, message
    events = _events(tmp_path / "logs")
    verified = next(item for item in events if item["event"] == "verified")
    assert psutil.Process(verified["pid"]).is_running()
    assert marker.read_text() == "started"
    assert len(spawned_processes) == 1
    assert spawned_processes[0].args == [str(pythonw.resolve()), str(sleeper)]
    assert verified["pid"] == spawned_processes[0].pid


@pytest.mark.skipif(os.name != "nt", reason="Windows direct GUI process smoke")
def test_windows_early_exit_reports_failure_and_writes_log(tmp_path, monkeypatch):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    sleeper = tmp_path / "exit_now.py"
    sleeper.write_text("raise SystemExit(7)\n", encoding="utf-8")
    monkeypatch.setattr(update_launcher, "_launch_log_dir", lambda: tmp_path / "logs")

    success, message = update_launcher.launch_maintenance_tool(
        pythonw, [str(sleeper)], observation_seconds=0.4
    )

    assert success is False
    assert "exited during startup" in message
    assert [item["event"] for item in _events(tmp_path / "logs")][-1] == "failed"


@pytest.mark.skipif(os.name != "nt", reason="Windows direct GUI cancellation smoke")
def test_cancellation_after_spawn_terminates_owned_child(tmp_path, monkeypatch, spawned_processes):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    marker = tmp_path / "child_pid"
    sleeper = tmp_path / "cancelled_child.py"
    sleeper.write_text(
        f"from pathlib import Path\nimport os, time\n"
        f"Path({str(marker)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(15)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(update_launcher, "_launch_log_dir", lambda: tmp_path / "logs")

    def checkpoint():
        if marker.exists():
            raise RuntimeError("cancel requested")

    with pytest.raises(RuntimeError, match="cancel requested"):
        update_launcher.launch_maintenance_tool(
            pythonw, [str(sleeper)], observation_seconds=1.0,
            checkpoint=checkpoint,
        )
    pid = int(marker.read_text())
    assert spawned_processes[0].poll() is not None
    assert not psutil.pid_exists(pid)
    assert any(item["event"] == "cancelled" for item in _events(tmp_path / "logs"))


def test_cancellation_before_launch_does_not_spawn_process(tmp_path, monkeypatch):
    monkeypatch.setattr(update_launcher, "_launch_log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr(
        update_launcher.subprocess, "Popen",
        lambda *_args, **_kwargs: pytest.fail("Cancelled launch spawned a process"),
    )

    def checkpoint():
        raise RuntimeError("cancel requested")

    with pytest.raises(RuntimeError, match="cancel requested"):
        update_launcher.launch_maintenance_tool(Path(sys.executable), [], checkpoint=checkpoint)

    assert [item["event"] for item in _events(tmp_path / "logs")] == ["requested", "cancelled"]


def test_process_creation_failure_is_reported_without_verified_event(tmp_path, monkeypatch):
    monkeypatch.setattr(update_launcher, "_launch_log_dir", lambda: tmp_path / "logs")

    def popen(*_args, **_kwargs):
        raise OSError("cannot start updater")

    monkeypatch.setattr(update_launcher.subprocess, "Popen", popen)
    success, message = update_launcher.launch_maintenance_tool(Path(sys.executable), [])

    assert not success
    assert "cannot start updater" in message
    assert [item["event"] for item in _events(tmp_path / "logs")] == ["requested", "failed"]
