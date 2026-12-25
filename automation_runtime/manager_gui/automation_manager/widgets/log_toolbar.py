"""
Log toolbar: Clear, Export, Timer.
"""

from ui_common.compact_icons import set_compact_icon


import time
from datetime import timedelta
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer, QEvent
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QFileDialog,
)


class LogToolbar(QWidget):
    """Toolbar for the log."""
    
    clear_requested = Signal()
    export_requested = Signal(str)  # path
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._start_time = None
        self._elapsed_seconds = 0
        self._setup_ui()
        self._setup_timer()
    
    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 5, 0, 5)
        
        # Timer
        self.timer_label = QLabel("⏱ 00:00:00")
        self.timer_label.setStyleSheet("font-family: monospace; font-weight: bold;")
        layout.addWidget(self.timer_label)
        
        layout.addStretch()
        
        # Clear button
        self.clear_btn = QPushButton()
        self.clear_btn.clicked.connect(self._on_clear_clicked)
        layout.addWidget(self.clear_btn)
        
        # Export button
        self.export_btn = QPushButton()
        self.export_btn.clicked.connect(self._on_export_clicked)
        layout.addWidget(self.export_btn)
        self.retranslate_ui()
    
    def _setup_timer(self):
        self._timer = QTimer(self)
        self._timer.setInterval(1000)  # 1 second
        self._timer.timeout.connect(self._update_timer)
    
    def _update_timer(self):
        if self._start_time:
            self._elapsed_seconds = int(time.time() - self._start_time)
            td = timedelta(seconds=self._elapsed_seconds)
            hours, remainder = divmod(td.seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            self.timer_label.setText(f"⏱ {hours:02d}:{minutes:02d}:{seconds:02d}")
    
    def _on_clear_clicked(self):
        self.clear_requested.emit()
    
    def _on_export_clicked(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Сохранить лог"),
            "automation_log.txt",
            self.tr("Text files (*.txt);;All files (*)"),
        )
        if path:
            self.export_requested.emit(path)

    def retranslate_ui(self) -> None:
        set_compact_icon(self.clear_btn, self.tr("Очистить журнал"), glyph="clear")
        set_compact_icon(self.export_btn, self.tr("Экспортировать журнал"), glyph="export")

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
    
    # Public methods
    def start_timer(self):
        """Starts the timer."""
        self._start_time = time.time()
        self._elapsed_seconds = 0
        self.timer_label.setText("⏱ 00:00:00")
        self._timer.start()
    
    def stop_timer(self):
        """Stops the timer."""
        self._timer.stop()
    
    def reset_timer(self):
        """Resets the timer."""
        self._timer.stop()
        self._start_time = None
        self._elapsed_seconds = 0
        self.timer_label.setText("⏱ 00:00:00")
    
    def get_elapsed_time(self) -> str:
        """Returns the elapsed time as a string."""
        td = timedelta(seconds=self._elapsed_seconds)
        hours, remainder = divmod(td.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
