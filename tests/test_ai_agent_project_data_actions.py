from __future__ import annotations

from tests.platform_action_helpers import apply_previewed

import json

import pytest

from ai_agent.adapters.project_data import (
    PROJECT_EXPORT_FOR_AI_AGENT_ACTION,
    PROJECT_EXPORT_FOR_AUTOMATION_ACTION,
    PROJECT_AUDIT_HISTORY_MIRROR_ACTION,
    PROJECT_VALIDATE_ARTIFACTS_ACTION,
    ProjectDataAgentAdapter,
)
from ai_agent.contracts import (
    ActionRequest,
    ActionRiskLevel,
    ActionSpec,
    ActionStatus,
)
from ai_agent import AIAgentRuntime, AgentContextSnapshot
from screen_selector.selector.persistence.result_export_service import ResultExportService
from types import SimpleNamespace


from tests.settings_test_double import MutableSettingsTestDouble

class _Settings(MutableSettingsTestDouble):
    def get_setting(self, _key, default=None, **_kwargs):
        if _key == "ai_agent.enabled":
            return True
        return default


PROJECT_SCHEMA = "https://screph.local/schemas/screph-project-0.3.0.schema.json"


def _project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "artifacts").mkdir()
    path = root / "project.json"
    path.write_text(
        json.dumps(
            {
                "$schema": PROJECT_SCHEMA,
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": "00000000-0000-4000-8000-000000000202",
                    "name": "Adapter test",
                    "version": "0.1",
                    "annotation_timestamp": "2026-06-20T00:00:00Z",
                },
                "artifact_root": "artifacts",
                "coordinate_contract": {
                    "space": "image",
                    "units": "px",
                    "origin": "top_left",
                },
                "source_images": [],
                "gui_elements": [
                    {
                        "id": "button",
                        "name": "Button",
                        "element_type": "button",
                        "bounding_box": {
                            "x1": 0,
                            "y1": 0,
                            "width": 10,
                            "height": 10,
                        },
                        "geometry": {
                            "schema_version": "screph.geometry.v1",
                            "type": "rect",
                            "space": "image",
                            "units": "px",
                            "origin": "top_left",
                            "bbox": {"x": 0, "y": 0, "w": 10, "h": 10},
                            "closed": True,
                            "geometry_revision": 0,
                            "source": {"revision": "fixture:button@1"},
                        },
                    }
                ],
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
        ),
        encoding="utf-8",
    )
    return path


def _spec(kind):
    return ActionSpec(
        kind=kind,
        competence="project_data",
        adapter_key="project_data",
        title=kind,
        risk_level=ActionRiskLevel.LOW,
        permission_required=True,
    )


def _geometry_payload() -> dict:
    return {
        "bounding_box": {"x1": 0, "y1": 0, "width": 10, "height": 10},
        "geometry": {
            "schema_version": "screph.geometry.v1",
            "type": "rect",
            "space": "image",
            "units": "px",
            "origin": "top_left",
            "bbox": {"x": 0, "y": 0, "w": 10, "h": 10},
            "closed": True,
            "geometry_revision": 0,
            "source": {"revision": "fixture:dynamic@1"},
        },
    }


def _request(kind, project_path, **inputs):
    return ActionRequest(
        kind=kind,
        input_payload={"project_path": str(project_path), **inputs},
    )


def test_validate_artifacts_preview_and_apply_do_not_write(tmp_path):
    project_path = _project(tmp_path)
    adapter = ProjectDataAgentAdapter()
    spec = _spec(PROJECT_VALIDATE_ARTIFACTS_ACTION)
    project_root = project_path.parent
    before = {
        path.relative_to(project_root): path.read_bytes()
        for path in project_root.rglob("*")
        if path.is_file()
    }
    before_dirs = {
        path.relative_to(project_root)
        for path in project_root.rglob("*")
        if path.is_dir()
    }

    preview = adapter.preview(_request(spec.kind, project_path), spec)
    applied = apply_previewed(adapter, _request(spec.kind, project_path), spec)

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["artifact_validation_report"]["status"] == "ok"
    after = {
        path.relative_to(project_root): path.read_bytes()
        for path in project_root.rglob("*")
        if path.is_file() and ".screph-locks" not in path.relative_to(project_root).parts
    }
    assert after == before
    after_dirs = {
        path.relative_to(project_root)
        for path in project_root.rglob("*")
        if path.is_dir() and ".screph-locks" not in path.relative_to(project_root).parts
    }
    assert after_dirs == before_dirs


