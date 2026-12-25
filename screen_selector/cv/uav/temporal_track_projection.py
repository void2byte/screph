"""Read-only UAV projection of an accepted canonical TemporalTrack."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.domain.temporal_markup import TemporalTrack


class UavTemporalTrackProjectionError(ValueError):
    def __init__(self, issue_code: str, message: str) -> None:
        issue_code = str(issue_code or "").strip()
        if not issue_code:
            raise ValueError("UAV temporal projection issue_code is required.")
        super().__init__(str(message or "").strip())
        self.issue_code = issue_code


@dataclass(frozen=True, slots=True)
class UavTemporalTrackProjectionContract:
    source_revisions: Mapping[str, str]
    coordinate_space: str = "source_image_px"
    clock_domain: str = "timeline_frame"

    def __post_init__(self) -> None:
        revisions = {
            str(asset_id or "").strip(): str(revision or "").strip()
            for asset_id, revision in dict(self.source_revisions or {}).items()
        }
        if not revisions or any(not key or not value for key, value in revisions.items()):
            raise ValueError("UAV temporal projection source revisions are required.")
        if self.coordinate_space != "source_image_px":
            raise ValueError("UAV track projection requires source_image_px bboxes.")
        if self.clock_domain != "timeline_frame":
            raise ValueError("UAV track projection requires timeline_frame identity.")
        object.__setattr__(self, "source_revisions", MappingProxyType(revisions))


@dataclass(frozen=True, slots=True)
class UavTemporalTrackObservationProjection:
    source_frame_ref: SourceFrameRef
    bbox: tuple[float, float, float, float]
    state: str
    confidence: float
    keyframe: bool


@dataclass(frozen=True, slots=True)
class UavTrackGroupProjection:
    track_group_id: str
    track_id: str
    source_run_id: str
    source_digest: str
    run_digest: str
    observations: tuple[UavTemporalTrackObservationProjection, ...]
    type_id: str = "TRACK_GROUP"
    read_only: bool = True


def project_accepted_temporal_track_to_uav(
    track: TemporalTrack,
    contract: UavTemporalTrackProjectionContract,
) -> UavTrackGroupProjection:
    """Project canonical bbox observations; never create UAV-owned markup."""

    if not isinstance(track, TemporalTrack):
        raise TypeError("UAV temporal projection requires TemporalTrack.")
    if not isinstance(contract, UavTemporalTrackProjectionContract):
        raise TypeError("UAV temporal projection requires a typed contract.")
    metadata = dict(track.metadata or {})
    if metadata.get("coordinate_space") != contract.coordinate_space:
        raise UavTemporalTrackProjectionError(
            "uav_temporal_track_coordinate_space_mismatch",
            "Accepted TemporalTrack has another coordinate space.",
        )
    if metadata.get("clock_domain") != contract.clock_domain:
        raise UavTemporalTrackProjectionError(
            "uav_temporal_track_clock_domain_mismatch",
            "Accepted TemporalTrack has another clock domain.",
        )
    source_digest = str(metadata.get("source_digest") or "").strip()
    run_digest = str(metadata.get("run_digest") or "").strip()
    if not _valid_digest(source_digest) or not _valid_digest(run_digest):
        raise UavTemporalTrackProjectionError(
            "uav_temporal_track_provenance_missing",
            "Accepted TemporalTrack has no source/run digest provenance.",
        )
    if not track.source_run_id:
        raise UavTemporalTrackProjectionError(
            "uav_temporal_track_run_identity_missing",
            "Accepted TemporalTrack has no source run identity.",
        )
    observations = []
    for item in track.observations:
        ref = item.source_frame_ref
        expected_revision = contract.source_revisions.get(ref.asset_id)
        if expected_revision != ref.asset_revision_id:
            raise UavTemporalTrackProjectionError(
                "uav_temporal_track_source_revision_mismatch",
                "TemporalTrack observation belongs to another source revision.",
            )
        x, y, width, height = item.bbox
        if width <= 0 or height <= 0:
            raise UavTemporalTrackProjectionError(
                "uav_temporal_track_bbox_invalid",
                "TemporalTrack observation has an invalid bbox.",
            )
        observations.append(
            UavTemporalTrackObservationProjection(
                source_frame_ref=ref,
                bbox=(float(x), float(y), float(width), float(height)),
                state=item.state,
                confidence=float(item.confidence),
                keyframe=bool(item.keyframe),
            )
        )
    if not observations:
        raise UavTemporalTrackProjectionError(
            "uav_temporal_track_observations_missing",
            "Accepted TemporalTrack has no bbox observations.",
        )
    return UavTrackGroupProjection(
        track_group_id=f"temporal-track:{track.track_id}",
        track_id=track.track_id,
        source_run_id=track.source_run_id,
        source_digest=source_digest,
        run_digest=run_digest,
        observations=tuple(observations),
    )


def _valid_digest(value: str) -> bool:
    if not value.startswith("sha256:") or len(value) != 71:
        return False
    try:
        int(value[7:], 16)
    except ValueError:
        return False
    return True


__all__ = [
    "UavTemporalTrackObservationProjection",
    "UavTemporalTrackProjectionContract",
    "UavTemporalTrackProjectionError",
    "UavTrackGroupProjection",
    "project_accepted_temporal_track_to_uav",
]
