"""Bind a recovery dialog to the failed recording and invalidate stale choices."""

from copy import deepcopy

from PySide6.QtCore import QObject

from ..ui.capture_recovery_dialog import CaptureRecoveryDialog


class CaptureRecoveryCoordinator(QObject):
    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.dialog: CaptureRecoveryDialog | None = None

    def show_failure(self, owner, message: str) -> None:
        controller = self.controller
        if controller._cleanup_started:
            return
        controller.error_occurred.emit(message)
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return
        settings = deepcopy(controller.model.capture_settings.get_settings_dict())
        region = owner.capture_region_snapshot()
        dialog = CaptureRecoveryDialog(message, owner.capture_backend_id, controller.parent_widget)
        self.dialog = dialog

        def finished(_result):
            if self.dialog is not dialog:
                return
            self.dialog = None
            retry, backend_id = dialog.selected_backend()
            dialog.deleteLater()
            if not retry or controller._cleanup_started or controller.is_recording():
                return
            if (
                settings != controller.model.capture_settings.get_settings_dict()
                or region != owner.capture_region_snapshot()
            ):
                # A changed source/region/settings must be started by its owner,
                # never by an obsolete recovery choice for a different request.
                return
            try:
                owner.retry_capture(backend_id)
            except Exception as exc:
                self.show_failure(owner, str(exc))

        dialog.finished.connect(finished)
        dialog.open()

    def close(self) -> None:
        dialog, self.dialog = self.dialog, None
        if dialog is not None:
            dialog.reject()
            dialog.deleteLater()

    def retranslate_ui(self) -> None:
        if self.dialog is not None:
            self.dialog.retranslate_ui()
