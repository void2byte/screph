from __future__ import annotations

import base64
import json
import subprocess
import sys

import pytest
from PySide6.QtCore import QProcess

from automation_runtime.windows_ui.qt_observer import WindowsUiObserver
from automation_runtime.windows_ui.command import windows_ui_command
from automation_runtime.windows_ui.observation_script import UIA_OBSERVER_SCRIPT


EVENT = {"event_id": "evt-1", "time_ms": 12, "type": "mouse_button_down", "x": 10, "y": 20}
REGION = (0, 0, 100, 100)


def _helper(body: str):
    script = (
        "import json, sys, time\n"
        "print(json.dumps({'kind': 'ready'}), flush=True)\n"
        "for line in sys.stdin:\n"
        " request = json.loads(line)\n" + body
    )
    return lambda: (sys.executable, ["-I", "-S", "-u", "-c", script])


def _close(observer, qtbot):
    observer.close()
    qtbot.waitUntil(lambda: all(
        p.state() == QProcess.ProcessState.NotRunning
        for p in observer.findChildren(QProcess)
    ))
    observer.deleteLater()


def test_observer_completes_same_evidence_without_blocking_and_has_no_backlog(qtbot):
    observer = WindowsUiObserver(command_factory=_helper(
        " print(json.dumps({'kind':'result', 'request_id':request['request_id'], "
        "'status':'ok', 'target':{'control_type':'ControlType.Button', 'name':'Save'}, "
        "'ancestors':[]}), flush=True)\n"
    ))
    observer.start()
    qtbot.waitUntil(lambda: observer.state == "ready")
    try:
        evidence = observer.observe(EVENT, REGION)
        assert evidence["status"] == "pending"
        assert observer.observe({**EVENT, "event_id": "evt-2"}, REGION)["reason"] == "busy"
        qtbot.waitUntil(lambda: evidence["status"] == "ok")
        assert evidence["source_event_id"] == "evt-1"
        assert evidence["target"]["name"] == "Save"
        assert evidence["request_elapsed_ms"] >= 0
        assert observer.observe({**EVENT, "x": -1}, REGION)["reason"] == "outside_capture_region"
    finally:
        _close(observer, qtbot)


@pytest.mark.parametrize("finish", ["timeout", "close"])
def test_hung_provider_is_killed_and_late_result_cannot_modify_next_session(qtbot, finish):
    observer = WindowsUiObserver(command_factory=_helper(" time.sleep(10)\n"))
    observer.start()
    qtbot.waitUntil(lambda: observer.state == "ready")
    evidence = observer.observe(EVENT, REGION)
    if finish == "timeout":
        observer._timer.start(10)
        qtbot.waitUntil(lambda: evidence["status"] == "unavailable")
        assert evidence["reason"] == "timeout"
    else:
        observer.close()
        assert evidence["reason"] == "cancelled"
    frozen = dict(evidence)
    observer.start()
    qtbot.waitUntil(lambda: observer.state == "ready")
    assert evidence == frozen
    _close(observer, qtbot)


def test_protocol_mismatch_fails_closed(qtbot):
    observer = WindowsUiObserver(command_factory=_helper(
        " print(json.dumps({'kind':'result','request_id':'stale','status':'ok'}), flush=True)\n"
    ))
    observer.start()
    qtbot.waitUntil(lambda: observer.state == "ready")
    evidence = observer.observe(EVENT, REGION)
    qtbot.waitUntil(lambda: evidence["status"] == "unavailable")
    assert evidence["reason"] == "invalid_response"
    assert "target" not in evidence
    _close(observer, qtbot)


def test_unavailable_backend_returns_explicit_status(qtbot):
    def unavailable():
        raise OSError("Unavailable platform")
    observer = WindowsUiObserver(command_factory=unavailable)
    observer.start()
    assert observer.observe(EVENT, REGION)["reason"] == "unavailable"
    _close(observer, qtbot)


def test_helper_initialization_failure_keeps_its_diagnostic(qtbot):
    observer = WindowsUiObserver(command_factory=lambda: (sys.executable, [
        "-I", "-S", "-u", "-c",
        "import time; print('{\"kind\":\"unavailable\",\"reason\":\"uia_initialization_failed\"}', flush=True); time.sleep(10)",
    ]))
    observer.start()
    qtbot.waitUntil(lambda: observer.state != "starting")
    assert observer.observe(EVENT, REGION)["reason"] == "uia_initialization_failed"
    _close(observer, qtbot)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows system UIA helper")
def test_native_serializer_omits_labels_outside_region_and_for_passwords():
    # Execute the production PowerShell serializer with synthetic native Rects.
    # No user window is queried; stdin EOF exits the helper request loop.
    extra = r"""
$info = [pscustomobject]@{
    BoundingRectangle=[System.Windows.Rect]::new(0,0,100,100)
    ProcessId=42; NativeWindowHandle=100; ControlType=@{ProgrammaticName='ControlType.Window'}
    IsPassword=$false; IsEnabled=$true; Name='Private title'; AutomationId='private-id'; ClassName='WindowClass'
}
$element = [pscustomobject]@{Current=$info}
Emit (Describe $element @(10,10,20,20))
Emit (Describe $element @(0,0,100,100))
$info.IsPassword = $true
Emit (Describe $element @(0,0,100,100))
$info.IsPassword = $false
$info.Name = (('😀' * 200) -join '')
Emit (Describe $element @(0,0,100,100))
$info.Name = (('a' * 254) -join '') + '😀'
Emit (Describe $element @(0,0,100,100))
"""
    program, args = windows_ui_command()
    args[-1] = base64.b64encode((UIA_OBSERVER_SCRIPT + extra).encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        [program, *args], input=b"", capture_output=True, timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW, check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    ready, outside, inside, password, non_bmp, boundary = [
        json.loads(line) for line in result.stdout.splitlines()
    ]
    assert ready["kind"] == "ready"
    assert outside["labels_omitted"] is True and "name" not in outside
    assert "automation_id" not in outside and "class_name" not in outside
    assert inside["name"] == "Private title" and inside["automation_id"] == "private-id"
    assert password["is_password"] is True and "name" not in password
    assert non_bmp["labels_truncated"] is True
    assert non_bmp["name"] == "😀" * 127
    assert boundary["labels_truncated"] is True
    assert boundary["name"] == "a" * 254


@pytest.mark.skipif(sys.platform != "win32", reason="Windows system UIA helper")
def test_system_windows_helper_initializes_without_observing_user_windows(qtbot):
    program, arguments = windows_ui_command()
    assert program.lower().endswith("windowspowershell\\v1.0\\powershell.exe")
    assert "Bypass" not in arguments
    observer = WindowsUiObserver()
    observer.start()
    try:
        qtbot.waitUntil(lambda: observer.state != "starting", timeout=7000)
        assert observer.state == "ready"
    finally:
        _close(observer, qtbot)
