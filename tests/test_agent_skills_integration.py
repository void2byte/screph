"""Skills travel through real Agent tool/persistence seams without model traffic."""

from dataclasses import replace
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from runtime.agent_hosts.codex.account_profile import AccountProfile
from runtime.agent_skills import SkillLibrary
from runtime.agent_skills.models import SkillEntry
from test_ai_agent_openhands_backend import session, completions, message, call
from test_codex_shared_host import host_factory


def skill_catalog(tmp_path, monkeypatch):
    home = tmp_path / "skill-home"
    path = home / "skills" / "tracking" / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\nname: tracking\ndescription: Track an object.\n---\n"
                    "SKILL_BODY_SENTINEL\n!`echo NEVER_EXECUTE_SKILL_INLINE`\n"
                    "Read references/evidence.md when verifying a result.", encoding="utf-8")
    refs = path.parent / "references"
    refs.mkdir()
    (refs / "evidence.md").write_text("SKILL_REFERENCE_SENTINEL", encoding="utf-8")
    rows = [SkillEntry("tracking", "Track an object.", str(path), "user", True)]
    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(home))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *args, **kwargs: (list(rows), [], [], "codex"))
    return path, rows


def current_skill_ref(calls, name="tracking"):
    """Choose from the latest user-turn catalog seen by the real SDK loop."""
    for message_item in reversed(calls[-1]["messages"]):
        for part in message_item.content:
            text = getattr(part, "text", "")
            try:
                payload = json.loads(text)
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("available_skills"):
                rows = json.loads(payload["available_skills"].rsplit("\n", 1)[-1])
                return next(row["skill_ref"] for row in rows if row["name"] == name)
    raise AssertionError("The current skill catalog was not delivered")


def assert_no_skill_host_path(value, path):
    serialized = json.dumps(value, ensure_ascii=False)
    # SDK messages contain JSON text, so Windows slashes may be escaped twice.
    while "\\\\" in serialized:
        serialized = serialized.replace("\\\\", "\\")
    normalized = serialized.replace("\\", "/")
    assert str(path).replace("\\", "/") not in normalized
    assert str(path.parents[2]).replace("\\", "/") not in normalized


@pytest.mark.parametrize("explicit", [True, False])
def test_openhands_reads_raw_skill_and_reference_then_resumes(session, completions, tmp_path, monkeypatch, explicit):
    from ai_agent.backends.openhands.backend import OpenHandsBackend
    from openhands.sdk.skills import Skill

    path, rows = skill_catalog(tmp_path, monkeypatch)
    monkeypatch.setattr(Skill, "render_content", lambda *a, **k: pytest.fail("Inline skill rendering is forbidden"))
    calls, replies = completions
    used_refs = []

    def read_skill(relative_path=None, stale=False):
        def reply():
            ref = used_refs[0] if stale else current_skill_ref(calls)
            used_refs.append(ref)
            arguments = {"command": "read", "skill_ref": ref}
            if relative_path:
                arguments["relative_path"] = relative_path
            return call(("screph_skills", arguments))
        return reply

    replies.extend([
        read_skill(),
        read_skill("references/evidence.md"),
        message("First skill result"),
        read_skill(stale=True),
        read_skill(),
        message("Continued skill result"),
    ])
    request = replace(session.request, text="Use $tracking" if explicit else "Track this object",
                      selected_skill_paths=(str(path),) if explicit else ())
    first = OpenHandsBackend().run(request, runtime=session.runtime)
    assert first.status == "completed", first
    initial = json.dumps([m.model_dump() for m in calls[0]["messages"]])
    assert ("SKILL_BODY_SENTINEL" in initial) is explicit
    assert_no_skill_host_path([m.model_dump() for m in calls[0]["messages"]], path)
    assert "SKILL_REFERENCE_SENTINEL" in json.dumps([m.model_dump() for m in calls[2]["messages"]])
    later = path.parent.parent / "calibration" / "SKILL.md"
    later.parent.mkdir()
    later.write_text("Calibration instructions", encoding="utf-8")
    rows.append(SkillEntry("calibration", "FRESH_CATALOG_SENTINEL", str(later), "user", True))
    resumed = OpenHandsBackend().run(replace(request, text="Continue", request_id="continued",
        selected_skill_paths=()), runtime=session.runtime)
    assert resumed.status == "completed", resumed
    assert resumed.metadata["native_thread_id"] == first.metadata["native_thread_id"]
    assert "First skill result" in json.dumps([m.model_dump() for m in calls[-1]["messages"]])
    assert "FRESH_CATALOG_SENTINEL" in json.dumps([m.model_dump() for m in calls[-1]["messages"]])
    assert "FRESH_CATALOG_SENTINEL" not in initial
    assert used_refs[0] == used_refs[1] == used_refs[2]
    assert used_refs[-1] != used_refs[0]
    assert "unknown_skill" in json.dumps([m.model_dump() for m in calls[-1]["messages"]])
    assert_no_skill_host_path([m.model_dump() for m in calls[-1]["messages"]], path)
    assert all("invoke_skill" not in {tool.name for tool in row["tools"]} for row in calls)
    assert "NEVER_EXECUTE_SKILL_INLINE" in json.dumps([m.model_dump() for m in calls[-1]["messages"]])


