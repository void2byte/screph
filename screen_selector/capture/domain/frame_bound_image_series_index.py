"""Domain model for frame-bound image-series capture bindings."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Mapping

FRAME_BOUND_IMAGE_SERIES_INDEX_JSON_ROLE = "frame_bound_image_series_index"
FRAME_BOUND_IMAGE_SERIES_INDEX_SCHEMA_VERSION = 2


class FrameBoundImageSeriesIndexError(ValueError):
    pass


def _required_text(payload: Mapping[str, Any], key: str) -> str:
    value = str(payload.get(key) or "").strip()
    if not value:
        raise FrameBoundImageSeriesIndexError(
            f"Frame-bound image-series index requires non-empty {key!r}."
        )
    return value


def _bbox(value: object, *, field_name: str) -> tuple[int, int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise FrameBoundImageSeriesIndexError(
            f"{field_name} must contain exactly four integer coordinates."
        )
    try:
        return tuple(int(item) for item in value)  # type: ignore[return-value]
    except (TypeError, ValueError) as exc:
        raise FrameBoundImageSeriesIndexError(
            f"{field_name} must contain integer coordinates."
        ) from exc


@dataclass(frozen=True)
class FrameBoundImageSeriesCapture:
    capture_id: str
    frame_index: int
    image_series_entry_id: str = ""
    annotation_target_id: str = ""
    annotation: str = ""
    region_id: str = ""
    image_path: str = ""
    artifact_ref: str = ""
    bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
    captured_at: str = ""
    source: str = "capture_timeline"
    geometry_revision: int = 0

    def __post_init__(self) -> None:
        if not self.capture_id.strip():
            raise FrameBoundImageSeriesIndexError("capture_id must not be empty.")
        if self.frame_index < 0:
            raise FrameBoundImageSeriesIndexError("frame_index must be non-negative.")
        if not (self.image_series_entry_id or self.annotation_target_id):
            raise FrameBoundImageSeriesIndexError(
                "Capture requires image_series_entry_id or annotation_target_id."
            )
        if self.geometry_revision < 0:
            raise FrameBoundImageSeriesIndexError(
                "geometry_revision must be non-negative."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "capture_id": self.capture_id,
            "frame_index": self.frame_index,
            "image_series_entry_id": self.image_series_entry_id,
            "annotation_target_id": self.annotation_target_id,
            "annotation": self.annotation,
            "region_id": self.region_id,
            "image_path": self.image_path,
            "artifact_ref": self.artifact_ref,
            "bbox": list(self.bbox),
            "captured_at": self.captured_at,
            "source": self.source,
            "geometry_revision": self.geometry_revision,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FrameBoundImageSeriesCapture":
        try:
            frame_index = int(payload["frame_index"])
        except (KeyError, TypeError, ValueError) as exc:
            raise FrameBoundImageSeriesIndexError(
                "Capture frame_index must be an integer."
            ) from exc
        try:
            geometry_revision = int(payload.get("geometry_revision") or 0)
        except (TypeError, ValueError) as exc:
            raise FrameBoundImageSeriesIndexError(
                "Capture geometry_revision must be an integer."
            ) from exc
        return cls(
            capture_id=_required_text(payload, "capture_id"),
            frame_index=frame_index,
            image_series_entry_id=str(payload.get("image_series_entry_id") or ""),
            annotation_target_id=str(payload.get("annotation_target_id") or ""),
            annotation=str(payload.get("annotation") or ""),
            region_id=str(payload.get("region_id") or ""),
            image_path=str(payload.get("image_path") or ""),
            artifact_ref=str(payload.get("artifact_ref") or ""),
            bbox=_bbox(payload.get("bbox"), field_name="capture.bbox"),
            captured_at=str(payload.get("captured_at") or ""),
            source=str(payload.get("source") or "capture_timeline"),
            geometry_revision=geometry_revision,
        )


@dataclass(frozen=True)
class FrameBoundImageSeriesArea:
    area_id: str
    element_id: str
    label: str = ""
    last_known_bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
    coordinate_space: str = "canvas_image"
    captures: tuple[FrameBoundImageSeriesCapture, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_id": self.area_id,
            "element_id": self.element_id,
            "label": self.label,
            "last_known_bbox": list(self.last_known_bbox),
            "coordinate_space": self.coordinate_space,
            "captures": [capture.to_dict() for capture in self.captures],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FrameBoundImageSeriesArea":
        area_id = _required_text(payload, "area_id")
        raw_captures = payload.get("captures", ())
        if not isinstance(raw_captures, (list, tuple)):
            raise FrameBoundImageSeriesIndexError("area.captures must be an array.")
        captures = tuple(
            sorted(
                (
                    FrameBoundImageSeriesCapture.from_dict(item)
                    for item in raw_captures
                    if isinstance(item, Mapping)
                ),
                key=lambda item: (item.frame_index, item.captured_at, item.capture_id),
            )
        )
        if len({item.frame_index for item in captures}) != len(captures):
            raise FrameBoundImageSeriesIndexError(
                f"Area {area_id!r} contains duplicate frame_index values."
            )
        return cls(
            area_id=area_id,
            element_id=str(payload.get("element_id") or area_id),
            label=str(payload.get("label") or ""),
            last_known_bbox=_bbox(
                payload.get("last_known_bbox"),
                field_name="area.last_known_bbox",
            ),
            coordinate_space=str(payload.get("coordinate_space") or "canvas_image"),
            captures=captures,
        )


@dataclass(frozen=True)
class FrameBoundImageSeriesIndex:
    project_ref: Mapping[str, Any] = field(default_factory=dict)
    timeline_ref: Mapping[str, Any] = field(default_factory=dict)
    areas: Mapping[str, FrameBoundImageSeriesArea] = field(default_factory=dict)
    saved_at: str = ""

    def captures_for_area(
        self, area_id: str
    ) -> tuple[FrameBoundImageSeriesCapture, ...]:
        area = self.areas.get(str(area_id))
        return area.captures if area is not None else ()

    def add_capture(
        self,
        area_id: str,
        capture: FrameBoundImageSeriesCapture,
        *,
        element_id: str = "",
        label: str = "",
        last_known_bbox: tuple[int, int, int, int] | None = None,
    ) -> "FrameBoundImageSeriesIndex":
        normalized_area_id = str(area_id).strip()
        if not normalized_area_id:
            raise FrameBoundImageSeriesIndexError("area_id must not be empty.")
        current = self.areas.get(normalized_area_id)
        if current and any(
            item.frame_index == capture.frame_index for item in current.captures
        ):
            raise FrameBoundImageSeriesIndexError(
                f"Area {normalized_area_id!r} already has a capture for "
                f"frame {capture.frame_index}."
            )
        area = current or FrameBoundImageSeriesArea(
            area_id=normalized_area_id,
            element_id=element_id or normalized_area_id,
            label=label,
            last_known_bbox=last_known_bbox or capture.bbox,
        )
        captures = tuple(
            sorted(
                (*area.captures, capture),
                key=lambda item: (item.frame_index, item.captured_at, item.capture_id),
            )
        )
        area = replace(
            area,
            element_id=element_id or area.element_id,
            label=label or area.label,
            last_known_bbox=last_known_bbox or area.last_known_bbox,
            captures=captures,
        )
        areas = dict(self.areas)
        areas[normalized_area_id] = area
        return replace(self, areas=areas)

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": FRAME_BOUND_IMAGE_SERIES_INDEX_JSON_ROLE,
            "schema_version": FRAME_BOUND_IMAGE_SERIES_INDEX_SCHEMA_VERSION,
            "saved_at": self.saved_at
            or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "project_ref": dict(self.project_ref),
            "timeline_ref": dict(self.timeline_ref),
            "areas": {
                area_id: area.to_dict()
                for area_id, area in sorted(self.areas.items())
            },
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FrameBoundImageSeriesIndex":
        role = str(payload.get("json_role") or "")
        if role != FRAME_BOUND_IMAGE_SERIES_INDEX_JSON_ROLE:
            raise FrameBoundImageSeriesIndexError(
                "Invalid frame-bound image-series index role: "
                f"expected={FRAME_BOUND_IMAGE_SERIES_INDEX_JSON_ROLE!r} actual={role!r}"
            )
        try:
            version = int(payload["schema_version"])
        except (KeyError, TypeError, ValueError) as exc:
            raise FrameBoundImageSeriesIndexError(
                "Frame-bound image-series schema_version must be an integer."
            ) from exc
        if version != FRAME_BOUND_IMAGE_SERIES_INDEX_SCHEMA_VERSION:
            raise FrameBoundImageSeriesIndexError(
                "Unsupported frame-bound image-series index version: "
                f"{version}."
            )
        raw_areas = payload.get("areas", {})
        if not isinstance(raw_areas, Mapping):
            raise FrameBoundImageSeriesIndexError("areas must be an object.")
        areas: dict[str, FrameBoundImageSeriesArea] = {}
        for area_key, raw_area in raw_areas.items():
            if not isinstance(raw_area, Mapping):
                raise FrameBoundImageSeriesIndexError(
                    f"Area {area_key!r} must be an object."
                )
            area = FrameBoundImageSeriesArea.from_dict(raw_area)
            if str(area_key) != area.area_id:
                raise FrameBoundImageSeriesIndexError(
                    f"Area key {area_key!r} does not match area_id {area.area_id!r}."
                )
            areas[area.area_id] = area
        return cls(
            saved_at=str(payload.get("saved_at") or ""),
            project_ref=dict(payload.get("project_ref") or {}),
            timeline_ref=dict(payload.get("timeline_ref") or {}),
            areas=areas,
        )
