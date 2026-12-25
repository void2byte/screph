from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from project_core import ArtifactStore, ProjectPathService
from schemas.contract_validation import contract_schema_errors
from training_experiments import (
    ModelPromotionRequest, VisionExperimentRequest, promote_candidate,
    publish_vision_experiment,
)
from tests.learning_training_fixtures import freeze_synthetic_dataset
from training_experiments.model_checkpoint_contract import (
    CANDIDATE_FORMAT,
    checkpoint_format_for,
)
from training_experiments.model_application import (
    ModelApplicationProfileValues,
    load_model_application_profile,
    update_model_application_profile,
)
from training_experiments.model_deployment import (
    MODEL_DEPLOYMENT_SCHEMA_RESOURCE,
    MODEL_DEPLOYMENT_INDEX_FORMAT,
    MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE,
    ModelDeploymentError,
    materialize_active_model_deployments,
    _validate_deployment_index_semantics,
)
from training_experiments.model_promotion import load_promoted_model_catalog
from training_experiments.training_output_verification import (
    write_training_output_verification,
)
from utils.app_paths import get_runtime_file


def _write_model_asset_ownership(
    workspace: Path,
    *,
    project_id: str,
) -> Path:
    path = workspace / "screph-model-assets.json"
    path.write_text(
        json.dumps(
            {
                "format": "screph.model-asset-ownership.v1",
                "project_id": project_id,
                "assets": [
                    {
                        "path": "assets/old-model.pt",
                        "source_resource_id": "res_" + "1" * 24,
                        "sha256_bytes": "sha256:" + "2" * 64,
                        "size_bytes": 3,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def _promote_model(
    artifact_root: Path,
    *,
    task_ref: str = "classification.single_label.v1",
    architecture: str = "mobilenet_v3_small",
    checkpoint_bytes: bytes = b"state-dict-checkpoint",
):
    torch = pytest.importorskip("torch")
    artifact_root.mkdir(parents=True)
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    dataset, _summary = freeze_synthetic_dataset(
        artifact_root.parent, artifacts, token="delivery", task_ref=task_ref,
    )
    work_dir = artifact_root.parent / "model-delivery-work"
    work_dir.mkdir()
    base_path = work_dir / "initial-state.pt"
    base_path.write_bytes(b"initial-state")
    experiment = publish_vision_experiment(VisionExperimentRequest(
        task_ref=task_ref, artifact_root=str(artifacts.root_dir),
        run_token="demo", run_id="run:model-delivery",
        dataset_version_ref=dataset.version_ref, dataset_version_digest=dataset.version_digest,
        training_view_ref=dataset.training_view_ref, training_view_digest=dataset.training_view_digest,
        split_ref=dataset.split_ref, split_digest=dataset.split_digest,
        architecture=architecture, pretrained=False, base_checkpoint_path=str(base_path),
        torch_version="2.7.0+cpu", backend_ref="backend:torchvision", backend_version="0.22.0+cpu",
        python_version="3.12.10", resolved_device="cpu", upstream_weights_digest=None,
        upstream_weights_filename=None, epochs=2, batch_size=2, learning_rate=.001,
        image_size=224, seed=11, augmentation=False,
    ))
    try:
        source_payload = torch.load(
            io.BytesIO(checkpoint_bytes),
            map_location="cpu",
            weights_only=True,
        )
    except Exception:
        source_payload = None
    state_dict = (
        source_payload["state_dict"]
        if isinstance(source_payload, dict)
        and isinstance(source_payload.get("state_dict"), dict)
        else {"weight": torch.ones(2, 2)}
    )
    class_ids = ["class:cat", "class:dog"]
    class_names = ["Cat", "Dog"]
    checkpoint_path = work_dir / "best-model.pt"
    torch.save(
        {
            "format": checkpoint_format_for(task_ref, "backend:torchvision"),
            "backend_ref": "backend:torchvision",
            "backend_version": "0.22.0+cpu",
            "architecture": architecture,
            "class_ids": class_ids,
            "class_names": class_names,
            "image_size": 224,
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "state_dict": state_dict,
        },
        checkpoint_path,
    )
    task_metrics = {
        "classification.single_label.v1": {
            "accuracy": 0.9,
            "macro_f1": 0.88,
            "validation_loss": 0.3,
        },
        "detection.axis_aligned_boxes.v1": {
            "map50": 0.8,
            "map50_95": 0.6,
            "precision": 0.85,
            "recall": 0.75,
        },
        "segmentation.instance_masks.v1": {
            "mask_map50": 0.8,
            "mask_map50_95": 0.6,
            "mask_precision": 0.85,
            "mask_recall": 0.75,
        },
    }[task_ref]
    metrics_payload = {
        "task_ref": task_ref,
        "backend_ref": "backend:torchvision",
        "backend_version": "0.22.0+cpu",
        "epoch": 2,
        "training_sample_count": 4,
        "validation_sample_count": 2,
        "train_loss": 0.25,
        **task_metrics,
        "class_names": class_names,
        "device": "cpu",
        "python_version": "3.12.10",
        "torch_version": "2.7.0+cpu",
        "torchvision_version": "0.22.0+cpu",
        "errors": [],
    }
    metrics_path = work_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(metrics_payload, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    receipt_path = write_training_output_verification(
        torch_module=torch,
        spec={
            "architecture": architecture,
            "class_ids": class_ids,
            "class_names": class_names,
            "image_size": 224,
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
        },
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref=task_ref,
        backend_ref="backend:torchvision",
        backend_version="0.22.0+cpu",
        expected_state_dict=state_dict,
        training_sample_count=4,
        validation_sample_count=2,
    )
    checkpoint = artifacts.write_file(
        "experiments/runs/demo/best-model.pt",
        checkpoint_path,
        file_ext="pt",
        producer="test.model_delivery",
    )
    metrics = artifacts.write_file(
        "experiments/runs/demo/metrics.json",
        metrics_path,
        file_ext="json",
        producer="test.model_delivery",
    )
    candidate = artifacts.write_json(
        "experiments/runs/demo/candidate-model.json",
        {
            "format": CANDIDATE_FORMAT,
            "run_id": "run:model-delivery",
            "task_ref": task_ref,
            "architecture": architecture,
            "backend_ref": "backend:torchvision",
            "backend_version": "0.22.0+cpu",
            "pretrained": False,
            "recipe": {
                "epochs": 2,
                "batch_size": 2,
                "learning_rate": 0.001,
                "image_size": 224,
                "seed": 11,
                "augmentation": False,
                "requested_device": "cpu",
            },
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "base_model_ref": experiment.base_model_ref,
            "base_model_digest": experiment.base_model_digest,
            "dataset_version_ref": dataset.version_ref,
            "dataset_version_digest": dataset.version_digest,
            "checkpoint_ref": checkpoint.artifact_ref,
            "checkpoint_digest": checkpoint.content_sha256,
            "metrics_ref": metrics.artifact_ref,
            "metrics_digest": metrics.content_sha256,
            "output_verification": json.loads(
                receipt_path.read_text(encoding="utf-8")
            ),
            "execution": {
                "executor": "local",
                "world_size": 1,
                "batch_size_semantics": "per_worker",
                "per_worker_batch_size": 2,
                "effective_global_batch_size": 2,
            },
            "class_ids": class_ids,
            "class_names": class_names,
            "created_at": "2026-08-26T12:00:00Z",
        },
        producer="test.model_delivery",
    )
    promoted = promote_candidate(
        ModelPromotionRequest(
            artifact_root=str(artifact_root),
            candidate_manifest_ref=candidate.artifact_ref,
            candidate_manifest_digest=candidate.content_sha256,
            name="Quality gate",
            model_description="Classifies whether a photographed part may continue.",
            intended_use="Decide whether a photographed part can continue.",
            confidence_threshold=0.7,
            note="Show uncertain cases to the operator.",
        )
    )
    return artifacts, promoted


def _enable_for_final_program(artifacts: ArtifactStore, promoted):
    current = load_model_application_profile(
        artifact_root=artifacts.root_dir,
        model_id=promoted.model_id,
        task_ref=promoted.task_ref,
        model_manifest_ref=promoted.manifest_ref,
        model_manifest_digest=promoted.manifest_digest,
    )
    assert current is not None
    unchanged = update_model_application_profile(
        artifact_root=artifacts.root_dir,
        current=current,
        values=current.values,
    )
    assert unchanged is current
    assert unchanged.revision == 1
    return update_model_application_profile(
        artifact_root=artifacts.root_dir,
        current=current,
        values=ModelApplicationProfileValues(
            include_in_final_program=True,
            model_description="",
            program_role="",
            input_source="ROI детали из кадра промышленной камеры.",
            output_usage=(
                "Показать класс и уверенность; при Defect остановить упаковку."
            ),
            uncertainty_policy="Ниже порога запросить решение оператора.",
            execution_constraints="Работать офлайн на CPU.",
            agent_notes="Решение оператора важнее результата модели.",
        ),
    )


def test_model_role_is_optional_and_deployment_object_is_self_contained(
    tmp_path: Path,
) -> None:
    artifacts, promoted = _promote_model(tmp_path / "artifacts")
    destination = tmp_path / "deployment-cache"

    assert promoted.include_in_final_program is False
    assert (
        materialize_active_model_deployments(
            artifact_root=artifacts.root_dir,
            destination_root=destination,
            project_id=str(uuid4()),
        )
        is None
    )
    assert not destination.exists()

    profile = _enable_for_final_program(artifacts, promoted)
    assert profile.revision == 2
    catalog = load_promoted_model_catalog(
        artifacts.root_dir,
        task_ref="classification.single_label.v1",
    )
    assert catalog.models[0].include_in_final_program is True

    project_id = str(uuid4())
    result = materialize_active_model_deployments(
        artifact_root=artifacts.root_dir,
        destination_root=destination,
        project_id=project_id,
    )
    assert result is not None
    index = json.loads(result.index_bytes)
    assert index["format"] == MODEL_DEPLOYMENT_INDEX_FORMAT
    assert index["project_id"] == project_id
    assert index["models"][0]["application"]["program_role"] == ""
    assert index["models"][0]["application"]["model_description"] == ""
    deployment = json.loads(result.models[0].deployment_path.read_text("utf-8"))
    assert deployment["runtime"]["checkpoint_loading"]["weights_only"] is True
    assert deployment["runtime"]["architecture"] == "mobilenet_v3_small"
    assert deployment["runtime"]["model_construction"]["head_replacements"][0][
        "out_features"
    ] == 2
    assert deployment["runtime"]["preprocessing"]["operations"][0][
        "size_hw"
    ] == [224, 224]
    assert deployment["runtime"]["output_contract"]["top_k"] == 2
    assert deployment["runtime"]["recorded_training_runtime"] == {
        "device": "cpu",
        "python_version": "3.12.10",
        "torch_version": "2.7.0+cpu",
        "backend_ref": "backend:torchvision",
        "backend_version": "0.22.0+cpu",
    }
    assert {item["path"] for item in deployment["files"]} == {
        "candidate-model.json",
        "evaluation-evidence.json",
        "model-card.json",
        "model.pt",
        "promoted-manifest.json",
    }
    assert deployment["provenance"]["validation_metrics_digest"] == (
        artifacts.current_digest("experiments/runs/demo/metrics.json")
    )
    assert result.models[0].checkpoint_path.read_bytes() == artifacts.resolve_ref(
        promoted.checkpoint_ref
    ).read_bytes()

    malformed_runtime = json.loads(
        result.models[0].deployment_path.read_text("utf-8")
    )
    malformed_runtime["runtime"]["recorded_training_runtime"]["device"] = 123
    malformed_runtime["runtime"]["unexpected"] = "accepted-before-hardening"
    assert contract_schema_errors(
        MODEL_DEPLOYMENT_SCHEMA_RESOURCE,
        malformed_runtime,
    )

    duplicate_task_index = json.loads(result.index_bytes)
    duplicate = dict(duplicate_task_index["models"][0])
    duplicate["model_id"] = "model:another"
    duplicate["application_profile_ref"] = "profiles/another.json"
    duplicate["deployment_ref"] = "objects/another/deployment.json"
    duplicate["checkpoint_ref"] = "objects/another/model.pt"
    duplicate_task_index["models"].append(duplicate)
    duplicate_task_index["model_count"] = 2
    with pytest.raises(ModelDeploymentError, match="duplicate task slots"):
        _validate_deployment_index_semantics(duplicate_task_index)


def test_classification_deployment_roundtrips_a_real_torchvision_checkpoint(
    tmp_path: Path,
) -> None:
    torch = pytest.importorskip("torch")
    torchvision = pytest.importorskip("torchvision")
    source_model = torchvision.models.mobilenet_v3_small(weights=None)
    source_model.classifier[3] = torch.nn.Linear(
        source_model.classifier[3].in_features,
        2,
    )
    buffer = io.BytesIO()
    torch.save({"state_dict": source_model.state_dict()}, buffer)
    artifacts, promoted = _promote_model(
        tmp_path / "artifacts",
        checkpoint_bytes=buffer.getvalue(),
    )
    _enable_for_final_program(artifacts, promoted)
    result = materialize_active_model_deployments(
        artifact_root=artifacts.root_dir,
        destination_root=tmp_path / "deployment",
        project_id=str(uuid4()),
    )
    assert result is not None
    deployed = result.models[0]
    payload = torch.load(
        deployed.checkpoint_path,
        map_location="cpu",
        weights_only=True,
    )
    restored = torchvision.models.mobilenet_v3_small(weights=None)
    restored.classifier[3] = torch.nn.Linear(
        restored.classifier[3].in_features,
        2,
    )
    restored.load_state_dict(payload["state_dict"], strict=True)
    assert torch.equal(
        restored.classifier[3].weight,
        source_model.classifier[3].weight,
    )


def test_missing_model_profile_is_an_integrity_error_not_an_implicit_opt_out(
    tmp_path: Path,
) -> None:
    artifacts, promoted = _promote_model(tmp_path / "artifacts")
    artifacts.resolve_ref(promoted.application_profile_ref).unlink()

    with pytest.raises(RuntimeError, match="application profile is missing"):
        materialize_active_model_deployments(
            artifact_root=artifacts.root_dir,
            destination_root=tmp_path / "deployment-cache",
            project_id=str(uuid4()),
        )


def test_model_deployment_refuses_a_symlink_destination_root(tmp_path: Path) -> None:
    artifacts, promoted = _promote_model(tmp_path / "artifacts")
    _enable_for_final_program(artifacts, promoted)
    external = tmp_path / "external"
    external.mkdir()
    destination = tmp_path / "models-link"
    try:
        destination.symlink_to(external, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Directory symlinks are unavailable: {error}")

    with pytest.raises(ModelDeploymentError, match="regular directory"):
        materialize_active_model_deployments(
            artifact_root=artifacts.root_dir,
            destination_root=destination,
            project_id=str(uuid4()),
        )
    assert tuple(external.iterdir()) == ()


def test_cached_deployment_rejects_a_changed_runtime_contract(tmp_path: Path) -> None:
    artifacts, promoted = _promote_model(tmp_path / "artifacts")
    _enable_for_final_program(artifacts, promoted)
    destination = tmp_path / "deployment-cache"
    first = materialize_active_model_deployments(
        artifact_root=artifacts.root_dir,
        destination_root=destination,
        project_id=str(uuid4()),
    )
    assert first is not None
    deployment_path = first.models[0].deployment_path
    changed = json.loads(deployment_path.read_text("utf-8"))
    changed["runtime"]["preprocessing"]["operations"][0]["size_hw"] = [96, 96]
    deployment_path.write_text(json.dumps(changed), encoding="utf-8")

    with pytest.raises(ModelDeploymentError, match="document changed"):
        materialize_active_model_deployments(
            artifact_root=artifacts.root_dir,
            destination_root=destination,
            project_id=str(uuid4()),
        )


def test_cached_deployment_rejects_an_unrecorded_file(tmp_path: Path) -> None:
    artifacts, promoted = _promote_model(tmp_path / "artifacts")
    _enable_for_final_program(artifacts, promoted)
    destination = tmp_path / "deployment-cache"
    first = materialize_active_model_deployments(
        artifact_root=artifacts.root_dir,
        destination_root=destination,
        project_id=str(uuid4()),
    )
    assert first is not None
    (first.models[0].directory / "unrecorded.bin").write_bytes(b"not in deployment")

    with pytest.raises(ModelDeploymentError, match="file set changed"):
        materialize_active_model_deployments(
            artifact_root=artifacts.root_dir,
            destination_root=destination,
            project_id=str(uuid4()),
        )


def test_model_projection_prunes_unreferenced_hash_objects(tmp_path: Path) -> None:
    artifacts, promoted = _promote_model(tmp_path / "artifacts")
    _enable_for_final_program(artifacts, promoted)
    destination = tmp_path / "deployment-cache"
    first = materialize_active_model_deployments(
        artifact_root=artifacts.root_dir,
        destination_root=destination,
        project_id=str(uuid4()),
    )
    assert first is not None
    stale = destination / "objects" / ("f" * 64)
    stale.mkdir()
    (stale / "old-model.pt").write_bytes(b"stale")

    second = materialize_active_model_deployments(
        artifact_root=artifacts.root_dir,
        destination_root=destination,
        project_id=str(uuid4()),
    )
    assert second is not None
    assert not stale.exists()
    assert second.models[0].checkpoint_path.is_file()


@pytest.mark.parametrize(
    ("task_ref", "architecture", "expected_factory", "expects_mask"),
    (
        (
            "detection.axis_aligned_boxes.v1",
            "fasterrcnn_mobilenet_v3_large_320_fpn",
            (
                "torchvision.models.detection."
                "fasterrcnn_mobilenet_v3_large_320_fpn"
            ),
            False,
        ),
        (
            "segmentation.instance_masks.v1",
            "maskrcnn_resnet50_fpn",
            "torchvision.models.detection.maskrcnn_resnet50_fpn",
            True,
        ),
    ),
)
def test_detection_family_deployment_records_exact_runtime_semantics(
    tmp_path: Path,
    task_ref: str,
    architecture: str,
    expected_factory: str,
    expects_mask: bool,
) -> None:
    artifacts, promoted = _promote_model(
        tmp_path / "artifacts",
        task_ref=task_ref,
        architecture=architecture,
    )
    _enable_for_final_program(artifacts, promoted)
    result = materialize_active_model_deployments(
        artifact_root=artifacts.root_dir,
        destination_root=tmp_path / "deployment-cache",
        project_id=str(uuid4()),
    )
    assert result is not None
    deployment = json.loads(result.models[0].deployment_path.read_text("utf-8"))
    runtime = deployment["runtime"]
    assert runtime["model_construction"]["factory"] == expected_factory
    assert runtime["model_construction"]["factory_kwargs"]["min_size"] == 224
    assert runtime["preprocessing"]["model_internal_transform"] == {
        "implementation": (
            "torchvision.models.detection.GeneralizedRCNNTransform"
        ),
        "max_size": 224,
        "mean": [0.485, 0.456, 0.406],
        "min_size": 224,
        "postprocess_outputs_to_source_image_pixels": True,
        "preserve_aspect_ratio": True,
        "size_divisible": 32,
        "std": [0.229, 0.224, 0.225],
    }
    fields = runtime["output_contract"]["prediction_fields"]
    assert fields["bbox"]["format"] == "xywh"
    assert ("mask" in fields) is expects_mask


def test_agent_delivery_materializes_only_explicit_model_intent(
    tmp_path: Path,
    tmp_path_factory,
    monkeypatch,
) -> None:
    # Keep the managed-project prefix short enough for legacy Win32 APIs used
    # by existing ArtifactStore readers in this integration test.
    runtime_root = tmp_path_factory.mktemp("mlrt")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(runtime_root))
    project_id = str(uuid4())
    artifact_root = (
        runtime_root
        / "projects"
        / f"project-{project_id}"
        / "learning"
        / "artifacts"
    )
    artifacts, promoted = _promote_model(artifact_root)
    profile = _enable_for_final_program(artifacts, promoted)
    from tests.test_agent_handoff_v2 import _canonical_payload, _write_project
    project_payload = _canonical_payload()
    project_payload["project_info"]["project_id"] = project_id
    canonical = _write_project(tmp_path, project_payload)
    workspace = tmp_path / "generated-project"
    legacy_user_file = workspace / ".screph" / "models" / "user-owned.txt"
    legacy_user_file.parent.mkdir(parents=True)
    legacy_user_file.write_text("keep", encoding="utf-8")

    from ide_interaction.agent_handoff_v2.model_delivery import (
        MODEL_DELIVERY_INDEX_FORMAT,
        build_active_model_delivery_resources,
    )

    resources = build_active_model_delivery_resources(
        workspace=workspace,
        canonical_project_path=canonical,
    )
    model_cache = (
        ProjectPathService(get_runtime_file()).managed_projects_root
        / ".mc"
        / UUID(project_id).hex[:16]
    )
    assert not model_cache.exists()
    assert not (model_cache.parent.parent / ".fmc").exists()
    index_resource = next(
        resource
        for resource in resources
        if resource.semantic_role == MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE
    )
    assert index_resource.availability == "startup"
    index = json.loads(index_resource.data)
    assert index["format"] == MODEL_DELIVERY_INDEX_FORMAT
    assert index["integration_ownership"]["previous_manifest_sha256"] is None
    assert index["integration_ownership"]["previous_manifest_resource_id"] is None
    model_entry = index["models"][0]
    assert "checkpoint_ref" not in model_entry
    checkpoint_resource = next(
        resource
        for resource in resources
        if resource.resource_id == model_entry["checkpoint_resource_id"]
    )
    assert checkpoint_resource.source_path is not None
    assert checkpoint_resource.source_path == artifacts.resolve_ref(promoted.checkpoint_ref)
    assert checkpoint_resource.source_path.read_bytes() == artifacts.resolve_ref(
        promoted.checkpoint_ref
    ).read_bytes()
    assert legacy_user_file.read_text(encoding="utf-8") == "keep"

    from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
    from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from ide_interaction.agent_handoff_v2.errors import ResourceHashMismatchError
    from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator, WritePolicyViolation

    deliveries = {}
    for copy_models in (False, True):
        prepared = prepare_agent_handoff(
            workspace=workspace, canonical_project_path=canonical,
            adapter_profile_id="screph_code", objective="Integrate the selected model",
            control_store=ControlStore(tmp_path / "model-handoff.db"),
            project_file_policy={"copy_categories": ["models"] if copy_models else []},
        )
        selected_path = prepared.bundle.resource_paths("ml_model_checkpoint")[0]
        original_path = artifacts.resolve_ref(promoted.checkpoint_ref)
        assert (selected_path == original_path) is not copy_models
        assert selected_path.read_bytes() == original_path.read_bytes()
        policy = WritePolicyEvaluator.from_payload(
            workspace_root=workspace, write_policy=prepared.intent.task.write_policy,
        )
        assert policy.resolve_read_file(selected_path) == selected_path
        if copy_models:
            policy.assert_write_allowed(raw_path=selected_path, resolved_path=selected_path)
        else:
            with pytest.raises(WritePolicyViolation):
                policy.assert_write_allowed(raw_path=selected_path, resolved_path=selected_path)
        assert not model_cache.exists()
        assert not (model_cache.parent.parent / ".fmc").exists()
        deliveries[copy_models] = prepared

    from ide_interaction.agent_handoff_v2.model_delivery import (
        _delivery_index_bytes,
    )

    broken_linkage = json.loads(json.dumps(index))
    broken_linkage["models"][0]["deployment_resource_id"] = (
        broken_linkage["models"][0]["checkpoint_resource_id"]
    )
    with pytest.raises(ValueError, match="deployment_resource_id"):
        _delivery_index_bytes(broken_linkage)

    update_model_application_profile(
        artifact_root=artifacts.root_dir,
        current=profile,
        values=ModelApplicationProfileValues(
            include_in_final_program=False,
            model_description=profile.values.model_description,
            program_role=profile.values.program_role,
            input_source=profile.values.input_source,
            output_usage=profile.values.output_usage,
            uncertainty_policy=profile.values.uncertainty_policy,
            execution_constraints=profile.values.execution_constraints,
            agent_notes=profile.values.agent_notes,
        ),
    )
    ownership_manifest = _write_model_asset_ownership(
        workspace,
        project_id=project_id,
    )
    reconciliation = build_active_model_delivery_resources(
        workspace=workspace,
        canonical_project_path=canonical,
    )
    assert len(reconciliation) == 2
    reconciliation_resource = next(
        item
        for item in reconciliation
        if item.semantic_role == MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE
    )
    ownership_resource = next(
        item
        for item in reconciliation
        if item.semantic_role == "ml_model_asset_ownership"
    )
    reconciliation_index = json.loads(reconciliation_resource.data)
    assert reconciliation_index["model_count"] == 0
    assert reconciliation_index["reconciliation"].startswith("remove_assets")
    assert reconciliation_index["integration_ownership"][
        "previous_manifest_sha256"
    ] == "sha256:" + hashlib.sha256(ownership_manifest.read_bytes()).hexdigest()
    assert reconciliation_index["integration_ownership"][
        "previous_manifest_resource_id"
    ] == ownership_resource.resource_id
    assert ownership_resource.data == ownership_manifest.read_bytes()
    assert legacy_user_file.read_text(encoding="utf-8") == "keep"
    assert not model_cache.exists()

    # A copied delivery stays independent; an admitted originals context must
    # reject a subsequently corrupted promoted input rather than hiding it.
    original_path.write_bytes(b"x" * original_path.stat().st_size)
    with pytest.raises(ResourceHashMismatchError):
        load_and_validate_delivery_bundle(
            transport_path=deliveries[False].bundle.transport_path, workspace=workspace,
        )
    load_and_validate_delivery_bundle(
        transport_path=deliveries[True].bundle.transport_path, workspace=workspace,
    )
    assert deliveries[True].bundle.resource_paths("ml_model_checkpoint")[0].read_bytes() != original_path.read_bytes()


def test_frozen_project_without_selected_models_emits_asset_reconciliation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "runtime"))
    project_id = str(uuid4())
    snapshot = tmp_path / "snapshot"
    artifacts = snapshot / "artifacts"
    artifacts.mkdir(parents=True)
    canonical = snapshot / "project.json"
    canonical.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "project_info": {"project_id": project_id},
                "artifact_root": "artifacts",
                "modules": [],
            }
        ),
        encoding="utf-8",
    )
    project_digest = "sha256:" + hashlib.sha256(canonical.read_bytes()).hexdigest()
    (snapshot / "snapshot-manifest.json").write_text(
        json.dumps(
            {
                "project_id": project_id,
                "project": {"content_sha256": project_digest},
                "artifacts": [],
            }
        ),
        encoding="utf-8",
    )
    workspace = tmp_path / "agent-workspace"
    workspace.mkdir()
    _write_model_asset_ownership(
        workspace,
        project_id=project_id,
    )

    from ide_interaction.agent_handoff_v2.model_delivery import (
        build_active_model_delivery_resources,
    )

    resources = build_active_model_delivery_resources(
        workspace=workspace,
        canonical_project_path=canonical,
    )

    assert len(resources) == 2
    index_resource = next(
        item
        for item in resources
        if item.semantic_role == MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE
    )
    ownership_resource = next(
        item
        for item in resources
        if item.semantic_role == "ml_model_asset_ownership"
    )
    index = json.loads(index_resource.data)
    assert index["model_count"] == 0
    assert index["reconciliation"] == "remove_assets_recorded_by_agent_manifest"
    assert index["integration_ownership"][
        "previous_manifest_resource_id"
    ] == ownership_resource.resource_id


def test_dataset_relation_resolves_opt_in_and_survives_frozen_handoff(tmp_path, tmp_path_factory, monkeypatch):
    import shutil
    from ide_interaction.agent_handoff_v2.model_delivery import build_active_model_delivery_resources
    from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT, DATASET_MODEL_RELATION_FORMAT

    runtime_root = tmp_path_factory.mktemp("dsrt")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(runtime_root))
    project_id = str(uuid4())
    artifact_root = runtime_root / "projects" / f"project-{project_id}" / "learning" / "artifacts"
    artifacts, promoted = _promote_model(artifact_root)
    payload = {"project_info": {"project_id": project_id}, "edges": [{
        "id": "dataset-relation", "edge_type": "dataset_model",
        "source": {"kind": "element", "id": "1"}, "target": {"kind": "element", "id": "2"},
        "properties": {"dataset_model": {
            "format": DATASET_MODEL_RELATION_FORMAT, "model_selection": "active_for_dataset",
            "endpoints": {"target": {"format": DATASET_BINDING_FORMAT, "dataset_id": "dataset:version-test",
                "task_ref": promoted.task_ref, "name": "Demo"}},
        }},
    }]}
    canonical = tmp_path / "project.json"
    canonical.write_text(json.dumps(payload), encoding="utf-8")
    workspace = tmp_path / "workspace"

    def resolution(path):
        resources = build_active_model_delivery_resources(workspace=workspace, canonical_project_path=path)
        relation_index = next(item for item in resources if item.semantic_role == "dataset_model_relation_index")
        return json.loads(relation_index.data)["relations"][0]["target"]["resolution"], resources

    before, resources = resolution(canonical)
    assert before["status"] == "model_not_enabled"
    assert not any(item.semantic_role == "ml_model_checkpoint" for item in resources)
    _enable_for_final_program(artifacts, promoted)
    selected, resources = resolution(canonical)
    assert selected["status"] == "model_selected" and selected["model_id"] == promoted.model_id
    assert any(item.semantic_role == "ml_model_checkpoint" for item in resources)

    frozen = tmp_path / "snapshot"
    shutil.copytree(artifact_root, frozen / "artifacts")
    frozen_artifacts = ArtifactStore((frozen / "artifacts").resolve())
    project_record = frozen_artifacts.write_json("snapshot/selector/project.json", payload, producer="test.dataset_relations")
    markup = frozen_artifacts.write_json("snapshot/selector/markup.json", {
        "project_ref": project_record.artifact_ref, "project_digest": project_record.content_sha256,
    }, producer="test.dataset_relations")
    from training_experiments.project_catalog import EXPERIMENT_CATALOG_SCHEMA_URI
    model = load_promoted_model_catalog(artifact_root, task_ref=promoted.task_ref).models[0]
    catalog_payload = {
        "$schema": EXPERIMENT_CATALOG_SCHEMA_URI, "json_role": "experiment_catalog",
        "schema_version": "1.0.0", "canonical_profile": "screph.canonical-json.v1",
        "catalog_id": "experiment-catalog:test", "project_id": project_id, "revision": 1,
        "parent_catalog_ref": None, "parent_catalog_digest": None, "runs": [], "evaluations": [],
        "created_at": "2026-09-09T00:00:00Z",
        "models": [{key: getattr(model, key) for key in (
            "model_id", "name", "task_ref", "evaluation_status", "manifest_ref", "manifest_digest",
            "application_profile_ref", "application_profile_digest", "include_in_final_program",
        )}],
        "active_models": [{"task_ref": model.task_ref, "model_id": model.model_id,
            "pointer_ref": "models/active-classification.json",
            "pointer_digest": artifacts.current_digest("models/active-classification.json")}],
    }
    catalog = frozen_artifacts.write_json("snapshot/experiments/catalog.json", catalog_payload, producer="test.dataset_relations")
    frozen_project = frozen / "project.json"
    frozen_project.write_text(json.dumps({
        "schema_version": "1.0.0", "project_id": project_id, "artifact_root": "artifacts",
        "modules": [{"module_id": module_id, "artifact_ref": record.artifact_ref,
                     "content_sha256": record.content_sha256}
                    for module_id, record in (("selector.markup", markup), ("experiments.catalog", catalog))],
    }), encoding="utf-8")
    inventory = [{"artifact_ref": path.relative_to(frozen_artifacts.root_dir).as_posix(),
                  "snapshot_path": "artifacts/" + path.relative_to(frozen_artifacts.root_dir).as_posix(),
                  "content_sha256": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
                  "size_bytes": path.stat().st_size}
                 for path in frozen_artifacts.root_dir.rglob("*") if path.is_file()]
    (frozen / "snapshot-manifest.json").write_text(json.dumps({
        "project_id": project_id, "project": {"content_sha256": "sha256:" + hashlib.sha256(frozen_project.read_bytes()).hexdigest()},
        "artifacts": inventory,
    }), encoding="utf-8")
    frozen_selected, frozen_resources = resolution(frozen_project)
    assert frozen_selected == selected
    assert any(item.semantic_role == "ml_model_checkpoint" for item in frozen_resources)


