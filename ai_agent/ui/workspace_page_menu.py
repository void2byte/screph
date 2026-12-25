"""Secondary workspace pages stay reachable without crowding the chat tabs."""
from PySide6.QtCore import QSize
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QAbstractButton, QStyle, QStyleOptionTabWidgetFrame, QTabWidget, QVBoxLayout, QWidget, QWidgetAction,
)

from ui_common.agent_chat.controls import ChatMenuButton
from ui_common.icons import themed_icon


class WorkspaceTabs(QTabWidget):
    """Only the visible page constrains the size of the chat workspace."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self.updateGeometry)

    def _page_size(self, *, minimum):
        page = self.currentWidget()
        if page is None:
            return super().minimumSizeHint() if minimum else super().sizeHint()
        size = page.minimumSizeHint() if minimum else page.sizeHint()
        size = size.expandedTo(page.minimumSize())
        bar = self.tabBar().minimumSizeHint() if minimum else self.tabBar().sizeHint()
        contents = QSize(max(size.width(), bar.width()), size.height() + bar.height())
        option = QStyleOptionTabWidgetFrame()
        self.initStyleOption(option)
        return self.style().sizeFromContents(QStyle.ContentsType.CT_TabWidget, option, contents, self)

    def minimumSizeHint(self):
        return self._page_size(minimum=True)

    def sizeHint(self):
        return self._page_size(minimum=False)


class WorkspacePageMenu(ChatMenuButton):
    def __init__(self, tabs, pages, information, parent=None):
        super().__init__(parent, glyph="more")
        self.setObjectName("agentWorkspaceDetails")
        self.tabs = tabs
        self._pages = []
        group = QActionGroup(self)
        group.setExclusive(True)
        for page, glyph in pages:
            action = self.menu().addAction(themed_icon(glyph), "")
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, target=page: tabs.setCurrentWidget(target))
            group.addAction(action)
            self._pages.append((page, action))
        self.menu().addSeparator()
        info = QWidget(self.menu())
        row = QVBoxLayout(info)
        row.setContentsMargins(12, 8, 12, 8)
        for label in information:
            label.setWordWrap(True)
            row.addWidget(label)
        item = QWidgetAction(self.menu())
        item.setDefaultWidget(info)
        self.menu().addAction(item)
        self._captions = []
        self.menu().aboutToShow.connect(self._sync_pages)
        tabs.currentChanged.connect(self._sync_pages)
        self.retranslate_ui()
        self._sync_pages()

    def add_caption(self, source):
        """A label or a button of the header as an item of this menu, for a header that has no room for it."""
        action = QAction(self.menu())
        if not self._captions:
            self._after_captions = self.menu().insertSeparator(self.menu().actions()[0])
        self.menu().insertAction(self._after_captions, action)
        if isinstance(source, QAbstractButton):
            action.triggered.connect(source.click)
        else:
            action.setEnabled(False)
        self._captions.append((action, source))
        return action

    def _sync_captions(self):
        for action, source in self._captions:
            if isinstance(source, QAbstractButton):
                action.setText(source.text())
                action.setEnabled(source.isEnabled())
            else:
                action.setText(source.accessibleName())

    def _sync_pages(self, *_):
        self._sync_captions()
        current = self.tabs.currentWidget()
        for page, action in self._pages:
            index = self.tabs.indexOf(page)
            self.tabs.setTabVisible(index, current is page)
            action.setChecked(current is page)

    def retranslate_ui(self):
        self.set_label(self.tr("Другие разделы и сведения о диалоге"))
        for page, action in self._pages:
            action.setText(self.tabs.tabText(self.tabs.indexOf(page)))
