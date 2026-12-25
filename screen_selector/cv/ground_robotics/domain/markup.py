from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...markup_types import GROUND_ROBOTICS_MARKUP_CATALOG, validate_markup_type_ref


GROUND_ROBOTICS_MARKUP_REFS_SCHEMA = "ground-robotics-markup-refs.v1"
GROUND_ROBOTICS_MODE_ID = "ground_robotics"


@dataclass(frozen=True)
class GroundRoboticsMarkupRef:
    markup_candidate_id: str
    evidence_kind: str
    evidence_id: str
    source_id: str
    type_id: str
    type_namespace: str = GROUND_ROBOTICS_MARKUP_CATALOG.type_namespace
    type_catalog_id: str = GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id
    frame_id: str = ""
    element_id: str = ""
    region_id: str = ""
    feature_id: str = ""
    map_region_id: str = ""
    source_artifact_key: str = ""
    source_artifact_ref: str = ""
    geometry: dict[str, Any] = field(default_factory=dict)
    properties: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        candidate_id = str(self.markup_candidate_id or "").strip()
        evidence_kind = str(self.evidence_kind or "").strip()
        evidence_id = str(self.evidence_id or "").strip()
        source_id = str(self.source_id or "").strip()
        if not candidate_id:
            raise ValueError("Ground robotics markup ref markup_candidate_id is required.")
        if not evidence_kind:
            raise ValueError("Ground robotics markup ref evidence_kind is required.")
        if not evidence_id:
            raise ValueError("Ground robotics markup ref evidence_id is required.")
        if not source_id:
            raise ValueError("Ground robotics markup ref source_id is required.")
        normalized_type = validate_markup_type_ref(
            catalog_id=self.type_catalog_id,
            type_id=self.type_id,
        )
        object.__setattr__(self, "markup_candidate_id", candidate_id)
        object.__setattr__(self, "evidence_kind", evidence_kind)
        object.__setattr__(self, "evidence_id", evidence_id)
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "type_namespace", normalized_type["type_namespace"])
        object.__setattr__(self, "type_catalog_id", normalized_type["type_catalog_id"])
        object.__setattr__(self, "type_id", normalized_type["type_id"])
        object.__setattr__(self, "frame_id", str(self.frame_id or "").strip())
        object.__setattr__(self, "element_id", str(self.element_id or "").strip())
        object.__setattr__(self, "region_id", str(self.region_id or "").strip())
        object.__setattr__(self, "feature_id", str(self.feature_id or "").strip())
        object.__setattr__(self, "map_region_id", str(self.map_region_id or "").strip())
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
    def from_dict(cls, payload: dict[str, Any]) -> "GroundRoboticsMarkupRef":
        if not isinstance(payload, dict):
            raise ValueError("Ground robotics markup ref payload must be an object.")
        return cls(
            markup_candidate_id=str(payload.get("markup_candidate_id") or ""),
            evidence_kind=str(payload.get("evidence_kind") or ""),
            evidence_id=str(payload.get("evidence_id") or ""),
            source_id=str(payload.get("source_id") or ""),
            type_namespace=str(
                payload.get("type_namespace")
                or GROUND_ROBOTICS_MARKUP_CATALOG.type_namespace
            ),
            type_catalog_id=str(
                payload.get("type_catalog_id")
                or GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id
            ),
            type_id=str(payload.get("type_id") or ""),
            frame_id=str(payload.get("frame_id") or ""),
            element_id=str(payload.get("element_id") or ""),
            region_id=str(payload.get("region_id") or ""),
            feature_id=str(payload.get("feature_id") or ""),
            map_region_id=str(payload.get("map_region_id") or ""),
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
            "source_id": self.source_id,
            "type_namespace": self.type_namespace,
            "type_catalog_id": self.type_catalog_id,
            "type_id": self.type_id,
        }
        for key, value in (
            ("frame_id", self.frame_id),
            ("element_id", self.element_id),
            ("region_id", self.region_id),
            ("feature_id", self.feature_id),
            ("map_region_id", self.map_region_id),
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
class GroundRoboticsMarkupRefPackage:
    source_id: str
    refs: tuple[GroundRoboticsMarkupRef, ...]
    cv_mode: str = GROUND_ROBOTICS_MODE_ID
    type_catalog_id: str = GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id
    type_namespace: str = GROUND_ROBOTICS_MARKUP_CATALOG.type_namespace
    schema_version: str = GROUND_ROBOTICS_MARKUP_REFS_SCHEMA

    def __post_init__(self) -> None:
        """A reviewed candidate ID must select exactly one ref in this package."""
        refs = tuple(self.refs)
        seen: set[str] = set()
        for ref in refs:
            if ref.markup_candidate_id in seen:
                raise ValueError(
                    "Ground robotics markup refs package has duplicate "
                    f"markup_candidate_id {ref.markup_candidate_id!r}."
                )
            seen.add(ref.markup_candidate_id)
        object.__setattr__(self, "refs", refs)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GroundRoboticsMarkupRefPackage":
        if not isinstance(payload, dict):
            raise ValueError("Ground robotics markup refs package must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != GROUND_ROBOTICS_MARKUP_REFS_SCHEMA:
            raise ValueError(
                "Ground robotics markup refs package has an unsupported schema_version."
            )
        cv_mode = str(payload.get("cv_mode") or "")
        if cv_mode != GROUND_ROBOTICS_MODE_ID:
            raise ValueError("Ground robotics markup refs package cv_mode must be ground_robotics.")
        return cls(
            source_id=str(payload.get("source_id") or ""),
            refs=tuple(
                GroundRoboticsMarkupRef.from_dict(dict(item))
                for item in list(payload.get("refs") or [])
                if isinstance(item, dict)
            ),
            type_catalog_id=str(
                payload.get("type_catalog_id")
                or GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id
            ),
            type_namespace=str(
                payload.get("type_namespace")
                or GROUND_ROBOTICS_MARKUP_CATALOG.type_namespace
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
            "source_id": self.source_id,
            "summary": {
                "candidate_count": len(self.refs),
                "by_evidence_kind": counts,
            },
            "refs": [item.to_dict() for item in self.refs],
        }


def map_ground_robotics_evidence_to_markup_refs(
    payload: dict[str, Any],
    *,
    source_id: str,
    artifact_refs: dict[str, str] | None = None,
) -> GroundRoboticsMarkupRefPackage:
    if not isinstance(payload, dict):
        raise ValueError("Ground robotics evidence payload must be an object.")
    normalized_source_id = str(source_id or "").strip()
    if not normalized_source_id:
        raise ValueError("Ground robotics markup mapping source_id is required.")
    artifacts = dict(artifact_refs or {})
    refs: list[GroundRoboticsMarkupRef] = []
    refs.extend(_rows_to_refs(payload, "obstacles", "obstacle", "OBSTACLE", normalized_source_id, artifacts))
    refs.extend(
        _rows_to_refs(
            payload,
            "traversable_areas",
            "traversable_area",
            "TRAVERSABLE_AREA",
            normalized_source_id,
            artifacts,
        )
    )
    refs.extend(
        _rows_to_refs(
            payload,
            "non_traversable_areas",
            "non_traversable_area",
            "NON_TRAVERSABLE_AREA",
            normalized_source_id,
            artifacts,
        )
    )
    refs.extend(_rows_to_refs(payload, "hazards", "hazard", "HAZARD", normalized_source_id, artifacts))
    refs.extend(_rows_to_refs(payload, "landmarks", "landmark", "LANDMARK", normalized_source_id, artifacts))
    refs.extend(_rows_to_refs(payload, "path_corridors", "path_corridor", "PATH_CORRIDOR", normalized_source_id, artifacts))
    refs.extend(_rows_to_refs(payload, "depth_regions", "depth_region", "DEPTH_REGION", normalized_source_id, artifacts))
    refs.extend(_rows_to_refs(payload, "sensor_artifacts", "sensor_artifact", "SENSOR_ARTIFACT", normalized_source_id, artifacts))
    refs.extend(_rows_to_refs(payload, "map_regions", "map_region", "MAP_REGION", normalized_source_id, artifacts))
    return GroundRoboticsMarkupRefPackage(
        source_id=normalized_source_id,
        refs=tuple(refs),
    )


def _rows_to_refs(
    payload: dict[str, Any],
    collection_key: str,
    evidence_kind: str,
    type_id: str,
    source_id: str,
    artifact_refs: dict[str, str],
) -> list[GroundRoboticsMarkupRef]:
    rows = []
    for index, item in enumerate(_dict_rows(payload.get(collection_key)), start=1):
        evidence_id = str(
            item.get("id")
            or item.get(f"{evidence_kind}_id")
            or item.get("region_id")
            or f"{evidence_kind}_{index:06d}"
        )
        rows.append(
            GroundRoboticsMarkupRef(
                markup_candidate_id=_candidate_id(source_id, evidence_kind, evidence_id),
                evidence_kind=evidence_kind,
                evidence_id=evidence_id,
                source_id=source_id,
                type_id=type_id,
                frame_id=str(item.get("frame_id") or ""),
                map_region_id=str(item.get("map_region_id") or ""),
                source_artifact_key=collection_key,
                source_artifact_ref=artifact_refs.get(collection_key, ""),
                geometry=dict(item.get("geometry", {}) or _bbox_geometry(item.get("bbox"))),
                properties={
                    key: value
                    for key, value in dict(item).items()
                    if key not in {"geometry", "bbox"}
                },
            )
        )
    return rows


def _bbox_geometry(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {
        "type": "bbox",
        "space": str(value.get("space") or "frame_px"),
        "bbox": {
            "x": float(value.get("x", 0.0) or 0.0),
            "y": float(value.get("y", 0.0) or 0.0),
            "width": float(value.get("width", value.get("w", 0.0)) or 0.0),
            "height": float(value.get("height", value.get("h", 0.0)) or 0.0),
        },
    }


def _dict_rows(value: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in list(value or []) if isinstance(item, dict)]


def _candidate_id(source_id: str, kind: str, evidence_id: str) -> str:
    return (
        f"ground_robotics:{_safe_token(source_id)}:"
        f"{_safe_token(kind)}:{_safe_token(evidence_id)}"
    )


def _safe_token(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in text)
    return cleaned.strip("_") or "unknown"