def test_agent_delivery_rejects_an_unowned_cleanup_manifest(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "runtime"))
    project_id = str(uuid4())
    canonical = tmp_path / "project.json"
    canonical.write_text(
        json.dumps({"project_info": {"project_id": project_id}}),
        encoding="utf-8",
    )
    workspace = tmp_path / "agent-workspace"
    workspace.mkdir()
    (workspace / "screph-model-assets.json").write_text(
        json.dumps({"files": ["user-data/important.bin"]}),
        encoding="utf-8",
    )

    from ide_interaction.agent_handoff_v2.model_delivery import (
        build_active_model_delivery_resources,
    )

    with pytest.raises(ValueError, match="ownership manifest is invalid"):
        build_active_model_delivery_resources(
            workspace=workspace,
            canonical_project_path=canonical,
        )


def test_agent_delivery_never_deletes_an_unowned_internal_cache_slot(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "runtime"))
    project_id = str(uuid4())
    canonical = tmp_path / "project.json"
    canonical.write_text(
        json.dumps({"project_info": {"project_id": project_id}}),
        encoding="utf-8",
    )
    cache = (
        ProjectPathService(get_runtime_file()).managed_projects_root
        / ".mc"
        / UUID(project_id).hex[:16]
    )
    cache.mkdir(parents=True)
    foreign = cache / "foreign.txt"
    foreign.write_text("keep", encoding="utf-8")

    from ide_interaction.agent_handoff_v2.model_delivery import (
        build_active_model_delivery_resources,
    )

    assert build_active_model_delivery_resources(
        workspace=tmp_path / "agent-workspace",
        canonical_project_path=canonical,
    ) == ()
    assert foreign.read_text(encoding="utf-8") == "keep"
