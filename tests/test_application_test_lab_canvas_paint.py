"""Canvas visible latency requires completed Paint on both real surfaces."""

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget

from application_test_lab.journeys.canvas_paint_observer import CanvasPaintObserver


def _visible_surfaces(qtbot, qapp):
    view = QWidget()
    view.resize(240, 160)
    overlay = QWidget(view)
    overlay.setGeometry(view.rect())
    view._interaction_overlay = overlay
    qtbot.addWidget(view)
    view.show()
    overlay.show()
    qapp.processEvents()  # Drain the initial show before observing a gesture.
    return view, overlay


def test_canvas_paint_observer_waits_for_both_surfaces_and_latest_paint(qtbot, qapp):
    view, overlay = _visible_surfaces(qtbot, qapp)
    observer = CanvasPaintObserver(view)
    try:
        started = observer.arm()
        observer.eventFilter(view, QEvent(QEvent.Type.Paint))
        stale_revision = observer._revision
        observer.eventFilter(view, QEvent(QEvent.Type.Paint))
        observer._confirm(stale_revision)
        observer.dispatch_finished()
        qtbot.wait(0)
        assert not observer.done  # A Canvas Paint alone does not finish the gesture.

        observer.eventFilter(overlay, QEvent(QEvent.Type.Paint))
        qtbot.wait(0)
        assert not observer.done  # The pre-dispatch view Paint is obsolete.
        observer.eventFilter(view, QEvent(QEvent.Type.Paint))
        qtbot.waitUntil(lambda: observer.done, timeout=1000)
        assert observer.failure == ""
        assert observer.elapsed_ms is not None and observer.elapsed_ms >= 0
        assert observer._started == started
    finally:
        observer.close()


def test_canvas_paint_observer_rejects_view_paint_before_click_dispatch(qtbot, qapp):
    view, overlay = _visible_surfaces(qtbot, qapp)
    observer = CanvasPaintObserver(view)
    try:
        observer.arm()
        observer.eventFilter(view, QEvent(QEvent.Type.Paint))
        observer.eventFilter(overlay, QEvent(QEvent.Type.Paint))
        observer.dispatch_finished()
        qtbot.wait(0)
        assert not observer.done
        observer.eventFilter(view, QEvent(QEvent.Type.Paint))
        qtbot.waitUntil(lambda: observer.done, timeout=1000)
        assert observer.elapsed_ms is not None
        assert observer.failure == ""
    finally:
        observer.close()


def test_canvas_paint_observer_measures_real_queued_paint_and_removes_filters(qtbot, qapp):
    view, overlay = _visible_surfaces(qtbot, qapp)
    observer = CanvasPaintObserver(view)
    observer.arm()
    view.update()
    overlay.update()
    observer.dispatch_finished()
    try:
        assert observer.elapsed_ms is None  # update() has only scheduled Paint.
        qtbot.waitUntil(lambda: observer.done, timeout=1000)
        assert observer.elapsed_ms is not None
        assert observer.failure == ""
    finally:
        observer.close()
    revision = observer._revision
    view.update()
    overlay.update()
    qapp.processEvents()
    assert observer._revision == revision


def test_canvas_paint_observer_reports_missing_paint_and_hidden_overlay(qtbot, qapp):
    view, overlay = _visible_surfaces(qtbot, qapp)
    observer = CanvasPaintObserver(view, timeout_seconds=0.03)
    try:
        observer.arm()
        observer.eventFilter(view, QEvent(QEvent.Type.Paint))
        observer.dispatch_finished()
        qtbot.waitUntil(lambda: observer.done, timeout=1000)
        assert observer.elapsed_ms is None
        assert "interaction_overlay" in observer.failure
    finally:
        observer.close()

    overlay.hide()
    with pytest.raises(RuntimeError, match="visible"):
        CanvasPaintObserver(view)
