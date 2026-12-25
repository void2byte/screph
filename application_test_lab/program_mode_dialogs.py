"""Bounded leases for the three intentional modal surfaces of the mode audit."""

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QDialog
from shiboken6 import isValid

from learning_workspace.dataset_wizard import LearningDatasetWizard
from screen_selector.selector.ui.dialogs.save_settings_dialog import SaveSettingsDialog


class ProgramModeDialogLeases(QObject):
    def __init__(self, run):
        super().__init__(run.selector)
        self.run = run
        self.dialogs = []
        QApplication.instance().installEventFilter(self)
        run.defer(self.close)

    def eventFilter(self, watched, event):
        if (not isinstance(event, QEvent) or not isValid(event)
                or event.type() != QEvent.Type.Show
                or not isinstance(watched, QDialog) or not isValid(watched)):
            return False
        expected = (isinstance(watched, (SaveSettingsDialog, LearningDatasetWizard))
                    or watched.objectName() == "CVTaskCatalogDialog")
        owned = (self.run.selector.isAncestorOf(watched)
                 or self.run.main.isAncestorOf(watched))
        if expected and owned and watched not in self.dialogs:
            # Lease on Show, before a nested event loop or snapshot can exceed
            # the guard's ordinary grace period. Other dialogs stay guarded.
            self.run.context.dialog_guard.defer_dialog(watched, 20)
            self.dialogs.append(watched)
        return False

    def close(self):
        QApplication.instance().removeEventFilter(self)
        for dialog in self.dialogs:
            if isValid(dialog):
                self.run.context.dialog_guard.release_dialog(dialog)
                if dialog.isVisible():
                    dialog.reject()
        self.dialogs.clear()
        self.deleteLater()
