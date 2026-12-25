from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Mapping

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.geometry import GeometryBounds, GeometryKind, GeometryV1
from screen_selector.selector.domain.models import ElementType, ScreenElement

logger = logging.getLogger(__name__)

SELECTION_AREA_ENTITY_KIND = "selection_area"
SOURCE_MODE_GEOMETRY_ONLY = "geometry_only"
SELECTION_AREA_SCHEMA_VERSION = 1
SELECTION_AREA_SEMANTIC_ROLE_KEY = "semantic_role"
SELECTION_AREA_STRUCTURAL_CONTAINER_ROLE = "structural_container"
SELECTION_AREA_CONTAINS_MODE = "full_geometry"
GEOMETRY_STROKE_WIDTH_PROPERTY = "geometry_stroke_width_px"


class SelectionAreaPolicyError(ValueError):
    """Typed fail-closed issue for one persisted structural-area policy."""

    def __init__(self, code: str, message: str) -> None:
        self.code = str(code or "invalid_policy")
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class SelectionAreaMembershipPolicy:
    """Canonical per-area membership policy; durable project state."""

    collect_elements: bool
    collect_features: bool
    route_to_nearest_area: bool
    route_features_to_nearest_child: bool
    allow_nested_areas: bool
    contains_mode: str = SELECTION_AREA_CONTAINS_MODE

    @classmethod
    def from_element(cls, element: object | None) -> "SelectionAreaMembershipPolicy":
        props = _properties(element)
        payload = props.get(SELECTION_AREA_ENTITY_KIND)
        if not isinstance(payload, Mapping):
            raise SelectionAreaPolicyError(
                "policy_missing",
                "Selection Area membership policy is missing.",
            )
        auto_collect = payload.get("auto_collect")
        membership = payload.get("membership")
        if not isinstance(auto_collect, Mapping) or not isinstance(membership, Mapping):
            raise SelectionAreaPolicyError(
                "policy_missing",
                "Selection Area membership policy sections are required.",
            )
        contains_mode = membership.get("contains_mode")
        if contains_mode != SELECTION_AREA_CONTAINS_MODE:
            raise SelectionAreaPolicyError(
                "contains_mode_unsupported",
                "Selection Area contains_mode must be full_geometry.",
            )

        values = {
            "collect_elements": auto_collect.get("elements"),
            "collect_features": auto_collect.get("features"),
            "route_to_nearest_area": membership.get("route_to_nearest_area"),
            "route_features_to_nearest_child": membership.get(
                "route_features_to_nearest_child"
            ),
            "allow_nested_areas": membership.get("allow_nested_areas"),
        }
        invalid = [name for name, value in values.items() if type(value) is not bool]
        if invalid:
            raise SelectionAreaPolicyError(
                "policy_invalid",
                "Selection Area policy requires boolean fields: " + ", ".join(invalid),
            )
        return cls(contains_mode=contains_mode, **values)


@dataclass(frozen=True)
class SelectionAreaMembershipApplyMetrics:
    """Measured cost of one explicit membership preflight/apply."""

    mutation_count: int = 0
    preflight_ms: float = 0.0
    apply_ms: float = 0.0
    estimated_history_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "mutation_count": self.mutation_count,
            "preflight_ms": self.preflight_ms,
            "apply_ms": self.apply_ms,
            "estimated_history_bytes": self.estimated_history_bytes,
        }


@dataclass
class SelectionAreaMembershipReport:
    area_id: str = ""
    reason: str = ""
    attached_element_ids: list[str] = field(default_factory=list)
    attached_feature_ids: list[str] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    metrics: SelectionAreaMembershipApplyMetrics = field(
        default_factory=SelectionAreaMembershipApplyMetrics
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_id": self.area_id,
            "reason": self.reason,
            "attached_element_ids": list(self.attached_element_ids),
            "attached_feature_ids": list(self.attached_feature_ids),
            "skipped": [dict(item) for item in self.skipped],
            "metrics": self.metrics.to_dict(),
        }


