"""Punctuation model loading dialog with progress and the option to cancel."""

from ui_common import notifications
from ui_common.palette import make_secondary

import logging
import os
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
)
from PySide6.QtCore import QCoreApplication, Qt, QTimer, Signal

from utils.qt_threading import require_qt_gui_thread
from voice_control.utils.cooperative_loader_worker import (
    CooperativeLoaderWorker,
)

logger = logging.getLogger(__name__)


class PunctuationModelLoadingDialog(QDialog):
    """Dialog for showing the progress of punctuation model loading."""

    def __init__(self, model_path: str, language: str = "ru", parent=None):
        super().__init__(parent)
        self.model_path = model_path
        self.language = language
        self.restorer = None
        self.loading_thread = None
        self.cancelled = False
        self.success = False

        self.setWindowTitle(self.tr("Загрузка модели пунктуации"))
        self.setModal(True)
        self.setMinimumSize(400, 180)
        self.resize(480, 200)

        self._init_ui()
        self._start_loading()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # Title
        title_label = QLabel(self.tr("Загрузка модели восстановления пунктуации"))
        title_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        title_label.setWordWrap(True)
        layout.addWidget(title_label)

        # Information label
        model_name = (
            os.path.basename(self.model_path)
            if self.model_path
            else f"HuggingFace ({self.language})"
        )
        self.info_label = QLabel(self.tr("Модель: {}").format(model_name))
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setWordWrap(True)
        self.info_label.setToolTip(self.tr("Имя загружаемой модели пунктуации"))
        layout.addWidget(self.info_label)

        # Status
        self.status_label = QLabel(self.tr("Инициализация..."))
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        make_secondary(self.status_label)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        # Progress bar (indeterminate)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Indeterminate progress
        self.progress_bar.setToolTip(
            self.tr("Загрузка модели пунктуации (~1.5 GB RAM)")
        )
        layout.addWidget(self.progress_bar)

        # Buttons
        button_layout = QHBoxLayout()
        self.cancel_button = QPushButton(self.tr("Отмена"))
        self.cancel_button.setToolTip(self.tr("Отменить загрузку модели"))
        self.cancel_button.clicked.connect(self._cancel_loading)
        button_layout.addStretch()
        button_layout.addWidget(self.cancel_button)
        layout.addLayout(button_layout)

    def _start_loading(self):
        """Starts model loading in a separate thread."""
        self.loading_thread = PunctuationModelLoadingThread(
            self.model_path, self.language
        )
        self.loading_thread.status_update.connect(self._on_status_update)
        self.loading_thread.model_loaded.connect(self._on_model_loaded)
        self.loading_thread.loading_error.connect(self._on_loading_error)
        try:
            self.loading_thread.start()
        except RuntimeError as exc:
            message = str(exc)
            QTimer.singleShot(
                0,
                lambda: self._on_loading_error(message),
            )

    def _cancel_loading(self):
        """Cancels model loading."""
        self.reject()

    def reject(self):
        self.cancelled = True
        if self.loading_thread and self.loading_thread.isRunning():
            self.loading_thread.requestInterruption()
        super().reject()

    def _on_status_update(self, status: str):
        """Updates the loading status."""
        self.status_label.setText(status)

    def _on_model_loaded(self, restorer):
        """Handler of successful model loading."""
        if not self.cancelled:
            self.restorer = restorer
            self.success = True
            self.accept()

    def _on_loading_error(self, error_message: str):
        """Model loading error handler."""
        if not self.cancelled:
            notifications.critical(
                self.parentWidget(),
                self.tr("Ошибка загрузки модели пунктуации"),
                self.tr("Не удалось загрузить модель пунктуации:\n{}").format(error_message),
            )
            self.reject()

    def get_restorer(self):
        """Returns the loaded PunctuationRestorer."""
        return self.restorer

    def is_successful(self):
        """Returns True if the model was loaded successfully."""
        return self.success and self.restorer is not None


