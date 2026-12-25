from __future__ import annotations

from tests.platform_action_helpers import apply_previewed

from pathlib import Path
from types import SimpleNamespace

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters import codegen as codegen_adapter_module
from ai_agent.adapters.codegen import CodegenAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.runtime import AIAgentRuntime


from tests.settings_test_double import MutableSettingsTestDouble

class _Settings(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)


class _Instance:
    pid = 123
    started_at = "2026-06-20T00:00:00+00:00"
    executable = r"C:\Screph\ScrephCode.exe"
    cwd = r"C:\Projects\demo"
    session_id = "session-1"


class _Backend:
    mode = "codegen"
    display_name = "Screph Code"

    def __init__(self):
        self.open_calls = []

    def is_enabled(self):
        return True

    def open(self, workspace):
        self.open_calls.append(Path(workspace))
        return True


def test_codegen_list_sessions_uses_public_capability(monkeypatch):
    monkeypatch.setattr(
        codegen_adapter_module,
        "list_codegen_instances",
        lambda *, clean_stale=True: [_Instance()],
    )
    adapter = CodegenAgentAdapter(settings_manager=_Settings())
    spec = build_default_action_registry().get("codegen.list_sessions")

    result = adapter.preview(ActionRequest(kind=spec.kind), spec)

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["session_count"] == 1
    assert result.preview_payload["sessions"][0]["session_id"] == "session-1"


def test_codegen_open_workspace_apply_calls_backend(monkeypatch, tmp_path):
    backend = _Backend()
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda **_kwargs: backend,
    )
    adapter = CodegenAgentAdapter(settings_manager=_Settings())
    spec = build_default_action_registry().get("codegen.open_workspace")
    workspace = tmp_path / "workspace"

    result = apply_previewed(adapter,
        ActionRequest(
            kind=spec.kind,
            input_payload={"workspace": str(workspace)},
            confirmed=True,
        ),
        spec,
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["opened"] is True
    assert backend.open_calls == [workspace]


def test_runtime_routes_codegen_open_workspace_to_proposed_action(monkeypatch, tmp_path):
    backend = _Backend()
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda **_kwargs: backend,
    )
    runtime = AIAgentRuntime(settings_manager=_Settings())
    context = SimpleNamespace(
        competence="codegen",
        source="codegen",
        project_path=str(tmp_path / "project.json"),
        metadata={},
    )

    response = runtime.accept_user_task(
        "открой Screph Code",
        source="codegen",
        context=context,
    )

    action = response.proposed_actions[0]
    assert action.kind == "codegen.open_workspace"
    assert action.can_apply_directly is True
    assert action.input_payload["workspace"] == str(tmp_path / "project.json")
    assert backend.open_calls == []


def test_runtime_review_codegen_result_requires_payload_when_policy_enabled():
    runtime = AIAgentRuntime(
        settings_manager=_Settings(
            {"ai_agent.policy.codegen_review_enabled": True}
        )
    )

    result = apply_previewed(runtime,
        ActionRequest(
            kind="codegen.review_result",
            input_payload={"result_id": ""},
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.invalid_tool_arguments"
