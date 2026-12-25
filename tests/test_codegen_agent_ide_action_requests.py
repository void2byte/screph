from __future__ import annotations

from types import SimpleNamespace

import pytest

from ide_interaction.codegen import pro_agent_server
from ide_interaction.codegen.agent_ide import (
    AgentIdeActionRequest,
    AgentIdeActionRequestStore,
    AgentIdeActionResolution,
)


def _request(*, request_id: str = "request_1") -> AgentIdeActionRequest:
    return AgentIdeActionRequest.create(
        request_id=request_id,
        session_id="session_1",
        conversation_id="conversation_1",
        target="ai_agent",
        kind="consultation",
        title="Review the plan",
        prompt="Check whether the proposed flow is safe.",
    )


def test_action_request_store_persists_and_resolves_terminal_record(tmp_path):
    store = AgentIdeActionRequestStore(tmp_path / "requests")
    submitted = store.submit(_request())

    assert submitted.status == "pending"
    assert store.get("request_1") == submitted
    assert store.list_records(
        statuses=("pending",),
        targets=("ai_agent",),
        session_id="session_1",
        conversation_id="conversation_1",
    ) == [submitted]

    resolution = AgentIdeActionResolution.create(
        request_id="request_1",
        status="resolved",
        responder="ai_agent",
        message="The flow is safe after confirmation.",
    )
    resolved = store.resolve(resolution)

    assert resolved.status == "resolved"
    assert resolved.resolution == resolution
    assert AgentIdeActionRequestStore(tmp_path / "requests").get("request_1") == resolved
    with pytest.raises(ValueError, match="already terminal"):
        store.resolve(
            AgentIdeActionResolution.create(
                request_id="request_1",
                status="rejected",
                responder="user",
            )
        )


def test_action_request_store_rejects_unbounded_path_identity(tmp_path):
    store = AgentIdeActionRequestStore(tmp_path / "requests")

    with pytest.raises(ValueError, match="bounded identifier"):
        store.get("../outside")


def test_openhands_feedback_tool_uses_non_conflicting_request_kind(tmp_path):
    from ide_interaction.codegen.agent_core.openhands_action_request_tool import (
        ScrephActionRequestAction,
        ScrephActionRequestExecutor,
    )

    executor = ScrephActionRequestExecutor(
        store_path=tmp_path / "requests",
        session_id="session_1",
        conversation_id="conversation_1",
    )
    observation = executor(
        ScrephActionRequestAction(
            command="create",
            target="ai_agent",
            request_kind="consultation",
            title="Check project state",
            prompt="Confirm whether the selected Screph project is ready.",
        )
    )

    assert observation.is_error is False
    assert observation.request_kind == "consultation"
    record = AgentIdeActionRequestStore(tmp_path / "requests").get(
        observation.request_id
    )
    assert record.request.target == "ai_agent"
    assert record.request.kind == "consultation"


def test_pro_agent_action_request_rpc_lists_and_resolves(monkeypatch, tmp_path):
    paths = SimpleNamespace(action_requests_dir=tmp_path / "requests")
    store = AgentIdeActionRequestStore(paths.action_requests_dir)
    store.submit(
        AgentIdeActionRequest.create(
            request_id="request_action",
            session_id="session_1",
            conversation_id="conversation_1",
            target="screph",
            kind="action",
            title="Open the selected workspace",
            prompt="Open the workspace after user confirmation.",
            action_kind="codegen.open_workspace",
            payload={"workspace": str(tmp_path)},
        )
    )
    monkeypatch.setattr(
        pro_agent_server,
        "list_codegen_instances",
        lambda clean_stale=True: [SimpleNamespace(session_id="session_1")],
    )
    monkeypatch.setattr(
        pro_agent_server,
        "build_codegen_session_paths",
        lambda session_id: paths,
    )

    listed = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "list",
            "method": "codegen.action_requests.list",
            "params": {},
        }
    )

    assert listed["result"]["requests"][0]["request"]["request_id"] == "request_action"

    mismatch = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "bad",
            "method": "codegen.action_requests.resolve",
            "params": {
                "session_id": "session_1",
                "request_id": "request_action",
                "action_kind": "codegen.list_sessions",
                "status": "resolved",
                "responder": "screph",
            },
        }
    )
    assert mismatch["error"]["code"] == 5000
    assert store.get("request_action").status == "pending"

    resolved = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "resolve",
            "method": "codegen.action_requests.resolve",
            "params": {
                "session_id": "session_1",
                "request_id": "request_action",
                "action_kind": "codegen.open_workspace",
                "status": "resolved",
                "responder": "screph",
                "message": "Workspace opened.",
                "payload": {"status": "applied"},
            },
        }
    )

    assert resolved["result"]["record"]["status"] == "resolved"
    assert store.get("request_action").resolution.message == "Workspace opened."
