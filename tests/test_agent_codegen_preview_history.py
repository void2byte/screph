"""Codegen workspace identity survives its own real project-history writes."""
from dataclasses import replace
import os

import pytest

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.adapters import codegen as adapter_module
from ai_agent.adapters.platform_action_previews import file_scope
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from tests.test_ai_agent_codegen_routes import _FakeCodegenHandoffBackend, _FakeSettingsManager


def _setup(tmp_path, monkeypatch, route):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = workspace / "project.json"
    project.write_text('{"revision":1}', encoding="utf-8")
    guide = workspace / "GUIDE.md"
    guide.write_text("Guide A", encoding="utf-8")
    # An unanswered file policy choice is a modal dialog: the test would never return.
    settings = _FakeSettingsManager({"agent_handoff.ask_project_file_policy": False})
    backend = _FakeCodegenHandoffBackend(request_path=tmp_path / "controlled-handoff.json")
    monkeypatch.setattr(adapter_module, "create_codegen_backend", lambda settings_manager=None: backend)
    runtime = AIAgentRuntime(settings_manager=settings,
        history_store=AgentHistoryStore(history_path=tmp_path / "audit.jsonl",
            mirror_project_history=True, auto_save_turn_docs=False))
    context = AgentContextSnapshot("codegen", competence="codegen", project_path=str(project))
    if route.startswith("send"):
        payload = {"context": {"project_json_path": str(project), "guide_path": str(guide)}}
        if route != "send-inferred":
            payload["context"]["workspace_root" if route == "send-root" else "workspace"] = str(workspace)
        kind = "codegen.send_context"
    else:
        kind = "codegen.open_workspace"
        if route == "open-top":
            payload = {"workspace": str(workspace)}
        elif route == "open-inferred":
            payload = {}
        else:
            key = "workspace_root" if route == "open-root" else "workspace"
            payload = {"context": {key: str(workspace)}}
    request = ActionRequest(kind, payload, context=context, confirmed=True)
    return workspace, project, guide, settings, backend, runtime, request


@pytest.mark.parametrize("route", [
    "open-top", "open-nested", "open-root", "open-inferred",
    "send-nested", "send-root", "send-inferred",
])
def test_real_history_mirror_does_not_invalidate_workspace_preview(tmp_path, monkeypatch, route):
    workspace, project, guide, _, backend, runtime, request = _setup(tmp_path, monkeypatch, route)
    history = workspace / ".screph_ai_assistant" / "history.jsonl"
    assert not history.exists()
    before = workspace.stat()
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token, preview
    assert history.is_file() and request.kind in history.read_text(encoding="utf-8")
    assert workspace.stat().st_ino == before.st_ino
    assert not backend.open_calls and not backend.send_calls
    # Opening the folder does not promise a frozen snapshot of all its files.
    (workspace / "unrelated-source.py").write_text("value = 1\n", encoding="utf-8")
    applied = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.APPLIED, applied
    assert backend.open_calls == [workspace]
    assert backend.send_calls == ([(workspace, project, guide)] if route.startswith("send") else [])
    replay = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert replay.status is ActionStatus.BLOCKED
    assert backend.open_calls == [workspace]


@pytest.mark.parametrize("route", ["open-nested", "open-root", "open-inferred", "send-nested", "send-inferred"])
def test_replacing_workspace_directory_rejects_original_preview(tmp_path, monkeypatch, route):
    workspace, project, guide, _, backend, runtime, request = _setup(tmp_path, monkeypatch, route)
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    project_scope, guide_scope = file_scope(project), file_scope(guide)
    old_inode = workspace.stat().st_ino
    previous = tmp_path / "previous-workspace"
    workspace.rename(previous)
    workspace.mkdir()
    # Keep exact file identity/content/mtime to isolate the directory guard.
    (previous / project.name).rename(project)
    (previous / guide.name).rename(guide)
    assert file_scope(project) == project_scope and file_scope(guide) == guide_scope
    assert workspace.stat().st_ino != old_inode
    applied = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.BLOCKED
    assert applied.error_code == "agent.platform_preview_stale"
    assert not backend.open_calls and not backend.send_calls


@pytest.mark.parametrize("changed", ["project", "guide", "settings"])
def test_explicit_handoff_artifact_or_settings_change_rejects_preview(tmp_path, monkeypatch, changed):
    _, project, guide, settings, backend, runtime, request = _setup(tmp_path, monkeypatch, "send-nested")
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    if changed == "settings":
        settings.set_setting("codex_agent.permission_mode", "confirm")
    else:
        path = project if changed == "project" else guide
        before = path.stat()
        contents = path.read_bytes()
        path.write_bytes(contents.replace(b"1", b"2") if changed == "project" else b"Guide B")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert path.stat().st_size == before.st_size
        assert path.stat().st_mtime_ns == before.st_mtime_ns
    applied = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.BLOCKED
    assert applied.error_code == "agent.platform_preview_stale"
    assert not backend.open_calls and not backend.send_calls
