"""Bounded read-only tracking candidate projection.

The temporal run store already owns the compact track inventory and the
result-catalog entity section.  This module composes those existing public
query seams into a typed exploratory read model.  An optional Plan 38E adapter
may project owner-validated review status; this module still owns neither the
review decisions, quality verdict nor canonical apply transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol

from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceEntityPage,
    SequencePresentationStatus,
    SequenceRunDetail,
    SequenceTrackRow,
)


_MAX_ENTITY_PAGE = 256
_MAX_ISSUES = 32


class TrackingCandidateQueryLike(Protocol):
    def get_context_run_detail(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceRunDetail: ...

    def get_context_track_inventory(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> tuple[SequenceTrackRow, ...]: ...

    def get_context_entity_page(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> SequenceEntityPage: ...


class TrackingReviewQueryLike(Protocol):
    def get_review_statuses(
        self,
        run_id: str,
        candidate_ids: tuple[str, ...],
    ) -> Mapping[str, str]: ...


@dataclass(frozen=True, slots=True)
class TrackingCandidateRow:
    """One observed track with optional owner-backed review projection."""

    track: SequenceTrackRow
    entity_type: str = ""
    semantic_type_available: bool = False
    review_status: str = "unavailable"
    canonical_status: str = "unavailable"
    issue_codes: tuple[str, ...] = ()
    review_blocker: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.track, SequenceTrackRow):
            raise TypeError("track must be a SequenceTrackRow.")
        entity_type = str(self.entity_type or "").strip()
        if len(entity_type) > 256:
            raise ValueError("entity_type exceeds its bounded contract.")
        if not isinstance(self.semantic_type_available, bool):
            raise TypeError("semantic_type_available must be a boolean.")
        if self.semantic_type_available and not entity_type:
            raise ValueError(
                "semantic_type_available requires an entity_type."
            )
        review_status = str(self.review_status or "").strip().lower()
        canonical_status = str(self.canonical_status or "").strip().lower()
        if review_status not in {
            "unavailable",
            "unreviewed",
            "accepted",
            "rejected",
            "deferred",
        }:
            raise ValueError(
                "Tracking review status is unsupported."
            )
        if canonical_status != "unavailable":
            raise ValueError(
                "Tracking canonical status is unavailable until Selector "
                "apply ownership is connected."
            )
        issue_codes = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(self.issue_codes or ())
                if str(item).strip()
            )
        )
        if len(issue_codes) > _MAX_ISSUES:
            raise ValueError("candidate issue codes exceed their bound.")
        object.__setattr__(self, "entity_type", entity_type)
        object.__setattr__(self, "semantic_type_available", bool(
            self.semantic_type_available
        ))
        object.__setattr__(self, "review_status", review_status)
        object.__setattr__(self, "canonical_status", canonical_status)
        object.__setattr__(self, "issue_codes", issue_codes)
        blocker = str(self.review_blocker or "").strip()
        if self.track.output_kind == "track_mask_observation":
            if not blocker:
                blocker = (
                    "Mask propagation is read-only; bbox review/apply and "
                    "identity commands are unavailable."
                )
            if review_status != "unavailable":
                raise ValueError(
                    "Mask candidates cannot expose bbox review status."
                )
        elif blocker:
            raise ValueError(
                "BBox tracking candidates cannot expose a review blocker."
            )
        object.__setattr__(self, "review_blocker", blocker)

    @property
    def candidate_id(self) -> str:
        return self.track.track_id

    @property
    def exploratory(self) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class TrackingCandidateProjection:
    """Typed, bounded and explicitly non-authoritative candidate read model."""

    run_id: str
    status: SequencePresentationStatus
    rows: tuple[TrackingCandidateRow, ...] = ()
    entity_next_cursor: str = ""
    entity_total_count: int = 0
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    review_available: bool = False
    canonical_apply_available: bool = False

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        if not run_id:
            raise ValueError("run_id must not be empty.")
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        rows = tuple(self.rows or ())
        if any(not isinstance(item, TrackingCandidateRow) for item in rows):
            raise TypeError("rows must contain TrackingCandidateRow values.")
        if len(
            {(item.candidate_id, item.track.output_kind) for item in rows}
        ) != len(rows):
            raise ValueError(
                "candidate rows must have unique candidate/output identities."
            )
        next_cursor = str(self.entity_next_cursor or "").strip()
        if self.entity_total_count < 0:
            raise ValueError("entity_total_count must be non-negative.")
        issue_codes = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(self.issue_codes or ())
                if str(item).strip()
            )
        )
        if len(issue_codes) > _MAX_ISSUES:
            raise ValueError("projection issue codes exceed their bound.")
        message = str(self.message or "").strip()
        if len(message) > 512:
            raise ValueError("message exceeds its bounded contract.")
        if self.canonical_apply_available:
            raise ValueError(
                "Candidate projection cannot expose apply authority."
            )
        row_review_available = any(
            item.review_status != "unavailable" for item in rows
        )
        if bool(self.review_available) != row_review_available:
            raise ValueError(
                "review_available must match typed row review statuses."
            )
        if status in {
            SequencePresentationStatus.UNAVAILABLE,
            SequencePresentationStatus.FAILED,
            SequencePresentationStatus.STALE,
        } and rows:
            raise ValueError(
                "Unavailable/failed/stale candidate projection cannot expose "
                "rows."
            )
        if status is SequencePresentationStatus.FAILED and not issue_codes:
            raise ValueError("Failed candidate projection needs issue_codes.")
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "entity_next_cursor", next_cursor)
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(self, "message", message)
        object.__setattr__(
            self,
            "review_available",
            bool(self.review_available),
        )
        object.__setattr__(self, "canonical_apply_available", False)


@dataclass(frozen=True, slots=True)
class TrackingMaskPreview:
    run_id: str
    track_id: str
    artifact_hash: str
    coverage_ratio: float
    width: int
    height: int
    mask_byte_count: int
    thumbnail_bytes: bytes = b""
    thumbnail_media_type: str = ""
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.run_id or "").strip() or not str(self.track_id or "").strip():
            raise ValueError("Tracking mask preview identity is required.")
        if len(self.thumbnail_bytes) > 256 * 1024:
            raise ValueError("Tracking mask preview exceeds the byte budget.")
        if self.width <= 0 or self.height <= 0 or self.mask_byte_count < 0:
            raise ValueError("Tracking mask preview dimensions are invalid.")
        if not 0.0 <= float(self.coverage_ratio) <= 1.0:
            raise ValueError("Tracking mask preview coverage is invalid.")


class TrackingCandidateQueryService:
    """Compose existing indexed queries into one fail-closed read model."""

    def __init__(
        self,
        query: TrackingCandidateQueryLike,
        *,
        review_query: TrackingReviewQueryLike | None = None,
    ) -> None:
        if query is None:
            raise TypeError("query is required.")
        for name in (
            "get_context_run_detail",
            "get_context_track_inventory",
        ):
            if not callable(getattr(query, name, None)):
                raise TypeError(
                    f"query must provide {name}()."
                )
        self._query = query
        if review_query is not None and not callable(
            getattr(review_query, "get_review_statuses", None)
        ):
            raise TypeError(
                "review_query must provide get_review_statuses()."
            )
        self._review_query = review_query

    def project(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        entity_limit: int = 128,
    ) -> TrackingCandidateProjection:
        normalized_run_id = str(run_id or "").strip()
        if not normalized_run_id:
            raise ValueError("run_id must not be empty.")
        try:
            limit = int(entity_limit)
        except (TypeError, ValueError, OverflowError) as exc:
            raise TypeError("entity_limit must be an integer.") from exc
        if limit <= 0 or limit > _MAX_ENTITY_PAGE:
            raise ValueError(
                f"entity_limit must be within 1..{_MAX_ENTITY_PAGE}."
            )

        try:
            detail = self._query.get_context_run_detail(
                context,
                normalized_run_id,
            )
        except Exception as exc:
            return self._failed(
                normalized_run_id,
                "tracking_candidate_run_detail_failed",
                f"Tracking run detail is unavailable ({exc}).",
            )
        if not isinstance(detail, SequenceRunDetail):
            return self._failed(
                normalized_run_id,
                "tracking_candidate_run_detail_invalid",
                "Tracking query returned an invalid run detail.",
            )
        if detail.stale:
            return TrackingCandidateProjection(
                run_id=normalized_run_id,
                status=SequencePresentationStatus.STALE,
                issue_codes=("tracking_candidate_run_stale",),
                message=(
                    "Stale tracking run is not eligible for candidate "
                    "projection."
                ),
            )

        try:
            tracks = tuple(
                self._query.get_context_track_inventory(
                    context,
                    normalized_run_id,
                )
            )
        except Exception as exc:
            return self._failed(
                normalized_run_id,
                "tracking_candidate_inventory_failed",
                f"Indexed track inventory is unavailable ({exc}).",
            )
        if any(not isinstance(item, SequenceTrackRow) for item in tracks):
            return self._failed(
                normalized_run_id,
                "tracking_candidate_inventory_invalid",
                "Track inventory returned an invalid typed row.",
            )
        if len({(item.track_id, item.output_kind) for item in tracks}) != len(
            tracks
        ):
            return self._failed(
                normalized_run_id,
                "tracking_candidate_inventory_duplicate",
                "Track inventory contains duplicate logical identities.",
            )
        if any(
            not str(item.track_id or "").strip()
            or not str(item.output_kind or "").strip()
            for item in tracks
        ):
            return self._failed(
                normalized_run_id,
                "tracking_candidate_inventory_identity_invalid",
                "Track inventory contains an incomplete identity.",
            )

        entities_by_key: dict[tuple[str, str], object] = {}
        issue_codes: list[str] = []
        message_parts: list[str] = []
        next_cursor = ""
        total_count = 0
        entity_getter = getattr(self._query, "get_context_entity_page", None)
        if not callable(entity_getter):
            issue_codes.append("tracking_candidate_entity_query_unavailable")
            message_parts.append(
                "Entity catalog query is not connected; semantic type is "
                "unavailable."
            )
        else:
            try:
                page = entity_getter(
                    context,
                    normalized_run_id,
                    limit=limit,
                )
            except Exception as exc:
                issue_codes.append("tracking_candidate_entity_query_failed")
                message_parts.append(
                    f"Entity catalog query failed ({exc}); semantic type is "
                    "unavailable."
                )
            else:
                if not isinstance(page, SequenceEntityPage):
                    issue_codes.append("tracking_candidate_entity_page_invalid")
                    message_parts.append(
                        "Entity catalog query returned an invalid typed page."
                    )
                else:
                    next_cursor = page.next_cursor
                    total_count = page.total_count
                    for entity in page.items:
                        key = (entity.entity_id, entity.output_kind)
                        if key in entities_by_key:
                            return self._failed(
                                normalized_run_id,
                                "tracking_candidate_entity_duplicate",
                                "Entity catalog contains duplicate logical "
                                "identities.",
                            )
                        entities_by_key[key] = entity
                    if next_cursor:
                        issue_codes.append(
                            "tracking_candidate_entity_page_truncated"
                        )
                        message_parts.append(
                            "Entity catalog page is bounded; semantic coverage "
                            "is partial."
                        )

        rows: list[TrackingCandidateRow] = []
        for track in tracks:
            entity = entities_by_key.get((track.track_id, track.output_kind))
            entity_type = (
                str(getattr(entity, "entity_type", "") or "").strip()
                if entity is not None
                else ""
            )
            row_issues: list[str] = []
            semantic_available = bool(entity_type)
            if not semantic_available:
                row_issues.append(
                    "tracking_candidate_entity_type_unavailable"
                )
            rows.append(
                TrackingCandidateRow(
                    track=track,
                    entity_type=entity_type,
                    semantic_type_available=semantic_available,
                    issue_codes=tuple(row_issues),
                    review_blocker=(
                        "Mask propagation is read-only; bbox review/apply "
                        "and identity commands are unavailable."
                        if track.output_kind == "track_mask_observation"
                        else ""
                    ),
                )
            )

        review_available = False
        reviewable_ids = tuple(
            item.candidate_id
            for item in rows
            if item.track.output_kind == "track_observation"
        )
        if self._review_query is not None and reviewable_ids:
            try:
                statuses = self._review_query.get_review_statuses(
                    normalized_run_id,
                    reviewable_ids,
                )
                if not isinstance(statuses, Mapping):
                    raise TypeError(
                        "Review query returned an invalid typed mapping."
                    )
                normalized_statuses = {
                    str(key).strip(): str(value).strip().lower()
                    for key, value in statuses.items()
                }
                missing_statuses = tuple(
                    candidate_id
                    for candidate_id in reviewable_ids
                    if candidate_id not in normalized_statuses
                )
                if missing_statuses:
                    issue_codes.append(
                        "tracking_candidate_review_status_incomplete"
                    )
                    message_parts.append(
                        "Review owner returned incomplete candidate coverage."
                    )
                reviewed_rows: list[TrackingCandidateRow] = []
                for row in rows:
                    status_value = normalized_statuses.get(
                        row.candidate_id,
                        "unavailable",
                    ) if row.track.output_kind == "track_observation" else (
                        "unavailable"
                    )
                    reviewed_rows.append(
                        TrackingCandidateRow(
                            track=row.track,
                            entity_type=row.entity_type,
                            semantic_type_available=(
                                row.semantic_type_available
                            ),
                            review_status=status_value,
                            canonical_status=row.canonical_status,
                            issue_codes=row.issue_codes,
                            review_blocker=row.review_blocker,
                        )
                    )
                rows = reviewed_rows
                review_available = any(
                    item.review_status != "unavailable" for item in rows
                )
            except Exception as exc:
                issue_codes.append(
                    "tracking_candidate_review_query_failed"
                )
                message_parts.append(
                    f"Tracking review owner is unavailable ({exc})."
                )

        status = (
            SequencePresentationStatus.PARTIAL
            if issue_codes or any(item.issue_codes for item in rows)
            else SequencePresentationStatus.READY
        )
        all_issue_codes = tuple(
            dict.fromkeys(
                (*issue_codes, *(issue for item in rows for issue in item.issue_codes))
            )
        )
        return TrackingCandidateProjection(
            run_id=normalized_run_id,
            status=status,
            rows=tuple(rows),
            entity_next_cursor=next_cursor,
            entity_total_count=total_count,
            issue_codes=all_issue_codes,
            message=" ".join(message_parts),
            review_available=review_available,
        )

    def load_mask_preview(
        self,
        context: SequenceContext,
        run_id: str,
        track_id: str,
    ) -> TrackingMaskPreview:
        getter = getattr(
            self._query,
            "get_context_track_mask_preview",
            None,
        )
        if not callable(getter):
            raise RuntimeError(
                "Mask preview query is not connected to the temporal store."
            )
        preview = getter(
            context,
            str(run_id or "").strip(),
            str(track_id or "").strip(),
            max_preview_bytes=256 * 1024,
            max_preview_dimension=256,
        )
        return TrackingMaskPreview(
            run_id=str(getattr(preview, "run_id", "") or ""),
            track_id=str(getattr(preview, "track_id", "") or ""),
            artifact_hash=str(getattr(preview, "artifact_hash", "") or ""),
            coverage_ratio=float(getattr(preview, "coverage_ratio", 0.0)),
            width=int(getattr(preview, "width", 0)),
            height=int(getattr(preview, "height", 0)),
            mask_byte_count=int(getattr(preview, "mask_byte_count", 0)),
            thumbnail_bytes=bytes(
                getattr(preview, "thumbnail_bytes", b"") or b""
            ),
            thumbnail_media_type=str(
                getattr(preview, "thumbnail_media_type", "") or ""
            ),
            issue_codes=tuple(getattr(preview, "issue_codes", ()) or ()),
        )

    @staticmethod
    def _failed(
        run_id: str,
        issue_code: str,
        message: str,
    ) -> TrackingCandidateProjection:
        return TrackingCandidateProjection(
            run_id=run_id,
            status=SequencePresentationStatus.FAILED,
            issue_codes=(issue_code,),
            message=message,
        )


__all__ = [
    "TrackingCandidateProjection",
    "TrackingCandidateQueryLike",
    "TrackingCandidateQueryService",
    "TrackingCandidateRow",
    "TrackingMaskPreview",
    "TrackingReviewQueryLike",
]
