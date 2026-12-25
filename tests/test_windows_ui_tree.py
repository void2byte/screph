from __future__ import annotations

import subprocess
import sys

import pytest

from automation_runtime.windows_ui import UiSelector, WindowsUiClient
from automation_runtime.windows_ui import transport


def _window():
    return UiSelector("ControlType.Window", name="Fixture")


def _node(index=0, parent=None, path=None, **fields):
    return {"index": index, "parent_index": parent, "path": path or [],
            "control_type": "ControlType.Window" if index == 0 else "ControlType.ListItem",
            "automation_id": "", "name": "Fixture" if index == 0 else "document.txt",
            "class_name": "", "bounds": [10, 20, 40, 30], "is_enabled": True,
            "is_offscreen": False, "is_selected": None, "labels_truncated": False, **fields}


def _response(**fields):
    return {"status": "complete", "reason": "",
            "window": {"process_id": 10, "native_window_handle": 42},
            "nodes": [_node(), _node(1, 0, [0])], **fields}


def _client(response):
    return WindowsUiClient(tree_query_handler=lambda *a, **kw: response)


def test_tree_exposes_current_metadata_and_ordered_parent_paths():
    response = _response()
    response["nodes"][1].update(is_offscreen=True, bounds=None, is_selected=True)
    result = _client(response).inspect_tree(_window())
    assert result.complete
    assert result.window.process_id == 10 and result.window.native_window_handle == 42
    assert result.nodes[1].parent_index == 0 and result.nodes[1].path == (0,)
    assert result.nodes[1].bounds is None and result.nodes[1].is_offscreen
    assert result.nodes[1].is_selected is True


@pytest.mark.parametrize("status", ["not_found", "ambiguous", "unavailable", "timeout", "cancelled"])
def test_noncomplete_status_never_exposes_a_tree(status):
    result = _client({"status": status, "reason": "fixture"}).inspect_tree(_window())
    assert result.status == status and not result.complete and result.nodes == ()
    assert _client(_response(status=status)).inspect_tree(_window()).status == "unavailable"


def test_partial_tree_is_diagnostic_only_and_request_is_bounded():
    seen = []

    def query(window, **kwargs):
        seen.append((window, kwargs))
        return _response(status="incomplete", reason="depth_limit")

    result = WindowsUiClient(tree_query_handler=query).inspect_tree(_window(), max_nodes=7, max_depth=2)
    assert not result.complete and result.reason == "depth_limit" and len(result.nodes) == 2
    assert seen == [(_window().to_dict(), {"timeout": 3.0, "max_nodes": 7, "max_depth": 2, "cancel": None})]


@pytest.mark.parametrize("fields", [
    {"status": "matched"}, {"status": []}, {"nodes": "bad"}, {"nodes": []},
    {"window": None}, {"window": {"process_id": True, "native_window_handle": 42}},
    {"nodes": [_node(), _node(1, 0, [0], bounds=[0, 0, 0, 0])]},
    {"nodes": [_node(), _node(1, 0, [0], bounds=[0, 0, float("nan"), 2])]},
    {"nodes": [_node(), _node(1, True, [0])]},
    {"nodes": [_node(), _node(1, 0, [0], is_selected=1)]},
    {"nodes": [_node(), _node(1, 0, [0], name="😀" * 128)]},
    {"nodes": [_node(), _node(1, 0, [0], name="\ud800")]},
    {"nodes": [_node(), _node(1, 0, [0]), _node(2, 0, [0])]},
    {"nodes": [_node(), _node(1, 0, [0, 1])]},
    {"nodes": [_node(name="Different")]},
    {"nodes": [_node(), _node(1, 0, [0], vertically_scrollable=True, vertical_scroll_percent=-1)]},
    {"nodes": [_node(), _node(1, 0, [0], vertically_scrollable=False, vertical_scroll_percent=0)]},
    {"nodes": [_node(), _node(1, 0, [0], vertically_scrollable=1, vertical_scroll_percent=100)]},
    {"nodes": [_node(), _node(1, 0, [0], vertical_scroll_percent=50)]},
    {"nodes": [_node(), _node(1, 0, [0], vertically_scrollable=True, vertical_scroll_percent=float("nan"))]},
    {"nodes": [_node(), _node(1, 0, [0], horizontally_scrollable=1)]},
])
def test_malformed_tree_is_rejected(fields):
    result = _client(_response(**fields)).inspect_tree(_window())
    assert result.status == "unavailable" and result.reason == "invalid_response"
    assert not result.nodes and result.window is None


