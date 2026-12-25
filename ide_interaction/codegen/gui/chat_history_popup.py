"""Dismissible Code chat history; the conversation controller owns selection."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QMenu, QWidgetAction

from ui_common.agent_chat.history_panel import ChatHistoryPanel


class CodegenChatHistoryPopup(QMenu):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("codegenChatHistoryPopup")
        self.panel = ChatHistoryPanel(self, collapsible=False)
        self.panel.setObjectName("codegenChatHistoryPanel")
        metrics = self.panel.fontMetrics()
        self.panel.setMinimumSize(metrics.horizontalAdvance("M" * 32),
                                  metrics.lineSpacing() * 18)
        action = QWidgetAction(self)
        action.setDefaultWidget(self.panel)
        self.addAction(action)
        self.aboutToShow.connect(self._focus_search)
        self.panel.conversation_selected.connect(self.hide)
        self.panel.new_requested.connect(self.hide)

    def _focus_search(self):
        self.panel.search.selectAll()
        QTimer.singleShot(0, self.panel.search, lambda: self.panel.search.setFocus(
            Qt.FocusReason.PopupFocusReason))
