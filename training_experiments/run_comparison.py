"""Comparable evidence for two completed image-training runs."""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True, slots=True)
class TrainingRunEvidence:
    run_id: str
    task_ref: str
    architecture: str
    dataset_version_ref: str
    dataset_version_digest: str
    split_assignment_ref: str
    split_assignment_digest: str
    class_map: tuple[tuple[str, str], ...]
    metric_protocol_ref: str
    metric_protocol_version: str
    primary_metric_ref: str
    primary_metric_direction: str
    metrics: tuple[tuple[str, float], ...]
    execution: tuple[tuple[str, object], ...]


@dataclass(frozen=True, slots=True)
class RunMetricComparison:
    metric_ref: str
    left_value: float
    right_value: float
    delta: float | None


@dataclass(frozen=True, slots=True)
class TrainingRunComparison:
    left_run_id: str
    right_run_id: str
    compatibility: str
    reason_code: str
    primary_metric_ref: str
    preferred_run_id: str | None
    metrics: tuple[RunMetricComparison, ...]


def compare_training_run_evidence(
    left: TrainingRunEvidence,
    right: TrainingRunEvidence,
) -> TrainingRunComparison:
    """Compare exact run evidence without inventing cross-protocol rankings."""

    if not isinstance(left, TrainingRunEvidence) or not isinstance(
        right, TrainingRunEvidence
    ):
        raise TypeError("left and right must be TrainingRunEvidence")
    if left.run_id == right.run_id:
        raise ValueError("Select two different training runs")

    incompatible_reason = _incompatible_reason(left, right)
    if incompatible_reason is not None:
        return TrainingRunComparison(
            left_run_id=left.run_id,
            right_run_id=right.run_id,
            compatibility="incompatible",
            reason_code=incompatible_reason,
            primary_metric_ref=left.primary_metric_ref,
            preferred_run_id=None,
            metrics=(),
        )

    left_metrics = dict(left.metrics)
    right_metrics = dict(right.metrics)
    if (
        left.primary_metric_ref not in left_metrics
        or right.primary_metric_ref not in right_metrics
    ):
        return TrainingRunComparison(
            left_run_id=left.run_id,
            right_run_id=right.run_id,
            compatibility="incompatible",
            reason_code="primary_metric_missing",
            primary_metric_ref=left.primary_metric_ref,
            preferred_run_id=None,
            metrics=(),
        )

    dataset_matches = (
        left.dataset_version_ref,
        left.dataset_version_digest,
    ) == (
        right.dataset_version_ref,
        right.dataset_version_digest,
    )
    split_matches = (
        left.split_assignment_ref,
        left.split_assignment_digest,
    ) == (
        right.split_assignment_ref,
        right.split_assignment_digest,
    )
    comparable = dataset_matches and split_matches
    reason_code = "comparable"
    if not comparable:
        if not dataset_matches and not split_matches:
            reason_code = "dataset_and_split_mismatch"
        elif not dataset_matches:
            reason_code = "dataset_version_mismatch"
        else:
            reason_code = "split_assignment_mismatch"

    shared_metric_refs = set(left_metrics).intersection(right_metrics)
    ordered_metric_refs = tuple(
        sorted(
            shared_metric_refs,
            key=lambda ref: (ref != left.primary_metric_ref, ref),
        )
    )
    rows = tuple(
        RunMetricComparison(
            metric_ref=metric_ref,
            left_value=left_metrics[metric_ref],
            right_value=right_metrics[metric_ref],
            delta=(
                right_metrics[metric_ref] - left_metrics[metric_ref]
                if comparable
                else None
            ),
        )
        for metric_ref in ordered_metric_refs
    )
    preferred_run_id = None
    if comparable:
        left_primary = left_metrics[left.primary_metric_ref]
        right_primary = right_metrics[right.primary_metric_ref]
        if not math.isclose(left_primary, right_primary, rel_tol=0.0, abs_tol=1e-12):
            right_is_better = (
                right_primary > left_primary
                if left.primary_metric_direction == "maximize"
                else right_primary < left_primary
            )
            preferred_run_id = right.run_id if right_is_better else left.run_id

    return TrainingRunComparison(
        left_run_id=left.run_id,
        right_run_id=right.run_id,
        compatibility="comparable" if comparable else "exploratory",
        reason_code=reason_code,
        primary_metric_ref=left.primary_metric_ref,
        preferred_run_id=preferred_run_id,
        metrics=rows,
    )


def _incompatible_reason(
    left: TrainingRunEvidence,
    right: TrainingRunEvidence,
) -> str | None:
    if left.task_ref != right.task_ref:
        return "task_mismatch"
    if left.class_map != right.class_map:
        return "class_mapping_mismatch"
    if left.execution != right.execution:
        return "execution_recipe_mismatch"
    if (
        left.metric_protocol_ref,
        left.metric_protocol_version,
        left.primary_metric_ref,
        left.primary_metric_direction,
    ) != (
        right.metric_protocol_ref,
        right.metric_protocol_version,
        right.primary_metric_ref,
        right.primary_metric_direction,
    ):
        return "metric_protocol_mismatch"
    return None


__all__ = [
    "RunMetricComparison",
    "TrainingRunComparison",
    "TrainingRunEvidence",
    "compare_training_run_evidence",
]
