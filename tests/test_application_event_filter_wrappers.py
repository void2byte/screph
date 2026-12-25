from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QStandardItem
from PySide6.QtWidgets import QWidget, QWidgetItem


_APPLICATION_FILTERS = (
    ("application_plugins.view_adjustments", "ViewAdjustments"),
    ("gui.theme", "_ControlWidthGuard"),
    ("gui.theme", "_TitlebarAutoApplier"),
    ("application_test_lab.live_session", "BorrowedWindows"),
    ("application_test_lab.guided_tour.canvas_project", "CanvasProjectChapter"),
    ("application_test_lab.guided_tour.datasets_panel", "DatasetPanelChapter"),
    ("application_test_lab.guided_tour.video_import", "_VideoImportDialogFilter"),
    ("gui.feedback.application_controls", "FeedbackApplicationControls"),
    ("gui.feedback.header_controls", "FeedbackHeaderBinding"),
    ("screen_selector.cv.methods.core.model_preloader", "_Ticket"),
    ("screen_selector.cv.methods.core.params_editor", "MethodParamsEditor"),
    # Quit and last-window Close for every module go through this one barrier.
    ("ui_common.application_shutdown", "ApplicationShutdownBarrier"),
    ("ui_common.context_picker.picker", "ContextPicker"),
    ("ui_common.context_picker.region", "RegionPicker"),
    ("ui_common.close_on_outside_click", "CloseOnOutsideClickFilter"),
    ("ui_common.icon_motion", "_IconMotionManager"),
    (
        "automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.test_window.event_logger_window",
        "EventLoggerWindow",
    ),
)


class _ForeignItem(QStandardItem):
    def type(self):
        raise AssertionError("event filters must not call QStandardItem.type()")


@pytest.mark.parametrize(("module_name", "class_name"), _APPLICATION_FILTERS)
def test_application_event_filters_ignore_foreign_qt_wrappers(module_name, class_name):
    filter_type = getattr(import_module(module_name), class_name)
    filter_instance = SimpleNamespace(_closed=False) if class_name == "BorrowedWindows" else object()

    # Each filter must reject the borrowed wrapper before inspecting either
    # the receiver or event through Qt's native API.
    assert filter_type.eventFilter(filter_instance, object(), _ForeignItem()) is False


@pytest.mark.parametrize(("module_name", "class_name"), _APPLICATION_FILTERS)
def test_application_event_filters_reject_non_qobject_watched_items(
    module_name, class_name, qapp
):
    filter_type = getattr(import_module(module_name), class_name)
    filter_instance = SimpleNamespace(_closed=False) if class_name == "BorrowedWindows" else object()
    widget = QWidget()
    watched_items = (QStandardItem(), QWidgetItem(widget))
    event = QEvent(QEvent.Type.Show)

    for watched in watched_items:
        assert not isinstance(watched, QObject)
        assert filter_type.eventFilter(filter_instance, watched, event) is False

    widget.deleteLater()


@pytest.mark.parametrize(("module_name", "class_name"), _APPLICATION_FILTERS)
def test_application_event_filters_reject_foreign_event_for_qobject(
    module_name, class_name
):
    filter_type = getattr(import_module(module_name), class_name)
    filter_instance = SimpleNamespace(_closed=False) if class_name == "BorrowedWindows" else object()

    assert filter_type.eventFilter(filter_instance, QObject(), _ForeignItem()) is False
