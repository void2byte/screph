"""Resizable CV sections keep event wrappers and deferred geometry owner-scoped."""
from PySide6.QtCore import QCoreApplication, QEvent, QSize
from PySide6.QtGui import QStandardItem
from PySide6.QtWidgets import QWidget
from shiboken6 import delete, isValid

from screen_selector.cv.panel.resizable_stage import UserResizableStage


class _Content(QWidget):
    hint_height = 220

    def minimumSizeHint(self):
        return QSize(100, self.hint_height)


def _stage(qtbot, *, stage_type=UserResizableStage):
    owner = QWidget()
    qtbot.addWidget(owner)
    content = _Content()
    stage = stage_type(content, minimum_content_height=100, maximum_content_height=400,
                       follow_content_minimum=True, parent=owner)
    return stage, content, owner


def test_filter_rejects_foreign_and_deleted_event_wrappers_without_native_type_call(qtbot):
    stage, content, _owner = _stage(qtbot)

    class ForeignItem(QStandardItem):
        def type(self):
            raise AssertionError("A foreign wrapper must not dispatch native event.type()")

    assert stage.eventFilter(content, ForeignItem()) is False
    expired = QEvent(QEvent.Type.LayoutRequest)
    delete(expired)
    assert stage.eventFilter(content, expired) is False


def test_valid_layout_events_still_update_minimum_and_preserve_user_height(qtbot):
    stage, content, _owner = _stage(qtbot)
    qtbot.waitUntil(lambda: stage.required_content_height() == 220)
    stage.set_content_height(300)
    content.hint_height = 350
    QCoreApplication.sendEvent(content, QEvent(QEvent.Type.LayoutRequest))
    qtbot.waitUntil(lambda: stage.required_content_height() == 350)
    assert stage.preferred_content_height() == 300
    assert stage.height() == 350 + stage.HANDLE_HEIGHT
    content.hint_height = 180
    QCoreApplication.sendEvent(content, QEvent(QEvent.Type.Resize))
    qtbot.waitUntil(lambda: stage.required_content_height() == 180)
    assert stage.height() == 300 + stage.HANDLE_HEIGHT


def test_pending_geometry_callback_is_cancelled_with_stage_owner(qtbot):
    called = []

    class RecordingStage(UserResizableStage):
        def _sync_content_minimum_height(self):
            called.append(isValid(self))
            super()._sync_content_minimum_height()

    stage, _content, _owner = _stage(qtbot, stage_type=RecordingStage)
    # Constructor has queued the minimum read. Destroy the native owner before
    # entering the event loop, while its Python wrapper is deliberately retained.
    delete(stage)
    QCoreApplication.processEvents()
    assert called == []


def test_pending_geometry_read_does_not_dereference_deleted_content(qtbot):
    stage, content, _owner = _stage(qtbot)
    delete(content)
    QCoreApplication.processEvents()
    assert isValid(stage)
    assert stage.required_content_height() == 100
    assert stage.eventFilter(content, QEvent(QEvent.Type.LayoutRequest)) is False
