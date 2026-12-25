"""Vosk model loading dialog with progress and cancellation."""

from ui_common import notifications

import logging
import os
import time
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
)
from PySide6.QtCore import Signal, QTimer
import json

from utils.qt_threading import is_qt_gui_thread, require_qt_gui_thread
from voice_control.utils.cooperative_loader_worker import (
    CooperativeLoaderWorker,
)

logger = logging.getLogger(__name__)

_avg_bytes_per_sec = 50 * 1024 * 1024
Model = None
KaldiRecognizer = None


def _load_vosk_classes():
    """Import the provider SDK only for an explicit model-load operation."""

    global Model, KaldiRecognizer
    if Model is None or KaldiRecognizer is None:
        from vosk import KaldiRecognizer as VoskKaldiRecognizer
        from vosk import Model as VoskModel

        Model = VoskModel
        KaldiRecognizer = VoskKaldiRecognizer

    return Model, KaldiRecognizer


def _estimate_dir_size_bytes(path: str) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                fp = os.path.join(root, name)
                total += os.path.getsize(fp)
            except OSError:
                continue
    return total


class ModelLoadingDialog(QDialog):
    """Dialog showing the Vosk model loading progress."""

    def __init__(self, model_path, parent=None):
        super().__init__(parent)
        self.model_path = model_path
        self.model = None
        self.recognizer = None
        self.loading_thread = None
        self.cancelled = False
        self._progress_timer = None
        self._start_time = None
        self._expected_duration = None
        self._model_size_bytes = 0
        self.eta_label = None

        self.setWindowTitle(self.tr("Загрузка модели Vosk"))
        self.setModal(True)
        self.setMinimumSize(360, 150)
        self.resize(420, 170)

        self._init_ui()
        self._start_loading()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        self.info_label = QLabel(
            self.tr("Загрузка модели: {model_name}").format(
                model_name=os.path.basename(self.model_path)
            )
        )
        self.info_label.setWordWrap(True)
        layout.addWidget(self.info_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)
        self.eta_label = QLabel(self.tr("Оценка времени загрузки..."))
        layout.addWidget(self.eta_label)

        # Buttons
        button_layout = QHBoxLayout()
        self.cancel_button = QPushButton(self.tr("Отмена"))
        self.cancel_button.clicked.connect(self._cancel_loading)
        button_layout.addStretch()
        button_layout.addWidget(self.cancel_button)
        layout.addLayout(button_layout)

    def _start_loading(self):
        """Starts model loading in a separate thread."""
        self._model_size_bytes = _estimate_dir_size_bytes(self.model_path)
        if self._model_size_bytes > 0 and _avg_bytes_per_sec > 0:
            self._expected_duration = max(
                3.0, self._model_size_bytes / float(_avg_bytes_per_sec)
            )
        else:
            self._expected_duration = 10.0

        self._start_time = time.monotonic()

        logger.info(
            "VoskModelLoading: estimated size=%d bytes, expected_duration=%.2f s for '%s'",
            self._model_size_bytes,
            self._expected_duration,
            self.model_path,
        )

        if self.eta_label is not None and self._expected_duration is not None:
            self.eta_label.setText(
                self.tr("Оставшееся время: ~{:.0f} c").format(self._expected_duration)
            )

        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(100)
        self._progress_timer.timeout.connect(self._update_progress)
        self._progress_timer.start()

        self.loading_thread = ModelLoadingThread(self.model_path)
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

    def _update_progress(self):
        if self._start_time is None or self._expected_duration is None:
            return
        elapsed = time.monotonic() - self._start_time
        if self.loading_thread is not None and not self.loading_thread.isRunning():
            self.progress_bar.setValue(100)
            if self._progress_timer is not None:
                self._progress_timer.stop()
            return
        ratio = (
            elapsed / self._expected_duration if self._expected_duration > 0 else 0.0
        )
        value = int(max(0.0, min(99.0, ratio * 100.0)))
        self.progress_bar.setValue(value)
        if self.eta_label is not None and self._expected_duration is not None:
            remaining = max(0.0, self._expected_duration - elapsed)
            if remaining > 60:
                mins = int(remaining // 60)
                self.eta_label.setText(
                    self.tr("Оставшееся время: ~{} мин").format(mins)
                )
            else:
                self.eta_label.setText(
                    self.tr("Оставшееся время: ~{:.0f} c").format(remaining)
                )

    def _cancel_loading(self):
        """Cancels model loading."""
        self.reject()

    def reject(self):
        self.cancelled = True
        if self._progress_timer is not None:
            self._progress_timer.stop()
        if self.loading_thread and self.loading_thread.isRunning():
            self.loading_thread.requestInterruption()
        super().reject()

    def _on_model_loaded(self, model, recognizer):
        """Handler of successful model loading."""
        if not self.cancelled:
            self.model = model
            self.recognizer = recognizer
            if self._progress_timer is not None:
                self._progress_timer.stop()
            self.progress_bar.setValue(100)
            try:
                global _avg_bytes_per_sec
                if self._model_size_bytes > 0 and self._start_time is not None:
                    elapsed = max(0.1, time.monotonic() - self._start_time)
                    speed = self._model_size_bytes / elapsed
                    if speed > 1_000_000:
                        _avg_bytes_per_sec = int(0.7 * _avg_bytes_per_sec + 0.3 * speed)
                    logger.info(
                        "VoskModelLoading: loaded '%s' size=%d bytes, "
                        "estimated=%.2f s, actual=%.2f s, speed=%.2f MB/s, avg_speed=%.2f MB/s",
                        self.model_path,
                        self._model_size_bytes,
                        (
                            self._expected_duration
                            if self._expected_duration is not None
                            else -1.0
                        ),
                        elapsed,
                        speed / (1024 * 1024),
                        _avg_bytes_per_sec / (1024 * 1024),
                    )
                    if self.eta_label is not None:
                        self.eta_label.setText(
                            self.tr("Загрузка завершена за {:.1f} c").format(elapsed)
                        )
            except Exception:
                pass
            self.accept()

    def _on_loading_error(self, error_message):
        """Model loading error handler."""
        if not self.cancelled:
            if self._progress_timer is not None:
                self._progress_timer.stop()
            if self.eta_label is not None and self._start_time is not None:
                elapsed = max(0.0, time.monotonic() - self._start_time)
                self.eta_label.setText(
                    self.tr("Загрузка прервана ({} c)").format(int(elapsed))
                )
            notifications.critical(
                self.parentWidget(),
                self.tr("Ошибка загрузки модели"),
                self.tr("Не удалось загрузить модель Vosk:\n{error}").format(
                    error=error_message
                ),
            )
            self.reject()

    def get_model_and_recognizer(self):
        """Returns the loaded model and recognizer."""
        return self.model, self.recognizer


class ModelLoadingThread(CooperativeLoaderWorker):
    """Thread for loading a Vosk model."""

    model_loaded = Signal(object, object)  # model, recognizer
    loading_error = Signal(str)

    def __init__(self, model_path):
        super().__init__(worker_name="VoskSettingsModelLoad")
        self.model_path = model_path

    def run(self):
        """Loads a Vosk model in a separate thread."""
        try:
            if self.isInterruptionRequested():
                return
            Model, KaldiRecognizer = _load_vosk_classes()
            logger.info(f"Starting to load the Vosk model: {self.model_path}")

            # Check that the path exists
            if not os.path.exists(self.model_path):
                raise FileNotFoundError(
                    QCoreApplication.translate(
                        "VoiceMessages",
                        "Путь к модели не существует: {model_path}",
                    ).format(model_path=self.model_path)
                )

            if not os.path.isdir(self.model_path):
                raise ValueError(
                    QCoreApplication.translate(
                        "VoiceMessages",
                        "Путь к модели должен быть директорией: {model_path}",
                    ).format(model_path=self.model_path)
                )

            # Load the model (this may take a long time)
            model = Model(self.model_path)
            if self.isInterruptionRequested():
                return

            # Create a recognizer with a sample rate of 16000 Hz
            recognizer = KaldiRecognizer(model, 16000)
            if self.isInterruptionRequested():
                return

            # Move the successful-load log to the manager level
            # to avoid duplicates (one INFO log for the whole process)
            logger.debug(f"Vosk model loaded successfully: {self.model_path}")
            self.model_loaded.emit(model, recognizer)

        except Exception as e:
            if self.isInterruptionRequested():
                return
            error_msg = str(e)
            logger.error(f"Error while loading the Vosk model: {error_msg}")
            self.loading_error.emit(error_msg)


class VoskModelTester:
    """Class for testing Vosk model loading."""

    @staticmethod
    def test_model_loading(model_path, parent_widget=None):
        """
        Tests Vosk model loading while showing a progress dialog.

        Args:
            model_path (str): Path to the Vosk model
            parent_widget: Parent widget for the dialog

        Returns:
            tuple: (success, model, recognizer) where success is bool,
                   model and recognizer are Vosk objects or None on error
        """
        if not require_qt_gui_thread("show Vosk model loading dialog", logger):
            return False, None, None

        dialog = ModelLoadingDialog(model_path, parent_widget)
        result = dialog.exec()

        if result == QDialog.Accepted:
            model, recognizer = dialog.get_model_and_recognizer()
            return True, model, recognizer
        else:
            return False, None, None

    @staticmethod
    def validate_model_path(model_path):
        """
        Checks that the path to the Vosk model is valid.

        Args:
            model_path (str): Path to the model

        Returns:
            tuple: (is_valid, error_message)
        """
        if not model_path or not model_path.strip():
            return False, QCoreApplication.translate("VoiceMessages", "Путь к модели не указан")

        if not os.path.exists(model_path):
            return False, QCoreApplication.translate(
                "VoiceMessages",
                "Путь к модели не существует: {model_path}",
            ).format(model_path=model_path)

        if not os.path.isdir(model_path):
            return False, QCoreApplication.translate(
                "VoiceMessages",
                "Путь к модели должен быть директорией: {model_path}",
            ).format(model_path=model_path)

        # Check that the main model files are present
        required_files = ["am", "graph", "ivector"]  # Main components of a Vosk model
        missing_components = []

        for component in required_files:
            component_path = os.path.join(model_path, component)
            if not os.path.exists(component_path):
                missing_components.append(component)

        if missing_components:
            return (
                False,
                QCoreApplication.translate(
                    "VoiceMessages",
                    "В модели отсутствуют компоненты: {items}",
                ).format(items=', '.join(missing_components)),
            )

        return True, ""


class VoskModelManager:
    """Manager for working with Vosk models (singleton).

    Caches the loaded model globally to avoid reloading it
    every time a VoskSpeechRecognizer is created.
    """

    _instance = None

    def __new__(cls):
        """Singleton implementation."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        # Initialize only once
        if self._initialized:
            return
        self._initialized = True

        self.current_model = None
        self.current_recognizer = None
        self.current_model_path = None
        logger.info("VoskModelManager: initialized (singleton)")

    @classmethod
    def instance(cls):
        """Returns the single manager instance."""
        return cls()

    def load_model(self, model_path, parent_widget=None, show_dialog=True):
        """
        Loads a Vosk model.

        Args:
            model_path (str): Path to the model
            parent_widget: Parent widget for dialogs
            show_dialog (bool): Whether to show the progress dialog

        Returns:
            bool: True if the model was loaded successfully
        """
        # Check that the path is valid
        is_valid, error_msg = VoskModelTester.validate_model_path(model_path)
        if not is_valid:
            if parent_widget and is_qt_gui_thread():
                notifications.warning(
                    parent_widget,
                    QCoreApplication.translate(
                        "VoskModelManager", "Ошибка модели"
                    ),
                    error_msg,
                )
            elif parent_widget:
                require_qt_gui_thread("show Vosk model validation warning", logger)
            return False

        # If the model is already loaded and the path is the same, do not reload
        if (
            self.current_model
            and self.current_recognizer
            and self.current_model_path == model_path
        ):
            logger.info(f"Model is already loaded: {model_path}")
            return True

        if show_dialog and not is_qt_gui_thread():
            logger.error(
                "Vosk model loading dialog requested from non-GUI thread; "
                "loading synchronously without dialog: %s",
                model_path,
            )
            show_dialog = False

        if show_dialog:
            success, model, recognizer = VoskModelTester.test_model_loading(
                model_path, parent_widget
            )
        else:
            try:
                Model, KaldiRecognizer = _load_vosk_classes()
                model = Model(model_path)
                recognizer = KaldiRecognizer(model, 16000)
                success = True
            except Exception as e:
                logger.error(f"Error loading the model: {e}")
                success = False
                model = None
                recognizer = None

        if success:
            self.current_model = model
            self.current_recognizer = recognizer
            self.current_model_path = model_path
            logger.info(f"Vosk model loaded successfully: {model_path}")
            return True
        else:
            return False

    def get_model_info(self):
        """Returns information about the current model."""
        if self.current_model_path:
            return {
                "path": self.current_model_path,
                "name": os.path.basename(self.current_model_path),
                "loaded": self.current_model is not None,
            }
        return None

    def is_model_loaded(self):
        """Checks whether the model is loaded."""
        return self.current_model is not None and self.current_recognizer is not None

    def get_recognizer(self):
        """Returns the current recognizer."""
        return self.current_recognizer

    def unload_model(self):
        """Unloads the current model."""
        self.current_model = None
        self.current_recognizer = None
        self.current_model_path = None
        logger.info("Vosk model unloaded")
