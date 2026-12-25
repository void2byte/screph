"""Optional, explicitly requested Windows long-path setup in runtime settings."""

from __future__ import annotations

import json
import logging
from PySide6.QtCore import QEvent, QProcess, Qt, Slot
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from runtime.filesystem.windows import (
    LongPathsStatus, long_paths_enable_command, read_long_paths_status,
)

logger = logging.getLogger(__name__)


class WindowsLongPathsDialog(QDialog):
    """Own the helper until it exits; never destroy it while UAC is pending.

    The registry setting alone does not describe file-operation readiness. This
    dialog is never opened automatically at startup or by a passive status probe.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("windowsLongPathsDialog")
        self._phase = "already_enabled" if read_long_paths_status().ready else "initial"
        self._output = bytearray()
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process.readyReadStandardOutput.connect(self._read_output)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._process.kill)

        layout = QVBoxLayout(self)
        self._explanation = QLabel(self)
        self._explanation.setWordWrap(True)
        self._explanation.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._explanation)
        self._status = QLabel(self)
        self._status.setObjectName("windowsLongPathsStatus")
        self._status.setWordWrap(True)
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._status)
        buttons = QDialogButtonBox(self)
        self._enable = buttons.addButton("", QDialogButtonBox.ButtonRole.ActionRole)
        self._enable.setObjectName("enableWindowsLongPaths")
        self._enable.clicked.connect(self._enable_paths)
        self._close = buttons.addButton("", QDialogButtonBox.ButtonRole.RejectRole)
        self._close.setObjectName("closeWindowsLongPathsSetup")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Windows long paths"))
        self._explanation.setText(self.tr(
            "If a tool cannot save files in deeply nested folders, Windows "
            "long-path support may help. This setting affects all users of this "
            "computer. Windows may ask for administrator approval."
        ))
        self._close.setText(self.tr("Close"))
        self._enable.setText(self.tr("Enable long paths"))
        messages = {
            "initial": self.tr("The system setting is disabled or could not be read."),
            "already_enabled": self.tr("Windows long paths are already enabled."),
            "busy": self.tr("Approve or cancel the administrator request in Windows."),
            "enabled": self.tr(
                "Long paths are enabled. Close Screph and open it again so the "
                "new process uses this setting. Restart other running development "
                "tools too; Windows may require a restart."
            ),
            "cancelled": self.tr(
                "Administrator approval was cancelled. You can try again or close this dialog."
            ),
            "error": self.tr(
                "Windows did not confirm that long paths are enabled. Try again "
                "or ask your administrator if this computer is managed."
            ),
            "missing": self.tr(
                "The long-path setup helper could not be started. Repair the "
                "Screph installation or ask your administrator to enable long paths."
            ),
        }
        self._status.setText(messages[self._phase])
        self._enable.setEnabled(self._phase not in {"busy", "enabled", "already_enabled"})
        self._close.setEnabled(self._phase != "busy")

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _enable_paths(self) -> None:
        if self._phase in {"busy", "enabled", "already_enabled"}:
            return
        if read_long_paths_status() is LongPathsStatus.ENABLED:
            self._phase = "enabled"
            self.retranslate_ui()
            return
        try:
            executable, arguments = long_paths_enable_command()
        except OSError:
            logger.exception("Windows long-path setup helper is unavailable")
            self._phase = "missing"
            self.retranslate_ui()
            return
        self._output.clear()
        self._phase = "busy"
        self.retranslate_ui()
        self._process.start(executable, arguments)

    @Slot()
    def _read_output(self) -> None:
        self._output.extend(bytes(self._process.readAllStandardOutput()))
        del self._output[:-65536]

    @Slot(QProcess.ProcessError)
    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._phase = "missing"
            self.retranslate_ui()

    @Slot(int, QProcess.ExitStatus)
    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._read_output()
        # Registry readback is authoritative even when another process enabled
        # the setting concurrently. Neither exit code nor helper JSON suffices.
        if read_long_paths_status() is LongPathsStatus.ENABLED:
            self._phase = "enabled"
        else:
            self._phase = "error"
            try:
                result = json.loads(self._output.decode("utf-8-sig"))
            except (ValueError, UnicodeError):
                result = None
            if isinstance(result, dict) and result.get("error") == "uac_cancelled":
                self._phase = "cancelled"
            logger.warning("Windows long-path setup did not enable policy (exit %s, %s)",
                           exit_code, exit_status)
        self.retranslate_ui()

    def done(self, result: int) -> None:
        # Includes Escape, the titlebar close button and programmatic reject.
        if self._phase != "busy":
            super().done(result)


class WindowsLongPathsButton(QPushButton):
    """Show an optional machine repair, without blocking normal application use."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("windowsLongPathsSetup")
        self._dialog: WindowsLongPathsDialog | None = None
        self.clicked.connect(self._open_setup)
        self.refresh_status()

    def refresh_status(self) -> None:
        status = read_long_paths_status()
        self.setVisible(status is not LongPathsStatus.NOT_APPLICABLE)
        self.setText(self.tr("Windows long paths"))
        self.setToolTip(self.tr(
            "Check the system setting and enable it if a tool encounters a path-length limit."
        ))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.refresh_status()

    def _open_setup(self) -> None:
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        self._dialog = WindowsLongPathsDialog(self.window())
        self._dialog.finished.connect(self._setup_finished)
        # Window-modal and asynchronous: the owner cannot be closed with a
        # pending UAC child, but the Qt event loop remains responsive.
        self._dialog.open()

    @Slot(int)
    def _setup_finished(self, _result: int) -> None:
        dialog, self._dialog = self._dialog, None
        if dialog is not None:
            dialog.deleteLater()
        self.refresh_status()
