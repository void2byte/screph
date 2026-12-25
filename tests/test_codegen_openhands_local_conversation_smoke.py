import pytest

from ide_interaction.codegen.agent_core import (
    probe_openhands_runtime,
    run_openhands_local_conversation_smoke,
)


def test_openhands_local_conversation_smoke_runs_when_runtime_is_ready():
    probe = probe_openhands_runtime(try_import=True)
    if not probe.layout.present or not probe.runtime_ready:
        pytest.skip("Vendored OpenHands runtime is not ready in this environment.")

    result = run_openhands_local_conversation_smoke()

    assert result.final_status == "finished"
    assert result.assistant_text == "openhands local smoke ok"
    assert result.event_count >= 3
    assert result.tool_names == (
        "screph_workspace",
        "screph_search",
        "screph_file",
        "screph_command",
        "screph_context",
        "task_tracker",
    )
