"""Compact feedback entry points in existing window and dock chrome."""

from __future__ import annotations

import weakref
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QDockWidget, QHBoxLayout, QLabel, QMainWindow,
    QMenuBar, QStyle, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from ui_common.icons import themed_icon
from ui_common.widget_events import watch_widget_events


def _alive(widget: QWidget | None) -> bool:
    return widget is not None and isValid(widget)


class _FeedbackButton(QToolButton):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("feedbackQuickButton")
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.setIcon(themed_icon("assistant"))
        icon_size = self.style().pixelMetric(QStyle.PixelMetric.PM_SmallIconSize, None, self)
        self.setIconSize(QSize(icon_size, icon_size))
        self._retranslate_ui()

    def _retranslate_ui(self) -> None:
        label = self.tr("Выбрать объекты для Агента или поддержки")
        self.setToolTip(label)
        self.setAccessibleName(label)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()
        elif event.type() == QEvent.Type.StyleChange:
            icon_size = self.style().pixelMetric(QStyle.PixelMetric.PM_SmallIconSize, None, self)
            self.setIconSize(QSize(icon_size, icon_size))


class _NativeDockHeader(QWidget):
    """Dock title row with the native title actions retained in the same row."""

    def __init__(self, dock: QDockWidget):
        super().__init__(dock)
        self.setObjectName("feedbackDockTitleBar")
        self._dock = dock
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(5, 1, 3, 1)
        self._layout.setSpacing(2)
        self.title = QLabel(dock.windowTitle(), self)
        self.title.setObjectName("feedbackDockTitle")
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._layout.addWidget(self.title, 1)
        self.feedback_button = _FeedbackButton(self)
        self._layout.addWidget(self.feedback_button)
        self.float_button = QToolButton(self)
        self.float_button.setObjectName("feedbackDockFloatButton")
        self.float_button.setAutoRaise(True)
        self.float_button.clicked.connect(self._toggle_floating)
        self._layout.addWidget(self.float_button)
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("feedbackDockCloseButton")
        self.close_button.setAutoRaise(True)
        self.close_button.clicked.connect(dock.close)
        self._layout.addWidget(self.close_button)
        dock.windowTitleChanged.connect(self.title.setText)
        dock.featuresChanged.connect(self._sync_features)
        dock.topLevelChanged.connect(self._sync_floating)
        self._sync_features()
        self._sync_floating()
        self._sync_style()

    def _sync_features(self, *_args: object) -> None:
        features = self._dock.features()
        self.float_button.setVisible(bool(features & QDockWidget.DockWidgetFeature.DockWidgetFloatable))
        self.close_button.setVisible(bool(features & QDockWidget.DockWidgetFeature.DockWidgetClosable))
        vertical = bool(features & QDockWidget.DockWidgetFeature.DockWidgetVerticalTitleBar)
        self._layout.setDirection(
            QBoxLayout.Direction.TopToBottom if vertical else QBoxLayout.Direction.LeftToRight
        )
        self.title.setVisible(not vertical)

    def _sync_floating(self, *_args: object) -> None:
        icon = (QStyle.StandardPixmap.SP_TitleBarNormalButton if self._dock.isFloating()
                else QStyle.StandardPixmap.SP_TitleBarMaxButton)
        self.float_button.setIcon(self.style().standardIcon(icon))
        self._retranslate_ui()

    def _sync_style(self) -> None:
        self.close_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton))
        self._sync_floating()

    def _retranslate_ui(self) -> None:
        label = self.tr("Закрепить панель") if self._dock.isFloating() else self.tr("Открепить панель")
        self.float_button.setToolTip(label)
        self.float_button.setAccessibleName(label)
        label = self.tr("Закрыть панель")
        self.close_button.setToolTip(label)
        self.close_button.setAccessibleName(label)

    def _toggle_floating(self) -> None:
        if self._dock.features() & QDockWidget.DockWidgetFeature.DockWidgetFloatable:
            self._dock.setFloating(not self._dock.isFloating())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()
        elif event.type() == QEvent.Type.StyleChange:
            self._sync_style()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        event.ignore()


