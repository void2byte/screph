from dataclasses import replace

import pytest

from project_core import ArtifactStore
from training_experiments.final_evaluation import (
    FinalEvaluationError,
    FrozenFinalEvaluation,
    load_final_evaluation_result,
    publish_final_evaluation_result,
)


@pytest.fixture
def evaluation(tmp_path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    dependency = artifacts.write_json("fixture.json", {}, producer="test")
    identity = {
        "evaluation_id": "evaluation:test",
        "source_run_id": "run:test",
        "task_ref": "classification.single_label.v1",
        "candidate_manifest_ref": dependency.artifact_ref,
        "candidate_manifest_digest": dependency.content_sha256,
        "dataset_version_ref": dependency.artifact_ref,
        "dataset_version_digest": dependency.content_sha256,
        "test_view_ref": dependency.artifact_ref,
        "test_view_digest": dependency.content_sha256,
        "test_sample_count": 2,
    }
    spec = artifacts.write_json(
        "evaluation-spec.json",
        {
            **identity,
            "format": "screph.image-final-evaluation-spec.v1",
            "purpose": "final_test",
            "device": "cpu",
            "metric_protocol_ref": "metric-protocol:classification-v1",
            "metric_protocol_version": "1",
            "primary_metric_ref": "metric:accuracy",
        },
        producer="test",
    )
    frozen = FrozenFinalEvaluation(
        **identity,
        evaluation_token="test",
        spec_ref=spec.artifact_ref,
        spec_digest=spec.content_sha256,
        exposure_ref=dependency.artifact_ref,
        exposure_digest=dependency.content_sha256,
    )
    worker = {
        "format": "screph.image-final-evaluation-worker-result.v1",
        "evaluation_id": frozen.evaluation_id,
        "task_ref": frozen.task_ref,
        "test_sample_count": 2,
        "metrics": {"accuracy": 0.5},
        "errors": [],
        "device": "cpu",
    }
    return artifacts, frozen, worker


@pytest.mark.parametrize(
    "changes",
    [
        {"metrics": {}},
        {"metrics": {"accuracy": True}},
        {"metrics": {"accuracy": "0.5"}},
        {"metrics": {"accuracy": 1.5}},
        {"test_sample_count": 2.9},
        {"device": "auto"},
        {"device": "cuda"},
    ],
)
def test_invalid_worker_evidence_cannot_publish_completed_evaluation(
    evaluation, changes
):
    artifacts, frozen, worker = evaluation
    with pytest.raises(FinalEvaluationError):
        publish_final_evaluation_result(
            frozen, {**worker, **changes}, artifact_root=artifacts.root_dir
        )
    assert artifacts.current_digest("evaluations/runs/test/result.json") is None


def test_evaluation_reader_rejects_metrics_from_another_evaluation(evaluation):
    artifacts, frozen, worker = evaluation
    first = publish_final_evaluation_result(
        frozen, worker, artifact_root=artifacts.root_dir
    )
    second_spec = artifacts.load_json(frozen.spec_ref)
    second_spec["evaluation_id"] = "evaluation:other"
    second_spec_record = artifacts.write_json(
        "other-spec.json", second_spec, producer="test"
    )
    second_frozen = replace(
        frozen,
        evaluation_id="evaluation:other",
        evaluation_token="other",
        spec_ref=second_spec_record.artifact_ref,
        spec_digest=second_spec_record.content_sha256,
    )
    second = publish_final_evaluation_result(
        second_frozen,
        {**worker, "evaluation_id": second_frozen.evaluation_id},
        artifact_root=artifacts.root_dir,
    )
    manifest = artifacts.load_json(first.result_ref)
    manifest.update(
        metrics_ref=second.metrics_ref, metrics_digest=second.metrics_digest
    )
    mixed = artifacts.write_json("mixed-result.json", manifest, producer="test")
    with pytest.raises(FinalEvaluationError):
        load_final_evaluation_result(
            artifacts.root_dir,
            result_ref=mixed.artifact_ref,
            result_digest=mixed.content_sha256,
        )


def test_evaluation_cannot_be_reassigned_to_another_source_run(evaluation):
    artifacts, frozen, worker = evaluation
    result = publish_final_evaluation_result(
        frozen, worker, artifact_root=artifacts.root_dir
    )
    manifest = artifacts.load_json(result.result_ref)
    manifest["source_run_id"] = "run:other"
    changed = artifacts.write_json("changed-result.json", manifest, producer="test")
    with pytest.raises(FinalEvaluationError, match="frozen spec"):
        load_final_evaluation_result(
            artifacts.root_dir,
            result_ref=changed.artifact_ref,
            result_digest=changed.content_sha256,
        )
