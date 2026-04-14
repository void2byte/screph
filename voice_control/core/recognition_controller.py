#!/usr/bin/env python3
"""
Контроллер распознавания записанного аудио: управляет потоком (QThread),
создаёт RecognitionWorker, обрабатывает успешный/ошибочный результат и
обновляет View/Model без дублирования логики в виджете.
"""

import logging
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from voice_control.recognition_worker import RecognitionWorker


class RecognitionController:
    def __init__(self, owner_widget, get_recognizer: Callable[[], object], view, model):
        self.logger = logging.getLogger(__name__)
        self.owner = owner_widget
        self.get_recognizer = get_recognizer
        self.view = view
        self.model = model
        self._thread: Optional[QThread] = None
        self._worker: Optional[RecognitionWorker] = None

    def cancel_recognition(self, wait_ms: int = 1000):
        try:
            if self._thread:
                try:
                    if self._thread.isRunning():
                        self._thread.quit()
                        self._thread.wait(wait_ms)
                except Exception:
                    pass
                try:
                    self._thread.deleteLater()
                except Exception:
                    pass
                self._thread = None
            if self._worker:
                try:
                    self._worker.deleteLater()
                except Exception:
                    pass
                self._worker = None
        except Exception:
            pass
        try:
            self.model.is_recognizing = False
        except Exception:
            pass

    def recognize_audio_data(self, audio_data: Optional[Tuple[bytes, int, int, int]]):
        """Запускает распознавание аудио в отдельном потоке.

        audio_data: (raw_data, sample_rate, channels, sample_width)
        """
        try:
            if self._thread and self._thread.isRunning():
                self.logger.warning(
                    self.owner.tr(
                        "Предыдущее распознавание еще выполняется, останавливаем его."
                    )
                )
                self.cancel_recognition()

            self.view.show_text_edit(True)
            self.view.setMinimumHeight(150)
            self.view.resize(self.view.width(), 150)
            self.view.set_placeholder_text(self.owner.tr("Распознавание..."))
            QApplication.processEvents()

            recognizer = self.get_recognizer()
            if audio_data and hasattr(recognizer, "recognize_audio_data"):
                if isinstance(audio_data, tuple) and len(audio_data) == 4:
                    worker_audio_data = audio_data
                    worker_file_path = None
                else:
                    self.logger.error(
                        self.owner.tr("Неподдерживаемый формат аудиоданных: {}").format(
                            type(audio_data)
                        )
                    )
                    self.model.error_message = self.owner.tr(
                        "Ошибка: неверный формат аудио."
                    )
                    return

                self._thread = QThread()
                self._worker = RecognitionWorker(
                    recognizer,
                    audio_file_path=worker_file_path,
                    audio_data_tuple=worker_audio_data,
                )
                self._worker.moveToThread(self._thread)

                self._worker.recognition_finished.connect(self._on_recognition_result)
                self._worker.recognition_error.connect(self._on_recognition_error)
                self._thread.started.connect(self._worker.run)
                self._thread.finished.connect(self._thread.deleteLater)
                self._thread.finished.connect(self._worker.deleteLater)
                self._thread.finished.connect(self._clear_refs)

                self.model.is_recognizing = True
                self._thread.start()

        except Exception as e:
            self.logger.error(
                self.owner.tr(
                    "Ошибка при настройке или запуске потока распознавания: {}"
                ).format(e),
                exc_info=True,
            )
            self.model.error_message = self.owner.tr("Внутренняя ошибка: {}").format(e)
            self.model.is_recognizing = False
            if self._thread:
                if self._thread.isRunning():
                    self._thread.quit()
                    self._thread.wait(1000)
                self._thread.deleteLater()
                self._thread = None
            if self._worker:
                self._worker.deleteLater()
                self._worker = None

    def _clear_refs(self):
        owner_logger = getattr(self.owner, "logger", self.logger)
        owner_logger.debug(
            self.owner.tr("Очистка ссылок на поток и воркер распознавания.")
        )
        self._thread = None
        self._worker = None

    def _handle_successful_recognition(self, text: str):
        # Делегируем обработку на виджет (могут быть списания и т.п.)
        try:
            if hasattr(self.owner, "_handle_successful_recognition"):
                self.owner._handle_successful_recognition(text)
        except Exception:
            pass

    def _emit_owner_recognition_error(self, error_message: str) -> None:
        try:
            normalized_message = str(error_message or "").strip()
            if normalized_message and hasattr(self.owner, "recognition_error"):
                self.owner.recognition_error.emit(normalized_message)
        except Exception:
            owner_logger = getattr(self.owner, "logger", self.logger)
            owner_logger.exception(
                self.owner.tr("Не удалось отправить сигнал recognition_error")
            )

    def _on_recognition_result(self, result: dict):
        owner_logger = getattr(self.owner, "logger", self.logger)
        owner_logger.debug(
            self.owner.tr("Получен результат распознавания из потока: {}").format(
                result
            )
        )
        self.model.is_recognizing = False
        QApplication.processEvents()

        if self._thread and self._thread.isRunning():
            self._thread.quit()

        if result.get("success"):
            full_text = ""
            if (
                "normalized_text" in result
                and result["normalized_text"]
                and result["normalized_text"].strip()
            ):
                full_text = result["normalized_text"]
            elif "text" in result and result["text"] and result["text"].strip():
                full_text = result["text"]

            if not full_text.strip() and "results" in result and result["results"]:
                owner_logger.debug(
                    self.owner.tr(
                        "Основной текст не найден, пытаемся собрать из 'results'..."
                    )
                )
                try:
                    texts = []
                    for res_item in result["results"]:
                        if "alternatives" in res_item and res_item["alternatives"]:
                            texts.append(res_item["alternatives"][0].get("text", ""))
                        elif "text" in res_item:
                            texts.append(res_item.get("text", ""))
                    full_text = " ".join(filter(None, texts))
                    owner_logger.debug(
                        self.owner.tr("Собранный текст из results: {}").format(
                            full_text
                        )
                    )
                except Exception as e:
                    owner_logger.error(
                        self.owner.tr("Ошибка при сборке текста из results: {}").format(
                            e
                        )
                    )

            if full_text.strip():
                self._handle_successful_recognition(full_text.strip())
                self.model.current_text = full_text.strip()
                self.view.show_text_edit(True)
                self.view.get_text_edit_widget().setFocus()
                owner_logger.info(
                    self.owner.tr("Распознанный текст: '{}...' ({} символов)").format(
                        full_text[:50], len(full_text)
                    )
                )
            else:
                self.model.error_message = self.owner.tr(
                    "Ошибка: не удалось распознать текст."
                )
                self.view.show_text_edit(True)
                owner_logger.error(
                    self.owner.tr("Ошибка распознавания: не удалось распознать текст.")
                )
        else:
            error_msg = result.get(
                "error", self.owner.tr("Неизвестная ошибка распознавания")
            )
            self.model.error_message = self.owner.tr("Ошибка: {}").format(error_msg)
            self.view.show_text_edit(True)
            owner_logger.error(
                self.owner.tr("Ошибка распознавания: {}").format(error_msg)
            )
            if result.get("error"):
                self._emit_owner_recognition_error(error_msg)

        if getattr(self.owner, "_finalize_after_recognition", False):
            self.owner._finalize_after_recognition = False
            owner_logger.debug(
                self.owner.tr("Распознавание завершено, скрываем виджет.")
            )
            if hasattr(self.owner, "_emit_and_hide"):
                self.owner._emit_and_hide()

    def _on_recognition_error(self, error_message: str):
        owner_logger = getattr(self.owner, "logger", self.logger)
        owner_logger.error(
            self.owner.tr("Ошибка в потоке распознавания: {}").format(error_message)
        )
        self.model.is_recognizing = False
        if self._thread and self._thread.isRunning():
            self._thread.quit()

        self.model.error_message = self.owner.tr("Ошибка распознавания: {}").format(
            error_message
        )
        self.view.show_text_edit(True)

        # Пробрасываем ошибку распознавания наружу
        self._emit_owner_recognition_error(error_message)

        if getattr(self.owner, "_finalize_after_recognition", False):
            self.owner._finalize_after_recognition = False
            owner_logger.debug(self.owner.tr("Ошибка распознавания, скрываем виджет."))
            if hasattr(self.owner, "_emit_and_hide"):
                self.owner._emit_and_hide()
