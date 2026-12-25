#!/usr/bin/env python3
"""
Controller for recognition of recorded audio: manages the thread (QThread),
creates a RecognitionWorker, handles the successful/failed result and
updates the View/Model without duplicating logic in the widget.
"""

import logging
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, Slot
from PySide6.QtWidgets import QApplication

from voice_control.recognition_worker import RecognitionWorker


class RecognitionController(QObject):
    def __init__(self, owner_widget, get_recognizer: Callable[[], object], view, model):
        parent = owner_widget if isinstance(owner_widget, QObject) else None
        super().__init__(parent)
        self.logger = logging.getLogger(__name__)
        self.owner = owner_widget
        self.get_recognizer = get_recognizer
        self.view = view
        self.model = model
        self._thread: Optional[QThread] = None
        self._worker: Optional[RecognitionWorker] = None

    @staticmethod
    def _audio_payload_size(audio_data: object) -> int:
        if isinstance(audio_data, tuple):
            payload = audio_data[0] if audio_data else None
        else:
            payload = audio_data
        if payload is None:
            return 0
        try:
            return len(payload)
        except TypeError:
            return 0

    def cancel_recognition(self, wait_ms: int = 1000, *, force: bool = False) -> bool:
        stopped = True
        try:
            thread = self._thread
            worker = self._worker
            if thread:
                try:
                    if thread.isRunning():
                        stopped = False
                        thread.requestInterruption()
                        thread.quit()
                        stopped = thread.wait(wait_ms)
                        if not stopped and force:
                            self.logger.warning(
                                "Recognition thread did not stop within %s ms; "
                                "unsafe forced termination is disabled.",
                                wait_ms,
                            )
                except Exception:
                    pass
                if not stopped:
                    self.logger.warning(
                        "Recognition thread is still running; keeping references until finished."
                    )
                    return False
                try:
                    thread.deleteLater()
                except Exception:
                    pass
                self._thread = None
            if worker:
                try:
                    worker.deleteLater()
                except Exception:
                    pass
                self._worker = None
        except Exception:
            pass
        try:
            self.model.is_recognizing = False
        except Exception:
            pass
        return bool(stopped)

    def recognize_audio_data(self, audio_data: Optional[Tuple[bytes, int, int, int]]):
        """Starts audio recognition in a separate thread.

        audio_data: (raw_data, sample_rate, channels, sample_width)
        """
        try:
            if not audio_data:
                self.logger.info(
                    "Empty audio data, recognition is not started."
                )
                self.model.is_recognizing = False
                return

            if not (isinstance(audio_data, tuple) and len(audio_data) == 4):
                self.logger.error(
                    QCoreApplication.translate('RecognitionController', "Неподдерживаемый формат аудиоданных: {}").format(
                        type(audio_data)
                    )
                )
                self.model.error_message = QCoreApplication.translate('RecognitionController', "Ошибка: неверный формат аудио.")
                self.model.is_recognizing = False
                return

            if self._audio_payload_size(audio_data) <= 0:
                self.logger.info(
                    "Empty audio data, recognition is not started."
                )
                self.model.is_recognizing = False
                return

            if self._thread and self._thread.isRunning():
                self.logger.warning(
                    QCoreApplication.translate('RecognitionController', "Предыдущее распознавание еще выполняется, останавливаем его.")
                )
                self.cancel_recognition()

            self.model.error_message = ""
            self.model.current_text = ""
            self._set_view_error_state(False)
            self.view.show_text_edit(True)
            self.view.setMinimumHeight(150)
            self.view.resize(self.view.width(), 150)
            self.view.set_placeholder_text(QCoreApplication.translate('RecognitionController', "Распознавание..."))
            QApplication.processEvents()

            recognizer = self.get_recognizer()
            if audio_data and hasattr(recognizer, "recognize_audio_data"):
                worker_audio_data = audio_data
                worker_file_path = None

                self._thread = QThread()
                self._worker = RecognitionWorker(
                    recognizer,
                    audio_file_path=worker_file_path,
                    audio_data_tuple=worker_audio_data,
                )
                self._worker.moveToThread(self._thread)

                self._worker.recognition_finished.connect(
                    self._on_recognition_result,
                    Qt.ConnectionType.QueuedConnection,
                )
                self._worker.recognition_error.connect(
                    self._on_recognition_error,
                    Qt.ConnectionType.QueuedConnection,
                )
                self._thread.started.connect(self._worker.run)
                self._thread.finished.connect(self._thread.deleteLater)
                self._thread.finished.connect(self._worker.deleteLater)
                self._thread.finished.connect(self._clear_refs)

                self.model.is_recognizing = True
                self._thread.start()

        except Exception as e:
            self.logger.error(
                QCoreApplication.translate('RecognitionController', "Ошибка при настройке или запуске потока распознавания: {}").format(e),
                exc_info=True,
            )
            self.model.error_message = QCoreApplication.translate('RecognitionController', "Внутренняя ошибка: {}").format(e)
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

    @Slot()
    def _clear_refs(self):
        owner_logger = getattr(self.owner, "logger", self.logger)
        owner_logger.debug(
            QCoreApplication.translate('RecognitionController', "Очистка ссылок на поток и воркер распознавания.")
        )
        self._thread = None
        self._worker = None

    def _set_view_error_state(self, has_error: bool) -> None:
        try:
            if hasattr(self.view, "set_error_state"):
                self.view.set_error_state(bool(has_error))
        except Exception:
            pass

    def _finish_failed_recognition_without_emit(self) -> None:
        try:
            if hasattr(self.owner, "_finish_failed_recognition_without_emit"):
                self.owner._finish_failed_recognition_without_emit()
                return
        except Exception:
            owner_logger = getattr(self.owner, "logger", self.logger)
            owner_logger.exception(
                QCoreApplication.translate('RecognitionController', "Не удалось завершить ошибочное распознавание без отправки")
            )
        try:
            if hasattr(self.owner, "hide"):
                self.owner.hide()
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
                QCoreApplication.translate('RecognitionController', "Не удалось отправить сигнал recognition_error")
            )

    @Slot(dict)
    def _on_recognition_result(self, result: dict):
        owner_logger = getattr(self.owner, "logger", self.logger)
        owner_logger.debug(
            QCoreApplication.translate('RecognitionController', "Получен результат распознавания из потока: {}").format(
                result
            )
        )
        self.model.is_recognizing = False
        QApplication.processEvents()

        if self._thread and self._thread.isRunning():
            self._thread.quit()

        should_emit_result = False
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
                    QCoreApplication.translate('RecognitionController', "Основной текст не найден, пытаемся собрать из 'results'...")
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
                        QCoreApplication.translate('RecognitionController', "Собранный текст из results: {}").format(
                            full_text
                        )
                    )
                except Exception as e:
                    owner_logger.error(
                        QCoreApplication.translate('RecognitionController', "Ошибка при сборке текста из results: {}").format(
                            e
                        )
                    )

            if full_text.strip():
                should_emit_result = True
                self.model.error_message = ""
                self._set_view_error_state(False)
                self.model.current_text = full_text.strip()
                self.view.show_text_edit(True)
                self.view.get_text_edit_widget().setFocus()
                owner_logger.info(
                    QCoreApplication.translate('RecognitionController', "Распознанный текст: '{}...' ({} символов)").format(
                        full_text[:50], len(full_text)
                    )
                )
            else:
                self.model.error_message = QCoreApplication.translate('RecognitionController', "Ошибка: не удалось распознать текст.")
                self._set_view_error_state(True)
                self.view.show_text_edit(True)
                owner_logger.error(
                    QCoreApplication.translate('RecognitionController', "Ошибка распознавания: не удалось распознать текст.")
                )
        else:
            error_msg = result.get(
                "error", QCoreApplication.translate('RecognitionController', "Неизвестная ошибка распознавания")
            )
            self.model.error_message = QCoreApplication.translate('RecognitionController', "Ошибка: {}").format(error_msg)
            self._set_view_error_state(True)
            self.view.show_text_edit(True)
            owner_logger.error(
                QCoreApplication.translate('RecognitionController', "Ошибка распознавания: {}").format(error_msg)
            )
            if result.get("error"):
                self._emit_owner_recognition_error(error_msg)

        if getattr(self.owner, "_finalize_after_recognition", False):
            self.owner._finalize_after_recognition = False
            owner_logger.debug(
                QCoreApplication.translate('RecognitionController', "Распознавание завершено, скрываем виджет.")
            )
            if should_emit_result:
                if hasattr(self.owner, "_emit_and_hide"):
                    self.owner._emit_and_hide()
            else:
                self._finish_failed_recognition_without_emit()

    @Slot(str)
    def _on_recognition_error(self, error_message: str):
        owner_logger = getattr(self.owner, "logger", self.logger)
        owner_logger.error(
            QCoreApplication.translate('RecognitionController', "Ошибка в потоке распознавания: {}").format(error_message)
        )
        self.model.is_recognizing = False
        if self._thread and self._thread.isRunning():
            self._thread.quit()

        self.model.error_message = QCoreApplication.translate('RecognitionController', "Ошибка распознавания: {}").format(
            error_message
        )
        self._set_view_error_state(True)
        self.view.show_text_edit(True)

        # Forward the recognition error outward
        self._emit_owner_recognition_error(error_message)

        if getattr(self.owner, "_finalize_after_recognition", False):
            self.owner._finalize_after_recognition = False
            owner_logger.debug(QCoreApplication.translate('RecognitionController', "Ошибка распознавания, скрываем виджет."))
            self._finish_failed_recognition_without_emit()
