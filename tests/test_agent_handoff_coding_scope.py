from __future__ import annotations

from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy

import json
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.agent_handoff_v2 import CodingScope, prepare_agent_handoff
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator, WritePolicyViolation
from tests.test_agent_handoff_v2 import _write_project


def _scope(root: Path, **changes) -> CodingScope:
    payload = {"workspace": str(root), "primary_file": "sample_program/main.py",
               "write_allow_patterns": ["sample_program/**"]}
    payload.update(changes)
    return CodingScope.from_payload(payload, authority_root=root.parent)


@pytest.mark.parametrize("changes", [
    {"workspace": "relative"}, {"primary_file": "../outside.py"},
    {"primary_file": "C:/outside.py"}, {"primary_file": "sample_program\\main.py"},
    {"primary_file": "sample_program/./main.py"}, {"primary_file": "sample_program//main.py"},
    {"primary_file": "sample_program/main*.py"}, {"primary_file": "sample_program/NUL.py"},
    {"primary_file": "sample_program/main[1].py"},
    {"primary_file": "sample_program/main.py:stream"}, {"primary_file": 12},
    {"write_allow_patterns": ["**"]}, {"write_allow_patterns": ["*"]},
    {"write_allow_patterns": ["**/*"]}, {"write_allow_patterns": ["screph*/**"]},
    {"write_allow_patterns": ["../**"]}, {"write_allow_patterns": ["/sample_program/**"]},
    {"write_allow_patterns": ["src/**"]}, {"write_allow_patterns": []},
    {"write_allow_patterns": ["sample_program/**"] * 2},
    {"write_allow_patterns": [["sample_program/**"]]},
    {"write_allow_patterns": ["sample_program/**", *[f"file{i}" for i in range(64)]]},
    {"write_allow_patterns": ["sample_program/**", "x" * 513]},
    {"permission_mode": "full"},
])
def test_scope_rejects_unbounded_nonportable_or_unknown_authority(tmp_path, changes):
    with pytest.raises(ValueError):
        _scope(tmp_path, **changes)


def test_scope_is_frozen_and_requires_existing_host_root(tmp_path):
    scope = _scope(tmp_path)
    with pytest.raises(FrozenInstanceError):
        scope.primary_file = "other.py"
    with pytest.raises(ValueError, match="authority root"):
        CodingScope.from_payload(scope.to_payload(), authority_root=tmp_path / "missing")
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    try:
        with pytest.raises(ValueError, match="authority root"):
            CodingScope.from_payload({**scope.to_payload(), "workspace": str(outside)}, authority_root=tmp_path)
    finally:
        outside.rmdir()


@pytest.mark.parametrize("replace_root", [False, True])
def test_scope_revalidates_directory_identity(tmp_path, replace_root):
    authority = tmp_path / "authority"
    workspace = authority / "package"
    workspace.mkdir(parents=True)
    scope = _scope(workspace)
    changed = authority if replace_root else workspace
    changed.rename(changed.with_name(changed.name + "-old"))
    workspace.mkdir(parents=True)
    with pytest.raises(ValueError, match="identity changed"):
        scope.revalidate()


def _link_directory(link: Path, target: Path):
    if os.name == "nt":
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if result.returncode:
            pytest.skip("Directory junction creation unavailable")
    else:
        link.symlink_to(target, target_is_directory=True)


def test_scope_rejects_links_initially_and_after_capture(tmp_path):
    outside = tmp_path / "outside"
    workspace = tmp_path / "workspace"
    outside.mkdir()
    workspace.mkdir()
    scope = _scope(workspace)
    link = workspace / "sample_program"
    _link_directory(link, outside)
    try:
        with pytest.raises(ValueError, match="link"):
            _scope(workspace)
        with pytest.raises(ValueError, match="link"):
            scope.revalidate()
    finally:
        link.rmdir() if os.name == "nt" else link.unlink()


