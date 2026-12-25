from dataclasses import FrozenInstanceError, replace

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage

from screen_selector.selector.application.creation_tools import (
    CreationIntent,
    CreationSpec,
)
from screen_selector.selector.application.region_draft import (
    RegionDraft,
    RegionDraftCompletionKind,
    RegionDraftContext,
    RegionDraftIssueCode,
    RegionDraftOwnerToken,
    RegionDraftSource,
    apply_region_draft_simplification,
    build_region_draft_apply_plan,
    finalize_region_draft,
    propose_region_draft_simplification,
    region_draft_from_geometry,
)
from screen_selector.selector.domain.geometry import (
    GeometryBounds,
    GeometryKind,
    GeometryV1,
)
from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (MagneticLassoBudget, MagneticLassoPathUnavailable, MagneticLassoSession, MagneticLassoUnavailableCode)


def _owner(**changes) -> RegionDraftOwnerToken:
    values = {
        "pane_id": "primary",
        "interaction_lease_id": 7,
        "mode_revision": 3,
        "source_revision": 11,
        "context_revision": 5,
        "material_revision": 13,
        "tool_options_revision": 2,
        "coordinate_space_token": "material:13:raw-px",
    }
    values.update(changes)
    return RegionDraftOwnerToken(**values)


def _context(intent: CreationIntent, shape: str) -> RegionDraftContext:
    return RegionDraftContext.create(
        spec=CreationSpec(intent, shape),
        owner=_owner(),
        source_size=(200, 100),
        source_revision_token="capture@11",
        tool_options={"snap_radius": 6, "nested": {"enabled": True}},
    )


def _issue_codes(result) -> set[RegionDraftIssueCode]:
    return {issue.code for issue in result.issues}


def test_region_draft_is_immutable_and_replaced_on_pointer_update():
    draft = RegionDraft.rect(
        _context(CreationIntent.ELEMENT, "rect"),
        QPointF(2, 3),
    )

    updated = draft.update_rect(QPointF(12, 23))

    assert draft.current_point == (2.0, 3.0)
    assert updated.current_point == (12.0, 23.0)
    assert updated.revision == draft.revision + 1
    with pytest.raises(FrozenInstanceError):
        updated.current_point = (1.0, 1.0)


@pytest.mark.parametrize(
    "changed_owner",
    [
        _owner(pane_id="comparison"),
        _owner(interaction_lease_id=8),
        _owner(mode_revision=4),
        _owner(source_revision=12),
        _owner(context_revision=6),
        _owner(material_revision=14),
        _owner(tool_options_revision=3),
        _owner(coordinate_space_token="material:14:raw-px"),
    ],
)
def test_every_region_draft_owner_change_makes_the_candidate_stale(changed_owner):
    draft = RegionDraft.rect(
        _context(CreationIntent.ELEMENT, "rect"),
        (1, 2),
        current_point=(20, 30),
    )

    result = finalize_region_draft(draft, current_owner=changed_owner)

    assert not result.accepted
    assert _issue_codes(result) == {RegionDraftIssueCode.STALE_OWNER}


def test_rect_draft_finalizes_directly_to_geometry_v1():
    draft = RegionDraft.rect(
        _context(CreationIntent.FEATURE_REGION, "ellipse"),
        (20, 30),
        current_point=(2, 3),
    )

    result = finalize_region_draft(
        draft,
        current_owner=_owner(),
        min_extent=2,
        min_area=20,
    )

    assert result.accepted
    assert result.geometry.kind is GeometryKind.ELLIPSE
    assert result.geometry.bounds == GeometryBounds(2, 3, 20, 30)
    assert result.geometry.source_revision == "capture@11"


@pytest.mark.parametrize(
    ("points", "issue"),
    [
        (
            ((0, 0), (10, 0)),
            RegionDraftIssueCode.TOO_FEW_POINTS,
        ),
        (
            ((0, 0), (10, 0), (10, 10), (10, 0)),
            RegionDraftIssueCode.DUPLICATE_POINT,
        ),
        (
            ((0, 0), (10, 10), (0, 10), (10, 0)),
            RegionDraftIssueCode.SELF_INTERSECTION,
        ),
    ],
)
def test_polygon_validation_rejects_invalid_boundaries_without_repair(points, issue):
    draft = RegionDraft.polygon(
        _context(CreationIntent.FEATURE_REGION, "polygon"),
        points=points,
    )

    result = finalize_region_draft(draft, current_owner=_owner())

    assert not result.accepted
    assert issue in _issue_codes(result)


