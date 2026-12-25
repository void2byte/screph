"""Immutable project-scoped input and output for the Canvas map's worker."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from learning_data.canvas_lineage import (
    CanvasDatasetVersion, CanvasImportReference, CanvasVersionMembership, read_canvas_dataset_lineage,
)
from project_core import ArtifactReader
from training_experiments.canvas_lineage import (
    CanvasPublishedModel, CanvasTrainingRun, read_canvas_training_runs,
)


@dataclass(frozen=True, slots=True)
class CanvasTrainingScope:
    project_id: str
    artifact_root: Path
    run_root: Path
    workspace_override: bool = False

    def __post_init__(self):
        if (str(UUID(self.project_id)) != self.project_id or not self.artifact_root.is_absolute() or not self.run_root.is_absolute()
                or self.artifact_root.name != "artifacts" or self.run_root.name != "run_work"
                or self.artifact_root.parent != self.run_root.parent):
            raise ValueError("Training lineage paths must belong to one explicit project scope")
        if not self.workspace_override and (self.artifact_root.parent.name != "learning"
                or self.artifact_root.parent.parent.name != f"project-{self.project_id}"):
            raise ValueError("Learning root does not match the project identity")


@dataclass(frozen=True, slots=True)
class CanvasTrainingLineage:
    memberships: tuple[CanvasVersionMembership, ...] = ()
    versions: tuple[CanvasDatasetVersion, ...] = ()
    runs: tuple[CanvasTrainingRun, ...] = ()
    models: tuple[CanvasPublishedModel, ...] = ()
    issues: tuple[str, ...] = ()


def read_canvas_training_lineage(
    scope: CanvasTrainingScope,
    receipts: tuple[CanvasImportReference, ...],
    *, check_cancelled: Callable[[], None] = lambda: None,
) -> CanvasTrainingLineage:
    """Use only immutable input captured by the caller in the project context.

    No widgets, live draft connection or mutable dataset selection are used.
    The caller owns cancellation and discarding results of revoked projects.
    Only identity, membership role and model/run metadata leave this worker.
    """
    check_cancelled()
    try:
        if not scope.artifact_root.is_dir():
            return CanvasTrainingLineage()
        project_root = scope.artifact_root.parent.resolve(strict=True)
        artifact_root = scope.artifact_root.resolve(strict=True)
        run_root = scope.run_root.resolve(strict=False)
        if artifact_root != project_root / "artifacts" or run_root != project_root / "run_work":
            raise ValueError("Training lineage directory escaped the project scope")
        if not scope.workspace_override and project_root.parent.name != f"project-{scope.project_id}":
            raise ValueError("Training lineage directory belongs to another project")
        artifacts = ArtifactReader(artifact_root)
    except (OSError, ValueError, RuntimeError):
        return CanvasTrainingLineage(issues=("invalid_training_scope",))
    versions, memberships, dataset_issues = read_canvas_dataset_lineage(
        artifacts, receipts, check_cancelled=check_cancelled,
    )
    check_cancelled()
    runs, models, training_issues = read_canvas_training_runs(
        artifacts, run_root, versions, check_cancelled=check_cancelled,
    )
    check_cancelled()
    return CanvasTrainingLineage(memberships, versions, runs, models, tuple(sorted(set(dataset_issues + training_issues))))


__all__ = ["CanvasTrainingScope", "CanvasImportReference", "CanvasTrainingLineage", "read_canvas_training_lineage"]
