from __future__ import annotations

import subprocess
import sys

import pytest

from automation_runtime.windows_ui import UiLocator, UiSelector, WindowsUiClient
from automation_runtime.windows_ui.reporting import analyze_recording
from automation_runtime.windows_ui import transport


def _locator():
    return UiLocator(UiSelector("ControlType.Window", name="Fixture"),
                     UiSelector("ControlType.Button", automation_id="save"))


def _response(status="matched", **fields):
    return {"status": status, "candidates": [
        {"bounds": [10, 20, 40, 30], "is_enabled": True, "is_offscreen": False}
    ] if status == "matched" else [], **fields}


def _context():
    return {"steps": [{"step_id": "step-1", "source_event_ids": ["event-1"],
                       "event": {"type": "mouse_click", "uia": {
                           "source_event_id": "event-1", "status": "ok", "ancestor_path_complete": True,
                           "target": {"control_type": "ControlType.Button", "automation_id": "save",
                                      "process_id": 123, "native_window_handle": 456, "bounds": [0, 0, 2, 2]},
                           "ancestors": [{"control_type": "ControlType.Window", "name": "Fixture"}],
                       }}}]}


def test_recording_locator_excludes_ephemeral_identity_and_preserves_scope():
    assessment, = analyze_recording(_context())
    assert assessment.can_check
    serialized = assessment.locator.to_dict()
    assert UiLocator.from_dict(serialized) == _locator()
    assert "process_id" not in str(serialized) and "native_window_handle" not in str(serialized)


def test_recorded_id_is_used_literally():
    context = _context()
    context["steps"][0]["event"]["uia"]["target"]["automation_id"] = "input[redacted]"
    report, = analyze_recording(context)
    assert report.can_check and "input[redacted]" in str(report.locator.to_dict())


@pytest.mark.parametrize("change,issue", [
    (lambda e: e.update(status="pending"), "observation_pending"),
    (lambda e: e.update(status="unavailable"), "observation_unavailable"),
    (lambda e: e.update(ancestor_path_complete=False), "incomplete_ancestry"),
    (lambda e: e.update(source_event_id="wrong"), "invalid_observation"),
    (lambda e: e["target"].update(automation_id="x" * 256), "truncated_selector"),
    (lambda e: e["target"].update(is_password=True), "protected_target"),
    (lambda e: e["target"].update(automation_id=""), "weak_target"),
    (lambda e: e["ancestors"][0].update(name=""), "weak_window"),
])
def test_readiness_never_promotes_incomplete_or_protected_evidence(change, issue):
    context = _context()
    change(context["steps"][0]["event"]["uia"])
    report, = analyze_recording(context)
    assert not report.can_check and report.issues == (issue,)


def test_client_never_picks_first_ambiguous_or_partial_match():
    response = _response()
    for status in ("ambiguous", "incomplete", "unavailable"):
        response["status"] = status
        result = WindowsUiClient(query_handler=lambda *a, **kw: response).find(_locator())
        assert not result.matched and result.target is None
    response["status"] = "matched"
    response["candidates"] *= 2
    assert WindowsUiClient(query_handler=lambda *a, **kw: response).find(_locator()).status == "unavailable"


def test_wait_requires_visible_enabled_single_target():
    results = [_response("not_found"), _response(), _response()]
    results[1]["candidates"][0]["is_enabled"] = False
    seen = []

    def query(*args, **kwargs):
        seen.append(args[0])
        return results.pop(0)

    result = WindowsUiClient(query_handler=query).wait_for(_locator(), timeout=1, interval=.001)
    assert result.matched and len(seen) == 3
    no_match = WindowsUiClient(query_handler=lambda *a, **kw: _response("not_found"))
    assert no_match.wait_for(_locator(), timeout=.01, interval=.001).status == "timeout"


