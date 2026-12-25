"""CPU-only frozen-weight qualification for Screph's Ray classification path.

This module is release evidence, not another training lifecycle.  It evaluates
one digest-bound candidate on one immutable validation view and composes a
small report that references the observations produced by local, Ray-1 and
Ray-2 execution.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime
import math
import os
from pathlib import Path
import sys
from typing import Mapping
from uuid import uuid4

from learning_data.contracts import require_valid_dataset_version
from learning_data.dataset_version import read_verified_jsonl
from project_core import (
    ArtifactStore,
    canonical_json_bytes,
    parse_canonical_json_bytes,
    sha256_bytes,
    validate_artifact_ref,
    validate_sha256_digest,
)
from training_experiments.candidate_runtime import (
    CLASSIFICATION_TASK_REF,
    build_candidate_model,
    load_candidate_runtime,
)
from training_experiments.distributed_classification import (
    _rank_strided_validation_indices,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.vision_preprocessing import (
    build_classification_evaluation_transform,
)

FROZEN_EVALUATION_SPEC_FORMAT = (
    "screph.ray-classification-frozen-evaluation-spec.v1"
)
FROZEN_EVALUATION_OBSERVATION_FORMAT = (
    "screph.ray-classification-frozen-evaluation-observation.v1"
)
FROZEN_EVALUATION_REPORT_FORMAT = (
    "screph.ray-classification-frozen-evaluation-report.v1"
)
RAY_QUALIFICATION_RUNNER_REQUEST_FORMAT = (
    "screph.ray-classification-qualification-runner-request.v1"
)
TRAINING_VIEW_TRANSFORM_REF = "transform:classification-training-view-v1"
MAX_QUALIFICATION_DOCUMENT_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class FrozenEvaluationSpec:
    artifact_root: str
    dataset_version_ref: str
    dataset_version_digest: str
    candidate_ref: str
    candidate_digest: str
    expected_validation_sample_count: int
    loss_tolerance: float
    batch_size: int

    def __post_init__(self) -> None:
        root = Path(self.artifact_root).expanduser()
        if not root.is_absolute():
            raise ValueError("artifact_root must be absolute")
        validate_artifact_ref(self.dataset_version_ref)
        validate_sha256_digest(self.dataset_version_digest)
        validate_artifact_ref(self.candidate_ref)
        validate_sha256_digest(self.candidate_digest)
        if (
            type(self.expected_validation_sample_count) is not int
            or self.expected_validation_sample_count < 1
        ):
            raise ValueError("expected_validation_sample_count must be positive")
        if (
            type(self.loss_tolerance) is not float
            or not math.isfinite(self.loss_tolerance)
            or self.loss_tolerance < 0.0
        ):
            raise ValueError("loss_tolerance must be a finite non-negative float")
        if type(self.batch_size) is not int or not 1 <= self.batch_size <= 4096:
            raise ValueError("batch_size must be in 1..4096")

    def to_document(self) -> dict[str, object]:
        return {
            "format": FROZEN_EVALUATION_SPEC_FORMAT,
            "artifact_root": self.artifact_root,
            "dataset_version_ref": self.dataset_version_ref,
            "dataset_version_digest": self.dataset_version_digest,
            "candidate_ref": self.candidate_ref,
            "candidate_digest": self.candidate_digest,
            "expected_validation_sample_count": (
                self.expected_validation_sample_count
            ),
            "loss_tolerance": self.loss_tolerance,
            "batch_size": self.batch_size,
        }

    @property
    def qualification_plan_digest(self) -> str:
        return _qualification_plan_digest(
            dataset_version_ref=self.dataset_version_ref,
            dataset_version_digest=self.dataset_version_digest,
            candidate_ref=self.candidate_ref,
            candidate_digest=self.candidate_digest,
            expected_validation_sample_count=(
                self.expected_validation_sample_count
            ),
            loss_tolerance=self.loss_tolerance,
            batch_size=self.batch_size,
        )

    @classmethod
    def from_document(cls, document: object) -> "FrozenEvaluationSpec":
        if not isinstance(document, Mapping):
            raise ValueError("Frozen evaluation spec must be an object")
        expected = {
            "format",
            "artifact_root",
            "dataset_version_ref",
            "dataset_version_digest",
            "candidate_ref",
            "candidate_digest",
            "expected_validation_sample_count",
            "loss_tolerance",
            "batch_size",
        }
        if set(document) != expected or document.get("format") != (
            FROZEN_EVALUATION_SPEC_FORMAT
        ):
            raise ValueError("Frozen evaluation spec fields differ")
        return cls(
            artifact_root=_required_str(document["artifact_root"], "artifact_root"),
            dataset_version_ref=_required_str(
                document["dataset_version_ref"], "dataset_version_ref"
            ),
            dataset_version_digest=_required_str(
                document["dataset_version_digest"], "dataset_version_digest"
            ),
            candidate_ref=_required_str(document["candidate_ref"], "candidate_ref"),
            candidate_digest=_required_str(
                document["candidate_digest"], "candidate_digest"
            ),
            expected_validation_sample_count=_required_int(
                document["expected_validation_sample_count"],
                "expected_validation_sample_count",
            ),
            loss_tolerance=_required_float(
                document["loss_tolerance"], "loss_tolerance"
            ),
            batch_size=_required_int(document["batch_size"], "batch_size"),
        )


@dataclass(frozen=True, slots=True)
class FrozenEvaluationObservation:
    qualification_plan_digest: str
    dataset_version_ref: str
    dataset_version_digest: str
    training_view_ref: str
    training_view_digest: str
    candidate_ref: str
    candidate_digest: str
    checkpoint_ref: str
    checkpoint_digest: str
    image_size: int
    execution: TrainingExecutionEvidence
    submission_id: str | None
    expected_validation_sample_count: int
    loss_tolerance: float
    validation_sample_count: int
    validation_loss_sum: float
    validation_loss: float
    confusion_matrix: tuple[tuple[int, ...], ...]
    python_version: str
    torch_version: str
    torchvision_version: str
    ray_version: str | None

    def __post_init__(self) -> None:
        validate_sha256_digest(self.qualification_plan_digest)
        for ref in (
            self.dataset_version_ref,
            self.training_view_ref,
            self.candidate_ref,
            self.checkpoint_ref,
        ):
            validate_artifact_ref(ref)
        for digest in (
            self.dataset_version_digest,
            self.training_view_digest,
            self.candidate_digest,
            self.checkpoint_digest,
        ):
            validate_sha256_digest(digest)
        if type(self.image_size) is not int or not 64 <= self.image_size <= 1024:
            raise ValueError("image_size is invalid")
        if (
            type(self.validation_sample_count) is not int
            or self.validation_sample_count < 1
        ):
            raise ValueError("validation_sample_count must be positive")
        if (
            type(self.expected_validation_sample_count) is not int
            or self.expected_validation_sample_count < 1
        ):
            raise ValueError("expected_validation_sample_count must be positive")
        if (
            type(self.loss_tolerance) is not float
            or not math.isfinite(self.loss_tolerance)
            or self.loss_tolerance < 0.0
        ):
            raise ValueError("loss_tolerance must be a finite non-negative float")
        for field_name, value in (
            ("validation_loss_sum", self.validation_loss_sum),
            ("validation_loss", self.validation_loss),
        ):
            if type(value) is not float or not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{field_name} must be a finite non-negative float")
        if not math.isclose(
            self.validation_loss,
            self.validation_loss_sum / self.validation_sample_count,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError("validation loss mean differs from its sum")
        class_count = len(self.confusion_matrix)
        if class_count < 1 or any(
            len(row) != class_count
            or any(type(value) is not int or value < 0 for value in row)
            for row in self.confusion_matrix
        ):
            raise ValueError("confusion_matrix must be square and non-negative")
        if sum(sum(row) for row in self.confusion_matrix) != (
            self.validation_sample_count
        ):
            raise ValueError("confusion_matrix does not cover the validation view")
        for field_name in ("python_version", "torch_version", "torchvision_version"):
            value = getattr(self, field_name)
            if type(value) is not str or not value:
                raise ValueError(f"{field_name} must be a non-empty str")
        if self.execution.executor == "ray":
            if type(self.ray_version) is not str or not self.ray_version:
                raise ValueError("Ray observations require non-empty ray_version")
            if type(self.submission_id) is not str or not self.submission_id:
                raise ValueError("Ray observations require submission_id")
        elif self.ray_version is not None:
            raise ValueError("Local observations must not claim ray_version")
        elif self.submission_id is not None:
            raise ValueError("Local observations must not claim submission_id")
        expected_plan_digest = _qualification_plan_digest(
            dataset_version_ref=self.dataset_version_ref,
            dataset_version_digest=self.dataset_version_digest,
            candidate_ref=self.candidate_ref,
            candidate_digest=self.candidate_digest,
            expected_validation_sample_count=(
                self.expected_validation_sample_count
            ),
            loss_tolerance=self.loss_tolerance,
            batch_size=self.execution.per_worker_batch_size,
        )
        if self.qualification_plan_digest != expected_plan_digest:
            raise ValueError("Observation differs from its immutable qualification plan")

    def to_document(self) -> dict[str, object]:
        return {
            "format": FROZEN_EVALUATION_OBSERVATION_FORMAT,
            "metric_protocol": "cross_entropy_sum+confusion.v1",
            "qualification_plan_digest": self.qualification_plan_digest,
            "dataset_version_ref": self.dataset_version_ref,
            "dataset_version_digest": self.dataset_version_digest,
            "training_view_ref": self.training_view_ref,
            "training_view_digest": self.training_view_digest,
            "candidate_ref": self.candidate_ref,
            "candidate_digest": self.candidate_digest,
            "checkpoint_ref": self.checkpoint_ref,
            "checkpoint_digest": self.checkpoint_digest,
            "image_size": self.image_size,
            "execution": self.execution.to_document(),
            "submission_id": self.submission_id,
            "expected_validation_sample_count": (
                self.expected_validation_sample_count
            ),
            "loss_tolerance": self.loss_tolerance,
            "validation_sample_count": self.validation_sample_count,
            "validation_loss_sum": self.validation_loss_sum,
            "validation_loss": self.validation_loss,
            "confusion_matrix": [list(row) for row in self.confusion_matrix],
            "environment": {
                "python_version": self.python_version,
                "torch_version": self.torch_version,
                "torchvision_version": self.torchvision_version,
                "ray_version": self.ray_version,
                "device": "cpu",
            },
        }

    @classmethod
    def from_document(cls, document: object) -> "FrozenEvaluationObservation":
        if not isinstance(document, Mapping):
            raise ValueError("Frozen evaluation observation must be an object")
        expected = {
            "format",
            "metric_protocol",
            "qualification_plan_digest",
            "dataset_version_ref",
            "dataset_version_digest",
            "training_view_ref",
            "training_view_digest",
            "candidate_ref",
            "candidate_digest",
            "checkpoint_ref",
            "checkpoint_digest",
            "image_size",
            "execution",
            "submission_id",
            "expected_validation_sample_count",
            "loss_tolerance",
            "validation_sample_count",
            "validation_loss_sum",
            "validation_loss",
            "confusion_matrix",
            "environment",
        }
        if (
            set(document) != expected
            or document.get("format") != FROZEN_EVALUATION_OBSERVATION_FORMAT
            or document.get("metric_protocol")
            != "cross_entropy_sum+confusion.v1"
        ):
            raise ValueError("Frozen evaluation observation fields differ")
        environment = document["environment"]
        if not isinstance(environment, Mapping) or set(environment) != {
            "python_version",
            "torch_version",
            "torchvision_version",
            "ray_version",
            "device",
        }:
            raise ValueError("Frozen evaluation environment fields differ")
        if environment["device"] != "cpu":
            raise ValueError("CPU qualification observation must use CPU")
        matrix = document["confusion_matrix"]
        if not isinstance(matrix, list) or any(not isinstance(row, list) for row in matrix):
            raise ValueError("confusion_matrix must be a list of lists")
        ray_version = environment["ray_version"]
        if ray_version is not None and type(ray_version) is not str:
            raise ValueError("ray_version must be str or null")
        submission_id = document["submission_id"]
        if submission_id is not None and type(submission_id) is not str:
            raise ValueError("submission_id must be str or null")
        return cls(
            qualification_plan_digest=_required_str(
                document["qualification_plan_digest"],
                "qualification_plan_digest",
            ),
            dataset_version_ref=_required_str(
                document["dataset_version_ref"], "dataset_version_ref"
            ),
            dataset_version_digest=_required_str(
                document["dataset_version_digest"], "dataset_version_digest"
            ),
            training_view_ref=_required_str(
                document["training_view_ref"], "training_view_ref"
            ),
            training_view_digest=_required_str(
                document["training_view_digest"], "training_view_digest"
            ),
            candidate_ref=_required_str(document["candidate_ref"], "candidate_ref"),
            candidate_digest=_required_str(
                document["candidate_digest"], "candidate_digest"
            ),
            checkpoint_ref=_required_str(
                document["checkpoint_ref"], "checkpoint_ref"
            ),
            checkpoint_digest=_required_str(
                document["checkpoint_digest"], "checkpoint_digest"
            ),
            image_size=_required_int(document["image_size"], "image_size"),
            execution=TrainingExecutionEvidence.from_document(document["execution"]),
            submission_id=submission_id,
            expected_validation_sample_count=_required_int(
                document["expected_validation_sample_count"],
                "expected_validation_sample_count",
            ),
            loss_tolerance=_required_float(
                document["loss_tolerance"], "loss_tolerance"
            ),
            validation_sample_count=_required_int(
                document["validation_sample_count"], "validation_sample_count"
            ),
            validation_loss_sum=_required_float(
                document["validation_loss_sum"], "validation_loss_sum"
            ),
            validation_loss=_required_float(
                document["validation_loss"], "validation_loss"
            ),
            confusion_matrix=tuple(
                tuple(_required_int(value, "confusion_matrix value") for value in row)
                for row in matrix
            ),
            python_version=_required_str(
                environment["python_version"], "python_version"
            ),
            torch_version=_required_str(environment["torch_version"], "torch_version"),
            torchvision_version=_required_str(
                environment["torchvision_version"], "torchvision_version"
            ),
            ray_version=ray_version,
        )


@dataclass(frozen=True, slots=True)
class RayQualificationRunnerRequest:
    evaluation: FrozenEvaluationSpec
    output_path: str
    storage_path: str
    submission_id: str
    num_workers: int

    def __post_init__(self) -> None:
        for field_name in ("output_path", "storage_path", "submission_id"):
            value = getattr(self, field_name)
            if type(value) is not str or not value or "\n" in value or "\r" in value:
                raise ValueError(f"{field_name} is required")
        if type(self.num_workers) is not int or self.num_workers not in {1, 2}:
            raise ValueError("CPU qualification num_workers must be 1 or 2")

    def to_document(self) -> dict[str, object]:
        return {
            "format": RAY_QUALIFICATION_RUNNER_REQUEST_FORMAT,
            "evaluation": self.evaluation.to_document(),
            "output_path": self.output_path,
            "storage_path": self.storage_path,
            "submission_id": self.submission_id,
            "num_workers": self.num_workers,
        }

    @classmethod
    def from_document(cls, document: object) -> "RayQualificationRunnerRequest":
        if not isinstance(document, Mapping):
            raise ValueError("Ray qualification request must be an object")
        expected = {
            "format",
            "evaluation",
            "output_path",
            "storage_path",
            "submission_id",
            "num_workers",
        }
        if set(document) != expected or document.get("format") != (
            RAY_QUALIFICATION_RUNNER_REQUEST_FORMAT
        ):
            raise ValueError("Ray qualification request fields differ")
        return cls(
            evaluation=FrozenEvaluationSpec.from_document(document["evaluation"]),
            output_path=_required_str(document["output_path"], "output_path"),
            storage_path=_required_str(document["storage_path"], "storage_path"),
            submission_id=_required_str(document["submission_id"], "submission_id"),
            num_workers=_required_int(document["num_workers"], "num_workers"),
        )


def evaluate_frozen_candidate_locally(
    spec: FrozenEvaluationSpec,
) -> FrozenEvaluationObservation:
    """Evaluate the frozen candidate once on CPU without training it."""

    if not isinstance(spec, FrozenEvaluationSpec):
        raise TypeError("spec must be FrozenEvaluationSpec")
    return _evaluate_frozen_candidate(
        spec,
        executor="local",
        rank=0,
        world_size=1,
        distributed=None,
        ray_train_torch=None,
        ray_version=None,
        submission_id=None,
    )


def ray_frozen_evaluation_loop(config: dict[str, object]) -> None:
    """Ray Train loop: every rank reports once; only rank zero writes evidence."""

    import ray
    import ray.train
    import ray.train.torch
    import torch.distributed as dist

    spec = FrozenEvaluationSpec.from_document(config["evaluation"])
    context = ray.train.get_context()
    rank = int(context.get_world_rank())
    world_size = int(context.get_world_size())
    expected_world_size = _required_int(config["world_size"], "world_size")
    if world_size != expected_world_size or world_size not in {1, 2}:
        raise RuntimeError("Ray qualification world size differs from its request")
    if not dist.is_initialized():
        raise RuntimeError("Ray qualification requires initialized torch.distributed")
    observation = _evaluate_frozen_candidate(
        spec,
        executor="ray",
        rank=rank,
        world_size=world_size,
        distributed=dist,
        ray_train_torch=ray.train.torch,
        ray_version=str(ray.__version__),
        submission_id=_required_str(config["submission_id"], "submission_id"),
    )
    if rank == 0:
        write_frozen_evaluation_observation(config["output_path"], observation)
    dist.barrier()
    ray.train.report(
        {
            "validation_sample_count": observation.validation_sample_count,
            "validation_loss": observation.validation_loss,
        }
    )
    dist.barrier()


def _evaluate_frozen_candidate(
    spec: FrozenEvaluationSpec,
    *,
    executor: str,
    rank: int,
    world_size: int,
    distributed,
    ray_train_torch,
    ray_version: str | None,
    submission_id: str | None,
) -> FrozenEvaluationObservation:
    import torch
    import torchvision
    from PIL import Image
    from torch.utils.data import DataLoader, Dataset, Subset
    from torchvision import transforms

    artifacts = ArtifactStore(Path(spec.artifact_root).expanduser().resolve(strict=True))
    if artifacts.current_digest(spec.dataset_version_ref) != (
        spec.dataset_version_digest
    ):
        raise RuntimeError("Qualification DatasetVersion digest changed")
    dataset_version = artifacts.load_json(spec.dataset_version_ref)
    if not isinstance(dataset_version, dict):
        raise RuntimeError("Qualification DatasetVersion must be an object")
    require_valid_dataset_version(dataset_version)
    if dataset_version.get("task_ref") != CLASSIFICATION_TASK_REF:
        raise RuntimeError("Qualification DatasetVersion is not classification")
    training_view_ref, training_view_digest = _training_view_identity(dataset_version)
    rows = read_verified_jsonl(artifacts, training_view_ref, training_view_digest)
    validation_rows = tuple(row for row in rows if row.get("split") == "validation")
    if len(validation_rows) != spec.expected_validation_sample_count:
        raise RuntimeError(
            "Qualification validation view count differs from the frozen expectation"
        )
    if len(validation_rows) < world_size:
        raise RuntimeError("Qualification needs at least one validation row per worker")

    candidate = load_candidate_runtime(
        artifacts,
        candidate_ref=spec.candidate_ref,
        candidate_digest=spec.candidate_digest,
        torch_module=torch,
    )
    if candidate.task_ref != CLASSIFICATION_TASK_REF or (
        candidate.candidate.get("dataset_version_ref") != spec.dataset_version_ref
        or candidate.candidate.get("dataset_version_digest")
        != spec.dataset_version_digest
    ):
        raise RuntimeError("Qualification candidate belongs to a different dataset")
    checkpoint_ref = validate_artifact_ref(candidate.candidate["checkpoint_ref"])
    checkpoint_digest = validate_sha256_digest(
        candidate.candidate["checkpoint_digest"]
    )
    evaluation_transform = build_classification_evaluation_transform(
        transforms, candidate.image_size
    )

    class ValidationDataset(Dataset):
        def __len__(self) -> int:
            return len(validation_rows)

        def __getitem__(self, index: int):
            row = validation_rows[index]
            artifact_ref = validate_artifact_ref(row["artifact_ref"])
            expected_digest = validate_sha256_digest(row["content_sha256"])
            if artifacts.current_digest(artifact_ref) != expected_digest:
                raise RuntimeError(f"Qualification image digest changed: {artifact_ref}")
            class_index = row.get("class_index")
            if type(class_index) is not int or not 0 <= class_index < len(
                candidate.class_ids
            ):
                raise RuntimeError("Qualification row class index is invalid")
            with Image.open(artifacts.resolve_ref(artifact_ref)) as opened:
                image = opened.convert("RGB")
            return evaluation_transform(image), class_index

    indices = _rank_strided_validation_indices(
        len(validation_rows), rank=rank, world_size=world_size
    )
    loader = DataLoader(
        Subset(ValidationDataset(), indices),
        batch_size=max(1, min(spec.batch_size, len(indices))),
        shuffle=False,
        num_workers=0,
    )
    model = build_candidate_model(candidate, torch_module=torch, torchvision=torchvision)
    if executor == "ray":
        device = ray_train_torch.get_device()
        if device.type != "cpu":
            raise RuntimeError("A2 CPU qualification received a non-CPU Ray device")
        # Evaluation does not wrap the model in DDP: uneven exact shards may
        # execute a different number of forward calls, while DDP buffer sync
        # expects matching collectives. Every rank loads the same digest-bound
        # checkpoint and only metric tensors use torch.distributed collectives.
        model = model.to(device)
    else:
        device = torch.device("cpu")
        model = model.to(device)
    model.eval()
    loss_sum = 0.0
    sample_count = 0
    confusion = torch.zeros(
        (len(candidate.class_ids), len(candidate.class_ids)),
        dtype=torch.int64,
        device=device,
    )
    criterion = torch.nn.CrossEntropyLoss(reduction="sum")
    with torch.inference_mode():
        for images, labels in loader:
            images = images.to(device)
            labels = labels.to(device)
            logits = model(images)
            loss_sum += float(criterion(logits, labels).item())
            sample_count += labels.size(0)
            predictions = logits.argmax(dim=1)
            for truth, prediction in zip(
                labels.detach().cpu().tolist(),
                predictions.detach().cpu().tolist(),
                strict=True,
            ):
                confusion[int(truth), int(prediction)] += 1
    totals = torch.tensor(
        [loss_sum, float(sample_count)], dtype=torch.float64, device=device
    )
    if distributed is not None:
        distributed.all_reduce(totals, op=distributed.ReduceOp.SUM)
        distributed.all_reduce(confusion, op=distributed.ReduceOp.SUM)
    global_count = int(totals[1].item())
    if global_count != len(validation_rows):
        raise RuntimeError("Qualification did not evaluate every validation row once")
    global_confusion = tuple(
        tuple(int(value) for value in row)
        for row in confusion.detach().cpu().tolist()
    )
    global_loss_sum = float(totals[0].item())
    return FrozenEvaluationObservation(
        qualification_plan_digest=spec.qualification_plan_digest,
        dataset_version_ref=spec.dataset_version_ref,
        dataset_version_digest=spec.dataset_version_digest,
        training_view_ref=training_view_ref,
        training_view_digest=training_view_digest,
        candidate_ref=spec.candidate_ref,
        candidate_digest=spec.candidate_digest,
        checkpoint_ref=checkpoint_ref,
        checkpoint_digest=checkpoint_digest,
        image_size=candidate.image_size,
        execution=TrainingExecutionEvidence(
            executor=executor,
            world_size=world_size,
            batch_size_semantics="per_worker",
            per_worker_batch_size=spec.batch_size,
            effective_global_batch_size=spec.batch_size * world_size,
        ),
        submission_id=submission_id,
        expected_validation_sample_count=spec.expected_validation_sample_count,
        loss_tolerance=spec.loss_tolerance,
        validation_sample_count=global_count,
        validation_loss_sum=global_loss_sum,
        validation_loss=global_loss_sum / global_count,
        confusion_matrix=global_confusion,
        python_version=sys.version.split()[0],
        torch_version=str(torch.__version__),
        torchvision_version=str(torchvision.__version__),
        ray_version=ray_version,
    )


def compose_frozen_evaluation_report(
    *,
    local_path: str | Path,
    ray_one_path: str | Path,
    ray_two_path: str | Path,
) -> dict[str, object]:
    """Re-read and compare three immutable observation files."""

    loaded = tuple(
        _load_observation_evidence(path)
        for path in (local_path, ray_one_path, ray_two_path)
    )
    (local_ref, local_digest, local), (
        ray_one_ref,
        ray_one_digest,
        ray_one,
    ), (ray_two_ref, ray_two_digest, ray_two) = loaded
    observations = (local, ray_one, ray_two)
    identity = _observation_identity(local)
    if any(_observation_identity(value) != identity for value in observations[1:]):
        raise ValueError("Qualification observations do not describe one frozen fixture")

    expected_validation_sample_count = local.expected_validation_sample_count
    loss_tolerance = local.loss_tolerance
    baseline_document = local.to_document()
    baseline_confusion_digest = sha256_bytes(
        canonical_json_bytes([list(row) for row in local.confusion_matrix])
    )
    local_execution_matches = (
        local.execution.executor == "local" and local.execution.world_size == 1
    )
    local_passed = (
        local_execution_matches
        and local.validation_sample_count == expected_validation_sample_count
    )
    cases: list[dict[str, object]] = []
    for name, observation_ref, observation_digest, observation, expected_world_size in (
        ("ray_cpu_1_worker", ray_one_ref, ray_one_digest, ray_one, 1),
        ("ray_cpu_2_workers", ray_two_ref, ray_two_digest, ray_two, 2),
    ):
        observation_document = observation.to_document()
        confusion_digest = sha256_bytes(
            canonical_json_bytes([list(row) for row in observation.confusion_matrix])
        )
        loss_delta = abs(observation.validation_loss - local.validation_loss)
        execution_matches = (
            observation.execution.executor == "ray"
            and observation.execution.world_size == expected_world_size
            and observation.execution.per_worker_batch_size
            == local.execution.per_worker_batch_size
        )
        sample_count_matches = (
            observation.validation_sample_count == expected_validation_sample_count
        )
        confusion_matches = observation.confusion_matrix == local.confusion_matrix
        loss_within_tolerance = loss_delta <= loss_tolerance
        cases.append(
            {
                "case": name,
                "observation_ref": observation_ref,
                "observation_digest": observation_digest,
                "submission_id": observation.submission_id,
                "execution": observation.execution.to_document(),
                "environment": observation_document["environment"],
                "validation_sample_count": observation.validation_sample_count,
                "sample_count_matches": sample_count_matches,
                "confusion_digest": confusion_digest,
                "confusion_matches": confusion_matches,
                "validation_loss": observation.validation_loss,
                "absolute_loss_delta": loss_delta,
                "loss_within_tolerance": loss_within_tolerance,
                "passed": (
                    execution_matches
                    and sample_count_matches
                    and confusion_matches
                    and loss_within_tolerance
                ),
            }
        )
    core = {
        "scope": "frozen_evaluation_parity_only",
        "fixture": {
            "qualification_plan_digest": local.qualification_plan_digest,
            "dataset_version_ref": local.dataset_version_ref,
            "dataset_version_digest": local.dataset_version_digest,
            "training_view_ref": local.training_view_ref,
            "training_view_digest": local.training_view_digest,
            "candidate_ref": local.candidate_ref,
            "candidate_digest": local.candidate_digest,
            "checkpoint_ref": local.checkpoint_ref,
            "checkpoint_digest": local.checkpoint_digest,
            "image_size": local.image_size,
            "expected_validation_sample_count": expected_validation_sample_count,
            "per_worker_batch_size": local.execution.per_worker_batch_size,
        },
        "metric_protocol": "cross_entropy_sum+confusion.v1",
        "loss_tolerance": loss_tolerance,
        "baseline": {
            "case": "local_cpu",
            "observation_ref": local_ref,
            "observation_digest": local_digest,
            "execution": local.execution.to_document(),
            "environment": baseline_document["environment"],
            "validation_sample_count": local.validation_sample_count,
            "sample_count_matches": (
                local.validation_sample_count == expected_validation_sample_count
            ),
            "confusion_matrix": [list(row) for row in local.confusion_matrix],
            "confusion_digest": baseline_confusion_digest,
            "validation_loss": local.validation_loss,
            "passed": local_passed,
        },
        "cases": cases,
    }
    parity_passed = local_passed and all(case["passed"] for case in cases)
    qualification_digest = sha256_bytes(canonical_json_bytes(core))
    return {
        "format": FROZEN_EVALUATION_REPORT_FORMAT,
        "qualification_id": f"ray-classification-cpu:{qualification_digest[7:]}",
        "status": "parity_passed" if parity_passed else "parity_failed",
        **core,
        "created_at": _utc_now(),
    }


def write_frozen_evaluation_observation(
    path: str | Path, observation: FrozenEvaluationObservation
) -> Path:
    if not isinstance(observation, FrozenEvaluationObservation):
        raise TypeError("observation must be FrozenEvaluationObservation")
    return _write_new_document(path, observation.to_document())


def read_frozen_evaluation_observation(
    path: str | Path,
) -> FrozenEvaluationObservation:
    document = parse_canonical_json_bytes(
        Path(path).expanduser().resolve(strict=True).read_bytes(),
        max_bytes=MAX_QUALIFICATION_DOCUMENT_BYTES,
    )
    return FrozenEvaluationObservation.from_document(document)


def verify_frozen_evaluation_report(
    report: Mapping[str, object],
) -> dict[str, object]:
    if report.get("format") != FROZEN_EVALUATION_REPORT_FORMAT:
        raise ValueError("Frozen evaluation report format is invalid")
    baseline = report.get("baseline")
    cases = report.get("cases")
    if (
        not isinstance(baseline, Mapping)
        or not isinstance(cases, list)
        or len(cases) != 2
        or any(not isinstance(case, Mapping) for case in cases)
    ):
        raise ValueError("Frozen evaluation report evidence refs are invalid")
    recomposed = compose_frozen_evaluation_report(
        local_path=_required_str(baseline.get("observation_ref"), "observation_ref"),
        ray_one_path=_required_str(
            cases[0].get("observation_ref"), "observation_ref"
        ),
        ray_two_path=_required_str(
            cases[1].get("observation_ref"), "observation_ref"
        ),
    )
    supplied = dict(report)
    supplied_created_at = supplied.pop("created_at", None)
    expected = dict(recomposed)
    expected.pop("created_at")
    if type(supplied_created_at) is not str or not supplied_created_at:
        raise ValueError("Frozen evaluation report created_at is invalid")
    if supplied != expected:
        raise ValueError("Frozen evaluation report no longer matches its evidence")
    return dict(report)


def read_frozen_evaluation_report(path: str | Path) -> dict[str, object]:
    document = parse_canonical_json_bytes(
        Path(path).expanduser().resolve(strict=True).read_bytes(),
        max_bytes=MAX_QUALIFICATION_DOCUMENT_BYTES,
    )
    if not isinstance(document, Mapping):
        raise ValueError("Frozen evaluation report must be an object")
    return verify_frozen_evaluation_report(document)


def write_frozen_evaluation_report(
    path: str | Path, report: Mapping[str, object]
) -> Path:
    verified = verify_frozen_evaluation_report(report)
    return _write_new_document(path, verified)


def encode_ray_qualification_request(request: RayQualificationRunnerRequest) -> str:
    if not isinstance(request, RayQualificationRunnerRequest):
        raise TypeError("request must be RayQualificationRunnerRequest")
    encoded = base64.urlsafe_b64encode(canonical_json_bytes(request.to_document()))
    return encoded.rstrip(b"=").decode("ascii")


def decode_ray_qualification_request(value: str) -> RayQualificationRunnerRequest:
    token = str(value)
    if (
        not token
        or len(token) > 64 * 1024
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
            for character in token
        )
    ):
        raise ValueError("Ray qualification request token is invalid")
    padding = "=" * (-len(token) % 4)
    try:
        payload = base64.urlsafe_b64decode((token + padding).encode("ascii"))
    except (ValueError, UnicodeError) as error:
        raise ValueError("Ray qualification request token is invalid") from error
    document = parse_canonical_json_bytes(
        payload, max_bytes=MAX_QUALIFICATION_DOCUMENT_BYTES
    )
    return RayQualificationRunnerRequest.from_document(document)


def _training_view_identity(dataset_version: Mapping[str, object]) -> tuple[str, str]:
    transforms = dataset_version.get("materialized_transforms")
    if not isinstance(transforms, list):
        raise RuntimeError("DatasetVersion has no materialized transforms")
    matches = [
        item
        for item in transforms
        if isinstance(item, Mapping)
        and item.get("transform_ref") == TRAINING_VIEW_TRANSFORM_REF
    ]
    if len(matches) != 1:
        raise RuntimeError("DatasetVersion has no exact classification training view")
    return (
        validate_artifact_ref(matches[0]["artifact_ref"]),
        validate_sha256_digest(matches[0]["content_sha256"]),
    )


def _observation_identity(observation: FrozenEvaluationObservation) -> tuple[object, ...]:
    return (
        observation.qualification_plan_digest,
        observation.dataset_version_ref,
        observation.dataset_version_digest,
        observation.training_view_ref,
        observation.training_view_digest,
        observation.candidate_ref,
        observation.candidate_digest,
        observation.checkpoint_ref,
        observation.checkpoint_digest,
        observation.image_size,
        observation.expected_validation_sample_count,
        observation.loss_tolerance,
        observation.execution.per_worker_batch_size,
    )


def _load_observation_evidence(
    path: str | Path,
) -> tuple[str, str, FrozenEvaluationObservation]:
    resolved = Path(path).expanduser().resolve(strict=True)
    payload = resolved.read_bytes()
    document = parse_canonical_json_bytes(
        payload,
        max_bytes=MAX_QUALIFICATION_DOCUMENT_BYTES,
    )
    observation = FrozenEvaluationObservation.from_document(document)
    return str(resolved), sha256_bytes(payload), observation


def _qualification_plan_digest(
    *,
    dataset_version_ref: str,
    dataset_version_digest: str,
    candidate_ref: str,
    candidate_digest: str,
    expected_validation_sample_count: int,
    loss_tolerance: float,
    batch_size: int,
) -> str:
    return sha256_bytes(
        canonical_json_bytes(
            {
                "format": "screph.ray-classification-qualification-plan.v1",
                "dataset_version_ref": dataset_version_ref,
                "dataset_version_digest": dataset_version_digest,
                "candidate_ref": candidate_ref,
                "candidate_digest": candidate_digest,
                "expected_validation_sample_count": (
                    expected_validation_sample_count
                ),
                "loss_tolerance": loss_tolerance,
                "batch_size": batch_size,
            }
        )
    )


def _write_new_document(path: str | Path, document: Mapping[str, object]) -> Path:
    destination = Path(path).expanduser().resolve(strict=False)
    parent = destination.parent.resolve(strict=True)
    if destination.exists():
        raise FileExistsError(str(destination))
    temporary = parent / f".{destination.name}.tmp-{uuid4().hex}"
    try:
        temporary.write_bytes(canonical_json_bytes(dict(document)))
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    return destination.resolve(strict=True)


def _required_str(value: object, field_name: str) -> str:
    if type(value) is not str or not value:
        raise ValueError(f"{field_name} must be a non-empty str")
    return value


def _required_int(value: object, field_name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{field_name} must be int")
    return value


def _required_float(value: object, field_name: str) -> float:
    if type(value) is not float:
        raise ValueError(f"{field_name} must be float")
    return value


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "FROZEN_EVALUATION_OBSERVATION_FORMAT",
    "FROZEN_EVALUATION_REPORT_FORMAT",
    "FROZEN_EVALUATION_SPEC_FORMAT",
    "FrozenEvaluationObservation",
    "FrozenEvaluationSpec",
    "RAY_QUALIFICATION_RUNNER_REQUEST_FORMAT",
    "RayQualificationRunnerRequest",
    "compose_frozen_evaluation_report",
    "decode_ray_qualification_request",
    "encode_ray_qualification_request",
    "evaluate_frozen_candidate_locally",
    "ray_frozen_evaluation_loop",
    "read_frozen_evaluation_observation",
    "read_frozen_evaluation_report",
    "verify_frozen_evaluation_report",
    "write_frozen_evaluation_observation",
    "write_frozen_evaluation_report",
]
