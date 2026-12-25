from __future__ import annotations

import json
from pathlib import Path

from ide_interaction.codegen.gui.shell_services import (
    CodegenProjectStateStore,
    CodegenWidgetShellController,
    CodegenWidgetShellServices,
    build_codegen_widget_shell_controller,
    build_codegen_widget_shell_services,
)
from ide_interaction.codegen.local_state_service import CodegenLocalStateService


def test_codegen_project_state_store_roundtrip(tmp_path):
    project_json = tmp_path / "project" / "demo.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text("{}", encoding="utf-8")
    output_dir = tmp_path / "out"

    store = CodegenProjectStateStore()
    conversation_id = "codex-profile-workspace"
    state_path = store.save(
        project_json=project_json,
        output_dir=output_dir,
        conversation_id=conversation_id,
        chat_messages=(
            {"role": "user", "content": "build"},
            {"role": "assistant", "content": "ok"},
        ),
        materials=(
            {"id": "m1", "title": "draft", "is_draft": False},
            {"id": "m2", "title": "final", "is_draft": False},
        ),
        agent_plan={
            "raw_text": "1. Inspect\n2. Patch",
            "source": "response",
            "items": (
                {"id": "p1", "index": 1, "text": "Inspect"},
                {"id": "p2", "index": 2, "text": "Patch"},
            ),
        },
        agent_steps=(
            {"id": "s1", "index": 1, "tool_name": "screph_search", "summary": "Find usages"},
        ),
        edit_history=(
            {
                "file_path": "main.py",
                "before_code": "before",
                "after_code": "after",
                "before_exists": True,
                "after_exists": True,
                "request_id": "request-1",
            },
        ),
    )

    assert state_path == project_json.parent / ".screph_codegen_state.json"
    snapshot = store.load(project_json, conversation_id=conversation_id)
    assert snapshot is not None
    assert snapshot.project_json == project_json
    assert snapshot.output_dir == output_dir
    assert list(snapshot.chat_messages) == [
        {"role": "user", "content": "build"},
        {"role": "assistant", "content": "ok"},
    ]
    assert [item["id"] for item in snapshot.materials] == ["m1", "m2"]
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    assert payload["schema"] == "screph.codegen.project_state"
    assert payload["schema_version"] == 2
    assert [item["id"] for item in payload["materials"]] == ["m1", "m2"]
    assert list(payload["conversation_scopes"]) == [conversation_id]
    assert "chat_messages" not in payload
    assert "artifacts" not in payload
    assert snapshot.agent_plan["source"] == "response"
    assert [item["id"] for item in snapshot.agent_plan["items"]] == ["p1", "p2"]
    assert [item["id"] for item in snapshot.agent_steps] == ["s1"]
    assert snapshot.edit_history[0]["request_id"] == "request-1"


def test_codegen_project_state_store_scopes_chat_and_agent_activity_by_conversation(tmp_path):
    project_json = tmp_path / "project" / "demo.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text("{}", encoding="utf-8")
    store = CodegenProjectStateStore()
    shared_materials = ({"id": "input", "title": "Input", "is_draft": False},)
    edit_history = ({"file_path": "result.json", "request_id": "turn-2"},)

    store.save(
        project_json=project_json,
        output_dir=project_json.parent,
        conversation_id="session-openhands-profile-a",
        chat_messages=({"role": "user", "content": "OpenHands request"},),
        materials=shared_materials,
        agent_plan={"source": "openhands"},
        agent_steps=({"id": "openhands-step"},),
        edit_history=edit_history,
    )
    state_file = store.save(
        project_json=project_json,
        output_dir=project_json.parent,
        conversation_id="session-codex-profile-b",
        chat_messages=({"role": "user", "content": "Codex request"},),
        materials=shared_materials,
        agent_plan={"source": "codex"},
        agent_steps=({"id": "codex-step"},),
        edit_history=edit_history,
    )

    openhands = store.load(project_json, conversation_id="session-openhands-profile-a")
    codex = store.load(project_json, conversation_id="session-codex-profile-b")
    unmatched = store.load(project_json, conversation_id="session-other-profile")

    assert openhands is not None and codex is not None and unmatched is not None
    assert openhands.chat_messages[0]["content"] == "OpenHands request"
    assert openhands.agent_plan == {"source": "openhands"}
    assert openhands.agent_steps[0]["id"] == "openhands-step"
    assert codex.chat_messages[0]["content"] == "Codex request"
    assert codex.agent_plan == {"source": "codex"}
    assert codex.agent_steps[0]["id"] == "codex-step"
    assert unmatched.chat_messages == ()
    assert unmatched.agent_plan == {}
    assert unmatched.agent_steps == ()
    assert [item["id"] for item in unmatched.materials] == ["input"]
    assert unmatched.edit_history[0]["request_id"] == "turn-2"

    payload = json.loads(state_file.read_text(encoding="utf-8"))
    assert set(payload["conversation_scopes"]) == {
        "session-openhands-profile-a",
        "session-codex-profile-b",
    }
    assert "chat_messages" not in payload
    assert "agent_plan" not in payload
    assert "agent_steps" not in payload