def test_core_import_is_qt_and_selector_independent():
    result = subprocess.run([sys.executable, "-c",
        "import sys; import automation_runtime.windows_ui; "
        "assert not any(p.startswith(('PySide6', 'screen_selector')) for p in sys.modules)"],
        capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr.decode()


@pytest.mark.parametrize("cancel_exception", [None, RuntimeError, ValueError, OSError])
def test_timeout_and_cancel_reap_hung_helper(monkeypatch, cancel_exception):
    monkeypatch.setattr(transport, "windows_ui_command", lambda *_: (
        sys.executable, ["-I", "-S", "-c", "import time; time.sleep(30)"]))
    processes = []
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(transport.subprocess, "Popen", popen)
    checks = 0

    def cancel():
        nonlocal checks
        checks += 1
        if cancel_exception is not None and checks >= 3:
            raise cancel_exception("Cancelled")

    if cancel_exception is not None:
        with pytest.raises(cancel_exception, match="Cancelled"):
            transport.query(_locator().to_dict(), timeout=1, cancel=cancel)
    else:
        assert transport.query(_locator().to_dict(), timeout=.1, cancel=cancel)["status"] == "timeout"
    assert len(processes) == 1 and processes[0].poll() is not None


# Native search algorithm exercised against a synthetic ControlView walker.
# No user's windows are enumerated and no application receives input.
_FAKE_TREE = r'''
function Node($id, $type, $name, $aid, $parent) {
    $node = [pscustomobject]@{id=$id; parent=$parent; children=(New-Object System.Collections.ArrayList);
        Current=[pscustomobject]@{IsPassword=$false; ControlType=[pscustomobject]@{ProgrammaticName=$type};
            Name=$name; AutomationId=$aid; ClassName=''; ProcessId=10; IsEnabled=$true; IsOffscreen=$false;
            BoundingRectangle=[System.Windows.Rect]::new(10,20,40,30)}}
    if ($null -ne $parent) { [void]$parent.children.Add($node) }
    return $node
}
function Same($left, $right) { return $left.id -eq $right.id }
$root = Node 'root' 'ControlType.Pane' 'Desktop' '' $null
$win = Node 'win' 'ControlType.Window' 'Fixture' '' $root
$target = Node 'button' 'ControlType.Button' 'Save' 'save' $win
__VARIANT__
$walker = [pscustomobject]@{}
$walker | Add-Member ScriptMethod GetFirstChild { param($n) if ($n.children.Count) { return $n.children[0] }; return $null }
$walker | Add-Member ScriptMethod GetParent { param($n) return $n.parent }
$walker | Add-Member ScriptMethod GetNextSibling { param($n)
    if ($null -eq $n.parent) { return $null }
    for ($j=0; $j -lt $n.parent.children.Count; $j++) {
        if ($n.parent.children[$j].id -eq $n.id) {
            if ($j+1 -lt $n.parent.children.Count) { return $n.parent.children[$j+1] }
            return $null
        }
    }
}
'''


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native helper")
@pytest.mark.parametrize("variant,status", [
    ("", "matched"),
    ("$second = Node 'second' 'ControlType.Button' 'Save' 'save' $win", "ambiguous"),
    ("$secondWindow = Node 'win2' 'ControlType.Window' 'Fixture' '' $root", "ambiguous"),
    ("$target.Current.AutomationId='different'", "not_found"),
    ("$target.Current.IsPassword=$true", "not_found"),
    ("for ($n=0; $n -lt 2050; $n++) { $null = Node ([string]$n) 'ControlType.Button' '' '' $win }", "incomplete"),
])
def test_native_search_is_scoped_unique_and_bounded(monkeypatch, variant, status):
    from automation_runtime.windows_ui.command import windows_ui_command
    from automation_runtime.windows_ui.search_script import UIA_SEARCH_SCRIPT
    script = UIA_SEARCH_SCRIPT.replace(
        "$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker\n"
        "    $root = [System.Windows.Automation.AutomationElement]::RootElement",
        _FAKE_TREE.replace("__VARIANT__", variant),
    )
    assert script != UIA_SEARCH_SCRIPT
    monkeypatch.setattr(transport, "windows_ui_command", lambda _: windows_ui_command(script))
    result = WindowsUiClient().find(_locator(), timeout=10)
    assert result.status == status, result
    if status == "matched":
        assert result.target.bounds == (10, 20, 40, 30)
