"""Canonical replacement must reach the selected result cards without reselection."""
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.info_panel.controllers.inspector_actions.tree import refresh_dataset_areas


@pytest.mark.parametrize("subject_kind", ["element", "feature", "edge", None])
def test_background_result_refresh_preserves_subject_and_editors(subject_kind):
    current = ScreenElement(0, 0, 20, 20, id="roi")
    view = SimpleNamespace(
        _details_subject_kind=subject_kind,
        dataset_areas=SimpleNamespace(set_objects=Mock()),
        update_image_series_display=Mock(),
        element_properties=Mock(),
    )
    cards = [{"entry_ref": {"cv_run_id": "new-run"}, "outputs": []}]
    controller = SimpleNamespace(
        view=view, current_selected_element_id="roi",
        selection_manager=SimpleNamespace(elements={"roi": current}),
        main_window=SimpleNamespace(canvas_controller=SimpleNamespace(
            visible_features_map=lambda: {}, hidden_feature_ids=set())),
        _edges_map=lambda: {}, _hidden_element_ids_for_tree=lambda: set(),
        _build_image_series_cards=Mock(return_value=cards),
    )
    refresh_dataset_areas(controller)
    if subject_kind == "element":
        controller._build_image_series_cards.assert_called_once_with(current)
        view.update_image_series_display.assert_called_once_with(cards)
    else:
        controller._build_image_series_cards.assert_not_called()
        view.update_image_series_display.assert_not_called()
    assert view.element_properties.mock_calls == []
    assert view._details_subject_kind == subject_kind
