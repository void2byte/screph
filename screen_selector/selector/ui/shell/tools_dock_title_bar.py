"""Tools dock title and contextual demonstration entry on one row."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QDockWidget, QHBoxLayout, QLabel, QStyle, QToolButton, QWidget

from application_test_lab.context_help import DemoHelpButton


class ToolsDockTitleBar(QWidget):
    def __init__(self, dock: QDockWidget, *, settings_manager) -> None:
        super().__init__(dock)
        self._dock = dock
        self.setObjectName("tools_dock_title_bar")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 1, 6, 1)
        layout.setSpacing(4)

        self._title = QLabel(dock.windowTitle(), self)
        self._title.setObjectName("tools_dock_title")
        self._title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self._title)
        layout.addStretch(1)

        self.demo_help_button = DemoHelpButton("canvas", settings_manager, self)
        layout.addWidget(self.demo_help_button)

        self._float_button = QToolButton(self)
        self._float_button.setObjectName("tools_dock_float_button")
        self._float_button.setAutoRaise(True)
        self._float_button.clicked.connect(self._toggle_floating)
        layout.addWidget(self._float_button)

        dock.windowTitleChanged.connect(self._title.setText)
        dock.featuresChanged.connect(self._sync_features)
        dock.topLevelChanged.connect(self._sync_floating)
        self._sync_features()
        self._sync_floating()

    def _sync_features(self, *_args: object) -> None:
        self._float_button.setVisible(
            bool(self._dock.features() & QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        )

    def _sync_floating(self, *_args: object) -> None:
        floating = self._dock.isFloating()
        icon = (
            QStyle.StandardPixmap.SP_TitleBarNormalButton
            if floating else QStyle.StandardPixmap.SP_TitleBarMaxButton
        )
        self._float_button.setIcon(self.style().standardIcon(icon))
        text = self.tr("Закрепить панель") if floating else self.tr("Открепить панель")
        self._float_button.setToolTip(text)
        self._float_button.setAccessibleName(text)

    def _toggle_floating(self) -> None:
        if self._dock.features() & QDockWidget.DockWidgetFeature.DockWidgetFloatable:
            self._dock.setFloating(not self._dock.isFloating())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.LanguageChange, QEvent.Type.StyleChange):
            self._sync_floating()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        event.ignore()
