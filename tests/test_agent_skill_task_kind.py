"""One Agent exposes bounded knowledge for the selected user task kind."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from runtime.agent_skills import (SkillError, SkillLibrary, TaskKind,
                                 skill_agent_for_task, task_kind_for_agent,
                                 task_kind_for_competence)
from runtime.agent_skills.packages import builtin_entries


class Preferences:
    def __init__(self, **values):
        self.values = {"cv.app_mode": "general", "selector.app_mode": "general",
                       "agent_skills.sources": ["builtin"], **values}

    def get_setting(self, key, default=None):
        return deepcopy(self.values.get(key, default))


@pytest.fixture
def profile(tmp_path, monkeypatch):
    account = SimpleNamespace(home=tmp_path / "account", inherit_user_config=False)
    account.home.mkdir()
    monkeypatch.setattr(SkillLibrary, "_profile", lambda _: account)
    monkeypatch.setattr(SkillLibrary, "_connect", lambda *args: pytest.fail("Knowledge started an engine"))
    return tmp_path


@pytest.mark.parametrize("kind", TaskKind)
def test_default_task_profile_filters_catalog_read_and_explicit_attachments(profile, kind):
    owner = SkillLibrary(Preferences(), str(profile), backend="custom", agent="assistant", task_kind=kind)
    assert owner.agent == "assistant"  # Knowledge selection never changes transport authority.
    role = skill_agent_for_task(kind)
    entries, errors = builtin_entries()
    assert not errors
    expected = {entry.name for entry in entries if role in entry.agents}
    turn = owner.prepare_turn("")
    try:
        rows = turn.call({"command": "list"})["skills"]
        assert {row["name"] for row in rows} == expected
        assert "screph-plugin-authoring" in expected
        denied = next(entry for entry in entries if role not in entry.agents)
        assert f'"name": "{denied.name}"' not in turn.prompt_catalog()
        with pytest.raises(SkillError) as failure:
            turn.call({"command": "read", "skill_ref": denied.path})
        assert failure.value.code == "unknown_skill"
        with pytest.raises(SkillError, match="disabled"):
            owner.read_skill(denied.path)
        with pytest.raises(SkillError, match="disabled"):
            owner.prepare_turn("$" + denied.name, selected_paths=[denied.path])
        result = owner.list_skills()
        assert result["task_kind"] == kind.value
        assert result["task_profile_policy"] == "specialized"
    finally:
        turn.close()


@pytest.mark.parametrize("kind", TaskKind)
def test_explicit_shared_policy_is_retained_and_reported(profile, kind):
    owner = SkillLibrary(Preferences(**{"agent_skills.agent_policy": "shared"}),
                         str(profile), backend="custom", task_kind=kind)
    turn = owner.prepare_turn("")
    try:
        entries, errors = builtin_entries()
        assert not errors
        assert {row["name"] for row in turn.call({"command": "list"})["skills"]} == {entry.name for entry in entries}
        assert owner.list_skills()["task_profile_policy"] == "shared"
        assert "Skill profile policy: shared" in turn.prompt_catalog()
    finally:
        turn.close()


def test_task_kind_change_revokes_existing_selection_without_changing_role(profile):
    owner = SkillLibrary(Preferences(), str(profile), backend="custom")
    turn = owner.prepare_turn("$screph-plugin-authoring")
    owner.task_kind = TaskKind.CODE
    assert owner.agent == "assistant"
    with pytest.raises(SkillError) as failure:
        turn.native_inputs()
    assert failure.value.code == "changed_skill_scope"
    turn.close()


def test_public_task_mapping():
    assert task_kind_for_agent("assistant") is TaskKind.PROGRAM
    assert task_kind_for_agent("code") is TaskKind.CODE
    assert task_kind_for_competence("codegen") is TaskKind.CODE
    assert task_kind_for_competence("canvas") is TaskKind.PROGRAM
    with pytest.raises(ValueError):
        task_kind_for_agent("another-agent")
    with pytest.raises(SkillError):
        SkillLibrary(None, task_kind="unknown")


def test_workspace_badge_changes_task_label_without_changing_agent_title(qtbot, tmp_path, monkeypatch):
    from ai_agent.contracts import AgentContextSnapshot
    from tests.test_agent_application_tools import runtime_for
    from tests.test_ai_agent_task_lifecycle import window_for

    runtime = runtime_for(tmp_path)
    # This test renders the task badge, not the asynchronous skills settings page.
    monkeypatch.setattr("ui_common.agent_skills_view.SkillsBrowser.refresh", lambda self: None)
    context = AgentContextSnapshot("settings", competence="application", session_id="profile")
    window = window_for(SimpleNamespace(runtime=runtime, context=context), tmp_path, qtbot)
    assert window.windowTitle() == "Агенты"
    assert window.views.task_kind_label.text() == "Основной интерфейс"
    window.set_invocation_context(AgentContextSnapshot("workspace", competence="codegen", session_id="profile"))
    assert window.views.task_kind_label.text() == "Код"
    assert window.views.task_kind_label.property("taskKind") == "code"
    window.retranslate_ui()
    assert window.windowTitle() == "Агенты"
    assert window.views.task_kind_label.text() == "Код"
