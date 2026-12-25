"""Read-only adapter from the Plan 38E review owner to tracking projection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol

from .review import (
    TemporalTrackCandidateSet,
    TemporalTrackReviewDecision,
)


class TemporalTrackingReviewRepositoryLike(Protocol):
    def read_temporal_track_candidates(
        self,
        *,
        source_id: str,
    ) -> TemporalTrackCandidateSet: ...

    def latest_temporal_track_review_by_candidate(
        self,
        *,
        source_id: str,
    ) -> dict[str, TemporalTrackReviewDecision]: ...


@dataclass(frozen=True, slots=True)
class TemporalTrackingReviewQueryAdapter:
    """Expose latest owner-validated decisions without review authority."""

    repository: TemporalTrackingReviewRepositoryLike

    def get_review_statuses(
        self,
        run_id: str,
        candidate_ids: tuple[str, ...],
    ) -> Mapping[str, str]:
        normalized_run = str(run_id or "").strip()
        if not normalized_run:
            raise ValueError("run_id must not be empty.")
        requested = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(candidate_ids or ())
                if str(item).strip()
            )
        )
        package = self.repository.read_temporal_track_candidates(
            source_id=normalized_run,
        )
        if package.run_id != normalized_run:
            raise ValueError(
                "Temporal review package references another run."
            )
        package_ids = {item.candidate_id for item in package.candidates}
        if any(item not in package_ids for item in requested):
            raise ValueError(
                "Tracking projection is incompatible with the persisted "
                "candidate set."
            )
        latest = self.repository.latest_temporal_track_review_by_candidate(
            source_id=normalized_run,
        )
        return {
            candidate_id: (
                latest[candidate_id].decision
                if candidate_id in latest
                else "unreviewed"
            )
            for candidate_id in requested
        }


__all__ = [
    "TemporalTrackingReviewQueryAdapter",
    "TemporalTrackingReviewRepositoryLike",
]
