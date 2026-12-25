"""Stopping a managed venv launcher must also stop its application children."""

import json
import sys

import psutil

from application_test_lab.client import ManagedScrephTestSession


def test_connection_deadline_follows_the_plan_time_multiplier(qtbot, tmp_path):
    from application_test_lab.client import CONNECT_TIMEOUT_MS
    from application_test_lab.controller import LaunchSettings, TestLabController
    from application_test_lab.plans import RunPlan

    settings = LaunchSettings(tmp_path, tmp_path / "config", tmp_path / "workspace", sys.executable, "offscreen", None)
    lab = TestLabController(settings, session_root=tmp_path / "session")
    lab._launch_pending_plan = lambda: None
    assert lab.session._connect_deadline.interval() == CONNECT_TIMEOUT_MS
    lab.run(RunPlan(("canvas.project-actions",), timeout_multiplier=5))
    assert lab.session._connect_deadline.interval() == 5 * CONNECT_TIMEOUT_MS


def test_forced_stop_reaches_descendants_of_the_managed_launcher(qtbot, tmp_path):
    ready = tmp_path / "ready.json"
    (tmp_path / "main.py").write_text(
        "import json, os, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"Path({str(ready)!r}).write_text(json.dumps([os.getpid(), child.pid]))\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    session = ManagedScrephTestSession()
    owned = []
    try:
        session.launch(project_root=tmp_path, config_root=tmp_path / "config",
                       workspace_root=tmp_path / "workspace", python_executable=sys.executable)
        qtbot.waitUntil(ready.exists, timeout=10_000)
        owned = [psutil.Process(pid) for pid in json.loads(ready.read_text())]
        assert all(process.is_running() for process in owned)
        session.terminate()
        qtbot.waitUntil(lambda: not session.is_process_running, timeout=10_000)
        qtbot.waitUntil(lambda: all(not process.is_running() for process in owned), timeout=10_000)
        assert not session._connect_timer.isActive()
        assert not session._connect_deadline.isActive()
    finally:
        for process in owned:
            if process.is_running():
                process.kill()
        if session.is_process_running:
            session.terminate()
            session.process.waitForFinished(5000)
