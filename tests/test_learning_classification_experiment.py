from __future__ import annotations

import json
from pathlib import Path

from training_experiments import (
    VisionExperimentRequest,
    experiment_spec_errors,
    publish_vision_experiment,
)


def test_classification_experiment_publishes_real_base_and_evidence_refs(
    tmp_path: Path,
) -> None:
    from learning_data import ClassificationVersionRequest, freeze_classification_version
    from tests.test_learning_classification_version import _ready_draft
    store, artifacts = _ready_draft(tmp_path)
    artifact_root = artifacts.root_dir
    request = ClassificationVersionRequest(
        database_path=str(store.database_path), artifact_root=str(artifact_root),
        dataset_token="experiment-test", expected_revision=store.revision,
        validation_fraction=0.2, test_fraction=0.1, seed=42,
    )
    store.close()
    dataset = freeze_classification_version(request)
    base_checkpoint = tmp_path / "prepared-base.pt"
    base_checkpoint.write_bytes(b"real initialized parameters")

    frozen = publish_vision_experiment(
        VisionExperimentRequest(
            task_ref="classification.single_label.v1",
            artifact_root=str(artifact_root),
            run_token="classification-test",
            run_id="run:classification-test",
            dataset_version_ref=dataset.version_ref,
            dataset_version_digest=dataset.version_digest,
            training_view_ref=dataset.training_view_ref,
            training_view_digest=dataset.training_view_digest,
            split_ref=dataset.split_ref,
            split_digest=dataset.split_digest,
            architecture="mobilenet_v3_small",
            pretrained=False,
            base_checkpoint_path=str(base_checkpoint),
            torch_version="2.7.0",
            backend_ref="backend:torchvision",
            backend_version="0.22.0",
            python_version="3.12.10",
            resolved_device="cpu",
            upstream_weights_digest=None,
            upstream_weights_filename=None,
            epochs=2,
            batch_size=4,
            learning_rate=0.001,
            image_size=64,
            seed=42,
            augmentation=False,
        )
    )

    payload = json.loads(
        artifacts.resolve_ref(frozen.experiment_ref).read_text("utf-8")
    )
    assert experiment_spec_errors(payload) == ()
    assert payload["base_model"]["artifact_ref"] == frozen.base_model_ref
    assert payload["base_model"]["content_sha256"] == frozen.base_model_digest
    assert artifacts.current_digest(frozen.base_model_ref) == frozen.base_model_digest
    assert payload["training_data_view"]["materialization_ref"] == (
        dataset.training_view_ref
    )
    assert payload["resource_limits"]["device_policy"] == "cpu"
    for section, name in (
        ("base_model", "architecture"),
        ("base_model", "weights"),
    ):
        evidence = payload[section]["license_evidence"][name]
        assert artifacts.current_digest(evidence["evidence_ref"]) == (
            evidence["evidence_sha256"]
        )