def test_disabled_explicit_skill_stops_before_model_call(session, completions, tmp_path, monkeypatch):
    from ai_agent.backends.openhands.backend import OpenHandsBackend
    path, rows = skill_catalog(tmp_path, monkeypatch)
    rows[0] = replace(rows[0], enabled=False)
    result = OpenHandsBackend().run(replace(session.request, text="Use $tracking",
        selected_skill_paths=(str(path),)), runtime=session.runtime)
    assert result.status == "blocked", result
    assert result.diagnostics["code"] == "disabled_skill"
    assert not completions[0]


def test_skill_executor_rejects_restored_authority_and_foreign_conversation(tmp_path, monkeypatch):
    from runtime.agent_skills.openhands_tools import SkillAction, SkillTool, skill_tool_lease
    path, _ = skill_catalog(tmp_path, monkeypatch)
    library = SkillLibrary(None)
    identity = uuid4()
    conversation = SimpleNamespace(id=identity)
    turn = library.prepare_turn("Track")
    ref = turn.call({"command": "list"})["skills"][0]["skill_ref"]
    action = SkillAction(command="read", skill_ref=ref)
    with skill_tool_lease(identity, turn):
        executor = SkillTool.create(conversation)[0].executor
        observation = executor(action, conversation)
        assert not observation.is_error
        assert_no_skill_host_path(observation.model_dump(), path)
        assert executor(action, SimpleNamespace(id=uuid4())).is_error
    assert executor(action, conversation).is_error
    resumed = library.prepare_turn("Continue")
    current_ref = resumed.call({"command": "list"})["skills"][0]["skill_ref"]
    assert current_ref != ref
    with skill_tool_lease(identity, resumed):
        assert executor(action, conversation).is_error
        fresh_executor = SkillTool.create(conversation)[0].executor
        assert fresh_executor(action, conversation).is_error
        assert not fresh_executor(SkillAction(command="read", skill_ref=current_ref), conversation).is_error


@pytest.mark.parametrize("changed_during_start", [False, True])
def test_codex_native_skill_inputs_are_checked_at_dispatch(host_factory, tmp_path, monkeypatch, changed_during_start):
    from ai_agent.backends.codex import backend as backend_module
    from ai_agent.chat.request_builder import build_workspace_chat_request
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    from ai_agent.conversations.store import ConversationStore
    from runtime.agent_hosts.codex.client import CodexClient
    import llm.core.chatgpt as account_module

    path, _ = skill_catalog(tmp_path, monkeypatch)
    host = host_factory[0]()
    home = tmp_path / "native"
    (home / "work").mkdir(parents=True)
    account = SimpleNamespace(home=home, executable="fixture", inherit_user_config=False,
        require_account=lambda **_: SimpleNamespace(email="fixture@example.invalid",
            models=(SimpleNamespace(id="fixture", default=True, modalities=("text",)),)))
    monkeypatch.setattr(account_module, "get_chatgpt_service", lambda _: account)

    def connect(**kwargs):
        client = CodexClient(host, kwargs["role"])
        request = client.request
        def intercept(method, params, **options):
            result = request(method, params, **options)
            if changed_during_start and method == "thread/start":
                path.write_text("Altered while the native thread was starting", encoding="utf-8")
            return result
        client.request = intercept
        return client

    monkeypatch.setattr(backend_module, "connect", connect)
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    ConversationStore(store).select("codex", "fixture")
    request = build_workspace_chat_request(store, text="Use $tracking", invocation_context={}, context_snapshot={})
    result = backend_module.CodexBackend().run(replace(request, selected_skill_paths=(str(path),)),
                                             runtime=SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda _key, default=None, **_: default)))
    packets = host.rpc.request("fixture/inspect")["requests"]
    turns = [p for p in packets if p["method"] == "turn/start"]
    if changed_during_start:
        assert result.status == "blocked", result
        assert result.diagnostics["code"] == "changed_skill"
        assert not turns
    else:
        assert result.status == "completed", result
        assert {"type": "skill", "name": "tracking", "path": str(path)} in turns[0]["params"]["input"]
    start = next(p["params"] for p in packets if p["method"] == "thread/start")
    assert "Track an object." in start["baseInstructions"]
    assert_no_skill_host_path(start["baseInstructions"], path)
    assert start["config"]["features.shell_tool"] is False


