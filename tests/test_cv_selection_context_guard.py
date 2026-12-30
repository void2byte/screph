from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QMessageBox, QWidget
from shiboken6 import isValid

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


def _stale_panel(qtbot):
    # These actions open a real modeless warning owned by the CV panel.
    panel = QWidget()
    qtbot.addWidget(panel)
    panel._selection_context_status = "stale"
    panel._selection_context_stale_reason = "geometry_changed"
    return panel


def _acknowledge_stale_warning(panel):
    (warning,) = panel.findChildren(QMessageBox)
    assert warning.isVisible()
    assert warning.icon() == QMessageBox.Icon.Warning
    assert warning.text() == panel.last_selection_context_error["message"]
    warning.button(QMessageBox.StandardButton.Ok).click()
    assert not panel._non_blocking_dialogs
    # Deliver only this dialog's WA_DeleteOnClose event before leaving the test.
    QCoreApplication.sendPostedEvents(warning, QEvent.Type.DeferredDelete)
    assert not isValid(warning)


def test_add_elements_does_not_use_contours_from_stale_roi(qtbot):
    added = []
    panel = _stale_panel(qtbot)
    panel.last_contours = [np.array([[[0, 0]], [[4, 0]], [[4, 4]]], dtype=np.int32)]
    panel.last_roi_rect = SimpleNamespace(x=lambda: 50, y=lambda: 60)
    panel.mw = SimpleNamespace(selection_manager=SimpleNamespace(add_element=added.append))

    add_elements(panel)

    _acknowledge_stale_warning(panel)
    assert added == []


def test_selected_segments_are_not_extracted_from_stale_result(qtbot):
    extracted = []
    panel = _stale_panel(qtbot)
    panel.apply_to_full_image_chk = SimpleNamespace(isChecked=lambda: True)
    panel.is_segment_click_mode = lambda: True
    panel._segment_extractor = SimpleNamespace(extract_multiple_segments=extracted.extend)

    save_segments_to_results(panel)

    _acknowledge_stale_warning(panel)
    assert extracted == []
