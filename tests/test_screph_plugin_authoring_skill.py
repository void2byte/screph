"""Plugin authoring knowledge uses the existing bounded, revocable skill turn."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from runtime.agent_skills import SkillError, SkillLibrary
from runtime.agent_skills import packages
from runtime.agent_skills.settings_schema import AGENTS, MODES


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "runtime/agent_skills/builtin/screph-plugin-authoring"
IDENTITY = "screph.plugin.authoring"


class Preferences:
    def __init__(self, mode):
        self.values = {"cv.app_mode": mode, "selector.app_mode": mode,
                       "agent_skills.sources": ["builtin"],
                       "agent_skills.agent_policy": "specialized"}

    def get_setting(self, key, default=None):
        return deepcopy(self.values.get(key, default))


def library(tmp_path, monkeypatch, *, mode="general", agent="code"):
    profile = SimpleNamespace(home=tmp_path / "account", inherit_user_config=False)
    profile.home.mkdir(exist_ok=True)
    monkeypatch.setattr(SkillLibrary, "_profile", lambda _: profile)
    monkeypatch.setattr(SkillLibrary, "_connect", lambda *args: pytest.fail("Skill discovery started a runtime"))
    settings = Preferences(mode)
    return SkillLibrary(settings, str(tmp_path), backend="custom", agent=agent), settings


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("mode", MODES)
def test_shipped_plugin_skill_available_to_both_roles_in_all_modes(tmp_path, monkeypatch, mode, agent):
    owner, _ = library(tmp_path, monkeypatch, mode=mode, agent=agent)
    turn = owner.prepare_turn("$screph-plugin-authoring create a domain UI")
    try:
        entry = next(row for row in turn.call({"command": "list"})["skills"]
                     if row["name"] == "screph-plugin-authoring")
        assert entry["agents"] == ["assistant", "code"]
        assert entry["stages"] == ["code_authoring"]
        assert entry["version"] == "0.1.0"
        assert "path" not in entry and "id" not in entry
        assert turn.native_inputs() == [{"type": "skill", "name": "screph-plugin-authoring",
                                         "path": str((SKILL / "SKILL.md").resolve())}]
        manifest = json.loads((SKILL / packages.MANIFEST).read_text(encoding="utf-8"))
        for relative, digest in manifest["files"].items():
            raw = (SKILL / relative).read_bytes()
            delivered = turn.call({"command": "read", "skill_ref": entry["skill_ref"],
                                   "relative_path": relative})
            assert hashlib.sha256(raw).hexdigest() == digest
            assert delivered["text"] == raw.decode("utf-8")
    finally:
        turn.close()


def test_implicit_catalog_respects_disabled_skill_and_live_revocation(tmp_path, monkeypatch):
    owner, settings = library(tmp_path, monkeypatch)
    turn = owner.prepare_turn("Create useful controls for a recurring domain workflow")
    catalog = turn.prompt_catalog()
    entry = next(row for row in turn.call({"command": "list"})["skills"]
                 if row["name"] == "screph-plugin-authoring")
    assert "screph-plugin-authoring" in catalog
    assert str(SKILL) not in catalog
    assert turn.native_inputs() == []  # Implicit relevance does not force attachment or another turn.
    settings.values["agent_skills.rules"] = {IDENTITY: {"enabled": False}}
    with pytest.raises(SkillError) as failure:
        turn.call({"command": "read", "skill_ref": entry["skill_ref"]})
    assert failure.value.code == "changed_skill_scope"
    turn.close()
    fresh = owner.prepare_turn("Create controls")
    try:
        assert "screph-plugin-authoring" not in fresh.prompt_catalog()
    finally:
        fresh.close()
    with pytest.raises(SkillError) as failure:
        owner.prepare_turn("$screph-plugin-authoring")
    assert failure.value.code == "disabled_skill"


def test_skill_relative_links_and_existing_packaging_cover_complete_package():
    import tomllib

    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]["runtime.agent_skills"]
    selected = {p.resolve() for pattern in patterns for p in (ROOT / "runtime/agent_skills").glob(pattern)}
    for source in SKILL.rglob("*"):
        if not source.is_file():
            continue
        assert source.stat().st_size <= 64 * 1024
        assert source.resolve() in selected
        if source.suffix == ".md":
            for target in re.findall(r"\]\(([^)]+)\)", source.read_text(encoding="utf-8")):
                resolved = (source.parent / target).resolve()
                assert resolved.is_relative_to(SKILL.resolve()) and resolved.is_file()
    from application_plugins import launcher
    for source in (SKILL / "SKILL.md", SKILL / "references/package-and-verification.md"):
        names = re.findall(r"application_plugins\.launcher\.([a-z_]+)\(", source.read_text(encoding="utf-8"))
        assert names, "The skill must identify the actual manager entry"
        assert all(name in launcher.__all__ and callable(getattr(launcher, name)) for name in names)