def test_point_budget_never_simplifies_silently():
    points = tuple((float(index), float(index % 7)) for index in range(30))
    draft = RegionDraft.path(
        _context(CreationIntent.FEATURE_REGION, "path"),
        points=points,
    )

    result = finalize_region_draft(
        draft,
        current_owner=_owner(),
        max_points=10,
    )

    assert not result.accepted
    assert _issue_codes(result) == {RegionDraftIssueCode.POINT_BUDGET_EXCEEDED}
    assert draft.points == points


def test_boundary_changing_simplification_requires_confirmation():
    draft = RegionDraft.path(
        _context(CreationIntent.FEATURE_REGION, "path"),
        points=((0, 0), (2, 0.1), (4, 0), (6, 3)),
    )
    candidate = propose_region_draft_simplification(draft, tolerance=0.5)

    with pytest.raises(ValueError, match="simplification_confirmation_required"):
        apply_region_draft_simplification(draft, candidate, confirmed=False)

    simplified = apply_region_draft_simplification(
        draft,
        candidate,
        confirmed=True,
    )
    assert len(simplified.points) < len(draft.points)


def test_open_path_is_accepted_only_by_stroke_capable_target():
    feature = RegionDraft.path(
        _context(CreationIntent.FEATURE_REGION, "path"),
        points=((0, 0), (20, 0), (20, 10)),
    )
    area = RegionDraft.path(
        _context(CreationIntent.SELECTION_AREA, "path"),
        points=((0, 0), (20, 0), (20, 10)),
    )

    feature_result = finalize_region_draft(feature, current_owner=_owner())
    area_result = finalize_region_draft(area, current_owner=_owner())

    assert feature_result.accepted
    assert feature_result.geometry.kind is GeometryKind.POLYLINE
    assert not area_result.accepted
    assert _issue_codes(area_result) == {
        RegionDraftIssueCode.OPEN_GEOMETRY_UNSUPPORTED
    }


def test_magnetic_and_cv_candidates_require_explicit_apply():
    magnetic = RegionDraft.path(
        _context(CreationIntent.FEATURE_REGION, "magnetic_path"),
        points=((0, 0), (20, 0), (20, 10)),
        source=RegionDraftSource.MAGNETIC_LASSO,
    )
    plan, issues = build_region_draft_apply_plan(
        magnetic,
        current_owner=_owner(),
    )
    assert plan is None
    assert _issue_codes(type("Result", (), {"issues": issues})()) == {
        RegionDraftIssueCode.CONFIRMATION_REQUIRED
    }

    confirmed_plan, issues = build_region_draft_apply_plan(
        magnetic,
        current_owner=_owner(),
        confirmed=True,
    )
    assert not issues
    assert confirmed_plan.completion.kind is RegionDraftCompletionKind.EXPLICIT_APPLY

    cv_geometry = GeometryV1.rect(
        GeometryBounds(1, 2, 11, 12),
        source_size=(200, 100),
        source_revision="capture@11",
    )
    cv = region_draft_from_geometry(
        _context(CreationIntent.FEATURE_REGION, "rect"),
        cv_geometry,
    )
    result = finalize_region_draft(cv, current_owner=_owner())
    assert result.accepted
    assert result.completion.kind is RegionDraftCompletionKind.EXPLICIT_APPLY


def test_magnetic_lasso_oversize_is_typed_unavailable_without_line_fallback():
    image = QImage(20, 20, QImage.Format.Format_RGBA8888)
    image.fill(0)

    with pytest.raises(MagneticLassoPathUnavailable) as captured:
        MagneticLassoSession.begin(
            image,
            QPointF(1, 1),
            budget=MagneticLassoBudget(max_image_pixels=100),
        )

    assert (
        captured.value.unavailable.code
        is MagneticLassoUnavailableCode.MEMORY_BUDGET_EXCEEDED
    )
