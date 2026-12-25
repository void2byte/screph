#!/usr/bin/env python3
"""
Streaming speech recognition controller for VoiceAnnotationWidget.
Holds the logic of starting/stopping the stream, sending chunks and handling partial/final.
"""

import logging
from typing import Callable

from PySide6.QtCore import QCoreApplication, QTimer, QObject, Signal
from voice_control.runtime_settings import VoiceStreamingRuntimeSettings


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
            get_recognizer  # function returning the current recognizer
        )
        self.view = view
        self.model = model

        # Event bridge for safe delivery from worker threads to the UI thread
        self._events = _StreamEventBridge(parent=view)
        self._events.partial.connect(self.on_partial_results)
        self._events.final.connect(self.on_final_results)
        self._events.error.connect(self._on_error_event)

        # Timer and streaming state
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

    # Provide safe callbacks for registration in the recognizer (called from any threads)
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
            self.logger.info(f"Stream: target chunk size updated to {ms} ms")
        except Exception:
            pass

    # --- Result handlers ---
    def on_partial_results(self, texts):
        if not texts:
            return
        preview = texts[0]
        try:
            self.view.show_text_edit(True)
            self.view.set_placeholder_text(QCoreApplication.translate(
                "VoiceMessages",
                "Промежуточное: ",
            ) + preview)
            self._partial_count += 1
            if hasattr(self.view, "set_stream_hyp_counts"):
                try:
                    self.view.set_stream_hyp_counts(
                        self._partial_count, self._final_count
                    )
                except Exception:
                    pass
        except Exception:
            self.logger.debug("Partial result: chars=%d", len(str(preview)))

    def on_final_results(self, texts):
        if not texts:
            return
        # Update only the metrics; the widget accumulates the full text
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
            self.logger.error(f"Streaming error: {message}")
            self.model.error_message = QCoreApplication.translate(
                "VoiceMessages",
                "Ошибка стриминга: {message}",
            ).format(message=message)
            self.view.show_text_edit(True)
        except Exception:
            pass

    # --- Stream control ---
    def start_streaming(self):
        recognizer = self.get_recognizer()
        if not recognizer or not getattr(recognizer, "supports_streaming", False):
            self.logger.error("The current recognizer does not support streaming.")
            return
        # Start recording if it is not running
        if not self.audio_capture.is_recording:
            self.audio_capture.start_recording()
        try:
            # Disable auto-recognition for the duration of the stream so the worker is not started
            try:
                self._prev_auto_recognition_enabled = getattr(
                    self.model, "auto_recognition_enabled", True
                )
                self.model.auto_recognition_enabled = False
            except Exception:
                self._prev_auto_recognition_enabled = True
            try:
                streaming_settings = VoiceStreamingRuntimeSettings.load(
                    getattr(self.model, "settings_manager", None)
                )
                self._limit_enabled = streaming_settings.limit_enabled
                self._max_session_seconds = streaming_settings.max_session_seconds
                self._auto_reload_enabled = (
                    streaming_settings.auto_reload_enabled
                )
                self._soft_session_seconds = streaming_settings.soft_session_seconds
            except Exception:
                pass
            recognizer.start_streaming_session()
            self._stream_chunk_count = 0
            self._stream_last_sent_len = 0
            self._stream_accumulator = bytearray()
            self._partial_count = 0
            self._final_count = 0
            self._activity_level = 0.0
            # If raw chunks are accessible, use them
            runnable = getattr(self.audio_capture, "audio_capture_runnable", None)
            if (
                self._stream_use_callback
                and runnable
                and hasattr(runnable.signals, "raw_chunk")
            ):
                runnable.signals.raw_chunk.connect(self._on_raw_chunk)
                # For visualisation, read from the ring buffer on a timer
                try:
                    if (
                        hasattr(runnable, "audio_buffer")
                        and hasattr(self.view, "audio_vis")
                        and hasattr(self.view.audio_vis, "set_ring_buffer")
                    ):
                        self.view.audio_vis.set_ring_buffer(runnable.audio_buffer)
                except Exception:
                    pass
                self.logger.info("Stream: reading chunks directly from the audio callback.")
            else:
                self._stream_timer.start()
            if hasattr(self.view, "set_stream_status"):
                self.view.set_stream_status(True)
            self._streaming_active = True
            # Visual state and button locking
            try:
                if hasattr(self.view, "set_placeholder_text"):
                    self.view.set_placeholder_text(QCoreApplication.translate(
                        "VoiceMessages",
                        "Стриминг активен...",
                    ))
                # Do not disable the buttons, so that focus is not lost
                # if hasattr(self.view, 'record_button'):
                #     self._prev_record_enabled = self.view.record_button.isEnabled()
                #     self.view.record_button.setEnabled(False)
                # if hasattr(self.view, 'settings_button'):
                #     self._prev_settings_enabled = self.view.settings_button.isEnabled()
                #     self.view.settings_button.setEnabled(False)

                # Update the model state so that the UI reflects recording (stop icon)
                self.model.is_recording = True
            except Exception:
                pass
            self.logger.info("Streaming session started")
        except Exception as e:
            self.logger.error(f"Error starting streaming: {e}")
            # Show the user a clear error message
            try:
                self.model.error_message = QCoreApplication.translate(
                    "VoiceMessages",
                    "Ошибка запуска стриминга: {e}",
                ).format(e=e)
                self.view.show_text_edit(True)
            except Exception:
                pass

    def stop_streaming(self):
        recognizer = self.get_recognizer()
        if not recognizer or not getattr(recognizer, "supports_streaming", False):
            return
        try:
            self._stream_timer.stop()
            # Disconnect the raw chunk signal if it was connected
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
            # Stop microphone recording to synchronize the UI state
            try:
                if self.audio_capture.is_recording:
                    self.audio_capture.stop_recording()
                    self.model.is_recording = False
                else:
                    # Force a stop in case the is_recording flag is out of sync
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if runnable:
                        try:
                            runnable.stop()
                        except Exception as e:
                            self.logger.error(
                                "stop_streaming: failed to stop the runnable: %s",
                                e,
                                exc_info=True,
                            )
                        try:
                            self.audio_capture.is_recording = False
                        except Exception as e:
                            self.logger.error(
                                "stop_streaming: failed to reset the is_recording flag: %s",
                                e,
                                exc_info=True,
                            )
            except Exception:
                pass
            # Restore auto-recognition
            try:
                if hasattr(self, "_prev_auto_recognition_enabled"):
                    self.model.auto_recognition_enabled = (
                        self._prev_auto_recognition_enabled
                    )
            except Exception:
                pass
            # Restore the buttons to their previous state (if they were disabled)
            # try:
            #     if hasattr(self.view, 'record_button') and hasattr(self, '_prev_record_enabled'):
            #         self.view.record_button.setEnabled(self._prev_record_enabled)
            #     if hasattr(self.view, 'settings_button') and hasattr(self, '_prev_settings_enabled'):
            #         self.view.settings_button.setEnabled(self._prev_settings_enabled)
            # except Exception:
            #     pass

            # Reset the recording flag in the model
            self.model.is_recording = False
            self.logger.info("Streaming session stopped")
        except Exception as e:
            self.logger.error(f"Error stopping streaming: {e}")
            try:
                self.model.error_message = QCoreApplication.translate(
                    "VoiceMessages",
                    "Ошибка остановки стриминга: {e}",
                ).format(e=e)
                self.view.show_text_edit(True)
            except Exception:
                pass

    # --- Audio chunks ---
    def _on_raw_chunk(self, in_data: bytes):
        """Processes raw chunks directly from the microphone, sending them in portions of about 400 ms."""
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
                # Activity metric (approximate RMS)
                try:
                    import math

                    sq = 0.0
                    n = 0
                    for i in range(0, len(chunk) - 1, 2):
                        sample = int.from_bytes(chunk[i : i + 2], "little", signed=True)
                        sq += float(sample * sample)
                        n += 1
                    rms = math.sqrt(sq / n) if n else 0.0
                    # Normalize to the int16 maximum value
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
                    # Update the chunk metric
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
                        self.model.error_message = QCoreApplication.translate('VoiceStreamingController',
                            "Потоковое распознавание остановлено: достигнут лимит длительности. Измените лимит в Настройках."
                        )
                        self.stop_streaming()
                        return
                    if hasattr(self.view, "set_stream_chunk_meter"):
                        try:
                            self.view.set_stream_chunk_meter(
                                QCoreApplication.translate(
                                    "VoiceMessages",
                                    "{stream_chunk_count} чанков (~{elapsed_sec:.1f}с)",
                                ).format(
                                    stream_chunk_count=self._stream_chunk_count,
                                    elapsed_sec=elapsed_sec,
                                )
                            )
                        except Exception:
                            pass
                    elif hasattr(self.view, "set_stream_chunks"):
                        self.view.set_stream_chunks(self._stream_chunk_count)
        except Exception as e:
            self.logger.warning(f"Error processing raw_chunk: {e}")

    def _push_stream_chunk(self):
        """Reads new data from the microphone buffer and sends it as a chunk (fallback)."""
        try:
            runnable = getattr(self.audio_capture, "audio_capture_runnable", None)
            if not runnable or not hasattr(runnable, "audio_buffer"):
                return
            buf = runnable.audio_buffer
            # Incremental model: send only the new bytes
            bytes_per_second = (
                self.audio_capture.sample_rate * self.audio_capture.channels * 2
            )
            target_bytes = int(bytes_per_second * (self._target_chunk_ms / 1000.0))
            data = buf.get_all_bytes()
            if not data:
                return
            total = len(data)
            if self._stream_last_sent_len > total:
                # Buffer restarted/cleared
                self._stream_last_sent_len = 0
                self._stream_accumulator = bytearray()
            # New portion
            new_bytes = data[self._stream_last_sent_len :]
            self._stream_last_sent_len = total
            if new_bytes:
                self._stream_accumulator.extend(new_bytes)
            # Send chunks of a fixed target size
            while len(self._stream_accumulator) >= target_bytes:
                chunk = bytes(self._stream_accumulator[:target_bytes])
                del self._stream_accumulator[:target_bytes]
                # Per-chunk activity metric (fallback)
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
                        self.model.error_message = QCoreApplication.translate('VoiceStreamingController',
                            "Потоковое распознавание остановлено: достигнут лимит длительности. Измените лимит в Настройках."
                        )
                        self.stop_streaming()
                        return
                    if hasattr(self.view, "set_stream_chunk_meter"):
                        try:
                            self.view.set_stream_chunk_meter(
                                QCoreApplication.translate(
                                    "VoiceMessages",
                                    "{stream_chunk_count} чанков (~{elapsed_sec:.1f}с)",
                                ).format(
                                    stream_chunk_count=self._stream_chunk_count,
                                    elapsed_sec=elapsed_sec,
                                )
                            )
                        except Exception:
                            pass
                    elif hasattr(self.view, "set_stream_chunks"):
                        self.view.set_stream_chunks(self._stream_chunk_count)
        except Exception as e:
            self.logger.warning(f"Error sending a streaming chunk: {e}")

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
