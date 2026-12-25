from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from uuid import UUID

import pytest

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    encode_source_evidence_link,
    require_valid_dataset_catalog,
)
from learning_data.detection_store import AnnotationSourceKind
from learning_data.canvas_lineage import read_canvas_dataset_lineage
from learning_data.project_snapshot import freeze_dataset_catalog
from learning_data.source_evidence import parse_source_evidence_link
from project_core import ArtifactSnapshotCollector, ProjectSnapshotContext
from project_core.artifact_snapshot import ArtifactSnapshotError
from visual_authoring import GeometryBounds
from learning_workspace.project_snapshot import export_learning_project_snapshot
from project_core import ArtifactReader, ArtifactStore, ProjectPathService, project_contract_errors
from training_experiments import (
    ModelPromotionRequest,
    promote_candidate,
    require_valid_experiment_catalog,
)
from training_experiments.model_application import (
    ModelApplicationProfileValues,
    load_model_application_profile,
    update_model_application_profile,
)
from training_experiments.run_control import RunControlStore
from tests.test_learning_model_promotion import _verified_candidate
from utils.app_paths import get_runtime_file


@pytest.mark.parametrize("changed_receipt", [False, True])
def test_detection_snapshot_preserves_exact_annotation_evidence_closure(tmp_path, changed_receipt):
    """Stored object links must not become dangling after portable draft export."""
    scope = tmp_path / "scope"
    source = ArtifactStore(scope / "artifacts")
    media = source.write_bytes("images/frame.png", b"local storage regression media",
                               media_type="image/png", file_ext="png")
    receipt = source.write_json("agent-annotations/review/proposal.json", {
        "format": "screph.agent-annotation.v1",
        "provenance": {"review": "human_selected; needs_review"},
    })
    database = scope / "datasets" / "reviewed" / "draft.sqlite3"
    with DetectionDraftStore.create(database, draft_id="dataset:reviewed", name="Reviewed") as draft:
        draft.add_classes((ImageClassDefinition("class:car", "Car", "#ffaa00"),),
                          expected_revision=draft.revision)
        draft.add_samples((ImageSampleImport("sample:frame", media, 32, 24, "frame.png",
                                             MediaSourceKind.FILE, "file:frame"),),
                          expected_revision=draft.revision)
        draft.add_object(NewDetectionObject(
            "object:car", "sample:frame", "class:car", GeometryBounds.from_xywh(1, 2, 10, 12),
            AnnotationSourceKind.ASSISTANT,
            encode_source_evidence_link(receipt.artifact_ref, receipt.content_sha256,
                                        "sample:frame", "source-group:frame"),
        ), expected_revision=draft.revision)
    target = ArtifactStore(tmp_path / "frozen" / "artifacts")
    context = ProjectSnapshotContext("snapshot:review", "00000000-0000-4000-8000-000000000930",
                                     "2026-09-30T00:00:00Z", target)
    collector = ArtifactSnapshotCollector(source, target)
    if changed_receipt:
        source.resolve_ref(receipt.artifact_ref).write_bytes(b"changed after preview")
        with pytest.raises(ArtifactSnapshotError, match="digest changed or is unavailable"):
            freeze_dataset_catalog(scope, context, collector)
    else:
        contribution = freeze_dataset_catalog(scope, context, collector)
        assert contribution.module_id == "datasets.catalog"
        assert target.current_digest(receipt.artifact_ref) == receipt.content_sha256
        assert target.read_bytes(receipt.artifact_ref) == source.read_bytes(receipt.artifact_ref)
        snapshot = next((target.root_dir / "snapshot/datasets").glob("*/draft.sqlite3"))
        with DetectionDraftStore.open(snapshot) as restored:
            link = parse_source_evidence_link(restored.list_objects("sample:frame")[0].source_ref)
            assert target.current_digest(link.artifact_ref) == link.content_sha256


