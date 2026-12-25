"""Skill preferences/read scope without model inference or account access."""

from copy import deepcopy
from pathlib import Path
import json
import shutil
from types import SimpleNamespace

import pytest

from runtime.agent_skills import SkillError, SkillLibrary
from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.host import CodexHost


def skill_file(root, name="example", body="Use the bounded application tools."):
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: Example skill.\n---\n{body}", encoding="utf-8")
    return path


def metadata(path, *, name=None, enabled=True):
    return {"name": name or path.parent.name, "description": "Example skill.",
            "path": str(path), "scope": "user", "enabled": enabled}


def skill_ref(turn, name="example"):
    return next(row["skill_ref"] for row in turn.call({"command": "list"})["skills"] if row["name"] == name)


@pytest.fixture
def library_fixture(tmp_path, monkeypatch):
    profile = SimpleNamespace(home=tmp_path / "home", inherit_user_config=False)
    skill = skill_file(profile.home / "skills")
    rows = [metadata(skill)]
    calls, clients = [], []

    class Client:
        closed = False

        def request(self, method, params, **kwargs):
            calls.append((method, dict(params)))
            if kwargs.get("cancelled") and kwargs["cancelled"]():
                raise SkillError("cancelled", code="cancelled")
            if method == "skills/list":
                return {"data": [{"cwd": params["cwds"][0], "skills": deepcopy(rows), "errors": []}]}
            assert method == "skills/config/write"
            next(row for row in rows if row["path"] == params["path"])["enabled"] = params["enabled"]
            return {"effectiveEnabled": params["enabled"]}

        def close(self):
            self.closed = True

    def connect(**kwargs):
        assert kwargs["role"] == "skills"
        assert kwargs["home"] == profile.home
        client = Client()
        clients.append(client)
        return client

    monkeypatch.setattr("runtime.agent_hosts.codex.account_profile.selected_account_profile", lambda _: profile)
    monkeypatch.setattr("runtime.dependencies.codex.selected_executable", lambda _: tmp_path / "codex.exe")
    monkeypatch.setattr("runtime.agent_hosts.codex.service.connect", connect)
    return SimpleNamespace(library=SkillLibrary(None, program_mode="general"), profile=profile, path=skill, rows=rows,
                           calls=calls, clients=clients, connect=connect)


def test_constructor_is_cheap_native_preferences_and_disabled_preview(library_fixture):
    state = library_fixture
    assert state.calls == []
    assert state.library.list_skills()["skills"][0]["enabled"]
    state.library.set_enabled(str(state.path), False)
    assert state.library.list_skills()["skills"][0]["enabled"] is False
    assert "bounded application tools" in state.library.preview_skill(str(state.path))
    with pytest.raises(SkillError, match="disabled"):
        state.library.read_skill(str(state.path))
    with pytest.raises(SkillError, match="disabled"):
        state.library.prepare_turn("Use $example")
    assert all(client.closed for client in state.clients)
    assert {method for method, _ in state.calls} == {"skills/list", "skills/config/write"}


def test_turn_explicit_implicit_scope_revocation_and_changed_body(library_fixture):
    state = library_fixture
    turn = state.library.prepare_turn("Use $example. Do not interpret $HOME")
    assert turn.native_inputs() == [{"type": "skill", "name": "example", "path": str(state.path)}]
    assert "example" in turn.prompt_catalog()
    assert "bounded application tools" in turn.selected_text()
    reference = skill_ref(turn)
    assert turn.call({"command": "read", "skill_ref": reference})["text"]
    other = skill_file(state.profile.home / "skills", "later")
    state.rows.append(metadata(other))
    with pytest.raises(SkillError, match="outside this turn"):
        turn.call({"command": "read", "skill_ref": str(other)})
    state.rows[0]["enabled"] = False
    with pytest.raises(SkillError, match="disabled"):
        turn.call({"command": "read", "skill_ref": reference})
    with pytest.raises(SkillError, match="disabled"):
        turn.native_inputs()
    state.rows[0]["enabled"] = True
    state.path.write_text("Changed instructions", encoding="utf-8")
    with pytest.raises(SkillError, match="changed"):
        turn.call({"command": "read", "skill_ref": reference})
    with pytest.raises(SkillError, match="changed"):
        turn.native_inputs()
    turn.close()
    with pytest.raises(SkillError, match="ended"):
        turn.call({"command": "read", "skill_ref": reference})


