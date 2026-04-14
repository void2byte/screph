"""Диалог загрузки модели Vosk с прогрессом и возможностью отмены."""

import logging
import os
import time
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QMessageBox,
)
from PySide6.QtCore import Signal, QThread, QTimer
from vosk import Model, KaldiRecognizer
import json

logger = logging.getLogger(__name__)

_avg_bytes_per_sec = 50 * 1024 * 1024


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
    """Диалог для отображения прогресса загрузки модели Vosk."""

    """Диалог для отображения прогресса загрузки модели Vosk."""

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
        self.setFixedSize(400, 150)

        self._init_ui()
        self._start_loading()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        self.info_label = QLabel(
            self.tr(f"Загрузка модели: {os.path.basename(self.model_path)}")
        )
        layout.addWidget(self.info_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)
        self.eta_label = QLabel(self.tr("Оценка времени загрузки..."))
        layout.addWidget(self.eta_label)

        # Кнопки
        button_layout = QHBoxLayout()
        self.cancel_button = QPushButton(self.tr("Отмена"))
        self.cancel_button.clicked.connect(self._cancel_loading)
        button_layout.addStretch()
        button_layout.addWidget(self.cancel_button)
        layout.addLayout(button_layout)

    def _start_loading(self):
        """Запускает загрузку модели в отдельном потоке."""
        global _avg_bytes_per_sec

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
        self.loading_thread.start()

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
        """Отменяет загрузку модели."""
        self.cancelled = True
        if self.loading_thread and self.loading_thread.isRunning():
            self.loading_thread.terminate()
            self.loading_thread.wait(3000)  # Ждем 3 секунды
        self.reject()

    def _on_model_loaded(self, model, recognizer):
        """Обработчик успешной загрузки модели."""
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
        """Обработчик ошибки загрузки модели."""
        if not self.cancelled:
            if self._progress_timer is not None:
                self._progress_timer.stop()
            if self.eta_label is not None and self._start_time is not None:
                elapsed = max(0.0, time.monotonic() - self._start_time)
                self.eta_label.setText(
                    self.tr("Загрузка прервана ({} c)").format(int(elapsed))
                )
            QMessageBox.critical(
                self,
                self.tr("Ошибка загрузки модели"),
                f"Не удалось загрузить модель Vosk:\n{error_message}",
            )
            self.reject()

    def get_model_and_recognizer(self):
        """Возвращает загруженную модель и распознаватель."""
        return self.model, self.recognizer


class ModelLoadingThread(QThread):
    """Поток для загрузки модели Vosk."""

    model_loaded = Signal(object, object)  # model, recognizer
    loading_error = Signal(str)

    def __init__(self, model_path):
        super().__init__()
        self.model_path = model_path

    def run(self):
        """Загружает модель Vosk в отдельном потоке."""
        try:
            logger.info(f"Начало загрузки модели Vosk: {self.model_path}")

            # Проверяем существование пути
            if not os.path.exists(self.model_path):
                raise FileNotFoundError(
                    f"Путь к модели не существует: {self.model_path}"
                )

            if not os.path.isdir(self.model_path):
                raise ValueError(
                    f"Путь к модели должен быть директорией: {self.model_path}"
                )

            # Загружаем модель (это может занять много времени)
            model = Model(self.model_path)

            # Создаем распознаватель с частотой дискретизации 16000 Гц
            recognizer = KaldiRecognizer(model, 16000)

            # Переносим лог успешной загрузки на уровень менеджера,
            # чтобы избежать дублей (один INFO-лог на весь процесс)
            logger.debug(f"Модель Vosk успешно загружена: {self.model_path}")
            self.model_loaded.emit(model, recognizer)

        except Exception as e:
            error_msg = str(e)
            logger.error(f"Ошибка при загрузке модели Vosk: {error_msg}")
            self.loading_error.emit(error_msg)


