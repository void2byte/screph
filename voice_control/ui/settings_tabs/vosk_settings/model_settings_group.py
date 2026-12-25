"""
Widget of the main Vosk model settings group.
"""

import logging
import os
from PySide6.QtWidgets import (
    QGroupBox,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLineEdit,
    QComboBox,
    QPushButton,
    QLabel,
    QSizePolicy,
    QFileDialog,
)
from PySide6.QtCore import QCoreApplication, Qt, Signal

from .constants import BUTTON_MIN_WIDTH, COMBO_MIN_WIDTH, LINEEDIT_MIN_WIDTH, STYLES

logger = logging.getLogger(__name__)


class ModelSettingsGroup(QGroupBox):
    """Group of main Vosk model settings."""

    # Signals
    model_path_changed = Signal(str)
    browse_requested = Signal()
    test_requested = Signal()
    open_folder_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Настройки Vosk"))
        self._init_ui()

    def _init_ui(self):
        form = QFormLayout(self)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)

        # Model path
        self.model_path_edit = QLineEdit()
        self.model_path_edit.setMinimumWidth(LINEEDIT_MIN_WIDTH)
        self.model_path_edit.setPlaceholderText(self.tr("Укажите путь к модели Vosk"))
        self.model_path_edit.textChanged.connect(self._on_path_changed)

        self.browse_button = QPushButton("...")
        self.browse_button.setFixedWidth(40)
        self.browse_button.setToolTip(self.tr("Выбрать папку с моделью Vosk"))
        self.browse_button.clicked.connect(self._on_browse)

        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)

        path_layout = QHBoxLayout()
        path_layout.addWidget(self.model_path_edit, 1)
        path_layout.addWidget(self.browse_button)
        path_layout.addWidget(self.status_label)

        self.label_model_path = QLabel(self.tr("Путь к модели:"))
        form.addRow(self.label_model_path, path_layout)

        # Operating mode
        self.mode_combo = QComboBox()
        self.mode_combo.setMinimumWidth(COMBO_MIN_WIDTH)
        self.mode_combo.addItem(self.tr("Пакетный (Batch)"), "batch")
        self.mode_combo.addItem(self.tr("Потоковый (Streaming)"), "streaming")
        self.mode_combo.setToolTip(
            self.tr(
                "Выберите режим работы распознавания.\n"
                "Потоковый режим позволяет получать результаты в реальном времени."
            )
        )
        self.label_mode = QLabel(self.tr("Режим работы:"))
        form.addRow(self.label_mode, self.mode_combo)

        # Sample rate
        self.sample_rate_combo = QComboBox()
        self.sample_rate_combo.setMinimumWidth(COMBO_MIN_WIDTH)
        self.sample_rate_combo.setToolTip(
            self.tr(
                "Убедитесь, что выбранная частота дискретизации соответствует модели Vosk."
            )
        )
        self.label_sample_rate = QLabel(self.tr("Частота дискретизации (Гц):"))
        form.addRow(self.label_sample_rate, self.sample_rate_combo)

        # Buttons for checking and opening the folder
        buttons_layout = QHBoxLayout()

        self.test_button = QPushButton(self.tr("Проверить модель"))
        self.test_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.test_button.setToolTip(
            self.tr("Проверить корректность модели и возможность её загрузки.")
        )
        self.test_button.clicked.connect(self.test_requested.emit)

        self.open_folder_button = QPushButton(self.tr("Открыть папку моделей"))
        self.open_folder_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.open_folder_button.setToolTip(
            self.tr("Открыть папку со скачанными моделями в проводнике")
        )
        self.open_folder_button.clicked.connect(self.open_folder_requested.emit)

        buttons_layout.addWidget(self.test_button)
        buttons_layout.addWidget(self.open_folder_button)
        buttons_layout.addStretch()

        form.addRow(QLabel(""), buttons_layout)

        # Hidden language combo box (for compatibility)
        self.language_combo = QComboBox()
        self.language_combo.setVisible(False)

    def _on_path_changed(self, path: str):
        self.model_path_changed.emit(path)
        self._update_status(path)

    def _on_browse(self):
        path = QFileDialog.getExistingDirectory(
            self,
            self.tr("Выберите папку с моделью Vosk"),
            self.model_path_edit.text() or "",
        )
        if path:
            self.model_path_edit.setText(path)

    def _update_status(self, path: str = None):
        """Updates the model status indicator."""
        if path is None:
            path = self.model_path_edit.text()

        if not path:
            self.status_label.setText("")
            return

        if os.path.exists(path):
            # Check that the main model files are present
            has_model_files = any(
                os.path.exists(os.path.join(path, f))
                for f in ["am", "graph", "conf", "ivector"]
            )

            if has_model_files:
                self.status_label.setText("OK")
                self.status_label.setStyleSheet(STYLES["status_ok"])
                self.status_label.setToolTip(self.tr("Модель найдена"))
            else:
                self.status_label.setText("!")
                self.status_label.setStyleSheet(STYLES["status_warning"])
                self.status_label.setToolTip(
                    self.tr("Папка существует, но файлы модели не найдены")
                )
        else:
            self.status_label.setText(self.tr("Нет"))
            self.status_label.setStyleSheet(STYLES["status_error"])
            self.status_label.setToolTip(self.tr("Путь не существует"))

    def populate_sample_rates(self):
        """Fills the list of sample rates."""
        self.sample_rate_combo.clear()
        rates = [8000, 16000, 22050, 44100, 48000]
        for rate in rates:
            self.sample_rate_combo.addItem(str(rate), rate)
        # 16000 by default
        self.sample_rate_combo.setCurrentIndex(1)

    def populate_languages(self):
        """Fills the hidden language list."""
        self.language_combo.clear()
        languages = [
            ("auto", self.tr("Авто (определить по модели)")),
            ("ru", QCoreApplication.translate("VoiceMessages", "Русский")),
            ("en", "English"),
            ("de", "Deutsch"),
        ]
        for code, name in languages:
            self.language_combo.addItem(name, code)

    # Public methods
    def get_model_path(self) -> str:
        return self.model_path_edit.text()

    def set_model_path(self, path: str):
        self.model_path_edit.setText(path)

    def get_mode(self) -> str:
        return self.mode_combo.currentData() or "batch"

    def set_mode(self, mode: str):
        for i in range(self.mode_combo.count()):
            if self.mode_combo.itemData(i) == mode:
                self.mode_combo.setCurrentIndex(i)
                break

    def get_sample_rate(self) -> int:
        return self.sample_rate_combo.currentData() or 16000

    def set_sample_rate(self, rate: int):
        for i in range(self.sample_rate_combo.count()):
            if self.sample_rate_combo.itemData(i) == rate:
                self.sample_rate_combo.setCurrentIndex(i)
                break

    def get_language(self) -> str:
        return self.language_combo.currentData() or "ru"

    def set_language(self, lang: str):
        for i in range(self.language_combo.count()):
            if self.language_combo.itemData(i) == lang:
                self.language_combo.setCurrentIndex(i)
                break
