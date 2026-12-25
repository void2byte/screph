"""Qt-free T4 component evidence inspection, selection and overlay projection."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import hashlib
import math
from typing import Any

from .contracts import (
    InspectionCapability,
    InspectionPluginDescriptor,
    InspectionReport,
    InspectionRequest,
)


COMPONENT_EVIDENCE_PLUGIN_ID = "industrial.components"
COMPONENT_EVIDENCE_SCHEMA_VERSION = 1


def component_evidence_descriptor() -> InspectionPluginDescriptor:
    return InspectionPluginDescriptor(
        plugin_id=COMPONENT_EVIDENCE_PLUGIN_ID,
        label="Mask, Components & Contours",
        capabilities=(
            InspectionCapability.COMPONENTS,
            InspectionCapability.COMPARISON,
            InspectionCapability.PROVENANCE,
        ),
    )


class ComponentEvidenceInspector:
    def __init__(self, evidence_provider: Callable[[str], Mapping[str, Any] | None]):
        if not callable(evidence_provider):
            raise TypeError("evidence_provider must be callable")
        self._evidence_provider = evidence_provider

    def __call__(self, request: InspectionRequest) -> InspectionReport:
        supplied = self._evidence_provider(request.presentation_id)
        base_failure = _presentation_failure(supplied, request)
        if base_failure is not None:
            return base_failure
        payload = _evidence_payload(supplied)
        if not payload:
            return _failure(
                request,
                "unavailable",
                "component_evidence_unavailable",
            )
        schema_version = payload.get("schema_version")
        if schema_version != COMPONENT_EVIDENCE_SCHEMA_VERSION:
            return _failure(
                request,
                "unsupported_schema",
                "component_evidence_schema_unsupported",
                details={"found": schema_version, "supported": 1},
            )

        raw_diagnostics = payload.get("diagnostics", ())
        diagnostics_container_valid = (
            isinstance(raw_diagnostics, Sequence)
            and not isinstance(raw_diagnostics, (str, bytes))
        )
        diagnostics = [
            dict(item)
            for item in raw_diagnostics
            if isinstance(item, Mapping)
        ] if diagnostics_container_valid else []
        raw_context = payload.get("context")
        context_container_valid = isinstance(raw_context, Mapping)
        context = dict(raw_context) if context_container_valid else {}
        raw_records_value = payload.get("records", ())
        raw_links_value = payload.get("links", ())
        records_container_valid = (
            isinstance(raw_records_value, Sequence)
            and not isinstance(raw_records_value, (str, bytes))
        )
        links_container_valid = (
            isinstance(raw_links_value, Sequence)
            and not isinstance(raw_links_value, (str, bytes))
        )
        raw_records = raw_records_value if records_container_valid else ()
        raw_links = raw_links_value if links_container_valid else ()
        records = [
            dict(item)
            for item in raw_records
            if isinstance(item, Mapping)
        ]
        links = [
            dict(item)
            for item in raw_links
            if isinstance(item, Mapping)
        ]
        raw_material_status = payload.get("material_status")
        material_status_container_valid = isinstance(raw_material_status, Mapping)
        material_status = (
            dict(raw_material_status) if material_status_container_valid else {}
        )
        context_issues = _context_issues(context, payload, request)
        record_issues = _record_issues(
            records,
            links,
            mask_size=_size2(context.get("mask_size")),
        )
        if (
            not records_container_valid
            or not links_container_valid
            or not context_container_valid
            or not material_status_container_valid
            or not diagnostics_container_valid
            or len(records) != len(raw_records)
            or len(links) != len(raw_links)
        ):
            record_issues.append(
                {
                    "code": "component_evidence_payload_malformed",
                    "severity": "error",
                }
            )
        diagnostics.extend(context_issues)
        diagnostics.extend(record_issues)
        overlay_enabled = not context_issues and not record_issues and bool(
            material_status.get("mask_available")
        )
        if not material_status.get("mask_available"):
            diagnostics.append(
                {
                    "code": "component_mask_artifact_unavailable",
                    "severity": "error",
                }
            )
        intensity_available = bool(material_status.get("intensity_available"))
        if not intensity_available:
            diagnostics.append(
                {
                    "code": "component_intensity_artifact_unavailable",
                    "severity": "info",
                }
            )

        link_by_evidence = {
            str(item.get("evidence_id") or ""): str(
                item.get("component_id") or ""
            )
            for item in links
        }
        rows = [
            _table_row(
                record,
                component_id=link_by_evidence.get(
                    str(record.get("evidence_id") or ""), ""
                ),
                intensity_available=intensity_available,
            )
            for record in records
        ]
        summary = {
            "schema_version": COMPONENT_EVIDENCE_SCHEMA_VERSION,
            "status": "ready" if overlay_enabled else "invalid",
            "accepted_count": sum(bool(item.get("accepted")) for item in records),
            "rejected_count": sum(not bool(item.get("accepted")) for item in records),
            "component_rows": rows,
            "overlay_records": records if overlay_enabled else [],
            "overlay_enabled": overlay_enabled,
            "intensity_available": intensity_available,
            "available_layers": [
                "source",
                "mask",
                "accepted_labels",
                "rejected_labels",
                "selected_bbox_centroid_axis",
            ],
            "read_only": True,
            "main_roi_sampleability": "not_sampleable",
        }
        return InspectionReport(
            plugin_id=COMPONENT_EVIDENCE_PLUGIN_ID,
            presentation_id=request.presentation_id,
            summary=summary,
            diagnostics=tuple(diagnostics),
            provenance={
                "component_evidence_context": context,
                "component_evidence_links": links,
                "execution_recipe_root": context.get("execution_recipe_root"),
                "execution_recipe_hash": context.get("execution_recipe_hash"),
                "derivation": "persisted_component_records_and_artifacts_no_relabeling",
            },
        )


class ComponentEvidenceSelectionModel:
    """Stable evidence-id selection independent of row order and filters."""

    def __init__(self, rows: Sequence[Mapping[str, Any]] = ()) -> None:
        self._rows = tuple(dict(item) for item in rows)
        self._filter = "all"
        self._sort_key = "evidence_id"
        self._reverse = False
        self._selected_id = ""
        self._validate()

    @property
    def selected_evidence_id(self) -> str:
        return self._selected_id

    def set_rows(self, rows: Sequence[Mapping[str, Any]]) -> None:
        previous = self._selected_id
        self._rows = tuple(dict(item) for item in rows)
        self._validate()
        ids = {str(item["evidence_id"]) for item in self._rows}
        self._selected_id = previous if previous in ids else ""

    def set_filter(self, state: str) -> None:
        normalized = str(state or "all").strip().lower()
        if normalized not in {"all", "accepted", "rejected"}:
            raise ValueError(f"Unsupported component evidence filter: {state!r}")
        self._filter = normalized

    def sort(self, key: str, *, reverse: bool = False) -> None:
        normalized = str(key or "").strip()
        if normalized not in {
            "evidence_id", "component_id", "accepted", "area_px2",
            "orientation_deg", "eccentricity", "solidity", "mean_intensity",
            "touches_border",
        }:
            raise ValueError(f"Unsupported component evidence sort key: {key!r}")
        self._sort_key = normalized
        self._reverse = bool(reverse)

    def visible_rows(self) -> tuple[dict[str, Any], ...]:
        rows = [
            item for item in self._rows
            if self._filter == "all"
            or bool(item.get("accepted")) == (self._filter == "accepted")
        ]
        return tuple(
            sorted(
                rows,
                key=lambda item: _sort_value(item.get(self._sort_key)),
                reverse=self._reverse,
            )
        )

    def select(self, evidence_id: str) -> bool:
        normalized = str(evidence_id or "").strip()
        if normalized not in {
            str(item.get("evidence_id") or "") for item in self._rows
        }:
            return False
        self._selected_id = normalized
        return True

    def select_overlay_point(
        self, point: tuple[float, float], overlay: Mapping[str, Any]
    ) -> str:
        x, y = float(point[0]), float(point[1])
        for region in reversed(tuple(overlay.get("regions", ()) or ())):
            if not isinstance(region, Mapping):
                continue
            left, top = float(region.get("x", 0.0)), float(region.get("y", 0.0))
            width, height = float(region.get("width", 0.0)), float(region.get("height", 0.0))
            if left <= x < left + width and top <= y < top + height:
                evidence_id = str(region.get("evidence_id") or "")
                if self.select(evidence_id):
                    return evidence_id
        return ""

    def _validate(self) -> None:
        ids = [str(item.get("evidence_id") or "") for item in self._rows]
        if any(not item for item in ids) or len(ids) != len(set(ids)):
            raise ValueError("component evidence rows require unique evidence_id values")


def component_evidence_overlay(
    report: InspectionReport,
    *,
    selected_evidence_id: str = "",
    opacity: float = 0.85,
) -> dict[str, Any]:
    if report.plugin_id != COMPONENT_EVIDENCE_PLUGIN_ID:
        raise ValueError("component overlay requires a T4 inspection report")
    summary = dict(report.summary or {})
    if not bool(summary.get("overlay_enabled")):
        return {}
    context = dict(report.provenance.get("component_evidence_context", {}) or {})
    matrix = _matrix3(context.get("current_to_canonical_matrix"))
    geometry = _size2(context.get("canonical_size"))
    if matrix is None or geometry is None:
        return {}
    selected = str(selected_evidence_id or "")
    regions = []
    for raw in summary.get("overlay_records", ()) or ():
        if not isinstance(raw, Mapping):
            continue
        record = dict(raw)
        evidence_id = str(record.get("evidence_id") or "")
        bbox = dict(record.get("bbox", {}) or {})
        corners = (
            (float(bbox.get("x", 0.0)), float(bbox.get("y", 0.0))),
            (float(bbox.get("x", 0.0)) + float(bbox.get("width", 0.0)), float(bbox.get("y", 0.0))),
            (float(bbox.get("x", 0.0)) + float(bbox.get("width", 0.0)), float(bbox.get("y", 0.0)) + float(bbox.get("height", 0.0))),
            (float(bbox.get("x", 0.0)), float(bbox.get("y", 0.0)) + float(bbox.get("height", 0.0))),
        )
        mapped = tuple(_map_point(matrix, point) for point in corners)
        if any(point is None for point in mapped):
            continue
        xs = [point[0] for point in mapped if point is not None]
        ys = [point[1] for point in mapped if point is not None]
        centroid = dict(record.get("centroid", {}) or {})
        mapped_centroid = _map_point(
            matrix,
            (float(centroid.get("x", 0.0)), float(centroid.get("y", 0.0))),
        )
        axis = _mapped_axis(record, matrix)
        regions.append(
            {
                "evidence_id": evidence_id,
                "label": int(record.get("label", 0) or 0),
                "accepted": bool(record.get("accepted")),
                "selected": evidence_id == selected,
                "x": min(xs),
                "y": min(ys),
                "width": max(xs) - min(xs),
                "height": max(ys) - min(ys),
                "centroid": list(mapped_centroid) if mapped_centroid is not None else None,
                "axis": axis,
                "color": _evidence_color(evidence_id, bool(record.get("accepted"))),
                "reject_reasons": [
                    dict(item) for item in record.get("reject_reasons", ())
                    if isinstance(item, Mapping)
                ],
            }
        )
    return {
        "schema_version": "screph.component_evidence_overlay.v1",
        "scope": "presentation",
        "geometry": list(geometry),
        "opacity": max(0.0, min(1.0, float(opacity))),
        "selected_evidence_id": selected,
        "regions": regions,
        "read_only": True,
    }


def _presentation_failure(supplied, request):
    if not isinstance(supplied, Mapping):
        return _failure(request, "unavailable", "component_evidence_unavailable")
    status = str(supplied.get("_presentation_status") or "")
    if status and status != "ready":
        return _failure(request, status, f"component_evidence_{status}")
    if not _revisions_match(supplied, request):
        return _failure(request, "stale", "component_evidence_revision_stale")
    return None


def _revisions_match(supplied, request):
    for key, expected in (
        ("_source_revision", request.source_revision),
        ("_context_revision", request.context_revision),
    ):
        value = supplied.get(key)
        if value is None:
            continue
        try:
            if int(value) != int(expected):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    return True


def _evidence_payload(value):
    if not isinstance(value, Mapping):
        return {}
    nested = value.get("component_evidence")
    if isinstance(nested, Mapping):
        return dict(nested)
    industrial = value.get("industrial")
    if isinstance(industrial, Mapping) and industrial.get("component_evidence") is not None:
        return {
            "schema_version": industrial.get("component_evidence_schema_version"),
            "records": industrial.get("component_evidence", ()),
            "links": industrial.get("component_evidence_links", ()),
            "context": industrial.get("component_evidence_context", {}),
            "material_status": value.get("material_status", {}),
            "component_mask_size": value.get("component_mask_size"),
            "canonical_size": value.get("canonical_size"),
        }
    return {}


def _context_issues(context, payload, request):
    issues = []
    required = (
        "canonical_source_ref", "source_revision", "context_revision",
        "mask_space", "mask_size", "canonical_size",
        "current_to_canonical_matrix", "execution_recipe_root",
        "execution_recipe_hash",
    )
    missing = [key for key in required if context.get(key) in (None, "", [])]
    if missing:
        issues.append({"code": "component_evidence_context_incomplete", "severity": "error", "details": {"missing": missing}})
    mask_size = _size2(context.get("mask_size"))
    material_mask_size = _size2(payload.get("component_mask_size"))
    canonical_size = _size2(context.get("canonical_size"))
    material_canonical_size = _size2(payload.get("canonical_size"))
    if mask_size is None or material_mask_size != mask_size:
        issues.append({"code": "component_evidence_mask_geometry_mismatch", "severity": "error"})
    if canonical_size is None or material_canonical_size != canonical_size:
        issues.append({"code": "component_evidence_source_geometry_mismatch", "severity": "error"})
    matrix = _matrix3(context.get("current_to_canonical_matrix"))
    if matrix is None or abs(_determinant3(matrix)) <= 1e-12:
        issues.append({"code": "component_evidence_mapping_invalid", "severity": "error"})
    try:
        source_revision = int(context.get("source_revision"))
        context_revision = int(context.get("context_revision"))
    except (TypeError, ValueError):
        source_revision = context_revision = -1
    if (
        source_revision != int(request.source_revision)
        or context_revision != int(request.context_revision)
    ):
        issues.append(
            {
                "code": "component_evidence_context_revision_stale",
                "severity": "error",
            }
        )
    return issues


def _record_issues(records, links, *, mask_size):
    issues = []
    ids = [str(item.get("evidence_id") or "") for item in records]
    if any(not item for item in ids) or len(ids) != len(set(ids)):
        issues.append({"code": "component_evidence_identity_invalid", "severity": "error"})
    if any(item.get("schema_version") != 1 for item in records):
        issues.append({"code": "component_evidence_record_schema_unsupported", "severity": "error"})
    labels = [item.get("label") for item in records]
    if (
        any(isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in labels)
        or len(labels) != len(set(labels))
    ):
        issues.append({"code": "component_evidence_label_invalid", "severity": "error"})
    if any(not _record_geometry_valid(item, mask_size) for item in records):
        issues.append({"code": "component_evidence_record_geometry_invalid", "severity": "error"})
    if any(not _record_descriptors_valid(item) for item in records):
        issues.append({"code": "component_evidence_descriptor_invalid", "severity": "error"})

    accepted_ids = {
        str(item.get("evidence_id") or "")
        for item in records
        if item.get("accepted") is True
    }
    record_ids = set(ids)
    linked = [str(item.get("evidence_id") or "") for item in links]
    component_ids = [str(item.get("component_id") or "") for item in links]
    if (
        any(item not in record_ids or item not in accepted_ids for item in linked)
        or set(linked) != accepted_ids
        or len(linked) != len(set(linked))
        or any(not item for item in component_ids)
        or len(component_ids) != len(set(component_ids))
    ):
        issues.append({"code": "component_evidence_link_invalid", "severity": "error"})
    return issues


def _record_geometry_valid(record, mask_size):
    if mask_size is None or record.get("space") != "current_px":
        return False
    bbox = record.get("bbox")
    centroid = record.get("centroid")
    if not isinstance(bbox, Mapping) or not isinstance(centroid, Mapping):
        return False
    try:
        x = float(bbox.get("x")); y = float(bbox.get("y"))
        width = float(bbox.get("width")); height = float(bbox.get("height"))
        cx = float(centroid.get("x")); cy = float(centroid.get("y"))
    except (TypeError, ValueError):
        return False
    values = (x, y, width, height, cx, cy)
    if not all(math.isfinite(item) for item in values):
        return False
    mask_width, mask_height = mask_size
    if (
        x < 0.0 or y < 0.0 or width <= 0.0 or height <= 0.0
        or x + width > mask_width or y + height > mask_height
    ):
        return False
    return x <= cx < x + width and y <= cy < y + height


def _record_descriptors_valid(record):
    if not isinstance(record.get("accepted"), bool):
        return False
    area = record.get("area_px2")
    if isinstance(area, bool) or not isinstance(area, int):
        return False
    if area <= 0:
        return False
    reasons = record.get("reject_reasons")
    if not isinstance(reasons, Sequence) or isinstance(reasons, (str, bytes)):
        return False
    if bool(reasons) == bool(record.get("accepted")):
        return False
    allowed_reasons = {"area_below_min", "area_above_max"}
    if any(
        not isinstance(item, Mapping)
        or str(item.get("code") or "") not in allowed_reasons
        for item in reasons
    ):
        return False
    issues = record.get("descriptor_issues")
    if not isinstance(issues, Sequence) or isinstance(issues, (str, bytes)):
        return False
    if any(not isinstance(item, Mapping) for item in issues):
        return False
    numeric = (
        "perimeter_px", "equivalent_diameter_px", "orientation_deg",
        "major_axis_px", "minor_axis_px", "eccentricity", "solidity",
        "extent", "mean_intensity", "std_intensity",
    )
    for key in numeric:
        value = record.get(key)
        if value is None:
            continue
        try:
            normalized = float(value)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(normalized):
            return False
        if key in {"eccentricity", "solidity", "extent"} and not 0.0 <= normalized <= 1.0:
            return False
        if key == "orientation_deg" and not 0.0 <= normalized < 180.0:
            return False
        if key in {"perimeter_px", "equivalent_diameter_px", "major_axis_px", "minor_axis_px", "std_intensity"} and normalized < 0.0:
            return False
    return isinstance(record.get("touches_border"), bool)


def _table_row(record, *, component_id, intensity_available):
    bbox = dict(record.get("bbox", {}) or {})
    centroid = dict(record.get("centroid", {}) or {})
    reasons = [str(item.get("code") or "") for item in record.get("reject_reasons", ()) if isinstance(item, Mapping)]
    return {
        "accepted": bool(record.get("accepted")),
        "evidence_id": str(record.get("evidence_id") or ""),
        "component_id": str(component_id or ""),
        "area_px2": record.get("area_px2"),
        "bbox": {key: bbox.get(key) for key in ("x", "y", "width", "height")},
        "centroid": {key: centroid.get(key) for key in ("x", "y")},
        "orientation_deg": record.get("orientation_deg"),
        "eccentricity": record.get("eccentricity"),
        "solidity": record.get("solidity"),
        "mean_intensity": record.get("mean_intensity") if intensity_available else None,
        "touches_border": bool(record.get("touches_border")),
        "reject_reason": ", ".join(item for item in reasons if item),
    }


def _failure(request, status, code, *, details=None):
    return InspectionReport(
        plugin_id=COMPONENT_EVIDENCE_PLUGIN_ID,
        presentation_id=request.presentation_id,
        summary={"status": status, "component_rows": [], "overlay_enabled": False, "read_only": True},
        diagnostics=({"code": code, "severity": "error", "details": dict(details or {})},),
    )


def _matrix3(value):
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 3:
        return None
    rows = []
    try:
        for row in value:
            if not isinstance(row, Sequence) or isinstance(row, (str, bytes)) or len(row) != 3:
                return None
            normalized = tuple(float(item) for item in row)
            if not all(math.isfinite(item) for item in normalized):
                return None
            rows.append(normalized)
    except (TypeError, ValueError):
        return None
    return tuple(rows)


def _size2(value):
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 2:
        return None
    try:
        width, height = int(value[0]), int(value[1])
    except (TypeError, ValueError):
        return None
    return (width, height) if width > 0 and height > 0 else None


def _determinant3(matrix):
    a, b, c = matrix[0]; d, e, f = matrix[1]; g, h, i = matrix[2]
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def _map_point(matrix, point):
    x, y = float(point[0]), float(point[1])
    denominator = matrix[2][0] * x + matrix[2][1] * y + matrix[2][2]
    if not math.isfinite(denominator) or abs(denominator) <= 1e-12:
        return None
    mapped = (
        (matrix[0][0] * x + matrix[0][1] * y + matrix[0][2]) / denominator,
        (matrix[1][0] * x + matrix[1][1] * y + matrix[1][2]) / denominator,
    )
    return mapped if all(math.isfinite(item) for item in mapped) else None


def _mapped_axis(record, matrix):
    orientation = record.get("orientation_deg")
    major_axis = record.get("major_axis_px")
    centroid = dict(record.get("centroid", {}) or {})
    if orientation is None or major_axis is None:
        return None
    angle = math.radians(float(orientation)); radius = float(major_axis) / 2.0
    center = (float(centroid.get("x", 0.0)), float(centroid.get("y", 0.0)))
    delta = (math.cos(angle) * radius, math.sin(angle) * radius)
    start = _map_point(matrix, (center[0] - delta[0], center[1] - delta[1]))
    end = _map_point(matrix, (center[0] + delta[0], center[1] + delta[1]))
    return [list(start), list(end)] if start is not None and end is not None else None


def _evidence_color(evidence_id, accepted):
    digest = hashlib.sha256(str(evidence_id).encode("utf-8")).digest()
    if accepted:
        return f"#{40 + digest[0] % 80:02x}{150 + digest[1] % 80:02x}{70 + digest[2] % 80:02x}"
    return f"#{170 + digest[0] % 70:02x}{45 + digest[1] % 70:02x}{45 + digest[2] % 70:02x}"


def _sort_value(value):
    if value is None:
        return (1, "")
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (0, float(value))
    return (0, str(value))


__all__ = [
    "COMPONENT_EVIDENCE_PLUGIN_ID",
    "COMPONENT_EVIDENCE_SCHEMA_VERSION",
    "ComponentEvidenceInspector",
    "ComponentEvidenceSelectionModel",
    "component_evidence_descriptor",
    "component_evidence_overlay",
]