@dataclass(frozen=True)
class SelectionAreaMembershipMetrics:
    """Transient query metrics owned by ``SelectionAreaService``."""

    area_count: int = 0
    source_subject_count: int = 0
    broad_phase_candidate_count: int = 0
    exact_predicate_count: int = 0
    exact_predicate_p95_ms: float = 0.0
    preview_ms: float = 0.0
    planned_mutation_count: int = 0
    estimated_history_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_count": self.area_count,
            "source_subject_count": self.source_subject_count,
            "broad_phase_candidate_count": self.broad_phase_candidate_count,
            "exact_predicate_count": self.exact_predicate_count,
            "exact_predicate_p95_ms": self.exact_predicate_p95_ms,
            "preview_ms": self.preview_ms,
            "planned_mutation_count": self.planned_mutation_count,
            "estimated_history_bytes": self.estimated_history_bytes,
        }


@dataclass(frozen=True)
class SelectionAreaMembershipPreview:
    """Read-only membership plan for one structural Selection Area.

    The preview deliberately contains only the canonical changes that the
    existing membership service can apply: hierarchy parent transitions for
    elements and feature owner transitions.  It is transient and must not be
    serialized as project state.
    """

    area_id: str = ""
    reason: str = ""
    element_changes: tuple[tuple[str, str, str], ...] = ()
    feature_changes: tuple[tuple[str, str, str], ...] = ()
    blocking_issues: tuple[tuple[str, str, str], ...] = ()
    exclusions: tuple[tuple[str, str, str], ...] = ()
    invalidations: tuple[str, ...] = ()
    project_signature: str = ""
    relation_revision: str = ""
    policy_signature: str = ""
    geometry_revision: int = 0
    metrics: SelectionAreaMembershipMetrics = field(
        default_factory=SelectionAreaMembershipMetrics
    )

    @property
    def has_changes(self) -> bool:
        return bool(self.element_changes or self.feature_changes)

    @property
    def can_apply(self) -> bool:
        return bool(
            self.area_id
            and self.project_signature
            and self.relation_revision
            and self.policy_signature
            and not self.blocking_issues
        )

    @property
    def additions(self) -> tuple[tuple[str, str, str, str], ...]:
        return tuple(
            (kind, subject_id, previous_id, target_id)
            for kind, changes in (
                ("element", self.element_changes),
                ("feature", self.feature_changes),
            )
            for subject_id, previous_id, target_id in changes
            if not previous_id and target_id
        )

    @property
    def removals(self) -> tuple[tuple[str, str, str, str], ...]:
        return tuple(
            (kind, subject_id, previous_id, target_id)
            for kind, changes in (
                ("element", self.element_changes),
                ("feature", self.feature_changes),
            )
            for subject_id, previous_id, target_id in changes
            if previous_id and not target_id
        )

    @property
    def reparents(self) -> tuple[tuple[str, str, str, str], ...]:
        return tuple(
            (kind, subject_id, previous_id, target_id)
            for kind, changes in (
                ("element", self.element_changes),
                ("feature", self.feature_changes),
            )
            for subject_id, previous_id, target_id in changes
            if previous_id and target_id and previous_id != target_id
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_id": self.area_id,
            "reason": self.reason,
            "element_changes": [
                {
                    "id": subject_id,
                    "from_parent_id": previous_id,
                    "to_parent_id": target_id,
                }
                for subject_id, previous_id, target_id in self.element_changes
            ],
            "feature_changes": [
                {
                    "id": feature_id,
                    "from_owner_id": previous_id,
                    "to_owner_id": target_id,
                }
                for feature_id, previous_id, target_id in self.feature_changes
            ],
            "blocking_issues": [
                {"kind": kind, "id": subject_id, "reason": conflict_reason}
                for kind, subject_id, conflict_reason in self.blocking_issues
            ],
            "exclusions": [
                {"kind": kind, "id": subject_id, "reason": exclusion_reason}
                for kind, subject_id, exclusion_reason in self.exclusions
            ],
            "invalidations": list(self.invalidations),
            "project_signature": self.project_signature,
            "relation_revision": self.relation_revision,
            "policy_signature": self.policy_signature,
            "geometry_revision": self.geometry_revision,
            "metrics": self.metrics.to_dict(),
        }


def is_selection_area(element: object | None) -> bool:
    if element is None:
        return False
    element_type = getattr(element, "element_type", None)
    if element_type == ElementType.SELECTION_AREA:
        return True
    if str(getattr(element_type, "value", element_type) or "").strip() == (
        ElementType.SELECTION_AREA.value
    ):
        return True
    props = _properties(element)
    return str(props.get("entity_kind") or "").strip() == SELECTION_AREA_ENTITY_KIND


def selection_area_semantic_role(element: object | None) -> str:
    """Return the declared durable role, or empty when the contract is invalid."""
    props = _properties(element)
    return str(props.get(SELECTION_AREA_SEMANTIC_ROLE_KEY) or "").strip()


