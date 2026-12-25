"""Selector-owned atomic preview and commit for reviewed temporal tracks."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from screen_selector.selector.domain.temporal_markup import (
    TemporalTrack,
    TemporalTrackObservation,
)

from .temporal_markup_service import (
    TemporalMarkupService,
    TemporalMarkupSnapshot,
    _protected_observation_digest,
    _temporal_track_digest,
)
from screph_process.messages import QT_TRANSLATE_NOOP


def _sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _require_sha256(value: str, *, label: str) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized.startswith("sha256:") or len(normalized) != 71:
        raise ValueError(f"{label} must be a SHA-256 digest.")
    try:
        int(normalized[7:], 16)
    except ValueError as exc:
        raise ValueError(f"{label} must be a SHA-256 digest.") from exc
    return normalized


@dataclass(frozen=True, slots=True)
class TemporalTrackBatchProposalItem:
    candidate_id: str
    review_decision_id: str
    track: TemporalTrack

    def __post_init__(self) -> None:
        candidate_id = str(self.candidate_id or "").strip()
        decision_id = str(self.review_decision_id or "").strip()
        if not candidate_id or not decision_id:
            raise ValueError(
                "Batch proposal candidate and review identities are required."
            )
        if not isinstance(self.track, TemporalTrack):
            raise TypeError("Batch proposal item requires a TemporalTrack.")
        if any(item.element_membership is not None for item in self.track.observations):
            raise ValueError("A CV candidate cannot supply confirmed element memberships.")
        object.__setattr__(self, "candidate_id", candidate_id)
        object.__setattr__(self, "review_decision_id", decision_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "review_decision_id": self.review_decision_id,
            "track": self.track.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class TemporalTrackBatchProposal:
    run_id: str
    candidate_set_digest: str
    accepted: tuple[TemporalTrackBatchProposalItem, ...]
    rejected_candidate_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        if not run_id:
            raise ValueError("Batch proposal run_id is required.")
        digest = _require_sha256(
            self.candidate_set_digest,
            label="candidate_set_digest",
        )
        accepted = tuple(self.accepted or ())
        rejected = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(self.rejected_candidate_ids or ())
                if str(item).strip()
            )
        )
        if not accepted:
            raise ValueError(
                "Batch proposal requires at least one accepted candidate."
            )
        if any(
            not isinstance(item, TemporalTrackBatchProposalItem)
            for item in accepted
        ):
            raise TypeError("Batch proposal contains an invalid item.")
        if len({item.candidate_id for item in accepted}) != len(accepted):
            raise ValueError("Accepted candidate ids must be unique.")
        if len({item.review_decision_id for item in accepted}) != len(accepted):
            raise ValueError("Review decision ids must be unique.")
        if len({item.track.track_id for item in accepted}) != len(accepted):
            raise ValueError("Accepted canonical track ids must be unique.")
        if any(item.track.source_run_id != run_id for item in accepted):
            raise ValueError(
                "Accepted track source_run_id must match the proposal."
            )
        if {item.candidate_id for item in accepted}.intersection(rejected):
            raise ValueError(
                "A candidate cannot be both accepted and rejected."
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "candidate_set_digest", digest)
        object.__setattr__(self, "accepted", accepted)
        object.__setattr__(self, "rejected_candidate_ids", rejected)

    @property
    def proposal_digest(self) -> str:
        return _sha256(
            {
                "run_id": self.run_id,
                "candidate_set_digest": self.candidate_set_digest,
                "accepted": [item.to_dict() for item in self.accepted],
                "rejected_candidate_ids": list(
                    self.rejected_candidate_ids
                ),
            }
        )


@dataclass(frozen=True, slots=True)
class TemporalTrackBatchPreview:
    create_count: int
    update_count: int
    unchanged_count: int
    rejected_count: int
    protected_manual_count: int
    track_ids: tuple[str, ...]
    observation_count: int = 0
    estimated_command_bytes: int = 0

    def __post_init__(self) -> None:
        counts = (
            self.create_count,
            self.update_count,
            self.unchanged_count,
            self.rejected_count,
            self.protected_manual_count,
            self.observation_count,
            self.estimated_command_bytes,
        )
        if any(value < 0 for value in counts):
            raise ValueError("Batch preview counts must be non-negative.")
        track_ids = tuple(str(item).strip() for item in self.track_ids)
        if not track_ids or any(not item for item in track_ids):
            raise ValueError("Batch preview requires canonical track ids.")
        object.__setattr__(self, "track_ids", track_ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "create_count": self.create_count,
            "update_count": self.update_count,
            "unchanged_count": self.unchanged_count,
            "rejected_count": self.rejected_count,
            "protected_manual_count": self.protected_manual_count,
            "track_ids": list(self.track_ids),
            "observation_count": self.observation_count,
            "estimated_command_bytes": self.estimated_command_bytes,
        }


@dataclass(frozen=True, slots=True)
class TemporalTrackBatchApplyPlan:
    expected_revision: int
    proposal_digest: str
    candidate_set_digest: str
    tracks: tuple[TemporalTrack, ...]
    preview: TemporalTrackBatchPreview
    expected_track_digests: tuple[tuple[str, str], ...] = ()
    expected_protected_observation_digests: tuple[
        tuple[str, str], ...
    ] = ()
    plan_digest: str = ""

    def __post_init__(self) -> None:
        if self.expected_revision < 0:
            raise ValueError("expected_revision must be non-negative.")
        proposal_digest = _require_sha256(
            self.proposal_digest,
            label="proposal_digest",
        )
        candidate_digest = _require_sha256(
            self.candidate_set_digest,
            label="candidate_set_digest",
        )
        tracks = tuple(self.tracks or ())
        if not tracks or any(not isinstance(item, TemporalTrack) for item in tracks):
            raise ValueError("Batch apply plan requires canonical tracks.")
        if len({item.track_id for item in tracks}) != len(tracks):
            raise ValueError("Batch apply plan track ids must be unique.")
        if not isinstance(self.preview, TemporalTrackBatchPreview):
            raise TypeError("Batch apply plan requires a typed preview.")
        expected_tracks = tuple(self.expected_track_digests or ())
        expected_protected = tuple(
            self.expected_protected_observation_digests or ()
        )
        expected_ids = tuple(item[0] for item in expected_tracks)
        if expected_ids != tuple(item.track_id for item in tracks):
            raise ValueError(
                "Batch apply expected-track identities must match tracks."
            )
        if tuple(item[0] for item in expected_protected) != expected_ids:
            raise ValueError(
                "Batch apply protected-observation identities must match tracks."
            )
        for rows, label in (
            (expected_tracks, "expected_track_digests"),
            (expected_protected, "expected_protected_observation_digests"),
        ):
            if any(
                not str(track_id or "").strip()
                or not str(digest or "").startswith("sha256:")
                for track_id, digest in rows
            ):
                raise ValueError(f"{label} contains an invalid digest.")
        object.__setattr__(self, "proposal_digest", proposal_digest)
        object.__setattr__(self, "candidate_set_digest", candidate_digest)
        object.__setattr__(self, "tracks", tracks)
        object.__setattr__(self, "expected_track_digests", expected_tracks)
        object.__setattr__(
            self,
            "expected_protected_observation_digests",
            expected_protected,
        )
        computed = _sha256(
            {
                "expected_revision": self.expected_revision,
                "proposal_digest": proposal_digest,
                "candidate_set_digest": candidate_digest,
                "tracks": [item.to_dict() for item in tracks],
                "preview": self.preview.to_dict(),
                "expected_track_digests": list(expected_tracks),
                "expected_protected_observation_digests": list(
                    expected_protected
                ),
            }
        )
        supplied = str(self.plan_digest or "").strip()
        if supplied and _require_sha256(
            supplied,
            label="plan_digest",
        ) != computed:
            raise ValueError("Temporal batch apply plan digest mismatch.")
        object.__setattr__(self, "plan_digest", computed)


class TemporalTrackBatchApplyService:
    """Preview and commit a reviewed batch as one project transaction."""

    def __init__(self, markup_service: TemporalMarkupService) -> None:
        if not isinstance(markup_service, TemporalMarkupService):
            raise TypeError(
                "TemporalTrackBatchApplyService requires "
                "TemporalMarkupService."
            )
        self._markup_service = markup_service

    def preview(
        self,
        proposal: TemporalTrackBatchProposal,
        *,
        expected_revision: int | None = None,
    ) -> TemporalTrackBatchApplyPlan:
        if not isinstance(proposal, TemporalTrackBatchProposal):
            raise TypeError("preview requires a TemporalTrackBatchProposal.")
        current = self._markup_service.snapshot()
        if (
            expected_revision is not None
            and current.revision != int(expected_revision)
        ):
            raise RuntimeError(
                "Temporal markup revision conflict: expected "
                f"{expected_revision}, actual {current.revision}."
            )
        existing_by_id = {item.track_id: item for item in current.tracks}
        resolved: list[TemporalTrack] = []
        create_count = 0
        update_count = 0
        unchanged_count = 0
        protected_count = 0
        for item in proposal.accepted:
            existing = existing_by_id.get(item.track.track_id)
            track, preserved = _resolved_reviewed_track(
                item,
                existing=existing,
                candidate_set_digest=proposal.candidate_set_digest,
            )
            protected_count += preserved
            resolved.append(track)
            if existing is None:
                create_count += 1
            elif existing == track:
                unchanged_count += 1
            else:
                update_count += 1
        preview = TemporalTrackBatchPreview(
            create_count=create_count,
            update_count=update_count,
            unchanged_count=unchanged_count,
            rejected_count=len(proposal.rejected_candidate_ids),
            protected_manual_count=protected_count,
            track_ids=tuple(item.track_id for item in resolved),
            observation_count=sum(
                len(item.observations) for item in resolved
            ),
            estimated_command_bytes=len(
                json.dumps(
                    [item.to_dict() for item in resolved],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            ),
        )
        expected_track_digests = tuple(
            (
                item.track_id,
                _temporal_track_digest(existing_by_id.get(item.track_id)),
            )
            for item in resolved
        )
        expected_protected_digests = tuple(
            (
                item.track_id,
                _protected_observation_digest(
                    existing_by_id.get(item.track_id)
                ),
            )
            for item in resolved
        )
        return TemporalTrackBatchApplyPlan(
            expected_revision=current.revision,
            proposal_digest=proposal.proposal_digest,
            candidate_set_digest=proposal.candidate_set_digest,
            tracks=tuple(resolved),
            preview=preview,
            expected_track_digests=expected_track_digests,
            expected_protected_observation_digests=(
                expected_protected_digests
            ),
        )

    def commit(
        self,
        plan: TemporalTrackBatchApplyPlan,
    ) -> TemporalMarkupSnapshot:
        if not isinstance(plan, TemporalTrackBatchApplyPlan):
            raise TypeError("commit requires a TemporalTrackBatchApplyPlan.")
        # Reconstructing the immutable value validates its digest before the
        # canonical owner acquires its transaction lock.
        TemporalTrackBatchApplyPlan(
            expected_revision=plan.expected_revision,
            proposal_digest=plan.proposal_digest,
            candidate_set_digest=plan.candidate_set_digest,
            tracks=plan.tracks,
            preview=plan.preview,
            expected_track_digests=plan.expected_track_digests,
            expected_protected_observation_digests=(
                plan.expected_protected_observation_digests
            ),
            plan_digest=plan.plan_digest,
        )
        return self._markup_service.apply_tracks(
            plan.tracks,
            expected_revision=plan.expected_revision,
            expected_track_digests=plan.expected_track_digests,
            expected_protected_observation_digests=(
                plan.expected_protected_observation_digests
            ),
            history_label=QT_TRANSLATE_NOOP("HistoryEntry", "Применить reviewed temporal tracks"),
        )


def _resolved_reviewed_track(
    item: TemporalTrackBatchProposalItem,
    *,
    existing: TemporalTrack | None,
    candidate_set_digest: str,
) -> tuple[TemporalTrack, int]:
    proposed = item.track
    protected_by_ref = (
        {
            observation.source_frame_ref: observation
            for observation in existing.observations
            if observation.protected_from_cv
        }
        if existing is not None
        else {}
    )
    observations = [
        protected_by_ref.get(observation.source_frame_ref, observation)
        for observation in proposed.observations
    ]
    present = {item.source_frame_ref for item in observations}
    observations.extend(
        observation
        for ref, observation in protected_by_ref.items()
        if ref not in present
    )
    observations.sort(
        key=lambda observation: (
            observation.source_frame_ref.asset_id,
            observation.source_frame_ref.source_frame_ordinal
            if observation.source_frame_ref.source_frame_ordinal is not None
            else -1,
        )
    )
    reviewed = TemporalTrack(
        track_id=proposed.track_id,
        label=proposed.label,
        observations=tuple(observations),
        source_run_id=proposed.source_run_id,
        metadata={
            **dict(proposed.metadata),
            "tracking_candidate_id": item.candidate_id,
            "tracking_candidate_set_digest": candidate_set_digest,
            "tracking_review_decision_id": item.review_decision_id,
        },
    )
    return reviewed, len(protected_by_ref)


__all__ = [
    "TemporalTrackBatchApplyPlan",
    "TemporalTrackBatchApplyService",
    "TemporalTrackBatchPreview",
    "TemporalTrackBatchProposal",
    "TemporalTrackBatchProposalItem",
]
