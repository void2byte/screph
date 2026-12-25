from __future__ import annotations

import inspect
from pathlib import Path
import subprocess
import sys

import pytest

from project_core import sha256_bytes
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.ray_classification_qualification import (
    FROZEN_EVALUATION_REPORT_FORMAT,
    FrozenEvaluationObservation,
    FrozenEvaluationSpec,
    RayQualificationRunnerRequest,
    compose_frozen_evaluation_report,
    decode_ray_qualification_request,
    encode_ray_qualification_request,
    read_frozen_evaluation_observation,
    read_frozen_evaluation_report,
    write_frozen_evaluation_observation,
    write_frozen_evaluation_report,
)


def _digest(seed: bytes) -> str:
    return sha256_bytes(seed)


def _observation(
    executor: str,
    world_size: int,
    *,
    validation_loss_sum: float = 1.0,
    confusion: tuple[tuple[int, ...], ...] = ((1, 0), (0, 1)),
) -> FrozenEvaluationObservation:
    plan = FrozenEvaluationSpec(
        artifact_root=str(Path.cwd().resolve()),
        dataset_version_ref="datasets/fixture/versions/v1/manifest.json",
        dataset_version_digest=_digest(b"dataset"),
        candidate_ref="experiments/runs/fixture/candidate-model.json",
        candidate_digest=_digest(b"candidate"),
        expected_validation_sample_count=2,
        loss_tolerance=0.000001,
        batch_size=2,
    )
    return FrozenEvaluationObservation(
        qualification_plan_digest=plan.qualification_plan_digest,
        dataset_version_ref="datasets/fixture/versions/v1/manifest.json",
        dataset_version_digest=_digest(b"dataset"),
        training_view_ref="datasets/fixture/versions/v1/training.jsonl",
        training_view_digest=_digest(b"view"),
        candidate_ref="experiments/runs/fixture/candidate-model.json",
        candidate_digest=_digest(b"candidate"),
        checkpoint_ref="experiments/runs/fixture/best-model.pt",
        checkpoint_digest=_digest(b"checkpoint"),
        image_size=64,
        execution=TrainingExecutionEvidence(
            executor=executor,
            world_size=world_size,
            batch_size_semantics="per_worker",
            per_worker_batch_size=2,
            effective_global_batch_size=2 * world_size,
        ),
        submission_id=(f"qualification_ray_{world_size}" if executor == "ray" else None),
        expected_validation_sample_count=2,
        loss_tolerance=plan.loss_tolerance,
        validation_sample_count=2,
        validation_loss_sum=validation_loss_sum,
        validation_loss=validation_loss_sum / 2,
        confusion_matrix=confusion,
        python_version="3.12.10",
        torch_version="2.6.0+cpu",
        torchvision_version="0.21.0+cpu",
        ray_version="2.48.0" if executor == "ray" else None,
    )


def test_qualification_runner_request_round_trips_exact_fields(tmp_path: Path) -> None:
    request = RayQualificationRunnerRequest(
        evaluation=FrozenEvaluationSpec(
            artifact_root=str(tmp_path.resolve()),
            dataset_version_ref="datasets/fixture/manifest.json",
            dataset_version_digest=_digest(b"dataset"),
            candidate_ref="experiments/runs/fixture/candidate-model.json",
            candidate_digest=_digest(b"candidate"),
            expected_validation_sample_count=2,
            loss_tolerance=0.000001,
            batch_size=8,
        ),
        output_path="/shared/qualification/ray-2.json",
        storage_path="s3://qualification/ray",
        submission_id="screph_qualification_ray_2",
        num_workers=2,
    )

    assert decode_ray_qualification_request(
        encode_ray_qualification_request(request)
    ) == request
    with pytest.raises(ValueError, match="1 or 2"):
        RayQualificationRunnerRequest(
            evaluation=request.evaluation,
            output_path=request.output_path,
            storage_path=request.storage_path,
            submission_id=request.submission_id,
            num_workers=3,
        )