class FeedbackHeaderBinding(QObject):
    """Observe one window subtree and decorate each dock exactly once."""

    def __init__(self, window: QMainWindow, callback: Callable[[QWidget], object],
                 header_host: QWidget | QHBoxLayout | None = None):
        super().__init__(window)
        self.window = window
        self.callback = callback
        self.header_host = header_host
        self._refresh_pending = False
        self._dock_bars: dict[int, tuple[weakref.ReferenceType[QDockWidget],
                                         weakref.ReferenceType[QWidget]]] = {}
        self._main_host: weakref.ReferenceType[QWidget] | None = None
        self._main_button: weakref.ReferenceType[_FeedbackButton] | None = None
        app = QApplication.instance()
        if isinstance(app, QApplication):
            watch_widget_events(app, self, QEvent.Type.Show)
        self.refresh()

    def _descends_from_window(self, obj: QObject) -> bool:
        if not isValid(self.window):
            return False
        for _ in range(128):
            if obj is self.window:
                return True
            obj = obj.parent()
            if obj is None:
                return False
        return False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # ChildAdded also arrives during native widget construction. Walking
        # parents then can cache an incomplete Shiboken wrapper (for example,
        # QAbstractScrollArea instead of QHeaderView) in an unrelated window.
        # Initial refresh covers existing chrome; Show covers later additions
        # once construction has finished, including nested and floating docks.
        if not isinstance(event, QEvent) or not isinstance(watched, QObject):
            return False
        if event.type() == QEvent.Type.Show:
            if self._descends_from_window(watched):
                self._schedule_refresh()
        return False

    def _schedule_refresh(self) -> None:
        if self._refresh_pending:
            return
        self._refresh_pending = True
        binding_ref = weakref.ref(self)

        def refresh_if_alive():
            binding = binding_ref()
            if binding is not None and isValid(binding):
                binding._refresh_pending = False
                binding.refresh()

        QTimer.singleShot(0, refresh_if_alive)

    def refresh(self) -> None:
        if not _alive(self.window):
            return
        self._dock_bars = {key: entry for key, entry in self._dock_bars.items()
                           if _alive(entry[0]()) and _alive(entry[1]())}
        self._install_window_button()
        for dock in self.window.findChildren(QDockWidget):
            if _alive(dock):
                self._install_dock_button(dock)

    def _activated(self, target_ref: weakref.ReferenceType[QWidget]) -> None:
        target = target_ref()
        if _alive(target):
            self.callback(target)

    def _connect(self, button: _FeedbackButton, target: QWidget) -> None:
        target_ref = weakref.ref(target)
        button.clicked.connect(lambda _checked=False: self._activated(target_ref))

    def _install_window_button(self) -> None:
        explicit = self.header_host
        if explicit is None:
            explicit = getattr(self.window, "feedback_header_host", None)
        if isinstance(explicit, QHBoxLayout):
            self._install_row_button(explicit)
            return
        if isinstance(explicit, (QMenuBar, QTabWidget)):
            self._install_corner_button(explicit)
            return
        if isinstance(explicit, QToolBar):
            self._install_toolbar_button(explicit)
            return
        menu = self.window.menuWidget()
        if isinstance(menu, QMenuBar):
            self._install_corner_button(menu)
            return
        toolbars = [toolbar for toolbar in self.window.findChildren(QToolBar)
                    if toolbar.parentWidget() is self.window
                    and self.window.toolBarArea(toolbar) == Qt.ToolBarArea.TopToolBarArea]
        if toolbars:
            self._install_toolbar_button(toolbars[0])
            return
        central = self.window.centralWidget()
        if isinstance(central, QTabWidget):
            self._install_corner_button(central)
            return
        if not _alive(central) or not isinstance(central.layout(), QVBoxLayout):
            return
        first = central.layout().itemAt(0)
        header = first.layout() if first is not None else None
        if not isinstance(header, QHBoxLayout):
            return
        self._install_row_button(header)

    def _install_toolbar_button(self, toolbar: QToolBar) -> None:
        if (self._main_host is not None and self._main_host() is toolbar
                and self._main_button is not None and _alive(self._main_button())):
            return
        button = _FeedbackButton(toolbar)
        self._connect(button, self.window)
        toolbar.addWidget(button)
        self._main_host = weakref.ref(toolbar)
        self._main_button = weakref.ref(button)

    def _install_row_button(self, header: QHBoxLayout) -> None:
        parent = header.parentWidget()
        if not _alive(parent):
            return
        if (self._main_host is not None and self._main_host() is parent
                and self._main_button is not None and _alive(self._main_button())):
            return
        button = _FeedbackButton(parent)
        self._connect(button, self.window)
        header.addWidget(button)
        self._main_host = weakref.ref(parent)
        self._main_button = weakref.ref(button)

    def _install_corner_button(self, host: QMenuBar | QTabWidget) -> None:
        corner = host.cornerWidget(Qt.Corner.TopRightCorner)
        if _alive(corner) and corner.objectName() == "feedbackHeaderCorner":
            return
        container = QWidget(host)
        container.setObjectName("feedbackHeaderCorner")
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        if _alive(corner):
            row.addWidget(corner)
        button = _FeedbackButton(container)
        self._connect(button, self.window)
        row.addWidget(button)
        host.setCornerWidget(container, Qt.Corner.TopRightCorner)
        # A wrapper created after the host is shown starts explicitly hidden.
        # Show it so its layout owns the reparented controls immediately,
        # including across normal/maximized transitions.
        container.show()
        self._main_host = weakref.ref(host)
        self._main_button = weakref.ref(button)

    def _install_dock_button(self, dock: QDockWidget) -> None:
        bar = dock.titleBarWidget()
        entry = self._dock_bars.get(id(dock))
        if entry is not None and entry[0]() is dock and entry[1]() is bar and _alive(bar):
            return
        if not _alive(bar):
            bar = _NativeDockHeader(dock)
            dock.setTitleBarWidget(bar)
            button = bar.feedback_button
        else:
            layout = bar.layout()
            if not isinstance(layout, QHBoxLayout):
                return  # Unknown custom title bar: preserve its controls and layout.
            button = _FeedbackButton(bar)
            layout.insertWidget(max(0, layout.count() - 1), button)
        self._connect(button, dock)
        self._dock_bars[id(dock)] = (weakref.ref(dock), weakref.ref(bar))


def install_feedback_header(
    window: QMainWindow, callback: Callable[[QWidget], object],
    *, header_host: QWidget | QHBoxLayout | None = None,
) -> FeedbackHeaderBinding:
    """Install or update the quick feedback action for a main window and its docks."""
    if not isinstance(window, QMainWindow) or not callable(callback):
        raise TypeError("A QMainWindow and feedback callback are required")
    existing = getattr(window, "_feedback_header_binding", None)
    if existing is not None and isValid(existing):
        existing.callback = callback
        if header_host is not None:
            existing.header_host = header_host
        existing.refresh()
        return existing
    binding = FeedbackHeaderBinding(window, callback, header_host)
    window._feedback_header_binding = binding
    return binding
