from __future__ import annotations

import json
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.project_data import ProjectDataAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus


PROJECT_SCHEMA = "https://screph.local/schemas/screph-project-0.3.0.schema.json"


from tests.settings_test_double import MutableSettingsTestDouble

class _Settings(MutableSettingsTestDouble):
    def get_setting(self, _key, default=None, **_kwargs):
        if _key in {"ai_agent.enabled", "ai_agent.workspace.enabled"}:
            return True
        return default


def _write_project(tmp_path, *, payload_updates=None):
    project_dir = tmp_path / "project"
    project_dir.mkdir(parents=True, exist_ok=True)
    artifact_root = project_dir / "project_artifacts"
    artifact_root.mkdir()
    payload = {
        "$schema": PROJECT_SCHEMA,
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": "00000000-0000-4000-8000-000000000201",
            "name": "Assistant Project",
            "version": "0.1",
            "annotation_timestamp": "2026-06-20T00:00:00Z",
        },
        "artifact_root": "project_artifacts",
        "coordinate_contract": {
            "space": "image",
            "units": "px",
            "origin": "top_left",
        },
        "source_images": [],
        "gui_elements": [],
        "image_features": [],
        "feature_matches": [],
        "edges": [],
        "regions": {},
        "canvas_object_state": {
            "hidden_ids": {
                "element": [],
                "feature": [],
                "edge": [],
            },
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": layer_id, "visible": True, "opacity": 1.0}
                for layer_id in (
                    "base", "cv", "annotations", "features", "agent", "measurements"
                )
            ]
        },
        "metadata": {},
    }
    if payload_updates:
        payload.update(payload_updates)
    project_path = project_dir / "project.json"
    project_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return project_path


def test_project_schema_status_reads_canonical_project(tmp_path):
    project_path = _write_project(tmp_path)
    adapter = ProjectDataAgentAdapter()
    spec = build_default_action_registry().get("project.explain_schema_status")

    result = adapter.preview(
        ActionRequest(
            kind="project.explain_schema_status",
            input_payload={"project_path": str(project_path)},
        ),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["schema_status"]["ok"] is True
    assert result.preview_payload["schema_status"]["json_role"] == "canonical_project"
    assert result.preview_payload["project_summary"]["artifact_root"] == "project_artifacts"


def test_project_schema_status_reports_tree_module_json_role(tmp_path):
    project_path = _write_project(
        tmp_path,
        payload_updates={
            "$schema": "https://screph.local/schemas/screph-tree-module-0.1.0.schema.json",
            "json_role": "tree_module",
        },
    )
    adapter = ProjectDataAgentAdapter()
    spec = build_default_action_registry().get("project.explain_schema_status")

    result = adapter.preview(
        ActionRequest(
            kind="project.explain_schema_status",
            input_payload={"project_path": str(project_path)},
        ),
        spec,
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "tree_module_json_role_not_project"
    assert result.output_payload["schema_status"]["ok"] is False


def test_project_artifact_validation_reports_missing_artifact(tmp_path):
    project_path = _write_project(
        tmp_path,
        payload_updates={
            "source_images": [
                {
                    "id": "src",
                    "role": "primary",
                    "ref": "missing.png",
                    "artifact_ref": "missing.png",
                    "path": "project_artifacts/missing.png",
                    "mime": "image/png",
                    "sha256": "",
                    "size_px": {"w": 10, "h": 10},
                }
            ]
        },
    )
    adapter = ProjectDataAgentAdapter()
    spec = build_default_action_registry().get("project.explain_artifact_validation")

    result = adapter.preview(
        ActionRequest(
            kind="project.explain_artifact_validation",
            input_payload={"project_path": str(project_path)},
        ),
        spec,
    )

    report = result.preview_payload["artifact_validation_report"]
    assert result.status is ActionStatus.PREVIEW
    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] >= 1


def test_runtime_routes_project_data_readonly_actions(tmp_path):
    project_path = _write_project(tmp_path)
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach(
        "selector_canvas",
        SimpleNamespace(current_project_file_path=str(project_path)),
    )
    context = AgentContextSnapshot(
        source="project",
        competence="project_data",
        project_path=str(project_path),
    )

    schema = runtime.accept_user_task(
        "объясни schema status проекта",
        source="project",
        context=context,
    )
    artifacts = runtime.accept_user_task(
        "проверь artifact validation проекта",
        source="project",
        context=context,
    )

    assert schema.proposed_actions[0].kind == "project.explain_schema_status"
    assert schema.diagnostics["code"] == "agent.project_data.explain_schema_status_suggested"
    assert artifacts.proposed_actions[0].kind == "project.explain_artifact_validation"
    assert artifacts.diagnostics["code"] == "agent.project_data.explain_artifact_validation_suggested"