def test_skill_selection_does_not_cross_chat_or_project(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget, QPlainTextEdit
    from settings_modules.skills_browser_ports import skills_browser_ports
    from ui_common.agent_skills_controller import SkillChatController
    parent = QWidget()
    qtbot.addWidget(parent)
    composer = QPlainTextEdit(parent)
    scope = [str(tmp_path)]
    controller = SkillChatController(parent, composer, None, lambda: scope[0], lambda: "openhands",
                                     browser_ports=skills_browser_ports())
    row = {"name": "tracking", "path": str(tmp_path / "tracking" / "SKILL.md")}
    controller._use(row, scope[0])
    assert controller.selected_paths(composer.toPlainText()) == (row["path"],)
    assert controller.selected_paths("Use $tracking.") == (row["path"],)
    assert controller.selected_paths("Different task") == ()
    scope[0] = str(tmp_path / "different")
    assert controller.selected_paths(composer.toPlainText()) == ()
    controller._use(row, scope[0])
    controller.clear_selection()
    assert controller.selected_paths(composer.toPlainText()) == ()


def test_skill_creation_stages_native_creator_in_selected_account(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QWidget, QPlainTextEdit
    from settings_modules.skills_browser_ports import skills_browser_ports
    from ui_common.agent_skills_controller import SkillChatController
    from ide_interaction.codegen import workspace_entry
    from runtime.agent_hosts.codex import account_profile

    home = tmp_path / "selected-account"
    monkeypatch.setattr(account_profile, "selected_account_profile", lambda _: AccountProfile(home))
    staged = []
    monkeypatch.setattr(workspace_entry, "open_codegen_workspace_task",
        lambda *args, **kwargs: staged.append((args, kwargs)))
    parent = QWidget()
    qtbot.addWidget(parent)
    controller = SkillChatController(parent, QPlainTextEdit(parent), None, lambda: "", lambda: "openhands",
                                     browser_ports=skills_browser_ports())
    controller._create("Отслеживание объекта на кадрах")
    assert len(staged) == 1
    arguments, options = staged[0]
    assert arguments[0] == home / "skills"
    assert arguments[0].is_dir()
    assert arguments[1].startswith("$skill-creator")
    assert "Отслеживание объекта на кадрах" in arguments[1]
    assert options["backend"] == "codex"


def test_skill_read_uses_the_same_proposal_stop_boundary(tmp_path, monkeypatch):
    from ai_agent.chat.tool_session import ToolCallCancelled, ToolExecution
    from ai_agent.chat.artifact_consent import build_artifact_policy
    from ai_agent.tools.service import AgentApplicationToolService

    path, _ = skill_catalog(tmp_path, monkeypatch)
    dispatcher = SimpleNamespace(catalog=[{"name": "canvas.change"}], invoke=lambda *args:
        ToolExecution({"status": "preview"}, proposed_actions=({"action_id": "review"},)))
    service = AgentApplicationToolService(dispatcher, policy=build_artifact_policy(None))
    service.skills = SkillLibrary(None).prepare_turn("Track")
    catalog = service.read_skills({"command": "list"})
    assert_no_skill_host_path(catalog, path)
    ref = catalog["skills"][0]["skill_ref"]
    read = service.read_skills({"command": "read", "skill_ref": ref})
    assert "SKILL_BODY_SENTINEL" in read["text"]
    assert_no_skill_host_path(read, path)
    service.call("canvas.change", {})
    with pytest.raises(ToolCallCancelled):
        service.read_skills({"command": "read", "skill_ref": ref})
    service.close()
