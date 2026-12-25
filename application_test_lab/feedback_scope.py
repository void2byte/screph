"""Reversible local feedback ownership for the managed application only."""

from PySide6.QtCore import QCoreApplication
from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid

from feedback.draft import FeedbackDraft
from feedback.delivery_store import DeliveryStore
from feedback.store import FeedbackStore
from gui.feedback.persistence import DraftPersistence
from auth.chat.session import SupportChatSession

from .feedback_fixture import GuestSettings
from .journeys.base import PrerequisiteUnavailable


class FeedbackTestScope:
    def __init__(self, workspace, output, endpoint, guest_token):
        if workspace._closed or workspace.picker.state != "idle" or workspace.media_capture.busy:
            raise PrerequisiteUnavailable("Finish the current feedback operation before this scenario")
        if workspace._session is not None and workspace._session.busy:
            raise PrerequisiteUnavailable("The original support session is busy")
        self.workspace, self.closed = workspace, False
        self.cleanup_evidence = {}
        # Construct the replacement before disconnecting the real workspace.
        draft = FeedbackDraft(runtime=workspace.draft.context.runtime)
        store = FeedbackStore(output / "draft.json")
        self.session = SupportChatSession(auth_manager=None, settings_manager=GuestSettings(guest_token),
                                         draft=draft, delivery_store=DeliveryStore(output / "pending.json"),
                                         parent=workspace, api_base_url=endpoint, test_guest_token=guest_token)
        persistence = DraftPersistence(store, workspace)
        names = ("draft", "store", "persistence", "_session", "_support", "_dialog", "_last_window", "_load_failed")
        self.saved = {name: getattr(workspace, name) for name in names}
        self.saved_routes = dict(workspace.picker.actions._routes)
        self.dialog_visible = bool(workspace._dialog is not None and isValid(workspace._dialog) and workspace._dialog.isVisible())
        self.polling = bool(workspace._session and workspace._session.controller._polling_enabled)
        self.save_pending = workspace._save_timer.isActive()
        workspace._save_timer.stop()
        if workspace._dialog is not None and isValid(workspace._dialog):
            workspace._dialog.hide()
        if workspace._session is not None:
            workspace._session.controller.stop_polling()
        workspace.draft.unsubscribe(workspace._draft_changed)
        workspace.draft = draft
        workspace.draft.subscribe(workspace._draft_changed)
        workspace.store = store
        workspace.persistence = persistence
        workspace.persistence.saved.connect(workspace._saved)
        workspace._load_failed = False
        workspace._dialog = None
        workspace._support = (None, True)
        workspace._session = self.session
        workspace.picker.actions.clear()
        workspace.changed.emit()

    def mark_dialog(self):
        dialog = self.workspace._dialog
        # The editor opens for the Agent; this scope exercises the support composer.
        dialog.set_recipient("support")
        if dialog.findChild(QLabel, "feedbackControlledTransport") is None:
            label = QLabel(QCoreApplication.translate("FeedbackTestLab",
                "Application Test Lab: локальный тестовый транспорт. Сообщение не отправляется на сервер поддержки."), dialog)
            label.setObjectName("feedbackControlledTransport")
            label.setWordWrap(True)
            dialog.layout().insertWidget(0, label)

    def close(self):
        if self.closed:
            return
        self.closed = True
        workspace = self.workspace
        errors = []
        def attempt(callback):
            try:
                return callback()
            except Exception as error:
                errors.append(type(error).__name__)
                return None
        attempt(workspace.picker.cancel)
        workspace._save_timer.stop()
        if workspace._dialog is not None and isValid(workspace._dialog):
            attempt(workspace._dialog.close)
            workspace._dialog.deleteLater()
        process = self.session.controller._process
        attempt(self.session.cleanup)
        stopped = process is None or not isValid(process) or process.state() == QProcess.ProcessState.NotRunning
        self.cleanup_evidence["helper_stopped"] = stopped
        self.session.deleteLater()
        attempt(lambda: workspace.persistence.save(workspace.draft))
        self.cleanup_evidence["isolated_draft_saved"] = attempt(workspace.persistence.close)
        workspace.persistence.deleteLater()
        workspace.draft.unsubscribe(workspace._draft_changed)
        for name, value in self.saved.items():
            setattr(workspace, name, value)
        workspace.draft.subscribe(workspace._draft_changed)
        workspace.picker.actions._routes = self.saved_routes
        if self.dialog_visible and isValid(workspace._dialog):
            attempt(workspace._dialog.show)
        if self.polling and workspace._session is not None:
            attempt(workspace._session.controller.start_polling)
        if self.save_pending:
            workspace._save_timer.start()
        workspace.changed.emit()
        self.cleanup_evidence["original_owner_restored"] = True
        if errors or not stopped:
            raise RuntimeError("Feedback test cleanup failed: " + ", ".join(errors or ["helper still running"]))
