"""Qt-free Sequence commands for Plan 38E tracking review and Selector apply."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
from typing import Protocol
from uuid import uuid4

from screen_selector.cv.result_store.temporal_retention import (
    acquire_temporal_run_reader_lease,
)

from screen_selector.cv.temporal.candidate_apply import (
    TemporalReviewedTrackBatchApplyPlan,
    TemporalTrackApplyEligibilityStatus,
    TemporalTrackApplyPreflightError,
    apply_reviewed_temporal_track_batch_plan,
    build_temporal_track_candidate_set,
    prepare_reviewed_temporal_track_batch_apply,
)
from screen_selector.cv.temporal.contracts import TemporalProjectBinding
from screen_selector.cv.tracking.review import (
    TemporalTrackCandidateSet,
    TemporalTrackReviewDecision,
)
from screen_selector.selector.application.temporal_markup_service import (
    TemporalMarkupRevisionConflict,
    TemporalMarkupService,
)
from screen_selector.selector.domain.temporal_markup import (
    TemporalIdentityLineage,
)

from ..contracts import SequenceContext, SequencePresentationStatus


class SequenceTrackingReviewOwnerLike(Protocol):
    def persist_temporal_track_candidates(
        self,
        package: TemporalTrackCandidateSet,
    ) -> object: ...

    def read_temporal_track_candidates(
        self,
        *,
        source_id: str,
    ) -> TemporalTrackCandidateSet: ...

    def append_temporal_track_review_decisions(
        self,
        decisions: tuple[TemporalTrackReviewDecision, ...],
    ) -> tuple[TemporalTrackReviewDecision, ...]: ...

    def latest_temporal_track_review_by_candidate(
        self,
        *,
        source_id: str,
    ) -> dict[str, TemporalTrackReviewDecision]: ...


class SequenceTrackingCommandUnavailable(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        issue_code: str,
        status: SequencePresentationStatus = (
            SequencePresentationStatus.UNAVAILABLE
        ),
        missing_candidate_ids: tuple[str, ...] = (),
        deferred_candidate_ids: tuple[str, ...] = (),
        blocking_candidate_ids: tuple[str, ...] = (),
    ) -> None:
        super().__init__(str(message or "").strip())
        self.issue_code = str(issue_code or "").strip()
        if not self.issue_code:
            raise ValueError("Tracking command issue_code is required.")
        self.status = (
            status
            if isinstance(status, SequencePresentationStatus)
            else SequencePresentationStatus(str(status))
        )
        self.issue_codes = (self.issue_code,)
        self.missing_candidate_ids = _normalized_values(
            missing_candidate_ids
        )
        self.deferred_candidate_ids = _normalized_values(
            deferred_candidate_ids
        )
        self.blocking_candidate_ids = _normalized_values(
            (
                *blocking_candidate_ids,
                *self.missing_candidate_ids,
                *self.deferred_candidate_ids,
            )
        )


@dataclass(frozen=True, slots=True)
class SequenceTrackingReviewCommandResult:
    run_id: str
    candidate_set_digest: str
    decisions: tuple[TemporalTrackReviewDecision, ...]

    def __post_init__(self) -> None:
        if not str(self.run_id or "").strip():
            raise ValueError("Tracking review result run_id is required.")
        if not self.decisions:
            raise ValueError(
                "Tracking review result requires persisted decisions."
            )


@dataclass(frozen=True, slots=True)
class SequenceTrackingApplyResult:
    revision: int
    track_ids: tuple[str, ...]
    candidate_set_digest: str

    def __post_init__(self) -> None:
        if self.revision <= 0:
            raise ValueError("Tracking apply revision must be positive.")
        if not self.track_ids:
            raise ValueError("Tracking apply result requires track ids.")


@dataclass(frozen=True, slots=True)
class SequenceTrackingBatchPreviewResult:
    run_id: str
    status: SequencePresentationStatus
    plan: TemporalReviewedTrackBatchApplyPlan | None = None
    issue_codes: tuple[str, ...] = ()
    missing_candidate_ids: tuple[str, ...] = ()
    deferred_candidate_ids: tuple[str, ...] = ()
    blocking_candidate_ids: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        if not run_id:
            raise ValueError("Tracking batch preview run_id is required.")
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        issue_codes = _normalized_values(self.issue_codes)
        missing = _normalized_values(self.missing_candidate_ids)
        deferred = _normalized_values(self.deferred_candidate_ids)
        blocking = _normalized_values(
            (*self.blocking_candidate_ids, *missing, *deferred)
        )
        message = str(self.message or "").strip()
        if len(message) > 2048:
            raise ValueError("Tracking batch preview message exceeds its bound.")
        if status is SequencePresentationStatus.READY:
            if not isinstance(
                self.plan,
                TemporalReviewedTrackBatchApplyPlan,
            ):
                raise TypeError(
                    "Ready tracking batch preview requires a typed plan."
                )
            if issue_codes or blocking:
                raise ValueError(
                    "Ready tracking batch preview cannot expose blockers."
                )
        elif self.plan is not None or not issue_codes:
            raise ValueError(
                "Unavailable tracking batch preview requires issues and no plan."
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(self, "missing_candidate_ids", missing)
        object.__setattr__(self, "deferred_candidate_ids", deferred)
        object.__setattr__(self, "blocking_candidate_ids", blocking)
        object.__setattr__(self, "message", message)

    @property
    def eligible(self) -> bool:
        return self.status is SequencePresentationStatus.READY


@dataclass(frozen=True, slots=True)
class SequenceTrackingIdentityReassignPreview:
    run_id: str
    status: SequencePresentationStatus
    candidate_id: str = ""
    source_track_id: str = ""
    target_track_id: str = ""
    candidate_set_digest: str = ""
    candidate_digest: str = ""
    review_decision_digest: str = ""
    canonical_revision: int = 0
    lineage: TemporalIdentityLineage | None = None
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        if not run_id:
            raise ValueError("Identity reassign preview run_id is required.")
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        issue_codes = _normalized_values(self.issue_codes)
        message = str(self.message or "").strip()
        if len(message) > 2048:
            raise ValueError("Identity reassign preview message exceeds its bound.")
        if status is SequencePresentationStatus.READY:
            if not all(
                str(value or "").strip()
                for value in (
                    self.candidate_id,
                    self.source_track_id,
                    self.target_track_id,
                    self.candidate_set_digest,
                    self.candidate_digest,
                    self.review_decision_digest,
                )
            ):
                raise ValueError(
                    "Ready identity reassign preview requires exact identities."
                )
            if self.canonical_revision < 0:
                raise ValueError(
                    "Identity reassign preview canonical revision is invalid."
                )
            if not isinstance(self.lineage, TemporalIdentityLineage):
                raise TypeError(
                    "Ready identity reassign preview requires lineage."
                )
            if issue_codes:
                raise ValueError(
                    "Ready identity reassign preview cannot expose blockers."
                )
        elif self.lineage is not None or not issue_codes:
            raise ValueError(
                "Unavailable identity reassign preview requires typed issues."
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "candidate_id", str(self.candidate_id or "").strip())
        object.__setattr__(
            self,
            "source_track_id",
            str(self.source_track_id or "").strip(),
        )
        object.__setattr__(
            self,
            "target_track_id",
            str(self.target_track_id or "").strip(),
        )
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(self, "message", message)

    @property
    def eligible(self) -> bool:
        return self.status is SequencePresentationStatus.READY


@dataclass(frozen=True, slots=True)
class SequenceTrackingIdentityApplyResult:
    revision: int
    run_id: str
    candidate_id: str
    source_track_id: str
    target_track_id: str
    invalidation_decision_id: str

    def __post_init__(self) -> None:
        if self.revision <= 0:
            raise ValueError("Identity apply revision must be positive.")
        if not all(
            str(value or "").strip()
            for value in (
                self.run_id,
                self.candidate_id,
                self.source_track_id,
                self.target_track_id,
                self.invalidation_decision_id,
            )
        ):
            raise ValueError("Identity apply result identity is incomplete.")


@dataclass(frozen=True, slots=True)
class SequenceTrackingIdentitySplitPreview:
    run_id: str
    status: SequencePresentationStatus
    candidate_id: str = ""
    source_track_id: str = ""
    new_track_id: str = ""
    split_ordinal: int = 0
    candidate_set_digest: str = ""
    candidate_digest: str = ""
    review_decision_digest: str = ""
    canonical_revision: int = 0
    left_observation_count: int = 0
    right_observation_count: int = 0
    lineages: tuple[TemporalIdentityLineage, ...] = ()
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        candidate_id = str(self.candidate_id or "").strip()
        source_track_id = str(self.source_track_id or "").strip()
        new_track_id = str(self.new_track_id or "").strip()
        candidate_set_digest = str(
            self.candidate_set_digest or ""
        ).strip()
        candidate_digest = str(self.candidate_digest or "").strip()
        review_digest = str(
            self.review_decision_digest or ""
        ).strip()
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        if isinstance(self.split_ordinal, bool) or not isinstance(
            self.split_ordinal,
            int,
        ):
            raise TypeError(
                "Identity split preview ordinal must be an integer."
            )
        split_ordinal = self.split_ordinal
        canonical_revision = int(self.canonical_revision)
        left_count = int(self.left_observation_count)
        right_count = int(self.right_observation_count)
        lineages = tuple(self.lineages or ())
        issue_codes = _normalized_values(self.issue_codes)
        message = str(self.message or "").strip()
        if not run_id:
            raise ValueError("Identity split preview run_id is required.")
        if len(message) > 2048:
            raise ValueError("Identity split preview message exceeds its bound.")
        if status is SequencePresentationStatus.READY:
            if not all(
                (
                    candidate_id,
                    source_track_id,
                    new_track_id,
                    candidate_set_digest,
                    candidate_digest,
                    review_digest,
                )
            ):
                raise ValueError(
                    "Ready identity split preview requires exact identities."
                )
            if source_track_id == new_track_id:
                raise ValueError(
                    "Identity split preview requires a new track identity."
                )
            if canonical_revision < 0 or left_count <= 0 or right_count <= 0:
                raise ValueError(
                    "Identity split preview boundaries are invalid."
                )
            if (
                len(lineages) != 2
                or any(
                    not isinstance(item, TemporalIdentityLineage)
                    for item in lineages
                )
            ):
                raise TypeError(
                    "Ready identity split preview requires two lineages."
                )
            target_ids = (source_track_id, new_track_id)
            if any(
                item.operation != "split"
                or item.source_track_ids != (source_track_id,)
                or item.target_track_ids != target_ids
                or item.canonical_revision != canonical_revision + 1
                for item in lineages
            ) or tuple(item.role for item in lineages) != (
                "left",
                "right",
            ):
                raise ValueError(
                    "Identity split lineages do not match the preview."
                )
            if issue_codes:
                raise ValueError(
                    "Ready identity split preview cannot expose blockers."
                )
        elif lineages or not issue_codes:
            raise ValueError(
                "Unavailable identity split preview requires typed issues."
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "candidate_id", candidate_id)
        object.__setattr__(self, "source_track_id", source_track_id)
        object.__setattr__(self, "new_track_id", new_track_id)
        object.__setattr__(self, "split_ordinal", split_ordinal)
        object.__setattr__(
            self,
            "candidate_set_digest",
            candidate_set_digest,
        )
        object.__setattr__(self, "candidate_digest", candidate_digest)
        object.__setattr__(
            self,
            "review_decision_digest",
            review_digest,
        )
        object.__setattr__(self, "canonical_revision", canonical_revision)
        object.__setattr__(
            self,
            "left_observation_count",
            left_count,
        )
        object.__setattr__(
            self,
            "right_observation_count",
            right_count,
        )
        object.__setattr__(self, "lineages", lineages)
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(self, "message", message)

    @property
    def eligible(self) -> bool:
        return self.status is SequencePresentationStatus.READY


@dataclass(frozen=True, slots=True)
class SequenceTrackingIdentitySplitApplyResult:
    revision: int
    run_id: str
    candidate_id: str
    source_track_id: str
    new_track_id: str
    split_ordinal: int
    invalidation_decision_id: str

    def __post_init__(self) -> None:
        if int(self.revision) <= 0:
            raise ValueError("Identity split revision must be positive.")
        values = tuple(
            str(value or "").strip()
            for value in (
                self.run_id,
                self.candidate_id,
                self.source_track_id,
                self.new_track_id,
                self.invalidation_decision_id,
            )
        )
        if not all(values):
            raise ValueError("Identity split result identity is incomplete.")
        if values[2] == values[3]:
            raise ValueError("Identity split result requires distinct tracks.")
        object.__setattr__(self, "revision", int(self.revision))
        object.__setattr__(self, "run_id", values[0])
        object.__setattr__(self, "candidate_id", values[1])
        object.__setattr__(self, "source_track_id", values[2])
        object.__setattr__(self, "new_track_id", values[3])
        if isinstance(self.split_ordinal, bool) or not isinstance(
            self.split_ordinal,
            int,
        ):
            raise TypeError(
                "Identity split result ordinal must be an integer."
            )
        object.__setattr__(self, "split_ordinal", self.split_ordinal)
        object.__setattr__(
            self,
            "invalidation_decision_id",
            values[4],
        )


@dataclass(frozen=True, slots=True)
class SequenceTrackingIdentityMergePreview:
    run_id: str
    status: SequencePresentationStatus
    candidate_ids: tuple[str, ...] = ()
    source_track_ids: tuple[str, ...] = ()
    candidate_set_digest: str = ""
    candidate_digests: tuple[str, ...] = ()
    review_decision_digests: tuple[str, ...] = ()
    canonical_revision: int = 0
    overlap_policy: str = "reject"
    lineage: TemporalIdentityLineage | None = None
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        if not run_id:
            raise ValueError("Identity merge preview run_id is required.")
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        candidate_ids = _normalized_values(self.candidate_ids)
        source_ids = _normalized_values(self.source_track_ids)
        candidate_digests = _normalized_values(self.candidate_digests)
        review_digests = _normalized_values(self.review_decision_digests)
        issue_codes = _normalized_values(self.issue_codes)
        candidate_set_digest = str(self.candidate_set_digest or "").strip()
        canonical_revision = int(self.canonical_revision)
        overlap_policy = str(self.overlap_policy or "").strip()
        message = str(self.message or "").strip()
        if len(message) > 2048:
            raise ValueError("Identity merge preview message exceeds its bound.")
        if status is SequencePresentationStatus.READY:
            if (
                len(candidate_ids) != 2
                or len(source_ids) != 2
                or len(candidate_digests) != 2
                or len(review_digests) != 2
                or not candidate_set_digest
            ):
                raise ValueError(
                    "Ready identity merge preview requires two exact identities."
                )
            if canonical_revision < 0:
                raise ValueError(
                    "Identity merge preview canonical revision is invalid."
                )
            if overlap_policy not in {
                "reject",
                "prefer_primary",
                "prefer_manual",
            }:
                raise ValueError("Identity merge overlap policy is invalid.")
            if not isinstance(self.lineage, TemporalIdentityLineage):
                raise TypeError("Ready identity merge preview requires lineage.")
            if (
                self.lineage.operation != "merge"
                or self.lineage.source_track_ids != source_ids
                or self.lineage.target_track_ids != (source_ids[0],)
                or self.lineage.canonical_revision != canonical_revision + 1
            ):
                raise ValueError(
                    "Identity merge lineage does not match the preview."
                )
            if issue_codes:
                raise ValueError(
                    "Ready identity merge preview cannot expose blockers."
                )
        elif self.lineage is not None or not issue_codes:
            raise ValueError(
                "Unavailable identity merge preview requires typed issues."
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "candidate_ids", candidate_ids)
        object.__setattr__(self, "source_track_ids", source_ids)
        object.__setattr__(
            self,
            "candidate_set_digest",
            candidate_set_digest,
        )
        object.__setattr__(self, "candidate_digests", candidate_digests)
        object.__setattr__(
            self,
            "review_decision_digests",
            review_digests,
        )
        object.__setattr__(self, "canonical_revision", canonical_revision)
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(self, "overlap_policy", overlap_policy)
        object.__setattr__(self, "message", message)

    @property
    def eligible(self) -> bool:
        return self.status is SequencePresentationStatus.READY


@dataclass(frozen=True, slots=True)
class SequenceTrackingIdentityMergeApplyResult:
    revision: int
    run_id: str
    candidate_ids: tuple[str, ...]
    primary_track_id: str
    secondary_track_id: str
    invalidation_decision_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.revision <= 0:
            raise ValueError("Identity merge revision must be positive.")
        candidate_ids = _normalized_values(self.candidate_ids)
        invalidation_ids = _normalized_values(
            self.invalidation_decision_ids
        )
        run_id = str(self.run_id or "").strip()
        primary_track_id = str(self.primary_track_id or "").strip()
        secondary_track_id = str(self.secondary_track_id or "").strip()
        if len(candidate_ids) != 2:
            raise ValueError("Identity merge result requires two candidates.")
        if not all((run_id, primary_track_id, secondary_track_id)):
            raise ValueError("Identity merge result identity is incomplete.")
        if primary_track_id == secondary_track_id:
            raise ValueError("Identity merge result requires distinct tracks.")
        if len(invalidation_ids) != 2:
            raise ValueError(
                "Identity merge result requires two invalidation decisions."
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "candidate_ids", candidate_ids)
        object.__setattr__(self, "primary_track_id", primary_track_id)
        object.__setattr__(self, "secondary_track_id", secondary_track_id)
        object.__setattr__(
            self,
            "invalidation_decision_ids",
            invalidation_ids,
        )


def _normalized_values(values) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            str(item).strip()
            for item in tuple(values or ())
            if str(item).strip()
        )
    )


class SequenceTrackingReviewAdapter:
    """Orchestrate existing owners without storing review state in Qt."""

    def __init__(
        self,
        *,
        query_service,
        review_owner: SequenceTrackingReviewOwnerLike,
        markup_service: Callable[[], TemporalMarkupService],
        project_binding: Callable[[], TemporalProjectBinding],
        current_revisions: Callable[[SequenceContext], Mapping[str, str]],
    ) -> None:
        if query_service is None or review_owner is None:
            raise TypeError(
                "Tracking review query_service and review_owner are required."
            )
        for callback, label in (
            (markup_service, "markup_service"),
            (project_binding, "project_binding"),
            (current_revisions, "current_revisions"),
        ):
            if not callable(callback):
                raise TypeError(f"{label} must be callable.")
        self._query_service = query_service
        self._review_owner = review_owner
        self._markup_service = markup_service
        self._project_binding = project_binding
        self._current_revisions = current_revisions
        self._review_lease = None

    @property
    def active_review_run_id(self) -> str:
        lease = self._review_lease
        return (
            ""
            if lease is None or bool(getattr(lease, "closed", True))
            else str(getattr(lease, "run_id", "") or "")
        )

    def open_review(self, run_id: str) -> None:
        normalized = str(run_id or "").strip()
        if not normalized:
            raise ValueError("Tracking review requires run_id.")
        if self.active_review_run_id == normalized:
            return
        self.close_review()
        root = getattr(self._query_service, "root", None)
        if root is None:
            raise SequenceTrackingCommandUnavailable(
                "Temporal result store does not expose reader retention.",
                issue_code="temporal_tracking_reader_lease_unavailable",
            )
        self._review_lease = acquire_temporal_run_reader_lease(
            root,
            normalized,
        )

    def close_review(self) -> None:
        lease = self._review_lease
        self._review_lease = None
        if lease is not None:
            lease.close()

    def record_decision(
        self,
        context: SequenceContext,
        run_id: str,
        candidate_ids: tuple[str, ...],
        *,
        decision: str,
        reviewer: str = "local_operator",
        reason_code: str = "",
        labels: Mapping[str, str] | None = None,
    ) -> SequenceTrackingReviewCommandResult:
        binding, revisions = self._validated_context(context)
        normalized_run = str(run_id or "").strip()
        selected = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(candidate_ids or ())
                if str(item).strip()
            )
        )
        if not normalized_run or not selected:
            raise ValueError(
                "Tracking review requires a run and selected candidates."
            )
        self.open_review(normalized_run)
        current = build_temporal_track_candidate_set(
            run_id=normalized_run,
            query_service=self._query_service,
            source_id=normalized_run,
            labels=labels,
            current_project_binding=binding,
            current_timeline_id=context.timeline_id,
            current_timeline_revision=context.timeline_revision,
            current_revisions=revisions,
        )
        package = self._persist_or_validate(current)
        decisions = tuple(
            TemporalTrackReviewDecision(
                decision_id=f"tracking-review-{uuid4().hex}",
                source_id=package.source_id,
                candidate_set_digest=package.candidate_set_digest,
                candidate_id=candidate_id,
                candidate_digest=package.candidate(
                    candidate_id
                ).candidate_digest,
                decision=decision,
                reviewer=reviewer,
                reason_code=reason_code,
            )
            for candidate_id in selected
        )
        persisted = (
            self._review_owner.append_temporal_track_review_decisions(
                decisions
            )
        )
        return SequenceTrackingReviewCommandResult(
            run_id=normalized_run,
            candidate_set_digest=package.candidate_set_digest,
            decisions=tuple(persisted),
        )

    def prepare_batch(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> TemporalReviewedTrackBatchApplyPlan:
        normalized_run = str(run_id or "").strip()
        self.open_review(normalized_run)
        binding, revisions = self._validated_context(context)
        return prepare_reviewed_temporal_track_batch_apply(
            run_id=normalized_run,
            source_id=normalized_run,
            query_service=self._query_service,
            review_store=self._review_owner,
            markup_service=self._markup_service(),
            current_project_binding=binding,
            current_timeline_id=context.timeline_id,
            current_timeline_revision=context.timeline_revision,
            current_revisions=revisions,
        )

    def preview_batch(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceTrackingBatchPreviewResult:
        normalized_run = str(run_id or "").strip()
        if not normalized_run:
            raise ValueError("Tracking batch preview requires run_id.")
        try:
            plan = self.prepare_batch(context, normalized_run)
        except SequenceTrackingCommandUnavailable as exc:
            return SequenceTrackingBatchPreviewResult(
                run_id=normalized_run,
                status=exc.status,
                issue_codes=exc.issue_codes,
                missing_candidate_ids=exc.missing_candidate_ids,
                deferred_candidate_ids=exc.deferred_candidate_ids,
                blocking_candidate_ids=exc.blocking_candidate_ids,
                message=str(exc),
            )
        except TemporalTrackApplyPreflightError as exc:
            return SequenceTrackingBatchPreviewResult(
                run_id=normalized_run,
                status=_presentation_status_from_preflight(exc),
                issue_codes=(exc.issue_code,),
                missing_candidate_ids=exc.missing_candidate_ids,
                deferred_candidate_ids=exc.deferred_candidate_ids,
                blocking_candidate_ids=exc.blocking_candidate_ids,
                message=str(exc),
            )
        except LookupError:
            return SequenceTrackingBatchPreviewResult(
                run_id=normalized_run,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "temporal_tracking_review_package_unavailable",
                ),
                message=(
                    "Tracking review session has no persisted candidate set."
                ),
            )
        except ValueError as exc:
            return self._failed_preview(normalized_run, exc)
        except Exception as exc:
            return self._failed_preview(normalized_run, exc)
        return SequenceTrackingBatchPreviewResult(
            run_id=normalized_run,
            status=SequencePresentationStatus.READY,
            plan=plan,
        )

    def apply_batch(
        self,
        context: SequenceContext,
        plan: TemporalReviewedTrackBatchApplyPlan,
    ) -> SequenceTrackingApplyResult:
        binding, revisions = self._validated_context(context)
        try:
            snapshot = apply_reviewed_temporal_track_batch_plan(
                plan,
                query_service=self._query_service,
                review_store=self._review_owner,
                markup_service=self._markup_service(),
                current_project_binding=binding,
                current_timeline_id=context.timeline_id,
                current_timeline_revision=context.timeline_revision,
                current_revisions=revisions,
            )
        except TemporalTrackApplyPreflightError as exc:
            raise _command_unavailable_from_preflight(exc) from exc
        except TemporalMarkupRevisionConflict as exc:
            raise SequenceTrackingCommandUnavailable(
                str(exc),
                issue_code=str(
                    getattr(
                        exc,
                        "issue_code",
                        "temporal_tracking_canonical_revision_changed",
                    )
                ),
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=tuple(
                    item[0] for item in plan.review_decisions
                ),
            ) from exc
        result = SequenceTrackingApplyResult(
            revision=snapshot.revision,
            track_ids=tuple(
                item.track_id for item in plan.selector_plan.tracks
            ),
            candidate_set_digest=plan.candidate_set_digest,
        )
        self.close_review()
        return result

    def preview_identity_reassign(
        self,
        context: SequenceContext,
        run_id: str,
        candidate_id: str,
        new_track_id: str,
        *,
        reason_code: str = "identity_reassigned",
    ) -> SequenceTrackingIdentityReassignPreview:
        normalized_run = str(run_id or "").strip()
        normalized_candidate = str(candidate_id or "").strip()
        normalized_target = str(new_track_id or "").strip()
        if not normalized_run or not normalized_candidate or not normalized_target:
            raise ValueError(
                "Identity reassign preview requires run, candidate and target."
            )
        try:
            binding, revisions = self._validated_context(context)
            package = self._persist_or_validate(
                build_temporal_track_candidate_set(
                    run_id=normalized_run,
                    query_service=self._query_service,
                    source_id=normalized_run,
                    current_project_binding=binding,
                    current_timeline_id=context.timeline_id,
                    current_timeline_revision=context.timeline_revision,
                    current_revisions=revisions,
                )
            )
            candidate = package.candidate(candidate_id=normalized_candidate)
            latest = self._review_owner.latest_temporal_track_review_by_candidate(
                source_id=package.source_id,
            ).get(normalized_candidate)
            if latest is None or latest.decision != "accepted":
                raise SequenceTrackingCommandUnavailable(
                    "Identity reassign requires an accepted candidate review.",
                    issue_code="temporal_tracking_identity_review_required",
                    blocking_candidate_ids=(normalized_candidate,),
                )
            markup = self._markup_service()
            canonical = markup.snapshot()
            source_track = next(
                (
                    item
                    for item in canonical.tracks
                    if item.track_id == candidate.track_id
                ),
                None,
            )
            if source_track is None:
                raise SequenceTrackingCommandUnavailable(
                    "Accepted candidate has no matching canonical identity.",
                    issue_code="temporal_tracking_identity_source_unavailable",
                    blocking_candidate_ids=(normalized_candidate,),
                )
            if any(item.track_id == normalized_target for item in canonical.tracks):
                raise SequenceTrackingCommandUnavailable(
                    "Identity reassign target already exists.",
                    issue_code="temporal_tracking_identity_target_exists",
                    blocking_candidate_ids=(normalized_candidate,),
                )
            if normalized_target == source_track.track_id:
                raise SequenceTrackingCommandUnavailable(
                    "Identity reassign target must differ from source.",
                    issue_code="temporal_tracking_identity_target_unchanged",
                    blocking_candidate_ids=(normalized_candidate,),
                )
            lineage = TemporalIdentityLineage(
                operation="reassign",
                source_track_ids=(source_track.track_id,),
                target_track_ids=(normalized_target,),
                canonical_revision=canonical.revision + 1,
                reason_code=reason_code,
            )
            return SequenceTrackingIdentityReassignPreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.READY,
                candidate_id=normalized_candidate,
                source_track_id=source_track.track_id,
                target_track_id=normalized_target,
                candidate_set_digest=package.candidate_set_digest,
                candidate_digest=candidate.candidate_digest,
                review_decision_digest=latest.decision_digest,
                canonical_revision=canonical.revision,
                lineage=lineage,
            )
        except SequenceTrackingCommandUnavailable as exc:
            return SequenceTrackingIdentityReassignPreview(
                run_id=normalized_run,
                status=exc.status,
                issue_codes=exc.issue_codes,
                message=str(exc),
            )
        except LookupError as exc:
            return SequenceTrackingIdentityReassignPreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=("temporal_tracking_identity_candidate_unavailable",),
                message=str(exc),
            )
        except Exception as exc:
            return SequenceTrackingIdentityReassignPreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.FAILED,
                issue_codes=("temporal_tracking_identity_preview_failed",),
                message=str(exc)[:2048],
            )

    def apply_identity_reassign(
        self,
        context: SequenceContext,
        preview: SequenceTrackingIdentityReassignPreview,
        *,
        reviewer: str = "local_operator",
    ) -> SequenceTrackingIdentityApplyResult:
        if not isinstance(preview, SequenceTrackingIdentityReassignPreview):
            raise TypeError("Identity reassign preview has an invalid type.")
        if not preview.eligible:
            raise SequenceTrackingCommandUnavailable(
                preview.message or "Identity reassign preview is unavailable.",
                issue_code=(preview.issue_codes[0] or "temporal_tracking_identity_preview_unavailable"),
                status=preview.status,
                blocking_candidate_ids=(preview.candidate_id,),
            )
        binding, revisions = self._validated_context(context)
        package = self._persist_or_validate(
            build_temporal_track_candidate_set(
                run_id=preview.run_id,
                query_service=self._query_service,
                source_id=preview.run_id,
                current_project_binding=binding,
                current_timeline_id=context.timeline_id,
                current_timeline_revision=context.timeline_revision,
                current_revisions=revisions,
            )
        )
        candidate = package.candidate(candidate_id=preview.candidate_id)
        latest = self._review_owner.latest_temporal_track_review_by_candidate(
            source_id=package.source_id,
        ).get(preview.candidate_id)
        if (
            latest is None
            or latest.decision != "accepted"
            or latest.decision_digest != preview.review_decision_digest
            or candidate.candidate_digest != preview.candidate_digest
            or package.candidate_set_digest != preview.candidate_set_digest
        ):
            raise SequenceTrackingCommandUnavailable(
                "Identity reassign review changed after preview.",
                issue_code="temporal_tracking_identity_review_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=(preview.candidate_id,),
            )
        markup = self._markup_service()
        canonical = markup.snapshot()
        if canonical.revision != preview.canonical_revision:
            raise SequenceTrackingCommandUnavailable(
                "Canonical identity revision changed after preview.",
                issue_code="temporal_tracking_identity_canonical_revision_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=(preview.candidate_id,),
            )
        lineage = preview.lineage
        if lineage is None:
            raise RuntimeError("Identity reassign preview has no lineage.")
        invalidation = TemporalTrackReviewDecision(
            decision_id=f"tracking-identity-{uuid4().hex}",
            source_id=package.source_id,
            candidate_set_digest=package.candidate_set_digest,
            candidate_id=candidate.candidate_id,
            candidate_digest=candidate.candidate_digest,
            decision="rejected",
            reviewer=reviewer,
            reason_code="identity_reassigned",
            notes=json.dumps(
                lineage.to_dict(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
        persisted = self._review_owner.append_temporal_track_review_decisions(
            (invalidation,)
        )
        if len(persisted) != 1:
            raise RuntimeError(
                "Identity reassign review invalidation was not persisted."
            )
        try:
            updated = markup.reassign_track_id(
                preview.source_track_id,
                preview.target_track_id,
                expected_revision=preview.canonical_revision,
                reason_code=lineage.reason_code,
            )
        except TemporalMarkupRevisionConflict as exc:
            raise SequenceTrackingCommandUnavailable(
                str(exc),
                issue_code="temporal_tracking_identity_canonical_revision_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=(preview.candidate_id,),
            ) from exc
        return SequenceTrackingIdentityApplyResult(
            revision=updated.revision,
            run_id=preview.run_id,
            candidate_id=preview.candidate_id,
            source_track_id=preview.source_track_id,
            target_track_id=preview.target_track_id,
            invalidation_decision_id=persisted[0].decision_id,
        )

    def preview_identity_split(
        self,
        context: SequenceContext,
        run_id: str,
        candidate_id: str,
        split_ordinal: int,
        new_track_id: str,
        *,
        reason_code: str = "identity_split",
    ) -> SequenceTrackingIdentitySplitPreview:
        normalized_run = str(run_id or "").strip()
        normalized_candidate = str(candidate_id or "").strip()
        normalized_target = str(new_track_id or "").strip()
        if (
            not normalized_run
            or not normalized_candidate
            or not normalized_target
        ):
            raise ValueError(
                "Identity split preview requires run, candidate and target."
            )
        if isinstance(split_ordinal, bool) or not isinstance(
            split_ordinal,
            int,
        ):
            raise TypeError(
                "Identity split ordinal must be an integer."
            )
        ordinal = split_ordinal
        try:
            binding, revisions = self._validated_context(context)
            package = self._persist_or_validate(
                build_temporal_track_candidate_set(
                    run_id=normalized_run,
                    query_service=self._query_service,
                    source_id=normalized_run,
                    current_project_binding=binding,
                    current_timeline_id=context.timeline_id,
                    current_timeline_revision=context.timeline_revision,
                    current_revisions=revisions,
                )
            )
            candidate = package.candidate(
                candidate_id=normalized_candidate
            )
            latest = (
                self._review_owner.latest_temporal_track_review_by_candidate(
                    source_id=package.source_id,
                ).get(normalized_candidate)
            )
            if latest is None or latest.decision != "accepted":
                raise SequenceTrackingCommandUnavailable(
                    "Identity split requires an accepted candidate review.",
                    issue_code="temporal_tracking_identity_review_required",
                    blocking_candidate_ids=(normalized_candidate,),
                )
            markup = self._markup_service()
            canonical = markup.snapshot()
            source_track = next(
                (
                    item
                    for item in canonical.tracks
                    if item.track_id == candidate.track_id
                ),
                None,
            )
            if source_track is None:
                raise SequenceTrackingCommandUnavailable(
                    "Accepted candidate has no matching canonical identity.",
                    issue_code=(
                        "temporal_tracking_identity_source_unavailable"
                    ),
                    blocking_candidate_ids=(normalized_candidate,),
                )
            if any(
                item.track_id == normalized_target
                for item in canonical.tracks
            ):
                raise SequenceTrackingCommandUnavailable(
                    "Identity split target already exists.",
                    issue_code="temporal_tracking_identity_target_exists",
                    blocking_candidate_ids=(normalized_candidate,),
                )
            after = markup.preview_split_track(
                source_track.track_id,
                ordinal,
                normalized_target,
                expected_revision=canonical.revision,
                reason_code=reason_code,
            )
            left = next(
                item
                for item in after.tracks
                if item.track_id == source_track.track_id
            )
            right = next(
                item
                for item in after.tracks
                if item.track_id == normalized_target
            )
            lineages = (
                left.identity_lineage,
                right.identity_lineage,
            )
            return SequenceTrackingIdentitySplitPreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.READY,
                candidate_id=normalized_candidate,
                source_track_id=source_track.track_id,
                new_track_id=normalized_target,
                split_ordinal=ordinal,
                candidate_set_digest=package.candidate_set_digest,
                candidate_digest=candidate.candidate_digest,
                review_decision_digest=latest.decision_digest,
                canonical_revision=canonical.revision,
                left_observation_count=len(left.observations),
                right_observation_count=len(right.observations),
                lineages=lineages,
            )
        except SequenceTrackingCommandUnavailable as exc:
            return SequenceTrackingIdentitySplitPreview(
                run_id=normalized_run,
                status=exc.status,
                candidate_id=normalized_candidate,
                issue_codes=exc.issue_codes,
                message=str(exc),
            )
        except LookupError as exc:
            return SequenceTrackingIdentitySplitPreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.UNAVAILABLE,
                candidate_id=normalized_candidate,
                issue_codes=(
                    "temporal_tracking_identity_candidate_unavailable",
                ),
                message=str(exc),
            )
        except ValueError as exc:
            return SequenceTrackingIdentitySplitPreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.UNAVAILABLE,
                candidate_id=normalized_candidate,
                issue_codes=(
                    "temporal_tracking_identity_split_unavailable",
                ),
                message=str(exc),
            )
        except Exception as exc:
            return SequenceTrackingIdentitySplitPreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.FAILED,
                candidate_id=normalized_candidate,
                issue_codes=(
                    "temporal_tracking_identity_split_preview_failed",
                ),
                message=str(exc)[:2048],
            )

    def apply_identity_split(
        self,
        context: SequenceContext,
        preview: SequenceTrackingIdentitySplitPreview,
        *,
        reviewer: str = "local_operator",
    ) -> SequenceTrackingIdentitySplitApplyResult:
        if not isinstance(preview, SequenceTrackingIdentitySplitPreview):
            raise TypeError("Identity split preview has an invalid type.")
        if not preview.eligible:
            raise SequenceTrackingCommandUnavailable(
                preview.message or "Identity split preview is unavailable.",
                issue_code=(
                    preview.issue_codes[0]
                    or "temporal_tracking_identity_split_unavailable"
                ),
                status=preview.status,
                blocking_candidate_ids=(preview.candidate_id,),
            )
        binding, revisions = self._validated_context(context)
        package = self._persist_or_validate(
            build_temporal_track_candidate_set(
                run_id=preview.run_id,
                query_service=self._query_service,
                source_id=preview.run_id,
                current_project_binding=binding,
                current_timeline_id=context.timeline_id,
                current_timeline_revision=context.timeline_revision,
                current_revisions=revisions,
            )
        )
        candidate = package.candidate(
            candidate_id=preview.candidate_id
        )
        latest = (
            self._review_owner.latest_temporal_track_review_by_candidate(
                source_id=package.source_id,
            ).get(preview.candidate_id)
        )
        if (
            package.candidate_set_digest
            != preview.candidate_set_digest
            or candidate.candidate_digest != preview.candidate_digest
            or candidate.track_id != preview.source_track_id
            or latest is None
            or latest.decision != "accepted"
            or latest.decision_digest
            != preview.review_decision_digest
        ):
            raise SequenceTrackingCommandUnavailable(
                "Identity split review changed after preview.",
                issue_code="temporal_tracking_identity_review_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=(preview.candidate_id,),
            )
        markup = self._markup_service()
        canonical = markup.snapshot()
        if canonical.revision != preview.canonical_revision:
            raise SequenceTrackingCommandUnavailable(
                "Canonical identity revision changed after preview.",
                issue_code=(
                    "temporal_tracking_identity_canonical_revision_changed"
                ),
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=(preview.candidate_id,),
            )
        reason_code = preview.lineages[0].reason_code
        after = markup.preview_split_track(
            preview.source_track_id,
            preview.split_ordinal,
            preview.new_track_id,
            expected_revision=preview.canonical_revision,
            reason_code=reason_code,
        )
        left = next(
            item
            for item in after.tracks
            if item.track_id == preview.source_track_id
        )
        right = next(
            item
            for item in after.tracks
            if item.track_id == preview.new_track_id
        )
        if (
            len(left.observations) != preview.left_observation_count
            or len(right.observations)
            != preview.right_observation_count
            or (
                left.identity_lineage,
                right.identity_lineage,
            )
            != preview.lineages
        ):
            raise SequenceTrackingCommandUnavailable(
                "Identity split result changed after preview.",
                issue_code="temporal_tracking_identity_split_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=(preview.candidate_id,),
            )
        notes = json.dumps(
            {
                "operation": "split",
                "split_ordinal": preview.split_ordinal,
                "lineages": [
                    item.to_dict() for item in preview.lineages
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        invalidation = TemporalTrackReviewDecision(
            decision_id=f"tracking-identity-{uuid4().hex}",
            source_id=package.source_id,
            candidate_set_digest=package.candidate_set_digest,
            candidate_id=candidate.candidate_id,
            candidate_digest=candidate.candidate_digest,
            decision="rejected",
            reviewer=reviewer,
            reason_code=reason_code,
            notes=notes,
        )
        persisted = (
            self._review_owner.append_temporal_track_review_decisions(
                (invalidation,)
            )
        )
        if len(persisted) != 1:
            raise RuntimeError(
                "Identity split review invalidation was not persisted."
            )
        try:
            updated = markup.split_track(
                preview.source_track_id,
                preview.split_ordinal,
                preview.new_track_id,
                expected_revision=preview.canonical_revision,
                reason_code=reason_code,
            )
        except TemporalMarkupRevisionConflict as exc:
            raise SequenceTrackingCommandUnavailable(
                str(exc),
                issue_code=(
                    "temporal_tracking_identity_canonical_revision_changed"
                ),
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=(preview.candidate_id,),
            ) from exc
        return SequenceTrackingIdentitySplitApplyResult(
            revision=updated.revision,
            run_id=preview.run_id,
            candidate_id=preview.candidate_id,
            source_track_id=preview.source_track_id,
            new_track_id=preview.new_track_id,
            split_ordinal=preview.split_ordinal,
            invalidation_decision_id=persisted[0].decision_id,
        )

    def preview_identity_merge(
        self,
        context: SequenceContext,
        run_id: str,
        candidate_ids: tuple[str, ...],
        *,
        overlap_policy: str = "reject",
        reason_code: str = "identity_merged",
    ) -> SequenceTrackingIdentityMergePreview:
        normalized_run = str(run_id or "").strip()
        selected = _normalized_values(candidate_ids)
        if not normalized_run or len(selected) != 2:
            raise ValueError(
                "Identity merge preview requires exactly two candidates."
            )
        try:
            binding, revisions = self._validated_context(context)
            package = self._persist_or_validate(
                build_temporal_track_candidate_set(
                    run_id=normalized_run,
                    query_service=self._query_service,
                    source_id=normalized_run,
                    current_project_binding=binding,
                    current_timeline_id=context.timeline_id,
                    current_timeline_revision=context.timeline_revision,
                    current_revisions=revisions,
                )
            )
            candidates = tuple(package.candidate(candidate_id=item) for item in selected)
            latest_by_candidate = (
                self._review_owner.latest_temporal_track_review_by_candidate(
                    source_id=package.source_id,
                )
            )
            missing_review = tuple(
                item
                for item in selected
                if (
                    latest_by_candidate.get(item) is None
                    or latest_by_candidate[item].decision != "accepted"
                )
            )
            if missing_review:
                raise SequenceTrackingCommandUnavailable(
                    "Identity merge requires accepted reviews for both candidates.",
                    issue_code="temporal_tracking_identity_review_required",
                    blocking_candidate_ids=missing_review,
                )
            markup = self._markup_service()
            canonical = markup.snapshot()
            track_ids = tuple(item.track_id for item in candidates)
            after = markup.preview_merge_tracks(
                track_ids[0],
                track_ids[1],
                expected_revision=canonical.revision,
                overlap_policy=overlap_policy,
                reason_code=reason_code,
            )
            merged = next(
                item for item in after.tracks if item.track_id == track_ids[0]
            )
            lineage = merged.identity_lineage
            if lineage is None:
                raise RuntimeError("Identity merge produced no lineage.")
            return SequenceTrackingIdentityMergePreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.READY,
                candidate_ids=selected,
                source_track_ids=track_ids,
                candidate_set_digest=package.candidate_set_digest,
                candidate_digests=tuple(
                    item.candidate_digest for item in candidates
                ),
                review_decision_digests=tuple(
                    latest_by_candidate[item].decision_digest
                    for item in selected
                ),
                canonical_revision=canonical.revision,
                overlap_policy=overlap_policy,
                lineage=lineage,
            )
        except SequenceTrackingCommandUnavailable as exc:
            return SequenceTrackingIdentityMergePreview(
                run_id=normalized_run,
                status=exc.status,
                candidate_ids=selected,
                issue_codes=exc.issue_codes,
                message=str(exc),
            )
        except LookupError as exc:
            return SequenceTrackingIdentityMergePreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.UNAVAILABLE,
                candidate_ids=selected,
                issue_codes=("temporal_tracking_identity_candidate_unavailable",),
                message=str(exc),
            )
        except ValueError as exc:
            issue_code = (
                "temporal_tracking_identity_overlap_unresolved"
                if "overlap" in str(exc).lower()
                else "temporal_tracking_identity_merge_unavailable"
            )
            return SequenceTrackingIdentityMergePreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.UNAVAILABLE,
                candidate_ids=selected,
                issue_codes=(issue_code,),
                message=str(exc),
            )
        except Exception as exc:
            return SequenceTrackingIdentityMergePreview(
                run_id=normalized_run,
                status=SequencePresentationStatus.FAILED,
                candidate_ids=selected,
                issue_codes=("temporal_tracking_identity_merge_preview_failed",),
                message=str(exc)[:2048],
            )

    def apply_identity_merge(
        self,
        context: SequenceContext,
        preview: SequenceTrackingIdentityMergePreview,
        *,
        reviewer: str = "local_operator",
    ) -> SequenceTrackingIdentityMergeApplyResult:
        if not isinstance(preview, SequenceTrackingIdentityMergePreview):
            raise TypeError("Identity merge preview has an invalid type.")
        if not preview.eligible:
            raise SequenceTrackingCommandUnavailable(
                preview.message or "Identity merge preview is unavailable.",
                issue_code=(
                    preview.issue_codes[0]
                    or "temporal_tracking_identity_merge_unavailable"
                ),
                status=preview.status,
                blocking_candidate_ids=preview.candidate_ids,
            )
        binding, revisions = self._validated_context(context)
        package = self._persist_or_validate(
            build_temporal_track_candidate_set(
                run_id=preview.run_id,
                query_service=self._query_service,
                source_id=preview.run_id,
                current_project_binding=binding,
                current_timeline_id=context.timeline_id,
                current_timeline_revision=context.timeline_revision,
                current_revisions=revisions,
            )
        )
        candidates = tuple(
            package.candidate(candidate_id=item)
            for item in preview.candidate_ids
        )
        latest_by_candidate = (
            self._review_owner.latest_temporal_track_review_by_candidate(
                source_id=package.source_id,
            )
        )
        if (
            package.candidate_set_digest != preview.candidate_set_digest
            or tuple(item.candidate_digest for item in candidates)
            != preview.candidate_digests
            or tuple(item.track_id for item in candidates)
            != preview.source_track_ids
            or any(
                latest_by_candidate.get(item) is None
                or latest_by_candidate[item].decision != "accepted"
                or latest_by_candidate[item].decision_digest
                != preview.review_decision_digests[index]
                for index, item in enumerate(preview.candidate_ids)
            )
        ):
            raise SequenceTrackingCommandUnavailable(
                "Identity merge review changed after preview.",
                issue_code="temporal_tracking_identity_review_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=preview.candidate_ids,
            )
        markup = self._markup_service()
        canonical = markup.snapshot()
        if canonical.revision != preview.canonical_revision:
            raise SequenceTrackingCommandUnavailable(
                "Canonical identity revision changed after preview.",
                issue_code="temporal_tracking_identity_canonical_revision_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=preview.candidate_ids,
            )
        after = markup.preview_merge_tracks(
            preview.source_track_ids[0],
            preview.source_track_ids[1],
            expected_revision=preview.canonical_revision,
            overlap_policy=preview.overlap_policy,
            reason_code=preview.lineage.reason_code,
        )
        merged = next(
            item
            for item in after.tracks
            if item.track_id == preview.source_track_ids[0]
        )
        if merged.identity_lineage != preview.lineage:
            raise SequenceTrackingCommandUnavailable(
                "Identity merge result changed after preview.",
                issue_code="temporal_tracking_identity_merge_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=preview.candidate_ids,
            )
        notes = json.dumps(
            preview.lineage.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        invalidations = tuple(
            TemporalTrackReviewDecision(
                decision_id=f"tracking-identity-{uuid4().hex}",
                source_id=package.source_id,
                candidate_set_digest=package.candidate_set_digest,
                candidate_id=candidate.candidate_id,
                candidate_digest=candidate.candidate_digest,
                decision="rejected",
                reviewer=reviewer,
                reason_code=preview.lineage.reason_code,
                notes=notes,
            )
            for candidate in candidates
        )
        persisted = self._review_owner.append_temporal_track_review_decisions(
            invalidations
        )
        if len(persisted) != 2:
            raise RuntimeError(
                "Identity merge review invalidations were not persisted."
            )
        try:
            updated = markup.merge_tracks(
                preview.source_track_ids[0],
                preview.source_track_ids[1],
                expected_revision=preview.canonical_revision,
                overlap_policy=preview.overlap_policy,
                reason_code=preview.lineage.reason_code,
            )
        except TemporalMarkupRevisionConflict as exc:
            raise SequenceTrackingCommandUnavailable(
                str(exc),
                issue_code="temporal_tracking_identity_canonical_revision_changed",
                status=SequencePresentationStatus.STALE,
                blocking_candidate_ids=preview.candidate_ids,
            ) from exc
        return SequenceTrackingIdentityMergeApplyResult(
            revision=updated.revision,
            run_id=preview.run_id,
            candidate_ids=preview.candidate_ids,
            primary_track_id=preview.source_track_ids[0],
            secondary_track_id=preview.source_track_ids[1],
            invalidation_decision_ids=tuple(
                item.decision_id for item in persisted
            ),
        )

    def _persist_or_validate(
        self,
        current: TemporalTrackCandidateSet,
    ) -> TemporalTrackCandidateSet:
        try:
            persisted = self._review_owner.read_temporal_track_candidates(
                source_id=current.source_id,
            )
        except LookupError:
            self._review_owner.persist_temporal_track_candidates(current)
            return current
        if persisted.candidate_set_digest != current.candidate_set_digest:
            raise RuntimeError(
                "Persisted tracking candidate set is incompatible with the "
                "current immutable run."
            )
        return persisted

    def _validated_context(
        self,
        context: SequenceContext,
    ) -> tuple[TemporalProjectBinding, dict[str, str]]:
        if not isinstance(context, SequenceContext):
            raise TypeError("Tracking review requires a SequenceContext.")
        binding = self._project_binding()
        if not isinstance(binding, TemporalProjectBinding):
            raise TypeError(
                "Tracking project binding provider returned an invalid value."
            )
        if (
            context.project_ref != binding.project_ref
            or context.project_revision != binding.project_generation
        ):
            raise SequenceTrackingCommandUnavailable(
                "Sequence context changed before tracking review command.",
                issue_code="sequence_tracking_context_changed",
                status=SequencePresentationStatus.STALE,
            )
        revisions = dict(self._current_revisions(context) or {})
        if not revisions:
            raise SequenceTrackingCommandUnavailable(
                "Capture asset revisions are unavailable for tracking review.",
                issue_code="sequence_tracking_asset_revisions_unavailable",
            )
        return binding, revisions

    @staticmethod
    def _failed_preview(
        run_id: str,
        exc: Exception,
    ) -> SequenceTrackingBatchPreviewResult:
        return SequenceTrackingBatchPreviewResult(
            run_id=run_id,
            status=SequencePresentationStatus.FAILED,
            issue_codes=("sequence_tracking_batch_preview_failed",),
            message=f"Tracking batch preview failed ({exc})."[:2048],
        )


_STALE_PREVIEW_ISSUES = {
    "temporal_tracking_run_stale",
    "temporal_tracking_project_mismatch",
    "temporal_tracking_project_revision_mismatch",
    "temporal_tracking_timeline_mismatch",
    "temporal_tracking_timeline_revision_mismatch",
    "temporal_tracking_source_revision_mismatch",
    "temporal_tracking_input_changed_after_preview",
    "temporal_tracking_review_input_mismatch",
    "temporal_tracking_review_project_mismatch",
    "temporal_tracking_review_project_revision_mismatch",
}


def _command_unavailable_from_preflight(
    exc: TemporalTrackApplyPreflightError,
) -> SequenceTrackingCommandUnavailable:
    return SequenceTrackingCommandUnavailable(
        str(exc),
        issue_code=exc.issue_code,
        status=_presentation_status_from_preflight(exc),
        missing_candidate_ids=exc.missing_candidate_ids,
        deferred_candidate_ids=exc.deferred_candidate_ids,
        blocking_candidate_ids=exc.blocking_candidate_ids,
    )


def _presentation_status_from_preflight(
    exc: TemporalTrackApplyPreflightError,
) -> SequencePresentationStatus:
    eligibility_status = getattr(exc, "eligibility_status", None)
    if eligibility_status is not None:
        return {
            TemporalTrackApplyEligibilityStatus.READY: (
                SequencePresentationStatus.READY
            ),
            TemporalTrackApplyEligibilityStatus.PARTIAL: (
                SequencePresentationStatus.PARTIAL
            ),
            TemporalTrackApplyEligibilityStatus.STALE: (
                SequencePresentationStatus.STALE
            ),
            TemporalTrackApplyEligibilityStatus.UNAVAILABLE: (
                SequencePresentationStatus.UNAVAILABLE
            ),
            TemporalTrackApplyEligibilityStatus.FAILED: (
                SequencePresentationStatus.FAILED
            ),
        }[eligibility_status]
    return (
        SequencePresentationStatus.STALE
        if exc.issue_code in _STALE_PREVIEW_ISSUES
        else SequencePresentationStatus.UNAVAILABLE
    )


__all__ = [
    "SequenceTrackingApplyResult",
    "SequenceTrackingBatchPreviewResult",
    "SequenceTrackingCommandUnavailable",
    "SequenceTrackingIdentityApplyResult",
    "SequenceTrackingIdentityMergeApplyResult",
    "SequenceTrackingIdentityMergePreview",
    "SequenceTrackingIdentityReassignPreview",
    "SequenceTrackingIdentitySplitApplyResult",
    "SequenceTrackingIdentitySplitPreview",
    "SequenceTrackingReviewAdapter",
    "SequenceTrackingReviewCommandResult",
    "SequenceTrackingReviewOwnerLike",
]
