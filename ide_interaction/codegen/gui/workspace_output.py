"""Screph's output controls, built with standard Qt widgets.

The footer remains reachable when the output area is closed. The dock belongs
to the center host, so resizing it never covers the project or agent sidebar.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDockWidget, QHBoxLayout, QLabel, QMainWindow, QStyle, QTabWidget,
    QToolBar, QToolButton, QWidget,
)


class WorkspaceOutputDock(QDockWidget):
    def __init__(self, host: QMainWindow, pages: QTabWidget, editor: QWidget):
        super().__init__(host)
        self._host = host
        self._pages = pages
        self._editor = editor
        self._maximized = False
        self._restored_height = 0
        self.setObjectName("codegenRuntimeConsoleDock")
        self.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.setWidget(pages)
        pages.tabBar().hide()
        host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self)

        header = QWidget(self)
        row = QHBoxLayout(header)
        row.setContentsMargins(6, 2, 2, 2)
        row.setSpacing(2)
        self._title = QLabel(header)
        row.addWidget(self._title, 1)
        self.maximize_button = QToolButton(header)
        self.maximize_button.setObjectName("codegenOutputMaximize")
        self.maximize_button.setAutoRaise(True)
        self.maximize_button.clicked.connect(self.toggle_maximized)
        row.addWidget(self.maximize_button)
        self.close_button = QToolButton(header)
        self.close_button.setObjectName("codegenOutputClose")
        self.close_button.setAutoRaise(True)
        self.close_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton))
        self.close_button.clicked.connect(self.close)
        row.addWidget(self.close_button)
        self.setTitleBarWidget(header)

        self.footer = QToolBar(host)
        self.footer.setObjectName("codegenOutputSelector")
        self.footer.setMovable(False)
        self.footer.setFloatable(False)
        self.footer.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        host.addToolBar(Qt.ToolBarArea.BottomToolBarArea, self.footer)
        self.output_actions: list[QAction] = []
        self._page_actions: dict[QWidget, QAction] = {}
        pages.currentChanged.connect(self._sync_actions)
        self.visibilityChanged.connect(self._visibility_changed)
        self.retranslate_ui()

    def toggle_page(self, index: int) -> None:
        if not (0 <= index < self._pages.count() and self._pages.isTabVisible(index)
                and self._pages.isTabEnabled(index)):
            return
        if index == self._pages.currentIndex() and not self.isHidden():
            self.close()
            return
        self._pages.setCurrentIndex(index)
        self.show()
        self.raise_()
        self._sync_actions()

    def refresh_pages(self) -> None:
        """Project the current owner tabs, including mounted plugin pages."""
        pages = [self._pages.widget(index) for index in range(self._pages.count())]
        for page in set(self._page_actions).difference(pages):
            action = self._page_actions.pop(page)
            self.footer.removeAction(action)
            self._host.removeAction(action)
            action.deleteLater()
        for page in pages:
            if page not in self._page_actions:
                action = QAction(self)
                action.setCheckable(True)
                # Resolve by widget identity: removal can shift later indices.
                action.triggered.connect(lambda _checked=False, target=page:
                                         self.toggle_page(self._pages.indexOf(target)))
                self._host.addAction(action)
                self._page_actions[page] = action
        self.output_actions = [self._page_actions[page] for page in pages]
        for index, action in enumerate(self.output_actions):
            action.setObjectName(f"codegenOutputPage{index}")
            title = self._pages.tabText(index)
            shortcut = f"Alt+{index + 1}" if index < 9 else ""
            action.setShortcut(shortcut)
            action.setText(f"{index + 1} {title}")
            action.setToolTip(f"{title} ({shortcut})" if shortcut else title)
            action.setVisible(self._pages.isTabVisible(index))
            action.setEnabled(self._pages.isTabEnabled(index))
            # addAction also moves an existing action to the current end.
            self.footer.addAction(action)
        self._sync_actions()

    def normal_height(self) -> int:
        return self._restored_height if self._maximized else self.height()

    def toggle_maximized(self) -> None:
        if self._maximized:
            self._restore_editor()
        else:
            self._restored_height = self.height()
            self._maximized = True
            self._editor.hide()
        self._update_maximize_button()

    def _restore_editor(self) -> None:
        if not self._maximized:
            return
        self._maximized = False
        self._editor.show()
        self._host.resizeDocks([self], [self._restored_height], Qt.Orientation.Vertical)
        self._update_maximize_button()

    def closeEvent(self, event) -> None:
        self._restore_editor()
        super().closeEvent(event)

    def _visibility_changed(self, _visible: bool) -> None:
        # Parent-window hide is not a user request to change panel state.
        if self.isHidden():
            self._restore_editor()
        self._sync_actions()

    def _sync_actions(self, *_args) -> None:
        current = self._pages.currentIndex()
        for index, action in enumerate(self.output_actions):
            action.setChecked(index == current and not self.isHidden())
        self._title.setText(self._pages.tabText(current))

    def _update_maximize_button(self) -> None:
        label = self.tr("Восстановить размер панели") if self._maximized else self.tr("Развернуть панель")
        icon = QStyle.StandardPixmap.SP_TitleBarNormalButton if self._maximized else QStyle.StandardPixmap.SP_TitleBarMaxButton
        self.maximize_button.setToolTip(label)
        self.maximize_button.setAccessibleName(label)
        self.maximize_button.setIcon(self.style().standardIcon(icon))

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Вывод и инструменты"))
        self.setAccessibleName(self.windowTitle())
        self.footer.setWindowTitle(self.tr("Нижние инструменты"))
        self.footer.setAccessibleName(self.footer.windowTitle())
        self.close_button.setToolTip(self.tr("Скрыть панель"))
        self.close_button.setAccessibleName(self.close_button.toolTip())
        self.refresh_pages()
        self._update_maximize_button()
        self._sync_actions()
