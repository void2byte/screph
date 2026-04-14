"""
Панель инструментов лога: Clear, Export, Timer.
"""

import time
from datetime import timedelta
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QFileDialog,
)


class LogToolbar(QWidget):
    """Панель инструментов для лога."""
    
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
        self.clear_btn = QPushButton("🗑 Очистить")
        self.clear_btn.setFixedWidth(100)
        self.clear_btn.clicked.connect(self._on_clear_clicked)
        layout.addWidget(self.clear_btn)
        
        # Export button
        self.export_btn = QPushButton("💾 Экспорт")
        self.export_btn.setFixedWidth(100)
        self.export_btn.clicked.connect(self._on_export_clicked)
        layout.addWidget(self.export_btn)
    
    def _setup_timer(self):
        self._timer = QTimer(self)
        self._timer.setInterval(1000)  # 1 секунда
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
            "Сохранить лог",
            "automation_log.txt",
            "Text files (*.txt);;All files (*)",
        )
        if path:
            self.export_requested.emit(path)
    
    # Публичные методы
    def start_timer(self):
        """Запускает таймер."""
        self._start_time = time.time()
        self._elapsed_seconds = 0
        self.timer_label.setText("⏱ 00:00:00")
        self._timer.start()
    
    def stop_timer(self):
        """Останавливает таймер."""
        self._timer.stop()
    
    def reset_timer(self):
        """Сбрасывает таймер."""
        self._timer.stop()
        self._start_time = None
        self._elapsed_seconds = 0
        self.timer_label.setText("⏱ 00:00:00")
    
    def get_elapsed_time(self) -> str:
        """Возвращает прошедшее время как строку."""
        td = timedelta(seconds=self._elapsed_seconds)
        hours, remainder = divmod(td.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
