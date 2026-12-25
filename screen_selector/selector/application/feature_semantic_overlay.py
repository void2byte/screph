"""Runtime semantic metadata for feature tree and canvas overlays."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from screen_selector.selector.application.mode_feature_profiles import (
    selector_mode_for_owner,
)
from screen_selector.selector.domain.features import (
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.models import Edge, ScreenElement
from screen_selector.selector.domain.selection_subject import (
    SelectionSubjectKind,
)


FEATURE_KIND_BADGES = {
    FeatureKind.PIXEL.value: "PIX",
    FeatureKind.REGION.value: "REG",
    FeatureKind.PATTERN.value: "PAT",
    FeatureKind.REGION_GRID.value: "GRID",
    FeatureKind.STATIC_DIFF.value: "DIFF",
}

APP_MODE_BADGES = {
    "general": "GEN",
    "gui_automation": "GUI",
    "industrial": "IND",
    "uav": "UAV",
    "ground_robotics": "GR",
}


@dataclass(frozen=True)
class FeatureSemanticOverlay:
    feature_kind: str
    kind_badge: str
    display_id: str = ""
    owner_element_id: str = ""
    owner_label: str = ""
    relation_count: int = 0
    active_selector_mode: str = ""
    authoring_selector_mode: str = ""
    mode_scope: str = "unscoped"
    mode_badge: str = ""

    def as_metadata(self) -> dict[str, object]:
        return {
            "feature_kind_badge": self.kind_badge,
            "feature_owner_element_id": self.owner_element_id,
            "feature_owner_label": self.owner_label,
            "feature_relation_count": self.relation_count,
            "feature_active_selector_mode": self.active_selector_mode,
            "feature_authoring_selector_mode": self.authoring_selector_mode,
            "feature_mode_scope": self.mode_scope,
            "feature_mode_badge": self.mode_badge,
        }

    def as_render_payload(self) -> dict[str, object]:
        return {
            **self.as_metadata(),
            "feature_kind": self.feature_kind,
            "display_id": self.display_id,
        }


def active_selector_mode_for_canvas(canvas_controller: object) -> str:
    return selector_mode_for_owner(
        canvas_controller,
        context="FeatureSemanticOverlay",
    ).value


def feature_semantic_overlays_for_features(
    features_map: Mapping[str, ImagePrimitiveFeature],
    *,
    elements_map: Mapping[str, Any] | None = None,
    edges_map: Mapping[str, Any] | None = None,
    active_selector_mode: str = "",
    relation_counts: Mapping[str, int] | None = None,
) -> dict[str, FeatureSemanticOverlay]:
    if not features_map:
        return {}
    elements = elements_map if isinstance(elements_map, Mapping) else {}
    edges = edges_map if isinstance(edges_map, Mapping) else {}
    counts = (
        relation_counts
        if isinstance(relation_counts, Mapping)
        else _feature_relation_counts(edges)
    )
    return {
        str(feature_id): feature_semantic_overlay_for_feature(
            feature,
            elements_map=elements,
            edges_map=edges,
            active_selector_mode=active_selector_mode,
            relation_count=counts.get(str(feature_id), 0),
        )
        for feature_id, feature in features_map.items()
    }


def feature_semantic_overlay_for_feature(
    feature: ImagePrimitiveFeature,
    *,
    elements_map: Mapping[str, Any],
    edges_map: Mapping[str, Any],
    active_selector_mode: str,
    relation_count: int | None = None,
) -> FeatureSemanticOverlay:
    feature_id = str(feature.id or "")
    feature_kind = (
        feature.kind.value
        if isinstance(feature.kind, FeatureKind)
        else str(feature.kind or "").strip()
    )
    owner_id = str(feature.owner_element_id or "").strip()
    active_mode = str(active_selector_mode or "").strip()
    authoring_mode = str(feature.authoring_selector_mode or "").strip()
    mode_scope = _mode_scope(authoring_mode, active_mode)
    return FeatureSemanticOverlay(
        feature_kind=feature_kind,
        kind_badge=FEATURE_KIND_BADGES.get(
            feature_kind,
            feature_kind[:4].upper(),
        ),
        display_id=str(feature.display_id or ""),
        owner_element_id=owner_id,
        owner_label=_owner_label(elements_map.get(owner_id), owner_id),
        relation_count=(
            _feature_relation_count(feature_id, edges_map)
            if relation_count is None
            else max(0, int(relation_count))
        ),
        active_selector_mode=active_mode,
        authoring_selector_mode=authoring_mode,
        mode_scope=mode_scope,
        mode_badge=_mode_badge(authoring_mode, mode_scope),
    )


def _mode_scope(authoring_mode: str, active_mode: str) -> str:
    if not authoring_mode:
        return "unscoped"
    if authoring_mode == active_mode:
        return "active"
    return "foreign"


def _mode_badge(authoring_mode: str, mode_scope: str) -> str:
    if mode_scope == "unscoped":
        return "?"
    badge = APP_MODE_BADGES.get(authoring_mode, authoring_mode[:3].upper())
    return f"{badge}!" if mode_scope == "foreign" else badge


def _owner_label(owner: Any, owner_id: str) -> str:
    if not owner_id:
        return ""
    if isinstance(owner, ScreenElement):
        return str(owner.display_id or owner.name or owner.id)
    if isinstance(owner, Mapping):
        return str(
            owner.get("display_id")
            or owner.get("name")
            or owner.get("label")
            or owner.get("id")
            or owner_id
        )
    return owner_id


def _feature_relation_count(
    feature_id: str,
    edges_map: Mapping[str, Any],
) -> int:
    count = 0
    for edge in edges_map.values():
        if not isinstance(edge, Edge):
            continue
        if any(
            endpoint.kind == SelectionSubjectKind.FEATURE
            and endpoint.id == feature_id
            for endpoint in (edge.source, edge.target)
        ):
            count += 1
    return count


def _feature_relation_counts(
    edges_map: Mapping[str, Any],
) -> dict[str, int]:
    counts: dict[str, int] = {}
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
            counts[feature_id] = counts.get(feature_id, 0) + 1
    return counts
