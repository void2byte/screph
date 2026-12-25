from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus
from ai_agent.adapters import codegen as codegen_adapter_module
from ai_agent.history import AgentHistoryStore


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {
            "ai_agent.enabled": True,
            **dict(values or {}),
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeCodegenHandoffBackend:
    mode = "codegen"
    display_name = "Screph Code"

    def __init__(self, *, enabled=True, open_result=True, request_path=None):
        self.enabled = enabled
        self.open_result = open_result
        self.request_path = request_path
        self.open_calls = []
        self.send_calls = []

    def is_enabled(self):
        return self.enabled

    def open(self, workspace=None):
        self.open_calls.append(workspace)
        return self.open_result

    def send_context(self, workspace, project_json_path, guide_path, *, project_file_policy=None):
        assert project_file_policy == {"copy_categories": []}
        self.send_calls.append((workspace, project_json_path, guide_path))
        return self.request_path


def _codegen_context(project_json: Path, *, workspace: Path | None = None, guide_path: Path | None = None):
    metadata = {}
    if workspace is not None:
        metadata["workspace"] = str(workspace)
    if guide_path is not None:
        metadata["guide_path"] = str(guide_path)
    return AgentContextSnapshot(
        source="codegen",
        competence="codegen",
        subject_type="selection_area",
        subject_id="node_1",
        project_path=str(project_json),
        metadata=metadata,
    )


def test_runtime_routes_codegen_list_sessions_without_llm(monkeypatch):
    monkeypatch.setattr(
        codegen_adapter_module,
        "list_codegen_instances",
        lambda clean_stale=True: [
            SimpleNamespace(
                pid=101,
                started_at="2026-06-20T10:00:00Z",
                executable="codex.exe",
                cwd="C:/demo/workspace",
                session_id="codegen_1",
            )
        ],
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = AgentContextSnapshot(source="codegen", competence="codegen")

    response = runtime.accept_user_task(
        "покажи активные sessions screph code",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.list_sessions"
    assert response.diagnostics["status"] == "preview"
    assert response.diagnostics["action_kind"] == "codegen.list_sessions"
    assert "1" in response.answer


def test_runtime_routes_codegen_open_workspace_to_proposed_action(tmp_path: Path):
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = _codegen_context(project_json, workspace=project_dir)

    response = runtime.accept_user_task(
        "открой screph code",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.open_workspace_suggested"
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.kind == "codegen.open_workspace"
    assert action.input_payload["workspace"] == str(project_dir)
    assert action.input_payload["project_path"] == str(project_json)


def test_runtime_routes_codegen_send_context_to_proposed_action(monkeypatch, tmp_path: Path):
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    project_json.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    guide_path = project_dir / "GUIDE.md"
    guide_path.write_text("# Guide", encoding="utf-8")
    backend = _FakeCodegenHandoffBackend()
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = _codegen_context(project_json, workspace=project_dir, guide_path=guide_path)

    response = runtime.accept_user_task(
        "передай в Screph Code",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.send_context_suggested"
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.kind == "codegen.send_context"
    assert action.input_payload["context"]["project_json_path"] == str(project_json)
    assert action.input_payload["context"]["workspace"] == str(project_dir)
    assert action.input_payload["context"]["guide_path"] == str(guide_path)


def test_runtime_routes_codegen_explain_handoff_without_llm(monkeypatch, tmp_path: Path):
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    project_json.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    guide_path = project_dir / "GUIDE.md"
    guide_path.write_text("# Guide", encoding="utf-8")
    backend = _FakeCodegenHandoffBackend()
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = _codegen_context(project_json, workspace=project_dir, guide_path=guide_path)

    response = runtime.accept_user_task(
        "объясни handoff в Screph Code",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.explain_handoff"
    assert response.diagnostics["status"] == "preview"
    assert "Screph Code" in response.answer


def test_runtime_routes_codegen_prepare_context_to_proposed_action(monkeypatch, tmp_path: Path):
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    project_json.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    guide_path = project_dir / "GUIDE.md"
    guide_path.write_text("# Guide", encoding="utf-8")
    backend = _FakeCodegenHandoffBackend()
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = _codegen_context(project_json, workspace=project_dir, guide_path=guide_path)

    response = runtime.accept_user_task(
        "подготовь контекст для Screph Code",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.prepare_context_suggested"
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.kind == "codegen.prepare_context"
    assert action.input_payload["context"]["project_json_path"] == str(project_json)
    assert action.input_payload["context"]["workspace"] == str(project_dir)
    assert action.input_payload["context"]["guide_path"] == str(guide_path)


def test_runtime_routes_codegen_review_result_from_codegen_metadata():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.codegen_review_enabled": True}
        )
    )
    context = AgentContextSnapshot(
        source="codegen",
        competence="codegen",
        metadata={
            "codegen_result": {
                "status": "completed",
                "text": "Вот правка:\n```python\nprint('ok')\n```",
                "runtime_backend": "openhands",
                "request_path": "C:/tmp/request.json",
                "context_summary": {"artifact_ref_count": 1},
                "llm_metrics": {"usage": {"total_tokens": 42}},
            }
        },
    )

    response = runtime.accept_user_task(
        "сделай review результата screph code",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.review_result_suggested"
    assert response.diagnostics["status"] == "preview"
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.kind == "codegen.review_result"
    assert action.input_payload["result"]["runtime_backend"] == "openhands"


def test_runtime_preview_and_apply_codegen_list_sessions(monkeypatch):
    monkeypatch.setattr(
        codegen_adapter_module,
        "list_codegen_instances",
        lambda clean_stale=True: [
            SimpleNamespace(
                pid=101,
                started_at="2026-06-20T10:00:00Z",
                executable="codex.exe",
                cwd="C:/demo/workspace",
                session_id="codegen_1",
            ),
            SimpleNamespace(
                pid=202,
                started_at="2026-06-20T11:00:00Z",
                executable="codex.exe",
                cwd="C:/demo/second",
                session_id="codegen_2",
            ),
        ],
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    preview = runtime.preview_action(ActionRequest(kind="codegen.list_sessions"))
    applied = runtime.apply_action(ActionRequest(kind="codegen.list_sessions"))

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["session_count"] == 2
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["session_count"] == 2


def test_runtime_preview_and_apply_codegen_open_workspace(monkeypatch, tmp_path: Path):
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    backend = _FakeCodegenHandoffBackend()
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    # This routing fixture isolates audit output from the observed workspace.
    # Project-history publication has its own integration contract.
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(history_path=tmp_path / "audit.jsonl",
            mirror_project_history=False, auto_save_turn_docs=False))
    context = _codegen_context(project_json, workspace=project_dir)

    preview = runtime.preview_action(
        ActionRequest(
            kind="codegen.open_workspace",
            input_payload={"workspace": str(project_dir)},
            context=context,
        )
    )
    assert preview.status is ActionStatus.PREVIEW, preview
    assert not backend.open_calls
    applied = runtime.apply_action(
        ActionRequest(
            kind="codegen.open_workspace",
            input_payload={"workspace": str(project_dir)},
            context=context,
            preview_token=preview.preview_token,
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["workspace"] == str(project_dir)
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["opened"] is True
    assert backend.open_calls == [project_dir]