class VoskModelTester:
    """Класс для тестирования загрузки модели Vosk."""

    @staticmethod
    def test_model_loading(model_path, parent_widget=None):
        """
        Тестирует загрузку модели Vosk с отображением диалога прогресса.

        Args:
            model_path (str): Путь к модели Vosk
            parent_widget: Родительский виджет для диалога

        Returns:
            tuple: (success, model, recognizer) где success - bool,
                   model и recognizer - объекты Vosk или None при ошибке
        """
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
        Проверяет корректность пути к модели Vosk.

        Args:
            model_path (str): Путь к модели

        Returns:
            tuple: (is_valid, error_message)
        """
        if not model_path or not model_path.strip():
            return False, "Путь к модели не указан"

        if not os.path.exists(model_path):
            return False, f"Путь к модели не существует: {model_path}"

        if not os.path.isdir(model_path):
            return False, f"Путь к модели должен быть директорией: {model_path}"

        # Проверяем наличие основных файлов модели
        required_files = ["am", "graph", "ivector"]  # Основные компоненты модели Vosk
        missing_components = []

        for component in required_files:
            component_path = os.path.join(model_path, component)
            if not os.path.exists(component_path):
                missing_components.append(component)

        if missing_components:
            return (
                False,
                f"В модели отсутствуют компоненты: {', '.join(missing_components)}",
            )

        return True, ""


class VoskModelManager:
    """Менеджер для работы с моделями Vosk (синглтон).

    Кэширует загруженную модель глобально, чтобы избежать повторной загрузки
    при каждом создании VoskSpeechRecognizer.
    """

    _instance = None

    def __new__(cls):
        """Реализация синглтона."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        # Инициализируем только один раз
        if self._initialized:
            return
        self._initialized = True

        self.current_model = None
        self.current_recognizer = None
        self.current_model_path = None
        logger.info("VoskModelManager: инициализирован (синглтон)")

    @classmethod
    def instance(cls):
        """Возвращает единственный экземпляр менеджера."""
        return cls()

    def load_model(self, model_path, parent_widget=None, show_dialog=True):
        """
        Загружает модель Vosk.

        Args:
            model_path (str): Путь к модели
            parent_widget: Родительский виджет для диалогов
            show_dialog (bool): Показывать ли диалог прогресса

        Returns:
            bool: True если модель успешно загружена
        """
        # Проверяем валидность пути
        is_valid, error_msg = VoskModelTester.validate_model_path(model_path)
        if not is_valid:
            if parent_widget:
                QMessageBox.warning(parent_widget, "Ошибка модели", error_msg)
            return False

        # Если модель уже загружена и путь тот же, не перезагружаем
        if (
            self.current_model
            and self.current_recognizer
            and self.current_model_path == model_path
        ):
            logger.info(f"Модель уже загружена: {model_path}")
            return True

        if show_dialog:
            success, model, recognizer = VoskModelTester.test_model_loading(
                model_path, parent_widget
            )
        else:
            try:
                model = Model(model_path)
                recognizer = KaldiRecognizer(model, 16000)
                success = True
            except Exception as e:
                logger.error(f"Ошибка загрузки модели: {e}")
                success = False
                model = None
                recognizer = None

        if success:
            self.current_model = model
            self.current_recognizer = recognizer
            self.current_model_path = model_path
            logger.info(f"Модель Vosk успешно загружена: {model_path}")
            return True
        else:
            return False

    def get_model_info(self):
        """Возвращает информацию о текущей модели."""
        if self.current_model_path:
            return {
                "path": self.current_model_path,
                "name": os.path.basename(self.current_model_path),
                "loaded": self.current_model is not None,
            }
        return None

    def is_model_loaded(self):
        """Проверяет, загружена ли модель."""
        return self.current_model is not None and self.current_recognizer is not None

    def get_recognizer(self):
        """Возвращает текущий распознаватель."""
        return self.current_recognizer

    def unload_model(self):
        """Выгружает текущую модель."""
        self.current_model = None
        self.current_recognizer = None
        self.current_model_path = None
        logger.info("Модель Vosk выгружена")
