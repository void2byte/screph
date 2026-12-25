"""Live validation issues for selector primitive features."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from collections.abc import Mapping
from typing import Any

from screen_selector.selector.application.selector_mode import parse_selector_mode
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.models import Edge, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind


class FeatureIssueSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class FeatureIssue:
    severity: FeatureIssueSeverity
    code: str
    details: str = ""
    feature_id: str = ""
    related_subject_kind: str = ""
    related_subject_id: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "severity": self.severity.value,
            "code": self.code,
            "details": self.details,
            "feature_id": self.feature_id,
            "related_subject_kind": self.related_subject_kind,
            "related_subject_id": self.related_subject_id,
        }


def validate_feature(
    feature: ImagePrimitiveFeature | None,
    *,
    elements_map: Mapping[str, Any] | None = None,
    features_map: Mapping[str, Any] | None = None,
    edges_map: Mapping[str, Any] | None = None,
    source_images: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...] | None = None,
    current_source_hash: str = "",
    related_edges: tuple[Edge, ...] | None = None,
) -> list[FeatureIssue]:
    if not isinstance(feature, ImagePrimitiveFeature):
        return [
            FeatureIssue(
                severity=FeatureIssueSeverity.ERROR,
                code="feature_missing",
                details="Selected feature object is not available.",
            )
        ]

    # These maps are a GUI-thread borrowed read view for the duration of one
    # validation pass. Copying every complete document map for every feature
    # made the batch projection quadratic without providing isolation.
    elements = elements_map if isinstance(elements_map, Mapping) else {}
    features = features_map if isinstance(features_map, Mapping) else {}
    edges = edges_map if isinstance(edges_map, Mapping) else {}
    feature_id = str(feature.id or "").strip()
    issues: list[FeatureIssue] = []

    def add(
        severity: FeatureIssueSeverity,
        code: str,
        details: str = "",
        *,
        related_kind: str = "",
        related_id: str = "",
    ) -> None:
        issues.append(
            FeatureIssue(
                severity=severity,
                code=code,
                details=details,
                feature_id=feature_id,
                related_subject_kind=related_kind,
                related_subject_id=related_id,
            )
        )

    if not feature_id:
        add(FeatureIssueSeverity.ERROR, "feature_id_missing")
    elif feature_id not in features:
        add(
            FeatureIssueSeverity.WARNING,
            "feature_not_registered",
            "Feature is selected but is not present in features_map.",
        )

    display_id = str(getattr(feature, "display_id", "") or "").strip()
    if not display_id:
        add(FeatureIssueSeverity.WARNING, "feature_display_id_missing")
    elif not display_id.isdigit() or int(display_id) <= 0:
        add(
            FeatureIssueSeverity.ERROR,
            "feature_display_id_invalid",
            f"display_id={display_id}",
        )

    owner_id = str(getattr(feature, "owner_element_id", "") or "").strip()
    if owner_id and not _element_exists(elements, owner_id):
        add(
            FeatureIssueSeverity.ERROR,
            "feature_owner_missing",
            f"owner_element_id={owner_id}",
            related_kind=SelectionSubjectKind.ELEMENT.value,
            related_id=owner_id,
        )

    authoring_selector_mode = str(
        getattr(feature, "authoring_selector_mode", "") or ""
    ).strip()
    if authoring_selector_mode:
        try:
            parse_selector_mode(authoring_selector_mode)
        except ValueError:
            add(
                FeatureIssueSeverity.ERROR,
                "feature_authoring_selector_mode_invalid",
                f"authoring_selector_mode={authoring_selector_mode}",
            )

    kind = _feature_kind(feature)
    if kind is None:
        add(
            FeatureIssueSeverity.ERROR,
            "feature_kind_invalid",
            f"kind={getattr(feature, 'kind', '')}",
        )
    else:
        _validate_kind_payload(feature, kind, features, add)

    _validate_source_snapshot(feature, source_images or [], add)
    _validate_asset_state(feature, add, current_source_hash=current_source_hash)
    _validate_feature_relations(
        feature_id,
        elements,
        features,
        edges,
        add,
        related_edges=related_edges,
    )
    return sorted(issues, key=lambda item: (item.severity.value, item.code))


def _feature_kind(feature: ImagePrimitiveFeature) -> FeatureKind | None:
    if isinstance(feature.kind, FeatureKind):
        return feature.kind
    try:
        return FeatureKind(str(feature.kind or "").strip())
    except ValueError:
        return None


def _validate_kind_payload(
    feature: ImagePrimitiveFeature,
    kind: FeatureKind,
    features: Mapping[str, Any],
    add,
) -> None:
    if kind == FeatureKind.PIXEL:
        if feature.point is None:
            add(FeatureIssueSeverity.ERROR, "feature_pixel_point_missing")
        return

    if kind in {FeatureKind.REGION, FeatureKind.PATTERN, FeatureKind.REGION_GRID}:
        geometry = feature.geometry
        if geometry is None:
            add(
                FeatureIssueSeverity.ERROR,
                f"feature_{kind.value}_geometry_missing",
            )
            return
        _validate_geometry(geometry, add)

    if kind == FeatureKind.PATTERN and not _has_asset_ref(feature, "crop"):
        add(
            FeatureIssueSeverity.WARNING,
            "feature_pattern_crop_missing",
            "Pattern feature has no crop asset reference.",
        )

    if kind == FeatureKind.REGION_GRID:
        grid = dict(getattr(feature, "grid", {}) or {})
        rows = int(grid.get("rows", 0) or 0)
        cols = int(grid.get("cols", 0) or 0)
        if rows <= 0 or cols <= 0:
            add(
                FeatureIssueSeverity.ERROR,
                "feature_grid_size_invalid",
                f"rows={rows}; cols={cols}",
            )

    if kind == FeatureKind.STATIC_DIFF:
        base_id = str(getattr(feature, "base_feature_id", "") or "").strip()
        compare_id = str(getattr(feature, "compare_feature_id", "") or "").strip()
        if not base_id:
            add(FeatureIssueSeverity.ERROR, "feature_static_diff_base_missing")
        elif base_id not in features:
            add(
                FeatureIssueSeverity.ERROR,
                "feature_static_diff_base_dangling",
                f"base_feature_id={base_id}",
                related_kind=SelectionSubjectKind.FEATURE.value,
                related_id=base_id,
            )
        if not compare_id:
            add(FeatureIssueSeverity.ERROR, "feature_static_diff_compare_missing")
        elif compare_id not in features:
            add(
                FeatureIssueSeverity.ERROR,
                "feature_static_diff_compare_dangling",
                f"compare_feature_id={compare_id}",
                related_kind=SelectionSubjectKind.FEATURE.value,
                related_id=compare_id,
            )
        if base_id and compare_id and base_id == compare_id:
            add(
                FeatureIssueSeverity.ERROR,
                "feature_static_diff_same_endpoint",
                f"base_feature_id={base_id}",
            )


def _validate_geometry(geometry: FeatureGeometry, add) -> None:
    geometry_type = str(getattr(geometry, "type", "") or "").strip().lower()
    bbox = dict(getattr(geometry, "bbox", {}) or {})
    w = int(bbox.get("w", bbox.get("width", 0)) or 0)
    h = int(bbox.get("h", bbox.get("height", 0)) or 0)
    points = list(getattr(geometry, "points", []) or [])

    if geometry_type in {"rect", "ellipse", ""} and (w <= 0 or h <= 0):
        add(
            FeatureIssueSeverity.ERROR,
            "feature_geometry_bbox_invalid",
            f"type={geometry_type or 'rect'}; w={w}; h={h}",
        )
    if geometry_type == "polygon" and len(points) < 3:
        add(
            FeatureIssueSeverity.ERROR,
            "feature_geometry_polygon_points_missing",
            f"points={len(points)}",
        )
    if geometry_type == "path" and len(points) < 2:
        add(
            FeatureIssueSeverity.ERROR,
            "feature_geometry_path_points_missing",
            f"points={len(points)}",
        )


def _validate_asset_state(
    feature: ImagePrimitiveFeature,
    add,
    *,
    current_source_hash: str = "",
) -> None:
    asset_meta = dict(getattr(feature, "asset_meta", {}) or {})
    feature_bbox = _feature_bbox(feature)
    expected_hash = str(current_source_hash or "").strip()
    for role, raw_meta in sorted(asset_meta.items()):
        meta = dict(raw_meta or {})
        if meta.get("stale") is True:
            reason = str(meta.get("stale_reason") or "").strip()
            add(
                FeatureIssueSeverity.WARNING,
                "feature_asset_stale",
                f"role={role}; stale_reason={reason}",
            )
        ref = str(meta.get("ref") or "").strip()
        if not ref and meta:
            add(
                FeatureIssueSeverity.ERROR,
                "feature_asset_ref_missing",
                f"role={role}",
            )
        if feature_bbox:
            asset_bbox = _normalized_bbox(meta.get("bbox_at_capture"))
            if asset_bbox is None:
                add(
                    FeatureIssueSeverity.WARNING,
                    "feature_asset_source_bbox_missing",
                    f"role={role}",
                )
            elif asset_bbox != feature_bbox:
                add(
                    FeatureIssueSeverity.WARNING,
                    "feature_asset_geometry_mismatch",
                    f"role={role}; feature_bbox={feature_bbox}; asset_bbox={asset_bbox}",
                )
        if expected_hash:
            asset_hash = str(
                meta.get("created_from_screenshot_sha256")
                or meta.get("created_from_source_image_hash")
                or ""
            ).strip()
            if not asset_hash:
                add(
                    FeatureIssueSeverity.WARNING,
                    "feature_asset_source_hash_missing",
                    f"role={role}",
                )
            elif asset_hash != expected_hash:
                add(
                    FeatureIssueSeverity.WARNING,
                    "feature_asset_source_hash_mismatch",
                    f"role={role}",
                )


def _validate_source_snapshot(
    feature: ImagePrimitiveFeature,
    source_images: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
    add,
) -> None:
    source = dict(getattr(feature, "source", {}) or {})
    source_id = str(
        source.get("source_image_id")
        or source.get("source_screenshot_id")
        or source.get("screenshot_id")
        or ""
    ).strip()
    source_ref = str(
        source.get("source_image_ref")
        or source.get("artifact_ref")
        or source.get("ref")
        or source.get("path")
        or ""
    ).strip()
    source_hash = str(
        source.get("source_image_sha256")
        or source.get("source_image_hash")
        or source.get("sha256")
        or ""
    ).strip()
    if not (source_id or source_ref or source_hash):
        return

    sources = [
        dict(item or {})
        for item in list(source_images or [])
        if isinstance(item, Mapping)
    ]
    details = (
        f"source_image_id={source_id or '-'}; "
        f"source_image_ref={source_ref or '-'}; "
        f"source_image_sha256={source_hash or '-'}"
    )
    if not sources:
        add(
            FeatureIssueSeverity.WARNING,
            "feature_source_snapshot_missing",
            details,
        )
        return

    matching_sources = [
        item
        for item in sources
        if _source_image_matches(item, source_id, source_ref, source_hash)
    ]
    if not matching_sources:
        add(
            FeatureIssueSeverity.ERROR,
            "feature_source_image_missing",
            details,
        )
        return

    if source_hash:
        matching_hashes = {
            _source_image_hash(item)
            for item in matching_sources
            if _source_image_hash(item)
        }
        if matching_hashes and source_hash not in matching_hashes:
            add(
                FeatureIssueSeverity.WARNING,
                "feature_source_image_hash_mismatch",
                f"{details}; source_images_hashes={sorted(matching_hashes)}",
            )


def _source_image_matches(
    source: Mapping[str, Any],
    source_id: str,
    source_ref: str,
    source_hash: str,
) -> bool:
    if source_id and source_id in {
        str(source.get("id") or "").strip(),
        str(source.get("source_image_id") or "").strip(),
        str(source.get("source_screenshot_id") or "").strip(),
    }:
        return True
    if source_ref and source_ref in {
        str(source.get("path") or "").strip(),
        str(source.get("ref") or "").strip(),
        str(source.get("artifact_ref") or "").strip(),
        str(source.get("source_image_ref") or "").strip(),
    }:
        return True
    return bool(source_hash and source_hash == _source_image_hash(source))


def _source_image_hash(source: Mapping[str, Any]) -> str:
    return str(
        source.get("sha256")
        or source.get("source_image_sha256")
        or source.get("source_image_hash")
        or ""
    ).strip()


def _validate_feature_relations(
    feature_id: str,
    elements: Mapping[str, Any],
    features: Mapping[str, Any],
    edges: Mapping[str, Any],
    add,
    *,
    related_edges: tuple[Edge, ...] | None = None,
) -> None:
    if not feature_id:
        return
    candidates = edges.values() if related_edges is None else related_edges
    for edge in candidates:
        if not isinstance(edge, Edge):
            continue
        if not any(
            endpoint.kind == SelectionSubjectKind.FEATURE
            and endpoint.id == feature_id
            for endpoint in (edge.source, edge.target)
        ):
            continue
        for endpoint in (edge.source, edge.target):
            if endpoint.kind == SelectionSubjectKind.ELEMENT:
                if endpoint.id not in elements:
                    add(
                        FeatureIssueSeverity.ERROR,
                        "feature_relation_endpoint_missing",
                        f"edge_id={edge.id}; endpoint=element:{endpoint.id}",
                        related_kind=endpoint.kind.value,
                        related_id=endpoint.id,
                    )
            elif endpoint.kind == SelectionSubjectKind.FEATURE:
                if endpoint.id not in features:
                    add(
                        FeatureIssueSeverity.ERROR,
                        "feature_relation_endpoint_missing",
                        f"edge_id={edge.id}; endpoint=feature:{endpoint.id}",
                        related_kind=endpoint.kind.value,
                        related_id=endpoint.id,
                    )


def _has_asset_ref(feature: ImagePrimitiveFeature, role: str) -> bool:
    if role == "crop" and str(getattr(feature, "asset_ref", "") or "").strip():
        return True
    meta = dict(getattr(feature, "asset_meta", {}) or {}).get(role)
    if isinstance(meta, Mapping):
        return bool(str(meta.get("ref") or "").strip())
    return False


def _feature_bbox(feature: ImagePrimitiveFeature) -> dict[str, int] | None:
    geometry = getattr(feature, "geometry", None)
    if geometry is None:
        return None
    bbox = dict(getattr(geometry, "bbox", {}) or {})
    try:
        return {
            "x": int(bbox.get("x", getattr(geometry, "x", 0)) or 0),
            "y": int(bbox.get("y", getattr(geometry, "y", 0)) or 0),
            "w": int(bbox.get("w", bbox.get("width", getattr(geometry, "w", 0))) or 0),
            "h": int(bbox.get("h", bbox.get("height", getattr(geometry, "h", 0))) or 0),
        }
    except Exception:
        return None


def _normalized_bbox(value: Any) -> dict[str, int] | None:
    if not isinstance(value, Mapping):
        return None
    try:
        return {
            "x": int(value.get("x", 0) or 0),
            "y": int(value.get("y", 0) or 0),
            "w": int(value.get("w", value.get("width", 0)) or 0),
            "h": int(value.get("h", value.get("height", 0)) or 0),
        }
    except Exception:
        return None


def _element_exists(elements: Mapping[str, Any], element_id: str) -> bool:
    element = elements.get(element_id)
    if isinstance(element, ScreenElement):
        return True
    return isinstance(element, Mapping) and str(element.get("id") or "") == element_id
