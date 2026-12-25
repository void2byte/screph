"""Immutable geometry draft boundary for Canvas creation tools.

The draft is deliberately independent from Qt and from project objects.  A tool
may replace it while the pointer moves, but no project mutation is allowed until
``finalize_region_draft`` has produced a validated ``GeometryV1`` candidate.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence

from screen_selector.selector.application.creation_tools import (
    SHAPE_ELLIPSE,
    SHAPE_MAGNETIC_PATH,
    SHAPE_PATH,
    SHAPE_POLYGON,
    SHAPE_RECT,
    CreationIntent,
    CreationSpec,
)
from screen_selector.selector.domain.geometry import (
    DEFAULT_COORDINATE_SPACE,
    MAX_GEOMETRY_POINTS,
    GeometryBounds,
    GeometryKind,
    GeometryV1,
)


Point = tuple[float, float]
_EPSILON = 1e-7


class RegionDraftSource(StrEnum):
    POINTER = "pointer"
    MAGNETIC_LASSO = "magnetic_lasso"
    CV_CANDIDATE = "cv_candidate"


class RegionDraftIssueCode(StrEnum):
    STALE_OWNER = "stale_owner"
    SHAPE_MISMATCH = "shape_mismatch"
    TARGET_KIND_UNSUPPORTED = "target_kind_unsupported"
    OPEN_GEOMETRY_UNSUPPORTED = "open_geometry_unsupported"
    TOO_SMALL = "too_small"
    TOO_FEW_POINTS = "too_few_points"
    DUPLICATE_POINT = "duplicate_point"
    SELF_INTERSECTION = "self_intersection"
    POINT_BUDGET_EXCEEDED = "point_budget_exceeded"
    SIMPLIFICATION_CONFIRMATION_REQUIRED = (
        "simplification_confirmation_required"
    )
    CONFIRMATION_REQUIRED = "confirmation_required"


class RegionDraftCompletionKind(StrEnum):
    COMMIT_ON_RELEASE = "commit_on_release"
    EXPLICIT_APPLY = "explicit_apply"


@dataclass(frozen=True, slots=True)
class RegionDraftOwnerToken:
    """All owners whose change invalidates an in-flight draft."""

    pane_id: str
    interaction_lease_id: int
    mode_revision: int
    source_revision: int
    context_revision: int
    material_revision: int
    tool_options_revision: int
    coordinate_space_token: str

    def __post_init__(self) -> None:
        pane_id = str(self.pane_id or "").strip()
        coordinate_token = str(self.coordinate_space_token or "").strip()
        if not pane_id:
            raise ValueError("Region draft pane_id is required")
        if not coordinate_token:
            raise ValueError("Region draft coordinate-space token is required")
        for field_name in (
            "interaction_lease_id",
            "mode_revision",
            "source_revision",
            "context_revision",
            "material_revision",
            "tool_options_revision",
        ):
            value = int(getattr(self, field_name))
            if value < 0:
                raise ValueError(f"Region draft {field_name} must be non-negative")
            object.__setattr__(self, field_name, value)
        object.__setattr__(self, "pane_id", pane_id)
        object.__setattr__(self, "coordinate_space_token", coordinate_token)


@dataclass(frozen=True, slots=True)
class RegionDraftContext:
    spec: CreationSpec
    owner: RegionDraftOwnerToken
    source_size: tuple[int, int] | None = None
    source_revision_token: str = ""
    tool_options: tuple[tuple[str, object], ...] = ()

    def __post_init__(self) -> None:
        spec = self.spec if isinstance(self.spec, CreationSpec) else CreationSpec(*self.spec)
        source_size = self.source_size
        if source_size is not None:
            if len(source_size) != 2:
                raise ValueError("Region draft source_size requires width and height")
            source_size = (int(source_size[0]), int(source_size[1]))
            if source_size[0] <= 0 or source_size[1] <= 0:
                raise ValueError("Region draft source_size must be positive")
        options = tuple(
            sorted(
                (
                    str(key),
                    _freeze_option(value),
                )
                for key, value in self.tool_options
            )
        )
        object.__setattr__(self, "spec", spec)
        object.__setattr__(self, "source_size", source_size)
        object.__setattr__(self, "source_revision_token", str(self.source_revision_token or ""))
        object.__setattr__(self, "tool_options", options)

    @classmethod
    def create(
        cls,
        *,
        spec: CreationSpec,
        owner: RegionDraftOwnerToken,
        source_size: tuple[int, int] | None = None,
        source_revision_token: str = "",
        tool_options: Mapping[str, object] | None = None,
    ) -> "RegionDraftContext":
        return cls(
            spec=spec,
            owner=owner,
            source_size=source_size,
            source_revision_token=source_revision_token,
            tool_options=tuple((tool_options or {}).items()),
        )

    @property
    def options(self) -> Mapping[str, object]:
        return MappingProxyType(dict(self.tool_options))

    def is_current(self, owner: RegionDraftOwnerToken) -> bool:
        return self.owner == owner


@dataclass(frozen=True, slots=True)
class RegionDraft:
    """One immutable, pane-owned in-progress region."""

    context: RegionDraftContext
    shape: str
    points: tuple[Point, ...] = ()
    start_point: Point | None = None
    current_point: Point | None = None
    preview_point: Point | None = None
    close_requested: bool = False
    explicitly_closed: bool = False
    source: RegionDraftSource = RegionDraftSource.POINTER
    anchor_points: tuple[Point, ...] = ()
    cursor_point: Point | None = None
    detection_radius: float = 0.0
    revision: int = 0
    draft_id: str = ""

    def __post_init__(self) -> None:
        shape = str(self.shape or "").strip()
        spec_shape = self.context.spec.shape
        accepted_shapes = {spec_shape}
        if spec_shape == SHAPE_MAGNETIC_PATH:
            accepted_shapes.add(SHAPE_PATH)
        if shape not in accepted_shapes:
            raise ValueError(
                f"Region draft shape {shape!r} does not match frozen creation "
                f"shape {spec_shape!r}"
            )
        object.__setattr__(self, "shape", shape)
        object.__setattr__(self, "points", _normalize_points(self.points))
        object.__setattr__(self, "anchor_points", _normalize_points(self.anchor_points))
        object.__setattr__(self, "start_point", _optional_point(self.start_point))
        object.__setattr__(self, "current_point", _optional_point(self.current_point))
        object.__setattr__(self, "preview_point", _optional_point(self.preview_point))
        object.__setattr__(self, "cursor_point", _optional_point(self.cursor_point))
        object.__setattr__(self, "detection_radius", max(0.0, float(self.detection_radius)))
        object.__setattr__(self, "revision", max(0, int(self.revision)))
        object.__setattr__(self, "draft_id", str(self.draft_id or uuid.uuid4()))
        source = self.source if isinstance(self.source, RegionDraftSource) else RegionDraftSource(self.source)
        object.__setattr__(self, "source", source)

    @classmethod
    def rect(
        cls,
        context: RegionDraftContext,
        start_point: object,
        *,
        current_point: object | None = None,
    ) -> "RegionDraft":
        if context.spec.shape not in {SHAPE_RECT, SHAPE_ELLIPSE}:
            raise ValueError("Rect draft requires a rect or ellipse CreationSpec")
        start = _point(start_point)
        return cls(
            context=context,
            shape=context.spec.shape,
            start_point=start,
            current_point=start if current_point is None else _point(current_point),
        )

    @classmethod
    def polygon(
        cls,
        context: RegionDraftContext,
        *,
        points: Iterable[object] = (),
    ) -> "RegionDraft":
        if context.spec.shape != SHAPE_POLYGON:
            raise ValueError("Polygon draft requires a polygon CreationSpec")
        return cls(context=context, shape=SHAPE_POLYGON, points=tuple(points))

    @classmethod
    def path(
        cls,
        context: RegionDraftContext,
        *,
        first_point: object | None = None,
        points: Iterable[object] = (),
        source: RegionDraftSource = RegionDraftSource.POINTER,
        anchor_points: Iterable[object] = (),
        cursor_point: object | None = None,
        detection_radius: float = 0.0,
        close_requested: bool = False,
    ) -> "RegionDraft":
        if context.spec.shape not in {SHAPE_PATH, SHAPE_MAGNETIC_PATH}:
            raise ValueError("Path draft requires a path CreationSpec")
        normalized = tuple(points)
        if first_point is not None and not normalized:
            normalized = (first_point,)
        return cls(
            context=context,
            shape=SHAPE_PATH,
            points=normalized,
            source=source,
            anchor_points=tuple(anchor_points),
            cursor_point=cursor_point,
            detection_radius=detection_radius,
            close_requested=close_requested,
        )

    def update_rect(self, point: object) -> "RegionDraft":
        return replace(self, current_point=_point(point), revision=self.revision + 1)

    def add_point(self, point: object) -> "RegionDraft":
        candidate = _point(point)
        if self.points and self.points[-1] == candidate:
            return self
        return replace(
            self,
            points=self.points + (candidate,),
            preview_point=None,
            close_requested=False,
            revision=self.revision + 1,
        )

    def update_polygon_preview(
        self,
        point: object,
        snap_radius: float,
    ) -> "RegionDraft":
        preview, close_requested = _snap_preview(
            self.points if len(self.points) >= 3 else (),
            _point(point),
            snap_radius,
        )
        return replace(
            self,
            preview_point=preview,
            close_requested=close_requested,
            revision=self.revision + 1,
        )

    def undo_polygon_point(self) -> "RegionDraft":
        if self.shape != SHAPE_POLYGON:
            raise ValueError("Only polygon drafts support vertex undo")
        return replace(
            self,
            points=self.points[:-1],
            preview_point=None,
            close_requested=False,
            explicitly_closed=False,
            revision=self.revision + 1,
        )

    def append_path_point(
        self,
        point: object,
        snap_radius: float,
    ) -> "RegionDraft":
        candidate = _point(point)
        # Qt can repeat positions, including the last move on release. These
        # events are one sample, not repeated vertices in the boundary.
        if self.points and self.points[-1] == candidate:
            return self
        points = self.points + (candidate,)
        _preview, close_requested = _snap_preview(points, candidate, snap_radius)
        return replace(
            self,
            points=points,
            close_requested=close_requested,
            revision=self.revision + 1,
        )

    def close_explicitly(self) -> "RegionDraft":
        if self.shape not in {SHAPE_POLYGON, SHAPE_PATH}:
            raise ValueError("Only polygon and path drafts can be closed")
        points = self.points
        if len(points) >= 2 and points[-1] == points[0]:
            points = points[:-1]
        return replace(
            self,
            points=points,
            explicitly_closed=True,
            close_requested=True,
            revision=self.revision + 1,
        )

    def with_magnetic_preview(
        self,
        *,
        points: Iterable[object],
        anchor_points: Iterable[object],
        cursor_point: object,
        detection_radius: float,
        close_requested: bool,
        tool_options: Mapping[str, object],
    ) -> "RegionDraft":
        return replace(
            self,
            # Explicit in-gesture controls may change the search width. Keep
            # the same owner token so external settings/source changes still
            # invalidate this draft at the normal commit boundary.
            context=replace(self.context, tool_options=tuple(tool_options.items())),
            points=tuple(points),
            source=RegionDraftSource.MAGNETIC_LASSO,
            anchor_points=tuple(anchor_points),
            cursor_point=_point(cursor_point),
            detection_radius=detection_radius,
            close_requested=close_requested,
            revision=self.revision + 1,
        )

    def is_close_requested(self, *, min_points: int = 2) -> bool:
        return self.close_requested and len(self.points) >= int(min_points)

    @property
    def bounds(self) -> GeometryBounds | None:
        if self.shape in {SHAPE_RECT, SHAPE_ELLIPSE}:
            if self.start_point is None or self.current_point is None:
                return None
            return GeometryBounds(
                min(self.start_point[0], self.current_point[0]),
                min(self.start_point[1], self.current_point[1]),
                max(self.start_point[0], self.current_point[0]),
                max(self.start_point[1], self.current_point[1]),
            )
        return GeometryBounds.from_points(self.points) if self.points else None

    def preview_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "draft_id": self.draft_id,
            "draft_revision": self.revision,
            "target": self.context.spec.purpose,
            "source": self.source.value,
            "type": self.shape,
        }
        if self.shape in {SHAPE_RECT, SHAPE_ELLIPSE}:
            bounds = self.bounds
            if bounds is None:
                return {}
            payload["bbox"] = bounds.to_bbox_payload()
            return payload
        payload["points"] = self.points
        if self.shape == SHAPE_POLYGON:
            payload["preview"] = self.preview_point
        if self.close_requested and len(self.points) >= 2:
            payload["closure_hint"] = True
            payload["hint_point"] = self.points[0]
        if self.source is RegionDraftSource.MAGNETIC_LASSO:
            payload["anchors"] = self.anchor_points
            payload["cursor"] = self.cursor_point
            payload["detection_radius"] = self.detection_radius
        return payload


@dataclass(frozen=True, slots=True)
class RegionDraftTargetCapability:
    target: str
    accepted_kinds: frozenset[GeometryKind]
    accepts_open_stroke: bool

    def accepts(self, geometry: GeometryV1) -> bool:
        if geometry.kind not in self.accepted_kinds:
            return False
        return geometry.kind is not GeometryKind.POLYLINE or self.accepts_open_stroke


@dataclass(frozen=True, slots=True)
class RegionDraftCompletionPolicy:
    kind: RegionDraftCompletionKind
    reasons: tuple[str, ...] = ()

    @property
    def requires_confirmation(self) -> bool:
        return self.kind is RegionDraftCompletionKind.EXPLICIT_APPLY


@dataclass(frozen=True, slots=True)
class RegionDraftIssue:
    code: RegionDraftIssueCode
    message: str


@dataclass(frozen=True, slots=True)
class RegionDraftSimplificationCandidate:
    draft_id: str
    draft_revision: int
    before_points: tuple[Point, ...]
    after_points: tuple[Point, ...]
    tolerance: float

    @property
    def boundary_changed(self) -> bool:
        return self.before_points != self.after_points


@dataclass(frozen=True, slots=True)
class RegionDraftFinalizeResult:
    geometry: GeometryV1 | None
    capability: RegionDraftTargetCapability
    completion: RegionDraftCompletionPolicy
    issues: tuple[RegionDraftIssue, ...] = ()
    simplification: RegionDraftSimplificationCandidate | None = None

    @property
    def accepted(self) -> bool:
        return self.geometry is not None and not self.issues


@dataclass(frozen=True, slots=True)
class RegionDraftApplyPlan:
    draft_id: str
    draft_revision: int
    context: RegionDraftContext
    geometry: GeometryV1
    target: str
    completion: RegionDraftCompletionPolicy
    side_effects: tuple[str, ...] = ()

    @property
    def requires_confirmation(self) -> bool:
        return self.completion.requires_confirmation


def target_capability_for(spec: CreationSpec) -> RegionDraftTargetCapability:
    if spec.intent is CreationIntent.SELECTION_AREA:
        return RegionDraftTargetCapability(
            "selection_area",
            frozenset(
                {GeometryKind.RECT, GeometryKind.ELLIPSE, GeometryKind.POLYGON}
            ),
            False,
        )
    if spec.intent in {
        CreationIntent.ELEMENT,
        CreationIntent.DATASET_AREA,
        CreationIntent.ROI_DATASET_AREA,
    }:
        return RegionDraftTargetCapability(
            "element",
            frozenset(GeometryKind),
            True,
        )
    if spec.intent is CreationIntent.FEATURE_REGION:
        return RegionDraftTargetCapability(
            "feature_region",
            frozenset(GeometryKind),
            True,
        )
    if spec.intent in {CreationIntent.FEATURE_PATTERN, CreationIntent.FEATURE_REGION_GRID}:
        return RegionDraftTargetCapability(
            spec.feature_kind,
            frozenset({GeometryKind.RECT}),
            False,
        )
    return RegionDraftTargetCapability(
        spec.feature_kind or spec.purpose,
        frozenset(),
        False,
    )


def region_draft_from_geometry(
    context: RegionDraftContext,
    geometry: GeometryV1,
    *,
    source: RegionDraftSource = RegionDraftSource.CV_CANDIDATE,
) -> RegionDraft:
    """Route a CV/user candidate through the same immutable draft gateway."""

    if not isinstance(geometry, GeometryV1):
        raise TypeError("Region draft candidate must be GeometryV1")
    shape_by_kind = {
        GeometryKind.RECT: SHAPE_RECT,
        GeometryKind.ELLIPSE: SHAPE_ELLIPSE,
        GeometryKind.POLYGON: SHAPE_POLYGON,
        GeometryKind.POLYLINE: SHAPE_PATH,
    }
    shape = shape_by_kind[geometry.kind]
    expected = context.spec.shape
    if expected == SHAPE_MAGNETIC_PATH:
        expected = SHAPE_PATH
    if shape != expected:
        raise ValueError(
            f"Candidate geometry {shape!r} does not match CreationSpec {expected!r}"
        )
    if geometry.kind in {GeometryKind.RECT, GeometryKind.ELLIPSE}:
        bounds = geometry.bounds
        return RegionDraft(
            context=context,
            shape=shape,
            start_point=(bounds.left, bounds.top),
            current_point=(bounds.right, bounds.bottom),
            source=source,
        )
    return RegionDraft(
        context=context,
        shape=shape,
        points=geometry.points,
        explicitly_closed=geometry.kind is GeometryKind.POLYGON,
        source=source,
    )


def completion_policy_for(
    draft: RegionDraft,
    *,
    side_effects: Iterable[str] = (),
) -> RegionDraftCompletionPolicy:
    effects = tuple(sorted({str(item) for item in side_effects if str(item)}))
    reasons: list[str] = []
    if draft.source is RegionDraftSource.MAGNETIC_LASSO:
        reasons.append("magnetic_lasso")
    if draft.source is RegionDraftSource.CV_CANDIDATE:
        reasons.append("cv_candidate")
    if effects:
        reasons.extend(f"side_effect:{effect}" for effect in effects)
    return RegionDraftCompletionPolicy(
        RegionDraftCompletionKind.EXPLICIT_APPLY
        if reasons
        else RegionDraftCompletionKind.COMMIT_ON_RELEASE,
        tuple(reasons),
    )


def propose_region_draft_simplification(
    draft: RegionDraft,
    *,
    tolerance: float,
    max_points: int = MAX_GEOMETRY_POINTS,
) -> RegionDraftSimplificationCandidate:
    if draft.shape not in {SHAPE_POLYGON, SHAPE_PATH}:
        raise ValueError("Only point geometry can be simplified")
    limit = max(2, min(int(max_points), MAX_GEOMETRY_POINTS))
    simplified = _rdp(draft.points, max(0.0, float(tolerance)))
    if len(simplified) > limit:
        step = max(1, math.ceil(len(simplified) / limit))
        simplified = simplified[::step]
        if draft.points and simplified[-1] != draft.points[-1]:
            simplified = simplified[: max(1, limit - 1)] + (draft.points[-1],)
    return RegionDraftSimplificationCandidate(
        draft.draft_id,
        draft.revision,
        draft.points,
        simplified,
        max(0.0, float(tolerance)),
    )


def apply_region_draft_simplification(
    draft: RegionDraft,
    candidate: RegionDraftSimplificationCandidate,
    *,
    confirmed: bool,
) -> RegionDraft:
    if candidate.draft_id != draft.draft_id or candidate.draft_revision != draft.revision:
        raise ValueError("Simplification candidate is stale")
    if candidate.boundary_changed and not confirmed:
        raise ValueError(RegionDraftIssueCode.SIMPLIFICATION_CONFIRMATION_REQUIRED.value)
    return replace(
        draft,
        points=candidate.after_points,
        revision=draft.revision + 1,
    )


def finalize_region_draft(
    draft: RegionDraft,
    *,
    current_owner: RegionDraftOwnerToken,
    min_extent: float = 1.0,
    min_area: float = 1.0,
    max_points: int = MAX_GEOMETRY_POINTS,
    side_effects: Iterable[str] = (),
    simplification: RegionDraftSimplificationCandidate | None = None,
    simplification_confirmed: bool = False,
) -> RegionDraftFinalizeResult:
    capability = target_capability_for(draft.context.spec)
    completion = completion_policy_for(draft, side_effects=side_effects)
    issues: list[RegionDraftIssue] = []
    if not draft.context.is_current(current_owner):
        issues.append(
            RegionDraftIssue(
                RegionDraftIssueCode.STALE_OWNER,
                "The pane, mode, source, material or coordinate owner changed.",
            )
        )
    working = draft
    if simplification is not None:
        if (
            simplification.draft_id != draft.draft_id
            or simplification.draft_revision != draft.revision
        ):
            issues.append(
                RegionDraftIssue(
                    RegionDraftIssueCode.STALE_OWNER,
                    "The simplification candidate no longer belongs to this draft.",
                )
            )
        elif simplification.boundary_changed and not simplification_confirmed:
            issues.append(
                RegionDraftIssue(
                    RegionDraftIssueCode.SIMPLIFICATION_CONFIRMATION_REQUIRED,
                    "Boundary-changing simplification requires explicit confirmation.",
                )
            )
        else:
            working = replace(draft, points=simplification.after_points)
    if issues:
        return RegionDraftFinalizeResult(
            None,
            capability,
            completion,
            tuple(issues),
            simplification,
        )

    geometry, validation_issues = _build_geometry(
        working,
        min_extent=max(0.0, float(min_extent)),
        min_area=max(0.0, float(min_area)),
        max_points=max(2, min(int(max_points), MAX_GEOMETRY_POINTS)),
    )
    issues.extend(validation_issues)
    if geometry is not None and not capability.accepts(geometry):
        code = (
            RegionDraftIssueCode.OPEN_GEOMETRY_UNSUPPORTED
            if geometry.kind is GeometryKind.POLYLINE
            else RegionDraftIssueCode.TARGET_KIND_UNSUPPORTED
        )
        issues.append(
            RegionDraftIssue(
                code,
                f"{capability.target} does not accept {geometry.kind.value} geometry.",
            )
        )
        geometry = None
    return RegionDraftFinalizeResult(
        geometry if not issues else None,
        capability,
        completion,
        tuple(issues),
        simplification,
    )


def build_region_draft_apply_plan(
    draft: RegionDraft,
    *,
    current_owner: RegionDraftOwnerToken,
    side_effects: Iterable[str] = (),
    confirmed: bool = False,
    min_extent: float = 1.0,
    min_area: float = 1.0,
) -> tuple[RegionDraftApplyPlan | None, tuple[RegionDraftIssue, ...]]:
    effects = tuple(sorted({str(item) for item in side_effects if str(item)}))
    result = finalize_region_draft(
        draft,
        current_owner=current_owner,
        min_extent=min_extent,
        min_area=min_area,
        side_effects=effects,
    )
    if not result.accepted or result.geometry is None:
        return None, result.issues
    if result.completion.requires_confirmation and not confirmed:
        return None, (
            RegionDraftIssue(
                RegionDraftIssueCode.CONFIRMATION_REQUIRED,
                "This draft and its visible side effects require Apply confirmation.",
            ),
        )
    return (
        RegionDraftApplyPlan(
            draft.draft_id,
            draft.revision,
            draft.context,
            result.geometry,
            result.capability.target,
            result.completion,
            effects,
        ),
        (),
    )


def _build_geometry(
    draft: RegionDraft,
    *,
    min_extent: float,
    min_area: float,
    max_points: int,
) -> tuple[GeometryV1 | None, list[RegionDraftIssue]]:
    issues: list[RegionDraftIssue] = []
    common = {
        "coordinate_space": DEFAULT_COORDINATE_SPACE,
        "source_size": draft.context.source_size,
        "source_revision": draft.context.source_revision_token,
    }
    if draft.shape in {SHAPE_RECT, SHAPE_ELLIPSE}:
        bounds = draft.bounds
        if bounds is None or bounds.width < min_extent or bounds.height < min_extent:
            issues.append(
                RegionDraftIssue(
                    RegionDraftIssueCode.TOO_SMALL,
                    "Region extent is below the minimum size.",
                )
            )
            return None, issues
        geometry = (
            GeometryV1.rect(bounds, **common)
            if draft.shape == SHAPE_RECT
            else GeometryV1.ellipse(bounds, **common)
        )
        if geometry.bounds.width * geometry.bounds.height < min_area:
            issues.append(
                RegionDraftIssue(
                    RegionDraftIssueCode.TOO_SMALL,
                    "Region area is below the minimum area.",
                )
            )
            return None, issues
        return geometry, issues

    points = draft.points
    closed = draft.shape == SHAPE_POLYGON or draft.explicitly_closed
    minimum = 3 if closed else 2
    if len(points) < minimum:
        issues.append(
            RegionDraftIssue(
                RegionDraftIssueCode.TOO_FEW_POINTS,
                f"Region requires at least {minimum} points.",
            )
        )
    if len(points) > max_points:
        issues.append(
            RegionDraftIssue(
                RegionDraftIssueCode.POINT_BUDGET_EXCEEDED,
                f"Region has {len(points)} points; maximum is {max_points}.",
            )
        )
    duplicate = _first_duplicate(points)
    if duplicate is not None:
        issues.append(
            RegionDraftIssue(
                RegionDraftIssueCode.DUPLICATE_POINT,
                f"Region repeats point index {duplicate}.",
            )
        )
    if closed and len(points) >= 3 and _self_intersects(points, closed=True):
        issues.append(
            RegionDraftIssue(
                RegionDraftIssueCode.SELF_INTERSECTION,
                "Region boundary intersects itself.",
            )
        )
    if issues:
        return None, issues
    bounds = GeometryBounds.from_points(points)
    if bounds.width < min_extent or bounds.height < min_extent:
        issues.append(
            RegionDraftIssue(
                RegionDraftIssueCode.TOO_SMALL,
                "Region extent is below the minimum size.",
            )
        )
        return None, issues
    if closed:
        if _polygon_area(points) < min_area:
            issues.append(
                RegionDraftIssue(
                    RegionDraftIssueCode.TOO_SMALL,
                    "Region area is below the minimum area.",
                )
            )
            return None, issues
        return GeometryV1(GeometryKind.POLYGON, points=points, **common), issues
    return GeometryV1(GeometryKind.POLYLINE, points=points, **common), issues


def _point(value: object) -> Point:
    if hasattr(value, "x") and hasattr(value, "y"):
        x = value.x()
        y = value.y()
    else:
        x, y = value  # type: ignore[misc]
    point = (float(x), float(y))
    if not all(math.isfinite(item) for item in point):
        raise ValueError("Region draft points must be finite")
    return point


def _optional_point(value: object | None) -> Point | None:
    return None if value is None else _point(value)


def _normalize_points(values: Iterable[object]) -> tuple[Point, ...]:
    return tuple(_point(value) for value in values)


def _freeze_option(value: object) -> object:
    if isinstance(value, Mapping):
        return tuple(sorted((str(key), _freeze_option(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_option(item) for item in value)
    if isinstance(value, set):
        return tuple(sorted((_freeze_option(item) for item in value), key=repr))
    if isinstance(value, (str, int, float, bool, bytes, type(None))):
        return value
    raise TypeError(
        f"Region draft option values must be immutable data, got {type(value).__name__}"
    )


def _snap_preview(
    points: Sequence[Point],
    point: Point,
    snap_radius: float,
) -> tuple[Point, bool]:
    if not points:
        return point, False
    start = points[0]
    close = math.dist(start, point) <= max(0.0, float(snap_radius))
    return (start if close else point), close


def _first_duplicate(points: Sequence[Point]) -> int | None:
    seen: set[Point] = set()
    for index, point in enumerate(points):
        if point in seen:
            return index
        seen.add(point)
    return None


def _polygon_area(points: Sequence[Point]) -> float:
    return abs(
        sum(
            start[0] * end[1] - end[0] * start[1]
            for start, end in zip(points, points[1:] + points[:1])
        )
    ) / 2.0


def _self_intersects(points: Sequence[Point], *, closed: bool) -> bool:
    segments = list(zip(points, points[1:]))
    if closed:
        segments.append((points[-1], points[0]))
    for first_index, first in enumerate(segments):
        for second_index in range(first_index + 1, len(segments)):
            if second_index == first_index + 1:
                continue
            if closed and first_index == 0 and second_index == len(segments) - 1:
                continue
            if _segments_intersect(first[0], first[1], *segments[second_index]):
                return True
    return False


def _segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    def orientation(first: Point, second: Point, third: Point) -> float:
        return (second[0] - first[0]) * (third[1] - first[1]) - (
            second[1] - first[1]
        ) * (third[0] - first[0])

    o1, o2 = orientation(a, b, c), orientation(a, b, d)
    o3, o4 = orientation(c, d, a), orientation(c, d, b)
    return (o1 > _EPSILON and o2 < -_EPSILON or o1 < -_EPSILON and o2 > _EPSILON) and (
        o3 > _EPSILON and o4 < -_EPSILON or o3 < -_EPSILON and o4 > _EPSILON
    )


def _rdp(points: Sequence[Point], tolerance: float) -> tuple[Point, ...]:
    if len(points) <= 2 or tolerance <= 0.0:
        return tuple(points)
    start, end = points[0], points[-1]
    dx, dy = end[0] - start[0], end[1] - start[1]
    denominator = math.hypot(dx, dy)
    distances = []
    for point in points[1:-1]:
        if denominator <= _EPSILON:
            distances.append(math.dist(start, point))
        else:
            distances.append(
                abs(dy * point[0] - dx * point[1] + end[0] * start[1] - end[1] * start[0])
                / denominator
            )
    maximum = max(distances, default=0.0)
    if maximum <= tolerance:
        return (start, end)
    split = distances.index(maximum) + 1
    left = _rdp(points[: split + 1], tolerance)
    right = _rdp(points[split:], tolerance)
    return left[:-1] + right


__all__ = [
    "RegionDraft",
    "RegionDraftApplyPlan",
    "RegionDraftCompletionKind",
    "RegionDraftCompletionPolicy",
    "RegionDraftContext",
    "RegionDraftFinalizeResult",
    "RegionDraftIssue",
    "RegionDraftIssueCode",
    "RegionDraftOwnerToken",
    "RegionDraftSimplificationCandidate",
    "RegionDraftSource",
    "RegionDraftTargetCapability",
    "apply_region_draft_simplification",
    "build_region_draft_apply_plan",
    "completion_policy_for",
    "finalize_region_draft",
    "propose_region_draft_simplification",
    "region_draft_from_geometry",
    "target_capability_for",
]
