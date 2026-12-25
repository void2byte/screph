"""Compact capture dock title bar with a timeline visibility control."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QDockWidget, QHBoxLayout, QLabel, QStyle, QToolButton, QWidget


class CaptureDockTitleBar(QWidget):
    """Present dock controls without taking space from the dock content."""

    timeline_visibility_changed = Signal(bool)

    def __init__(self, dock: QDockWidget, *, timeline_visible: bool = True) -> None:
        super().__init__(dock)
        self._dock = dock
        self.setObjectName("capture_dock_title_bar")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 1, 6, 1)
        layout.setSpacing(4)

        self._title = QLabel(dock.windowTitle(), self)
        self._title.setObjectName("capture_dock_title")
        self._title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self._title)
        layout.addStretch(1)

        self._timeline_button = QToolButton(self)
        self._timeline_button.setObjectName("capture_timeline_visibility_button")
        self._timeline_button.setAutoRaise(True)
        self._timeline_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._timeline_button.setCheckable(True)
        self._timeline_button.setChecked(bool(timeline_visible))
        self.setFocusProxy(self._timeline_button)
        self._timeline_button.toggled.connect(self.timeline_visibility_changed)
        self._timeline_button.toggled.connect(self._sync_timeline_text)
        layout.addWidget(self._timeline_button)

        self._float_button = QToolButton(self)
        self._float_button.setObjectName("capture_dock_float_button")
        self._float_button.setAutoRaise(True)
        self._float_button.clicked.connect(self._toggle_floating)
        layout.addWidget(self._float_button)

        dock.windowTitleChanged.connect(self._title.setText)
        dock.featuresChanged.connect(self._sync_features)
        dock.topLevelChanged.connect(self._sync_floating)
        self._retranslate_ui()
        self._sync_features()
        self._sync_floating()

    def timeline_visible(self) -> bool:
        return self._timeline_button.isChecked()

    def set_timeline_visible(self, visible: bool) -> None:
        """Synchronize with the actual timeline without emitting a user request."""
        with QSignalBlocker(self._timeline_button):
            self._timeline_button.setChecked(bool(visible))
        self._sync_timeline_text()

    def _sync_timeline_text(self) -> None:
        if self.timeline_visible():
            text = self.tr("Свернуть таймлайн")
            arrow = Qt.ArrowType.UpArrow
        else:
            text = self.tr("Развернуть таймлайн")
            arrow = Qt.ArrowType.DownArrow
        self._timeline_button.setArrowType(arrow)
        self._timeline_button.setToolTip(text)
        self._timeline_button.setAccessibleName(text)

    def _sync_features(self, *_args: object) -> None:
        features = self._dock.features()
        self._float_button.setVisible(
            bool(features & QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        )

    def _sync_floating(self, *_args: object) -> None:
        floating = self._dock.isFloating()
        icon = (
            QStyle.StandardPixmap.SP_TitleBarNormalButton
            if floating
            else QStyle.StandardPixmap.SP_TitleBarMaxButton
        )
        self._float_button.setIcon(self.style().standardIcon(icon))
        text = self.tr("Закрепить панель") if floating else self.tr("Открепить панель")
        self._float_button.setToolTip(text)
        self._float_button.setAccessibleName(text)

    def _toggle_floating(self) -> None:
        if self._dock.features() & QDockWidget.DockWidgetFeature.DockWidgetFloatable:
            self._dock.setFloating(not self._dock.isFloating())

    def _retranslate_ui(self) -> None:
        self._sync_timeline_text()
        self._sync_floating()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()
        elif event.type() == QEvent.Type.StyleChange:
            self._sync_floating()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.ignore()  # Let QDockWidget handle dragging the title bar.

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        event.ignore()  # Preserve QDockWidget's double-click float/dock action.
