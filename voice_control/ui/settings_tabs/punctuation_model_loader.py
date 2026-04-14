"""Диалог загрузки модели пунктуации с прогрессом и возможностью отмены."""

import logging
import os
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QMessageBox,
)
from PySide6.QtCore import Signal, QThread

logger = logging.getLogger(__name__)


class PunctuationModelLoadingDialog(QDialog):
    """Диалог для отображения прогресса загрузки модели пунктуации."""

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
        self.setFixedSize(450, 180)

        self._init_ui()
        self._start_loading()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # Заголовок
        title_label = QLabel(self.tr("🔤 Загрузка модели восстановления пунктуации"))
        title_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(title_label)

        # Информационная метка
        model_name = (
            os.path.basename(self.model_path)
            if self.model_path
            else f"HuggingFace ({self.language})"
        )
        self.info_label = QLabel(self.tr(f"Модель: {model_name}"))
        self.info_label.setToolTip(self.tr("Имя загружаемой модели пунктуации"))
        layout.addWidget(self.info_label)

        # Статус
        self.status_label = QLabel(self.tr("Инициализация..."))
        self.status_label.setStyleSheet("color: gray;")
        layout.addWidget(self.status_label)

        # Прогресс-бар (неопределенный)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Неопределенный прогресс
        self.progress_bar.setToolTip(
            self.tr("Загрузка модели пунктуации (~1.5 GB RAM)")
        )
        layout.addWidget(self.progress_bar)

        # Кнопки
        button_layout = QHBoxLayout()
        self.cancel_button = QPushButton(self.tr("Отмена"))
        self.cancel_button.setToolTip(self.tr("Отменить загрузку модели"))
        self.cancel_button.clicked.connect(self._cancel_loading)
        button_layout.addStretch()
        button_layout.addWidget(self.cancel_button)
        layout.addLayout(button_layout)

    def _start_loading(self):
        """Запускает загрузку модели в отдельном потоке."""
        self.loading_thread = PunctuationModelLoadingThread(
            self.model_path, self.language
        )
        self.loading_thread.status_update.connect(self._on_status_update)
        self.loading_thread.model_loaded.connect(self._on_model_loaded)
        self.loading_thread.loading_error.connect(self._on_loading_error)
        self.loading_thread.start()

    def _cancel_loading(self):
        """Отменяет загрузку модели."""
        self.cancelled = True
        if self.loading_thread and self.loading_thread.isRunning():
            self.loading_thread.terminate()
            self.loading_thread.wait(3000)
        self.reject()

    def _on_status_update(self, status: str):
        """Обновляет статус загрузки."""
        self.status_label.setText(status)

    def _on_model_loaded(self, restorer):
        """Обработчик успешной загрузки модели."""
        if not self.cancelled:
            self.restorer = restorer
            self.success = True
            self.accept()

    def _on_loading_error(self, error_message: str):
        """Обработчик ошибки загрузки модели."""
        if not self.cancelled:
            QMessageBox.critical(
                self,
                self.tr("Ошибка загрузки модели пунктуации"),
                self.tr(f"Не удалось загрузить модель пунктуации:\n{error_message}"),
            )
            self.reject()

    def get_restorer(self):
        """Возвращает загруженный PunctuationRestorer."""
        return self.restorer

    def is_successful(self):
        """Возвращает True если модель успешно загружена."""
        return self.success and self.restorer is not None


class PunctuationModelLoadingThread(QThread):
    """Поток для загрузки модели пунктуации."""

    status_update = Signal(str)
    model_loaded = Signal(object)  # PunctuationRestorer
    loading_error = Signal(str)

    def __init__(self, model_path: str, language: str = "ru"):
        super().__init__()
        self.model_path = model_path
        self.language = language

    def run(self):
        """Загружает модель пунктуации в отдельном потоке."""
        try:
            logger.info(
                f"[PunctuationLoader] Начало загрузки модели: path={self.model_path}, lang={self.language}"
            )

            self.status_update.emit("Импорт модуля пунктуации...")

            from voice_control.utils.punctuation_restorer import PunctuationRestorer

            # Не очищаем кэш принудительно — флаги загрузки сохраняются
            # Очищаем только экземпляры для создания нового

            self.status_update.emit("Создание PunctuationRestorer...")

            # Создаем restorer
            if self.model_path and os.path.exists(self.model_path):
                restorer = PunctuationRestorer(model_path=self.model_path)
            else:
                restorer = PunctuationRestorer(language=self.language)

            self.status_update.emit(
                "Загрузка модели в память (может занять 30-60 сек)..."
            )

            # Инициируем загрузку модели вызовом restore()
            test_result = restorer.restore("тест загрузки модели")

            # Проверяем, что ML модель загружена
            if hasattr(restorer, "_use_simple_rules") and restorer._use_simple_rules:
                raise RuntimeError(
                    "ML модель не загружена, используются простые правила"
                )

            has_pipeline = (
                hasattr(restorer, "_pipeline") and restorer._pipeline is not None
            )
            has_predictor = (
                hasattr(restorer, "_predictor") and restorer._predictor is not None
            )

            if not has_pipeline and not has_predictor:
                raise RuntimeError("Ни pipeline, ни predictor не инициализированы")

            model_type = "recasepunc" if has_predictor else "HuggingFace"
            logger.info(
                f"[PunctuationLoader] Модель {model_type} успешно загружена. Тест: '{test_result}'"
            )

            self.status_update.emit(f"Модель {model_type} загружена успешно!")
            self.model_loaded.emit(restorer)

        except Exception as e:
            error_msg = str(e)
            logger.error(
                f"[PunctuationLoader] Ошибка загрузки: {error_msg}", exc_info=True
            )
            self.loading_error.emit(error_msg)


def load_punctuation_model_with_dialog(
    model_path: str, language: str = "ru", parent=None
):
    """
    Загружает модель пунктуации с отображением диалога прогресса.

    Args:
        model_path: Путь к локальной модели (или None для HuggingFace)
        language: Код языка (ru, en, de)
        parent: Родительский виджет

    Returns:
        tuple: (success: bool, restorer: PunctuationRestorer or None)
    """
    from voice_control.utils.punctuation_restorer import PunctuationRestorer

    # Проверяем, не загружена ли модель уже с тем же путём
    check_path = model_path if model_path else language
    if PunctuationRestorer.is_model_loaded(check_path):
        logger.info(f"[PunctuationLoader] Модель уже загружена: {check_path}")
        # Возвращаем существующий экземпляр
        restorer = PunctuationRestorer(model_path=model_path, language=language)
        return True, restorer

    # Модель не загружена — показываем диалог
    dialog = PunctuationModelLoadingDialog(model_path, language, parent)
    result = dialog.exec()

    if result == QDialog.Accepted and dialog.is_successful():
        return True, dialog.get_restorer()
    else:
        return False, None