class PunctuationModelLoadingThread(CooperativeLoaderWorker):
    """Thread for loading the punctuation model."""

    status_update = Signal(str)
    model_loaded = Signal(object)  # PunctuationRestorer
    loading_error = Signal(str)

    def __init__(self, model_path: str, language: str = "ru"):
        super().__init__(worker_name="PunctuationSettingsModelLoad")
        self.model_path = model_path
        self.language = language

    def run(self):
        """Loads the punctuation model in a separate thread."""
        try:
            if self.isInterruptionRequested():
                return
            logger.info(
                f"[PunctuationLoader] Starting to load the model: path={self.model_path}, lang={self.language}"
            )

            self.status_update.emit(QCoreApplication.translate(
                "VoiceMessages",
                "Импорт модуля пунктуации...",
            ))

            from voice_control.utils.punctuation_restorer import PunctuationRestorer
            if self.isInterruptionRequested():
                return

            # Do not forcibly clear the cache: the load flags are kept
            # Clear only the instances to create a new one

            self.status_update.emit(QCoreApplication.translate(
                "VoiceMessages",
                "Создание PunctuationRestorer...",
            ))

            # Create the restorer
            if self.model_path and os.path.exists(self.model_path):
                restorer = PunctuationRestorer(model_path=self.model_path)
            else:
                restorer = PunctuationRestorer(language=self.language)
            if self.isInterruptionRequested():
                return

            self.status_update.emit(
                QCoreApplication.translate(
                    "VoiceMessages",
                    "Загрузка модели в память (может занять 30-60 сек)...",
                )
            )

            # Initiate model loading by calling restore()
            restorer.restore("тест загрузки модели")
            if self.isInterruptionRequested():
                return

            # Check that the ML model is loaded
            if hasattr(restorer, "_use_simple_rules") and restorer._use_simple_rules:
                logger.error("[PunctuationLoader] Model did not load. The restorer is using simple rules.")
                self.loading_error.emit(QCoreApplication.translate(
                    "VoiceMessages",
                    "ML модель не загружена, используются простые правила",
                ))
                return

            has_pipeline = (
                hasattr(restorer, "_pipeline") and restorer._pipeline is not None
            )
            has_predictor = (
                hasattr(restorer, "_predictor") and restorer._predictor is not None
            )

            if not has_pipeline and not has_predictor:
                logger.error("[PunctuationLoader] Neither the pipeline nor the predictor was initialized.")
                self.loading_error.emit(QCoreApplication.translate(
                    "VoiceMessages",
                    "Ни pipeline, ни predictor не инициализированы",
                ))
                return

            model_type = "recasepunc" if has_predictor else "HuggingFace"
            logger.info("[PunctuationLoader] Loaded %s successfully.", model_type)

            self.status_update.emit(QCoreApplication.translate(
                "VoiceMessages",
                "Модель {model_type} загружена успешно!",
            ).format(model_type=model_type))
            self.model_loaded.emit(restorer)

        except Exception as e:
            if self.isInterruptionRequested():
                return
            error_msg = str(e)
            logger.error(
                f"[PunctuationLoader] Loading error: {error_msg}", exc_info=True
            )
            self.loading_error.emit(error_msg)


def load_punctuation_model_with_dialog(
    model_path: str, language: str = "ru", parent=None
):
    """
    Loads the punctuation model, showing a progress dialog.

    Args:
        model_path: Path to a local model (or None for HuggingFace)
        language: Language code (ru, en, de)
        parent: Parent widget

    Returns:
        tuple: (success: bool, restorer: PunctuationRestorer or None)
    """
    from voice_control.utils.punctuation_restorer import PunctuationRestorer

    # Check whether a model with the same path is already loaded
    check_path = model_path if model_path else language
    if PunctuationRestorer.is_model_loaded(check_path):
        logger.info(f"[PunctuationLoader] The model is already loaded: {check_path}")
        # Return the existing instance
        restorer = PunctuationRestorer(model_path=model_path, language=language)
        return True, restorer

    # The model is not loaded: show the dialog
    if not require_qt_gui_thread("show punctuation model loading dialog", logger):
        return False, None

    dialog = PunctuationModelLoadingDialog(model_path, language, parent)
    result = dialog.exec()

    if result == QDialog.Accepted and dialog.is_successful():
        return True, dialog.get_restorer()
    else:
        return False, None
