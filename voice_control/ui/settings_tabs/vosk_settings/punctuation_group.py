"""
Виджет группы настроек пунктуации.
"""

import logging
import os
from PySide6.QtWidgets import (
    QGroupBox,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QCheckBox,
    QLineEdit,
    QPushButton,
    QLabel,
    QListWidget,
    QProgressBar,
    QSizePolicy,
    QFileDialog,
    QMessageBox,
)
from PySide6.QtCore import Qt, Signal

from voice_control.utils.vosk_paths import get_vosk_models_dir
from .constants import STYLES, BUTTON_MIN_WIDTH

logger = logging.getLogger(__name__)


class PunctuationSettingsGroup(QGroupBox):
    """Группа настроек восстановления пунктуации."""

    # Сигналы
    enabled_changed = Signal(bool)
    model_path_changed = Signal(str)
    download_requested = Signal(str)  # language code

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Восстановление пунктуации (опционально)"))
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # Checkbox для включения/отключения
        self.enabled_checkbox = QCheckBox(
            self.tr("Включить восстановление пунктуации и регистра")
        )
        self.enabled_checkbox.setToolTip(
            self.tr(
                "Добавляет знаки препинания и заглавные буквы к распознанному тексту.\n"
                "Модель загружается автоматически из HuggingFace Hub при первом использовании."
            )
        )
        self.enabled_checkbox.stateChanged.connect(self._on_enabled_changed)
        layout.addWidget(self.enabled_checkbox)

        # Форма настроек пунктуации
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Путь к модели пунктуации
        self.model_path_edit = QLineEdit()
        self.model_path_edit.setPlaceholderText(
            self.tr("Опционально: путь к локальной модели")
        )
        self.model_path_edit.setMinimumWidth(300)
        self.model_path_edit.textChanged.connect(self._on_path_changed)

        self.browse_button = QPushButton("📁")
        self.browse_button.setFixedWidth(40)
        self.browse_button.clicked.connect(self._browse_model)

        self.status_label = QLabel()

        path_layout = QHBoxLayout()
        path_layout.addWidget(self.model_path_edit, 1)
        path_layout.addWidget(self.browse_button)
        path_layout.addWidget(self.status_label)

        form.addRow(self.tr("Локальная модель:"), path_layout)
        layout.addLayout(form)

        # Список установленных моделей пунктуации
        self.models_list = QListWidget()
        self.models_list.setMaximumHeight(80)
        self.models_list.itemDoubleClicked.connect(self._use_selected_model)
        layout.addWidget(self.models_list)

        # Кнопки управления
        buttons = QHBoxLayout()

        self.use_button = QPushButton("✅ " + self.tr("Использовать"))
        self.use_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.use_button.clicked.connect(self._use_selected_model)

        self.download_ru_button = QPushButton("📥 RU")
        self.download_ru_button.setToolTip(
            self.tr("Скачать модель пунктуации для русского (~600 MB)")
        )
        self.download_ru_button.clicked.connect(
            lambda: self.download_requested.emit("ru")
        )

        self.download_en_button = QPushButton("📥 EN")
        self.download_en_button.setToolTip(
            self.tr("Скачать модель пунктуации для английского (~500 MB)")
        )
        self.download_en_button.clicked.connect(
            lambda: self.download_requested.emit("en")
        )

        self.download_de_button = QPushButton("📥 DE")
        self.download_de_button.setToolTip(
            self.tr("Скачать модель пунктуации для немецкого (~500 MB)")
        )
        self.download_de_button.clicked.connect(
            lambda: self.download_requested.emit("de")
        )

        self.refresh_button = QPushButton("🔄")
        self.refresh_button.setToolTip(self.tr("Обновить список моделей пунктуации"))
        self.refresh_button.clicked.connect(self.refresh_models)

        size_label = QLabel(self.tr("(~1.5 GB на все модели)"))
        size_label.setStyleSheet("color: gray; font-size: 11px;")

        for btn in (
            self.download_ru_button,
            self.download_en_button,
            self.download_de_button,
            self.refresh_button,
        ):
            btn.setFixedWidth(60)

        buttons.addWidget(self.use_button)
        buttons.addWidget(self.download_ru_button)
        buttons.addWidget(self.download_en_button)
        buttons.addWidget(self.download_de_button)
        buttons.addWidget(self.refresh_button)
        buttons.addWidget(size_label)
        buttons.addStretch()
        layout.addLayout(buttons)

        # Прогресс-бар для скачивания
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        # Справка по установке зависимостей
        help_text = QLabel(
            self.tr(
                "<b>Требуемые зависимости:</b><br>"
                "<code>pip install transformers torch --index-url https://download.pytorch.org/whl/cpu</code><br>"
                "<span style='color: gray; font-size: 10px;'>Размер: ~1.2 GB. Для работы также требуется ~1.5 GB RAM.</span>"
            )
        )
        help_text.setTextFormat(Qt.RichText)
        help_text.setWordWrap(True)
        help_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        help_text.setStyleSheet(
            "background-color: rgba(100, 100, 100, 30); padding: 8px; border-radius: 4px;"
        )
        layout.addWidget(help_text)

    def _on_enabled_changed(self, state):
        enabled = state == Qt.Checked
        self.enabled_changed.emit(enabled)
        self._update_ui_state()

    def _on_path_changed(self, path):
        self.model_path_changed.emit(path)
        self._update_status(path)

    def _browse_model(self):
        """Открывает диалог выбора папки с моделью."""
        path = QFileDialog.getExistingDirectory(
            self,
            self.tr("Выберите папку с моделью пунктуации"),
            self.model_path_edit.text() or "",
        )
        if path:
            self.model_path_edit.setText(path)

    def _use_selected_model(self, item=None):
        """Устанавливает выбранную модель."""
        if item is None:
            item = self.models_list.currentItem()
        if item:
            model_path = item.data(Qt.UserRole)
            if model_path and os.path.exists(model_path):
                self.model_path_edit.setText(model_path)

    def _update_status(self, path: str = None):
        """Обновляет индикатор статуса."""
        if path is None:
            path = self.model_path_edit.text()

        if not path:
            self.status_label.setText("")
            return

        if os.path.exists(path):
            # Проверяем наличие checkpoint
            checkpoint = os.path.join(path, "checkpoint")
            if os.path.exists(checkpoint):
                self.status_label.setText("✅")
                self.status_label.setStyleSheet(STYLES["status_ok"])
                self.status_label.setToolTip(self.tr("Модель найдена"))
            else:
                self.status_label.setText("⚠️")
                self.status_label.setStyleSheet(STYLES["status_warning"])
                self.status_label.setToolTip(
                    self.tr("Папка существует, но checkpoint не найден")
                )
        else:
            self.status_label.setText("❌")
            self.status_label.setStyleSheet(STYLES["status_error"])
            self.status_label.setToolTip(self.tr("Путь не существует"))

    def _update_ui_state(self):
        """Обновляет состояние UI элементов."""
        enabled = self.enabled_checkbox.isChecked()
        self.model_path_edit.setEnabled(enabled)
        self.browse_button.setEnabled(enabled)
        self.models_list.setEnabled(enabled)
        self.use_button.setEnabled(enabled)
        self.download_ru_button.setEnabled(enabled)
        self.download_en_button.setEnabled(enabled)
        self.download_de_button.setEnabled(enabled)
        self.refresh_button.setEnabled(enabled)

    def refresh_models(self, models_dir: str = None):
        """Обновляет список установленных моделей."""
        self.models_list.clear()

        if models_dir is None:
            models_dir = os.fspath(get_vosk_models_dir())
        else:
            models_dir = os.fspath(models_dir)

        if not os.path.exists(models_dir):
            return

        from PySide6.QtWidgets import QListWidgetItem

        for item_name in os.listdir(models_dir):
            item_path = os.path.join(models_dir, item_name)
            if os.path.isdir(item_path) and "recasepunc" in item_name.lower():
                # Вычисляем размер
                size_mb = self._get_folder_size_mb(item_path)
                display_text = f"{item_name} ({size_mb:.0f} MB)"

                list_item = QListWidgetItem(display_text)
                list_item.setData(Qt.UserRole, item_path)
                self.models_list.addItem(list_item)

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

    # Публичные методы для доступа к виджетам
    def is_enabled(self) -> bool:
        return self.enabled_checkbox.isChecked()

    def set_enabled(self, enabled: bool):
        self.enabled_checkbox.setChecked(enabled)
        self._update_ui_state()

    def get_model_path(self) -> str:
        return self.model_path_edit.text()

    def set_model_path(self, path: str):
        self.model_path_edit.setText(path)