def test_frozen_evaluation_report_references_evidence_without_copying_metrics(
    tmp_path: Path,
) -> None:
    local = _observation("local", 1)
    ray_one = _observation("ray", 1, validation_loss_sum=1.000001)
    ray_two = _observation("ray", 2, validation_loss_sum=0.999999)
    local_path = tmp_path / "local.json"
    ray_one_path = tmp_path / "ray-one.json"
    ray_two_path = tmp_path / "ray-two.json"
    write_frozen_evaluation_observation(local_path, local)
    write_frozen_evaluation_observation(ray_one_path, ray_one)
    write_frozen_evaluation_observation(ray_two_path, ray_two)

    report = compose_frozen_evaluation_report(
        local_path=local_path,
        ray_one_path=ray_one_path,
        ray_two_path=ray_two_path,
    )

    assert report["format"] == FROZEN_EVALUATION_REPORT_FORMAT
    assert report["status"] == "parity_passed"
    assert report["scope"] == "frozen_evaluation_parity_only"
    assert report["baseline"]["confusion_matrix"] == [[1, 0], [0, 1]]
    assert all("confusion_matrix" not in case for case in report["cases"])
    assert all(case["confusion_matches"] for case in report["cases"])
    assert "metrics" not in report
    assert "candidate" not in report

    report_path = tmp_path / "report.json"
    assert read_frozen_evaluation_observation(local_path) == local
    write_frozen_evaluation_report(report_path, report)
    assert read_frozen_evaluation_report(report_path) == report
    tampered = dict(report)
    tampered["status"] = "parity_failed"
    with pytest.raises(ValueError, match="no longer matches"):
        write_frozen_evaluation_report(tmp_path / "tampered.json", tampered)
    with pytest.raises(FileExistsError):
        write_frozen_evaluation_report(report_path, report)


def test_frozen_evaluation_report_fails_mismatched_metrics(tmp_path: Path) -> None:
    paths = tuple(tmp_path / name for name in ("local.json", "ray-one.json", "ray-two.json"))
    for path, observation in zip(
        paths,
        (
            _observation("local", 1),
            _observation("ray", 1, validation_loss_sum=1.2),
            _observation("ray", 2, confusion=((0, 1), (0, 1))),
        ),
        strict=True,
    ):
        write_frozen_evaluation_observation(path, observation)
    report = compose_frozen_evaluation_report(
        local_path=paths[0],
        ray_one_path=paths[1],
        ray_two_path=paths[2],
    )

    assert report["status"] == "parity_failed"
    assert report["cases"][0]["loss_within_tolerance"] is False
    assert report["cases"][1]["confusion_matches"] is False


def test_qualification_runner_uses_exact_cpu_torchtrainer_contract() -> None:
    from training_experiments import ray_classification_qualification_runner

    source = inspect.getsource(ray_classification_qualification_runner)
    assert "TorchTrainer(" in source
    assert "num_workers=request.num_workers" in source
    assert "use_gpu=False" in source
    assert "storage_path=request.storage_path" in source
    assert "max_failures=0" in source
    assert "controller_failure_limit=0" in source
    assert 'os.environ["RAY_TRAIN_V2_ENABLED"] = "1"' in source
    assert '"submission_id": request.submission_id' in source
    assert "ray.remote" not in source
    assert "placement_group" not in source


def test_qualification_uses_exact_uneven_shards_without_ddp_forward() -> None:
    from training_experiments import ray_classification_qualification
    from training_experiments.distributed_classification import (
        _rank_strided_validation_indices,
    )

    shards = tuple(
        _rank_strided_validation_indices(3, rank=rank, world_size=2)
        for rank in range(2)
    )
    assert shards == ((0, 2), (1,))
    assert sorted(index for shard in shards for index in shard) == [0, 1, 2]

    source = inspect.getsource(ray_classification_qualification)
    assert "_rank_strided_validation_indices(" in source
    assert "prepare_model(" not in source
    assert "distributed.all_reduce(totals" in source
    assert "distributed.all_reduce(confusion" in source


def test_qualification_contract_imports_without_ray_or_ml_sdk() -> None:
    repository = Path(__file__).resolve().parents[1]
    script = """
import sys
import training_experiments.ray_classification_qualification
import training_experiments.ray_classification_qualification_runner
loaded = {
    name for name in sys.modules
    if name == 'ray' or name.startswith('ray.')
    or name == 'torch' or name.startswith('torch.')
    or name == 'torchvision' or name.startswith('torchvision.')
}
assert not loaded, sorted(loaded)
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


@pytest.mark.build_tooling
def test_qualification_entrypoints_are_required_worker_wheel_members() -> None:
    from scripts.build_ml_worker_wheel import REQUIRED_WHEEL_MEMBERS

    assert "training_experiments/ray_classification_qualification.py" in (
        REQUIRED_WHEEL_MEMBERS
    )
    assert "training_experiments/ray_classification_qualification_runner.py" in (
        REQUIRED_WHEEL_MEMBERS
    )
