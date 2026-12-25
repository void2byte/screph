"""The top-level tabs of the right panel: the properties of objects and the chat with agents."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QDockWidget, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

from ui_common.icons import themed_icon

INFORMATION, CHAT = "information", "chat"
_TABS = (INFORMATION, CHAT)


class ChatPlace(QWidget):
    """Where the owner of the chat puts its widget; without it the tab says where the chat is or why it is not."""

    return_requested = Signal()
    shown = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("selectorChatPlace")
        self._failure = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._away = QWidget(self)
        away = QVBoxLayout(self._away)
        away.addStretch(1)
        self._label = QLabel(self._away)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        away.addWidget(self._label)
        self.return_button = QPushButton(self._away)
        self.return_button.setObjectName("selectorChatReturn")
        self.return_button.clicked.connect(self.return_requested)
        away.addWidget(self.return_button, 0, Qt.AlignmentFlag.AlignHCenter)
        away.addStretch(1)
        layout.addWidget(self._away)
        self._away.hide()  # until its owner has made the chat, there is nothing to say about it
        self._retranslate_ui()

    def hold(self, chat: QWidget) -> None:
        self.layout().addWidget(chat)
        self._away.hide()
        chat.show()

    def release(self) -> None:
        """The owner has taken the chat away."""
        self.set_failure(None)
        self._away.show()

    def set_failure(self, reason: str | None) -> None:
        """Why the chat has not opened; None when nothing is wrong with it."""
        self._failure = reason
        self._away.setVisible(self.layout().count() == 1)
        self._retranslate_ui()

    def keyPressEvent(self, event) -> None:
        event.accept()  # The main window would take Esc or Delete from the chat for a drawing on the Canvas.

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not event.spontaneous():
            self.shown.emit()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()

    def _retranslate_ui(self) -> None:
        failed = self._failure is not None
        self._label.setText(self.tr("Чат не открылся: {reason}").format(reason=self._failure) if failed
                            else self.tr("Чат открыт отдельным окном"))
        self.return_button.setText(self.tr("Повторить") if failed else self.tr("Вернуть сюда"))


class _Pages(QStackedWidget):
    """The properties alone set the smallest size of the panel: the chat takes the width it is given."""

    def sizeHint(self) -> QSize:
        return self.widget(0).sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.widget(0).minimumSizeHint()


class InfoDockTabs(QWidget):
    """The title of the panel is its row of tabs, so they take no height from the content."""

    chat_requested = Signal()  # the person wants the chat in this panel
    chat_shown = Signal()  # its tab has come on the screen, maybe with the whole panel

    def __init__(self, dock: QDockWidget, information: QWidget) -> None:
        super().__init__(dock)
        self._dock = dock
        self.setObjectName("info_dock_tabs")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 6, 0)
        layout.setSpacing(4)
        self.bar = QTabBar(self)
        self.bar.setObjectName("info_dock_tab_bar")
        self.bar.setDocumentMode(True)
        self.bar.setDrawBase(False)
        self.bar.setExpanding(False)
        self.bar.setUsesScrollButtons(False)  # in the narrowest panel the names are shortened, not hidden
        self.bar.setElideMode(Qt.TextElideMode.ElideRight)
        for _name in _TABS:
            self.bar.addTab("")
        layout.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addStretch(1)
        self._float_button = self._button("info_dock_float_button")
        self._float_button.clicked.connect(self._toggle_floating)
        self._close_button = self._button("info_dock_close_button")
        self._close_button.clicked.connect(dock.close)

        self.pages = _Pages(dock)
        page = QWidget(self.pages)
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.addWidget(information)
        self.chat_place = ChatPlace(self.pages)
        self.pages.addWidget(page)
        self.pages.addWidget(self.chat_place)
        dock.setWidget(self.pages)
        dock.setTitleBarWidget(self)
        dock.setProperty("closeKeepsBackgroundTasks", True)  # a floating panel is only hidden

        self.bar.currentChanged.connect(self._changed)
        self.bar.tabBarClicked.connect(self._clicked)
        self.chat_place.return_requested.connect(self.chat_requested)
        self.chat_place.shown.connect(self.chat_shown)
        dock.windowTitleChanged.connect(self._name_tabs)
        dock.featuresChanged.connect(self._sync_features)
        dock.topLevelChanged.connect(self._sync_floating)
        self._retranslate_ui()
        self._sync_features()

    def _button(self, name: str) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName(name)
        button.setAutoRaise(True)
        self.layout().addWidget(button)
        return button

    def current(self) -> str:
        return _TABS[self.bar.currentIndex()]

    def title(self) -> str:
        return self.bar.tabText(self.bar.currentIndex())

    def set_current(self, name: str) -> None:
        self.bar.setCurrentIndex(_TABS.index(name))

    def show_information(self) -> None:
        """For commands that lead the person to the properties of an object."""
        self._show(INFORMATION)

    def show_chat(self) -> None:
        self._show(CHAT)

    def _show(self, name: str) -> None:
        self.set_current(name)
        self._dock.show()
        self._dock.raise_()

    def chat_on_screen(self) -> bool:
        """False also behind another panel of the same area and in a minimized program."""
        return not (self._dock.parentWidget().isMinimized() or self.chat_place.visibleRegion().isEmpty())

    def _changed(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        if _TABS[index] == CHAT and self.chat_place.isVisible():
            self.chat_requested.emit()

    def _clicked(self, index: int) -> None:
        if index == self.bar.currentIndex() and _TABS[index] == CHAT:
            self.chat_requested.emit()

    def _sync_features(self, *_args: object) -> None:
        features = self._dock.features()
        self._float_button.setVisible(bool(features & QDockWidget.DockWidgetFeature.DockWidgetFloatable))
        self._close_button.setVisible(bool(features & QDockWidget.DockWidgetFeature.DockWidgetClosable))

    def _sync_floating(self, *_args: object) -> None:
        floating = self._dock.isFloating()
        for button, glyph, text in (
            (self._float_button, "panel_right" if floating else "compact-window",
             self.tr("Закрепить панель") if floating else self.tr("Открепить панель")),
            (self._close_button, "compact-close", self.tr("Скрыть панель")),
        ):
            button.setIcon(themed_icon(glyph))
            button.setToolTip(text)
            button.setAccessibleName(text)

    def _toggle_floating(self) -> None:
        self._dock.setFloating(not self._dock.isFloating())

    def _name_tabs(self, *_args: object) -> None:
        self.bar.setTabText(_TABS.index(INFORMATION), self._dock.windowTitle())
        self.bar.setTabText(_TABS.index(CHAT), self.tr("Чат"))

    def _retranslate_ui(self) -> None:
        self.bar.setAccessibleName(self.tr("Вкладки правой панели"))
        self._name_tabs()
        self._sync_floating()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.ignore()  # QDockWidget drags the panel by the free part of its title.

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        event.ignore()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        event.ignore()
