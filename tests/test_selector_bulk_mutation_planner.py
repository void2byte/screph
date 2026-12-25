from screen_selector.selector.application.bulk_mutation_planner import (
    BulkMutationPlanner,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)


def test_bulk_mutation_planner_preserves_order_and_groups_typed_refs():
    plan = BulkMutationPlanner().plan(
        (
            SelectionSubject.feature("feature-1"),
            SelectionSubject.element("element-1"),
            SelectionSubject.feature("feature-1"),
        ),
        available_ids={
            SelectionSubjectKind.ELEMENT: {"element-1"},
            SelectionSubjectKind.FEATURE: {"feature-1"},
        },
    )

    assert plan.can_apply
    assert plan.subjects == (
        SelectionSubject.feature("feature-1"),
        SelectionSubject.element("element-1"),
    )
    assert plan.element_ids == ("element-1",)
    assert plan.feature_ids == ("feature-1",)


def test_bulk_mutation_planner_rejects_stale_refs_before_apply():
    plan = BulkMutationPlanner().plan(
        (SelectionSubject.element("missing"),),
        available_ids={
            SelectionSubjectKind.ELEMENT: set(),
            SelectionSubjectKind.FEATURE: set(),
        },
    )

    assert not plan.can_apply
    assert plan.conflicts == ("missing:element:missing",)


def test_bulk_mutation_planner_rejects_operation_blockers_before_apply():
    subject = SelectionSubject.feature("locked-feature")
    plan = BulkMutationPlanner().plan(
        (subject,),
        available_ids={
            SelectionSubjectKind.ELEMENT: set(),
            SelectionSubjectKind.FEATURE: {subject.id},
        },
        blocked_subjects={subject: "delete_guard_rejected"},
    )

    assert not plan.can_apply
    assert plan.conflicts == (
        "blocked:feature:locked-feature:delete_guard_rejected",
    )