def test_handoff_preserves_exact_existing_package_scope_and_protects_source_inputs(tmp_path, monkeypatch):
    from ide_interaction.agent_handoff_v2 import verification
    monkeypatch.setattr(verification, "verification_python_command", lambda *_: (sys.executable,))
    source = tmp_path / "canvas"
    source.mkdir()
    canonical = _write_project(source)
    artifacts = source / "handoff-v2_artifacts"
    artifacts.mkdir()
    asset = artifacts / "source.png"
    asset.write_bytes(b"immutable")
    scope = _scope(tmp_path, write_allow_patterns=["sample_program/**", "canvas/**"])
    prep = prepare_agent_handoff(project_file_policy=all_project_file_policy(), 
        workspace=tmp_path, canonical_project_path=canonical,
        adapter_profile_id="screph_code", objective="Update the existing package",
        coding_scope=scope, control_store=ControlStore(tmp_path / "control.sqlite3"),
    )
    task = prep.intent.task
    assert task.target["primary_file"] == "sample_program/main.py"
    assert task.target["target_id"] == "python"
    assert task.target["language"] == "python"
    assert task.verification[0]["argv"][-1] == scope.primary_file
    assert tuple(task.write_policy["allow"]) == scope.write_allow_patterns
    assert "canvas/project.json" in task.write_policy["deny"]
    assert "canvas/handoff-v2_artifacts/**" in task.write_policy["deny"]
    evaluator = WritePolicyEvaluator.from_payload(workspace_root=tmp_path, write_policy=task.write_policy)
    assert evaluator.assert_write_allowed(raw_path="sample_program/existing.py",
                                         resolved_path=tmp_path / "sample_program/existing.py")
    for relative in ("main.py", "src/new.py", "canvas/project.json", "canvas/handoff-v2_artifacts/source.png",
                     "screph_agent_handoff/v2/task.json"):
        with pytest.raises(WritePolicyViolation):
            evaluator.assert_write_allowed(raw_path=relative, resolved_path=tmp_path / relative)
    assert canonical.read_text() == prep.published.canonical_path.read_text()
    assert asset.read_bytes() == b"immutable"


@pytest.mark.parametrize("workspace_is_parent", [False, True])
def test_a_copied_project_with_brackets_in_its_name_stays_protected(tmp_path, monkeypatch, workspace_is_parent):
    from ide_interaction.agent_handoff_v2 import verification
    monkeypatch.setattr(verification, "verification_python_command", lambda *_: (sys.executable,))
    project = tmp_path / "Смена [1]"
    source = project / "SCREPH_SOURCE_PROJECT"
    (source / "handoff-v2_artifacts").mkdir(parents=True)
    (source / "handoff-v2_artifacts/source.png").write_bytes(b"immutable")
    canonical = _write_project(source).rename(source / "Смена [1].json")
    workspace = tmp_path if workspace_is_parent else project

    prep = prepare_agent_handoff(
        project_file_policy=all_project_file_policy(), workspace=workspace,
        canonical_project_path=canonical, adapter_profile_id="screph_code",
        objective="Update the existing package", coding_scope=_scope(workspace),
        control_store=ControlStore(tmp_path / "control.sqlite3"),
    )

    # The whole folder is allowed here, so only the deny list can protect the project.
    evaluator = WritePolicyEvaluator.from_payload(workspace_root=workspace, write_policy={
        "roots": ["workspace://"], "allow": ["**/SCREPH_SOURCE_PROJECT/**"],
        "deny": prep.intent.task.write_policy["deny"],
    })
    folder = source.relative_to(workspace).as_posix()
    assert evaluator.assert_write_allowed(raw_path=f"{folder}/notes.txt", resolved_path=source / "notes.txt")
    for name in ("Смена [1].json", "handoff-v2_artifacts/source.png"):
        with pytest.raises(WritePolicyViolation, match="denied by task policy"):
            evaluator.assert_write_allowed(raw_path=f"{folder}/{name}", resolved_path=source / name)


def test_handoff_rejects_mismatched_workspace_and_target_language(tmp_path):
    canonical = _write_project(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    kwargs = dict(workspace=tmp_path, canonical_project_path=canonical,
                  adapter_profile_id="screph_code", objective="Update",
                  control_store=ControlStore(tmp_path / "control.sqlite3"))
    with pytest.raises(ValueError, match="workspace does not match"):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), **kwargs, coding_scope=_scope(other))
    with pytest.raises(ValueError, match="target language"):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), **kwargs, coding_scope=_scope(tmp_path, primary_file="sample_program/main.js"))
    with pytest.raises(ValueError, match="issued by the host"):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), **kwargs, coding_scope=_scope(tmp_path).to_payload())


def test_handoff_owner_required_output_cannot_widen_explicit_scope(tmp_path, monkeypatch):
    import ide_interaction.agent_handoff_v2.service as service
    monkeypatch.setattr(service, "required_output_paths", lambda _: ("screph-model-assets.json",))
    with pytest.raises(WritePolicyViolation, match="outside task allow"):
        prepare_agent_handoff(project_file_policy=all_project_file_policy(), workspace=tmp_path, canonical_project_path=_write_project(tmp_path),
                              adapter_profile_id="screph_code", objective="Update", coding_scope=_scope(tmp_path),
                              control_store=ControlStore(tmp_path / "control.sqlite3"))