def is_structural_selection_area(element: object | None) -> bool:
    return is_selection_area(element) and selection_area_semantic_role(element) == (
        SELECTION_AREA_STRUCTURAL_CONTAINER_ROLE
    )


def is_geometry_only_selection_area(element: object | None) -> bool:
    return is_selection_area(element) and selection_area_source_mode(element) == (
        SOURCE_MODE_GEOMETRY_ONLY
    )


def selection_area_source_mode(element: object | None) -> str:
    props = _properties(element)
    source_mode = str(props.get("source_mode") or "").strip()
    if source_mode:
        return source_mode
    area_payload = props.get(SELECTION_AREA_ENTITY_KIND)
    if isinstance(area_payload, Mapping):
        source_mode = str(area_payload.get("source_mode") or "").strip()
    return source_mode or SOURCE_MODE_GEOMETRY_ONLY


def selection_area_properties(
    existing: Mapping[str, Any] | None = None,
    *,
    source_mode: str = SOURCE_MODE_GEOMETRY_ONLY,
) -> dict[str, Any]:
    props = dict(existing or {})
    props["entity_kind"] = SELECTION_AREA_ENTITY_KIND
    props["source_mode"] = str(source_mode or SOURCE_MODE_GEOMETRY_ONLY)
    props[SELECTION_AREA_SEMANTIC_ROLE_KEY] = (
        SELECTION_AREA_STRUCTURAL_CONTAINER_ROLE
    )
    area_payload = dict(props.get(SELECTION_AREA_ENTITY_KIND) or {})
    area_payload.setdefault("schema_version", SELECTION_AREA_SCHEMA_VERSION)
    area_payload.setdefault("source_mode", props["source_mode"])
    area_payload[SELECTION_AREA_SEMANTIC_ROLE_KEY] = (
        SELECTION_AREA_STRUCTURAL_CONTAINER_ROLE
    )
    area_payload.setdefault(
        "auto_collect",
        {
            "elements": True,
            "features": True,
            "image_series_via_children": True,
        },
    )
    area_payload.setdefault(
        "membership",
        {
            "contains_mode": SELECTION_AREA_CONTAINS_MODE,
            "route_to_nearest_area": True,
            "route_features_to_nearest_child": False,
            "allow_nested_areas": True,
        },
    )
    area_payload.setdefault(
        "automation",
        {
            "role": "",
            "anchor": "bbox",
            "coordinate_space": "screenshot_raw_px",
        },
    )
    props[SELECTION_AREA_ENTITY_KIND] = area_payload
    return props


def mark_as_selection_area(
    element: ScreenElement,
    *,
    source_mode: str = SOURCE_MODE_GEOMETRY_ONLY,
) -> ScreenElement:
    if selection_area_has_image_payload(element):
        raise ValueError(
            "Cannot convert an image-bearing element to a geometry-only "
            "selection area. Remove its image payload first."
        )
    if is_open_path(element):
        raise ValueError("Open path cannot be a structural Selection Area.")
    element.element_type = ElementType.SELECTION_AREA
    element.properties = selection_area_properties(
        getattr(element, "properties", {}) or {},
        source_mode=source_mode,
    )
    if not getattr(element, "name", ""):
        element.name = "SelectionArea"
    return element


def is_open_path(element: ScreenElement) -> bool:
    """Whether the element is a line: it has no inside to collect objects from.

    Commands ask before they release the frames of an element; a line is
    never closed for the user.
    """
    return element.geometry_v1.kind == GeometryKind.POLYLINE


def selection_area_has_image_payload(element: object | None) -> bool:
    if element is None:
        return False
    if bool(getattr(element, "image_series", None)):
        return True
    return getattr(element, "image", None) is not None


def unmark_selection_area(element: ScreenElement) -> ScreenElement:
    element.element_type = ElementType.GENERIC
    props = _properties(element)
    props.pop("entity_kind", None)
    props.pop("source_mode", None)
    props.pop(SELECTION_AREA_SEMANTIC_ROLE_KEY, None)
    props.pop(SELECTION_AREA_ENTITY_KIND, None)
    element.properties = props
    return element


def selection_area_membership_policy(
    element: object | None,
) -> SelectionAreaMembershipPolicy:
    return SelectionAreaMembershipPolicy.from_element(element)


