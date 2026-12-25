from __future__ import annotations

import os
import time

import pytest

from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService


def test_workspace_command_uses_controlled_process_host_and_preserves_result_fields(
    tmp_path,
):
    command = "Write-Output 'workspace-команда'" if os.name == "nt" else "printf workspace-command"

    result = WorkspaceToolService(workspace_root=tmp_path).execute(
        {
            "tool": "command",
            "command": command,
            "timeout_seconds": 5,
        }
    )

    assert result.is_error is False
    assert result.data["shell"] in {"powershell", "bash"}
    assert result.data["exit_code"] == 0
    assert ("workspace-команда" if os.name == "nt" else "workspace-command") in result.data["stdout"]
    assert result.data["process_tree_cleanup"] in {
        "job_terminated_and_closed",
        "process_group_already_empty",
        "process_group_kill_sent",
    }


@pytest.mark.skipif(os.name != "nt", reason="Windows Job ownership is required")
def test_workspace_command_cancellation_drains_descendant_before_return(tmp_path):
    started = tmp_path / "child-started.txt"
    started_path = str(started).replace("'", "''")
    command = (
        "$child = Start-Process -FilePath $env:ComSpec "
        "-ArgumentList @('/c', 'ping -n 30 127.0.0.1 > nul') -PassThru; "
        f"Set-Content -LiteralPath '{started_path}' -Value $child.Id; "
        "Start-Sleep -Seconds 30"
    )

    result = WorkspaceToolService(
        workspace_root=tmp_path,
        should_stop=started.exists,
    ).execute(
        {"tool": "command", "command": command, "timeout_seconds": 10}
    )

    assert started.exists()
    child_pid = int(started.read_text(encoding="utf-8").strip())
    assert result.is_error is True
    assert result.error_code == "command_cancelled"
    assert result.data["cancelled"] is True
    assert result.data["process_tree_cleanup"] == "job_terminated_and_closed"
    time.sleep(0.2)
    assert not _windows_process_is_running(child_pid), (
        "a command descendant outlived the controlled process receipt"
    )


def _windows_process_is_running(pid: int) -> bool:
    import ctypes

    process_query_limited_information = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(
        process_query_limited_information, False, int(pid)
    )
    if not handle:
        return False
    ctypes.windll.kernel32.CloseHandle(handle)
    return True
