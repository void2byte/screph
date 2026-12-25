import json
import hashlib
import uuid
from pathlib import Path

import pytest

from optional_features import codegen_context
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    ConfigSnapshot,
    CvRunOutputs,
    CvRunRecord,
    ResultManifest,
    SourceSelection,
)
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVExecutionRecipeNode,
    CVExecutionRecipeNodeKind,
    CVExecutionRecipeStep,
    CVExecutionResourceRef,
    CVRecipeInputSource,
)
from screen_selector.cv.result_store.recipe_persistence import (
    CVRecipePersistenceError,
    write_verified_recipe_artifact,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
)
from project_core import canonical_json_bytes
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    build_cv_metadata_from_manifest_run,
    load_result_manifest,
)
from screen_selector.selector.persistence.result_export_service import (
    ResultExportService,
)


_RESOURCE_BYTES = b"portable-calibration"
_RESOURCE_HASH = hashlib.sha256(_RESOURCE_BYTES).hexdigest()
_RESOURCE_REF = "resources/calibration.bin"


def _recipe() -> CVExecutionRecipeGraph:
    lineage = CVExecutionLineage("source:image", 4, 9)
    resource = CVExecutionResourceRef(
        "calibration-1",
        "camera_calibration",
        _RESOURCE_HASH,
        "v2",
        _RESOURCE_REF,
    )
    return CVExecutionRecipeGraph(
        recipe_id="recipe-codegen",
        cv_mode="Pipeline",
        lineage=lineage,
        inputs=(
            CVExecutionRecipeInput(
                "input",
                CVRecipeInputSource.CANONICAL_SOURCE,
                "image",
                "source:image",
                4,
                9,
                pixel_format="uint8x3",
                color_space="bgr",
                shape=(720, 1280, 3),
                dtype="uint8",
                coordinate_space="source_image_px",
                mapping_ref="identity",
            ),
        ),
        nodes=(
            CVExecutionRecipeNode(
                "source", CVExecutionRecipeNodeKind.SOURCE, ("input",)
            ),
            CVExecutionRecipeNode(
                "pipeline",
                CVExecutionRecipeNodeKind.MAIN_ROI_PIPELINE,
                ("source",),
                (
                    CVExecutionRecipeStep(
                        "contrast",
                        "clahe",
                        {"clip_limit": 2.0, "tile_grid_size": 8},
                        settings={"cv.backend": "cpu"},
                        resources=(resource,),
                        settings_dependency_keys=("cv.backend",),
                        settings_scope="declared",
                    ),
                    CVExecutionRecipeStep(
                        "edges",
                        "canny",
                        {"threshold1": 30, "threshold2": 90},
                        settings_scope="declared_none",
                    ),
                ),
                output_kind="mask",
            ),
        ),
        resources=(resource,),
        execution_settings={"runtime": "linear_pipeline"},
        reproducibility={
            "status": "reproducible",
            "settings_scope": "descriptor_declared",
            "catalog_identity": "test-catalog:sha256:resolved",
            "issues": [],
        },
    )


