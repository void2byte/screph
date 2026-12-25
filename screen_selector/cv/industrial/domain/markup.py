from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Any

from ...app_mode import AppMode
from ...markup_types import INDUSTRIAL_MARKUP_CATALOG, validate_markup_type_ref
from .runs import IndustrialCvRun


INDUSTRIAL_MARKUP_REFS_SCHEMA = "industrial-markup-refs.v1"


@dataclass(frozen=True)
class IndustrialMarkupRef:
    markup_candidate_id: str
    evidence_kind: str
    evidence_id: str
    run_id: str
    action_id: str
    type_id: str
    type_namespace: str = INDUSTRIAL_MARKUP_CATALOG.type_namespace
    type_catalog_id: str = INDUSTRIAL_MARKUP_CATALOG.catalog_id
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
            raise ValueError("Industrial markup ref markup_candidate_id is required.")
        if not evidence_kind:
            raise ValueError("Industrial markup ref evidence_kind is required.")
        if not evidence_id:
            raise ValueError("Industrial markup ref evidence_id is required.")
        if not run_id:
            raise ValueError("Industrial markup ref run_id is required.")
        if not action_id:
            raise ValueError("Industrial markup ref action_id is required.")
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
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialMarkupRef":
        if not isinstance(payload, dict):
            raise ValueError("Industrial markup ref payload must be an object.")
        return cls(
            markup_candidate_id=str(payload.get("markup_candidate_id") or ""),
            evidence_kind=str(payload.get("evidence_kind") or ""),
            evidence_id=str(payload.get("evidence_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            action_id=str(payload.get("action_id") or ""),
            type_namespace=str(
                payload.get("type_namespace") or INDUSTRIAL_MARKUP_CATALOG.type_namespace
            ),
            type_catalog_id=str(
                payload.get("type_catalog_id") or INDUSTRIAL_MARKUP_CATALOG.catalog_id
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
class IndustrialMarkupRefPackage:
    run_id: str
    plan_id: str
    refs: tuple[IndustrialMarkupRef, ...]
    cv_mode: str = AppMode.INDUSTRIAL.value
    type_catalog_id: str = INDUSTRIAL_MARKUP_CATALOG.catalog_id
    type_namespace: str = INDUSTRIAL_MARKUP_CATALOG.type_namespace
    schema_version: str = INDUSTRIAL_MARKUP_REFS_SCHEMA

    def __post_init__(self) -> None:
        """Keep candidate lookup unambiguous without rewriting persisted IDs."""
        refs = tuple(self.refs)
        seen: set[str] = set()
        for ref in refs:
            candidate_id = ref.markup_candidate_id
            if candidate_id in seen:
                raise ValueError(
                    "Industrial markup refs package has duplicate "
                    f"markup_candidate_id {candidate_id!r}."
                )
            seen.add(candidate_id)
        object.__setattr__(self, "refs", refs)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialMarkupRefPackage":
        if not isinstance(payload, dict):
            raise ValueError("Industrial markup refs package must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != INDUSTRIAL_MARKUP_REFS_SCHEMA:
            raise ValueError("Industrial markup refs package has an unsupported schema_version.")
        cv_mode = str(payload.get("cv_mode") or "")
        if cv_mode != AppMode.INDUSTRIAL.value:
            raise ValueError("Industrial markup refs package cv_mode must be industrial.")
        return cls(
            run_id=str(payload.get("run_id") or ""),
            plan_id=str(payload.get("plan_id") or ""),
            refs=tuple(
                IndustrialMarkupRef.from_dict(dict(item))
                for item in list(payload.get("refs") or [])
                if isinstance(item, dict)
            ),
            type_catalog_id=str(
                payload.get("type_catalog_id") or INDUSTRIAL_MARKUP_CATALOG.catalog_id
            ),
            type_namespace=str(
                payload.get("type_namespace") or INDUSTRIAL_MARKUP_CATALOG.type_namespace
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


def map_industrial_run_to_markup_refs(
    run: IndustrialCvRun,
    *,
    artifact_refs: dict[str, str] | None = None,
) -> IndustrialMarkupRefPackage:
    if not isinstance(run, IndustrialCvRun):
        raise TypeError("map_industrial_run_to_markup_refs requires an IndustrialCvRun.")
    artifacts = dict(artifact_refs or {})
    refs: list[IndustrialMarkupRef] = []
    for action_id, output in dict(run.outputs or {}).items():
        output_data = dict(dict(output or {}).get("data", {}) or {})
        industrial = output_data.get("industrial")
        if not isinstance(industrial, dict):
            continue
        refs.extend(_component_refs(run, str(action_id), industrial, artifacts))
        refs.extend(
            _template_match_refs(
                run, str(action_id), industrial, artifacts,
                spatial=dict(output_data.get("spatial") or {}),
            )
        )
        refs.extend(
            _measurement_refs(
                run, str(action_id), industrial, artifacts,
                spatial=dict(output_data.get("spatial") or {}),
            )
        )
        refs.extend(_decision_refs(run, str(action_id), industrial, artifacts))
        refs.extend(_reference_diff_refs(run, str(action_id), industrial, artifacts))
    return IndustrialMarkupRefPackage(
        run_id=run.run_id,
        plan_id=run.plan_id,
        refs=tuple(refs),
    )


def _component_refs(
    run: IndustrialCvRun,
    action_id: str,
    industrial: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[IndustrialMarkupRef]:
    rows = []
    for item in _dict_rows(industrial.get("components")):
        evidence_id = str(item.get("component_id") or "")
        if not evidence_id:
            raise ValueError("Industrial component markup mapping requires component_id.")
        rows.append(
            IndustrialMarkupRef(
                markup_candidate_id=_candidate_id(run.run_id, action_id, "component", evidence_id),
                evidence_kind="component",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                type_id="PART",
                source_artifact_key="components",
                source_artifact_ref=artifact_refs.get("components", ""),
                geometry=_bbox_geometry(item.get("bbox")),
                properties={
                    "area_px2": item.get("area_px2"),
                    "centroid": dict(item.get("centroid", {}) or {}),
                    "label": item.get("label"),
                    "space": str(item.get("space") or "current_px"),
                },
            )
        )
    return rows


def _template_match_refs(
    run: IndustrialCvRun,
    action_id: str,
    industrial: dict[str, Any],
    artifact_refs: dict[str, str],
    *,
    spatial: dict[str, Any] | None = None,
) -> list[IndustrialMarkupRef]:
    rows = []
    for item in _dict_rows(industrial.get("template_matches")):
        evidence_id = str(item.get("match_id") or "")
        if not evidence_id:
            raise ValueError("Industrial template match markup mapping requires match_id.")
        rows.append(
            IndustrialMarkupRef(
                markup_candidate_id=_candidate_id(run.run_id, action_id, "template_match", evidence_id),
                evidence_kind="template_match",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                type_id="REFERENCE_MARK",
                source_artifact_key="template_matches",
                source_artifact_ref=artifact_refs.get("template_matches", ""),
                geometry=_template_match_geometry(item, spatial=spatial),
                properties={
                    "score": item.get("score"),
                    "reference_ref": str(item.get("reference_ref") or ""),
                    "reference_hash": str(item.get("reference_hash") or ""),
                    "space": str(item.get("space") or "current_px"),
                },
            )
        )
    return rows


def _template_match_geometry(
    item: dict[str, Any], *, spatial: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Candidate geometry of a match, which template_match reports as [x1, y1, x2, y2]."""
    bbox = item.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        x1, y1, x2, y2 = bbox
        item = {**item, "bbox": {"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1}}
    try:
        return _measurement_geometry(item, spatial=spatial)
    except ValueError:
        # Not a translation: keep the match as run evidence instead of misplacing it.
        return {}


def _measurement_refs(
    run: IndustrialCvRun,
    action_id: str,
    industrial: dict[str, Any],
    artifact_refs: dict[str, str],
    *,
    spatial: dict[str, Any] | None = None,
) -> list[IndustrialMarkupRef]:
    rows = []
    for index, item in enumerate(_dict_rows(industrial.get("measurements")), start=1):
        evidence_id = str(item.get("measurement_id") or f"measurement_{index:06d}")
        rows.append(
            IndustrialMarkupRef(
                markup_candidate_id=_candidate_id(run.run_id, action_id, "measurement", evidence_id),
                evidence_kind="measurement",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                type_id=_measurement_type(item),
                source_artifact_key="measurements",
                source_artifact_ref=artifact_refs.get("measurements", ""),
                geometry=_measurement_geometry(item, spatial=spatial),
                properties=dict(item),
            )
        )
    return rows


def _decision_refs(
    run: IndustrialCvRun,
    action_id: str,
    industrial: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[IndustrialMarkupRef]:
    rows = []
    for index, item in enumerate(_dict_rows(industrial.get("decisions")), start=1):
        # Reference decisions are scalar evidence, not a second spatial candidate.
        # The localized result is mapped once by _reference_diff_refs below.
        if item.get("kind") == "reference_diff":
            continue
        evidence_id = str(item.get("decision_id") or f"decision_{index:06d}")
        type_id = "TOLERANCE_REGION" if str(item.get("kind") or "") == "nominal_tolerance" else "DEFECT"
        if item.get("passed") is False:
            type_id = "DEFECT"
        rows.append(
            IndustrialMarkupRef(
                markup_candidate_id=_candidate_id(run.run_id, action_id, "decision", evidence_id),
                evidence_kind="decision",
                evidence_id=evidence_id,
                run_id=run.run_id,
                action_id=action_id,
                type_id=type_id,
                source_artifact_key="decisions",
                source_artifact_ref=artifact_refs.get("decisions", ""),
                properties=dict(item),
            )
        )
    return rows


def _reference_diff_refs(
    run: IndustrialCvRun,
    action_id: str,
    industrial: dict[str, Any],
    artifact_refs: dict[str, str],
) -> list[IndustrialMarkupRef]:
    diff = industrial.get("reference_diff")
    if not isinstance(diff, dict) or diff.get("passed") is not False:
        return []
    # _changed_bbox emits current-image x/y/width/height, or None for no pixels.
    # Missing/invalid geometry stays in run evidence; never invent a defect ROI.
    bbox = diff.get("changed_bbox")
    if not isinstance(bbox, dict):
        return []
    try:
        values = tuple(bbox[key] for key in ("x", "y", "width", "height"))
        if any(isinstance(value, bool) for value in values):
            return []
        x, y, width, height = (float(value) for value in values)
    except (KeyError, TypeError, ValueError, OverflowError):
        return []
    if (
        not all(isfinite(value) for value in (x, y, width, height, x + width, y + height))
        or x < 0.0 or y < 0.0 or width <= 0.0 or height <= 0.0
    ):
        return []
    evidence_id = str(diff.get("reference_ref") or "reference_diff")
    return [
        IndustrialMarkupRef(
            markup_candidate_id=_candidate_id(run.run_id, action_id, "reference_diff", evidence_id),
            evidence_kind="reference_diff",
            evidence_id=evidence_id,
            run_id=run.run_id,
            action_id=action_id,
            type_id="DEFECT",
            source_artifact_key="reference_diff",
            source_artifact_ref=artifact_refs.get("reference_diff", ""),
            geometry=_bbox_geometry(diff.get("changed_bbox")),
            properties=dict(diff),
        )
    ]


def _measurement_type(item: dict[str, Any]) -> str:
    kind = str(item.get("kind") or "").strip().lower()
    if kind in {"angle", "distance"}:
        return "MEASUREMENT_ZONE"
    if kind == "circle":
        return "HOLE"
    if kind in {"rotated_rect", "contour"}:
        return "PART"
    return "MEASUREMENT_ZONE"


def _measurement_geometry(
    item: dict[str, Any], *, spatial: dict[str, Any] | None = None
) -> dict[str, Any]:
    bbox = item.get("bbox") or item.get("bbox_px")
    if isinstance(bbox, dict):
        geometry = _bbox_geometry(bbox)
        if str(item.get("space") or "current_px") == "current_px":
            matrix = dict(spatial or {}).get("current_to_base")
            if matrix is not None:
                x_offset, y_offset = _translation_only_offset(matrix)
                geometry["bbox"]["x"] += x_offset
                geometry["bbox"]["y"] += y_offset
                geometry["space"] = "image_px"
        return geometry
    points = item.get("points_px")
    if isinstance(points, dict):
        values = [value for value in points.values() if isinstance(value, dict)]
        if values:
            return {"type": "points", "space": "current_px", "points": values}
    if isinstance(points, list) and points:
        return {"type": "points", "space": "current_px", "points": points}
    return {}


def _translation_only_offset(matrix: Any) -> tuple[float, float]:
    """Reject unsupported geometric transforms instead of misplacing markup."""
    try:
        rows = [[float(value) for value in row] for row in matrix]
        if len(rows) != 3 or any(len(row) != 3 for row in rows):
            raise ValueError
        values = [value for row in rows for value in row]
        if not all(isfinite(value) for value in values):
            raise ValueError
        if (
            rows[0][0] != 1.0 or rows[0][1] != 0.0
            or rows[1][0] != 0.0 or rows[1][1] != 1.0
            or rows[2] != [0.0, 0.0, 1.0]
        ):
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Industrial measurement geometry requires a translation-only source transform."
        ) from exc
    return rows[0][2], rows[1][2]


def _bbox_geometry(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    width = value.get("width", value.get("w", 0.0))
    height = value.get("height", value.get("h", 0.0))
    return {
        "type": "bbox",
        "space": str(value.get("space") or "current_px"),
        "bbox": {
            "x": float(value.get("x", value.get("x1", 0.0)) or 0.0),
            "y": float(value.get("y", value.get("y1", 0.0)) or 0.0),
            "width": float(width or 0.0),
            "height": float(height or 0.0),
        },
    }


def _dict_rows(value: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in list(value or []) if isinstance(item, dict)]


def _candidate_id(run_id: str, action_id: str, kind: str, evidence_id: str) -> str:
    return (
        f"industrial:{_safe_token(run_id)}:{_safe_token(action_id)}:"
        f"{_safe_token(kind)}:{_safe_token(evidence_id)}"
    )


def _safe_token(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in text)
    return cleaned.strip("_") or "unknown"
