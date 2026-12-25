"""
Processing progress indicator widget.

Shows a progress bar, status and a cancel button
during asynchronous image processing.
"""

from ui_common.icons import set_icon_text

from PySide6.QtWidgets import (
    QWidget,
    QProgressBar,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QSizePolicy,
)
from PySide6.QtCore import Qt, Signal


class ProcessingProgressWidget(QWidget):
    """
    Processing progress indicator widget.

    Signals:
        cancel_requested: The user pressed the cancel button
    """

    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dialog = None
        self._terminal_message = ""
        self._setup_ui()
        self.hide()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(4)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setMinimumWidth(100)
        self.progress_bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        # Status
        self.status_label = QLabel()
        self.status_label.setMinimumWidth(120)
        self.status_label.setMaximumWidth(200)

        # Cancel button
        self.cancel_btn = QPushButton("✕")
        set_icon_text(self.cancel_btn, self.cancel_btn.text(), glyph='close')
        self.cancel_btn.setMaximumWidth(24)
        self.cancel_btn.setMaximumHeight(24)
        self.cancel_btn.setToolTip(self.tr("Отменить обработку"))
        self.cancel_btn.setAccessibleName(self.cancel_btn.toolTip())
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)

        layout.addWidget(self.progress_bar, stretch=1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.cancel_btn)

    def _on_cancel_clicked(self):
        """Handle a press of the cancel button."""
        self.cancel_requested.emit()
        self.status_label.setText(self.tr("Отмена..."))
        self.cancel_btn.setEnabled(False)

    def update_progress(self, percent: int, message: str) -> None:
        """
        Update progress.

        Args:
            percent: Completion percentage (0-100)
            message: Status message
        """
        self.progress_bar.setValue(percent)
        self.status_label.setText(message)

    def show_processing(self, message: str = "", *, show_dialog=True) -> None:
        """
        Show the processing indicator.

        Args:
            message: Initial message
        """
        self.progress_bar.setValue(0)
        self._terminal_message = ""
        self.status_label.setText(message or self.tr("Обработка..."))
        self.cancel_btn.setEnabled(True)
        self.show()
        if not show_dialog:
            return
        from ui_common.job_progress import create_job_progress
        if self._dialog is None:
            self._dialog = create_job_progress(message or self.tr("Обработка..."), parent=self)
            self._dialog.canceled.connect(self._on_cancel_clicked)
        self._dialog.setLabelText(message or self.tr("Обработка..."))
        self._dialog.show()

    def hide_processing(self) -> None:
        """Hide the indicator."""
        self.hide()
        if self._dialog is not None:
            dialog, self._dialog = self._dialog, None
            dialog.canceled.disconnect(self._on_cancel_clicked)
            dialog.close()
            dialog.deleteLater()
        if self._terminal_message:
            self.status_label.setText(self._terminal_message)
            self.progress_bar.setRange(0, 100)
            self.cancel_btn.setEnabled(False)
            self.show()

    def finish_outcome(self, message):
        self._terminal_message = message
        self.status_label.setText(message)

    def show_error(self, message: str) -> None:
        """
        Show an error message.

        Args:
            message: Error text
        """
        self.progress_bar.setValue(0)
        self.status_label.setText(self.tr("Ошибка: {message}").format(message=message))
        self.cancel_btn.setEnabled(False)

    def show_success(self, message: str = "") -> None:
        """
        Show a success message.

        Args:
            message: Message text
        """
        self.progress_bar.setValue(100)
        self.status_label.setText(message or self.tr("Готово"))