@pytest.mark.parametrize("options", [
    {"max_nodes": 0}, {"max_nodes": 2049}, {"max_nodes": True}, {"max_nodes": 2.0},
    {"max_depth": -1}, {"max_depth": 33}, {"max_depth": True},
    {"timeout": 0}, {"timeout": 61}, {"timeout": float("inf")}, {"timeout": True}, {"timeout": "3"},
])
def test_invalid_limits_do_not_start_helper(options):
    def query(*args, **kwargs):
        pytest.fail("Invalid requests must not inspect UI")

    with pytest.raises(ValueError):
        WindowsUiClient(tree_query_handler=query).inspect_tree(_window(), **options)


@pytest.mark.parametrize("window,exception", [
    (None, TypeError), (UiSelector("ControlType.Button", name="Fixture"), ValueError),
    (UiSelector("ControlType.Window"), ValueError),
])
def test_invalid_window_scope(window, exception):
    with pytest.raises(exception):
        _client(_response()).inspect_tree(window)


def test_response_cannot_exceed_requested_limits():
    assert _client(_response()).inspect_tree(_window(), max_nodes=1).status == "unavailable"
    assert _client(_response()).inspect_tree(_window(), max_depth=0).status == "unavailable"


def test_cancel_propagates_before_request_and_after_response():
    calls = []

    def cancel():
        calls.append("cancel")
        if len(calls) == 2:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        _client(_response()).inspect_tree(_window(), cancel=cancel)
    assert len(calls) == 2


@pytest.mark.parametrize("cancelled", [False, True])
def test_tree_hung_provider_is_reaped(monkeypatch, cancelled):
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
        if cancelled and checks >= 3:
            raise RuntimeError("cancelled")

    if cancelled:
        with pytest.raises(RuntimeError, match="cancelled"):
            WindowsUiClient().inspect_tree(_window(), cancel=cancel)
    else:
        assert WindowsUiClient().inspect_tree(_window(), timeout=.1).status == "timeout"
    assert len(processes) == 1 and processes[0].poll() is not None


