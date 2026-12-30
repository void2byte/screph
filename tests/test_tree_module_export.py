import json
import time
from pathlib import Path

from jsonschema import Draft202012Validator

import pytest

from ide_interaction.codex_vscode.tree_module_request import (
    TREE_MODULE_CODEX_KIND,
    build_tree_module_codex_request,
)
from screen_selector.selector.application.tree_module_service import TreeModuleService
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.persistence.project_package_reader import (
    ProjectPackageReader,
)
from screen_selector.selector.persistence.serializers import (
    PROJECT_JSON_ROLE_CANONICAL,
    PROJECT_SCHEMA_URI,
    PROJECT_SCHEMA_VERSION,
    edge_to_dict,
    screen_element_to_dict,
)
from screen_selector.selector.persistence.tree_module_builder import TreeModuleBuilder
from screen_selector.selector.persistence.tree_module_models import (
    TreeModuleBuildError,
    TreeModuleDefinition,
)
from screen_selector.selector.persistence.tree_module_registry import (
    validate_tree_module_registry,
)
from screen_selector.selector.persistence.tree_module_writer import TreeModuleWriter


def _element(element_id, *, name="", parent_id=None, children_ids=None):
    return ScreenElement(
        id=str(element_id),
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        name=name or f"Element {element_id}",
        parent_id=parent_id,
        children_ids=list(children_ids or []),
    )


def _payload():
    root = _element("root", name="Root", children_ids=["child"])
    child = _element("child", name="Child", parent_id="root")
    sibling = _element("sibling", name="Sibling")
    outside = _element("outside", name="Outside")
    return {
        "$schema": PROJECT_SCHEMA_URI,
        "json_role": PROJECT_JSON_ROLE_CANONICAL,
        "schema_version": PROJECT_SCHEMA_VERSION,
        "project_info": {
            "name": "Test",
            "version": "2.0.0",
            "annotation_timestamp": "2026-06-01T00:00:00",
        },
        "artifact_root": "project_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "gui_elements": [
            screen_element_to_dict(root),
            screen_element_to_dict(child),
            screen_element_to_dict(sibling),
            screen_element_to_dict(outside),
        ],
        "edges": [
            edge_to_dict(
                Edge(
                    id="edge_root_child",
                    source=EdgeEndpoint.element("root"),
                    target=EdgeEndpoint.element("child"),
                    edge_type=EdgeType.HIERARCHY,
                )
            ),
            edge_to_dict(
                Edge(
                    id="edge_child_outside",
                    source=EdgeEndpoint.element("child"),
                    target=EdgeEndpoint.element("outside"),
                    edge_type=EdgeType.ASSOCIATION,
                )
            ),
            edge_to_dict(
                Edge(
                    id="edge_sibling_outside",
                    source=EdgeEndpoint.element("sibling"),
                    target=EdgeEndpoint.element("outside"),
                    edge_type=EdgeType.ASSOCIATION,
                )
            ),
        ],
        "image_features": [],
        "feature_matches": [],
    }


def _definition():
    return TreeModuleDefinition(
        module_id="module_root",
        module_slug="root-module",
        name="Root module",
        class_name="RootModule",
        root_element_id="root",
    )


