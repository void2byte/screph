"""Consumer roles and Custom instruction reads through offline execution seams."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from ai_agent.backends.custom import CustomBackend
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import ToolExecution
from llm.core.contracts import LLMInvokeResponse
from runtime.agent_hosts.codex.account_profile import AccountProfile
from runtime.agent_skills import SkillError, SkillLibrary
from test_ai_agent_request_execution import provider
from test_ai_agent_openhands_backend import session, completions
from test_codegen_codex_backend import backend_runtime, host_factory, _request
from test_codegen_skills import _offline_openhands_backend


class Settings:
    def __init__(self, **values):
        self.values = {"agent_skills.sources": ["user"], "cv.app_mode": "general",
                       "selector.app_mode": "general", **values}

    def get_setting(self, key, default=None, **_):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


@pytest.fixture
def skills(tmp_path, monkeypatch):
    home = tmp_path / "account"
    path = home / "skills" / "tracking" / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: tracking\ndescription: TRACKING_DESCRIPTION_SENTINEL\n---\n"
                    "TRACKING_BODY_SENTINEL\n!`echo NEVER_EXECUTE_INLINE`\n", encoding="utf-8")
    (path.parent / "reference.md").write_text("TRACKING_REFERENCE_SENTINEL", encoding="utf-8")
    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(home))
    # Local discovery must never start the native engine or account login.
    monkeypatch.setattr(SkillLibrary, "_connect", lambda *_a, **_k: pytest.fail("Native skill discovery in Custom"))
    settings = Settings()
    runtime = SimpleNamespace(settings_manager=settings, action_router=SimpleNamespace(registry=None))
    return SimpleNamespace(path=path.resolve(), settings=settings, runtime=runtime)


def choice(tool="", arguments=None, answer="Done"):
    return json.dumps({"type": "tool" if tool else "answer", "tool": tool,
                       "arguments": json.dumps(arguments or {}), "answer": "" if tool else answer})


def scripted(provider, replies):
    runtime, calls = provider

    def invoke(request):
        calls.append(request)
        reply = replies.pop(0)
        if callable(reply):
            reply = reply(request)
        return LLMInvokeResponse(reply, "unit-profile", "unit-model")

    runtime.invoke = invoke
    return calls


def skill_read(relative_path=None, *, name="tracking"):
    def reply(request):
        rows = json.loads(request.system_prompt.splitlines()[-1])
        reference = next(row["skill_ref"] for row in rows if row["name"] == name)
        arguments = {"command": "read", "skill_ref": reference}
        if relative_path is not None:
            arguments["relative_path"] = relative_path
        return choice("screph_skills", arguments)
    return reply


def assert_no_host_paths(calls, root):
    # Decode JSON string escaping as well as checking the plain prompt header.
    for request in calls:
        text = (request.system_prompt + request.user_prompt).replace("\\\\", "\\")
        assert str(root) not in text
        assert root.as_posix() not in text


def test_custom_implicit_skill_reads_use_existing_bounded_loop(skills, provider):
    calls = scripted(provider, [skill_read(), skill_read("reference.md"),
        choice(answer="Applied the instructions")])
    request = AgentChatRequest("turn", "session", "Track this object")
    result = CustomBackend().run(request, runtime=skills.runtime)
    assert result.status == "completed", result
    assert len(calls) == 3
    assert "TRACKING_DESCRIPTION_SENTINEL" in calls[0].system_prompt
    assert "TRACKING_BODY_SENTINEL" not in calls[0].system_prompt + calls[0].user_prompt
    assert "TRACKING_BODY_SENTINEL" in calls[1].user_prompt
    assert "TRACKING_REFERENCE_SENTINEL" in calls[2].user_prompt
    assert "NEVER_EXECUTE_INLINE" in calls[1].user_prompt
    assert not result.proposed_actions
    assert result.usage["llm_calls"] == 3
    assert_no_host_paths(calls, skills.path.parents[2])


def test_custom_explicit_skill_is_supplied_without_expanding_full_access(skills, provider):
    calls = scripted(provider, [choice()])
    request = AgentChatRequest("turn", "session", "Use $tracking", selected_skill_paths=(str(skills.path),),
                               metadata={"permission_mode": "full_access"})
    result = CustomBackend().run(request, runtime=skills.runtime)
    assert result.status == "completed", result
    assert "TRACKING_BODY_SENTINEL" in calls[0].user_prompt
    assert "TRACKING_BODY_SENTINEL" not in calls[0].system_prompt
    tools = calls[0].response_format["json_schema"]["schema"]["properties"]["tool"]["enum"]
    assert tools == ["", "screph_skills"]
    assert_no_host_paths(calls, skills.path.parents[2])


@pytest.mark.parametrize("restriction", ["role", "mode", "source"])
def test_custom_denied_skill_is_absent_and_explicit_read_never_dispatches(skills, provider, restriction):
    if restriction == "role":
        skills.settings.values["agent_skills.rules"] = {str(skills.path): {"agents": ["code"]}}
    elif restriction == "mode":
        skills.settings.values.update({"cv.app_mode": "industrial", "selector.app_mode": "industrial",
            "agent_skills.rules": {str(skills.path): {"modes": ["gui_automation"]}}})
    else:
        skills.settings.values["agent_skills.sources"] = []
    calls = scripted(provider, [choice()])
    plain = CustomBackend().run(AgentChatRequest("turn", "session", "Explain state"), runtime=skills.runtime)
    assert plain.status == "completed", plain
    assert "TRACKING_DESCRIPTION_SENTINEL" not in calls[0].system_prompt
    assert str(skills.path) not in calls[0].system_prompt
    denied = CustomBackend().run(AgentChatRequest("denied", "session", "Use $tracking",
        selected_skill_paths=(str(skills.path),)), runtime=skills.runtime)
    assert denied.status == "blocked", denied
    assert len(calls) == 1


def test_custom_rechecks_policy_after_implicit_skill_read(skills, provider):
    class Dispatcher:
        catalog = [{"name": "agent.inspect", "title": "Inspect", "description": "Inspect", "input_schema": {}}]

        def invoke(self, *_):
            skills.settings.values["agent_skills.rules"] = {str(skills.path): {"enabled": False}}
            return ToolExecution({"status": "completed"})

    calls = scripted(provider, [skill_read(), choice("agent.inspect")])
    result = CustomBackend().run(AgentChatRequest("turn", "session", "Track and inspect"),
                                runtime=skills.runtime, tool_dispatcher=Dispatcher())
    assert result.status == "blocked", result
    assert result.diagnostics["code"] == "changed_skill_scope"
    assert len(calls) == 2  # No subsequent prompt can replay the revoked instruction body.
    assert result.usage["llm_calls"] == 2


def test_custom_competence_catalog_keeps_skills_and_existing_proposal_stop(skills, provider):
    class Dispatcher:
        catalog = [{"name": "agent.use_competence", "title": "Domain", "input_schema": {}}]
        calls = []

        def invoke(self, kind, arguments):
            self.calls.append((kind, arguments))
            if kind == "agent.use_competence":
                return ToolExecution({"status": "completed"}, catalog=(
                    {"name": "canvas.rename", "title": "Rename", "input_schema": {}},))
            return ToolExecution({"status": "preview", "message": "Prepared"},
                                 proposed_actions=({"action_id": "proposal"},))

    dispatcher = Dispatcher()
    calls = scripted(provider, [choice("agent.use_competence"),
        skill_read(), choice("canvas.rename")])
    result = CustomBackend().run(AgentChatRequest("turn", "session", "Rename the object", metadata={"permission_mode": "full_access"}),
                                runtime=skills.runtime, tool_dispatcher=dispatcher)
    assert result.status == "awaiting_confirmation", result
    assert result.proposed_actions == ({"action_id": "proposal"},)
    assert [kind for kind, _ in dispatcher.calls] == ["agent.use_competence", "canvas.rename"]
    assert "screph_skills" in calls[1].response_format["json_schema"]["schema"]["properties"]["tool"]["enum"]
    assert len(calls) == 3


def role_probe(monkeypatch):
    seen = []

    def prepare(self, *_args, **_kwargs):
        seen.append((self.backend, self.agent, self.program_mode, self.task_kind.value))
        raise SkillError("Role admission probe", code="role_probe")

    monkeypatch.setattr(SkillLibrary, "prepare_turn", prepare)
    return seen


@pytest.mark.parametrize("backend", ["codex", "openhands"])
def test_native_assistant_consumers_capture_assistant_role(session, monkeypatch, tmp_path, backend):
    seen = role_probe(monkeypatch)
    if backend == "codex":
        import llm.core.codex_routes as routes
        from ai_agent.backends.codex.backend import CodexBackend
        monkeypatch.setattr(routes, "resolve_route", lambda *_a, **_k: SimpleNamespace(
            home=tmp_path / "native", identity="fixture", model=SimpleNamespace(modalities=("text",))))
        agent = CodexBackend()
    else:
        from ai_agent.backends.openhands.backend import OpenHandsBackend
        agent = OpenHandsBackend()
    result = agent.run(session.request, runtime=session.runtime)
    assert result.status == "blocked", result
    assert result.diagnostics["code"] == "role_probe"
    assert seen == [(backend, "assistant", None, "program")]


def test_native_codex_code_captures_code_role(backend_runtime, monkeypatch, tmp_path):
    seen = role_probe(monkeypatch)
    backend, host, _ = backend_runtime
    result = backend.execute_chat(request=_request(tmp_path))
    assert not result["success"]
    assert "Role admission probe" in result["details"]
    assert seen == [("codex", "code", None, "code")]
    assert not [row for row in host.rpc.request("fixture/inspect")["requests"] if row["method"] == "turn/start"]


def test_native_openhands_code_captures_code_role(monkeypatch, tmp_path):
    from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
    seen = role_probe(monkeypatch)
    backend = _offline_openhands_backend(tmp_path, monkeypatch)
    request = CodegenChatRequest(system_prompt="", user_message="Inspect", workspace_root=tmp_path)
    result = backend.execute_chat(request=request)
    assert not result["success"]
    assert "Role admission probe" in result["details"]
    assert seen == [("openhands", "code", None, "code")]
    assert backend.last_conversation is None


def test_custom_stop_during_skill_read_never_dispatches_another_call(skills, provider, monkeypatch):
    stopped = []
    turns = []
    prepare = SkillLibrary.prepare_turn

    def capture(self, *args, **kwargs):
        turn = prepare(self, *args, **kwargs)
        turns.append(turn)
        return turn

    monkeypatch.setattr(SkillLibrary, "prepare_turn", capture)

    def stop_at_reply(request):
        stopped.append(True)
        return skill_read()(request)

    calls = scripted(provider, [stop_at_reply])
    result = CustomBackend().run(AgentChatRequest("turn", "session", "Track this object"),
        runtime=skills.runtime, should_stop=lambda: bool(stopped))
    assert result.status == "cancelled", result
    assert len(calls) == 1
    with pytest.raises(SkillError, match="ended"):
        turns[0].call({"command": "list"})


@pytest.mark.parametrize("agent,backend", [("assistant", "custom"), ("code", "codex")])
def test_skill_composer_opens_library_for_its_actual_role(qtbot, tmp_path, monkeypatch, agent, backend):
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QDialog, QPlainTextEdit, QWidget
    from settings_modules.skills_browser_ports import skills_browser_ports
    from ui_common.agent_skills_controller import SkillChatController
    import ui_common.agent_skills_dialog as dialog_module

    admitted = []

    class Dialog(QDialog):
        use_requested = Signal(object)
        create_requested = Signal(str)

        def __init__(self, service, parent, *, ports):
            super().__init__(parent)
            assert ports.mode_label("industrial")
            admitted.append((service.agent, service.backend, service.program_mode))

    monkeypatch.setattr(dialog_module, "SkillsDialog", Dialog)
    parent = QWidget()
    qtbot.addWidget(parent)
    composer = QPlainTextEdit(parent)
    controller = SkillChatController(parent, composer, None, lambda: str(tmp_path), lambda: backend, agent=agent,
                                     browser_ports=skills_browser_ports())
    controller.open()
    assert admitted == [(agent, backend, None)]
    assert controller._dialog is not None
    controller.close()


def test_openhands_code_rechecks_skill_scope_after_native_startup(monkeypatch, tmp_path):
    from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
    backend = _offline_openhands_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "account"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *_a, **_k: ([], [], [], "fixture"))
    create_agent = backend._create_agent

    def change_mode(**kwargs):
        agent = create_agent(**kwargs)
        backend.settings_manager.set_setting("cv.app_mode", "industrial")
        backend.settings_manager.set_setting("selector.app_mode", "industrial")
        return agent

    monkeypatch.setattr(backend, "_create_agent", change_mode)
    result = backend.execute_chat(request=CodegenChatRequest(
        system_prompt="", user_message="Inspect", workspace_root=tmp_path))
    assert not result["success"]
    assert "prepare a new turn" in result["details"]
    assert backend.last_conversation.sent_messages == []


def test_openhands_assistant_rechecks_skill_scope_after_native_startup(session, completions, monkeypatch):
    import ai_agent.backends.openhands.backend as module
    scoped = module.scoped_local_conversation_class

    def conversation_class(base):
        class Conversation(scoped(base)):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                session.settings.set_setting("cv.app_mode", "industrial")
                session.settings.set_setting("selector.app_mode", "industrial")
        return Conversation

    monkeypatch.setattr(module, "scoped_local_conversation_class", conversation_class)
    result = module.OpenHandsBackend().run(session.request, runtime=session.runtime)
    assert result.status == "blocked", result
    assert result.diagnostics["code"] == "changed_skill_scope"
    assert not completions[0]


def test_custom_local_scope_uses_host_context_instead_of_redacted_model_path(skills, provider, tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    calls = scripted(provider, [choice()])
    request = AgentChatRequest("turn", "session", "Use $tracking",
        context_snapshot={"payload": {"project_path": "[redacted_path]"}},
        selected_skill_paths=(str(skills.path),))
    result = CustomBackend().run(request, runtime=skills.runtime,
                                context=SimpleNamespace(project_path=str(project)))
    assert result.status == "completed", result
    assert "TRACKING_BODY_SENTINEL" in calls[0].user_prompt
    assert str(project) not in calls[0].user_prompt


def project_skill(root, name, description):
    directory = root / ".agents" / "skills" / name
    directory.mkdir(parents=True)
    path = directory / "SKILL.md"
    path.write_text(f"---\nname: {name}\ndescription: {description}\n---\nProject instructions", encoding="utf-8")
    project = root / "project.json"
    project.write_text("{}", encoding="utf-8")
    return project, path.resolve()


def test_custom_request_reads_skills_only_from_current_host_project(skills, provider, tmp_path, monkeypatch):
    from ai_agent.chat.request_builder import build_workspace_chat_request
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    host_project, host_skill = project_skill(tmp_path / "host-project", "host-guide", "HOST_PROJECT_SENTINEL")
    (host_skill.parent / "reference.md").write_text("HOST_REFERENCE_SENTINEL", encoding="utf-8")
    forged_project, _ = project_skill(tmp_path / "payload-project", "payload-guide", "FORGED_PROJECT_SENTINEL")
    skills.settings.values["agent_skills.sources"] = ["user", "repo"]
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    snapshot = store.append_context_snapshot({"source": "selector", "project_path": str(forged_project)})
    request = build_workspace_chat_request(store, text="Inspect the project", invocation_context={}, context_snapshot=snapshot)
    # The snapshot preserves the supplied path. Only the open project determines skill discovery.
    assert request.context_snapshot["payload"]["project_path"] == str(forged_project)
    scopes = []
    prepare = SkillLibrary.prepare_turn

    def capture(self, *args, **kwargs):
        scopes.append(self._scope_identity())
        return prepare(self, *args, **kwargs)

    monkeypatch.setattr(SkillLibrary, "prepare_turn", capture)
    calls = scripted(provider, [choice("screph_skills", {"command": "list"}),
        skill_read(name="host-guide"), skill_read("reference.md", name="host-guide"), choice()])
    result = CustomBackend().run(request, runtime=skills.runtime,
                                context=SimpleNamespace(project_path=str(host_project)))
    assert result.status == "completed", result
    assert "HOST_PROJECT_SENTINEL" in calls[0].system_prompt
    rows = json.loads(calls[0].system_prompt.splitlines()[-1])
    assert next(row["skill_ref"] for row in rows if row["name"] == "host-guide").startswith("skill:")
    assert all("path" not in row and "id" not in row for row in rows)
    assert "Project instructions" in calls[2].user_prompt
    assert "HOST_REFERENCE_SENTINEL" in calls[3].user_prompt
    assert_no_host_paths(calls, host_project.parent)
    assert_no_host_paths(calls, skills.path.parents[2])
    assert_no_host_paths(calls, forged_project.parent / ".agents")
    assert all("FORGED_PROJECT_SENTINEL" not in call.system_prompt + call.user_prompt for call in calls)
    assert scopes[0][0] == str(skills.path.parents[2])
    assert scopes[0][2] == str(host_project.parent)


def test_empty_host_project_never_falls_back_to_payload_project(skills, provider, tmp_path):
    forged_project, forged_skill = project_skill(tmp_path / "payload-project", "payload-guide", "FORGED_PROJECT_SENTINEL")
    skills.settings.values["agent_skills.sources"] = ["user", "repo"]
    calls = scripted(provider, [choice()])
    request = AgentChatRequest("turn", "session", "Inspect state",
        context_snapshot={"payload": {"project_path": str(forged_project)}})
    context = SimpleNamespace(project_path="")
    result = CustomBackend().run(request, runtime=skills.runtime, context=context)
    assert result.status == "completed", result
    assert "FORGED_PROJECT_SENTINEL" not in calls[0].system_prompt
    denied = CustomBackend().run(AgentChatRequest("denied", "session", "Use $payload-guide",
        context_snapshot=request.context_snapshot, selected_skill_paths=(str(forged_skill),)),
        runtime=skills.runtime, context=context)
    assert denied.status == "blocked", denied
    assert denied.diagnostics["code"] == "unknown_skill"
    assert len(calls) == 1


def test_openhands_model_scope_uses_distinct_host_projects_and_empty_host_context(session, tmp_path):
    from ai_agent.backends.openhands.model import resolve_model
    from runtime.agent_hosts.openhands.sdk import load_core_primitives
    llm_type = load_core_primitives()["LLM"]
    first_project, _ = project_skill(tmp_path / "first", "first-guide", "First")
    second_project, _ = project_skill(tmp_path / "second", "second-guide", "Second")
    request = replace(session.request, context_snapshot={"payload": {"project_path": "[redacted_path]"}})
    _, _, first_scope = resolve_model(request, session.settings, llm_type,
                                     context=SimpleNamespace(project_path=str(first_project)))
    _, _, second_scope = resolve_model(request, session.settings, llm_type,
                                      context=SimpleNamespace(project_path=str(second_project)))
    assert first_scope != second_scope
    forged = replace(request, context_snapshot={"payload": {"project_path": str(first_project)}})
    _, _, empty_scope = resolve_model(forged, session.settings, llm_type,
                                     context=SimpleNamespace(project_path=""))
    _, _, unbound_scope = resolve_model(session.request, session.settings, llm_type)
    assert empty_scope == unbound_scope
    assert empty_scope not in {first_scope, second_scope}


def test_openhands_native_history_cannot_resume_for_other_host_project_with_same_redaction(session, completions, tmp_path):
    from ai_agent.backends.openhands.backend import OpenHandsBackend
    from test_ai_agent_openhands_backend import message
    first_project, _ = project_skill(tmp_path / "first", "first-guide", "First")
    second_project, _ = project_skill(tmp_path / "second", "second-guide", "Second")
    request = replace(session.request, context_snapshot={"payload": {"project_path": "[redacted_path]"}})
    completions[1].append(message("First project answer"))
    first = OpenHandsBackend().run(request, runtime=session.runtime,
                                  context=SimpleNamespace(project_path=str(first_project)))
    assert first.status == "completed", first
    assert session.binding.read()["project_path"] == str(first_project)
    foreign = OpenHandsBackend().run(request, runtime=session.runtime,
                                    context=SimpleNamespace(project_path=str(second_project)))
    assert foreign.status == "blocked", foreign
    assert foreign.diagnostics["code"] == "conversation_scope_changed"
    assert len(completions[0]) == 1
