"""Desktop composition of Selector, dataset, and experiment snapshot owners."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from uuid import UUID

from learning_data import freeze_dataset_catalog
from project_core import (
    ArtifactSnapshotCollector,
    ArtifactStore,
    FrozenProjectSnapshotBundle,
    ProjectSnapshotContext,
    export_frozen_project_snapshot,
)
from screen_selector.selector.persistence.frozen_snapshot import (
    freeze_selector_markup,
)
from training_experiments import freeze_experiment_catalog


def export_learning_project_snapshot(
    project_file_path: str | Path,
    scope_root: str | Path,
    destination_directory: str | Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> FrozenProjectSnapshotBundle:
    """Publish one GUI-exportable immutable cut of all current project owners."""

    checkpoint = checkpoint or (lambda: None)
    project_path = Path(project_file_path).expanduser().resolve(strict=True)
    payload = json.loads(project_path.read_text(encoding="utf-8"))
    project_info = payload.get("project_info") if isinstance(payload, dict) else None
    raw_project_id = (
        str(project_info.get("project_id") or "").strip()
        if isinstance(project_info, dict)
        else ""
    )
    try:
        project_id = str(UUID(raw_project_id))
    except (TypeError, ValueError) as error:
        raise ValueError("Frozen project export requires a canonical project UUID") from error
    if raw_project_id != project_id:
        raise ValueError("Frozen project export requires a canonical project UUID")

    scope = Path(scope_root).expanduser().resolve(strict=True)
    source_artifacts = ArtifactStore((scope / "artifacts").resolve(strict=True))
    collector_box: dict[str, ArtifactSnapshotCollector] = {}

    def collector(context: ProjectSnapshotContext) -> ArtifactSnapshotCollector:
        existing = collector_box.get("collector")
        if existing is None:
            existing = ArtifactSnapshotCollector(source_artifacts, context.artifacts)
            collector_box["collector"] = existing
        return existing

    return export_frozen_project_snapshot(
        destination_directory,
        project_id=project_id,
        module_freezers=(
            lambda context: freeze_selector_markup(
                project_path,
                context,
                checkpoint=checkpoint,
            ),
            lambda context: freeze_dataset_catalog(
                scope,
                context,
                collector(context),
                checkpoint=checkpoint,
            ),
            lambda context: freeze_experiment_catalog(
                scope,
                context,
                collector(context),
                checkpoint=checkpoint,
            ),
        ),
    )


__all__ = ["export_learning_project_snapshot"]
