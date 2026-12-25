from __future__ import annotations

from tests.platform_action_helpers import apply_previewed

from types import SimpleNamespace

import pytest

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.tree_modules import TreeModulesAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _Settings(MutableSettingsTestDouble):
    def get_setting(self, _key, default=None, **_kwargs):
        if _key == "ai_agent.enabled":
            return True
        return default


def _make_canvas(tmp_path):
    project_dir = tmp_path / "project"
    project_dir.mkdir(parents=True, exist_ok=True)
    project_json = project_dir / "project.json"
    project_json.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    module_dir = project_dir / "artifacts" / "modules" / "login_form"
    module_dir.mkdir(parents=True, exist_ok=True)
    module_json = module_dir / "module.json"
    module_json.write_text('{"json_role":"tree_module"}', encoding="utf-8")
    class_file = module_dir / "LoginForm.py"
    class_file.write_text("class LoginForm:\n    pass\n", encoding="utf-8")
    return SimpleNamespace(
        current_project_file_path=str(project_json),
        data_manager=object(),
        main_window=object(),
        tree_modules_registry=[
            {
                "module_id": "module_login_form",
                "root_element_id": "root_login",
                "module_slug": "login_form",
                "name": "Login Form",
                "class_name": "LoginForm",
                "freshness": "stale",
                "asset_mode": "refs_only",
                "module_json_ref": "artifacts/modules/login_form/module.json",
                "class_file_ref": "artifacts/modules/login_form/LoginForm.py",
                "diagnostics": [{"kind": "tree_module_stale"}],
            }
        ],
    )


def test_tree_module_explain_freshness_is_read_only(tmp_path):
    canvas = _make_canvas(tmp_path)
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.explain_freshness")

    result = adapter.preview(
        ActionRequest(
            kind="tree_module.explain_freshness",
            input_payload={"module_id": "module_login_form"},
        ),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is False
    assert result.preview_payload["freshness"]["status"] == "stale"
    assert result.preview_payload["freshness"]["refreshable"] is True
    assert result.preview_payload["context_summary"]["module_id"] == "module_login_form"


def test_tree_module_summarize_context_uses_service_prompt(monkeypatch, tmp_path):
    canvas = _make_canvas(tmp_path)

    class _Service:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def agent_context_prompt(self, entry):
            return f"Agent context for {entry['module_id']}"

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.summarize_context")

    result = adapter.preview(
        ActionRequest(
            kind="tree_module.summarize_context",
            input_payload={"module_id": "module_login_form"},
        ),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_prompt"] == "Agent context for module_login_form"
    assert result.preview_payload["freshness"]["status"] == "stale"


def test_runtime_routes_tree_module_readonly_actions(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach("selector_canvas", _make_canvas(tmp_path))
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="tree_module",
        subject_id="module_login_form",
        metadata={"module_id": "module_login_form"},
    )

    freshness = runtime.accept_user_task(
        "объясни freshness tree module",
        source="tree_module",
        context=context,
    )
    summary = runtime.accept_user_task(
        "суммируй контекст tree module",
        source="tree_module",
        context=context,
    )

    assert freshness.proposed_actions[0].kind == "tree_module.explain_freshness"
    assert freshness.diagnostics["code"] == "agent.tree_module.explain_freshness_suggested"
    assert summary.proposed_actions[0].kind == "tree_module.summarize_context"
    assert summary.diagnostics["code"] == "agent.tree_module.summarize_context_suggested"


@pytest.mark.parametrize("kind", ("tree_module.explain_freshness", "tree_module.summarize_context"))
def test_missing_tree_module_returns_a_typed_failure(tmp_path, kind):
    adapter = TreeModulesAgentAdapter(canvas_controller=_make_canvas(tmp_path))
    result = adapter.preview(
        ActionRequest(kind=kind, input_payload={"module_id": "missing-module"}),
        build_default_action_registry().get(kind),
    )
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.tree_module.module_not_found"
    assert result.output_payload["module_id"] == "missing-module"