@pytest.mark.parametrize(
    ("kind", "expected_profile"),
    [
        (PROJECT_EXPORT_FOR_AI_AGENT_ACTION, "unified_agent_context"),
        (PROJECT_EXPORT_FOR_AUTOMATION_ACTION, "automation_runtime_context"),
    ],
)
def test_export_preview_does_not_write(tmp_path, kind, expected_profile):
    project_path = _project(tmp_path)
    output_path = tmp_path / "exports" / "result.json"

    result = ProjectDataAgentAdapter().preview(
        _request(kind, project_path, output_path=str(output_path)),
        _spec(kind),
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    assert result.preview_payload["export_profile"]["name"] == expected_profile
    assert result.preview_payload["export_summary"]["element_count"] == 1
    assert not output_path.exists()


def test_for_ai_agent_export_includes_mode_type_fields_and_package_refs(tmp_path):
    project_path = _project(tmp_path)
    payload = json.loads(project_path.read_text(encoding="utf-8"))
    payload["gui_elements"] = [
        {
            "id": "uav_vehicle",
            "name": "Vehicle",
            "type_namespace": "screph.uav",
            "type_catalog_id": "uav",
            "type_id": "VEHICLE",
            "properties": {
                "cv_mode": "uav",
                "markup_candidate_id": "uav:run_1:detect:det_1",
                "markup_refs_ref": (
                    "project_artifacts/uav/runs/run_1/artifacts/markup_refs.json"
                ),
                "run_id": "run_1",
                "source_artifact_ref": "artifacts/detections.jsonl",
                "review_target": {
                    "target_kind": "markup_candidate_ref",
                    "target_ref": "uav:run_1:detect:det_1",
                    "target_priority": 1,
                    "artifact_ref": "artifacts/detections.jsonl",
                    "run_ref": "runs/run_1/run.json",
                },
            },
        }
    ]
    payload["gui_elements"][0].update(_geometry_payload())
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    export_payload = ResultExportService().build_from_project_file(str(project_path))
    preview = ProjectDataAgentAdapter().preview(
        _request(PROJECT_EXPORT_FOR_AI_AGENT_ACTION, project_path),
        _spec(PROJECT_EXPORT_FOR_AI_AGENT_ACTION),
    )

    element = export_payload["elements"][0]
    assert element["type_namespace"] == "screph.uav"
    assert element["type_catalog_id"] == "uav"
    assert element["type_id"] == "VEHICLE"
    assert export_payload["mode_package_refs"] == [
        {
            "element_id": "uav_vehicle",
            "cv_mode": "uav",
            "type_namespace": "screph.uav",
            "type_catalog_id": "uav",
            "type_id": "VEHICLE",
            "markup_candidate_id": "uav:run_1:detect:det_1",
            "markup_refs_ref": (
                "project_artifacts/uav/runs/run_1/artifacts/markup_refs.json"
            ),
            "run_id": "run_1",
            "source_artifact_ref": "artifacts/detections.jsonl",
            "review_target": {
                "target_kind": "markup_candidate_ref",
                "target_ref": "uav:run_1:detect:det_1",
                "target_priority": 1,
                "artifact_ref": "artifacts/detections.jsonl",
                "run_ref": "runs/run_1/run.json",
            },
        }
    ]
    assert preview.preview_payload["export_summary"]["mode_package_ref_count"] == 1


def test_for_ai_agent_export_normalizes_mode_package_ref_alias(tmp_path):
    project_path = _project(tmp_path)
    payload = json.loads(project_path.read_text(encoding="utf-8"))
    payload["gui_elements"] = [
        {
            "id": "general_object",
            "name": "Object",
            "type_namespace": "screph.general_image",
            "type_catalog_id": "general_image",
            "type_id": "OBJECT",
            "properties": {
                "cv_mode": "general",
                "markup_candidate_id": "general_image:source_1:object:item_1",
                "mode_package_ref": (
                    "project_artifacts/general/sources/source_1/artifacts/markup_refs.json"
                ),
            },
        }
    ]
    payload["gui_elements"][0].update(_geometry_payload())
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    export_payload = ResultExportService().build_from_project_file(str(project_path))
    preview = ProjectDataAgentAdapter().preview(
        _request(PROJECT_EXPORT_FOR_AI_AGENT_ACTION, project_path),
        _spec(PROJECT_EXPORT_FOR_AI_AGENT_ACTION),
    )

    refs = export_payload["mode_package_refs"]
    assert refs == [
        {
            "element_id": "general_object",
            "cv_mode": "general",
            "type_namespace": "screph.general_image",
            "type_catalog_id": "general_image",
            "type_id": "OBJECT",
            "markup_candidate_id": "general_image:source_1:object:item_1",
            "markup_refs_ref": (
                "project_artifacts/general/sources/source_1/artifacts/markup_refs.json"
            ),
            "mode_package_ref": (
                "project_artifacts/general/sources/source_1/artifacts/markup_refs.json"
            ),
        }
    ]
    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["export_summary"]["mode_package_ref_count"] == 1


def test_for_ai_agent_export_rejects_conflicting_mode_package_refs(tmp_path):
    project_path = _project(tmp_path)
    payload = json.loads(project_path.read_text(encoding="utf-8"))
    payload["gui_elements"] = [
        {
            "id": "general_object",
            "name": "Object",
            "properties": {
                "cv_mode": "general",
                "markup_candidate_id": "general_image:source_1:object:item_1",
                "markup_refs_ref": "project_artifacts/general/a/markup_refs.json",
                "mode_package_ref": "project_artifacts/general/b/markup_refs.json",
            },
        }
    ]
    payload["gui_elements"][0].update(_geometry_payload())
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="mode_package_ref does not match"):
        ResultExportService().build_from_project_file(str(project_path))

    preview = ProjectDataAgentAdapter().preview(
        _request(PROJECT_EXPORT_FOR_AI_AGENT_ACTION, project_path),
        _spec(PROJECT_EXPORT_FOR_AI_AGENT_ACTION),
    )

    assert preview.status is ActionStatus.FAILED
    assert preview.error_code == "agent.project_data.export_build_failed"
    assert "mode_package_ref does not match" in preview.message