def _write_project(tmp_path):
    artifact_root_name = "project_artifacts"
    artifact_root = tmp_path / artifact_root_name
    store = ArtifactStore(artifact_root)
    recipe = _recipe()
    layout = build_run_artifact_layout(
        selection_id="selection-1",
        run_id="run-1",
        run_kind="linear_pipeline",
        method_key="Pipeline",
    )
    snapshot = ConfigSnapshot(
        schema_version=2,
        run_kind="linear_pipeline",
        method_key="Pipeline",
        execution_recipe_graph=recipe.to_dict(),
        execution_recipe_hash=recipe.recipe_hash,
        reproducibility_status="reproducible",
    )
    store.write_bytes(
        _RESOURCE_REF,
        _RESOURCE_BYTES,
        media_type="application/octet-stream",
        producer="test",
    )
    prepared, _record = write_verified_recipe_artifact(
        store,
        layout.execution_recipe_ref,
        snapshot,
        producer="test",
    )
    store.write_json(layout.config_snapshot_ref, prepared.to_dict(), producer="test")
    store.write_json(
        layout.metrics_ref, {"json_role": "cv_run_metrics"}, producer="test"
    )
    output_record = store.write_bytes(
        layout.mask_ref,
        b"root-outcome",
        media_type="application/octet-stream",
        producer="test",
    )
    output_asset = ArtifactEnvelope.from_record(
        output_record,
        kind="mask",
        role="standard_output",
    )
    run = CvRunRecord(
        "run-1",
        "selection-1",
        "linear_pipeline",
        method_key="Pipeline",
        config_snapshot_ref=layout.config_snapshot_ref,
        execution_recipe_ref=layout.execution_recipe_ref,
        metrics_ref=layout.metrics_ref,
        outputs=CvRunOutputs(assets=[output_asset], primary_output_kind="mask"),
        status="completed",
        metadata={
            "execution_recipe_hash": recipe.recipe_hash,
            "reproducibility_status": "reproducible",
            "root_recipe_node_id": "pipeline",
            "root_recipe_outcome": {
                "root_node_id": "pipeline",
                "assets": [
                    {
                        "kind": "mask",
                        "artifact_ref": layout.mask_ref,
                        "sha256": output_record.content_sha256.removeprefix("sha256:"),
                    }
                ],
            },
        },
    )
    legacy_layout = build_run_artifact_layout(
        selection_id="selection-1",
        run_id="legacy-run",
        run_kind="single_method",
        method_key="Edges",
    )
    store.write_json(
        legacy_layout.config_snapshot_ref,
        ConfigSnapshot(
            schema_version=1, run_kind="single_method", method_key="Edges"
        ).to_dict(),
        producer="test",
    )
    store.write_json(
        legacy_layout.metrics_ref, {"json_role": "cv_run_metrics"}, producer="test"
    )
    manifest = ResultManifest(
        schema_version=3,
        metadata={"artifact_root": artifact_root_name},
        selections=[SourceSelection("selection-1", "canvas")],
        cv_runs=[
            run,
            CvRunRecord(
                "legacy-run",
                "selection-1",
                "single_method",
                method_key="Edges",
                config_snapshot_ref=legacy_layout.config_snapshot_ref,
                metrics_ref=legacy_layout.metrics_ref,
                status="completed",
                metadata={"reproducibility_status": "lineage_unknown"},
            ),
        ],
    )
    manifest_path = store.write_manifest(
        "result_manifest",
        manifest.to_dict(),
        expected_current_digest=None,
    )
    project_path = tmp_path / "project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": str(uuid.uuid4()),
                    "name": "codegen-cv-recipe",
                    "version": "0.2.0",
                    "annotation_timestamp": "2026-07-26T00:00:00Z",
                },
                "artifact_root": artifact_root_name,
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": {
                    "hidden_ids": {"element": [], "feature": [], "edge": []},
                    "locked_objects": [],
                },
                "canvas_layer_state": {
                    "layers": [
                        {"id": "base", "visible": True, "opacity": 1.0},
                        {"id": "cv", "visible": True, "opacity": 1.0},
                        {"id": "annotations", "visible": True, "opacity": 1.0},
                        {"id": "features", "visible": True, "opacity": 1.0},
                        {"id": "agent", "visible": True, "opacity": 1.0},
                        {"id": "measurements", "visible": True, "opacity": 1.0},
                    ]
                },
                "cv_result_manifest_path": manifest_path.relative_to(tmp_path).as_posix(),
                "draft_cv_params": {"threshold1": 999},
            }
        ),
        encoding="utf-8",
    )
    return project_path, artifact_root, layout, recipe


