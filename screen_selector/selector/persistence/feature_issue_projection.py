"""Project-payload projection for primitive feature validation issues."""

from __future__ import annotations

import logging
from typing import Any

from screen_selector.selector.application.feature_issue_service import (
    FeatureIssue,
    FeatureIssueSeverity,
    validate_feature,
)
from screen_selector.selector.persistence.serializers import (
    edge_from_dict,
    image_primitive_feature_from_dict,
)

logger = logging.getLogger(__name__)


def feature_issue_projection_from_payload(
    payload: dict[str, Any],
    *,
    feature_ids: set[str] | None = None,
) -> dict[str, Any]:
    selected_feature_ids = {
        str(item or "").strip() for item in (feature_ids or set()) if str(item or "")
    }
    elements = _dicts_by_id(payload.get("gui_elements"))
    raw_features = list(_iter_dicts(payload.get("image_features")))
    raw_edges = list(_iter_dicts(payload.get("edges")))
    features = {}
    projection_issues: list[FeatureIssue] = []

    features_to_validate: list[str] = []
    invalid_selected_count = 0
    for raw_feature in raw_features:
        feature_id = str(raw_feature.get("id") or "").strip()
        try:
            feature = image_primitive_feature_from_dict(raw_feature)
        except Exception as exc:
            logger.error("Feature issue projection: invalid feature payload: %s", exc)
            if selected_feature_ids and feature_id not in selected_feature_ids:
                continue
            invalid_selected_count += 1
            projection_issues.append(
                FeatureIssue(
                    severity=FeatureIssueSeverity.ERROR,
                    code="feature_payload_invalid",
                    details=str(exc),
                    feature_id=feature_id,
                )
            )
            continue
        features[feature.id] = feature
        if not selected_feature_ids or feature.id in selected_feature_ids:
            features_to_validate.append(feature.id)

    edges = {}
    for raw_edge in raw_edges:
        try:
            edge = edge_from_dict(raw_edge)
        except Exception as exc:
            logger.error("Feature issue projection: invalid edge payload: %s", exc)
            continue
        edges[edge.id] = edge

    for feature_id in sorted(features_to_validate):
        projection_issues.extend(
            validate_feature(
                features[feature_id],
                elements_map=elements,
                features_map=features,
                edges_map=edges,
                source_images=list(_iter_dicts(payload.get("source_images"))),
            )
        )

    issue_payloads = [issue.as_dict() for issue in projection_issues]
    summary = _feature_issue_summary(
        issue_payloads,
        feature_count=len(features_to_validate) + invalid_selected_count,
    )
    return {
        "status": summary["status"],
        "issue_count": summary["issue_count"],
        "error_count": summary["error_count"],
        "warning_count": summary["warning_count"],
        "feature_issues": issue_payloads,
        "feature_issue_summary": summary,
    }


def _feature_issue_summary(
    issues: list[dict[str, str]],
    *,
    feature_count: int,
) -> dict[str, Any]:
    error_count = sum(1 for issue in issues if issue.get("severity") == "error")
    warning_count = sum(1 for issue in issues if issue.get("severity") == "warning")
    feature_ids = {
        str(issue.get("feature_id") or "").strip()
        for issue in issues
        if str(issue.get("feature_id") or "").strip()
    }
    return {
        "status": "error" if error_count else ("warning" if warning_count else "ok"),
        "feature_count": int(feature_count),
        "issue_count": len(issues),
        "error_count": error_count,
        "warning_count": warning_count,
        "affected_feature_count": len(feature_ids),
    }


def _iter_dicts(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _dicts_by_id(value: Any) -> dict[str, dict[str, Any]]:
    result = {}
    for item in _iter_dicts(value):
        item_id = str(item.get("id") or "").strip()
        if item_id:
            result[item_id] = item
    return result