def is_membership_locked(subject: object | None) -> bool:
    props = _properties(subject)
    return bool(props.get("membership_locked"))


def selection_area_contains_element(
    area: ScreenElement,
    element: ScreenElement,
) -> bool:
    return _geometry_contains_geometry(
        area.geometry_v1,
        element.geometry_v1,
        candidate_properties=_properties(element),
    )


def selection_area_contains_feature(
    area: ScreenElement,
    feature: ImagePrimitiveFeature,
) -> bool:
    feature_geometry = _feature_geometry(feature)
    if feature_geometry is None:
        return False
    return _geometry_contains_geometry(
        area.geometry_v1,
        feature_geometry,
        candidate_properties=_properties(feature),
    )


def validate_selection_area_geometry(area: ScreenElement) -> None:
    """Fail closed for invalid structural-container geometry."""

    _validate_selection_area_geometry_v1(area.geometry_v1)


def _validate_selection_area_geometry_v1(geometry: GeometryV1) -> None:
    if geometry.bounds.width <= 0 or geometry.bounds.height <= 0:
        raise SelectionAreaPolicyError(
            "area_geometry_invalid",
            "Selection Area geometry must have positive extent.",
        )
    if geometry.kind == GeometryKind.POLYLINE:
        raise SelectionAreaPolicyError(
            "area_open_path_unsupported",
            "Open path cannot define a structural Selection Area.",
        )
    if not geometry.source_revision:
        raise SelectionAreaPolicyError(
            "geometry_lineage_missing",
            "Selection Area predicates require an explicit source revision.",
        )


def area_sort_key(area: ScreenElement) -> tuple[int, str]:
    return (max(0, int(area.width)) * max(0, int(area.height)), str(area.id or ""))


def _properties(subject: object | None) -> dict[str, Any]:
    props = getattr(subject, "properties", {}) if subject is not None else {}
    return dict(props or {}) if isinstance(props, Mapping) else {}


def _feature_geometry(feature: ImagePrimitiveFeature) -> GeometryV1 | None:
    geometry = getattr(feature, "geometry", None)
    if geometry is not None:
        return geometry.geometry_v1
    point = getattr(feature, "point", None) or getattr(feature, "target_point", None)
    if point is None:
        return None
    x = float(point.x)
    y = float(point.y)
    properties = _properties(feature)
    return GeometryV1.rect(
        GeometryBounds(x, y, x, y),
        coordinate_space=str(
            properties.get("geometry_coordinate_space") or "screenshot_raw_px"
        ),
        source_revision=str(properties.get("geometry_source_revision") or ""),
    )


def _geometry_contains_geometry(
    area: GeometryV1,
    candidate: GeometryV1,
    *,
    candidate_properties: Mapping[str, Any],
) -> bool:
    _validate_selection_area_geometry_v1(area)
    if not candidate.source_revision:
        raise SelectionAreaPolicyError(
            "geometry_lineage_missing",
            "Selection Area predicates require explicit source revisions.",
        )
    if area.coordinate_space != candidate.coordinate_space:
        raise SelectionAreaPolicyError(
            "geometry_coordinate_space_mismatch",
            "Selection Area and candidate use different coordinate spaces.",
        )
    if area.source_revision != candidate.source_revision:
        raise SelectionAreaPolicyError(
            "geometry_lineage_mismatch",
            "Selection Area and candidate use different source revisions.",
        )
    if area.source_size != candidate.source_size:
        raise SelectionAreaPolicyError(
            "geometry_presentation_mismatch",
            "Selection Area and candidate use different source dimensions.",
        )
    stroke_width = None
    if candidate.kind == GeometryKind.POLYLINE:
        raw_width = candidate_properties.get(GEOMETRY_STROKE_WIDTH_PROPERTY)
        try:
            stroke_width = float(raw_width)
        except (TypeError, ValueError) as exc:
            raise SelectionAreaPolicyError(
                "polyline_stroke_width_missing",
                "Polyline membership requires geometry_stroke_width_px.",
            ) from exc
        if stroke_width <= 0.0:
            raise SelectionAreaPolicyError(
                "polyline_stroke_width_invalid",
                "Polyline membership stroke width must be positive.",
            )
    try:
        return area.contains_geometry_exact(
            candidate,
            other_stroke_width=stroke_width,
        )
    except ValueError as exc:
        raise SelectionAreaPolicyError(
            "geometry_predicate_unsupported",
            str(exc),
        ) from exc