def test_full_project_snapshot_composes_selector_datasets_and_runs(
    tmp_path: Path,
    monkeypatch,
):
    project_id = str(UUID("00000000-0000-4000-8000-000000000501"))
    selector_root = tmp_path / "selector-project"
    selector_root.mkdir()
    selector_artifacts = selector_root / "demo_artifacts"
    selector_artifacts.mkdir()
    (selector_artifacts / "owner-note.txt").write_text(
        "selector material",
        encoding="utf-8",
    )
    project_path = selector_root / "demo.json"
    project_path.write_text(
        json.dumps(_selector_payload(project_id), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    scope = tmp_path / "learning"
    dataset_root = scope / "datasets" / "demo"
    dataset_root.mkdir(parents=True)
    artifact_root = scope / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    media = artifacts.write_bytes(
        "datasets/demo/media/0001.png",
        b"managed image bytes",
        media_type="image/png",
        file_ext="png",
        producer="test.project_snapshot",
    )
    capture_evidence = artifacts.write_json(
        "datasets/demo/imports/capture/test/manifest.json",
        {
            "format": "screph.capture-dataset-import.v1",
            "frames": [
                {
                    "entry_id": "capture-frame:snapshot-test",
                    "media_ref": media.artifact_ref,
                    "media_digest": media.content_sha256,
                }
            ],
        },
        producer="test.project_snapshot",
    )
    with ClassificationDraftStore.create(
        dataset_root / "draft.sqlite3",
        draft_id="dataset:snapshot-demo",
        name="Snapshot demo",
    ) as draft:
        draft.add_samples(
            (
                ImageSampleImport(
                    sample_id="sample:snapshot-0001",
                    artifact=media,
                    width=32,
                    height=24,
                    original_name="example.png",
                    source_kind=MediaSourceKind.TIMELINE,
                    source_ref=encode_source_evidence_link(
                        capture_evidence.artifact_ref,
                        capture_evidence.content_sha256,
                        "capture-frame:snapshot-test",
                        "source-group:snapshot-test",
                    ),
                ),
            ),
            expected_revision=draft.revision,
        )
    detection_root = scope / "datasets" / "detection"
    detection_root.mkdir()
    with DetectionDraftStore.create(
        detection_root / "draft.sqlite3",
        draft_id="dataset:snapshot-detection",
        name="Snapshot detection",
    ) as draft:
        draft.add_samples(
            (
                ImageSampleImport(
                    sample_id="sample:snapshot-detection-0001",
                    artifact=media,
                    width=32,
                    height=24,
                    original_name="example.png",
                    source_kind=MediaSourceKind.FOLDER,
                    source_ref="folder:snapshot-detection:0001",
                ),
            ),
            expected_revision=draft.revision,
        )

    candidate, checkpoint, model_dataset = _verified_candidate(
        tmp_path, artifacts, token="snapshot-demo", task_ref="classification.single_label.v1",
        architecture="mobilenet_v3_small", checkpoint_format="screph.torchvision-classifier.v1",
    )
    checkpoint_path = artifacts.resolve_ref(checkpoint.artifact_ref)
    manifest = artifacts.load_json(candidate.artifact_ref)
    experiment = artifacts.load_json(manifest["experiment_spec_ref"])
    run_work = scope / "run_work" / "snapshot-demo"
    run_work.mkdir(parents=True)
    RunControlStore.create(
        run_work / "control.sqlite3",
        run_id=experiment["run_id"],
        experiment_id=experiment["experiment_id"],
        spec_ref=manifest["experiment_spec_ref"],
        spec_digest=manifest["experiment_spec_digest"],
        attempt_id="attempt:snapshot-demo",
    )
    promoted = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifact_root),
            candidate_manifest_ref=candidate.artifact_ref,
            candidate_manifest_digest=candidate.content_sha256,
            name="Snapshot model",
            model_description="Classifies images recorded in the frozen project.",
            intended_use="Verify complete frozen project export.",
            confidence_threshold=0.5,
            note="Validation-only test model.",
        )
    )
    assert model_dataset.test_view_ref and model_dataset.test_sample_count > 0
    exposure = artifacts.write_json(
        "evaluations/runs/snapshot-demo/test-exposure.json",
        {
            "format": "screph.locked-test-exposure.v1",
            "evaluation_id": "evaluation:snapshot-demo",
        },
        producer="test.project_snapshot",
    )
    evaluation_spec = artifacts.write_json(
        "evaluations/runs/snapshot-demo/evaluation-spec.json",
        {
            "format": "screph.image-final-evaluation-spec.v1",
            "device": "cpu",
            "metric_protocol_ref": "metric-protocol:classification-v1",
            "metric_protocol_version": "1.0.0",
            "primary_metric_ref": "metric:accuracy",
            "evaluation_id": "evaluation:snapshot-demo",
            "purpose": "final_test",
            "source_run_id": "run:snapshot-demo",
            "task_ref": "classification.single_label.v1",
            "candidate_manifest_ref": candidate.artifact_ref,
            "candidate_manifest_digest": candidate.content_sha256,
            "experiment_spec_ref": manifest["experiment_spec_ref"],
            "experiment_spec_digest": manifest["experiment_spec_digest"],
            "dataset_version_ref": model_dataset.version_ref,
            "dataset_version_digest": model_dataset.version_digest,
            "test_view_ref": model_dataset.test_view_ref,
            "test_view_digest": model_dataset.test_view_digest,
            "test_sample_count": model_dataset.test_sample_count,
            "exposure_ref": exposure.artifact_ref,
            "exposure_digest": exposure.content_sha256,
            "created_at": "2026-08-24T11:00:00Z",
        },
        producer="test.project_snapshot",
    )
    final_metrics = artifacts.write_json(
        "evaluations/runs/snapshot-demo/metrics.json",
        {
            "format": "screph.image-final-evaluation-metrics.v1",
            "evaluation_id": "evaluation:snapshot-demo",
            "purpose": "final_test",
            "test_sample_count": model_dataset.test_sample_count,
            "metric_protocol_ref": "metric-protocol:classification-v1",
            "metric_protocol_version": "1.0.0",
            "primary_metric_ref": "metric:accuracy",
            "metrics": {"accuracy": 0.8},
        },
        producer="test.project_snapshot",
    )
    final_errors = artifacts.write_json(
        "evaluations/runs/snapshot-demo/errors.json",
        {
            "format": "screph.image-final-evaluation-errors.v1",
            "evaluation_id": "evaluation:snapshot-demo",
            "purpose": "final_test",
            "errors": [],
        },
        producer="test.project_snapshot",
    )
    final_result = artifacts.write_json(
        "evaluations/runs/snapshot-demo/result.json",
        {
            "format": "screph.image-final-evaluation-result.v1",
            "evaluation_id": "evaluation:snapshot-demo",
            "state": "completed",
            "purpose": "final_test",
            "source_run_id": "run:snapshot-demo",
            "task_ref": "classification.single_label.v1",
            "candidate_manifest_ref": candidate.artifact_ref,
            "candidate_manifest_digest": candidate.content_sha256,
            "evaluation_spec_ref": evaluation_spec.artifact_ref,
            "evaluation_spec_digest": evaluation_spec.content_sha256,
            "dataset_version_ref": model_dataset.version_ref,
            "dataset_version_digest": model_dataset.version_digest,
            "test_view_ref": model_dataset.test_view_ref,
            "test_view_digest": model_dataset.test_view_digest,
            "test_sample_count": model_dataset.test_sample_count,
            "metric_protocol_ref": "metric-protocol:classification-v1",
            "metric_protocol_version": "1.0.0",
            "primary_metric_ref": "metric:accuracy",
            "metrics_ref": final_metrics.artifact_ref,
            "metrics_digest": final_metrics.content_sha256,
            "error_index_ref": final_errors.artifact_ref,
            "error_index_digest": final_errors.content_sha256,
            "exposure_ref": exposure.artifact_ref,
            "exposure_digest": exposure.content_sha256,
            "device": "cpu",
            "created_at": "2026-08-24T12:00:00Z",
        },
        producer="test.project_snapshot",
    )
    promoted_final = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifact_root),
            candidate_manifest_ref=candidate.artifact_ref,
            candidate_manifest_digest=candidate.content_sha256,
            name="Snapshot model final",
            model_description="Classifies images represented by the locked test.",
            intended_use="Verify locked-test evidence export.",
            confidence_threshold=0.5,
            note="Final test completed.",
            final_evaluation_result_ref=final_result.artifact_ref,
            final_evaluation_result_digest=final_result.content_sha256,
        )
    )
    final_profile = load_model_application_profile(
        artifact_root=artifacts.root_dir,
        model_id=promoted_final.model_id,
        task_ref=promoted_final.task_ref,
        model_manifest_ref=promoted_final.manifest_ref,
        model_manifest_digest=promoted_final.manifest_digest,
    )
    assert final_profile is not None
    update_model_application_profile(
        artifact_root=artifacts.root_dir,
        current=final_profile,
        values=ModelApplicationProfileValues(
            include_in_final_program=True,
            model_description=final_profile.values.model_description,
            program_role="Classify an image before the final program routes it.",
            input_source="Camera image selected by the final program.",
            output_usage="Show the predicted class and confidence.",
        ),
    )

    destination = tmp_path / "frozen-project"
    bundle = export_learning_project_snapshot(
        project_path,
        scope,
        destination,
    )

    assert Path(bundle.directory) == destination.resolve(strict=True)
    assert not (destination / ".screph-locks").exists()
    assert not tuple(destination.rglob("*-wal"))
    assert not tuple(destination.rglob("*-shm"))
    root = json.loads((destination / "project.json").read_text("utf-8"))
    assert [item["module_id"] for item in root["modules"]] == [
        "datasets.catalog",
        "experiments.catalog",
        "selector.markup",
    ]
    assert not project_contract_errors(
        root,
        supported_material_modules={
            "datasets.catalog": ("1.0.0",),
            "experiments.catalog": ("1.0.0",),
            "selector.markup": ("1.0.0",),
        },
        required_module_ids=(
            "datasets.catalog",
            "experiments.catalog",
            "selector.markup",
        ),
    )

    frozen_artifacts = ArtifactReader(destination / "artifacts")
    dataset_catalog = frozen_artifacts.load_json("snapshot/datasets/catalog.json")
    require_valid_dataset_catalog(dataset_catalog)
    datasets = {item["dataset_id"]: item for item in dataset_catalog["datasets"]}
    assert set(datasets) == {
        "dataset:snapshot-demo",
        "dataset:snapshot-detection",
        "dataset:version-test",
    }
    archived = datasets["dataset:version-test"]
    assert archived["state"] == "archived"
    assert archived["latest_version_ref"] == model_dataset.version_ref
    assert archived["latest_version_digest"] == model_dataset.version_digest
    versions, memberships, issues = read_canvas_dataset_lineage(frozen_artifacts, (), check_cancelled=lambda: None)
    assert not issues and not memberships
    assert [(row.dataset_id, row.version_digest) for row in versions] == [
        (archived["dataset_id"], model_dataset.version_digest),
    ]
    assert datasets["dataset:snapshot-demo"]["sample_count"] == 1
    assert datasets["dataset:snapshot-detection"]["sample_count"] == 1
    assert frozen_artifacts.current_digest(media.artifact_ref) == media.content_sha256
    draft_snapshot_ref = frozen_artifacts.load_json(
        datasets["dataset:snapshot-demo"]["draft_head_ref"]
    )["draft_snapshot_ref"]
    assert _quick_check(frozen_artifacts.resolve_ref(draft_snapshot_ref)) == ("ok",)
    detection_snapshot_ref = frozen_artifacts.load_json(
        datasets["dataset:snapshot-detection"]["draft_head_ref"]
    )["draft_snapshot_ref"]
    assert _quick_check(frozen_artifacts.resolve_ref(detection_snapshot_ref)) == ("ok",)

    experiment_catalog = frozen_artifacts.load_json("snapshot/experiments/catalog.json")
    require_valid_experiment_catalog(experiment_catalog)
    assert experiment_catalog["runs"][0]["run_id"] == "run:snapshot-demo"
    assert experiment_catalog["runs"][0]["last_event_sequence"] == 0
    assert {item["model_id"] for item in experiment_catalog["models"]} == {
        promoted.model_id,
        promoted_final.model_id,
    }
    for model_registration in experiment_catalog["models"]:
        assert frozen_artifacts.current_digest(
            model_registration["application_profile_ref"]
        ) == model_registration["application_profile_digest"]
    include_by_id = {
        item["model_id"]: item["include_in_final_program"]
        for item in experiment_catalog["models"]
    }
    assert include_by_id == {
        promoted.model_id: False,
        promoted_final.model_id: True,
    }
    assert experiment_catalog["active_models"][0]["model_id"] == (
        promoted_final.model_id
    )
    assert experiment_catalog["evaluations"][0]["evaluation_id"] == (
        "evaluation:snapshot-demo"
    )
    assert experiment_catalog["evaluations"][0]["state"] == "completed"
    assert frozen_artifacts.current_digest(promoted.manifest_ref) == (
        promoted.manifest_digest
    )
    control_ref = experiment_catalog["runs"][0]["control_snapshot_ref"]
    assert _quick_check(frozen_artifacts.resolve_ref(control_ref)) == ("ok",)

    selector_catalog = frozen_artifacts.load_json("snapshot/selector/markup.json")
    assert selector_catalog["project_id"] == project_id
    assert selector_catalog["files"][0]["source_ref"] == (
        "demo_artifacts/owner-note.txt"
    )
    manifest = json.loads((destination / "snapshot-manifest.json").read_text("utf-8"))
    refs = [item["artifact_ref"] for item in manifest["artifacts"]]
    assert len(refs) == len(set(refs))
    assert media.artifact_ref in refs
    assert capture_evidence.artifact_ref in refs
    assert frozen_artifacts.current_digest(capture_evidence.artifact_ref) == (
        capture_evidence.content_sha256
    )
    assert not (destination / ".screph-locks").exists()

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "portable-runtime"))
    from ide_interaction.agent_handoff_v2.model_delivery import (
        build_active_model_delivery_resources,
    )

    model_resources = build_active_model_delivery_resources(
        workspace=tmp_path / "portable-agent-workspace",
        canonical_project_path=destination / "project.json",
    )
    index_resource = next(
        item
        for item in model_resources
        if item.semantic_role == "ml_model_deployment_index"
    )
    delivery_index = json.loads(index_resource.data)
    assert delivery_index["models"][0]["model_id"] == promoted_final.model_id
    checkpoint_id = delivery_index["models"][0]["checkpoint_resource_id"]
    checkpoint_resource = next(
        item for item in model_resources if item.resource_id == checkpoint_id
    )
    assert checkpoint_resource.source_path is not None
    assert checkpoint_resource.source_path.read_bytes() == checkpoint_path.read_bytes()
    assert not (destination / ".screph-locks").exists()
    frozen_cache = ProjectPathService(get_runtime_file()).managed_projects_root / ".fmc"
    assert not frozen_cache.exists() or not any(
        path.is_file() for path in frozen_cache.rglob("*")
    )


