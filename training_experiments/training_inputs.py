"""Artifact-backed admission of exact frozen training inputs."""

import json

from learning_data.dataset_version import FrozenTrainingView, resolve_frozen_training_view
from project_core import ArtifactReader, sha256_bytes
from project_core.serialization import MAX_CANONICAL_JSON_BYTES

from .contracts import require_valid_experiment_spec


class TrainingInputError(RuntimeError):
    """An experiment does not bind its DatasetVersion-owned inputs."""


def require_exact_training_binding(
    artifacts: ArtifactReader, *, task_ref: str,
    dataset_version_ref: str, dataset_version_digest: str,
    training_view_ref: str, training_view_digest: str, split_ref: str, split_digest: str,
) -> None:
    frozen = resolve_frozen_training_view(
        artifacts, dataset_version_ref, dataset_version_digest, expected_task_ref=task_ref,
    )
    if frozen != FrozenTrainingView(training_view_ref, training_view_digest, split_ref, split_digest):
        raise TrainingInputError("Training view and split must belong to the exact DatasetVersion")


def load_verified_training_experiment(
    artifacts: ArtifactReader, experiment_ref: str, experiment_digest: str,
    *, expected_task_ref: str,
) -> dict:
    """Reject inconsistent persisted experiments before runtime imports or output."""
    try:
        encoded = artifacts.read_bytes(experiment_ref, max_bytes=MAX_CANONICAL_JSON_BYTES)
        if sha256_bytes(encoded) != experiment_digest:
            raise TrainingInputError("ExperimentSpec digest changed")
        experiment = json.loads(encoded)
        require_valid_experiment_spec(experiment)
        if experiment["task_ref"] != expected_task_ref:
            raise TrainingInputError("ExperimentSpec belongs to a different image task")
        view = experiment["training_data_view"]
        require_exact_training_binding(
            artifacts, task_ref=expected_task_ref,
            dataset_version_ref=experiment["dataset_version_ref"],
            dataset_version_digest=experiment["dataset_version_digest"],
            training_view_ref=view["materialization_ref"],
            training_view_digest=view["materialization_digest"],
            split_ref=view["split_assignment_ref"], split_digest=view["split_assignment_digest"],
        )
        return experiment
    except TrainingInputError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        raise TrainingInputError(str(error)) from error