def test_model_references_hide_host_metadata_preserve_authored_text_and_expire(library_fixture):
    state = library_fixture
    example = "Read C:/documented-example/input.png; keep !`inline syntax` unchanged."
    state.path.write_text(state.path.read_text(encoding="utf-8") + "\n" + example, encoding="utf-8")
    state.rows[0]["interface"] = {"defaultPrompt": str(state.path.parent)}
    turn = state.library.prepare_turn("$example")
    reference = skill_ref(turn)
    listing = turn.call({"command": "list"})
    prompt = turn.prompt_catalog()
    read = turn.call({"command": "read", "skill_ref": reference})
    assert json.loads(prompt.splitlines()[-1]) == listing["skills"]
    assert reference in turn.selected_text() and read["skill_ref"] == reference
    assert example in turn.selected_text() and example in read["text"]
    for payload in (listing, read):
        assert str(state.profile.home) not in json.dumps(payload).replace("\\\\", "\\")
    assert str(state.profile.home) not in prompt
    assert str(state.profile.home) not in turn.selected_text()
    assert all("id" not in row and "path" not in row and "interface" not in row for row in listing["skills"])
    assert turn.native_inputs()[0]["path"] == str(state.path)

    other_turn = state.library.prepare_turn("$example")
    assert skill_ref(other_turn) != reference
    for forged in (reference, str(state.path), [reference], None):
        with pytest.raises(SkillError) as error:
            other_turn.call({"command": "read", "skill_ref": forged})
        assert error.value.code == "unknown_skill"
        assert str(state.profile.home) not in str(error.value)
    with pytest.raises(SkillError, match="Invalid skill read arguments"):
        turn.call({"command": "read", "path": str(state.path)})
    with pytest.raises(SkillError) as error:
        turn.call({"command": "read", "skill_ref": reference, "relative_path": str(state.path)})
    assert error.value.code == "invalid_reference"
    assert str(state.profile.home) not in str(error.value)
    turn.close()
    with pytest.raises(SkillError) as error:
        turn.call({"command": "read", "skill_ref": reference})
    assert error.value.code == "closed_skill_turn"


def test_duplicate_name_requires_exact_ui_selection(library_fixture):
    state = library_fixture
    duplicate = skill_file(state.profile.home / "other", "example")
    state.rows.append(metadata(duplicate))
    with pytest.raises(SkillError, match="ambiguous"):
        state.library.prepare_turn("Use $example")
    selected = state.library.prepare_turn("Use $example", selected_paths=[str(duplicate)])
    assert [item["path"] for item in selected.native_inputs()] == [str(duplicate)]


def test_turn_cannot_follow_live_account_selection(library_fixture):
    state = library_fixture
    turn = state.library.prepare_turn("Use $example")
    state.profile.home = state.profile.home.parent / "another-account"
    with pytest.raises(SkillError, match="account or project changed"):
        turn.native_inputs()


@pytest.mark.parametrize("relative", ["../outside.txt", "references/../../outside.txt", "C:/outside.txt",
                                      "\\\\server\\share\\outside.txt", "/outside.txt", "references:stream"])
def test_reference_traversal_is_denied(library_fixture, relative):
    state = library_fixture
    with pytest.raises(SkillError, match="relative path"):
        state.library.read_reference(str(state.path), relative)


def test_references_raw_content_binary_size_and_cancellation(library_fixture, tmp_path):
    state = library_fixture
    refs = state.path.parent / "references"
    refs.mkdir()
    path = refs / "example.md"
    path.write_text("Raw !`never-execute-this` content", encoding="utf-8")
    turn = state.library.prepare_turn("", should_stop=lambda: False)
    assert turn.call({"command": "read", "skill_ref": skill_ref(turn),
                      "relative_path": "references/example.md"})["text"] == "Raw !`never-execute-this` content"
    path.write_bytes(b"\x00binary")
    with pytest.raises(SkillError, match="text"):
        state.library.read_reference(str(state.path), "references/example.md")
    path.write_bytes(b"x" * (65536 + 1))
    with pytest.raises(SkillError, match="64 KiB"):
        state.library.read_reference(str(state.path), "references/example.md")
    with pytest.raises(SkillError, match="cancelled"):
        state.library.prepare_turn("", should_stop=lambda: True)


