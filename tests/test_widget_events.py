"""Application observers share a native filter without sharing a lifetime."""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent, QStandardItem, QWindow
from PySide6.QtWidgets import QWidget
from shiboken6 import delete

from ui_common.widget_events import unwatch_widget_events, watch_widget_events


class _Observer(QObject):
    def __init__(self, owner, callback):
        super().__init__(owner)
        self.callback = callback

    def eventFilter(self, watched, event):
        return self.callback(watched, event)


def test_dispatch_filters_by_type_and_stops_at_first_consumer(qapp, qtbot):
    widget = QWidget()
    qtbot.addWidget(widget)
    calls = []
    kind = QEvent.Type(QEvent.registerEventType())
    first = _Observer(widget, lambda *_: calls.append("first"))
    second = _Observer(widget, lambda *_: calls.append("second") or True)
    last = _Observer(widget, lambda *_: calls.append("last"))
    for observer in (first, second, last, last):
        watch_widget_events(qapp, observer, kind)

    qapp.sendEvent(widget, QEvent(QEvent.Type.User))
    assert not calls
    qapp.sendEvent(widget, QEvent(kind))
    assert calls == ["last", "second"]
    unwatch_widget_events(qapp, second)
    qapp.sendEvent(widget, QEvent(kind))
    assert calls == ["last", "second", "last", "first"]


def test_observers_can_be_replaced_or_destroyed_during_dispatch(qapp, qtbot):
    widget = QWidget()
    qtbot.addWidget(widget)
    calls = []
    kind = QEvent.Type(QEvent.registerEventType())
    owner = QObject(widget)
    replaced = _Observer(widget, lambda *_: calls.append("replaced"))
    retired = _Observer(owner, lambda *_: calls.append("retired"))

    def change_observers(*_):
        calls.append("change")
        delete(owner)
        watch_widget_events(qapp, replaced, kind)
        unwatch_widget_events(qapp, replacing)

    replacing = _Observer(widget, change_observers)
    for observer in (replaced, retired, replacing):
        watch_widget_events(qapp, observer, kind)
    qapp.sendEvent(widget, QEvent(kind))
    assert calls == ["change"]
    qapp.sendEvent(widget, QEvent(kind))
    assert calls == ["change", "replaced"]


def test_dispatch_accepts_window_keys_and_ignores_foreign_wrappers(qapp):
    window = QWindow()
    keys = []
    observer = _Observer(window, lambda _, event: keys.append(event.key()) or True)
    watch_widget_events(qapp, observer, QEvent.Type.KeyPress)
    try:
        dispatch = qapp._screph_widget_events
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert not dispatch.eventFilter(QStandardItem(), key)
        assert not dispatch.eventFilter(window, QStandardItem())
        assert qapp.sendEvent(window, key)
        assert keys == [Qt.Key.Key_Z]
    finally:
        delete(window)
