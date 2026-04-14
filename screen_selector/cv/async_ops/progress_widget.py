"""
Виджет индикации прогресса обработки.

Показывает прогресс-бар, статус и кнопку отмены
при асинхронной обработке изображений.
"""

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
    Виджет индикации прогресса обработки.

    Signals:
        cancel_requested: Пользователь нажал кнопку отмены
    """

    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
        self.hide()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(4)

        # Прогресс-бар
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setMinimumWidth(100)
        self.progress_bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        # Статус
        self.status_label = QLabel()
        self.status_label.setMinimumWidth(120)
        self.status_label.setMaximumWidth(200)

        # Кнопка отмены
        self.cancel_btn = QPushButton("✕")
        self.cancel_btn.setMaximumWidth(24)
        self.cancel_btn.setMaximumHeight(24)
        self.cancel_btn.setToolTip(self.tr("Отменить обработку"))
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)

        layout.addWidget(self.progress_bar, stretch=1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.cancel_btn)

    def _on_cancel_clicked(self):
        """Обработка нажатия кнопки отмены."""
        self.cancel_requested.emit()
        self.status_label.setText(self.tr("Отмена..."))
        self.cancel_btn.setEnabled(False)

    def update_progress(self, percent: int, message: str) -> None:
        """
        Обновить прогресс.

        Args:
            percent: Процент выполнения (0-100)
            message: Сообщение о статусе
        """
        self.progress_bar.setValue(percent)
        self.status_label.setText(message)

    def show_processing(self, message: str = "") -> None:
        """
        Показать индикатор обработки.

        Args:
            message: Начальное сообщение
        """
        self.progress_bar.setValue(0)
        self.status_label.setText(message or self.tr("Обработка..."))
        self.cancel_btn.setEnabled(True)
        self.show()

    def hide_processing(self) -> None:
        """Скрыть индикатор."""
        self.hide()

    def show_error(self, message: str) -> None:
        """
        Показать сообщение об ошибке.

        Args:
            message: Текст ошибки
        """
        self.progress_bar.setValue(0)
        self.status_label.setText(f"❌ {message}")
        self.cancel_btn.setEnabled(False)

    def show_success(self, message: str = "") -> None:
        """
        Показать сообщение об успехе.

        Args:
            message: Текст сообщения
        """
        self.progress_bar.setValue(100)
        self.status_label.setText(message or self.tr("✓ Готово"))
