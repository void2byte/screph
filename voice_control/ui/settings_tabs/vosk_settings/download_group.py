"""
Widget of the Vosk model download group.
"""

import logging
from PySide6.QtWidgets import (
    QGroupBox,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QComboBox,
    QPushButton,
    QProgressBar,
    QLabel,
    QSizePolicy,
)
from PySide6.QtCore import QCoreApplication, Qt, Signal

from .constants import BUTTON_MIN_WIDTH, COMBO_MIN_WIDTH

logger = logging.getLogger(__name__)


class DownloadModelsGroup(QGroupBox):
    """Group for downloading Vosk models."""

    # Signals
    download_requested = Signal(dict)  # model_data
    quick_download_ru = Signal()
    quick_download_en = Signal()
    help_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Скачивание модели"))
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # Quick actions
        quick_layout = QHBoxLayout()

        self.quick_ru_button = QPushButton(self.tr("Скачать small RU"))
        self.quick_ru_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.quick_ru_button.setToolTip(
            self.tr("Скачать vosk-model-small-ru-0.22 (45 MB)")
        )
        self.quick_ru_button.clicked.connect(self.quick_download_ru.emit)

        self.quick_en_button = QPushButton(self.tr("Скачать small EN"))
        self.quick_en_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.quick_en_button.setToolTip(
            self.tr("Скачать vosk-model-small-en-us-0.15 (40 MB)")
        )
        self.quick_en_button.clicked.connect(self.quick_download_en.emit)

        self.quick_help_button = QPushButton(self.tr("Быстрая справка"))
        self.quick_help_button.setMinimumWidth(BUTTON_MIN_WIDTH)
        self.quick_help_button.clicked.connect(self.help_requested.emit)

        quick_layout.addWidget(self.quick_ru_button)
        quick_layout.addWidget(self.quick_en_button)
        quick_layout.addWidget(self.quick_help_button)
        quick_layout.addStretch()
        layout.addLayout(quick_layout)

        # Model selection form
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Language filter
        self.lang_filter_combo = QComboBox()
        self.lang_filter_combo.setMinimumWidth(COMBO_MIN_WIDTH)
        self.lang_filter_combo.currentIndexChanged.connect(self._on_lang_filter_changed)
        self.lang_filter_label = QLabel(self.tr("Язык модели:"))
        form.addRow(self.lang_filter_label, self.lang_filter_combo)

        # Model selection
        self.model_selection_combo = QComboBox()
        self.model_selection_combo.setMinimumWidth(COMBO_MIN_WIDTH)
        self.model_selection_combo.setToolTip(
            self.tr("Выберите модель из списка доступных для скачивания.")
        )
        self.model_selection_label = QLabel(self.tr("Выберите модель:"))
        form.addRow(self.model_selection_label, self.model_selection_combo)

        layout.addLayout(form)

        # Download button
        download_layout = QHBoxLayout()
        self.download_button = QPushButton(self.tr("Скачать выбранную"))
        self.download_button.setMinimumWidth(BUTTON_MIN_WIDTH + 50)
        self.download_button.setToolTip(
            self.tr("Скачать и распаковать выбранную модель")
        )
        self.download_button.clicked.connect(self._on_download_clicked)
        download_layout.addWidget(self.download_button)
        download_layout.addStretch()
        layout.addLayout(download_layout)

        # Progress
        progress_layout = QHBoxLayout()
        self.progress_label = QLabel("")
        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimumWidth(300)
        self.progress_bar.setVisible(False)
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar, 1)
        layout.addLayout(progress_layout)

    def _on_lang_filter_changed(self, index):
        """Language filter change handler."""
        pass  # Will be connected to an external handler

    def _on_download_clicked(self):
        """Download button click handler."""
        index = self.model_selection_combo.currentIndex()
        if index > 0:  # Skip the placeholder
            model_data = self.model_selection_combo.currentData()
            if model_data:
                self.download_requested.emit(model_data)

    def set_models(self, models: list):
        """Sets the list of models to choose from."""
        self.model_selection_combo.clear()
        self.model_selection_combo.addItem(self.tr("Выберите модель..."), None)

        for model in models:
            name = model.get("name", "Unknown")
            size = model.get("size", "")
            obsolete = model.get("obsolete", False)

            if obsolete:
                display = QCoreApplication.translate(
                    "VoiceMessages",
                    "{name} ({size}) [устарела]",
                ).format(name=name, size=size)
            else:
                display = f"{name} ({size})"

            self.model_selection_combo.addItem(display, model)

    def set_languages(self, languages: list):
        """Sets the list of languages for the filter."""
        self.lang_filter_combo.clear()
        self.lang_filter_combo.addItem(self.tr("Все языки"), "all")

        for lang_code, lang_name in languages:
            self.lang_filter_combo.addItem(lang_name, lang_code)

    def show_progress(self, show: bool = True):
        """Shows/hides the progress bar."""
        self.progress_bar.setVisible(show)
        self.download_button.setEnabled(not show)
        self.quick_ru_button.setEnabled(not show)
        self.quick_en_button.setEnabled(not show)

    def set_progress(self, value: int, maximum: int = 100):
        """Sets the progress value."""
        self.progress_bar.setMaximum(maximum)
        self.progress_bar.setValue(value)

    def set_progress_text(self, text: str):
        """Sets the progress text."""
        self.progress_label.setText(text)