def test_codegen_project_state_store_rejects_unscoped_legacy_payload(tmp_path):
    project_json = tmp_path / "project" / "demo.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text("{}", encoding="utf-8")
    state_path = project_json.parent / ".screph_codegen_state.json"
    state_path.write_text(
        json.dumps(
            {
                "schema": "screph.codegen.project_state",
                "schema_version": 1,
                "project_json": str(project_json),
                "output_dir": "",
                "chat_messages": [
                    {"role": "assistant", "content": "legacy OpenHands reply"},
                ],
                "artifacts": [
                    {"id": "a1", "title": "legacy", "is_draft": False},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    snapshot = CodegenProjectStateStore().load(project_json)

    assert snapshot is None


def test_codegen_project_state_store_ignores_malformed_conversation_scopes(tmp_path):
    project_json = tmp_path / "project" / "demo.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text("{}", encoding="utf-8")
    state_path = project_json.parent / ".screph_codegen_state.json"
    state_path.write_text(
        json.dumps(
            {
                "schema": "screph.codegen.project_state",
                "schema_version": 2,
                "project_json": str(project_json),
                "output_dir": str(project_json.parent),
                "conversation_scopes": ["corrupt"],
                "materials": [{"id": "input"}],
                "edit_history": [{"file_path": "result.json"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    snapshot = CodegenProjectStateStore().load(
        project_json,
        conversation_id="session-codex-profile-workspace",
    )

    assert snapshot is not None
    assert snapshot.chat_messages == ()
    assert snapshot.agent_plan == {}
    assert snapshot.agent_steps == ()
    assert snapshot.materials == ({"id": "input"},)
    assert snapshot.edit_history == ({"file_path": "result.json"},)


def test_build_codegen_widget_shell_services_uses_injected_state_services(monkeypatch, tmp_path):
    class DummyHost:
        pass

    local_state = CodegenLocalStateService(store_path=str(tmp_path / "codegen_ui.json"))
    project_state = CodegenProjectStateStore()
    services = build_codegen_widget_shell_services(
        host=DummyHost(),
        append_runtime_log=lambda text: None,
        set_runtime_status=lambda status, color: None,
        set_runtime_summary=lambda summary: None,
        local_state_service=local_state,
        project_state_store=project_state,
    )

    assert isinstance(services, CodegenWidgetShellServices)
    assert services.local_state is local_state
    assert services.project_state_store is project_state
    assert services.document_store is not None
    assert services.file_runner_manager is not None


def test_build_codegen_widget_shell_controller_reuses_shell_services(tmp_path):
    local_state = CodegenLocalStateService(store_path=str(tmp_path / "codegen_ui.json"))
    services = CodegenWidgetShellServices(
        history=object(),
        chat_transcript=object(),
        task_manager=object(),
        document_store=object(),
        file_runner_manager=object(),
        local_state=local_state,
        project_state_store=CodegenProjectStateStore(),
    )

    controller = build_codegen_widget_shell_controller(shell_services=services)

    assert isinstance(controller, CodegenWidgetShellController)
    assert controller.local_state is local_state


def test_codegen_widget_shell_controller_project_state_file(tmp_path):
    controller = CodegenWidgetShellController(
        local_state=CodegenLocalStateService(store_path=str(tmp_path / "codegen_ui.json")),
        project_state_store=CodegenProjectStateStore(),
    )
    project_json = tmp_path / "project" / "demo.json"
    project_json.parent.mkdir(parents=True)

    assert controller.project_state_file(project_json) == project_json.parent / ".screph_codegen_state.json"
