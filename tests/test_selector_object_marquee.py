from dataclasses import replace

from screen_selector.selector.application.object_marquee import (
    ObjectMarqueeContextToken,
    ObjectMarqueeSession,
    SelectionBounds,
    SelectionCandidate,
)
from screen_selector.selector.domain.geometry import GeometryBounds, GeometryKind, GeometryV1
from screen_selector.selector.domain.selection_subject import SelectionSubject


_CONTEXT = ObjectMarqueeContextToken(
    pane_id="primary",
    presentation_id="source",
    presentation_revision=0,
    material_revision=0,
    applied_pipeline_revision=0,
    source_token="source@1",
    source_revision=1,
    context_revision=1,
    project_generation=1,
    interaction_revision=1,
)


def _candidate(subject, bounds, geometry=None):
    if geometry is None:
        geometry = GeometryV1.rect(
            GeometryBounds(*bounds.as_rect()),
            source_revision=_CONTEXT.source_token,
        )
    return SelectionCandidate(subject, bounds, geometry)


def _candidates():
    return (
        _candidate(
            SelectionSubject.element("element-1"),
            SelectionBounds(10, 10, 40, 40),
        ),
        _candidate(
            SelectionSubject.feature("feature-1"),
            SelectionBounds(60, 60, 80, 80),
        ),
    )


def test_marquee_containment_is_independent_of_drag_direction():
    forward = ObjectMarqueeSession(
        start=(0, 0),
        candidates=_candidates(),
        context_token=_CONTEXT,
    ).update((70, 70))
    reverse = ObjectMarqueeSession(
        start=(70, 70),
        candidates=_candidates(),
        context_token=_CONTEXT,
    ).update((0, 0))

    assert forward.bounds == reverse.bounds
    assert forward.matched == reverse.matched
    assert forward.result == reverse.result
    assert forward.result == (SelectionSubject.element("element-1"),)


def test_marquee_add_and_subtract_build_one_final_selection_value():
    existing = (SelectionSubject.element("element-1"),)
    add = ObjectMarqueeSession(
        start=(50, 50),
        candidates=_candidates(),
        context_token=_CONTEXT,
        existing_selection=existing,
        operation="add",
    )

    assert add.update((90, 90)).result == (
        SelectionSubject.element("element-1"),
        SelectionSubject.feature("feature-1"),
    )

    subtract = ObjectMarqueeSession(
        start=(50, 50),
        candidates=_candidates(),
        context_token=_CONTEXT,
        existing_selection=add.preview.result,
        operation="subtract",
    )
    assert subtract.update((90, 90)).result == (
        SelectionSubject.element("element-1"),
    )


def test_marquee_index_handles_oversized_candidate_without_false_match():
    subject = SelectionSubject.element("large")
    session = ObjectMarqueeSession(
        start=(20, 20),
        candidates=(
            _candidate(
                subject,
                SelectionBounds(0, 0, 1_000_000, 1_000_000),
            ),
        ),
        context_token=_CONTEXT,
    )

    assert session.update((10, 10)).result == ()


def test_marquee_excludes_partially_intersected_precise_geometry():
    subject = SelectionSubject.element("triangle")
    triangle = GeometryV1(
        GeometryKind.POLYGON,
        points=((0, 0), (100, 0), (0, 100)),
        source_revision=_CONTEXT.source_token,
    )
    session = ObjectMarqueeSession(
        start=(100, 100),
        candidates=(
            SelectionCandidate(
                subject,
                SelectionBounds(0, 0, 100, 100),
                triangle,
            ),
        ),
        context_token=_CONTEXT,
    )

    assert session.update((90, 90)).result == ()


def test_marquee_preview_reports_broad_and_exact_evaluation_counts():
    session = ObjectMarqueeSession(
        start=(0, 0),
        candidates=(
            _candidate(
                SelectionSubject.element("near"),
                SelectionBounds(10, 10, 20, 20),
            ),
            _candidate(
                SelectionSubject.element("far"),
                SelectionBounds(1000, 1000, 1020, 1020),
            ),
        ),
        context_token=_CONTEXT,
    )

    preview = session.update((50, 50))

    assert preview.source_count == 2
    assert preview.candidate_count == 1
    assert preview.exact_count == 1
    assert preview.evaluation_duration_ns >= 0


def test_marquee_commit_fence_covers_context_candidates_and_selection():
    existing = (SelectionSubject.element("selected-before"),)
    session = ObjectMarqueeSession(
        start=(0, 0),
        candidates=_candidates(),
        context_token=_CONTEXT,
        existing_selection=existing,
    )

    assert session.matches_current_state(
        context_token=_CONTEXT,
        candidates=_candidates(),
        existing_selection=existing,
    )
    assert not session.matches_current_state(
        context_token=replace(_CONTEXT, presentation_revision=2),
        candidates=_candidates(),
        existing_selection=existing,
    )
    changed_candidates = (
        *_candidates(),
        _candidate(
            SelectionSubject.element("new"),
            SelectionBounds(100, 100, 120, 120),
        ),
    )
    assert not session.matches_current_state(
        context_token=_CONTEXT,
        candidates=changed_candidates,
        existing_selection=existing,
    )
    assert not session.matches_current_state(
        context_token=_CONTEXT,
        candidates=_candidates(),
        existing_selection=(),
    )


def test_marquee_keeps_visible_candidate_with_persisted_source_token():
    persisted_bounds = SelectionBounds(10, 10, 20, 20)
    persisted = SelectionCandidate(
        SelectionSubject.element("persisted"),
        persisted_bounds,
        GeometryV1.rect(
            GeometryBounds(*persisted_bounds.as_rect()),
            source_revision="persisted-image-sha256",
        ),
    )
    session = ObjectMarqueeSession(
        start=(0, 0),
        candidates=(*_candidates(), persisted),
        context_token=_CONTEXT,
    )

    preview = session.update((100, 100))

    assert SelectionSubject.element("persisted") in preview.result
    assert preview.source_count == 3


def test_marquee_compares_each_frame_with_gesture_not_with_other_frames():
    candidates = (
        _candidate(
            SelectionSubject.element("inside-a"),
            SelectionBounds(10, 10, 20, 20),
        ),
        _candidate(
            SelectionSubject.element("inside-b"),
            SelectionBounds(30, 10, 40, 20),
        ),
        _candidate(
            SelectionSubject.element("crossed"),
            SelectionBounds(45, 10, 60, 20),
        ),
        _candidate(
            SelectionSubject.element("outside"),
            SelectionBounds(70, 10, 80, 20),
        ),
    )

    preview = ObjectMarqueeSession(
        start=(0, 0),
        candidates=candidates,
        context_token=_CONTEXT,
    ).update((50, 50))

    assert preview.result == (
        SelectionSubject.element("inside-a"),
        SelectionSubject.element("inside-b"),
    )
