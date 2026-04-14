"""
Виджет группы установленных моделей Vosk.
"""

import logging
import os
import shutil
from PySide6.QtWidgets import (
    QGroupBox,
    QVBoxLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QMessageBox,
)
from PySide6.QtCore import Qt, Signal

from .constants import BUTTON_MIN_WIDTH

logger = logging.getLogger(__name__)


class InstalledModelsGroup(QGroupBox):
    """Группа для отображения и управления установленными моделями."""

    # Сигналы
    model_selected = Signal(str)  # Путь к выбранной модели
    model_deleted = Signal(str)  # Путь к удалённой модели

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Установленные модели"))
        self._models_dir = None
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # Список моделей
        self.models_list = QListWidget()
        self.models_list.setMaximumHeight(120)
        self.models_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        layout.addWidget(self.models_list)

        # Кнопки управления
        buttons = QHBoxLayout()

        self.use_button = QPushButton("✅ " + self.tr("Использовать"))
        self.use_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.use_button.clicked.connect(self._use_selected)

        self.delete_button = QPushButton("🗑️ " + self.tr("Удалить"))
        self.delete_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.delete_button.clicked.connect(self._delete_selected)

        self.refresh_button = QPushButton("🔄 " + self.tr("Обновить"))
        self.refresh_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.refresh_button.clicked.connect(self.refresh)

        buttons.addWidget(self.use_button)
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch()
        layout.addLayout(buttons)

    def set_models_directory(self, path: str):
        """Устанавливает директорию с моделями."""
        self._models_dir = path
        self.refresh()

    def refresh(self):
        """Обновляет список установленных моделей."""
        self.models_list.clear()

        if not self._models_dir or not os.path.exists(self._models_dir):
            return

        try:
            for item_name in sorted(os.listdir(self._models_dir)):
                item_path = os.path.join(self._models_dir, item_name)

                # Проверяем, что это папка с моделью Vosk (не recasepunc)
                if not os.path.isdir(item_path):
                    continue
                if "recasepunc" in item_name.lower():
                    continue

                # Проверяем наличие файлов модели
                has_model_files = any(
                    os.path.exists(os.path.join(item_path, f))
                    for f in ["am", "graph", "conf", "ivector"]
                )

                if has_model_files:
                    size_mb = self._get_folder_size_mb(item_path)
                    display_text = f"📁 {item_name} ({size_mb:.0f} MB)"

                    list_item = QListWidgetItem(display_text)
                    list_item.setData(Qt.UserRole, item_path)
                    self.models_list.addItem(list_item)

        except Exception as e:
            logger.error(f"Ошибка обновления списка моделей: {e}")

    def _get_folder_size_mb(self, folder_path: str) -> float:
        """Возвращает размер папки в МБ."""
        total_size = 0
        try:
            for dirpath, dirnames, filenames in os.walk(folder_path):
                for filename in filenames:
                    filepath = os.path.join(dirpath, filename)
                    if os.path.exists(filepath):
                        total_size += os.path.getsize(filepath)
        except Exception:
            pass
        return total_size / (1024 * 1024)

    def _on_item_double_clicked(self, item):
        """Обработчик двойного клика на модели."""
        self._use_selected()

    def _use_selected(self):
        """Использует выбранную модель."""
        item = self.models_list.currentItem()
        if item:
            model_path = item.data(Qt.UserRole)
            if model_path and os.path.exists(model_path):
                self.model_selected.emit(model_path)

    def _delete_selected(self):
        """Удаляет выбранную модель."""
        item = self.models_list.currentItem()
        if not item:
            QMessageBox.information(
                self,
                self.tr("Удаление модели"),
                self.tr("Выберите модель для удаления."),
            )
            return

        model_path = item.data(Qt.UserRole)
        model_name = os.path.basename(model_path)

        reply = QMessageBox.question(
            self,
            self.tr("Подтверждение удаления"),
            self.tr(
                f"Вы уверены, что хотите удалить модель '{model_name}'?\n\n"
                "Это действие нельзя отменить."
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if reply == QMessageBox.Yes:
            try:
                shutil.rmtree(model_path)
                logger.info(f"Модель удалена: {model_path}")
                self.model_deleted.emit(model_path)
                self.refresh()
                QMessageBox.information(
                    self,
                    self.tr("Модель удалена"),
                    self.tr(f"Модель '{model_name}' успешно удалена."),
                )
            except Exception as e:
                logger.error(f"Ошибка удаления модели: {e}")
                QMessageBox.critical(
                    self,
                    self.tr("Ошибка удаления"),
                    self.tr(f"Не удалось удалить модель:\n{e}"),
                )

    def get_selected_path(self) -> str:
        """Возвращает путь к выбранной модели."""
        item = self.models_list.currentItem()
        if item:
            return item.data(Qt.UserRole)
        return ""
