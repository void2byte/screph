"""Mode/role admission is enforced at read time, not just by a GUI filter."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.agent_skills import SkillError, SkillLibrary
from runtime.agent_skills import packages
from runtime.agent_skills.settings_schema import get_agent_skills_provider
from settings_core import JsonSettingsStore, SettingsRegistry, SettingsService, SettingsValidationError


class Preferences:
    def __init__(self, mode="gui_automation", **values):
        self.values = {"cv.app_mode": mode, "selector.app_mode": mode, **values}

    def get_setting(self, key, default=None):
        return deepcopy(self.values.get(key, default))

    def set_setting(self, key, value):
        self.values[key] = deepcopy(value)
        return True


def make_package(root, name, mode, agent):
    directory = root / name
    directory.mkdir(parents=True)
    body = f"---\nname: {name}\ndescription: {name} knowledge\n---\nUse the owner contract.\n"
    (directory / "SKILL.md").write_text(body, encoding="utf-8")
    (directory / "reference.md").write_text("Exact evidence", encoding="utf-8")
    data = dict(schema_version="1.0", id="screph." + name, name=name, description=name,
                version="0.1.0", skill_entry="SKILL.md", modes=[mode], agents=[agent],
                stages=["code_authoring" if agent == "code" else "image_analysis"],
                files={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.iterdir()})
    (directory / packages.MANIFEST).write_text(json.dumps(data), encoding="utf-8")
    return directory / "SKILL.md"


@pytest.fixture
def library_state(tmp_path, monkeypatch):
    root = tmp_path / "builtin"
    paths = {
        "markup": make_package(root, "markup", "gui_automation", "assistant"),
        "program": make_package(root, "program", "gui_automation", "code"),
        "inspection": make_package(root, "inspection", "industrial", "assistant"),
    }
    (root / "catalog.json").write_text(json.dumps(dict(schema_version="1.0", skills=list(paths))), encoding="utf-8")
    monkeypatch.setattr(packages, "BUILTIN_ROOT", root)
    monkeypatch.setattr("runtime.agent_skills.library.BUILTIN_ROOT", root)
    profile = SimpleNamespace(home=tmp_path / "account", inherit_user_config=False)
    profile.home.mkdir()
    monkeypatch.setattr(SkillLibrary, "_profile", lambda _: profile)
    monkeypatch.setattr(SkillLibrary, "_connect", lambda *args: pytest.fail("Custom discovery started native runtime"))
    # These mode tests intentionally inspect both task profiles. Separate
    # task-profile coverage verifies the specialized product default.
    settings = Preferences(**{"agent_skills.agent_policy": "shared"})
    return SimpleNamespace(settings=settings, profile=profile, paths=paths,
                           library=SkillLibrary(settings, backend="custom"))


def names(turn):
    return {row["name"] for row in turn.call({"command": "list"})["skills"]}


def skill_ref(turn, name):
    return next(row["skill_ref"] for row in turn.call({"command": "list"})["skills"] if row["name"] == name)


@pytest.mark.parametrize("mode,expected", [
    ("general", {"markup", "program", "inspection"}),
    ("gui_automation", {"markup", "program"}),
    ("industrial", {"inspection"}), ("uav", set()), ("ground_robotics", set()),
])
def test_program_mode_filters_catalog_mentions_and_direct_reads(library_state, mode, expected):
    state = library_state
    state.settings.values.update({"cv.app_mode": mode, "selector.app_mode": mode})
    turn = state.library.prepare_turn("")
    assert names(turn) == expected
    for name, path in state.paths.items():
        if name in expected:
            assert state.library.prepare_turn("$" + name).selected_text()
        else:
            assert f'"name": "{name}"' not in turn.prompt_catalog()
            # A denied skill has no issued model reference; a host path cannot
            # bypass admission. Explicit local selection still reports disabled.
            with pytest.raises(SkillError, match="outside this turn"):
                turn.call({"command": "read", "skill_ref": str(path)})
            with pytest.raises(SkillError, match="disabled"):
                state.library.prepare_turn("$" + name, selected_paths=[str(path)])
            with pytest.raises(SkillError, match="disabled"):
                state.library.read_skill(str(path))
            with pytest.raises(SkillError, match="disabled"):
                state.library.read_reference(str(path), "reference.md")
            assert state.library.preview_skill(str(path))


@pytest.mark.parametrize("preset,agent,expected", [
    ("shared", "assistant", {"markup", "program"}), ("shared", "code", {"markup", "program"}),
    ("specialized", "assistant", {"markup"}), ("specialized", "code", {"program"}),
    ("assistant_includes_code", "assistant", {"markup", "program"}),
    ("assistant_includes_code", "code", {"program"}),
])
def test_role_presets_are_preferences(library_state, preset, agent, expected):
    state = library_state
    state.library.set_policy("agent_policy", preset)
    library = SkillLibrary(state.settings, backend="custom", agent=agent)
    assert names(library.prepare_turn("")) == expected
    library.set_rule("screph.markup", {"agents": ["code"]})
    assert ("markup" in names(library.prepare_turn(""))) == (agent == "code")


def test_rules_and_sources_have_real_consumers_and_do_not_grant_tools(library_state):
    library = library_state.library
    library.set_rule("screph.inspection", {"modes": ["gui_automation"]})
    assert "inspection" in names(library.prepare_turn(""))
    library.set_enabled(str(library_state.paths["markup"]), False)
    assert "markup" not in names(library.prepare_turn(""))
    assert library.get_rule("screph.markup") == {"enabled": False}
    library.reset_rule("screph.markup")
    assert "markup" in names(library.prepare_turn(""))
    library.set_rule("screph.markup", {"agents": []})
    assert "markup" not in names(library.prepare_turn(""))
    library.set_policy("sources", [])
    assert names(library.prepare_turn("")) == set()
    with pytest.raises(SkillError):
        library.prepare_turn("").call({"command": "execute"})


@pytest.mark.parametrize("change", ["mode", "rule", "source", "preset"])
def test_changed_access_invalidates_old_turn_including_references(library_state, change):
    state = library_state
    turn = state.library.prepare_turn("$markup")
    assert turn.selected_text()
    reference = skill_ref(turn, "markup")
    if change == "mode":
        state.settings.values["cv.app_mode"] = "industrial"
        state.settings.values["selector.app_mode"] = "industrial"
    elif change == "rule":
        state.library.set_rule("screph.markup", {"enabled": False})
    elif change == "source":
        state.library.set_policy("sources", [])
    else:
        state.library.set_policy("agent_policy", "specialized")
    for read in (turn.prompt_catalog, turn.selected_text, turn.native_inputs,
                 lambda: turn.call({"command": "read", "skill_ref": reference,
                                    "relative_path": "reference.md"})):
        with pytest.raises(SkillError) as exc:
            read()
        assert exc.value.code == "changed_skill_scope"


def test_unaligned_modes_fail_closed_but_explicit_all_is_available(library_state):
    state = library_state
    state.settings.values["selector.app_mode"] = "industrial"
    assert names(state.library.prepare_turn("")) == set()
    assert {row["access_reason"] for row in state.library.list_skills()["skills"]} == {"mode_unresolved"}
    state.library.set_policy("mode_policy", "all")
    assert names(state.library.prepare_turn("")) == set(state.paths)


def test_unclassified_native_preferences_cannot_be_overridden(library_state):
    state = library_state
    directory = state.profile.home / "skills" / "external"
    directory.mkdir(parents=True)
    path = directory / "SKILL.md"
    path.write_text("---\nname: external\ndescription: User instructions\n---\nRead only", encoding="utf-8")
    assert "external" not in names(state.library.prepare_turn(""))
    state.library.set_policy("unclassified_policy", "all_modes")
    assert "external" in names(state.library.prepare_turn(""))
    (state.profile.home / "config.toml").write_text("[[skills.config]]\nname='external'\nenabled=false\n")
    state.library.set_rule(str(path), {"enabled": True, "modes": ["gui_automation"], "agents": ["assistant"]})
    assert "external" not in names(state.library.prepare_turn(""))


def test_package_reference_and_manifest_cannot_change_during_turn(library_state):
    state = library_state
    turn = state.library.prepare_turn("$markup")
    model_reference = skill_ref(turn, "markup")
    reference = state.paths["markup"].parent / "reference.md"
    reference.write_text("Changed", encoding="utf-8")
    with pytest.raises(SkillError) as error:
        turn.call({"command": "read", "skill_ref": model_reference, "relative_path": "reference.md"})
    assert error.value.code == "changed_skill"
    manifest = reference.parent / packages.MANIFEST
    content = json.loads(manifest.read_text())
    content["files"]["reference.md"] = hashlib.sha256(reference.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(content))
    with pytest.raises(SkillError) as error:
        turn.selected_text()
    assert error.value.code == "changed_skill"


def test_invalid_metadata_cannot_expand_inventory_or_escape(library_state):
    state = library_state
    path = state.paths["markup"].parent / packages.MANIFEST
    content = json.loads(path.read_text())
    content["files"]["../secret.md"] = "0" * 64
    path.write_text(json.dumps(content))
    catalogue = state.library.list_skills()
    assert catalogue["errors"]
    assert "markup" not in names(state.library.prepare_turn(""))


def test_typed_policy_roundtrip_and_rejection(tmp_path):
    registry = SettingsRegistry()
    registry.register_provider(get_agent_skills_provider())
    store = JsonSettingsStore(tmp_path / "settings.json")
    service = SettingsService(registry, store)
    service.set("agent_skills.rules", {"screph.markup": {"modes": [], "agents": ["code"], "enabled": False}})
    loaded = SettingsService(registry, store)
    assert loaded.get("agent_skills.rules") == service.get("agent_skills.rules")
    for invalid in ({"screph.markup": {"agents": ["administrator"]}},
                    {"screph.markup": {"enabled": "yes"}}, {"screph.markup": {"tools": ["shell"]}}):
        with pytest.raises(SettingsValidationError):
            service.set("agent_skills.rules", invalid)


def test_explicit_instruction_and_reference_reads_share_one_budget(library_state):
    state = library_state
    directory = state.profile.home / "skills" / "large"
    directory.mkdir(parents=True)
    path = directory / "SKILL.md"
    path.write_text("---\nname: large\ndescription: bounded\n---\n" + "a" * 64000, encoding="utf-8")
    (directory / "reference.md").write_text("r" * 65500, encoding="utf-8")
    state.library.set_policy("unclassified_policy", "all_modes")
    turn = state.library.prepare_turn("$large")
    reference = skill_ref(turn, "large")
    for _ in range(3):
        turn.call({"command": "read", "skill_ref": reference, "relative_path": "reference.md"})
    with pytest.raises(SkillError) as exc:
        turn.call({"command": "read", "skill_ref": reference, "relative_path": "reference.md"})
    assert exc.value.code == "skill_budget_exceeded"


@pytest.mark.build_tooling
def test_shipped_content_and_both_build_targets():
    entries, errors = packages.builtin_entries()
    catalog = json.loads((packages.BUILTIN_ROOT / "catalog.json").read_text(encoding="utf-8"))
    assert not errors and len(entries) == len(catalog["skills"])
    assert {agent for entry in entries for agent in entry.agents} == {"assistant", "code"}
    assert sum(entry.agents == ("assistant",) for entry in entries) == 22
    assert sum(entry.agents == ("code",) for entry in entries) == 9
    assert "screph.gui.indicators-state" in {entry.id for entry in entries}
    assert "screph.gui.game-state" not in {entry.id for entry in entries}
    for entry in entries:
        for relative in entry.files:
            assert packages.verified_text(entry, relative)
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "scripts/nuitka_build_manifest.json").read_text())
    for target in ("main", "pro_agent"):
        assert {"source": "runtime\\agent_skills\\builtin", "target": "runtime\\agent_skills\\builtin"} in manifest["targets"][target]["data_dirs"]
    import tomllib
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = project["tool"]["setuptools"]["package-data"]["runtime.agent_skills"]
    for entry in entries:
        for relative in entry.files:
            resource = (Path(entry.path).parent / relative).relative_to(root / "runtime/agent_skills")
            assert any(resource.match(pattern) for pattern in patterns), resource


@pytest.mark.parametrize("mode", ["general", "gui_automation", "industrial", "uav", "ground_robotics"])
def test_camera_skills_real_catalog_and_read_admission(tmp_path, monkeypatch, mode):
    profile = SimpleNamespace(home=tmp_path / "account", inherit_user_config=False)
    profile.home.mkdir()
    monkeypatch.setattr(SkillLibrary, "_profile", lambda _: profile)
    monkeypatch.setattr(SkillLibrary, "_connect", lambda *args: pytest.fail("Knowledge discovery started native runtime"))
    settings = Preferences(mode, **{"agent_skills.sources": ["builtin"]})
    library = SkillLibrary(settings, backend="custom")
    camera_names = {"camera-spec-research", "camera-calibration"}
    turn = library.prepare_turn("")
    try:
        assert names(turn) & camera_names == (set() if mode == "gui_automation" else camera_names)
        entries, errors = packages.builtin_entries()
        assert not errors
        for entry in entries:
            if entry.name not in camera_names:
                continue
            if mode == "gui_automation":
                with pytest.raises(SkillError) as error:
                    library.read_skill(entry.path)
                assert error.value.code == "disabled_skill"
                with pytest.raises(SkillError):
                    library.prepare_turn("$" + entry.name)
            else:
                ref = skill_ref(turn, entry.name)
                for relative in entry.files:
                    read = turn.call({"command": "read", "skill_ref": ref, "relative_path": relative})
                    assert read["text"] == packages.verified_text(entry, relative)
        if mode != "gui_automation":
            settings.values.update({"cv.app_mode": "gui_automation", "selector.app_mode": "gui_automation"})
            with pytest.raises(SkillError) as error:
                turn.call({"command": "read", "skill_ref": ref})
            assert error.value.code == "changed_skill_scope"
    finally:
        turn.close()