def test_project_recipe_roundtrip_and_codegen_ir_use_artifacts_only(tmp_path):
    project_path, artifact_root, layout, recipe = _write_project(tmp_path)

    context = codegen_context.build_cv_recipe_codegen_context(
        project_json_path=project_path
    ).payload
    assert len(context["recipes"]) == 1
    assert context["unavailable_runs"] == [
        {
            "run_id": "legacy-run",
            "status": "lineage_unknown",
            "reason": "execution_recipe_ref_missing",
        }
    ]
    recipe_context = context["recipes"][0]
    assert recipe_context["execution_recipe_ref"] == layout.execution_recipe_ref
    ir = recipe_context["ir"]
    assert ir["recipe_hash"] == recipe.recipe_hash
    assert [node["node_id"] for node in ir["nodes"]] == ["source", "pipeline"]
    assert [step["method_key"] for step in ir["nodes"][1]["steps"]] == [
        "clahe",
        "canny",
    ]
    assert ir["nodes"][1]["steps"][0]["settings"] == {"cv.backend": "cpu"}
    assert ir["nodes"][1]["steps"][0]["resources"][0]["content_hash"] == _RESOURCE_HASH
    assert ir["nodes"][1]["steps"][0]["resources"][0]["artifact_ref"] == _RESOURCE_REF
    assert ir["inputs"][0]["shape"] == [720, 1280, 3]
    assert ir["inputs"][0]["dtype"] == "uint8"
    assert ir["implementation_provenance"]["producer"] == "Screph"
    assert ir["implementation_provenance"]["recipe_builder_version"] == "2"
    assert ir["implementation_provenance"]["opencv_version"]
    assert ir["declared_output_contract"] == {
        "root_node_id": "pipeline",
        "data_kind": "mask",
    }

    manifest_rel = json.loads(project_path.read_text(encoding="utf-8"))[
        "cv_result_manifest_path"
    ]
    index = load_result_manifest(str(tmp_path), manifest_rel)
    metadata = build_cv_metadata_from_manifest_run(
        project_dir=str(tmp_path),
        artifact_root_rel="project_artifacts",
        manifest_index=index,
        run_id="run-1",
    )
    assert metadata["execution_recipe"] == recipe.to_dict()
    assert metadata["execution_recipe_ref"] == layout.execution_recipe_ref

    manifest_payload = json.loads((tmp_path / manifest_rel).read_text(encoding="utf-8"))
    assets = ResultExportService()._collect_assets(
        project_payload={},
        manifest_payload=manifest_payload,
        project_dir=str(tmp_path),
        artifact_root_rel="project_artifacts",
    )
    recipe_asset = next(
        item for item in assets if item.get("kind") == "cv_execution_recipe"
    )
    assert recipe_asset["artifact_ref"] == layout.execution_recipe_ref
    resource_asset = next(
        item for item in assets if item.get("kind") == "cv_recipe_resource"
    )
    assert resource_asset["artifact_ref"] == _RESOURCE_REF
    assert resource_asset["sha256"] == _RESOURCE_HASH


def test_main_codegen_context_uses_v2_bundle_without_duplicate_recipe_payload(
    tmp_path, monkeypatch
):
    project_path, _artifact_root, _layout, recipe = _write_project(tmp_path)
    monkeypatch.setattr(
        codegen_context,
        "get_runtime_file",
        lambda *_parts: tmp_path / "runtime" / "codegen_context.json",
    )
    envelope = codegen_context.build_codegen_context_payload(
        project_json_path=project_path,
        workspace=tmp_path,
    )

    cv_payload = codegen_context.build_cv_recipe_codegen_context(
        project_json_path=project_path
    ).payload
    assert cv_payload["recipes"][0]["ir"]["recipe_hash"] == recipe.recipe_hash
    assert "cv_execution_recipes" not in envelope.payload
    assert envelope.payload["project_handoff"]["schema"] == "screph.agent_handoff.v2"
    # Without a copied category the task works on the original project, not on a bundle copy.
    assert Path(envelope.payload["project_json"]).samefile(project_path)
    persisted = json.loads(envelope.context_path.read_text(encoding="utf-8"))
    assert persisted == envelope.payload


def test_codegen_recipe_context_does_not_resolve_removed_agent_export(tmp_path):
    project_path, _artifact_root, _layout, _recipe_value = _write_project(tmp_path)
    agent_context_path = tmp_path / "project.for_ai_agent.json"
    agent_context_path.write_text(
        json.dumps(
            {
                "json_role": "for_ai_agent",
                "project_documents": {
                    "canonical_project_ref": project_path.name,
                },
            }
        ),
        encoding="utf-8",
    )

    context = codegen_context.build_cv_recipe_codegen_context(
        project_json_path=agent_context_path
    ).payload

    assert context["recipes"] == []


def test_codegen_context_rejects_tampered_recipe_artifact(tmp_path):
    project_path, artifact_root, layout, _recipe_value = _write_project(tmp_path)
    store = ArtifactStore(artifact_root)
    payload = store.load_json(layout.execution_recipe_ref)
    payload["nodes"][1]["steps"][0]["params"]["clip_limit"] = 99
    store.resolve_ref(layout.execution_recipe_ref).write_bytes(
        canonical_json_bytes(payload),
    )

    with pytest.raises(CVRecipePersistenceError, match="hash mismatch"):
        codegen_context.build_cv_recipe_codegen_context(
            project_json_path=project_path
        )


def test_codegen_context_rejects_tampered_portable_resource(tmp_path):
    project_path, artifact_root, _layout, _recipe_value = _write_project(tmp_path)
    ArtifactStore(artifact_root).resolve_ref(_RESOURCE_REF).write_bytes(
        b"tampered-calibration"
    )

    with pytest.raises(CVRecipePersistenceError, match="resource hash mismatch"):
        codegen_context.build_cv_recipe_codegen_context(
            project_json_path=project_path
        )