def test_reference_symlink_escape_is_denied(library_fixture, tmp_path):
    state = library_fixture
    outside = tmp_path / "outside.md"
    outside.write_text("outside")
    link = state.path.parent / "outside-link.md"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation unavailable on this host")
    with pytest.raises(SkillError, match="outside"):
        state.library.read_reference(str(state.path), link.name)


def test_unavailable_runtime_uses_sdk_parser_without_mcp_or_commands(library_fixture, monkeypatch):
    state = library_fixture

    def unavailable(**kwargs):
        raise CodexError("missing", code="runtime_unavailable")

    monkeypatch.setattr("runtime.agent_hosts.codex.service.connect", unavailable)
    state.path.write_text("---\nname: example\ndescription: Example skill.\n---\nRaw !`never-execute`", encoding="utf-8")
    (state.profile.home / "config.toml").write_text(
        "[[skills.config]]\nname = 'example'\nenabled = false\n", encoding="utf-8")
    catalogue = state.library.list_skills()
    assert catalogue["source"] == "local_openhands"
    assert catalogue["errors"] and catalogue["skills"][0]["enabled"] is False
    assert "!`never-execute`" in state.library.preview_skill(str(state.path))
    with pytest.raises(SkillError, match="requires.*native Codex"):
        state.library.set_enabled(str(state.path), True)


class FakeRpc:
    running = True
    pid = 42

    def __init__(self, path):
        self.path, self.calls = path, []

    def observe(self, callback):
        pass

    def request(self, method, params, **kwargs):
        self.calls.append(method)
        if method == "skills/list":
            return {"data": [{"skills": [metadata(self.path)]}]}
        return {}

    def close(self):
        self.running = False
        return True


def test_host_skills_role_is_finite_and_preferences_require_catalogue(tmp_path):
    path = skill_file(tmp_path)
    rpc = FakeRpc(path)
    host = CodexHost(rpc, identity="skills-test")
    lease, agent = host.acquire("skills"), host.acquire("agent")
    try:
        for method in ["thread/start", "account/read", "command/exec", "skills/extraRoots/set", "unknown", 42]:
            with pytest.raises(CodexError):
                host.request(lease, method, {})
        with pytest.raises(CodexError):
            host.request(agent, "skills/list", {"cwds": [str(tmp_path)]})
        with pytest.raises(CodexError):
            host.request(lease, "skills/config/write", {"path": str(path), "enabled": True})
        host.request(lease, "skills/list", {"cwds": [str(tmp_path)], "forceReload": True})
        for params in [{"name": "example", "enabled": True}, {"path": str(path), "enabled": 1},
                       {"path": str(tmp_path / "not-skill.txt"), "enabled": True}]:
            with pytest.raises(CodexError):
                host.request(lease, "skills/config/write", params)
        host.request(lease, "skills/config/write", {"path": str(path), "enabled": False})
        assert rpc.calls == ["skills/list", "skills/config/write"]
    finally:
        host.shutdown()


def test_real_isolated_codex_system_creator_and_native_enable(tmp_path):
    from runtime.agent_hosts.codex.policy import child_environment, launch_command
    from runtime.agent_hosts.codex.rpc import CodexRpcClient
    executable = shutil.which("codex.exe") or shutil.which("codex")
    if not executable:
        pytest.skip("Installed Codex is unavailable")
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    path = skill_file(home / "skills")
    rpc = CodexRpcClient(launch_command(executable), cwd=str(work), env=child_environment(home))
    host = None
    try:
        rpc.request("initialize", {"clientInfo": {"name": "screph-skill-test", "version": "1"},
                                   "capabilities": {"experimentalApi": True}})
        rpc.notify("initialized")
        host = CodexHost(rpc, identity="isolated-skills-test")
        lease = host.acquire("skills")
        params = {"cwds": [str(work)], "forceReload": True}
        rows = host.request(lease, "skills/list", params)["data"][0]["skills"]
        assert any(row["name"] == "skill-creator" and row["scope"] == "system" for row in rows)
        host.request(lease, "skills/config/write", {"path": str(path), "enabled": False})
        rows = host.request(lease, "skills/list", params)["data"][0]["skills"]
        assert next(row for row in rows if row["name"] == "example")["enabled"] is False
        assert "enabled = false" in (home / "config.toml").read_text()
        assert host.release(lease)
    finally:
        if host:
            host.shutdown()
        else:
            rpc.close()
