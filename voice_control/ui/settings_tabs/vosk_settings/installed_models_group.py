"""
Widget of the installed Vosk models group.
"""

from ui_common import notifications

import logging
import os
from PySide6.QtCore import QCoreApplication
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
from voice_control.utils.vosk_model_install import remove_managed_vosk_model

from .constants import BUTTON_MIN_WIDTH

logger = logging.getLogger(__name__)


class InstalledModelsGroup(QGroupBox):
    """Group for showing and managing installed models."""

    # Signals
    model_selected = Signal(str)  # Path to the selected model
    model_deleted = Signal(str)  # Path to the deleted model

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Установленные модели"))
        self._models_dir = None
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # Model list
        self.models_list = QListWidget()
        self.models_list.setMaximumHeight(120)
        self.models_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        layout.addWidget(self.models_list)

        # Control buttons
        buttons = QHBoxLayout()

        self.use_button = QPushButton(self.tr("Использовать"))
        self.use_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.use_button.clicked.connect(self._use_selected)

        self.delete_button = QPushButton(self.tr("Удалить"))
        self.delete_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.delete_button.clicked.connect(self._delete_selected)

        self.refresh_button = QPushButton(self.tr("Обновить"))
        self.refresh_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.refresh_button.clicked.connect(self.refresh)

        buttons.addWidget(self.use_button)
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch()
        layout.addLayout(buttons)

    def set_models_directory(self, path: str):
        """Sets the models directory."""
        self._models_dir = path
        self.refresh()

    def refresh(self):
        """Refreshes the list of installed models."""
        self.models_list.clear()

        if not self._models_dir or not os.path.exists(self._models_dir):
            return

        try:
            for item_name in sorted(os.listdir(self._models_dir)):
                item_path = os.path.join(self._models_dir, item_name)

                # Check that this is a folder with a Vosk model (not recasepunc)
                if not os.path.isdir(item_path):
                    continue
                if "recasepunc" in item_name.lower():
                    continue

                # Check that the model files are present
                has_model_files = any(
                    os.path.exists(os.path.join(item_path, f))
                    for f in ["am", "graph", "conf", "ivector"]
                )

                if has_model_files:
                    size_mb = self._get_folder_size_mb(item_path)
                    display_text = f"{item_name} ({size_mb:.0f} MB)"

                    list_item = QListWidgetItem(display_text)
                    list_item.setData(Qt.UserRole, item_path)
                    self.models_list.addItem(list_item)

        except Exception as e:
            logger.error(f"Error refreshing the model list: {e}")

    def _get_folder_size_mb(self, folder_path: str) -> float:
        """Returns the folder size in MB."""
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
        """Handler of a double click on a model."""
        self._use_selected()

    def _use_selected(self):
        """Uses the selected model."""
        item = self.models_list.currentItem()
        if item:
            model_path = item.data(Qt.UserRole)
            if model_path and os.path.exists(model_path):
                self.model_selected.emit(model_path)

    def _delete_selected(self):
        """Deletes the selected model."""
        item = self.models_list.currentItem()
        if not item:
            notifications.information(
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
            self.tr("Вы уверены, что хотите удалить модель '{model_name}'?\n\nЭто действие нельзя отменить.").format(
                model_name=model_name
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if reply == QMessageBox.Yes:
            try:
                remove_managed_vosk_model(self._models_dir, model_path)
                logger.info("Managed Vosk model deleted: name=%s", model_name)
                self.model_deleted.emit(model_path)
                self.refresh()
                notifications.information(
                    self,
                    self.tr("Модель удалена"),
                    self.tr("Модель '{model_name}' успешно удалена.").format(
                        model_name=model_name
                    ),
                )
            except Exception as e:
                logger.error(f"Error deleting the model: {e}")
                notifications.critical(
                    self,
                    self.tr("Ошибка удаления"),
                    self.tr("Не удалось удалить модель:\n{error}").format(error=e),
                )

    def get_selected_path(self) -> str:
        """Returns the path to the selected model."""
        item = self.models_list.currentItem()
        if item:
            return item.data(Qt.UserRole)
        return ""
