"""Operate one consent dialog for the Explorer demonstration's owned PNG."""

from hashlib import sha256
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from ai_agent.chat.artifact_consent import inspect_workspace_artifact_consent
from application_test_lab.guided_tour.recording import rgba_bytes


class OwnedExplorerConsent:
    def __init__(self, window, ex, attached):
        self.window, self.ex, self.attached = window, ex, attached
        self.reference = attached.reference()
        self.session_id = window.store.session_id
        self.clicks = []
        self.error = ""
        self.deadline = 0
        self.closed = False
        self.expected_state = self._state()
        self.timer = QTimer(window)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._inspect)
        # Narrated pointer movement can take longer than the consent deadline.
        # Arm only when the real Send button is pressed, before its clicked slot
        # enters the product's nested QMessageBox event loop.
        window.views.send_btn.pressed.connect(self._arm)

    def _state(self):
        receipt = self.ex.final_evidence.get("construction_capture", {})
        expected_path = self.ex.output.resolve() / "construction.png"
        path = Path(str(receipt.get("path") or "")).resolve()
        if path != expected_path or path.resolve().parent != self.ex.output.resolve():
            raise ValueError("Explorer consent requires the owned construction PNG")
        image = QImage(str(path))
        if (image.isNull() or sha256(path.read_bytes()).hexdigest() != receipt.get("sha256")
                or (image.width(), image.height()) != (self.attached.width, self.attached.height)
                or rgba_bytes(image) != self.attached.rgba):
            raise ValueError("Explorer consent construction pixels changed")
        attachment = self.window.views.frame_attachment
        if (self.window.store.session_id != self.session_id
                or attachment.frame is not self.attached
                or attachment.frames != (self.attached,)):
            raise ValueError("Explorer consent attachment or conversation changed")
        payload = attachment.consent_context(self.window._context_payload())
        state = inspect_workspace_artifact_consent(self.window.store,
            settings=self.window.runtime.settings, context_payload=payload)
        if (state.native_image_history or state.artifact_ref_count != 1
                or state.workspace_artifact_ref_count != 0
                or state.context_artifact_ref_count != 1
                or state.preview_refs != (self.reference,)):
            raise ValueError("Explorer consent includes an unowned artifact or history")
        return state

    def _arm(self):
        if not self.closed and not self.clicks:
            self.deadline = monotonic() + 3
            self.timer.start()

    def _inspect(self):
        if self.ex.cancel_requested or monotonic() > self.deadline:
            self.timer.stop()
            return
        for dialog in QApplication.topLevelWidgets():
            if (not isinstance(dialog, QMessageBox) or not dialog.isVisible()
                    or dialog.parentWidget() is not self.window
                    or dialog.windowTitle() != self.window.tr("Разрешить артефакты?")):
                continue
            try:
                state = self._state()
                if (state != self.expected_state or not state.prompt_required
                        or dialog.text() != self.window._artifact_consent_dialog_text(state)):
                    raise ValueError("Explorer consent dialog or artifact scope changed")
            except (OSError, ValueError) as error:
                self.error = str(error)
                self.timer.stop()
                return
            button = dialog.button(QMessageBox.StandardButton.Yes)
            if button is None or not button.isEnabled():
                return
            guard = getattr(self.ex.context, "dialog_guard", None)
            if guard is not None:
                guard.defer_dialog(dialog, 3)
            try:
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.clicks.append(True)
                self.timer.stop()
            finally:
                if guard is not None:
                    guard.release_dialog(dialog)
            return

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.window.views.send_btn.pressed.disconnect(self._arm)
        self.timer.deleteLater()

    def __enter__(self):
        return self

    def __exit__(self, error_type, _error, _traceback):
        self.close()
        if error_type is None and not self.ex.cancel_requested:
            if self.error:
                raise ValueError(self.error)
            if self.expected_state.prompt_required and len(self.clicks) != 1:
                raise RuntimeError("Explorer construction image consent was not accepted")
