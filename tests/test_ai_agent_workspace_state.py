from __future__ import annotations

import json

import pytest

from ai_agent.chat.workspace_state import (
    AgentWorkspaceState,
    AgentWorkspaceStateError,
    AgentWorkspaceStateStore,
)


def test_workspace_state_missing_file_returns_declared_defaults(tmp_path):
    state = AgentWorkspaceStateStore(tmp_path / "workspace_state.json").load()

    assert state == AgentWorkspaceState()


def test_workspace_state_round_trip_is_atomic(tmp_path):
    path = tmp_path / "workspace_state.json"
    store = AgentWorkspaceStateStore(path)

    store.save(
        AgentWorkspaceState(
            selected_session_id="session_123",
            active_tab="actions",
        )
    )
    restored = store.load()

    assert restored.selected_session_id == "session_123"
    assert restored.active_tab == "actions"
    assert not path.with_suffix(".json.tmp").exists()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"schema_version": 2, "active_tab": "chat"},
        {"schema_version": 1, "active_tab": "unknown"},
    ],
)
def test_workspace_state_invalid_payload_is_explicit_error(tmp_path, payload):
    path = tmp_path / "workspace_state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(AgentWorkspaceStateError):
        AgentWorkspaceStateStore(path).load()


def test_workspace_state_malformed_json_is_explicit_error(tmp_path):
    path = tmp_path / "workspace_state.json"
    path.write_text("{broken", encoding="utf-8")

    with pytest.raises(AgentWorkspaceStateError):
        AgentWorkspaceStateStore(path).load()
