from screen_selector.selector.application.selection_state import (
    SelectorSelectionState,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)


def test_selection_set_is_ordered_typed_and_tracks_anchor():
    state = SelectorSelectionState()
    first = SelectionSubject.element("element-1")
    second = SelectionSubject.feature("feature-1")

    assert state.replace_selection_set([first, second, first]) is True
    assert state.selection_set == (first, second)
    assert state.anchor == second

    assert state.toggle(first) is True
    assert state.selection_set == (second,)
    assert state.ids(SelectionSubjectKind.FEATURE) == ["feature-1"]


def test_active_selection_and_selection_set_have_independent_lifetimes():
    state = SelectorSelectionState()
    active = SelectionSubject.edge("edge-1")
    selected = SelectionSubject.element("element-1")

    state.set_active(active)
    state.replace_selection_set([selected])
    state.prune(lambda _subject: False)

    assert state.active == active
    assert state.selection_set == ()
    assert state.anchor.is_none
