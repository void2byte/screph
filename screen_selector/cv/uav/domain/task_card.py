from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping

from ...app_mode import AppMode, parse_app_mode
from ...markup_types import UAV_MARKUP_CATALOG
from .sources import UavSourceBundle


UAV_TASK_CARD_SCHEMA = "uav-vision-task-card.v4"
UAV_TEMPORAL_FRAME_PAIR_SCHEMA = "uav-temporal-frame-pair.v1"


@dataclass(frozen=True)
class UavTemporalFramePair:
    """Explicit reference/current identity for a two-frame UAV vision task."""

    reference_frame_ref: str
    current_frame_ref: str
    reference_timestamp_ms: float
    current_timestamp_ms: float
    schema_version: str = UAV_TEMPORAL_FRAME_PAIR_SCHEMA

    def __post_init__(self) -> None:
        schema_version = str(self.schema_version or "").strip()
        if schema_version != UAV_TEMPORAL_FRAME_PAIR_SCHEMA:
            raise ValueError(
                "UAV temporal frame pair has an unsupported schema_version."
            )
        reference_ref = str(self.reference_frame_ref or "").strip()
        current_ref = str(self.current_frame_ref or "").strip()
        if not reference_ref or not current_ref:
            raise ValueError(
                "UAV temporal frame pair requires reference_frame_ref and "
                "current_frame_ref."
            )
        if reference_ref == current_ref:
            raise ValueError(
                "UAV temporal frame pair reference and current frames must differ."
            )
        try:
            reference_time = float(self.reference_timestamp_ms)
            current_time = float(self.current_timestamp_ms)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "UAV temporal frame pair timestamps must be numbers."
            ) from exc
        if not math.isfinite(reference_time) or not math.isfinite(current_time):
            raise ValueError(
                "UAV temporal frame pair timestamps must be finite."
            )
        if current_time <= reference_time:
            raise ValueError(
                "UAV temporal frame pair current_timestamp_ms must be later than "
                "reference_timestamp_ms."
            )
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "reference_frame_ref", reference_ref)
        object.__setattr__(self, "current_frame_ref", current_ref)
        object.__setattr__(self, "reference_timestamp_ms", reference_time)
        object.__setattr__(self, "current_timestamp_ms", current_time)

    @property
    def delta_ms(self) -> float:
        return self.current_timestamp_ms - self.reference_timestamp_ms

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "UavTemporalFramePair":
        if not isinstance(payload, Mapping):
            raise ValueError("UAV temporal frame pair must be an object.")
        return cls(
            schema_version=str(
                payload.get("schema_version") or UAV_TEMPORAL_FRAME_PAIR_SCHEMA
            ),
            reference_frame_ref=str(
                payload.get("reference_frame_ref")
                or payload.get("reference_source_ref")
                or ""
            ),
            current_frame_ref=str(
                payload.get("current_frame_ref")
                or payload.get("current_source_ref")
                or ""
            ),
            reference_timestamp_ms=payload.get("reference_timestamp_ms"),
            current_timestamp_ms=payload.get("current_timestamp_ms"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "reference_frame_ref": self.reference_frame_ref,
            "current_frame_ref": self.current_frame_ref,
            "reference_timestamp_ms": self.reference_timestamp_ms,
            "current_timestamp_ms": self.current_timestamp_ms,
            "delta_ms": self.delta_ms,
        }


@dataclass(frozen=True)
class UavTaskCard:
    """User/agent UAV vision intent before a concrete CV plan exists."""

    task_id: str
    source_ref: str
    goal: str
    target_type: str
    cv_mode: AppMode = AppMode.UAV
    schema_version: str = UAV_TASK_CARD_SCHEMA
    type_catalog_id: str = UAV_MARKUP_CATALOG.catalog_id
    source_bundle: UavSourceBundle = field(
        default_factory=lambda: UavSourceBundle(source_id="")
    )
    roi: dict[str, Any] = field(default_factory=dict)
    temporal_frame_pair: UavTemporalFramePair | None = None
    constraints: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        schema_version = str(self.schema_version or "").strip()
        if schema_version != UAV_TASK_CARD_SCHEMA:
            raise ValueError(
                f"UAV task card schema_version must be {UAV_TASK_CARD_SCHEMA!r}."
            )
        mode = self.cv_mode
        if isinstance(mode, str):
            mode = parse_app_mode(mode)
        if mode is not AppMode.UAV:
            raise ValueError("UAV task card cv_mode must be 'uav'.")
        catalog_id = str(self.type_catalog_id or "").strip()
        if catalog_id != UAV_MARKUP_CATALOG.catalog_id:
            raise ValueError("UAV task card type_catalog_id must be 'uav'.")
        task_id = str(self.task_id or "").strip()
        source_ref = str(self.source_ref or "").strip()
        goal = str(self.goal or "").strip()
        if not task_id:
            raise ValueError("UAV task card task_id is required.")
        if not source_ref:
            raise ValueError("UAV task card source_ref is required.")
        if not goal:
            raise ValueError("UAV task card goal is required.")
        target = UAV_MARKUP_CATALOG.resolve_type(self.target_type)
        source_bundle = self.source_bundle
        if isinstance(source_bundle, Mapping):
            source_bundle = UavSourceBundle.from_dict(source_bundle)
        if not isinstance(source_bundle, UavSourceBundle):
            raise ValueError(
                "UAV task card source_bundle must be a UavSourceBundle or object."
            )
        if not source_bundle.source_id:
            source_bundle = UavSourceBundle(
                source_id=source_ref,
                source_kind=source_bundle.source_kind,
                media_refs=source_bundle.media_refs or (source_ref,),
                frame_index_ref=source_bundle.frame_index_ref,
                telemetry_ref=source_bundle.telemetry_ref,
                calibration_ref=source_bundle.calibration_ref,
                geo_transform_ref=source_bundle.geo_transform_ref,
                notes=source_bundle.notes,
                metadata=dict(source_bundle.metadata or {}),
            )
        temporal_pair = self.temporal_frame_pair
        if isinstance(temporal_pair, Mapping):
            temporal_pair = UavTemporalFramePair.from_dict(temporal_pair)
        if temporal_pair is not None and not isinstance(
            temporal_pair, UavTemporalFramePair
        ):
            raise ValueError(
                "UAV task card temporal_frame_pair must be an object."
            )
        if target.type_id == "TRACK_GROUP":
            raise ValueError(
                "UAV TRACK_GROUP tasks were removed; project an accepted "
                "TemporalTrack through the typed UAV projection contract."
            )
        if target.type_id == "CHANGE_REGION":
            if temporal_pair is None:
                raise ValueError(
                    "UAV CHANGE_REGION task requires temporal_frame_pair."
                )
            if source_ref != temporal_pair.current_frame_ref:
                raise ValueError(
                    "UAV CHANGE_REGION source_ref must equal the temporal pair "
                    "current_frame_ref."
                )
            missing_refs = [
                ref
                for ref in (
                    temporal_pair.reference_frame_ref,
                    temporal_pair.current_frame_ref,
                )
                if ref not in source_bundle.media_refs
            ]
            if missing_refs:
                raise ValueError(
                    "UAV CHANGE_REGION temporal frame refs must belong to "
                    f"source_bundle.media_refs: {missing_refs!r}."
                )
        elif temporal_pair is not None:
            raise ValueError(
                "UAV temporal frame pairs are supported only for "
                "CHANGE_REGION tasks."
            )
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "cv_mode", mode)
        object.__setattr__(self, "type_catalog_id", catalog_id)
        object.__setattr__(self, "task_id", task_id)
        object.__setattr__(self, "source_ref", source_ref)
        object.__setattr__(self, "goal", goal)
        object.__setattr__(self, "target_type", target.type_id)
        object.__setattr__(self, "source_bundle", source_bundle)
        object.__setattr__(self, "roi", _normalize_roi(self.roi))
        object.__setattr__(self, "temporal_frame_pair", temporal_pair)
        object.__setattr__(
            self,
            "constraints",
            tuple(
                item.strip()
                for item in _constraints(self.constraints)
                if item.strip()
            ),
        )
        object.__setattr__(self, "metadata", _mapping(self.metadata, "metadata"))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavTaskCard":
        if not isinstance(payload, dict):
            raise ValueError("UAV task card payload must be an object.")
        type_namespace = str(payload.get("type_namespace") or "").strip()
        if type_namespace and type_namespace != UAV_MARKUP_CATALOG.type_namespace:
            raise ValueError(
                "UAV task card type_namespace must be "
                f"{UAV_MARKUP_CATALOG.type_namespace!r}."
            )
        temporal_pair_payload = payload.get("temporal_frame_pair")
        if temporal_pair_payload in (None, ""):
            temporal_pair_payload = payload.get("frame_pair")
        temporal_pair = (
            UavTemporalFramePair.from_dict(temporal_pair_payload)
            if temporal_pair_payload not in (None, "")
            else None
        )
        if payload.get("temporal_frame_series") not in (None, ""):
            raise ValueError(
                "UAV temporal_frame_series was removed; use Video CV for "
                "temporal execution."
            )
        source_ref = str(
            payload.get("source_ref")
            or payload.get("frame_ref")
            or payload.get("source_image_ref")
            or (temporal_pair.current_frame_ref if temporal_pair else "")
            or ""
        )
        source_bundle_payload = payload.get("source_bundle")
        if source_bundle_payload in (None, ""):
            source_bundle_payload = {
                "source_id": source_ref,
                "source_kind": str(payload.get("source_kind") or "image_file"),
                "media_refs": [source_ref] if source_ref else [],
            }
        return cls(
            schema_version=str(
                payload.get("schema_version") or UAV_TASK_CARD_SCHEMA
            ),
            cv_mode=parse_app_mode(payload.get("cv_mode") or AppMode.UAV.value),
            task_id=str(payload.get("task_id") or payload.get("id") or ""),
            source_ref=source_ref,
            goal=str(payload.get("goal") or payload.get("task_goal") or ""),
            target_type=str(
                payload.get("target_type")
                or payload.get("expected_target_type")
                or payload.get("type_id")
                or ""
            ),
            type_catalog_id=str(
                payload.get("type_catalog_id") or UAV_MARKUP_CATALOG.catalog_id
            ),
            source_bundle=UavSourceBundle.from_dict(source_bundle_payload),
            roi=dict(payload.get("roi") or payload.get("selection_roi") or {}),
            temporal_frame_pair=temporal_pair,
            constraints=_constraints(payload.get("constraints")),
            metadata=_mapping(payload.get("metadata"), "metadata"),
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema_version": self.schema_version,
            "cv_mode": self.cv_mode.value,
            "task_id": self.task_id,
            "source_ref": self.source_ref,
            "goal": self.goal,
            "target_type": self.target_type,
            "type_catalog_id": self.type_catalog_id,
            "type_namespace": UAV_MARKUP_CATALOG.type_namespace,
            "source_bundle": self.source_bundle.to_dict(),
            "roi": dict(self.roi),
            "constraints": list(self.constraints),
            "metadata": dict(self.metadata),
        }
        if self.temporal_frame_pair is not None:
            payload["temporal_frame_pair"] = self.temporal_frame_pair.to_dict()
        return payload


def _normalize_roi(value: object) -> dict[str, Any]:
    roi = _mapping(value, "roi")
    if not roi:
        return {}
    space = str(roi.get("space") or "frame_px").strip()
    if space not in {"frame_px", "image_px"}:
        raise ValueError("UAV task card ROI space must be 'frame_px' or 'image_px'.")
    try:
        normalized = {
            "space": "frame_px",
            "x": int(roi.get("x", 0)),
            "y": int(roi.get("y", 0)),
            "width": int(roi.get("width", 0)),
            "height": int(roi.get("height", 0)),
        }
    except (TypeError, ValueError) as exc:
        raise ValueError("UAV task card ROI values must be integers.") from exc
    if normalized["x"] < 0 or normalized["y"] < 0:
        raise ValueError("UAV task card ROI origin must be non-negative.")
    if normalized["width"] <= 0 or normalized["height"] <= 0:
        raise ValueError("UAV task card ROI width and height must be positive.")
    return normalized


def _constraints(value: object) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    raise ValueError("UAV task card constraints must be a string or list.")


def _mapping(value: object, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"UAV task card {field_name} must be an object.")
    return dict(value)
