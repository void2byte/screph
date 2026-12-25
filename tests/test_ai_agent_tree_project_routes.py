from __future__ import annotations

from pathlib import Path

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus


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


class _PreviewOnlyAdapter:
    def __init__(self, competence: str):
        self.competence = competence

    def preview(self, request: ActionRequest, spec):
        payload = dict(request.input_payload or {})
        payload.setdefault("context_summary", {})
        return ActionResult(
            status=ActionStatus.PREVIEW,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Preview for {spec.kind}",
            preview_payload=payload,
        )

    def apply(self, request: ActionRequest, spec):
        payload = dict(request.input_payload or {})
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Applied {spec.kind}",
            output_payload=payload,
        )

    def revert(self, revert_token, *, context=None):
        return ActionResult.not_implemented(
            kind=str(revert_token.get("kind") or "agent.revert"),
            competence=self.competence,
            adapter_key=f"fake_{self.competence}",
        )


def _runtime_with_project_tree_adapters() -> AIAgentRuntime:
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["project_data"] = _PreviewOnlyAdapter("project_data")
    runtime.action_router.adapters["tree_modules"] = _PreviewOnlyAdapter("tree_modules")
    return runtime


def test_runtime_routes_tree_module_refresh_to_proposed_action():
    runtime = _runtime_with_project_tree_adapters()
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="tree_module",
        subject_id="module_login_form",
        project_path="C:/demo/project.json",
        metadata={"module_id": "module_login_form"},
    )

    response = runtime.accept_user_task(
        "обнови tree module",
        source="tree_module",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.tree_module.refresh_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "tree_module.refresh"
    assert response.proposed_actions[0].input_payload == {"module_id": "module_login_form"}


def test_runtime_routes_tree_module_explain_freshness_to_proposed_action():
    runtime = _runtime_with_project_tree_adapters()
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="tree_module",
        subject_id="module_login_form",
        project_path="C:/demo/project.json",
        metadata={"module_id": "module_login_form"},
    )

    response = runtime.accept_user_task(
        "объясни freshness tree module",
        source="tree_module",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.tree_module.explain_freshness_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "tree_module.explain_freshness"
    assert response.proposed_actions[0].input_payload == {"module_id": "module_login_form"}


def test_runtime_routes_tree_module_create_with_context_defaults():
    runtime = _runtime_with_project_tree_adapters()
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="element",
        subject_id="node_17",
        project_path="C:/demo/project.json",
        metadata={
            "root_element_id": "node_17",
            "module_name": "LoginForm",
            "class_name": "LoginFormModule",
            "description": "UI module",
            "asset_mode": "refs_only",
        },
    )

    response = runtime.accept_user_task(
        "создай tree module",
        source="tree_module",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.tree_module.create_suggested"
    action = response.proposed_actions[0]
    assert action.kind == "tree_module.create"
    assert action.input_payload["root_element_id"] == "node_17"
    assert action.input_payload["name"] == "LoginForm"
    assert action.input_payload["class_name"] == "LoginFormModule"
    assert action.input_payload["description"] == "UI module"
    assert action.input_payload["asset_mode"] == "refs_only"


def test_runtime_routes_project_schema_status_to_proposed_action(tmp_path: Path):
    runtime = _runtime_with_project_tree_adapters()
    project_json = tmp_path / "demo_project.json"
    context = AgentContextSnapshot(
        source="project",
        competence="project_data",
        project_path=str(project_json),
    )

    response = runtime.accept_user_task(
        "объясни schema status проекта",
        source="project",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.project_data.explain_schema_status_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "project.explain_schema_status"
    assert response.proposed_actions[0].input_payload == {"project_path": str(project_json)}


def test_runtime_routes_project_artifact_validation_to_proposed_action(tmp_path: Path):
    runtime = _runtime_with_project_tree_adapters()
    project_json = tmp_path / "demo_project.json"
    context = AgentContextSnapshot(
        source="project",
        competence="project_data",
        project_path=str(project_json),
    )

    response = runtime.accept_user_task(
        "объясни artifact validation проекта",
        source="project",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.project_data.explain_artifact_validation_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "project.explain_artifact_validation"
    assert response.proposed_actions[0].input_payload == {"project_path": str(project_json)}


def test_runtime_routes_project_export_for_ai_agent_to_proposed_action(tmp_path: Path):
    runtime = _runtime_with_project_tree_adapters()
    project_json = tmp_path / "demo_project.json"
    export_path = tmp_path / "export_ai.json"
    context = AgentContextSnapshot(
        source="project",
        competence="project_data",
        project_path=str(project_json),
        metadata={"output_path": str(export_path)},
    )

    response = runtime.accept_user_task(
        "экспортируй проект для ai agent",
        source="project",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.project_data.export_for_ai_agent_suggested"
    action = response.proposed_actions[0]
    assert action.kind == "project.export_for_ai_agent"
    assert action.input_payload["project_path"] == str(project_json)
    assert action.input_payload["output_path"] == str(export_path)


def test_runtime_routes_project_export_for_automation_with_profile(tmp_path: Path):
    runtime = _runtime_with_project_tree_adapters()
    project_json = tmp_path / "demo_project.json"
    export_path = tmp_path / "export_automation.json"
    context = AgentContextSnapshot(
        source="project",
        competence="project_data",
        project_path=str(project_json),
        metadata={
            "output_path": str(export_path),
            "automation_profile": {"backend": "arduino", "mode": "replay"},
        },
    )

    response = runtime.accept_user_task(
        "экспортируй проект для automation",
        source="project",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.project_data.export_for_automation_suggested"
    action = response.proposed_actions[0]
    assert action.kind == "project.export_for_automation"
    assert action.input_payload["project_path"] == str(project_json)
    assert action.input_payload["output_path"] == str(export_path)
    assert action.input_payload["automation_profile"] == {
        "backend": "arduino",
        "mode": "replay",
    }


def test_runtime_routes_project_history_mirror_audit_to_proposed_action(tmp_path: Path):
    runtime = _runtime_with_project_tree_adapters()
    project_json = tmp_path / "demo_project.json"
    context = AgentContextSnapshot(
        source="project",
        competence="project_data",
        project_path=str(project_json),
    )

    response = runtime.accept_user_task(
        "проверь history mirror проекта",
        source="project",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.project_data.audit_history_mirror_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "project.audit_history_mirror"
    assert response.proposed_actions[0].input_payload == {"project_path": str(project_json)}
