import json
import uuid
from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen.agent_core import CodegenChatRequest
from ide_interaction.codegen.agent_core.observability import (
    persist_codegen_turn_artifact,
)
from ide_interaction.codegen.agent_core.openhands_backend import (
    OpenHandsCodegenChatBackend,
)


def test_local_conversation_receives_durable_resume_identity(tmp_path):
    settings_manager = SimpleNamespace(
        get_setting=lambda _key, default=None, **_kwargs: default
    )
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=settings_manager,
    )
    captured = {}

    class LocalConversation:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=tmp_path / "workspace",
        conversation_id="session-conversation",
        persistence_dir=tmp_path / "conversations",
    )

    backend._create_conversation(
        primitives={"LocalConversation": LocalConversation},
        agent=object(),
        request=request,
        runtime_paths=SimpleNamespace(workspace_root=request.workspace_root),
        callbacks=[object()],
        token_callbacks=[object()],
    )

    assert captured["persistence_dir"] == request.persistence_dir
    assert captured["delete_on_close"] is False
    assert len(captured["token_callbacks"]) == 1
    assert captured["conversation_id"] == uuid.uuid5(
        uuid.NAMESPACE_URL,
        "screph-codegen:session-conversation",
    )
    assert captured["tags"] == {"host": "screph", "surface": "codegen"}


def test_message_event_is_exposed_in_agent_timeline():
    class MessageEvent:
        source = "agent"
        llm_message = SimpleNamespace(
            content=(SimpleNamespace(text="Working on the change"),)
        )

    entry = OpenHandsCodegenChatBackend._event_to_timeline_entry(
        MessageEvent(),
        {
            "MessageEvent": MessageEvent,
            "TaskTrackerTool": SimpleNamespace(name="task_tracker"),
        },
    )

    assert entry == {
        "kind": "agent_message",
        "tool_name": "",
        "summary": "Working on the change",
    }


def test_turn_artifact_is_atomic_bounded_and_preserves_text(tmp_path):
    target = persist_codegen_turn_artifact(
        persistence_dir=tmp_path,
        conversation_id="conversation-1",
        turn_id="turn-1",
        outcome="success",
        tool_policy="edit",
        steps=[{"kind": "action", "summary": "api_key=very-secret"}],
        timeline=[{"kind": "agent_message", "summary": "done"}],
        usage={"total_tokens": 9},
        cost={"usd": 0.1},
        workspace_changes=[{"path": "main.py"}],
        recovery={"checkpointed": True},
    )

    assert target == (
        tmp_path
        / "screph_observability"
        / "conversation-1"
        / "turn-1.json"
    )
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["schema"] == "screph.codegen.agent.turn.v1"
    assert payload["usage"]["total_tokens"] == 9
    assert payload["steps"][0]["summary"] == "api_key=very-secret"
    assert list(target.parent.glob("*.tmp")) == []
