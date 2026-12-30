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

    def tabInserted(self, index):
        super().tabInserted(index)
        self.sync_bar()

    def sync_bar(self):
        """One page needs no bar: the chat stands alone until another page is opened."""
        self.tabBar().setVisible(sum(self.isTabVisible(index) for index in range(self.count())) > 1)
        self.updateGeometry()

    def _page_size(self, *, minimum):
        page = self.currentWidget()
        if page is None:
            return super().minimumSizeHint() if minimum else super().sizeHint()
        size = page.minimumSizeHint() if minimum else page.sizeHint()
        size = size.expandedTo(page.minimumSize())
        bar = self.tabBar()
        bar = QSize(0, 0) if bar.isHidden() else bar.minimumSizeHint() if minimum else bar.sizeHint()
        contents = QSize(max(size.width(), bar.width()), size.height() + bar.height())
        option = QStyleOptionTabWidgetFrame()
        self.initStyleOption(option)
        return self.style().sizeFromContents(QStyle.ContentsType.CT_TabWidget, option, contents, self)

    def minimumSizeHint(self):
        return self._page_size(minimum=True)

    def sizeHint(self):
        return self._page_size(minimum=False)


class WorkspacePageMenu(ChatMenuButton):
    def __init__(self, tabs, pages, information, parent=None, *, journal=()):
        """``journal``: pages about the work done; one item opens them together, each with its tab."""
        super().__init__(parent, glyph="more")
        self.setObjectName("agentWorkspaceDetails")
        self.tabs = tabs
        self._pages = []
        self._journal = tuple(journal)
        self._read_last = self._journal[0] if self._journal else None
        group = QActionGroup(self)
        group.setExclusive(True)
        self.journal_action = None
        if self._journal:
            self.journal_action = self.menu().addAction(themed_icon("timer"), "")
            self.journal_action.setCheckable(True)
            self.journal_action.triggered.connect(lambda: tabs.setCurrentWidget(self._read_last))
            group.addAction(self.journal_action)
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
        # First of all: while the tab of the current page is hidden, Qt goes over to any other one shown.
        self.tabs.setTabVisible(self.tabs.currentIndex(), True)
        for page, action in self._pages:
            index = self.tabs.indexOf(page)
            self.tabs.setTabVisible(index, current is page)
            action.setChecked(current is page)
        reads = current in self._journal
        for page in self._journal:
            self.tabs.setTabVisible(self.tabs.indexOf(page), reads)
        if self.journal_action is not None:
            self.journal_action.setChecked(reads)
            self._read_last = current if reads else self._read_last
        self.tabs.sync_bar()

    def retranslate_ui(self):
        self.set_label(self.tr("Другие разделы и сведения о диалоге"))
        if self.journal_action is not None:
            self.journal_action.setText(self.tr("Журнал"))
        for page, action in self._pages:
            action.setText(self.tabs.tabText(self.tabs.indexOf(page)))
