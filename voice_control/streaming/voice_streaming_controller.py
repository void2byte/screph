#!/usr/bin/env python3
"""
Контроллер потокового распознавания речи для VoiceAnnotationWidget.
Выносит логику старта/остановки стрима, отправки чанков и обработку partial/final.
"""

import logging
from typing import Callable

from PySide6.QtCore import QTimer, QObject, Signal


class _StreamEventBridge(QObject):
    partial = Signal(list)
    final = Signal(list)
    error = Signal(str)


class VoiceStreamingController:
    def __init__(
        self, audio_capture, get_recognizer: Callable[[], object], view, model
    ):
        self.logger = logging.getLogger(__name__)
        self.audio_capture = audio_capture
        self.get_recognizer = (
            get_recognizer  # функция, возвращающая текущий распознаватель
        )
        self.view = view
        self.model = model

        # Мост событий для безопасной доставки из рабочих потоков в UI-поток
        self._events = _StreamEventBridge(parent=view)
        self._events.partial.connect(self.on_partial_results)
        self._events.final.connect(self.on_final_results)
        self._events.error.connect(self._on_error_event)

        # Таймер и состояние стриминга
        self._target_chunk_ms = 400
        self._stream_timer = QTimer(parent=view)
        self._stream_timer.setInterval(self._target_chunk_ms)
        self._stream_timer.timeout.connect(self._push_stream_chunk)
        self._stream_chunk_count = 0
        self._stream_last_sent_len = 0
        self._stream_accumulator = bytearray()
        self._stream_use_callback = True
        self._partial_count = 0
        self._final_count = 0
        self._activity_level = 0.0
        self._limit_enabled = True
        self._max_session_seconds = 300
        self._auto_reload_enabled = True
        self._soft_session_seconds = 290
        self._reloading = False
        self._streaming_active = False

    # Предоставляем безопасные колбеки для регистрации в распознавателе (вызываются из любых потоков)
    def get_partial_callback(self):
        return self._events.partial.emit

    def get_final_callback(self):
        return self._events.final.emit

    def get_error_callback(self):
        return self._events.error.emit

    def set_target_chunk_ms(self, ms: int):
        try:
            ms = int(ms)
            if ms < 100:
                ms = 100
            if ms > 1000:
                ms = 1000
            self._target_chunk_ms = ms
            self._stream_timer.setInterval(ms)
            self.logger.info(f"Стрим: целевой размер чанка обновлён до {ms} мс")
        except Exception:
            pass

    # --- Обработчики результатов ---
    def on_partial_results(self, texts):
        if not texts:
            return
        preview = texts[0]
        try:
            self.view.show_text_edit(True)
            self.view.set_placeholder_text("Промежуточное: " + preview)
            self._partial_count += 1
            if hasattr(self.view, "set_stream_hyp_counts"):
                try:
                    self.view.set_stream_hyp_counts(
                        self._partial_count, self._final_count
                    )
                except Exception:
                    pass
        except Exception:
            self.logger.info(f"Partial: {preview}")

    def on_final_results(self, texts):
        if not texts:
            return
        # Обновляем только метрики, накопление полного текста выполняется в виджете
        try:
            self.view.show_text_edit(True)
        except Exception:
            pass
        self._final_count += 1
        if hasattr(self.view, "set_stream_hyp_counts"):
            try:
                self.view.set_stream_hyp_counts(self._partial_count, self._final_count)
            except Exception:
                pass

    def _on_error_event(self, message: str):
        try:
            self.logger.error(f"Ошибка стриминга: {message}")
            self.model.error_message = f"Ошибка стриминга: {message}"
            self.view.show_text_edit(True)
        except Exception:
            pass

    # --- Управление стримом ---
    def start_streaming(self):
        recognizer = self.get_recognizer()
        if not recognizer or not getattr(recognizer, "supports_streaming", False):
            self.logger.error("Текущий распознаватель не поддерживает стриминг.")
            return
        # Запускаем запись, если не идёт
        if not self.audio_capture.is_recording:
            self.audio_capture.start_recording()
        try:
            # Отключаем авто-распознавание на время стрима, чтобы не запускался воркер
            try:
                self._prev_auto_recognition_enabled = getattr(
                    self.model, "auto_recognition_enabled", True
                )
                self.model.auto_recognition_enabled = False
            except Exception:
                self._prev_auto_recognition_enabled = True
            try:
                sm = getattr(self.model, "settings_manager", None)
                if sm:
                    self._limit_enabled = bool(
                        sm.get_setting(
                            "voice_recognition.streaming.limit_enabled",
                            True,
                            expected_type=bool,
                        )
                    )
                    self._max_session_seconds = int(
                        sm.get_setting(
                            "voice_recognition.streaming.max_session_seconds",
                            300,
                            expected_type=int,
                        )
                        or 300
                    )
                    self._auto_reload_enabled = bool(
                        sm.get_setting(
                            "voice_recognition.streaming.auto_reload_enabled",
                            True,
                            expected_type=bool,
                        )
                    )
                    self._soft_session_seconds = int(
                        sm.get_setting(
                            "voice_recognition.streaming.soft_session_seconds",
                            290,
                            expected_type=int,
                        )
                        or 290
                    )
            except Exception:
                pass
            recognizer.start_streaming_session()
            self._stream_chunk_count = 0
            self._stream_last_sent_len = 0
            self._stream_accumulator = bytearray()
            self._partial_count = 0
            self._final_count = 0
            self._activity_level = 0.0
            # Если есть доступ к сырым чанкам, используем их
            runnable = getattr(self.audio_capture, "audio_capture_runnable", None)
            if (
                self._stream_use_callback
                and runnable
                and hasattr(runnable.signals, "raw_chunk")
            ):
                runnable.signals.raw_chunk.connect(self._on_raw_chunk)
                # Для визуализации используем чтение из кольцевого буфера по таймеру
                try:
                    if (
                        hasattr(runnable, "audio_buffer")
                        and hasattr(self.view, "audio_vis")
                        and hasattr(self.view.audio_vis, "set_ring_buffer")
                    ):
                        self.view.audio_vis.set_ring_buffer(runnable.audio_buffer)
                except Exception:
                    pass
                self.logger.info("Стрим: читаем чанки напрямую из коллбэка аудио.")
            else:
                self._stream_timer.start()
            if hasattr(self.view, "set_stream_status"):
                self.view.set_stream_status(True)
            self._streaming_active = True
            # Визуальное состояние и блокировка кнопок
            try:
                if hasattr(self.view, "set_placeholder_text"):
                    self.view.set_placeholder_text("Стриминг активен...")
                # Не отключаем кнопки, чтобы не терять фокус
                # if hasattr(self.view, 'record_button'):
                #     self._prev_record_enabled = self.view.record_button.isEnabled()
                #     self.view.record_button.setEnabled(False)
                # if hasattr(self.view, 'settings_button'):
                #     self._prev_settings_enabled = self.view.settings_button.isEnabled()
                #     self.view.settings_button.setEnabled(False)

                # Обновляем состояние модели, чтобы UI отражал запись (иконка стоп)
                self.model.is_recording = True
            except Exception:
                pass
            self.logger.info("Стриминговая сессия запущена")
        except Exception as e:
            self.logger.error(f"Ошибка запуска стриминга: {e}")
            # Показываем пользователю понятное сообщение об ошибке
            try:
                self.model.error_message = f"Ошибка запуска стриминга: {e}"
                self.view.show_text_edit(True)
            except Exception:
                pass

    def stop_streaming(self):
        recognizer = self.get_recognizer()
        if not recognizer or not getattr(recognizer, "supports_streaming", False):
            return
        try:
            self._stream_timer.stop()
            # Отключаем сигнал сырых чанков, если был подключен
            runnable = getattr(self.audio_capture, "audio_capture_runnable", None)
            if (
                self._stream_use_callback
                and runnable
                and hasattr(runnable.signals, "raw_chunk")
            ):
                try:
                    runnable.signals.raw_chunk.disconnect(self._on_raw_chunk)
                except Exception:
                    pass
                try:
                    if hasattr(self.view, "audio_vis") and hasattr(
                        self.view.audio_vis, "set_ring_buffer"
                    ):
                        self.view.audio_vis.set_ring_buffer(None)
                except Exception:
                    pass
            recognizer.stop_streaming_session()
            if hasattr(self.view, "set_stream_status"):
                self.view.set_stream_status(False)
            self._streaming_active = False
            # Останавливаем запись микрофона, чтобы синхронизировать состояние UI
            try:
                if self.audio_capture.is_recording:
                    self.audio_capture.stop_recording()
                    self.model.is_recording = False
                else:
                    # Форс-остановка на случай рассинхронизации флага is_recording
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if runnable:
                        try:
                            runnable.stop()
                        except Exception as e:
                            self.logger.error(
                                "stop_streaming: не удалось остановить runnable: %s",
                                e,
                                exc_info=True,
                            )
                        try:
                            self.audio_capture.is_recording = False
                        except Exception as e:
                            self.logger.error(
                                "stop_streaming: не удалось сбросить флаг is_recording: %s",
                                e,
                                exc_info=True,
                            )
            except Exception:
                pass
            # Восстанавливаем авто-распознавание
            try:
                if hasattr(self, "_prev_auto_recognition_enabled"):
                    self.model.auto_recognition_enabled = (
                        self._prev_auto_recognition_enabled
                    )
            except Exception:
                pass
            # Возвращаем кнопки к прежнему состоянию (если были отключены)
            # try:
            #     if hasattr(self.view, 'record_button') and hasattr(self, '_prev_record_enabled'):
            #         self.view.record_button.setEnabled(self._prev_record_enabled)
            #     if hasattr(self.view, 'settings_button') and hasattr(self, '_prev_settings_enabled'):
            #         self.view.settings_button.setEnabled(self._prev_settings_enabled)
            # except Exception:
            #     pass

            # Сбрасываем флаг записи в модели
            self.model.is_recording = False
            self.logger.info("Стриминговая сессия остановлена")
        except Exception as e:
            self.logger.error(f"Ошибка остановки стриминга: {e}")
            try:
                self.model.error_message = f"Ошибка остановки стриминга: {e}"
                self.view.show_text_edit(True)
            except Exception:
                pass

    # --- Чанки аудио ---
    def _on_raw_chunk(self, in_data: bytes):
        """Обрабатывает сырые чанки напрямую из микрофона, отправляя порциями ~400мс."""
        try:
            if not in_data:
                return
            bytes_per_second = (
                self.audio_capture.sample_rate * self.audio_capture.channels * 2
            )
            target_bytes = int(bytes_per_second * (self._target_chunk_ms / 1000.0))
            self._stream_accumulator.extend(in_data)
            while len(self._stream_accumulator) >= target_bytes:
                chunk = bytes(self._stream_accumulator[:target_bytes])
                del self._stream_accumulator[:target_bytes]
                # Метрика активности (примерная RMS)
                try:
                    import math

                    sq = 0.0
                    n = 0
                    for i in range(0, len(chunk) - 1, 2):
                        sample = int.from_bytes(chunk[i : i + 2], "little", signed=True)
                        sq += float(sample * sample)
                        n += 1
                    rms = math.sqrt(sq / n) if n else 0.0
                    # Нормируем на int16 максимальное значение
                    level = min(100.0, (rms / 32768.0) * 100.0)
                    self._activity_level = 0.8 * self._activity_level + 0.2 * level
                    if hasattr(self.view, "set_stream_activity"):
                        try:
                            self.view.set_stream_activity(
                                round(self._activity_level, 1)
                            )
                        except Exception:
                            pass
                except Exception:
                    pass
                recognizer = self.get_recognizer()
                if getattr(recognizer, "supports_streaming", False):
                    recognizer.submit_chunk(chunk)
                    self._stream_chunk_count += 1
                    # Обновление метрики чанков
                    elapsed_sec = (self._stream_chunk_count * target_bytes) / max(
                        1, bytes_per_second
                    )
                    if (
                        self._auto_reload_enabled
                        and not self._reloading
                        and elapsed_sec >= max(1, self._soft_session_seconds)
                    ):
                        self._reload_stream_session()
                        self._stream_chunk_count = 0
                        elapsed_sec = 0.0
                    if self._limit_enabled and elapsed_sec >= max(
                        1, self._max_session_seconds
                    ):
                        try:
                            self.model.error_message = self.view.tr(
                                "Потоковое распознавание остановлено: достигнут лимит длительности. Измените лимит в Настройках."
                            )
                        except Exception:
                            pass
                        self.stop_streaming()
                        return
                    if hasattr(self.view, "set_stream_chunk_meter"):
                        try:
                            self.view.set_stream_chunk_meter(
                                f"{self._stream_chunk_count} чанков (~{elapsed_sec:.1f}с)"
                            )
                        except Exception:
                            pass
                    elif hasattr(self.view, "set_stream_chunks"):
                        self.view.set_stream_chunks(self._stream_chunk_count)
        except Exception as e:
            self.logger.warning(f"Ошибка обработки raw_chunk: {e}")

    def _push_stream_chunk(self):
        """Читает новые данные из буфера микрофона и отправляет как чанк (fallback)."""
        try:
            runnable = getattr(self.audio_capture, "audio_capture_runnable", None)
            if not runnable or not hasattr(runnable, "audio_buffer"):
                return
            buf = runnable.audio_buffer
            # Инкрементальная модель: отправляем только новые байты
            bytes_per_second = (
                self.audio_capture.sample_rate * self.audio_capture.channels * 2
            )
            target_bytes = int(bytes_per_second * (self._target_chunk_ms / 1000.0))
            data = buf.get_all_bytes()
            if not data:
                return
            total = len(data)
            if self._stream_last_sent_len > total:
                # Буфер перезапущен/очищен
                self._stream_last_sent_len = 0
                self._stream_accumulator = bytearray()
            # Новая порция
            new_bytes = data[self._stream_last_sent_len :]
            self._stream_last_sent_len = total
            if new_bytes:
                self._stream_accumulator.extend(new_bytes)
            # Отправляем чанки фиксированного целевого размера
            while len(self._stream_accumulator) >= target_bytes:
                chunk = bytes(self._stream_accumulator[:target_bytes])
                del self._stream_accumulator[:target_bytes]
                # Метрика активности по чанку (fallback)
                try:
                    import math

                    sq = 0.0
                    n = 0
                    for i in range(0, len(chunk) - 1, 2):
                        sample = int.from_bytes(chunk[i : i + 2], "little", signed=True)
                        sq += float(sample * sample)
                        n += 1
                    rms = math.sqrt(sq / n) if n else 0.0
                    level = min(100.0, (rms / 32768.0) * 100.0)
                    self._activity_level = 0.8 * self._activity_level + 0.2 * level
                    if hasattr(self.view, "set_stream_activity"):
                        try:
                            self.view.set_stream_activity(
                                round(self._activity_level, 1)
                            )
                        except Exception:
                            pass
                except Exception:
                    pass
                recognizer = self.get_recognizer()
                if getattr(recognizer, "supports_streaming", False):
                    recognizer.submit_chunk(chunk)
                    self._stream_chunk_count += 1
                    elapsed_sec = (self._stream_chunk_count * target_bytes) / max(
                        1, bytes_per_second
                    )
                    if (
                        self._auto_reload_enabled
                        and not self._reloading
                        and elapsed_sec >= max(1, self._soft_session_seconds)
                    ):
                        self._reload_stream_session()
                        self._stream_chunk_count = 0
                        elapsed_sec = 0.0
                    if self._limit_enabled and elapsed_sec >= max(
                        1, self._max_session_seconds
                    ):
                        try:
                            self.model.error_message = self.view.tr(
                                "Потоковое распознавание остановлено: достигнут лимит длительности. Измените лимит в Настройках."
                            )
                        except Exception:
                            pass
                        self.stop_streaming()
                        return
                    if hasattr(self.view, "set_stream_chunk_meter"):
                        try:
                            self.view.set_stream_chunk_meter(
                                f"{self._stream_chunk_count} чанков (~{elapsed_sec:.1f}с)"
                            )
                        except Exception:
                            pass
                    elif hasattr(self.view, "set_stream_chunks"):
                        self.view.set_stream_chunks(self._stream_chunk_count)
        except Exception as e:
            self.logger.warning(f"Ошибка отправки чанка стриминга: {e}")

    def _reload_stream_session(self):
        try:
            self._reloading = True
            recognizer = self.get_recognizer()
            if not recognizer or not getattr(recognizer, "supports_streaming", False):
                self._reloading = False
                return
            recognizer.stop_streaming_session()
            recognizer.start_streaming_session()
        except Exception:
            pass
        finally:
            self._reloading = False

    def is_streaming_active(self) -> bool:
        return bool(self._streaming_active)
