from types import SimpleNamespace

import numpy as np

from screen_selector.cv.auto_tune.ui import (
    _selected_roi_available,
    prepare_tuning_images,
)
from screen_selector.cv.utils.roi import get_selected_roi
from screen_selector.cv.utils.source_image_guard import require_real_source_image
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject


class _SelectionManager:
    def __init__(self, element):
        self.selected_element_id = element.id
        self._element = element

    def get_element_by_id(self, element_id):
        if element_id == self._element.id:
            return self._element
        return None


def test_get_selected_roi_reports_geometry_only_selection_area():
    area = mark_as_selection_area(ScreenElement(0, 0, 100, 100, id="1"))
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            selection_manager=_SelectionManager(area),
            canvas_controller=SimpleNamespace(selection_subject=SelectionSubject.element(area.id)),
            canvas_view=SimpleNamespace(base_pixmap=None),
        )
    )

    roi, rect = get_selected_roi(panel)

    assert roi is None
    assert rect is None
    assert panel.last_roi_error["code"] == "selection_area_geometry_only"


class _CheckBox:
    def __init__(self, checked=False):
        self._checked = checked

    def isChecked(self):
        return self._checked


def test_auto_tune_does_not_reuse_stale_roi_for_geometry_only_area():
    area = mark_as_selection_area(ScreenElement(0, 0, 100, 100, id="1"))
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            selection_manager=_SelectionManager(area),
            canvas_controller=SimpleNamespace(selection_subject=SelectionSubject.element(area.id)),
            canvas_view=SimpleNamespace(base_pixmap=None),
        ),
        apply_to_full_image_chk=_CheckBox(False),
        last_roi=np.zeros((4, 4, 3), dtype=np.uint8),
    )

    analysis_image, request_image, context_image = prepare_tuning_images(panel)

    assert _selected_roi_available(panel) is False
    assert analysis_image is None
    assert request_image is None
    assert context_image is None
    assert panel.last_roi_error["code"] == "selection_area_geometry_only"


def test_source_image_guard_uses_canvas_controller_source_contract():
    element = ScreenElement(0, 0, 100, 100, id="1")
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            selection_manager=_SelectionManager(element),
            canvas_controller=SimpleNamespace(has_source_image=lambda: False),
            canvas_view=SimpleNamespace(base_pixmap=SimpleNamespace(isNull=lambda: False)),
        )
    )

    result = require_real_source_image(
        panel,
        operation="unit_guard",
        check_selected_area=False,
    )

    assert result.ok is False
    assert result.code == "source_image_missing"
    assert panel.last_source_image_error["operation"] == "unit_guard"


def test_source_image_guard_blocks_geometry_only_selection_area_before_pixmap():
    area = mark_as_selection_area(ScreenElement(0, 0, 100, 100, id="1"))
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            selection_manager=_SelectionManager(area),
            canvas_controller=SimpleNamespace(selection_subject=SelectionSubject.element(area.id)),
            canvas_view=SimpleNamespace(base_pixmap=SimpleNamespace(isNull=lambda: False)),
        )
    )

    result = require_real_source_image(panel, operation="unit_area_guard")

    assert result.ok is False
    assert result.code == "selection_area_geometry_only"
