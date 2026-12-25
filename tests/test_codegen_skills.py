"""Offline Code skills contract, native inputs and host authority boundaries."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from ide_interaction.codegen.agent_core.codex_tools import CodegenCodexTools
from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
from runtime.agent_skills import SkillLibrary
from runtime.agent_skills.models import SkillEntry
from test_codegen_codex_backend import backend_runtime, host_factory, _request


@pytest.fixture
def skill_catalog(tmp_path, monkeypatch):
    directory = tmp_path / ".agents" / "skills" / "code-checks"
    directory.mkdir(parents=True)
    path = directory / "SKILL.md"
    path.write_text("---\nname: code-checks\ndescription: Check code\n---\nRead the project checks.\n", encoding="utf-8")
    entries = [SkillEntry("code-checks", "Check code", str(path.resolve()), "repo", True)]
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *_args, **_kwargs: (list(entries), [], [], "fixture"))
    monkeypatch.setattr(SkillLibrary, "_scope_identity", lambda *_args, **_kwargs: (str(tmp_path), False, str(tmp_path)))
    return path, entries


def test_codegen_codex_native_skill_input_catalog_and_permissions(backend_runtime, skill_catalog, tmp_path):
    backend, host, _ = backend_runtime
    path, _entries = skill_catalog
    result = backend.execute_chat(request=replace(_request(tmp_path),
        user_message="codex-fixture-mutate $code-checks", selected_skill_paths=(str(path),)))
    assert result["success"], result["details"]
    requests = host.rpc.request("fixture/inspect")["requests"]
    start = next(item["params"] for item in requests if item["method"] == "thread/start")
    turn = next(item["params"] for item in requests if item["method"] == "turn/start")
    assert "Check code" in start["baseInstructions"]
    assert str(path) not in start["baseInstructions"]
    assert str(path.parent.parent) not in start["baseInstructions"]
    assert "skill_ref" in start["baseInstructions"]
    assert "screph_skills" in start["config"]["mcp_servers"]["screph_code"]["enabled_tools"]
    assert start["config"]["features.shell_tool"] is False
    assert turn["input"][1:] == [{"type": "skill", "name": "code-checks", "path": str(path)}]


def test_disabled_explicit_skill_stops_codegen_before_native_dispatch(backend_runtime, skill_catalog, tmp_path):
    backend, host, _ = backend_runtime
    path, entries = skill_catalog
    entries[0] = replace(entries[0], enabled=False)
    result = backend.execute_chat(request=replace(_request(tmp_path), user_message="$code-checks inspect"))
    assert not result["success"]
    assert "disabled" in result["details"]
    assert not any(item["method"] in {"thread/start", "turn/start"}
                   for item in host.rpc.request("fixture/inspect")["requests"])
    assert not (tmp_path / "generated_by_fixture_1.py").exists()


def test_codegen_mcp_skill_reads_close_with_turn_and_do_not_grant_commands(skill_catalog, tmp_path):
    path, entries = skill_catalog
    turn = SkillLibrary(object()).prepare_turn("inspect")
    tools = CodegenCodexTools(request=CodegenChatRequest(system_prompt="", user_message="inspect", tool_policy="read_only"),
        context={}, workspace_root=tmp_path, write_policy=None, dirty_buffer_guards=[],
        journal=WorkspaceChangeJournal(tmp_path), skill_turn=turn)
    assert "screph_command" not in {spec.name for spec in tools.catalog()}
    spec = next(spec for spec in tools.catalog() if spec.name == "screph_skills")
    assert "skill_ref" in spec.input_schema["properties"]
    assert "path" not in spec.input_schema["properties"]
    catalog = json.loads(tools.call_tool("screph_skills", {"command": "list"}).content[0]["text"])
    entry = catalog["skills"][0]
    assert "path" not in entry and "id" not in entry and "interface" not in entry
    ref = entry["skill_ref"]
    read = tools.call_tool("screph_skills", {"command": "read", "skill_ref": ref})
    payload = json.loads(read.content[0]["text"])
    assert "Read the project checks" in payload["text"]
    assert payload["skill_ref"] == ref and "path" not in payload
    assert str(path.parent.parent) not in json.dumps([catalog, payload])
    with pytest.raises(RuntimeError, match="outside this turn"):
        tools.call_tool("screph_skills", {"command": "read", "skill_ref": str(path)})
    from jsonschema.exceptions import ValidationError
    with pytest.raises(ValidationError):
        tools.call_tool("screph_skills", {"command": "read", "path": str(path)})
    entries[0] = replace(entries[0], enabled=False)
    with pytest.raises(RuntimeError, match="disabled"):
        tools.call_tool("screph_skills", {"command": "read", "skill_ref": ref})
    tools.close()
    with pytest.raises(RuntimeError, match="ended"):
        turn.call({"command": "list"})
    with pytest.raises(RuntimeError, match="closed"):
        tools.call_tool("screph_skills", {"command": "list"})


def test_codegen_request_builder_captures_controller_skill_selection(qtbot, tmp_path):
    from test_codegen_chat_request_builder import _DummyRequestWidget
    widget = _DummyRequestWidget(tmp_path)
    qtbot.addWidget(widget)
    selected = (str(tmp_path / "SKILL.md"),)
    widget.agent_chat_controller._skills_controller = SimpleNamespace(selected_paths=lambda text: selected if "$code-checks" in text else ())
    request = widget.agent_chat_controller.build_request(user_message="$code-checks inspect")
    assert request.selected_skill_paths == selected
    assert widget.agent_chat_controller.build_request(user_message="ordinary turn").selected_skill_paths == ()


def _offline_openhands_backend(tmp_path, monkeypatch):
    from ide_interaction.codegen.agent_core.openhands_backend_smoke import _DeterministicSmokeBackend
    import ide_interaction.codegen.agent_core.openhands_backend as module
    backend = _DeterministicSmokeBackend()
    staging = tmp_path / ".screph_openhands" / "staged"
    staging.mkdir(parents=True)
    monkeypatch.setattr(backend, "_build_runtime_paths", lambda _: SimpleNamespace(workspace_root=tmp_path, staging_root=staging))
    monkeypatch.setattr(module, "require_governed_openhands_agent", lambda _: None)
    return backend


def test_openhands_shared_skill_body_is_raw_and_lease_ends(skill_catalog, tmp_path, monkeypatch):
    from runtime.agent_skills.openhands_tools import _leases
    backend = _offline_openhands_backend(tmp_path, monkeypatch)
    path, _ = skill_catalog
    body = path.read_text(encoding="utf-8") + "\n!`touch never-run-sentinel`\n"
    path.write_text(body, encoding="utf-8")
    request = CodegenChatRequest(system_prompt="", user_message="$code-checks inspect",
        workspace_root=tmp_path, conversation_id="code-skill-test")
    result = backend.execute_chat(request=request)
    assert result["success"], result["details"]
    message = backend.last_conversation.sent_messages[0]
    assert "Check code" in message and body.strip() in message.replace("\r\n", "\n")
    assert "skill_ref" in message
    assert str(path) not in message and str(path.parent.parent) not in message
    assert not (tmp_path / "never-run-sentinel").exists()
    assert str(backend._native_conversation_id(request.conversation_id)) not in _leases
    assert backend.last_conversation.closed


def test_remote_openhands_ordinary_turn_keeps_running_without_host_catalog(tmp_path, monkeypatch):
    backend = _offline_openhands_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend, "_openhands_workspace_configuration", lambda: SimpleNamespace(mode="remote_shared"))
    def forbidden_catalog(*_args, **_kwargs):
        raise AssertionError("Ordinary remote turns must not attach host skill context")
    monkeypatch.setattr(SkillLibrary, "prepare_turn", forbidden_catalog)
    request = CodegenChatRequest(system_prompt="", user_message="Inspect workspace", workspace_root=tmp_path)
    result = backend.execute_chat(request=request)
    assert result["success"], result["details"]
    assert "Available skills" not in backend.last_conversation.sent_messages[0]


def test_remote_openhands_explicit_skill_fails_before_conversation(skill_catalog, tmp_path, monkeypatch):
    backend = _offline_openhands_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(backend, "_openhands_workspace_configuration", lambda: SimpleNamespace(mode="remote_shared"))
    request = CodegenChatRequest(system_prompt="", user_message="$code-checks inspect", workspace_root=tmp_path)
    result = backend.execute_chat(request=request)
    assert not result["success"]
    assert "unsupported_remote_skills" in result["details"]
    assert backend.last_conversation is None


def test_workspace_task_prefills_local_backend_preserves_draft_without_dispatch(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QComboBox, QTextEdit, QWidget
    from ide_interaction.codegen import workspace_entry
    parent = QWidget()
    qtbot.addWidget(parent)
    combo, composer = QComboBox(parent), QTextEdit(parent)
    combo.addItem("OpenHands", "openhands")
    combo.addItem("Codex", "codex")
    composer.setPlainText("Existing draft")
    persisted = []
    combo.currentIndexChanged.connect(persisted.append)
    widget = SimpleNamespace(codegen_chat_backend_combo=combo, chat_input=composer,
        _refresh_codegen_chat_model_picker=lambda **_: None,
        _refresh_codegen_conversation_identity=composer.clear,
        agent_chat_controller=SimpleNamespace(set_input_message=composer.setPlainText))
    window = SimpleNamespace(codegen_widget=widget)
    monkeypatch.setattr(workspace_entry, "_open_codegen_workspace", lambda *_args, **_kwargs: window)
    monkeypatch.setattr(workspace_entry, "_present", lambda value: None)
    assert workspace_entry.open_codegen_workspace_task(tmp_path, "$skill-creator Create it", backend="codex") is window
    assert combo.currentData() == "codex"
    assert not persisted
    assert composer.toPlainText() == "Existing draft\n\n$skill-creator Create it"
