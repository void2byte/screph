from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.openhands_backend import (
    OpenHandsCodegenChatBackend,
)
from ide_interaction.codegen.agent_core.openhands_probe import (
    load_openhands_runtime_primitives,
)
from ide_interaction.codegen.agent_core.openhands_project_context import (
    build_openhands_agent_context,
    register_openhands_full_mode_subagents,
)


def test_project_context_keeps_agents_md_and_screph_rules_outside_shared_skills(tmp_path):
    (tmp_path / "AGENTS.md").write_text(
        "Always use the project verification wrapper.\n",
        encoding="utf-8",
    )
    skill_dir = tmp_path / ".agents" / "skills" / "project-checks"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: project-checks\n"
        "description: Run the project-specific checks.\n"
        "---\n\n"
        "Use verify-project.ps1 for bounded verification.\n",
        encoding="utf-8",
    )
    legacy_skill_dir = tmp_path / ".openhands" / "skills"
    legacy_skill_dir.mkdir(parents=True)
    (legacy_skill_dir / "legacy.md").write_text(
        "---\nname: legacy-openhands\n---\n\nLegacy rule.\n",
        encoding="utf-8",
    )
    primitives = load_openhands_runtime_primitives()

    context, diagnostics = build_openhands_agent_context(
        primitives=primitives,
        workspace_root=tmp_path,
        system_prompt="Screph system instructions",
    )

    assert context.system_message_suffix == "Screph system instructions"
    assert "agents" in diagnostics.skill_names
    assert "project-checks" not in diagnostics.skill_names
    assert "screph-code-runtime" in diagnostics.skill_names
    assert "legacy-openhands" not in diagnostics.skill_names
    assert any(source.endswith("AGENTS.md") for source in diagnostics.skill_sources)
    assert context.load_user_skills is False
    assert context.load_public_skills is False

    # The SDK also discovers skills in parent directories. A remote mount only
    # contains this workspace, so scope the remote fixture to mountable skills.
    remote_primitives = dict(primitives)
    load_project_skills = primitives["load_project_skills"]
    remote_primitives["load_project_skills"] = lambda root: [
        skill for skill in load_project_skills(root)
        if Path(str(skill.source or "")).resolve().is_relative_to(root)
    ]
    remote_context, remote_diagnostics = build_openhands_agent_context(
        primitives=remote_primitives,
        workspace_root=tmp_path,
        system_prompt="Screph system instructions",
        remote_working_dir="/workspace",
    )

    assert remote_context is not context
    assert "/workspace/AGENTS.md" in remote_diagnostics.skill_sources
    assert "/workspace/.agents/skills/project-checks/SKILL.md" not in remote_diagnostics.skill_sources
    assert remote_diagnostics.skill_sources[-1] == ""


def test_project_context_external_skills_cannot_override_screph_rules(tmp_path):
    primitives = dict(load_openhands_runtime_primitives())
    primitives.update({
        "load_project_skills": lambda _root: [
            SimpleNamespace(
                name="screph-code-runtime",
                source=str(
                    tmp_path
                    / ".agents"
                    / "skills"
                    / "screph-code-runtime"
                    / "SKILL.md"
                ),
            )
        ],
    })

    _context, diagnostics = build_openhands_agent_context(
        primitives=primitives,
        workspace_root=tmp_path,
        system_prompt="system",
    )
    assert diagnostics.skill_names == ("screph-code-runtime",)
    assert ".agents" not in diagnostics.skill_sources[0]


def test_full_mode_subagents_register_packaged_before_project_agents(tmp_path):
    loaded = []
    calls = []
    registered = {}

    class _AgentDefinition:
        @staticmethod
        def load(path: Path):
            loaded.append(path)
            return SimpleNamespace(name=path.stem, source=str(path))

    project_definition = SimpleNamespace(
        name="project-reviewer",
        source=str(tmp_path / ".agents" / "agents" / "project-reviewer.md"),
    )

    def _register(**kwargs):
        kind = "builtin" if not registered else "project"
        calls.append((kind, tuple(item.name for item in kwargs["agents"])))
        for definition in kwargs["agents"]:
            registered.setdefault(definition.name, definition)

    primitives = {
        "AgentDefinition": _AgentDefinition,
        "register_plugin_agents": _register,
        "load_project_agents": lambda _root: [project_definition],
        "get_registered_agent_definitions": lambda: list(registered.values()),
    }

    diagnostics = register_openhands_full_mode_subagents(
        primitives=primitives,
        workspace_root=tmp_path,
    )

    assert [path.stem for path in loaded] == [
        "screph-code-explorer",
        "screph-test-runner",
    ]
    assert calls[0][0] == "builtin"
    assert calls[1] == ("project", ("project-reviewer",))
    assert diagnostics.project_agent_names == ("project-reviewer",)


def test_real_local_conversation_initializes_modern_context_and_task_tool(tmp_path):
    import uuid
    from runtime.agent_skills import SkillLibrary
    from runtime.agent_skills.turn import SkillTurn
    from runtime.agent_skills.openhands_tools import skill_tool_lease
    class _SettingsManager:
        def get_setting(self, _key, default=None, **_kwargs):
            return default

    (tmp_path / "AGENTS.md").write_text(
        "Use bounded verification only.\n",
        encoding="utf-8",
    )
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=_SettingsManager(),
    )
    primitives = load_openhands_runtime_primitives()
    runtime_paths = SimpleNamespace(
        workspace_root=tmp_path,
        attachments_root=tmp_path / ".screph_openhands" / "attachments",
    )
    llm = primitives["LLM"](
        model="gpt-4o-mini",
        api_key=SecretStr("test-key"),
        usage_id="screph-project-context-test",
    )
    request = CodegenChatRequest(
        system_prompt="Screph system instructions",
        user_message="Inspect the workspace",
        workspace_root=tmp_path,
        tool_policy="full",
        terminal_access_approved=True,
        conversation_id=str(uuid.uuid4()),
    )
    agent = backend._create_agent(
        primitives=primitives,
        llm=llm,
        request=request,
        runtime_paths=runtime_paths,
    )
    library = SkillLibrary(_SettingsManager(), project_path=str(tmp_path))
    turn = SkillTurn(library, (), "", (), None, library._scope_identity())
    lease = skill_tool_lease(request.conversation_id, turn)
    lease.__enter__()
    conversation = backend._create_conversation(
        primitives=primitives,
        agent=agent,
        request=request,
        runtime_paths=runtime_paths,
        callbacks=[],
        token_callbacks=[],
    )
    try:
        conversation.send_message("Inspect only; do not call the model.")

        assert conversation.__class__.__name__ == "ScrephLocalConversation"
        assert "task" in conversation.agent._tools
        assert "AGENTS.md" in {
            Path(str(skill.source or "")).name
            for skill in conversation.agent.agent_context.skills
        }
        assert conversation.agent.agent_context.load_user_skills is False
    finally:
        conversation.close()
        lease.__exit__(None, None, None)