# Substitute only the desktop/walker construction. Native helper logic runs
# against owned synthetic objects; no user's UI is read or controlled.
_FAKE_TREE = r'''
function Node($id, $type, $name, $aid, $parent) {
    $node = [pscustomobject]@{id=$id; parent=$parent; children=(New-Object System.Collections.ArrayList);
        Selected=$null; ScrollSupported=$false; Scrollable=$false; ScrollPercent=-1; HorizontalScrollable=$false; Current=[pscustomobject]@{IsPassword=$false;
            ControlType=[pscustomobject]@{ProgrammaticName=$type}; NativeWindowHandle=42;
            Name=$name; AutomationId=$aid; ClassName=''; ProcessId=10; IsEnabled=$true; IsOffscreen=$false;
            BoundingRectangle=[System.Windows.Rect]::new(10,20,40,30)}}
    $node | Add-Member ScriptMethod TryGetCurrentPattern { param($kind, $out)
        if ($kind -eq [System.Windows.Automation.ScrollPattern]::Pattern) {
            if (-not $this.ScrollSupported) { return $false }
            $out.Value = [pscustomobject]@{Current=[pscustomobject]@{
                VerticallyScrollable=$this.Scrollable; VerticalScrollPercent=$this.ScrollPercent;
                HorizontallyScrollable=$this.HorizontalScrollable}}
            return $true
        }
        if ($null -eq $this.Selected) { return $false }
        $out.Value = [pscustomobject]@{Current=[pscustomobject]@{IsSelected=$this.Selected}}
        return $true
    }
    if ($null -ne $parent) { [void]$parent.children.Add($node) }
    return $node
}
$root = Node 'root' 'ControlType.Pane' 'Desktop' '' $null
$win = Node 'win' 'ControlType.Window' 'Fixture' '' $root
$target = Node 'item' 'ControlType.ListItem' 'document.txt' 'file' $win
__VARIANT__
$walker = [pscustomobject]@{}
$walker | Add-Member ScriptMethod GetFirstChild { param($n) if ($n.children.Count) { return $n.children[0] }; return $null }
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
@pytest.mark.parametrize("variant,options,status,reason", [
    ("", {}, "complete", ""),
    ("$target.Selected=$true", {}, "complete", ""),
    ("$target.Current.ControlType.ProgrammaticName='ControlType.List'; $target.ScrollSupported=$true; $target.Scrollable=$true; $target.ScrollPercent=100", {}, "complete", ""),
    ("$target.Current.ControlType.ProgrammaticName='ControlType.Pane'; $target.ScrollSupported=$true", {}, "complete", ""),
    ("$target.Current.ControlType.ProgrammaticName='ControlType.List'; $target.ScrollSupported=$true; $target.HorizontalScrollable=$true", {}, "complete", ""),
    ("$target.Current.IsOffscreen=$true; $target.Current.BoundingRectangle=[System.Windows.Rect]::Empty", {}, "complete", ""),
    ("$target.Current.Name=('x'*254)+[char]::ConvertFromUtf32(128512)", {}, "complete", ""),
    ("$win.Current.Name='Changed'", {}, "not_found", "window_not_found"),
    ("$second = Node 'win2' 'ControlType.Window' 'Fixture' '' $root", {}, "ambiguous", "multiple_windows"),
    ("$target.Current.IsPassword=$true; $target.Current.PSObject.Properties.Remove('Name')", {}, "incomplete", "protected_control"),
    ("", {"max_nodes": 1}, "incomplete", "node_limit"),
    ("", {"max_depth": 0}, "incomplete", "depth_limit"),
    ("", {"max_nodes": 2, "max_depth": 1}, "complete", ""),
    ("$target.Current.ProcessId=11; $null=Node 'other' 'ControlType.Button' 'External' '' $target", {}, "complete", ""),
    ("for ($n=0; $n -lt 128; $n++) { $null=Node ([string]$n) 'ControlType.Window' 'Other' '' $root }", {}, "incomplete", "window_limit"),
])
def test_native_tree_is_read_only_scoped_and_bounded(monkeypatch, variant, options, status, reason):
    from automation_runtime.windows_ui.command import windows_ui_command
    from automation_runtime.windows_ui.tree_script import UIA_TREE_SCRIPT

    script = UIA_TREE_SCRIPT.replace(
        "$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker\n"
        "    $root = [System.Windows.Automation.AutomationElement]::RootElement",
        _FAKE_TREE.replace("__VARIANT__", variant),
    )
    assert script != UIA_TREE_SCRIPT
    monkeypatch.setattr(transport, "windows_ui_command", lambda _: windows_ui_command(script))
    result = WindowsUiClient().inspect_tree(_window(), timeout=10, **options)
    assert (result.status, result.reason) == (status, reason), result
    if result.complete:
        assert result.nodes[0].bounds == (10, 20, 40, 30)
        if "Selected=$true" in variant:
            assert result.nodes[1].is_selected is True
        if "ScrollPercent=100" in variant:
            assert result.nodes[1].vertically_scrollable is True and result.nodes[1].vertical_scroll_percent == 100
        elif "ScrollSupported=$true" in variant:
            assert result.nodes[1].vertically_scrollable is False and result.nodes[1].vertical_scroll_percent == -1
        if "HorizontalScrollable=$true" in variant:
            assert result.nodes[1].horizontally_scrollable is True
        if "IsOffscreen=$true" in variant:
            assert result.nodes[1].is_offscreen and result.nodes[1].bounds is None
        if "ConvertFromUtf32" in variant:
            assert result.nodes[1].name == "x" * 254 and result.nodes[1].labels_truncated
        if "ProcessId=11" in variant:
            assert len(result.nodes) == 1
