"""Runtime feature status projection for canvas and object tree UI."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from screen_selector.selector.application.feature_issue_service import (
    FeatureIssue,
    FeatureIssueSeverity,
    validate_feature,
)
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import Edge
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

logger = logging.getLogger(__name__)


FEATURE_STATUS_OK = "ok"
FEATURE_STATUS_WARNING = "warning"
FEATURE_STATUS_ERROR = "error"
FeatureSourceImages = (
    list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...] | None
)


@dataclass(frozen=True)
class FeatureStatus:
    status: str
    issue_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    top_issue_code: str = ""
    issues: tuple[FeatureIssue, ...] = ()

    @property
    def status_filter_key(self) -> str:
        return f"feature:{self.status}"

    def as_metadata(self) -> dict[str, object]:
        return {
            "feature_issue_status": self.status,
            "feature_issue_count": self.issue_count,
            "feature_error_count": self.error_count,
            "feature_warning_count": self.warning_count,
            "feature_top_issue_code": self.top_issue_code,
            "feature_status_filter_key": self.status_filter_key,
        }

    def as_render_payload(self) -> dict[str, object]:
        return self.as_metadata()


def feature_status_from_issues(issues: list[FeatureIssue]) -> FeatureStatus:
    normalized = tuple(issues or ())
    error_count = sum(
        1
        for issue in normalized
        if issue.severity == FeatureIssueSeverity.ERROR
    )
    warning_count = sum(
        1
        for issue in normalized
        if issue.severity == FeatureIssueSeverity.WARNING
    )
    if error_count:
        status = FEATURE_STATUS_ERROR
    elif warning_count:
        status = FEATURE_STATUS_WARNING
    else:
        status = FEATURE_STATUS_OK
    top_issue_code = normalized[0].code if normalized else ""
    return FeatureStatus(
        status=status,
        issue_count=len(normalized),
        error_count=error_count,
        warning_count=warning_count,
        top_issue_code=top_issue_code,
        issues=normalized,
    )


def feature_status_for_feature(
    feature: ImagePrimitiveFeature | None,
    *,
    elements_map: Mapping[str, Any] | None = None,
    features_map: Mapping[str, Any] | None = None,
    edges_map: Mapping[str, Any] | None = None,
    source_images: FeatureSourceImages = None,
    current_source_hash: str = "",
    related_edges: tuple[Edge, ...] | None = None,
) -> FeatureStatus:
    return feature_status_from_issues(
        validate_feature(
            feature,
            elements_map=elements_map,
            features_map=features_map,
            edges_map=edges_map,
            source_images=source_images,
            current_source_hash=current_source_hash,
            related_edges=related_edges,
        )
    )


def feature_statuses_for_features(
    features_map: Mapping[str, ImagePrimitiveFeature],
    *,
    validation_features_map: Mapping[str, ImagePrimitiveFeature] | None = None,
    elements_map: Mapping[str, Any] | None = None,
    edges_map: Mapping[str, Any] | None = None,
    source_images: FeatureSourceImages = None,
    current_source_hash: str = "",
    relation_index: Mapping[str, tuple[Edge, ...]] | None = None,
) -> dict[str, FeatureStatus]:
    features = features_map if isinstance(features_map, Mapping) else {}
    if not features:
        return {}
    validation_features = (
        validation_features_map
        if isinstance(validation_features_map, Mapping)
        else features
    )
    edges = edges_map if isinstance(edges_map, Mapping) else {}
    related_edges = (
        relation_index
        if isinstance(relation_index, Mapping)
        else feature_relation_index(edges)
    )
    return {
        str(feature_id): feature_status_for_feature(
            feature,
            elements_map=elements_map,
            features_map=validation_features,
            edges_map=edges,
            source_images=source_images,
            current_source_hash=current_source_hash,
            related_edges=related_edges.get(str(feature_id), ()),
        )
        for feature_id, feature in features.items()
    }


def feature_relation_index(
    edges_map: Mapping[str, Any],
) -> dict[str, tuple[Edge, ...]]:
    indexed: dict[str, list[Edge]] = {}
    for edge in edges_map.values():
        if not isinstance(edge, Edge):
            continue
        feature_ids = {
            str(endpoint.id)
            for endpoint in (edge.source, edge.target)
            if endpoint.kind == SelectionSubjectKind.FEATURE
            and str(endpoint.id or "")
        }
        for feature_id in feature_ids:
            indexed.setdefault(feature_id, []).append(edge)
    return {
        feature_id: tuple(feature_edges)
        for feature_id, feature_edges in indexed.items()
    }


def feature_validation_context_from_canvas(
    canvas_controller: object,
) -> tuple[list[dict[str, Any]], str]:
    data_manager = getattr(canvas_controller, "data_manager", None)
    getter = getattr(data_manager, "get_current_capture_context", None)
    if not callable(getter):
        return [], ""
    try:
        context = getter()
    except Exception:
        logger.exception("Feature status context lookup failed.")
        return [], ""
    if not isinstance(context, Mapping):
        logger.error(
            "Feature status context must be a mapping, got %s.",
            type(context).__name__,
        )
        return [], ""
    raw_sources = context.get("source_images")
    source_images = [
        dict(item)
        for item in list(raw_sources or [])
        if isinstance(item, Mapping)
    ]
    current_source_hash = str(context.get("source_image_hash") or "").strip()
    if not current_source_hash:
        current_source_hash = str(
            context.get("source_image_sha256") or ""
        ).strip()
    return source_images, current_source_hash
