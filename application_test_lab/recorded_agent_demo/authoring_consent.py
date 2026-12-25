"""Accept only the fresh authoring turn's verified photograph consent."""
from time import monotonic

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from ai_agent.chat.artifact_consent import inspect_workspace_artifact_consent


class OwnedRecordingConsent:
    def __init__(self, window, ex, attached):
        self.window, self.ex, self.attached = window, ex, attached
        self.session_id = window.store.session_id
        self.reference = attached.reference()
        self.clicks = []
        self.error = ""
        self.deadline = monotonic() + 5
        self.expected = self.state()
        self.timer = QTimer(window)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.inspect)

    def state(self):
        attachment = self.window.views.frame_attachment
        if (self.window.store.session_id != self.session_id
                or attachment.frames != (self.attached,) or attachment.frame is not self.attached
                or self.window.store.load_messages(limit=1)):
            raise ValueError("Изменён источник или свежая сессия записи")
        payload = attachment.consent_context(self.window._context_payload())
        state = inspect_workspace_artifact_consent(self.window.store,
            settings=self.window.runtime.settings, context_payload=payload)
        if (state.native_image_history or state.artifact_ref_count != 1
                or state.workspace_artifact_ref_count != 0 or state.context_artifact_ref_count != 1
                or state.preview_refs != (self.reference,)):
            raise ValueError("Согласие содержит материалы за пределами записи")
        return state

    def inspect(self):
        if self.ex.cancel_requested or monotonic() > self.deadline:
            self.timer.stop()
            return
        for dialog in QApplication.topLevelWidgets():
            if (not isinstance(dialog, QMessageBox) or not dialog.isVisible()
                    or dialog.parentWidget() is not self.window
                    or dialog.windowTitle() != self.window.tr("Разрешить артефакты?")):
                continue
            try:
                if (self.state() != self.expected or not self.expected.prompt_required
                        or dialog.text() != self.window._artifact_consent_dialog_text(self.expected)):
                    raise ValueError("Изменён точный scope согласия записи")
            except ValueError as error:
                self.error = str(error)
                self.timer.stop()
                return
            guard = getattr(self.ex.context, "dialog_guard", None)
            if guard is not None:
                guard.defer_dialog(dialog, 3)
            try:
                QTest.mouseClick(dialog.button(QMessageBox.StandardButton.Yes), Qt.MouseButton.LeftButton)
                self.clicks.append(True)
                self.timer.stop()
            finally:
                if guard is not None:
                    guard.release_dialog(dialog)
            return

    def __enter__(self):
        self.timer.start()
        return self

    def __exit__(self, error_type, _error, _traceback):
        self.timer.stop()
        self.timer.deleteLater()
        if error_type is None:
            if self.error:
                raise ValueError(self.error)
            if self.expected.prompt_required and len(self.clicks) != 1:
                raise RuntimeError("Согласие на конкретную фотографию не принято")
