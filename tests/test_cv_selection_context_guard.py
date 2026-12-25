from types import SimpleNamespace

import numpy as np

from screen_selector.cv.panel.elements import add_elements
from screen_selector.cv.panel.actions import save_segments_to_results
from screen_selector.cv.utils.selection_context_guard import (
    require_current_selection_context,
)


def test_selection_context_guard_allows_current_result():
    panel = SimpleNamespace(_selection_context_status="current")

    assert require_current_selection_context(
        panel,
        operation="unit_test",
    ) is True


def test_selection_context_guard_reports_stale_result():
    panel = SimpleNamespace(
        _selection_context_status="stale",
        _selection_context_stale_reason="geometry_changed",
    )

    assert require_current_selection_context(
        panel,
        operation="export_svg",
    ) is False
    assert panel.last_selection_context_error == {
        "code": "selection_context_not_current",
        "status": "stale",
        "reason": "geometry_changed",
        "operation": "export_svg",
        "message": (
            "Рамка или источник изображения изменились. "
            "Повторно запустите CV перед использованием результата."
        ),
    }


def test_add_elements_does_not_use_contours_from_stale_roi():
    added = []
    panel = SimpleNamespace(
        _selection_context_status="stale",
        _selection_context_stale_reason="geometry_changed",
        last_contours=[np.array([[[0, 0]], [[4, 0]], [[4, 4]]], dtype=np.int32)],
        last_roi_rect=SimpleNamespace(x=lambda: 50, y=lambda: 60),
        mw=SimpleNamespace(
            selection_manager=SimpleNamespace(
                add_element=lambda element: added.append(element)
            )
        ),
    )

    add_elements(panel)

    assert added == []


def test_selected_segments_are_not_extracted_from_stale_result():
    extracted = []
    panel = SimpleNamespace(
        _selection_context_status="stale",
        _selection_context_stale_reason="geometry_changed",
        apply_to_full_image_chk=SimpleNamespace(isChecked=lambda: True),
        is_segment_click_mode=lambda: True,
        _segment_extractor=SimpleNamespace(
            extract_multiple_segments=lambda indices: extracted.extend(indices)
        ),
    )

    save_segments_to_results(panel)

    assert extracted == []
