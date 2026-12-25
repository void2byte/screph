"""Project-artifact adapter for the existing Plan 38E review owner."""

from __future__ import annotations

import shutil
from pathlib import Path

from screen_selector.cv.mode_markup_store import (
    ModeMarkupStore,
    StoredModeMarkupPackage,
)
from screen_selector.cv.tracking.review import (
    TEMPORAL_TRACKING_CATALOG_ID,
    TemporalTrackCandidateSet,
    TemporalTrackReviewDecision,
)

from project_core.storage import ArtifactStore
from .project_cv_store import resolve_project_path


class TemporalTrackingReviewPreservationError(RuntimeError):
    """The existing review owner cannot be carried into a project save."""


class SelectorTemporalTrackingReviewPort:
    """Resolve one project-scoped ModeMarkupStore on every operation."""

    def __init__(self, data_manager) -> None:
        if data_manager is None:
            raise TypeError("Selector data_manager is required.")
        self._data_manager = data_manager

    def persist_temporal_track_candidates(
        self,
        package: TemporalTrackCandidateSet,
    ) -> StoredModeMarkupPackage:
        return self._store().persist_temporal_track_candidates(package)

    def read_temporal_track_candidates(
        self,
        *,
        source_id: str,
    ) -> TemporalTrackCandidateSet:
        return self._store().read_temporal_track_candidates(
            source_id=source_id,
        )

    def append_temporal_track_review_decision(
        self,
        decision: TemporalTrackReviewDecision,
    ) -> TemporalTrackReviewDecision:
        return self._store().append_temporal_track_review_decision(decision)

    def append_temporal_track_review_decisions(
        self,
        decisions: tuple[TemporalTrackReviewDecision, ...],
    ) -> tuple[TemporalTrackReviewDecision, ...]:
        return self._store().append_temporal_track_review_decisions(decisions)

    def latest_temporal_track_review_by_candidate(
        self,
        *,
        source_id: str,
    ) -> dict[str, TemporalTrackReviewDecision]:
        return self._store().latest_temporal_track_review_by_candidate(
            source_id=source_id,
        )

    def _store(self) -> ModeMarkupStore:
        project_dir = str(
            getattr(self._data_manager, "current_project_dir", "") or ""
        ).strip()
        artifact_root_rel = str(
            getattr(
                self._data_manager,
                "current_artifact_root_rel",
                "",
            )
            or ""
        ).strip()
        project_id = str(
            getattr(self._data_manager, "current_project_id", "") or ""
        ).strip()
        if not project_dir or not artifact_root_rel or not project_id:
            raise LookupError(
                "Current project artifact storage is unavailable for "
                "tracking review."
            )
        artifact_root = resolve_project_path(project_dir, artifact_root_rel)
        if artifact_root is None:
            raise LookupError(
                "Current tracking review artifact root is invalid."
            )
        root = Path(artifact_root) / "review" / "temporal_tracking"
        return ModeMarkupStore.at(
            root,
            session_id=project_id,
            type_catalog_id=TEMPORAL_TRACKING_CATALOG_ID,
        )


def preserve_temporal_tracking_review(
    *,
    source_project_dir: str,
    source_artifact_root_ref: str,
    project_id: str,
    destination_store: ArtifactStore,
) -> tuple[str, ...]:
    """Copy one validated review owner into a prepared project artifact root."""

    normalized_project_id = str(project_id or "").strip()
    if not normalized_project_id:
        raise TemporalTrackingReviewPreservationError(
            "tracking review preservation requires project_id"
        )
    source_root = resolve_project_path(
        source_project_dir,
        source_artifact_root_ref,
    )
    if source_root is None:
        return ()
    source_review_root = Path(source_root) / "review" / "temporal_tracking"
    if not source_review_root.exists():
        return ()
    if not source_review_root.is_dir():
        raise TemporalTrackingReviewPreservationError(
            "tracking review artifact path is not a directory"
        )

    try:
        source_ids = _validate_review_store(
            source_review_root,
            project_id=normalized_project_id,
        )
        destination_review_root = (
            destination_store.root_dir / "review" / "temporal_tracking"
        )
        if destination_review_root.exists():
            raise FileExistsError(
                "prepared tracking review destination already exists"
            )
        destination_review_root.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_review_root, destination_review_root)
        copied_source_ids = _validate_review_store(
            destination_review_root,
            project_id=normalized_project_id,
        )
        if copied_source_ids != source_ids:
            raise ValueError(
                "copied tracking review sources do not match the source owner"
            )
    except (OSError, TypeError, ValueError) as exc:
        raise TemporalTrackingReviewPreservationError(
            "tracking review owner is unavailable or invalid"
        ) from exc
    return source_ids


def _validate_review_store(
    root: Path,
    *,
    project_id: str,
) -> tuple[str, ...]:
    store = ModeMarkupStore.at(
        root,
        session_id=project_id,
        type_catalog_id=TEMPORAL_TRACKING_CATALOG_ID,
    )
    manifest = store.read_manifest()
    raw_source_ids = manifest.get("sources", [])
    if not isinstance(raw_source_ids, list):
        raise ValueError("tracking review manifest sources must be a list")
    source_ids = tuple(str(item or "").strip() for item in raw_source_ids)
    if any(not item for item in source_ids) or len(set(source_ids)) != len(
        source_ids
    ):
        raise ValueError("tracking review manifest sources are invalid")
    for source_id in source_ids:
        store.read_temporal_track_candidates(source_id=source_id)
        store.latest_temporal_track_review_by_candidate(source_id=source_id)
    return source_ids


__all__ = [
    "SelectorTemporalTrackingReviewPort",
    "TemporalTrackingReviewPreservationError",
    "preserve_temporal_tracking_review",
]