@pytest.mark.parametrize("change_after_validation", [False, True])
def test_selector_freezer_binds_copied_bytes_to_validated_project(tmp_path, change_after_validation):
    from project_core.frozen_snapshot import ProjectSnapshotContext
    from project_core.storage import AtomicStoreSourceChangedError
    from screen_selector.selector.persistence.frozen_snapshot import freeze_selector_markup
    project_id = "00000000-0000-4000-8000-000000000501"
    root = tmp_path / "source"
    root.mkdir()
    (root / "demo_artifacts").mkdir()
    project = root / "demo.json"
    original = json.dumps(_selector_payload(project_id)).encode("utf-8")
    project.write_bytes(original)
    destination = tmp_path / "artifacts"
    destination.mkdir()
    store = ArtifactStore(destination.resolve())
    context = ProjectSnapshotContext(
        snapshot_id="snapshot:test", project_id=project_id,
        created_at="2026-09-09T00:00:00Z", artifacts=store,
    )
    checkpoints = 0
    def checkpoint():
        nonlocal checkpoints
        checkpoints += 1
        if checkpoints == 1 and change_after_validation:
            project.write_bytes(original.replace(b"000000000501", b"000000000502"))
    if change_after_validation:
        with pytest.raises(AtomicStoreSourceChangedError, match="source digest"):
            freeze_selector_markup(project, context, checkpoint=checkpoint)
        assert not store.resolve_ref("snapshot/selector/markup.json").exists()
    else:
        contribution = freeze_selector_markup(project, context, checkpoint=checkpoint)
        assert contribution.module_id == "selector.markup"
        assert store.resolve_ref("snapshot/selector/project.json").read_bytes() == original


def _quick_check(path: Path) -> tuple[str, ...]:
    connection = sqlite3.connect(str(path))
    try:
        return tuple(str(row[0]) for row in connection.execute("PRAGMA quick_check"))
    finally:
        connection.close()


def _selector_payload(project_id: str) -> dict[str, object]:
    return {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": project_id,
            "name": "Snapshot demo",
            "version": "2.0.0",
            "annotation_timestamp": "2026-08-24T10:00:00",
        },
        "artifact_root": "demo_artifacts",
        "temporal_markup": {
            "schema_version": "selector-temporal-markup-ref.v1",
            "state": "empty",
            "sidecar_schema_version": 2,
            "revision": 0,
        },
        "context": {},
        "source_images": [],
        "capture_context": {},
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
                {"id": name, "visible": True, "opacity": 1.0}
                for name in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        },
        "gui_elements": [],
        "image_features": [],
        "feature_matches": [],
        "edges": [],
        "save_profile": {},
        "timeline_selection": {},
        "regions": {},
        "metadata": {},
        "tree_modules": [],
    }
