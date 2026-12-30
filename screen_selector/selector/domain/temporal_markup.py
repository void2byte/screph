"""Canonical Selector-owned temporal markup contracts."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from screen_selector.capture.domain.temporal_identity import SourceFrameRef


TRACK_STATES = {"tracked", "occluded", "lost", "outside"}
IDENTITY_LINEAGE_SCHEMA = "temporal-identity-lineage.v1"
IDENTITY_LINEAGE_OPERATIONS = {"split", "merge", "reassign"}


@dataclass(frozen=True, slots=True)
class TemporalIdentityLineage:
    """Validated lineage emitted by one canonical identity operation."""

    operation: str
    source_track_ids: tuple[str, ...]
    target_track_ids: tuple[str, ...]
    canonical_revision: int
    reason_code: str = "identity_edit"
    role: str = ""
    schema_version: str = IDENTITY_LINEAGE_SCHEMA

    def __post_init__(self) -> None:
        operation = str(self.operation or "").strip().lower()
        if operation not in IDENTITY_LINEAGE_OPERATIONS:
            raise ValueError("Unsupported temporal identity lineage operation.")
        source_ids = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(self.source_track_ids or ())
                if str(item).strip()
            )
        )
        target_ids = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(self.target_track_ids or ())
                if str(item).strip()
            )
        )
        if not source_ids or not target_ids:
            raise ValueError(
                "Temporal identity lineage requires source and target ids."
            )
        if len(source_ids) > 64 or len(target_ids) > 64:
            raise ValueError("Temporal identity lineage exceeds its bound.")
        reason_code = str(self.reason_code or "").strip()
        role = str(self.role or "").strip()
        if not reason_code or len(reason_code) > 128 or len(role) > 64:
            raise ValueError("Temporal identity lineage reason/role is invalid.")
        if int(self.canonical_revision) < 1:
            raise ValueError(
                "Temporal identity lineage canonical_revision must be positive."
            )
        if self.schema_version != IDENTITY_LINEAGE_SCHEMA:
            raise ValueError(
                "Temporal identity lineage has an unsupported schema_version."
            )
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "source_track_ids", source_ids)
        object.__setattr__(self, "target_track_ids", target_ids)
        object.__setattr__(self, "canonical_revision", int(self.canonical_revision))
        object.__setattr__(self, "reason_code", reason_code)
        object.__setattr__(self, "role", role)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "operation": self.operation,
            "source_track_ids": list(self.source_track_ids),
            "target_track_ids": list(self.target_track_ids),
            "canonical_revision": self.canonical_revision,
            "reason_code": self.reason_code,
            "role": self.role,
        }

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "TemporalIdentityLineage":
        if not isinstance(payload, Mapping):
            raise ValueError("Temporal identity lineage must be an object.")
        return cls(
            operation=str(payload.get("operation") or ""),
            source_track_ids=tuple(payload.get("source_track_ids") or ()),
            target_track_ids=tuple(payload.get("target_track_ids") or ()),
            canonical_revision=int(payload.get("canonical_revision", 0)),
            reason_code=str(payload.get("reason_code") or ""),
            role=str(payload.get("role") or ""),
            schema_version=str(payload.get("schema_version") or ""),
        )


@dataclass(frozen=True, slots=True)
class TemporalElementMembership:
    """Explicitly confirmed identity of the authored element on an observation."""

    element_id: str
    element_uuid: str

    def __post_init__(self) -> None:
        for value in (self.element_id, self.element_uuid):
            if not isinstance(value, str) or not value or value != value.strip():
                raise ValueError("Temporal membership requires exact element id and UUID.")

    def to_dict(self) -> dict[str, str]:
        return {"element_id": self.element_id, "element_uuid": self.element_uuid}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TemporalElementMembership":
        if not isinstance(payload, Mapping) or set(payload) != {"element_id", "element_uuid"}:
            raise ValueError("Invalid temporal element membership.")
        return cls(payload["element_id"], payload["element_uuid"])


@dataclass(frozen=True, slots=True)
class TemporalTrackObservation:
    source_frame_ref: SourceFrameRef
    bbox: tuple[float, float, float, float] | None
    state: str = "tracked"
    confidence: float | None = None
    keyframe: bool = False
    source: str = "cv_candidate"
    protected: bool = False
    element_membership: TemporalElementMembership | None = None

    def __post_init__(self) -> None:
        if self.state not in TRACK_STATES:
            raise ValueError(f"Unsupported temporal track state: {self.state!r}.")
        if self.bbox is not None and (
            len(self.bbox) != 4
            or not all(math.isfinite(float(value)) for value in self.bbox)
            or self.bbox[2] <= 0
            or self.bbox[3] <= 0
        ):
            raise ValueError(
                "Temporal bbox must be finite (x, y, width, height) "
                "with positive size."
            )
        if self.confidence is not None and (
            isinstance(self.confidence, bool) or not math.isfinite(float(self.confidence))
            or not 0.0 <= self.confidence <= 1.0
        ):
            raise ValueError(
                "Temporal observation confidence must be finite and in [0, 1]."
            )
        if self.bbox is not None:
            object.__setattr__(self, "bbox", tuple(float(value) for value in self.bbox))
        if self.confidence is not None:
            object.__setattr__(self, "confidence", float(self.confidence))
        if self.source not in {"manual", "cv_candidate", "interpolation"}:
            raise ValueError(f"Unsupported temporal observation source: {self.source!r}.")
        if self.element_membership is not None:
            if not isinstance(self.element_membership, TemporalElementMembership):
                raise TypeError("Invalid temporal element membership.")
            if self.source_frame_ref.source_frame_ordinal is None:
                raise ValueError("Temporal element membership requires an exact source frame ordinal.")

    def is_on_frame(self, frame: SourceFrameRef | None) -> bool:
        """Match the authored asset/revision/ordinal identity; timing is supplementary."""
        ref = self.source_frame_ref
        return (frame is not None and ref.source_frame_ordinal is not None
                and ref.asset_id == frame.asset_id
                and ref.asset_revision_id == frame.asset_revision_id
                and ref.source_frame_ordinal == frame.source_frame_ordinal)

    def matches_element(
        self, element_id: str, element_uuid: str, frame: SourceFrameRef | None,
    ) -> bool:
        membership = self.element_membership
        return (membership is not None and membership.element_id == element_id
                and membership.element_uuid == element_uuid and self.is_on_frame(frame))

    @property
    def protected_from_cv(self) -> bool:
        return self.protected or self.source == "manual" or self.element_membership is not None

    def to_dict(self) -> dict[str, Any]:
        result = {
            "source_frame_ref": self.source_frame_ref.to_dict(),
            "bbox": list(self.bbox) if self.bbox is not None else None,
            "state": self.state,
            "confidence": self.confidence,
            "keyframe": self.keyframe,
            "source": self.source,
            "protected": self.protected,
        }
        if self.element_membership is not None:
            result["element_membership"] = self.element_membership.to_dict()
        return result

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TemporalTrackObservation":
        bbox = payload.get("bbox")
        return cls(
            SourceFrameRef.from_dict(payload["source_frame_ref"]),
            tuple(float(value) for value in bbox) if bbox is not None else None,
            str(payload.get("state") or "tracked"),
            payload.get("confidence"),
            bool(payload.get("keyframe", False)),
            str(payload.get("source") or "cv_candidate"),
            bool(payload.get("protected", False)),
            TemporalElementMembership.from_dict(payload["element_membership"])
            if "element_membership" in payload else None,
        )


@dataclass(frozen=True, slots=True)
class TemporalTrack:
    track_id: str
    label: str
    observations: tuple[TemporalTrackObservation, ...]
    source_run_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.track_id.strip():
            raise ValueError("Temporal track_id must not be empty.")
        refs = [item.source_frame_ref for item in self.observations]
        if len(refs) != len(set(refs)):
            raise ValueError("Temporal track contains duplicate source frame observations.")
        lineage = self.metadata.get("identity_lineage")
        if lineage is not None:
            TemporalIdentityLineage.from_mapping(lineage)

    @property
    def identity_lineage(self) -> TemporalIdentityLineage | None:
        lineage = self.metadata.get("identity_lineage")
        if lineage is None:
            return None
        return TemporalIdentityLineage.from_mapping(lineage)

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "label": self.label,
            "source_run_id": self.source_run_id,
            "observations": [item.to_dict() for item in self.observations],
            "metadata": dict(self.metadata),
        }

    def with_observation(
        self,
        observation: TemporalTrackObservation,
    ) -> "TemporalTrack":
        observations = [
            item
            for item in self.observations
            if item.source_frame_ref != observation.source_frame_ref
        ]
        observations.append(observation)
        observations.sort(
            key=lambda item: (
                item.source_frame_ref.asset_id,
                item.source_frame_ref.source_frame_ordinal
                if item.source_frame_ref.source_frame_ordinal is not None
                else -1,
            )
        )
        return TemporalTrack(
            self.track_id,
            self.label,
            tuple(observations),
            self.source_run_id,
            self.metadata,
        )

    def without_observation(self, source_frame_ref: SourceFrameRef) -> "TemporalTrack":
        return TemporalTrack(
            self.track_id,
            self.label,
            tuple(item for item in self.observations if item.source_frame_ref != source_frame_ref),
            self.source_run_id,
            self.metadata,
        )

    def interpolated_bbox(self, source_frame_ref: SourceFrameRef):
        exact_observation = next(
            (
                item
                for item in self.observations
                if item.source_frame_ref == source_frame_ref
            ),
            None,
        )
        # A declared loss/outside state is an exact lifecycle fact.  Never
        # replace it with a plausible interpolated tracked rectangle.
        if exact_observation is not None:
            if exact_observation.state in {"lost", "outside"}:
                return None
            return exact_observation.bbox
        ordinal = source_frame_ref.source_frame_ordinal
        if ordinal is None:
            return None
        candidates = [
            item
            for item in self.observations
            if item.keyframe
            and item.bbox is not None
            and item.source_frame_ref.asset_id == source_frame_ref.asset_id
            and item.source_frame_ref.asset_revision_id == source_frame_ref.asset_revision_id
            and item.source_frame_ref.source_frame_ordinal is not None
        ]
        before = [item for item in candidates if item.source_frame_ref.source_frame_ordinal < ordinal]
        after = [item for item in candidates if item.source_frame_ref.source_frame_ordinal > ordinal]
        if not before or not after:
            return None
        left = max(before, key=lambda item: item.source_frame_ref.source_frame_ordinal)
        right = min(after, key=lambda item: item.source_frame_ref.source_frame_ordinal)
        left_ordinal = int(left.source_frame_ref.source_frame_ordinal)
        right_ordinal = int(right.source_frame_ref.source_frame_ordinal)
        ratio = (ordinal - left_ordinal) / float(right_ordinal - left_ordinal)
        return tuple(
            float(left.bbox[index])
            + (float(right.bbox[index]) - float(left.bbox[index])) * ratio
            for index in range(4)
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TemporalTrack":
        return cls(
            str(payload.get("track_id") or ""),
            str(payload.get("label") or ""),
            tuple(
                TemporalTrackObservation.from_dict(item)
                for item in payload.get("observations") or ()
            ),
            str(payload.get("source_run_id") or ""),
            dict(payload.get("metadata") or {}),
        )


__all__ = [
    "IDENTITY_LINEAGE_OPERATIONS",
    "IDENTITY_LINEAGE_SCHEMA",
    "TemporalElementMembership",
    "TemporalIdentityLineage",
    "TemporalTrack",
    "TemporalTrackObservation",
    "TRACK_STATES",
]