@pytest.mark.parametrize(
    "kind",
    [PROJECT_EXPORT_FOR_AI_AGENT_ACTION, PROJECT_EXPORT_FOR_AUTOMATION_ACTION],
)
def test_export_apply_requires_explicit_output_path(tmp_path, kind):
    result = apply_previewed(ProjectDataAgentAdapter(),
        _request(kind, _project(tmp_path)),
        _spec(kind),
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.project_data.export_output_path_missing"


def test_export_apply_writes_requested_path_and_automation_profile(tmp_path):
    project_path = _project(tmp_path)
    output_path = tmp_path / "automation.json"

    result = apply_previewed(ProjectDataAgentAdapter(),
        _request(
            PROJECT_EXPORT_FOR_AUTOMATION_ACTION,
            project_path,
            output_path=str(output_path),
            automation_profile={"runner": "desktop"},
        ),
        _spec(PROJECT_EXPORT_FOR_AUTOMATION_ACTION),
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["output_path"] == str(output_path)
    assert payload["json_role"] == "for_ai_agent"
    assert payload["export_profile"]["name"] == "automation_runtime_context"
    assert payload["export_profile"]["automation_profiles"] == {"runner": "desktop"}


def test_automation_export_rejects_non_object_profile(tmp_path):
    result = ProjectDataAgentAdapter().preview(
        _request(
            PROJECT_EXPORT_FOR_AUTOMATION_ACTION,
            _project(tmp_path),
            automation_profile="desktop",
        ),
        _spec(PROJECT_EXPORT_FOR_AUTOMATION_ACTION),
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.project_data.export_build_failed"


def test_export_cannot_overwrite_canonical_project(tmp_path):
    project_path = _project(tmp_path)
    result = apply_previewed(ProjectDataAgentAdapter(),
        _request(
            PROJECT_EXPORT_FOR_AI_AGENT_ACTION,
            project_path,
            output_path=str(project_path),
        ),
        _spec(PROJECT_EXPORT_FOR_AI_AGENT_ACTION),
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.project_data.export_overwrites_project"


def test_runtime_routes_automation_export_with_explicit_output(tmp_path):
    project_path = _project(tmp_path)
    output_path = tmp_path / "automation.json"
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach(
        "selector_canvas",
        SimpleNamespace(current_project_file_path=str(project_path)),
    )
    context = AgentContextSnapshot(
        source="project",
        competence="project_data",
        project_path=str(project_path),
        metadata={"output_path": str(output_path)},
    )

    response = runtime.accept_user_task(
        "экспорт проекта для automation",
        source="project",
        context=context,
    )

    assert response.proposed_actions[0].kind == PROJECT_EXPORT_FOR_AUTOMATION_ACTION
    assert response.proposed_actions[0].input_payload["output_path"] == str(output_path)


def test_project_history_mirror_audit_is_read_only(tmp_path):
    project_path = _project(tmp_path)
    adapter = ProjectDataAgentAdapter()
    spec = _spec(PROJECT_AUDIT_HISTORY_MIRROR_ACTION)

    result = adapter.preview(_request(spec.kind, project_path), spec)

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is False
    assert result.preview_payload["mirror_audit"]["status"] == "error"
    assert not (project_path.parent / ".screph_ai_assistant").exists()


def test_runtime_routes_project_history_mirror_audit(tmp_path):
    project_path = _project(tmp_path)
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

    response = runtime.accept_user_task(
        "проверь копию history проекта",
        source="project",
        context=context,
    )

    assert response.proposed_actions[0].kind == PROJECT_AUDIT_HISTORY_MIRROR_ACTION
