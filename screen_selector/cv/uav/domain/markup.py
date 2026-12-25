from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from visual_authoring.geometry import GeometryBounds

from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1

from ...app_mode import AppMode
from ...markup_types import UAV_MARKUP_CATALOG, validate_markup_type_ref
from .runs import UavCvRun


UAV_MARKUP_REFS_SCHEMA = "uav-markup-refs.v2"


@dataclass(frozen=True)
class UavMarkupRef:
    markup_candidate_id: str
    evidence_kind: str
    evidence_id: str
    run_id: str
    action_id: str
    type_id: str
    type_namespace: str = UAV_MARKUP_CATALOG.type_namespace
    type_catalog_id: str = UAV_MARKUP_CATALOG.catalog_id
    frame_id: str = ""
    element_id: str = ""
    region_id: str = ""
    feature_id: str = ""
    source_artifact_key: str = ""
    source_artifact_ref: str = ""
    geometry: dict[str, Any] = field(default_factory=dict)
    properties: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        candidate_id = str(self.markup_candidate_id or "").strip()
        evidence_kind = str(self.evidence_kind or "").strip()
        evidence_id = str(self.evidence_id or "").strip()
        run_id = str(self.run_id or "").strip()
        action_id = str(self.action_id or "").strip()
        if not candidate_id:
            raise ValueError("UAV markup ref markup_candidate_id is required.")
        if not evidence_kind:
            raise ValueError("UAV markup ref evidence_kind is required.")
        if not evidence_id:
            raise ValueError("UAV markup ref evidence_id is required.")
        if not run_id:
            raise ValueError("UAV markup ref run_id is required.")
        if not action_id:
            raise ValueError("UAV markup ref action_id is required.")
        normalized_type = validate_markup_type_ref(
            catalog_id=self.type_catalog_id,
            type_id=self.type_id,
        )
        object.__setattr__(self, "markup_candidate_id", candidate_id)
        object.__setattr__(self, "evidence_kind", evidence_kind)
        object.__setattr__(self, "evidence_id", evidence_id)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "action_id", action_id)
        object.__setattr__(self, "type_namespace", normalized_type["type_namespace"])
        object.__setattr__(self, "type_catalog_id", normalized_type["type_catalog_id"])
        object.__setattr__(self, "type_id", normalized_type["type_id"])
        object.__setattr__(self, "frame_id", str(self.frame_id or "").strip())
        object.__setattr__(self, "element_id", str(self.element_id or "").strip())
        object.__setattr__(self, "region_id", str(self.region_id or "").strip())
        object.__setattr__(self, "feature_id", str(self.feature_id or "").strip())
        object.__setattr__(
            self,
            "source_artifact_key",
            str(self.source_artifact_key or "").strip(),
        )
        object.__setattr__(
            self,
            "source_artifact_ref",
            str(self.source_artifact_ref or "").strip(),
        )
        object.__setattr__(self, "geometry", dict(self.geometry or {}))
        object.__setattr__(self, "properties", dict(self.properties or {}))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavMarkupRef":
        if not isinstance(payload, dict):
            raise ValueError("UAV markup ref payload must be an object.")
        return cls(
            markup_candidate_id=str(payload.get("markup_candidate_id") or ""),
            evidence_kind=str(payload.get("evidence_kind") or ""),
            evidence_id=str(payload.get("evidence_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            action_id=str(payload.get("action_id") or ""),
            type_namespace=str(
                payload.get("type_namespace") or UAV_MARKUP_CATALOG.type_namespace
            ),
            type_catalog_id=str(
                payload.get("type_catalog_id") or UAV_MARKUP_CATALOG.catalog_id
            ),
            type_id=str(payload.get("type_id") or ""),
            frame_id=str(payload.get("frame_id") or ""),
            element_id=str(payload.get("element_id") or ""),
            region_id=str(payload.get("region_id") or ""),
            feature_id=str(payload.get("feature_id") or ""),
            source_artifact_key=str(payload.get("source_artifact_key") or ""),
            source_artifact_ref=str(payload.get("source_artifact_ref") or ""),
            geometry=dict(payload.get("geometry", {}) or {}),
            properties=dict(payload.get("properties", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "markup_candidate_id": self.markup_candidate_id,
            "evidence_kind": self.evidence_kind,
            "evidence_id": self.evidence_id,
            "run_id": self.run_id,
            "action_id": self.action_id,
            "type_namespace": self.type_namespace,
            "type_catalog_id": self.type_catalog_id,
            "type_id": self.type_id,
        }
        for key, value in (
            ("frame_id", self.frame_id),
            ("element_id", self.element_id),
            ("region_id", self.region_id),
            ("feature_id", self.feature_id),
            ("source_artifact_key", self.source_artifact_key),
            ("source_artifact_ref", self.source_artifact_ref),
        ):
            if value:
                payload[key] = value
        if self.geometry:
            payload["geometry"] = dict(self.geometry)
        if self.properties:
            payload["properties"] = dict(self.properties)
        return payload


@dataclass(frozen=True)
class UavMarkupRefPackage:
    run_id: str
    plan_id: str
    refs: tuple[UavMarkupRef, ...]
    cv_mode: str = AppMode.UAV.value
    type_catalog_id: str = UAV_MARKUP_CATALOG.catalog_id
    type_namespace: str = UAV_MARKUP_CATALOG.type_namespace
    schema_version: str = UAV_MARKUP_REFS_SCHEMA

    def __post_init__(self) -> None:
        # Review and promotion must resolve a candidate ID to the same row.
        # Reject even identical duplicates rather than silently selecting one.
        seen: set[str] = set()
        for ref in self.refs:
            candidate_id = ref.markup_candidate_id
            if candidate_id in seen:
                raise ValueError(
                    "UAV markup refs package contains duplicate "
                    f"markup_candidate_id: {candidate_id!r}."
                )
            seen.add(candidate_id)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavMarkupRefPackage":
        if not isinstance(payload, dict):
            raise ValueError("UAV markup refs package must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != UAV_MARKUP_REFS_SCHEMA:
            raise ValueError("UAV markup refs package has an unsupported schema_version.")
        cv_mode = str(payload.get("cv_mode") or "")
        if cv_mode != AppMode.UAV.value:
            raise ValueError("UAV markup refs package cv_mode must be uav.")
        return cls(
            run_id=str(payload.get("run_id") or ""),
            plan_id=str(payload.get("plan_id") or ""),
            refs=tuple(
                UavMarkupRef.from_dict(dict(item))
                for item in list(payload.get("refs") or [])
                if isinstance(item, dict)
            ),
            type_catalog_id=str(
                payload.get("type_catalog_id") or UAV_MARKUP_CATALOG.catalog_id
            ),
            type_namespace=str(
                payload.get("type_namespace") or UAV_MARKUP_CATALOG.type_namespace
            ),
            schema_version=schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for item in self.refs:
            counts[item.evidence_kind] = counts.get(item.evidence_kind, 0) + 1
        return {
            "schema_version": self.schema_version,
            "cv_mode": self.cv_mode,
            "type_namespace": self.type_namespace,
            "type_catalog_id": self.type_catalog_id,
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "summary": {
                "candidate_count": len(self.refs),
                "by_evidence_kind": counts,
            },
            "refs": [item.to_dict() for item in self.refs],
        }


def map_uav_run_to_markup_refs(
    run: UavCvRun,
    *,
    artifact_refs: dict[str, str] | None = None,
) -> UavMarkupRefPackage:
    if not isinstance(run, UavCvRun):
        raise TypeError("map_uav_run_to_markup_refs requires a UavCvRun.")
    refs: list[UavMarkupRef] = []
    artifacts = dict(artifact_refs or {})
    for action_id, output in dict(run.outputs or {}).items():
        uav = dict(dict(output or {}).get("data", {}) or {}).get("uav")
        if not isinstance(uav, dict):
            continue
        refs.extend(_detection_refs(run, str(action_id), uav, artifacts))
        refs.extend(_segment_refs(run, str(action_id), uav, artifacts))
        refs.extend(_change_refs(run, str(action_id), uav, artifacts))
        refs.extend(_geo_observation_refs(run, str(action_id), uav, artifacts))
        refs.extend(_quality_refs(run, str(action_id), uav, artifacts))
    return UavMarkupRefPackage(
        run_id=run.run_id,
        plan_id=run.plan_id,
        refs=tuple(refs),
    )


def _detection_refs(
    run: UavCvRun,
    action_id: str,
    uav: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[UavMarkupRef]:
    rows = []
    offset_x, offset_y = _roi_offset(uav)
    for item in _dict_rows(uav.get("detections")):
        evidence_id = str(item.get("detection_id") or "")
        if not evidence_id:
            raise ValueError("UAV detection markup mapping requires detection_id.")
        rows.append(
            UavMarkupRef(
                markup_candidate_id=_candidate_id(run.run_id, action_id, "detection", evidence_id),
                evidence_kind="detection",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                frame_id=str(item.get("frame_id") or ""),
                type_id=_uav_detection_type(item),
                source_artifact_key="detections",
                source_artifact_ref=artifact_refs.get("detections", ""),
                geometry=_bbox_geometry(
                    item.get("bbox"),
                    offset_x=offset_x,
                    offset_y=offset_y,
                ),
                properties={
                    "class_label": str(item.get("class_label") or ""),
                    "confidence": item.get("confidence"),
                    "area_px2": item.get("area_px2"),
                    "space": str(item.get("space") or "frame_px"),
                    "centroid": _offset_point(
                        item.get("centroid"),
                        offset_x=offset_x,
                        offset_y=offset_y,
                    ),
                    "backend": str(item.get("backend") or ""),
                },
            )
        )
    return rows


def _segment_refs(
    run: UavCvRun,
    action_id: str,
    uav: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[UavMarkupRef]:
    rows = []
    offset_x, offset_y = _roi_offset(uav)
    for item in _dict_rows(uav.get("segments")):
        evidence_id = str(item.get("segment_id") or "")
        if not evidence_id:
            raise ValueError("UAV segment markup mapping requires segment_id.")
        geometry = _region_geometry(
            item.get("bbox"),
            uav=uav,
            polygon=item.get("polygon"),
            offset_x=offset_x,
            offset_y=offset_y,
        )
        rows.append(
            UavMarkupRef(
                markup_candidate_id=_candidate_id(run.run_id, action_id, "segment", evidence_id),
                evidence_kind="segment",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                frame_id=str(item.get("frame_id") or ""),
                type_id="AOI",
                source_artifact_key="segments",
                source_artifact_ref=artifact_refs.get("segments", ""),
                geometry=geometry,
                properties={
                    "area_px2": item.get("area_px2"),
                    "space": str(item.get("space") or "frame_px"),
                    "centroid": _offset_point(
                        item.get("centroid"),
                        offset_x=offset_x,
                        offset_y=offset_y,
                    ),
                    "backend": str(item.get("backend") or ""),
                },
            )
        )
    return rows


def _change_refs(
    run: UavCvRun,
    action_id: str,
    uav: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[UavMarkupRef]:
    rows = []
    offset_x, offset_y = _roi_offset(uav)
    for item in _dict_rows(uav.get("change_results")):
        if item.get("changed") is not True:
            continue
        evidence_id = str(item.get("change_id") or "")
        if not evidence_id or not dict(item.get("bbox", {}) or {}):
            # Global change metrics remain explainable evidence, but they are not
            # eligible to become a canonical CHANGE_REGION without identity and
            # explicit frame-space geometry.
            continue
        rows.append(
            UavMarkupRef(
                markup_candidate_id=_candidate_id(
                    run.run_id,
                    action_id,
                    "change",
                    evidence_id,
                ),
                evidence_kind="change",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                frame_id=str(item.get("frame_id") or ""),
                type_id="CHANGE_REGION",
                source_artifact_key="changes",
                source_artifact_ref=artifact_refs.get("changes", ""),
                geometry=_region_geometry(
                    item.get("bbox"),
                    uav=uav,
                    offset_x=offset_x,
                    offset_y=offset_y,
                ),
                properties={
                    "source_ref": str(item.get("source_ref") or ""),
                    "reference_frame_id": str(
                        item.get("reference_frame_id") or ""
                    ),
                    "reference_source_ref": str(
                        item.get("reference_source_ref") or ""
                    ),
                    "reference_timestamp_ms": item.get(
                        "reference_timestamp_ms"
                    ),
                    "current_timestamp_ms": item.get("current_timestamp_ms"),
                    "timestamp_delta_ms": item.get("timestamp_delta_ms"),
                    "score": item.get("score"),
                    "space": str(item.get("space") or "frame_px"),
                    "thresholds": dict(item.get("thresholds", {}) or {}),
                    "metrics": dict(item.get("metrics", {}) or {}),
                },
            )
        )
    return rows


def _geo_observation_refs(
    run: UavCvRun,
    action_id: str,
    uav: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[UavMarkupRef]:
    rows = []
    for item in _dict_rows(uav.get("geo_observations")):
        evidence_id = str(item.get("observation_id") or "")
        if not evidence_id:
            raise ValueError("UAV geo observation markup mapping requires observation_id.")
        rows.append(
            UavMarkupRef(
                markup_candidate_id=_candidate_id(
                    run.run_id,
                    action_id,
                    "geo_observation",
                    evidence_id,
                ),
                evidence_kind="geo_observation",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                frame_id=str(item.get("frame_id") or ""),
                type_id="GEO_OBSERVATION",
                source_artifact_key="geo_observations",
                source_artifact_ref=artifact_refs.get("geo_observations", ""),
                geometry=dict(item.get("geometry", {}) or {}),
                properties={
                    "detection_id": str(item.get("detection_id") or ""),
                    "timestamp_ms": item.get("timestamp_ms"),
                    "space": str(item.get("space") or "geo_wgs84"),
                    "properties": dict(item.get("properties", {}) or {}),
                    "provenance": dict(item.get("provenance", {}) or {}),
                },
            )
        )
    return rows


def _quality_refs(
    run: UavCvRun,
    action_id: str,
    uav: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[UavMarkupRef]:
    rows = []
    for index, item in enumerate(_dict_rows(uav.get("quality")), start=1):
        if item.get("passed") is not False:
            continue
        evidence_id = str(
            item.get("quality_id")
            or item.get("code")
            or item.get("metric")
            or f"quality_{index:06d}"
        )
        rows.append(
            UavMarkupRef(
                markup_candidate_id=_candidate_id(run.run_id, action_id, "quality", evidence_id),
                evidence_kind="quality_issue",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                frame_id=str(item.get("frame_id") or dict(uav.get("frame", {}) or {}).get("frame_id") or ""),
                type_id="QUALITY_ISSUE",
                source_artifact_key="quality_metrics",
                source_artifact_ref=artifact_refs.get("quality_metrics", ""),
                properties=dict(item),
            )
        )
    return rows


def _uav_detection_type(item: dict[str, Any]) -> str:
    label = str(item.get("class_label") or "").strip().lower()
    mapping = {
        "vehicle": "VEHICLE",
        "car": "VEHICLE",
        "truck": "VEHICLE",
        "person": "PERSON",
        "pedestrian": "PERSON",
        "building": "BUILDING",
        "road": "ROAD",
        "water": "WATER",
        "vegetation": "VEGETATION",
        "tree": "VEGETATION",
    }
    return mapping.get(label, "OBJECT_CANDIDATE")


def _bbox_geometry(
    value: Any,
    *,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {
        "type": "bbox",
        "space": str(value.get("space") or "frame_px"),
        "bbox": {
            "x": float(value.get("x", 0.0) or 0.0) + float(offset_x),
            "y": float(value.get("y", 0.0) or 0.0) + float(offset_y),
            "width": float(value.get("width", 0.0) or 0.0),
            "height": float(value.get("height", 0.0) or 0.0),
        },
    }


def _region_geometry(
    value: Any,
    *,
    uav: dict[str, Any],
    polygon: Any = None,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    frame = dict(uav.get("frame", {}) or {})
    shape = frame.get("shape")
    source_size = None
    if isinstance(shape, (list, tuple)) and len(shape) >= 2:
        source_size = (int(shape[1]), int(shape[0]))
    context = {
        "coordinate_space": "frame_px",
        "source_size": source_size,
        "source_revision": str(frame.get("content_hash") or ""),
    }
    if isinstance(polygon, list) and polygon:
        points = _offset_polygon(polygon, offset_x=offset_x, offset_y=offset_y)
        geometry = GeometryV1(
            GeometryKind.POLYGON,
            points=tuple(tuple(point) for point in points),
            **context,
        )
    else:
        geometry = GeometryV1.rect(
            GeometryBounds.from_xywh(
                float(value.get("x", 0.0) or 0.0) + offset_x,
                float(value.get("y", 0.0) or 0.0) + offset_y,
                value.get("width"),
                value.get("height"),
            ),
            **context,
        )
    return geometry.to_payload()


def _offset_bbox(
    value: Any,
    *,
    offset_x: float,
    offset_y: float,
) -> dict[str, float]:
    return dict(
        _bbox_geometry(
            value,
            offset_x=offset_x,
            offset_y=offset_y,
        ).get("bbox", {})
    )


def _roi_offset(uav: dict[str, Any]) -> tuple[float, float]:
    preprocessing = dict(uav.get("preprocessing", {}) or {})
    roi = dict(preprocessing.get("roi", {}) or {})
    if str(roi.get("space") or "frame_px") != "frame_px":
        raise ValueError("UAV ROI evidence offset must use frame_px space.")
    return (
        float(roi.get("x", 0.0) or 0.0),
        float(roi.get("y", 0.0) or 0.0),
    )


def _offset_point(
    value: Any,
    *,
    offset_x: float,
    offset_y: float,
) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    return {
        "x": float(value.get("x", 0.0) or 0.0) + float(offset_x),
        "y": float(value.get("y", 0.0) or 0.0) + float(offset_y),
    }


def _offset_polygon(
    value: list[Any],
    *,
    offset_x: float,
    offset_y: float,
) -> list[list[float]]:
    points: list[list[float]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("UAV segment polygon points must be [x, y] pairs.")
        points.append(
            [
                float(item[0]) + float(offset_x),
                float(item[1]) + float(offset_y),
            ]
        )
    return points


def _dict_rows(value: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in list(value or []) if isinstance(item, dict)]


def _candidate_id(run_id: str, action_id: str, kind: str, evidence_id: str) -> str:
    return (
        f"uav:{_safe_token(run_id)}:{_safe_token(action_id)}:"
        f"{_safe_token(kind)}:{_safe_token(evidence_id)}"
    )


def _safe_token(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in text)
    return cleaned.strip("_") or "unknown"
