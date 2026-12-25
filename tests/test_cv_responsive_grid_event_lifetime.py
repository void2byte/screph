"""Borrowed events and queued reflow must not outlive native grid objects."""
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import delete, isValid

from screen_selector.cv.panel.responsive_grid import ResponsiveWidgetGrid


@pytest.fixture
def grid(qapp):
    result = ResponsiveWidgetGrid([QLabel("First"), QLabel("Second")])
    yield result
    if isValid(result):
        delete(result)


def test_filter_rejects_foreign_and_deleted_wrappers_before_native_access(grid):
    class ForeignEvent:
        def type(self):
            raise AssertionError("Foreign event must not be dereferenced")

    child = grid._widgets[0]
    assert grid.eventFilter(child, ForeignEvent()) is False
    assert grid.eventFilter(QObject(), QEvent(QEvent.Type.FontChange)) is False
    event = QEvent(QEvent.Type.FontChange)
    delete(event)
    assert grid.eventFilter(child, event) is False
    receiver = QWidget()
    delete(receiver)
    assert grid.eventFilter(receiver, QEvent(QEvent.Type.FontChange)) is False
    assert not grid._reflow.isActive()


@pytest.mark.parametrize("event_type", (
    QEvent.Type.ShowToParent, QEvent.Type.HideToParent,
    QEvent.Type.LayoutRequest, QEvent.Type.FontChange,
))
def test_live_child_events_still_schedule_reflow(grid, event_type):
    assert grid.eventFilter(grid._widgets[0], QEvent(event_type)) is False
    assert grid._reflow.isActive()


def test_unrelated_receiver_and_teardown_events_do_not_schedule(grid):
    unrelated = QWidget()
    try:
        assert grid.eventFilter(unrelated, QEvent(QEvent.Type.FontChange)) is False
        for event_type in (QEvent.Type.Destroy, QEvent.Type.DeferredDelete):
            assert grid.eventFilter(grid._widgets[0], QEvent(event_type)) is False
        assert not grid._reflow.isActive()
    finally:
        delete(unrelated)


def test_queued_reflow_drops_deleted_child_and_keeps_live_geometry(grid, qtbot):
    first, remaining = grid._widgets
    grid.show()
    grid.eventFilter(first, QEvent(QEvent.Type.FontChange))
    delete(first)
    qtbot.waitUntil(lambda: not grid._reflow.isActive())
    assert grid._widgets == (remaining,)
    assert grid.grid_layout.indexOf(remaining) == 0
    assert remaining.isVisible()
    assert remaining.width() > 0


def test_pending_reflow_and_partial_owner_teardown_are_safe(grid):
    child = grid._widgets[0]
    grid.eventFilter(child, QEvent(QEvent.Type.FontChange))
    timer = grid._reflow
    delete(timer)
    assert grid.eventFilter(child, QEvent(QEvent.Type.FontChange)) is False
    delete(grid)
    assert grid.eventFilter(child, QEvent(QEvent.Type.FontChange)) is False
    grid._relayout()
    QCoreApplication.processEvents()


def test_deleting_grid_cancels_its_pending_reflow(grid):
    receiver = QWidget()
    timer = grid._reflow
    grid.eventFilter(grid._widgets[0], QEvent(QEvent.Type.FontChange))
    assert timer.isActive()
    delete(grid)
    try:
        assert not isValid(timer)
        assert grid.eventFilter(receiver, QEvent(QEvent.Type.FontChange)) is False
        QCoreApplication.processEvents()
    finally:
        delete(receiver)
