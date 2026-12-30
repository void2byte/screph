"""Dispatch application-wide widget events only to interested UI observers.

Each native application filter crosses into Python for every event, including
the destruction of every child of a closed window. Share one such crossing.
Quit admission, modal guards and temporary input grabs remain independent.
"""
from __future__ import annotations

from weakref import ref

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid


class _WidgetEvents(QObject):
    def __init__(self, app: QApplication):
        super().__init__(app)
        self._observers: dict[QEvent.Type, dict[int, ref]] = {}
        self._connections = {}
        # Use the application's own installation path, including the Linux
        # widget boundary that keeps WebEngine's native objects out of PySide.
        app.installEventFilter(self)

    def install(self, observer: QObject, kinds: tuple[QEvent.Type, ...]) -> None:
        key = id(observer)
        self.remove(key)
        owner = ref(self)

        def destroyed(*_):
            dispatcher = owner()
            if dispatcher is not None and isValid(dispatcher):
                dispatcher.remove(key, destroyed=True)

        self._connections[key] = observer.destroyed.connect(destroyed)
        # A weakref with a callback is unique to this installation. A plain
        # ref can be reused if a callback re-registers an observer mid-event.
        target = ref(observer, destroyed)
        for kind in kinds:
            self._observers.setdefault(kind, {})[key] = target

    def remove(self, key: int, *, destroyed: bool = False) -> None:
        connection = self._connections.pop(key, None)
        if connection is None:
            return
        if not destroyed:
            QObject.disconnect(connection)
        for group in self._observers.values():
            group.pop(key, None)

    def eventFilter(self, watched, event):
        # Foreign wrappers can reach an application filter during destruction.
        # A key may reach the focus window before the focused widget.
        if not isinstance(watched, (QWidget, QWindow)) or not isinstance(event, QEvent) or not isValid(event):
            return False
        group = self._observers.get(event.type())
        if not group or not isValid(watched):
            return False
        # Match Qt's newest-first order and consumption. An earlier callback
        # can close a window, remove a later observer or install a new one.
        for key, target in reversed(tuple(group.items())):
            observer = target()
            if observer is None or group.get(key) is not target or not isValid(observer):
                continue
            if observer.eventFilter(watched, event) or not isValid(watched):
                return True
        return False


def watch_widget_events(app: QApplication, observer: QObject, *kinds: QEvent.Type) -> None:
    """Subscribe a UI filter for its lifetime, replacing a prior subscription."""
    dispatcher = getattr(app, "_screph_widget_events", None)
    if dispatcher is None:
        dispatcher = _WidgetEvents(app)
        app._screph_widget_events = dispatcher
    dispatcher.install(observer, kinds)


def unwatch_widget_events(app: QApplication, observer: QObject) -> None:
    dispatcher = getattr(app, "_screph_widget_events", None)
    if dispatcher is not None:
        dispatcher.remove(id(observer))
