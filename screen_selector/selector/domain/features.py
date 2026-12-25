"""Primitive image feature models for selector planning data."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from screen_selector.selector.domain.geometry import (
    GeometryBounds,
    GeometryKind,
    GeometryV1,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def next_utc_iso(previous: str) -> str:
    """Return a UTC timestamp that is strictly newer than ``previous``."""
    now = datetime.now(timezone.utc)
    try:
        previous_value = datetime.fromisoformat(str(previous or ""))
        if previous_value.tzinfo is None:
            previous_value = previous_value.replace(tzinfo=timezone.utc)
        else:
            previous_value = previous_value.astimezone(timezone.utc)
    except ValueError:
        return now.isoformat()
    if now <= previous_value:
        now = previous_value + timedelta(microseconds=1)
    return now.isoformat()


def new_feature_id() -> str:
    return f"feat_{uuid.uuid4().hex[:12]}"


class FeatureKind(Enum):
    PIXEL = "pixel"
    REGION = "region"
    PATTERN = "pattern"
    REGION_GRID = "region_grid"
    STATIC_DIFF = "static_diff"

    @classmethod
    def from_string(cls, value: str) -> "FeatureKind":
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError("Feature kind must not be empty.")
        try:
            return cls(normalized)
        except ValueError as exc:
            raise ValueError(f"Unknown feature kind: {normalized!r}.") from exc


class CoordinateSpace(Enum):
    SCREENSHOT_RAW_PX = "screenshot_raw_px"
    CANVAS_LOGICAL_PX = "canvas_logical_px"
    SCREEN_PHYSICAL_PX = "screen_physical_px"
    SCREEN_LOGICAL_PX = "screen_logical_px"
    WINDOW_LOGICAL_PX = "window_logical_px"
    WINDOW_CLIENT_LOGICAL_PX = "window_client_logical_px"

    @classmethod
    def from_string(cls, value: str) -> "CoordinateSpace":
        normalized = str(value or "").strip().lower()
        if not normalized:
            raise ValueError("Coordinate space must not be empty.")
        try:
            return cls(normalized)
        except ValueError as exc:
            raise ValueError(f"Unknown coordinate space: {normalized!r}.") from exc


@dataclass
class FeaturePoint:
    x: int
    y: int
    space: CoordinateSpace = CoordinateSpace.SCREENSHOT_RAW_PX

    def as_tuple(self) -> Tuple[int, int]:
        return int(self.x), int(self.y)


@dataclass
class FeatureGeometry:
    type: str = "rect"
    bbox: Dict[str, int] = field(default_factory=dict)
    points: List[Tuple[float, float]] = field(default_factory=list)
    coordinate_space: str = CoordinateSpace.SCREENSHOT_RAW_PX.value
    source_size: Tuple[int, int] | None = None
    source_revision: str = ""
    geometry_revision: int = 0
    closed: bool | None = None

    @property
    def x(self) -> int:
        return int(self.bbox.get("x", 0) or 0)

    @property
    def y(self) -> int:
        return int(self.bbox.get("y", 0) or 0)

    @property
    def w(self) -> int:
        return int(self.bbox.get("w", 0) or 0)

    @property
    def h(self) -> int:
        return int(self.bbox.get("h", 0) or 0)

    @property
    def center(self) -> FeaturePoint:
        return FeaturePoint(self.x + self.w // 2, self.y + self.h // 2)

    @property
    def geometry_v1(self) -> GeometryV1:
        kind = str(self.type or "").strip().lower()
        context = dict(
            coordinate_space=self.coordinate_space,
            source_size=self.source_size,
            source_revision=self.source_revision,
            geometry_revision=self.geometry_revision,
        )
        if kind == "rect":
            return GeometryV1.rect(
                GeometryBounds.from_xywh(self.x, self.y, self.w, self.h),
                **context,
            )
        if kind == "ellipse":
            return GeometryV1.ellipse(
                GeometryBounds.from_xywh(self.x, self.y, self.w, self.h),
                **context,
            )
        if kind == "polygon":
            return GeometryV1(
                GeometryKind.POLYGON,
                points=tuple(self.points),
                closed=True,
                **context,
            )
        if kind not in {"path", "polyline"}:
            raise ValueError(f"Unsupported feature Geometry V1 type: {kind!r}.")
        return GeometryV1(
            GeometryKind.POLYLINE,
            points=tuple(self.points),
            closed=bool(self.closed),
            **context,
        )

    @classmethod
    def from_geometry_v1(cls, geometry: GeometryV1) -> "FeatureGeometry":
        if not isinstance(geometry, GeometryV1):
            raise TypeError("FeatureGeometry.from_geometry_v1 requires GeometryV1.")
        bbox = geometry.bounds.to_bbox_payload()
        return cls(
            type={
                GeometryKind.RECT: "rect",
                GeometryKind.ELLIPSE: "ellipse",
                GeometryKind.POLYGON: "polygon",
                GeometryKind.POLYLINE: "path",
            }[geometry.kind],
            bbox={
                "x": int(round(float(bbox["x"]))),
                "y": int(round(float(bbox["y"]))),
                "w": int(round(float(bbox["w"]))),
                "h": int(round(float(bbox["h"]))),
            },
            points=list(geometry.points),
            coordinate_space=geometry.coordinate_space,
            source_size=geometry.source_size,
            source_revision=geometry.source_revision,
            geometry_revision=geometry.geometry_revision,
            closed=geometry.closed,
        )


@dataclass
class ImagePrimitiveFeature:
    kind: FeatureKind
    id: str = field(default_factory=new_feature_id)
    display_id: str = ""
    name: str = ""
    description_human: str = ""
    geometry: Optional[FeatureGeometry] = None
    point: Optional[FeaturePoint] = None
    color: Dict[str, Any] = field(default_factory=dict)
    summary: Dict[str, Any] = field(default_factory=dict)
    pattern: Dict[str, Any] = field(default_factory=dict)
    grid: Dict[str, Any] = field(default_factory=dict)
    diff: Dict[str, Any] = field(default_factory=dict)
    base_feature_id: str = ""
    compare_feature_id: str = ""
    target_point: Optional[FeaturePoint] = None
    target_offset: Dict[str, int] = field(default_factory=dict)
    asset_ref: str = ""
    mask_ref: str = ""
    preview_ref: str = ""
    asset_meta: Dict[str, Any] = field(default_factory=dict)
    source: Dict[str, Any] = field(default_factory=dict)
    owner_element_id: str = ""
    authoring_selector_mode: str = ""
    tags: List[str] = field(default_factory=list)
    properties: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def touch(self) -> None:
        self.updated_at = next_utc_iso(self.updated_at)

    def mark_assets_stale(self, reason: str = "") -> bool:
        """Mark saved bitmap artifacts as out of date after visual edits."""
        if not isinstance(self.asset_meta, dict) or not self.asset_meta:
            return False
        changed = False
        for meta in self.asset_meta.values():
            if not isinstance(meta, dict):
                continue
            if meta.get("stale") is not True:
                changed = True
            meta["stale"] = True
            if reason:
                if meta.get("stale_reason") != reason:
                    changed = True
                meta["stale_reason"] = reason
        return changed

    @property
    def display_name(self) -> str:
        return self.name or self.kind.value


@dataclass
class FeatureMatch:
    """Planning/runtime envelope for a concrete feature occurrence."""

    feature_id: str
    id: str = field(default_factory=lambda: f"match_{uuid.uuid4().hex[:12]}")
    kind: str = "manual_match"
    bbox: Dict[str, int] = field(default_factory=dict)
    score: float = 1.0
    target_point: Optional[FeaturePoint] = None
    source: str = "manual_selection"
    coordinate_contract: Dict[str, Any] = field(default_factory=dict)
    source_image: Dict[str, Any] = field(default_factory=dict)
    description_human: str = ""
    properties: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def touch(self) -> None:
        self.updated_at = next_utc_iso(self.updated_at)