def test_tree_module_builder_exports_only_subtree_and_boundary_relations(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    payload["feature_operation_history"] = [
        {
            "operation": "delete_feature_match",
            "subject_kind": "feature_match",
            "subject_id": "removed_match",
            "ok": False,
            "status": "blocked",
            "removed_relation_ids": [],
            "removed_match_ids": [],
            "error": "object_locked",
            "recorded_at": "2026-07-02T12:00:00+00:00",
        }
    ]
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    element_ids = {item["id"] for item in result.payload["elements"]}
    assert element_ids == {"root", "child"}
    assert [item["id"] for item in result.payload["relations"]] == [
        "edge_root_child"
    ]
    assert [
        item["relation_id"] for item in result.payload["boundary_relations"]
    ] == ["edge_child_outside"]
    assert result.payload["boundary_relations"][0]["outside_endpoint_ref"][
        "path_hint"
    ] == ["Outside"]
    assert result.payload["project_documents"]["class_file_ref"].endswith(
        "project_artifacts/modules/root-module/RootModule.py"
    )
    assert result.payload["module"]["tree_hash"]
    assert result.payload["feature_operation_history"][0]["subject_id"] == (
        "removed_match"
    )
    schema = json.loads(
        Path("schemas/screph-tree-module-0.1.0.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(result.payload)


def test_tree_module_builder_includes_feature_relations(tmp_path):
    payload = _payload()
    payload["image_features"] = [
        {
            "id": "feat_inside",
            "kind": "pixel",
            "owner_element_id": "child",
            "authoring_selector_mode": "gui_automation",
        },
        {"id": "feat_outside", "kind": "region", "owner_element_id": "outside"},
    ]
    payload["edges"].extend(
        [
            edge_to_dict(
                Edge(
                    id="edge_element_feature",
                    source=EdgeEndpoint.element("child"),
                    target=EdgeEndpoint.feature("feat_inside"),
                    edge_type=EdgeType.ASSOCIATION,
                )
            ),
            edge_to_dict(
                Edge(
                    id="edge_feature_boundary",
                    source=EdgeEndpoint.feature("feat_inside"),
                    target=EdgeEndpoint.feature("feat_outside"),
                    edge_type=EdgeType.ASSOCIATION,
                )
            ),
        ]
    )
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    relation_ids = {item["id"] for item in result.payload["relations"]}
    assert "edge_element_feature" in relation_ids
    boundary = next(
        item
        for item in result.payload["boundary_relations"]
        if item["relation_id"] == "edge_feature_boundary"
    )
    assert boundary["inside_endpoint"] == {
        "kind": "feature",
        "id": "feat_inside",
    }
    assert boundary["outside_endpoint"] == {
        "kind": "feature",
        "id": "feat_outside",
    }
    issue_codes = {item["code"] for item in result.payload["feature_issues"]}
    assert "feature_pixel_point_missing" in issue_codes
    assert "feature_relation_endpoint_missing" not in issue_codes
    assert result.payload["module_context"]["feature_count"] == 1
    assert result.payload["image_features"][0]["authoring_selector_mode"] == (
        "gui_automation"
    )
    assert "feature_mode_catalog_refs" not in result.payload["module_context"]
    assert (
        result.payload["module_context"]["feature_issue_summary"]["feature_count"]
        == 1
    )


def test_tree_module_builder_indexes_mode_package_refs_from_markup_elements(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    child = next(item for item in payload["gui_elements"] if item["id"] == "child")
    child["type_namespace"] = "screph.uav"
    child["type_catalog_id"] = "uav"
    child["type_id"] = "VEHICLE"
    child["properties"] = {
        "cv_mode": "uav",
        "markup_candidate_id": "uav:run_1:detect:det_1",
        "markup_refs_ref": "project_artifacts/uav/runs/run_1/artifacts/markup_refs.json",
        "run_id": "run_1",
        "action_id": "detect",
        "source_artifact_key": "detections",
        "source_artifact_ref": "artifacts/detections.jsonl",
        "review": {
            "decision_id": "review_1",
            "decision": "accepted",
            "artifact_ref": "review/decisions.jsonl#review_1",
            "review_target": {
                "target_kind": "markup_candidate_ref",
                "target_ref": "uav:run_1:detect:det_1",
                "target_priority": 1,
                "artifact_ref": "artifacts/detections.jsonl",
                "run_ref": "runs/run_1/run.json",
            },
        },
    }
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    refs = result.payload["module_context"]["mode_package_refs"]
    assert refs == [
        {
            "element_id": "child",
            "cv_mode": "uav",
            "type_namespace": "screph.uav",
            "type_catalog_id": "uav",
            "type_id": "VEHICLE",
            "markup_candidate_id": "uav:run_1:detect:det_1",
            "markup_refs_ref": (
                "project_artifacts/uav/runs/run_1/artifacts/markup_refs.json"
            ),
            "run_id": "run_1",
            "action_id": "detect",
            "source_artifact_key": "detections",
            "source_artifact_ref": "artifacts/detections.jsonl",
            "review_ref": {
                "decision_id": "review_1",
                "decision": "accepted",
                "artifact_ref": "review/decisions.jsonl#review_1",
            },
            "review_target": {
                "target_kind": "markup_candidate_ref",
                "target_ref": "uav:run_1:detect:det_1",
                "target_priority": 1,
                "artifact_ref": "artifacts/detections.jsonl",
                "run_ref": "runs/run_1/run.json",
            },
        }
    ]
    writer = TreeModuleWriter(
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )
    writer.validate_payload(result.payload)


def test_tree_module_builder_indexes_mode_package_refs_from_multiple_modes(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    root = next(item for item in payload["gui_elements"] if item["id"] == "root")
    child = next(item for item in payload["gui_elements"] if item["id"] == "child")
    root.update(
        {
            "type_namespace": "screph.industrial",
            "type_catalog_id": "industrial",
            "type_id": "PART",
            "properties": {
                "cv_mode": "industrial",
                "markup_candidate_id": "industrial:run_2:component:part_1",
                "markup_refs_ref": (
                    "project_artifacts/industrial/runs/run_2/artifacts/markup_refs.json"
                ),
                "run_id": "run_2",
                "source_artifact_ref": "artifacts/report.json",
                "review_target": {
                    "target_kind": "markup_candidate_ref",
                    "target_ref": "industrial:run_2:component:part_1",
                    "target_priority": 1,
                    "artifact_ref": "artifacts/report.json",
                    "run_ref": "runs/run_2/run.json",
                },
            },
        }
    )
    child.update(
        {
            "type_namespace": "screph.ground_robotics",
            "type_catalog_id": "ground_robotics",
            "type_id": "OBSTACLE",
            "properties": {
                "cv_mode": "ground_robotics",
                "markup_candidate_id": "ground_robotics:source_1:obstacle:obs_1",
                "markup_refs_ref": (
                    "project_artifacts/ground_robotics/sources/source_1/artifacts/markup_refs.json"
                ),
                "source_artifact_ref": "artifacts/obstacles.jsonl",
                "review_target": {
                    "target_kind": "markup_candidate_ref",
                    "target_ref": "ground_robotics:source_1:obstacle:obs_1",
                    "target_priority": 1,
                    "artifact_ref": "artifacts/obstacles.jsonl",
                    "source_ref": "source_1",
                },
            },
        }
    )
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    refs = result.payload["module_context"]["mode_package_refs"]
    assert len(refs) == 2
    assert refs[0]["type_catalog_id"] == "industrial"
    assert refs[0]["review_target"]["target_ref"] == (
        "industrial:run_2:component:part_1"
    )
    assert refs[1]["type_catalog_id"] == "ground_robotics"
    assert refs[1]["review_target"]["source_ref"] == "source_1"


def test_tree_module_builder_rejects_malformed_mode_review_target(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    child = next(item for item in payload["gui_elements"] if item["id"] == "child")
    child["properties"] = {
        "cv_mode": "uav",
        "markup_candidate_id": "uav:run_1:detect:det_1",
        "review_target": {
            "target_kind": "markup_candidate_ref",
            "target_priority": 1,
        },
    }
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="target_ref is required"):
        TreeModuleBuilder().build_from_project_payload(
            payload=payload,
            definition=_definition(),
            project_json_path=str(project_path),
            artifact_root_ref="project_artifacts",
        )


def test_tree_module_builder_normalizes_mode_package_ref_alias(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    child = next(item for item in payload["gui_elements"] if item["id"] == "child")
    child["type_namespace"] = "screph.general_image"
    child["type_catalog_id"] = "general_image"
    child["type_id"] = "OBJECT"
    child["properties"] = {
        "cv_mode": "general",
        "markup_candidate_id": "general_image:source_1:object:item_1",
        "mode_package_ref": (
            "project_artifacts/general/sources/source_1/artifacts/markup_refs.json"
        ),
    }
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    refs = result.payload["module_context"]["mode_package_refs"]
    assert refs[0]["markup_refs_ref"] == (
        "project_artifacts/general/sources/source_1/artifacts/markup_refs.json"
    )
    assert refs[0]["mode_package_ref"] == (
        "project_artifacts/general/sources/source_1/artifacts/markup_refs.json"
    )


def test_tree_module_builder_rejects_conflicting_mode_package_refs(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    child = next(item for item in payload["gui_elements"] if item["id"] == "child")
    child["properties"] = {
        "cv_mode": "general",
        "markup_candidate_id": "general_image:source_1:object:item_1",
        "markup_refs_ref": "project_artifacts/general/a/markup_refs.json",
        "mode_package_ref": "project_artifacts/general/b/markup_refs.json",
    }
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="mode_package_ref does not match"):
        TreeModuleBuilder().build_from_project_payload(
            payload=payload,
            definition=_definition(),
            project_json_path=str(project_path),
            artifact_root_ref="project_artifacts",
        )


def test_tree_module_builder_rejects_missing_hierarchy_child(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    payload["gui_elements"][0]["children_ids"] = ["missing_child"]
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    try:
        TreeModuleBuilder().build_from_project_payload(
            payload=payload,
            definition=_definition(),
            project_json_path=str(project_path),
            artifact_root_ref="project_artifacts",
        )
    except TreeModuleBuildError as exc:
        assert exc.details == {"element_id": "missing_child"}
    else:
        raise AssertionError("TreeModuleBuildError was not raised")


def test_tree_module_writer_writes_schema_valid_module_and_readme(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    build_result = TreeModuleBuilder().build_from_project_payload(
        payload=_payload(),
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    result = TreeModuleWriter(
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    ).write(module_slug="root-module", payload=build_result.payload)

    assert result.ok, result.error
    module_path = Path(result.module_json_path)
    assert module_path.exists()
    assert (module_path.parent / "README.md").exists()
    class_path = module_path.parent / "RootModule.py"
    assert class_path.exists()
    assert "class RootModule" in class_path.read_text(encoding="utf-8")
    saved = json.loads(module_path.read_text(encoding="utf-8"))
    assert saved["json_role"] == "tree_module"
    assert result.registry_entry["module_json_ref"].endswith(
        "project_artifacts/modules/root-module/module.json"
    )
    assert result.registry_entry["class_file_ref"].endswith(
        "project_artifacts/modules/root-module/RootModule.py"
    )


def test_tree_module_writer_rejects_invalid_python_class_name(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    definition = TreeModuleDefinition(
        module_id="module_root",
        module_slug="root-module",
        name="Root module",
        class_name="None",
        root_element_id="root",
    )
    build_result = TreeModuleBuilder().build_from_project_payload(
        payload=_payload(),
        definition=definition,
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    result = TreeModuleWriter(
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    ).write(module_slug="root-module", payload=build_result.payload)

    assert not result.ok
    assert result.details == {"class_name": "None"}


def test_tree_module_writer_materializes_self_contained_assets(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    asset_path = tmp_path / "project_artifacts" / "views" / "root.png"
    asset_path.parent.mkdir(parents=True)
    asset_path.write_bytes(b"asset-bytes")
    payload = _payload()
    payload["gui_elements"][0]["image_series"] = [
        {
            "annotation": "0",
            "assets": [
                {
                    "kind": "image",
                    "artifact_ref": "project_artifacts/views/root.png",
                }
            ],
        }
    ]
    definition = TreeModuleDefinition(
        module_id="module_root",
        module_slug="root-module",
        name="Root module",
        class_name="RootModule",
        root_element_id="root",
        asset_mode="self_contained",
    )
    build_result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=definition,
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    result = TreeModuleWriter(
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    ).write(module_slug="root-module", payload=build_result.payload)

    saved = json.loads(Path(result.module_json_path).read_text(encoding="utf-8"))
    saved_asset = saved["assets"][0]
    copied_path = tmp_path / saved_asset["module_asset_ref"]
    assert result.ok, result.error
    assert saved["slice_policy"]["asset_mode"] == "self_contained"
    assert saved_asset["self_contained"] is True
    assert copied_path.exists()
    assert copied_path.read_bytes() == b"asset-bytes"
    assert result.registry_entry["asset_mode"] == "self_contained"


def test_tree_module_writer_rejects_self_contained_asset_escape(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    outside_asset = tmp_path.parent / "outside-tree-module-asset.txt"
    outside_asset.write_text("outside", encoding="utf-8")
    payload = _payload()
    payload["gui_elements"][0]["image_series"] = [
        {
            "annotation": "0",
            "assets": [{"artifact_ref": str(outside_asset)}],
        }
    ]
    definition = TreeModuleDefinition(
        module_id="module_root",
        module_slug="root-module",
        name="Root module",
        class_name="RootModule",
        root_element_id="root",
        asset_mode="self_contained",
    )
    build_result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=definition,
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )

    result = TreeModuleWriter(
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    ).write(module_slug="root-module", payload=build_result.payload)

    assert not result.ok
    assert result.details == {"asset_ref": str(outside_asset)}


def test_project_package_reader_rejects_tree_module_json(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    build_result = TreeModuleBuilder().build_from_project_payload(
        payload=_payload(),
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )
    write_result = TreeModuleWriter(
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    ).write(module_slug="root-module", payload=build_result.payload)

    read_result = ProjectPackageReader().read(write_result.module_json_path)

    assert not read_result.ok
    assert read_result.error == "tree_module_json_role_not_project"


def test_tree_module_registry_validator_marks_fresh_and_stale(tmp_path):
    project_path = tmp_path / "project.json"
    payload = _payload()
    project_path.write_text(json.dumps(payload), encoding="utf-8")
    build_result = TreeModuleBuilder().build_from_project_payload(
        payload=payload,
        definition=_definition(),
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    )
    write_result = TreeModuleWriter(
        project_json_path=str(project_path),
        artifact_root_ref="project_artifacts",
    ).write(module_slug="root-module", payload=build_result.payload)

    validated, diagnostics = validate_tree_module_registry(
        project_dir=str(tmp_path),
        project_payload={**payload, "_project_json_path": str(project_path)},
        entries=[write_result.registry_entry],
    )

    assert diagnostics == []
    assert validated[0]["freshness"] == "fresh"

    stale_payload = _payload()
    stale_payload["gui_elements"][0]["name"] = "Renamed root"
    validated, diagnostics = validate_tree_module_registry(
        project_dir=str(tmp_path),
        project_payload={**stale_payload, "_project_json_path": str(project_path)},
        entries=[write_result.registry_entry],
    )

    assert validated[0]["freshness"] == "stale"
    assert diagnostics[0]["kind"] == "tree_module_stale"


def test_tree_module_registry_validator_marks_missing_file(tmp_path):
    entry = {
        "module_id": "module_root",
        "module_slug": "root-module",
        "root_element_id": "root",
        "module_json_ref": "project_artifacts/modules/root-module/module.json",
        "source_tree_hash": "abc",
    }

    validated, diagnostics = validate_tree_module_registry(
        project_dir=str(tmp_path),
        project_payload=_payload(),
        entries=[entry],
    )

    assert validated[0]["freshness"] == "missing_file"
    assert diagnostics[0]["kind"] == "tree_module_missing_file"


@pytest.mark.parametrize("content", [b"{", b"\xff\xfe{\x00}\x00"])
def test_tree_module_registry_validator_marks_undecodable_json(tmp_path, content):
    module_ref = "project_artifacts/modules/root-module/module.json"
    module_path = tmp_path / module_ref
    module_path.parent.mkdir(parents=True)
    module_path.write_bytes(content)

    validated, diagnostics = validate_tree_module_registry(
        project_dir=str(tmp_path),
        project_payload=_payload(),
        entries=[
            {
                "module_id": "module_root",
                "module_slug": "root-module",
                "root_element_id": "root",
                "module_json_ref": module_ref,
            }
        ],
    )

    assert validated[0]["freshness"] == "invalid_json"
    assert diagnostics[0]["kind"] == "tree_module_invalid_json"


def test_tree_module_registry_validator_marks_duplicate_bindings(tmp_path):
    first = {
        "module_id": "module_root",
        "module_slug": "root-module",
        "root_element_id": "root",
        "module_json_ref": "project_artifacts/modules/root/module.json",
    }
    duplicate_module_id = {
        "module_id": "module_root",
        "module_slug": "other-module",
        "root_element_id": "sibling",
        "module_json_ref": "project_artifacts/modules/other/module.json",
    }
    duplicate_root = {
        "module_id": "module_child",
        "module_slug": "child-module",
        "root_element_id": "root",
        "module_json_ref": "project_artifacts/modules/child/module.json",
    }

    validated, diagnostics = validate_tree_module_registry(
        project_dir=str(tmp_path),
        project_payload=_payload(),
        entries=[first, duplicate_module_id, duplicate_root],
    )

    assert validated[1]["freshness"] == "schema_invalid"
    assert validated[2]["freshness"] == "schema_invalid"
    assert [item["kind"] for item in diagnostics] == [
        "tree_module_missing_file",
        "tree_module_duplicate_module_id",
        "tree_module_duplicate_root_element_id",
    ]


def test_tree_module_service_creates_module_and_updates_registry(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    root = _element("root", name="Root", children_ids=["child"])
    child = _element("child", name="Child", parent_id="root")
    edge = Edge(
        id="edge_root_child",
        source=EdgeEndpoint.element("root"),
        target=EdgeEndpoint.element("child"),
        edge_type=EdgeType.HIERARCHY,
    )

    class _Canvas:
        current_project_file_path = str(project_path)
        current_project_name = "project"

        def __init__(self):
            self.elements_map = {"root": root, "child": child}
            self.edges_map = {"edge_root_child": edge}
            self.features_map = {}
            self.feature_matches_map = {}
            self._registry = []

        def tree_modules_for_project(self):
            return list(self._registry)

        def set_tree_modules_for_project(self, entries):
            self._registry = list(entries)

    class _DataManager:
        def __init__(self):
            self.saved = False

        def get_current_capture_context(self):
            return {}

        def build_coordinate_contract(self, _context):
            return {
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
            }

        def save_annotations(self, path, project_name, *, canonical_save):
            canonical_save.published = Path(path).read_bytes()
            canonical_save.package_committed = True
            self.saved = (path, project_name)
            return True

    class _MainWindow:
        def __init__(self):
            self.dirty = False

        def mark_dirty(self):
            self.dirty = True

    canvas = _Canvas()
    data_manager = _DataManager()
    main_window = _MainWindow()

    result = TreeModuleService(
        main_window=main_window,
        canvas_controller=canvas,
        data_manager=data_manager,
    ).create_or_update_module(
        root_element_id="root",
        name="Root module",
        class_name="RootModule",
    )

    assert result.ok, result.error
    assert Path(result.module_json_path).exists()
    assert Path(result.class_file_path).exists()
    assert canvas.tree_modules_for_project()[0]["module_json_ref"].endswith(
        "project_artifacts/modules/root-module/module.json"
    )
    assert main_window.dirty is True
    assert data_manager.saved == (str(project_path), "project")


def test_tree_module_service_rejects_slug_collision(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    root = _element("root", name="Root")
    sibling = _element("sibling", name="Sibling")

    class _Canvas:
        current_project_file_path = str(project_path)

        def __init__(self):
            self.elements_map = {"root": root, "sibling": sibling}
            self._registry = [
                {
                    "module_id": "module_existing",
                    "module_slug": "root-module",
                    "root_element_id": "sibling",
                }
            ]

        def tree_modules_for_project(self):
            return list(self._registry)

    class _DataManager:
        def get_current_capture_context(self):
            raise AssertionError("build should not run after slug collision")

    result = TreeModuleService(
        main_window=object(),
        canvas_controller=_Canvas(),
        data_manager=_DataManager(),
    ).create_or_update_module(
        root_element_id="root",
        name="Root module",
        class_name="RootModule",
    )

    assert not result.ok
    assert result.error == "module_slug_collision"


def test_tree_module_service_bulk_updates_stale_modules(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    root = _element("root", name="Root", children_ids=["child"])
    child = _element("child", name="Child", parent_id="root")
    edge = Edge(
        id="edge_root_child",
        source=EdgeEndpoint.element("root"),
        target=EdgeEndpoint.element("child"),
        edge_type=EdgeType.HIERARCHY,
    )

    class _Canvas:
        current_project_file_path = str(project_path)
        current_project_name = "project"

        def __init__(self):
            self.elements_map = {"root": root, "child": child}
            self.edges_map = {"edge_root_child": edge}
            self.features_map = {}
            self.feature_matches_map = {}
            self._registry = [
                {
                    "module_id": "module_root",
                    "module_slug": "root-module",
                    "root_element_id": "root",
                    "class_name": "RootModule",
                    "name": "Root module",
                    "freshness": "stale",
                    "module_json_ref": "project_artifacts/modules/root-module/module.json",
                }
            ]

        def tree_modules_for_project(self):
            return list(self._registry)

        def set_tree_modules_for_project(self, entries):
            self._registry = list(entries)

    class _DataManager:
        def __init__(self):
            self.save_count = 0

        def get_current_capture_context(self):
            return {}

        def build_coordinate_contract(self, _context):
            return {
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
            }

        def save_annotations(self, _path, _project_name, *, canonical_save):
            canonical_save.published = Path(_path).read_bytes()
            canonical_save.package_committed = True
            self.save_count += 1
            return True

    class _MainWindow:
        def mark_dirty(self):
            pass

    canvas = _Canvas()
    data_manager = _DataManager()

    result = TreeModuleService(
        main_window=_MainWindow(),
        canvas_controller=canvas,
        data_manager=data_manager,
    ).update_stale_modules()

    registry = canvas.tree_modules_for_project()
    assert result.ok
    assert result.updated_count == 1
    assert result.failed_count == 0
    assert registry[0]["freshness"] == "fresh"
    assert registry[0]["module_id"] == "module_root"
    assert Path(tmp_path / registry[0]["module_json_ref"]).exists()
    assert data_manager.save_count == 1


def test_tree_module_service_agent_context_prompt_warns_when_not_fresh(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")

    class _Canvas:
        current_project_file_path = str(project_path)

    service = TreeModuleService(
        main_window=object(),
        canvas_controller=_Canvas(),
        data_manager=object(),
    )

    prompt = service.agent_context_prompt(
        {
            "module_json_ref": "project_artifacts/modules/root/module.json",
            "class_file_ref": "project_artifacts/modules/root/RootModule.py",
            "class_name": "RootModule",
            "root_element_id": "root",
            "freshness": "stale",
        }
    )

    assert "module.json" in prompt
    assert f"project_root: {tmp_path}" in prompt
    assert "RootModule.py" in prompt
    assert "asset_mode: refs_only" in prompt
    assert "freshness: stale" in prompt
    assert "обнови модуль" in prompt


def test_tree_module_service_creates_project_level_agent_task(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    module_dir = tmp_path / "project_artifacts" / "modules" / "root-module"
    module_dir.mkdir(parents=True)

    class _Canvas:
        current_project_file_path = str(project_path)
        current_project_name = "project"

        def __init__(self):
            self._registry = [
                {
                    "module_id": "module_root",
                    "module_slug": "root-module",
                    "root_element_id": "root",
                    "module_dir": "project_artifacts/modules/root-module",
                    "module_json_ref": "project_artifacts/modules/root-module/module.json",
                    "class_file_ref": "project_artifacts/modules/root-module/RootModule.py",
                    "class_name": "RootModule",
                    "freshness": "fresh",
                    "asset_mode": "refs_only",
                }
            ]

        def tree_modules_for_project(self):
            return list(self._registry)

        def set_tree_modules_for_project(self, entries):
            self._registry = list(entries)

    class _DataManager:
        def __init__(self):
            self.saved = False

        def save_annotations(self, path, project_name, *, canonical_save):
            canonical_save.published = Path(path).read_bytes()
            canonical_save.package_committed = True
            self.saved = (path, project_name)
            return True

    class _MainWindow:
        def __init__(self):
            self.dirty = False

        def mark_dirty(self):
            self.dirty = True

    canvas = _Canvas()
    data_manager = _DataManager()
    main_window = _MainWindow()

    result = TreeModuleService(
        main_window=main_window,
        canvas_controller=canvas,
        data_manager=data_manager,
    ).create_agent_task("root")

    task_path = Path(result.agent_task_path)
    task_text = task_path.read_text(encoding="utf-8")
    assert result.ok, result.error
    assert task_path.name == "agent_task.md"
    assert "Project root" in task_text
    assert str(tmp_path) in task_text
    assert "Open and work from the project root" in task_text
    assert "Module JSON" in task_text
    assert canvas.tree_modules_for_project()[0]["agent_task_ref"].endswith(
        "project_artifacts/modules/root-module/agent_task.md"
    )
    assert main_window.dirty is True
    assert data_manager.saved == (str(project_path), "project")


def test_tree_module_codex_request_uses_project_root_workspace(tmp_path):
    project_path = tmp_path / "project.json"
    module_dir = tmp_path / "project_artifacts" / "modules" / "root-module"
    module_dir.mkdir(parents=True)
    module_json = module_dir / "module.json"
    agent_task = module_dir / "agent_task.md"
    helper_class = module_dir / "RootModule.py"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    module_json.write_text('{"json_role":"tree_module"}', encoding="utf-8")
    agent_task.write_text("# task", encoding="utf-8")
    helper_class.write_text("class RootModule:\n    pass\n", encoding="utf-8")

    request = build_tree_module_codex_request(
        project_root=tmp_path,
        project_json_path=project_path,
        module_json_path=module_json,
        agent_task_path=agent_task,
        class_file_path=helper_class,
        entry={
            "module_id": "module_root",
            "root_element_id": "root",
            "class_name": "RootModule",
            "freshness": "fresh",
            "asset_mode": "refs_only",
        },
        context_prompt="Работай на уровне всего проекта.",
    )

    assert request.kind == TREE_MODULE_CODEX_KIND
    assert request.workspace == tmp_path.resolve()
    assert request.attachments == (
        agent_task.resolve(),
        module_json.resolve(),
        project_path.resolve(),
        helper_class.resolve(),
    )
    assert "Work from the full project root" in request.message
    assert "Работай из корня проекта Screph" in request.composer_message


def test_tree_module_codex_request_rejects_attachment_outside_project_root(tmp_path):
    project_path = tmp_path / "project.json"
    module_dir = tmp_path / "project_artifacts" / "modules" / "root-module"
    outside = tmp_path.parent / "outside-agent-task.md"
    module_dir.mkdir(parents=True)
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    (module_dir / "module.json").write_text("{}", encoding="utf-8")
    outside.write_text("# outside", encoding="utf-8")

    with pytest.raises(ValueError, match="inside project_root"):
        build_tree_module_codex_request(
            project_root=tmp_path,
            project_json_path=project_path,
            module_json_path=module_dir / "module.json",
            agent_task_path=outside,
            class_file_path=None,
            entry={"module_id": "module_root"},
            context_prompt="",
        )


def test_tree_module_codex_request_rejects_symlink_attachment(tmp_path):
    project_path = tmp_path / "project.json"
    module_dir = tmp_path / "project_artifacts" / "modules" / "root-module"
    module_dir.mkdir(parents=True)
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    (module_dir / "module.json").write_text("{}", encoding="utf-8")
    real_task = tmp_path / "real-agent-task.md"
    real_task.write_text("# task", encoding="utf-8")
    symlink_task = module_dir / "agent_task.md"
    try:
        symlink_task.symlink_to(real_task)
    except OSError:
        pytest.skip("symlink creation is unavailable in this Windows test environment")

    with pytest.raises(ValueError, match="must not be a symlink"):
        build_tree_module_codex_request(
            project_root=tmp_path,
            project_json_path=project_path,
            module_json_path=module_dir / "module.json",
            agent_task_path=symlink_task,
            class_file_path=None,
            entry={"module_id": "module_root"},
            context_prompt="",
        )


@pytest.mark.parametrize("copy_task_context", [False, True])
def test_tree_module_service_sends_module_to_codex_vscode(
    monkeypatch,
    tmp_path,
    copy_task_context,
):
    project_path = tmp_path / "project.json"
    from tests.test_agent_handoff_v2 import _canonical_payload
    canonical = _canonical_payload()
    canonical["gui_elements"] = _payload()["gui_elements"]
    for element in canonical["gui_elements"]:
        element["geometry"]["source"] = {"revision": "fixture-frame", "size_px": {"w": 100, "h": 100}}
    project_path.write_text(json.dumps(canonical), encoding="utf-8")
    module_dir = tmp_path / "project_artifacts" / "modules" / "root-module"
    module_dir.mkdir(parents=True)
    module_json = module_dir / "module.json"
    helper_class = module_dir / "RootModule.py"
    module_json.write_text('{"json_role":"tree_module"}', encoding="utf-8")
    helper_class.write_text("class RootModule:\n    pass\n", encoding="utf-8")

    class _SettingsManager:
        def get_setting(self, key, default=None, expected_type=None):
            value = (False if key == "agent_handoff.ask_project_file_policy" else
                     {"copy_categories": ["task_context"] if copy_task_context else []}
                     if key == "agent_handoff.project_file_policy" else default)
            if expected_type is not None and value is not None:
                return expected_type(value)
            return value

    class _Canvas:
        current_project_file_path = str(project_path)
        current_project_name = "project"

        def __init__(self):
            self._registry = [
                {
                    "module_id": "module_root",
                    "module_slug": "root-module",
                    "root_element_id": "root",
                    "module_dir": "project_artifacts/modules/root-module",
                    "module_json_ref": "project_artifacts/modules/root-module/module.json",
                    "class_file_ref": "project_artifacts/modules/root-module/RootModule.py",
                    "class_name": "RootModule",
                    "freshness": "fresh",
                    "asset_mode": "refs_only",
                }
            ]

        def tree_modules_for_project(self):
            return list(self._registry)

        def set_tree_modules_for_project(self, entries):
            self._registry = list(entries)

    class _DataManager:
        def save_annotations(self, path, project_name, *, canonical_save):
            canonical_save.published = Path(path).read_bytes()
            canonical_save.package_committed = True
            self.saved = (path, project_name)
            return True

    projected_requests = []

    class _Projector:
        def watch_codex_request(self, request_path, *, task_label):
            projected_requests.append((Path(request_path), task_label))

    class _MainWindow:
        settings_manager = _SettingsManager()
        selection_ide_handoff_service = _Projector()

        def mark_dirty(self):
            pass

    opened_workspaces = []

    def fake_open(self, workspace=None):
        opened_workspaces.append(Path(workspace))
        return True

    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeInteraction.open",
        fake_open,
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeInteraction._start_codex_bridge_monitor",
        lambda self, request_path: None,
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.bridge_log_server.start_codex_bridge_log_server",
        lambda: None,
    )
    now_ms = int(time.time() * 1000)
    bridge_state_path = tmp_path / "codex_artifacts" / "bridge_state.json"
    bridge_state_path.parent.mkdir(parents=True, exist_ok=True)
    bridge_state_path.write_text(
        json.dumps(
            {
                "schema": "screph.codex.bridge_window_state.v1",
                "extension_version": "0.0.28",
                "protocol": "screph.codex_bridge.v1",
                "capabilities": ["safe_prompt_clipboard.v1"],
                "workspace": str(tmp_path.resolve()),
                "bridge_window_started_at_epoch_ms": now_ms - 1_000,
                "last_heartbeat_epoch_ms": now_ms,
            }
        ),
        encoding="utf-8",
    )

    canvas = _Canvas()
    result = TreeModuleService(
        main_window=_MainWindow(),
        canvas_controller=canvas,
        data_manager=_DataManager(),
    ).send_to_codex_vscode("root")

    assert result.ok, result.error
    assert result.agent_bridge == "codex_vscode"
    assert Path(result.agent_task_path).exists()
    assert opened_workspaces == [tmp_path.resolve()]
    request_path = Path(result.agent_request_path)
    assert request_path.is_file()
    assert request_path.is_relative_to(tmp_path / "codex_artifacts" / "requests")
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert payload["kind"] == TREE_MODULE_CODEX_KIND
    assert payload["workspace"] == str(tmp_path.resolve())
    assert payload["project_label"] == project_path.stem
    from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
    from ide_interaction.agent_handoff_v2.project_files import resolve_transport_project_ref
    transport_path = Path(payload["agent_handoff_v2"]["bundle_path"])
    transport, task, _ = load_and_validate_delivery_bundle(transport_path=transport_path, workspace=tmp_path)
    assert task.objective.startswith("Изучи `agent_task.md`")
    assert transport["project_file_policy"] == {"copy_categories": ["task_context"] if copy_task_context else []}
    assert str(project_path.resolve()) in payload["attachments"]
    for role, original in (("tree_module_context", module_json), ("tree_module_helper", helper_class),
                           ("tree_module_agent_task", Path(result.agent_task_path))):
        resource = next(item for item in transport["resources"] if item["semantic_role"] == role)
        selected = resolve_transport_project_ref(transport_path, transport, resource["path_ref"])
        assert (selected != original.resolve()) is copy_task_context
        assert str(selected) in payload["attachments"]
        assert selected.read_bytes() == original.read_bytes()
    assert projected_requests == [(request_path, "модуль дерева")]


def test_tree_module_service_opens_ide_at_project_root(monkeypatch, tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")
    opened_workspaces = []

    class _Backend:
        mode = "codex_vscode"
        display_name = "Codex VS Code"

        def is_enabled(self):
            return True

        def open(self, workspace=None):
            opened_workspaces.append(Path(workspace))
            return True

    class _Canvas:
        current_project_file_path = str(project_path)

        def tree_modules_for_project(self):
            return [
                {
                    "root_element_id": "root",
                    "module_dir": "project_artifacts/modules/root-module",
                    "module_json_ref": "project_artifacts/modules/root-module/module.json",
                }
            ]

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.CodeInteractionManager.get_backend",
        lambda self: _Backend(),
    )

    result = TreeModuleService(
        main_window=object(),
        canvas_controller=_Canvas(),
        data_manager=object(),
    ).open_project_workspace("root")

    assert result is True
    assert opened_workspaces == [tmp_path.resolve()]


def test_tree_module_service_requires_saved_project(tmp_path):
    missing_project_path = tmp_path / "missing_project.json"
    root = _element("root", name="Root")

    class _Canvas:
        current_project_file_path = str(missing_project_path)

        def __init__(self):
            self.elements_map = {"root": root}

    class _DataManager:
        def _get_project_artifact_storage(self, _path):
            raise AssertionError("artifact storage should not be requested")

    result = TreeModuleService(
        main_window=object(),
        canvas_controller=_Canvas(),
        data_manager=_DataManager(),
    ).create_or_update_module(
        root_element_id="root",
        name="Root module",
        class_name="RootModule",
    )

    assert not result.ok
    assert result.error == "project_not_saved"


def test_tree_module_service_reports_remove_binding_save_failure(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_payload()), encoding="utf-8")

    class _Canvas:
        current_project_file_path = str(project_path)
        current_project_name = "project"

        def __init__(self):
            self._registry = [
                {
                    "module_id": "module_root",
                    "root_element_id": "root",
                    "module_json_ref": "project_artifacts/modules/root/module.json",
                }
            ]

        def tree_modules_for_project(self):
            return list(self._registry)

        def set_tree_modules_for_project(self, entries):
            self._registry = list(entries)

    class _DataManager:
        def save_annotations(self, _path, _project_name, *, canonical_save):
            return False

    class _MainWindow:
        def __init__(self):
            self.dirty = False

        def mark_dirty(self):
            self.dirty = True

    canvas = _Canvas()
    main_window = _MainWindow()

    result = TreeModuleService(
        main_window=main_window,
        canvas_controller=canvas,
        data_manager=_DataManager(),
    ).remove_binding("root")

    assert not result.ok
    assert result.error == "registry_save_failed"
    assert canvas.tree_modules_for_project()[0]["root_element_id"] == "root"
    assert main_window.dirty is False


def test_tree_module_handoff_cancel_precedes_task_creation(monkeypatch):
    from types import SimpleNamespace
    service = TreeModuleService(main_window=SimpleNamespace(settings_manager=None),
        canvas_controller=SimpleNamespace(), data_manager=SimpleNamespace())
    monkeypatch.setattr(service, "module_for_root", lambda _: {"module_id": "module_root"})
    monkeypatch.setattr(service, "create_agent_task", lambda _: pytest.fail("cancel created module task"))
    monkeypatch.setattr("ide_interaction.project_handoff_choice.choose_project_file_policy", lambda *_: None)
    result = service.send_to_codex_vscode("root")
    assert not result.ok and result.error == "project_handoff_cancelled"
