"""Local draft commands shared by embedded and standalone support composers."""

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QAction


class FeedbackDraftActions(QObject):
    def __init__(self, menu, workspace):
        super().__init__(menu)
        self.save_action = QAction(self)
        self.save_action.setObjectName("feedbackSaveDraftAction")
        self.save_action.triggered.connect(workspace.save)
        self.clear_action = QAction(self)
        self.clear_action.setObjectName("feedbackClearDraftAction")
        self.clear_action.triggered.connect(workspace.clear_draft)
        menu.addAction(self.save_action)
        menu.addAction(self.clear_action)
        menu.installEventFilter(self)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.save_action.setText(self.tr("Сохранить черновик"))
        self.clear_action.setText(self.tr("Очистить черновик"))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        return False
