"""One modeless retry surface; resource authority remains with its caller."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
from shiboken6 import isValid

from .application_shutdown import application_shutdown_barrier
from .non_blocking_dialogs import show_non_blocking_dialog


class _CleanupDialog(QDialog):
    def __init__(self, notice):
        super().__init__()
        self.notice = notice
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setObjectName("resourceCleanupNotice")
        layout = QVBoxLayout(self)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        actions = QHBoxLayout()
        actions.addStretch()
        self.retry_button = QPushButton(self)
        self.retry_button.setObjectName("retryResourceCleanupButton")
        self.retry_button.clicked.connect(notice.retry)
        actions.addWidget(self.retry_button)
        layout.addLayout(actions)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(QCoreApplication.translate("CleanupNotice", "Освобождение ресурсов"))
        self.retry_button.setText(QCoreApplication.translate("CleanupNotice", "Повторить освобождение"))
        self.message.setText(QCoreApplication.translate(
            "CleanupNotice", "Не удалось подтвердить завершение фонового процесса. "
            "Повторите освобождение ресурсов. Код: {code}").format(code=self.notice.code))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def reject(self):
        if not self._keep_retry_visible():
            super().reject()

    def _keep_retry_visible(self):
        return (self.notice.locked and not self.notice.resolved
                and not application_shutdown_barrier().quit_admission_in_progress)

    def closeEvent(self, event):
        # With no original panel, or during accepted shutdown, this is the
        # remaining retry action. Closing never changes resource proof.
        if self._keep_retry_visible():
            event.ignore()
        else:
            super().closeEvent(event)


class CleanupNotice:
    """Inert until present(). A hidden notice is retained and can be reopened."""
    def __init__(self, owner, retry):
        self.owner, self._retry = owner, retry
        self.dialog = None
        self.code = ""
        self.locked = False
        self.resolved = False

    def present(self, code, *, closing=False):
        app = QCoreApplication.instance()
        if not isinstance(app, QApplication):
            return
        self.resolved = False
        self.code = code
        self.locked = self.locked or closing
        if self.dialog is None or not isValid(self.dialog):
            self.dialog = _CleanupDialog(self)
            show_non_blocking_dialog(self.dialog, owner=self.owner)
            # Closing may hide the surface; the original authority and this
            # same surface stay retained until proof, without polling popups.
            self.dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.dialog.retranslate_ui()
        self.dialog.show()

    def retry(self):
        # Callback publishes intent only. No native cleanup runs in this slot.
        self._retry()

    def clear(self):
        self.resolved, self.locked = True, False
        dialog, self.dialog = self.dialog, None
        if dialog is not None and isValid(dialog):
            dialog.close()
            dialog.deleteLater()


__all__ = ["CleanupNotice"]
