"""Scope Linux UI observers to Widgets and the application.

PySide 6.6 resolves an unwrapped QObject with typeid() before consulting its
QMetaObject. QtWebEngine has native non-widget QObjects built without RTTI;
an app-global Python event filter therefore crashes before Python type guards
run (PYSIDE-3409). Discover Widgets at style polish, without periodic scans.
"""

from __future__ import annotations

import sys
from weakref import ref

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid


_BRIDGE_NAME = "_screph_widget_application_observers"


class _WidgetEventBridge(QObject):
    def __init__(self, application: "WidgetScopedApplication", widget: QWidget):
        super().__init__(widget)
        self.setObjectName(_BRIDGE_NAME)
        self._application = ref(application)
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        application = self._application()
        return bool(
            application is not None and isValid(application)
            and application._dispatch_observers(watched, event)
        )


class WidgetScopedApplication(QApplication):
    """Keep the observer API, with an explicit Widgets/application boundary.

Observers receive QWidget events and events addressed to this application,
including Quit/ApplicationDeactivate. QTimer, QQuickItem, QWindow and other
non-widget receivers are deliberately outside this UI-observer contract.
Widget-local filters retain Qt's normal local installation ordering.
"""

    def __init__(self, argv):
        super().__init__(argv)
        self._observers: list[ref] = []
        # Qt owns bridges through widget parents. Retain Python virtual
        # implementations, never their widgets, until native destruction.
        self._bridges: dict[int, _WidgetEventBridge] = {}
        from .icons import install_icon_style

        install_icon_style(self)

    def _live_observers(self):
        self._observers[:] = [
            item for item in self._observers
            if item() is not None and isValid(item())
        ]
        return tuple(self._observers)

    def installEventFilter(self, observer):  # noqa: N802 - Qt API
        if not isinstance(observer, QObject) or not isValid(observer):
            raise TypeError("A live QObject event filter is required")
        self._observers[:] = [
            item for item in self._live_observers() if item() is not observer
        ]
        self._observers.append(ref(observer))

    def removeEventFilter(self, observer):  # noqa: N802 - Qt API
        self._observers[:] = [
            item for item in self._live_observers() if item() is not observer
        ]

    def _dispatch_observers(self, watched, event):
        for item in reversed(self._live_observers()):
            observer = item()
            # A preceding callback may remove or destroy another observer.
            if (observer is not None and isValid(observer)
                    and item in self._observers
                    and observer.eventFilter(watched, event)):
                return True
        return False

    def event(self, event):
        # QApplication can dispatch during its native constructor.
        if hasattr(self, "_observers") and self._dispatch_observers(self, event):
            return True
        return super().event(event)

    def _observe_widget(self, widget):
        if widget.findChild(
            QObject, _BRIDGE_NAME, Qt.FindChildOption.FindDirectChildrenOnly,
        ) is not None:
            return
        bridge = _WidgetEventBridge(self, widget)
        key = id(bridge)
        self._bridges[key] = bridge
        application_ref = ref(self)

        def forget_bridge(_destroyed=None):
            application = application_ref()
            if application is not None:
                application._bridges.pop(key, None)

        bridge.destroyed.connect(forget_bridge)

    def _widget_polished(self, widget):
        # Initial QEvent.Polish is already dispatching when style.polish is
        # called. Expose that lifecycle phase explicitly, rather than synthesize
        # a second Qt event or lose pre-show sizing work.
        for item in reversed(self._live_observers()):
            observer = item()
            if observer is not None and isValid(observer) and item in self._observers:
                callback = getattr(observer, "widget_polished", None)
                if callable(callback):
                    callback(widget)


def register_polished_widget(widget: QWidget) -> None:
    application = QApplication.instance()
    if isinstance(application, WidgetScopedApplication):
        application._observe_widget(widget)
        application._widget_polished(widget)


def create_application(argv) -> QApplication:
    """Preserve the existing native behavior on other platforms."""
    if sys.platform == "linux":
        return WidgetScopedApplication(argv)
    return QApplication(argv)