@pytest.mark.parametrize("mode", ["codegen", "codex_cli", "generic_manual"])
def test_selector_forwards_only_supported_live_scope(qtbot, tmp_path, monkeypatch, mode):
    from tests.test_code_tool_handoff_status import _handler
    from screen_selector.selector.application import code_tool_service as service
    handler = _handler(qtbot)
    scope = _scope(tmp_path)
    received = []
    backend = SimpleNamespace(mode=mode, display_name="Fixture", send_generation_request=lambda **kw: received.append(kw))
    monkeypatch.setattr(service, "_resolve_backend", lambda _, *, selection=None: backend)
    def native(_handler, sender, *args, **kwargs):
        sender()
        return SimpleNamespace(status="starting")
    monkeypatch.setattr(service, "_schedule_native_codex_generation", native)
    result = service.send_code_context(handler, str(tmp_path), str(tmp_path / "project.json"),
                                      explicit_request=True, auto_generate=False, coding_scope=scope, project_file_policy={"copy_categories": []})
    if mode == "generic_manual":
        assert result.code == "unsupported_target"
        assert received == []
    else:
        assert received[0]["coding_scope"] is scope
        assert received[0]["auto_generate"] is False


def test_codegen_generation_keeps_scope_through_actual_pro_agent_delivery(tmp_path, monkeypatch):
    from optional_features import pro_agent
    from tests.test_pro_agent_codegen_boundary import DummySettingsManager
    backend = pro_agent.ProAgentCodegenBackend(DummySettingsManager())
    monkeypatch.setattr(backend, "_has_live_session", lambda _: True)
    received = []
    def invoke(method, params):
        assert method == "codegen.send_task_v2"
        received.append(params)
        transport = json.loads(Path(params["transport_path"]).read_text())
        return {"task_id": params["task"]["task_id"], "delivery_id": transport["delivery_id"],
                "request_path": params["transport_path"]}
    monkeypatch.setattr(pro_agent, "invoke_pro_agent", invoke)
    import ide_interaction.agent_handoff_v2.service as service
    monkeypatch.setattr(service, "ControlStore", lambda: ControlStore(tmp_path / "control.sqlite3"))
    scope = _scope(tmp_path)
    result = backend.send_generation_request(tmp_path, _write_project(tmp_path), None,
                                             objective="Update existing package", coding_scope=scope)
    assert result is not None
    task = received[0]["task"]
    assert task["target"]["primary_file"] == scope.primary_file
    assert tuple(task["write_policy"]["allow"]) == scope.write_allow_patterns


@pytest.mark.parametrize("desktop", [False, True])
def test_codex_generation_routes_keep_exact_host_scope(tmp_path, monkeypatch, desktop):
    from ide_interaction.codex_cli import CodexCLIInteraction
    from ide_interaction import codex_session, codex_desktop
    from runtime.agent_hosts.codex import settings as host_settings
    from runtime.dependencies import codex
    from tests.test_codex_coding_session import Settings
    import ide_interaction.agent_handoff_v2.service as service

    store = ControlStore(tmp_path / "control.sqlite3")
    monkeypatch.setattr(service, "ControlStore", lambda: store)
    monkeypatch.setattr(host_settings, "use_desktop_ui", lambda _: desktop)
    monkeypatch.setattr(codex, "selected_executable", lambda _: tmp_path / "codex.exe")
    monkeypatch.setattr(codex, "probe", lambda _: "fixture")
    monkeypatch.setattr(codex_session, "resolve_coding_route", lambda *_: SimpleNamespace(model=SimpleNamespace(id="fixture")))
    received = []
    class Session:
        def __init__(self, **kwargs):
            received.append(kwargs)
        def start(self):
            pass
        def stage(self):
            pass
    monkeypatch.setattr(codex_session, "CodexSession", Session)
    monkeypatch.setattr(codex_desktop, "check_desktop_admission", lambda _: None)
    monkeypatch.setattr(codex_desktop.desktop, "open_workspace", lambda *args, **kw: None)
    adapter = CodexCLIInteraction(Settings("confirm"))
    monkeypatch.setattr(adapter, "_check_workspace_admission", lambda _: None)
    scope = _scope(tmp_path)
    request = adapter.send_generation_request(tmp_path, _write_project(tmp_path), None,
                                              objective="Update existing package", coding_scope=scope)
    assert request.is_file()
    if desktop:
        transport_path = next((tmp_path / "screph_agent_handoff/v2/deliveries").glob("*/transport.json"))
        from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
        _transport, task, _ = load_and_validate_delivery_bundle(transport_path=transport_path, workspace=tmp_path)
    else:
        task = received[0]["preparation"].intent.task
        received[0]["before_turn"]()
    assert task.target["primary_file"] == scope.primary_file
    assert tuple(task.write_policy["allow"]) == scope.write_allow_patterns
