from types import SimpleNamespace

from screen_selector.cv.auto_tune.ui import (
    _auto_tune_request_key,
    _selection_guard_allows_apply,
)
from screen_selector.shared.selection_context import SelectionContextToken


def _panel(token: SelectionContextToken):
    return SimpleNamespace(
        mw=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                selection_subject=SimpleNamespace(id=token.element_id)
            )
        ),
        current_selection_context_token=lambda: token,
    )


def test_auto_tune_guard_rejects_same_element_after_geometry_change():
    original = SelectionContextToken(
        project_ref="project",
        element_id="area-1",
        geometry_revision=1,
        source_revision=2,
    )
    panel = _panel(original)
    guard = original.stable_key
    assert _selection_guard_allows_apply(panel, "area-1", guard)

    changed = SelectionContextToken.from_value(
        {**original.to_dict(), "geometry_revision": 2}
    )
    panel.current_selection_context_token = lambda: changed
    assert not _selection_guard_allows_apply(panel, "area-1", guard)


def test_auto_tune_request_key_changes_with_source_revision():
    first = SelectionContextToken(element_id="area", source_revision=1)
    second = SelectionContextToken(element_id="area", source_revision=2)
    first_key = _auto_tune_request_key(_panel(first), "area")
    second_key = _auto_tune_request_key(_panel(second), "area")
    assert first_key != second_key
