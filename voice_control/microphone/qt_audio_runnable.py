#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Module implementing a QRunnable for capturing audio in a separate thread.
Allows audio to be captured without blocking the main GUI thread.
"""

import logging
import time
import numpy as np
from typing import Optional, Callable, Dict, Any
import threading

from PySide6.QtCore import QCoreApplication, QRunnable, QThread, Signal

from ui_common.worker_result import WorkerSignals
from voice_control.microphone.audio_buffer import CircularAudioBuffer
import pyaudio

# Set up the logger
logger = logging.getLogger(__name__)


class AudioCaptureSignals(WorkerSignals):
    """Class with signals for the QRunnable, since a QRunnable itself cannot have signals"""

    # Signals
    started = Signal()
    stopped = Signal()
    error = Signal(str)
    volume_changed = Signal(float)  # Signal of a volume change (0.0 - 1.0)
    audio_buffer_updated = Signal(object)  # Signal with new audio data
    raw_chunk = Signal(bytes)  # Signal with raw chunk data


class AudioCaptureRunnable(QRunnable):
    """
    Implementation of audio capture as a QRunnable for use in QThreadPool.

    Advantages over QThread:
    - No need to create a separate thread for every capture
    - Tasks are distributed across available threads automatically
    - Less overhead and more efficient use of resources
    """

    def __init__(
        self,
        format: int = pyaudio.paInt16,
        channels: int = 1,
        rate: int = 16000,
        chunk: int = 1024,
        max_buffer_seconds: float = 60.0,
        start_active: bool = True,
    ):
        """
        Audio capture initialization

        Args:
            format: Audio format (paInt16 by default)
            channels: Number of channels (1, mono, by default)
            rate: Sample rate (16 kHz by default)
            chunk: Read buffer size (1024 by default)
            max_buffer_seconds: Maximum buffer duration in seconds
        """
        super().__init__()

        # Audio parameters: fix the format for recognition
        self.format = pyaudio.paInt16  # Fixed at 16 bits
        self.channels = 1  # Fixed to mono
        self.rate = 16000  # Fixed at 16 kHz
        self.chunk = chunk
        self.sample_width = 2  # Sample width in bytes for paInt16

        # Signals
        self.signals = AudioCaptureSignals()

        # State flags and lock
        self._lock = threading.Lock()
        self._stop_requested = False
        self._is_running = False
        # In keep-warm mode the worker and the audio stream stay alive between recordings,
        # and the callback simply discards input data until a new session is started.
        self._capture_enabled = bool(start_active)
        self._start_active = bool(start_active)
        self._stream_ready = False

        # Cached objects
        self._pyaudio = None
        self._stream = None

        # List for storing whole audio frames
        max_frames = int(max_buffer_seconds * self.rate / self.chunk) + 1
        self.frames = []

        # Ring buffer for audio data (kept for backward compatibility)
        self.audio_buffer = CircularAudioBuffer(
            max_seconds=max_buffer_seconds,
            sample_rate=self.rate,
            channels=self.channels,
            sample_width=self.sample_width,
        )

        # Capture metadata
        self.metadata = {
            "format": self.format,
            "channels": self.channels,
            "rate": self.rate,
            "chunk": self.chunk,
        }

        # Volume measurements
        self.volume_measure_interval = 0.1  # Seconds between volume measurements
        self.last_volume_time = 0
        self.current_volume = 0.0

        # Counters for optimising logging
        self._audio_data_call_count = 0
        self._total_data_received = 0

    def _on_audio_data(self, in_data, frame_count, time_info, status):
        """
        Callback function for processing audio data in real time

        Args:
            in_data: Input data from the microphone (bytes)
            frame_count: Number of frames
            time_info: Timing information
            status: Stream status

        Returns:
            Tuple (None, pyaudio.paContinue) to continue recording
        """
        # If the signals object is already cleared, the runnable is inactive or a stop is requested, exit.
        if (
            not hasattr(self, "signals")
            or self.signals is None
            or not self._is_running
            or self._stop_requested
        ):
            logger.debug(
                f"_on_audio_data: Exiting the callback. signals={hasattr(self, 'signals') and self.signals is not None}, _is_running={self._is_running}, _stop_requested={self._stop_requested}"
            )
            return (None, pyaudio.paComplete)

        with self._lock:
            capture_enabled = self._capture_enabled
        if not capture_enabled:
            # The microphone is already acquired, but the user has not started a new recording yet.
            # The stream must keep running, and the sound is not saved anywhere.
            return (None, pyaudio.paContinue)

        try:
            # Optimised logging with a counter
            data_size = len(in_data) if in_data else 0
            self._audio_data_call_count += 1
            self._total_data_received += data_size

            # Log every 50 calls or on empty data
            if self._audio_data_call_count % 50 == 0 or data_size == 0:
                logger.debug(
                    f"_on_audio_data: Call #{self._audio_data_call_count}, frame_count={frame_count}"
                )

            # Add the data to the frame list and the buffer
            self.frames.append(in_data)
            self.audio_buffer.add_bytes(in_data)
            # Pass the raw chunk data directly to subscribers
            if self.signals:
                try:
                    self.signals.raw_chunk.emit(in_data)
                except RuntimeError:
                    logger.warning(
                        "AudioCaptureSignals (C++) deleted during emit raw_chunk"
                    )

            # Log the buffer state only every 50 calls
            if self._audio_data_call_count % 50 == 0:
                frames_count = len(self.frames)
                buffer_size = (
                    self.audio_buffer.get_size()
                    if hasattr(self.audio_buffer, "get_size")
                    else "unknown"
                )
                logger.debug(
                    f"_on_audio_data: frames={frames_count}, buffer size={buffer_size}"
                )

            # Measure the sound volume
            self._calculate_volume(in_data)

            # Re-check the state before emitting signals
            if not self.signals or not self._is_running or self._stop_requested:
                return (None, pyaudio.paComplete)

            current_time = time.time()
            if current_time - self.last_volume_time >= self.volume_measure_interval:
                self.last_volume_time = current_time
                if (
                    self.signals
                ):  # Additional check right before calling emit
                    try:
                        self.signals.volume_changed.emit(self.current_volume)
                    except RuntimeError:
                        logger.warning(
                            "AudioCaptureSignals (C++) deleted while trying to emit volume_changed. Clearing self.signals."
                        )
                        self.signals = None  # Critically important to prevent further errors
                        self._is_running = False
                        return (None, pyaudio.paComplete)

            # One more check before the next emission
            if not self.signals or not self._is_running or self._stop_requested:
                return (None, pyaudio.paComplete)

            if self.signals:  # Additional check
                try:
                    self.signals.audio_buffer_updated.emit(self.audio_buffer)
                except RuntimeError:
                    logger.warning(
                        "AudioCaptureSignals (C++) deleted while trying to emit audio_buffer_updated. Clearing self.signals."
                    )
                    self.signals = None  # Critically important
                    self._is_running = False
                    return (None, pyaudio.paComplete)

        except Exception as e:
            # Log the error only if we are not stopping and signals still exists
            if (
                hasattr(self, "signals")
                and self.signals
                and self._is_running
                and not self._stop_requested
            ):
                logger.error(f"Error in the audio handler: {e}")

        # Final check before returning
        if (
            not hasattr(self, "signals")
            or self.signals is None
            or not self._is_running
            or self._stop_requested
        ):
            return (None, pyaudio.paComplete)
        else:
            return (None, pyaudio.paContinue)

    def _calculate_volume(self, audio_data):
        """
        Calculates the volume level from audio data

        Args:
            audio_data: Audio data as bytes (bytes)
        """
        try:
            # Conversion of bytes to a numpy array
            audio_array = np.frombuffer(audio_data, dtype=np.int16)

            # Volume level calculation (RMS)
            if len(audio_array) > 0:
                # Conversion to the range from -1 to 1
                normalized = audio_array.astype(np.float32) / 32768.0

                # Root mean square calculation
                rms = np.sqrt(np.mean(normalized**2))

                # Normalization to the 0-1 range on a logarithmic scale
                if rms > 0:
                    log_volume = np.log10(
                        rms * 9 + 1
                    )  # Scaling for better display
                    self.current_volume = min(1.0, max(0.0, log_volume))
                else:
                    self.current_volume = 0.0
        except Exception as e:
            logger.error(f"Error while calculating volume: {e}")

    def run(self):
        """Start audio capture in a separate thread"""
        try:
            # Clear the frame list
            logger.info(
                f"[DIAGNOSTICS] Starting AudioCaptureRunnable. Clearing frames (there were {len(getattr(self, 'frames', []))} frames)"
            )
            self.frames = []
            self._audio_data_call_count = 0  # Counter reset
            self._total_data_received = 0  # Reset the total volume
            self._is_running = True  # Set the active flag
            self._stop_requested = False  # Reset the stop request flag

            # PyAudio initialization
            self._initialize_audio()

            # Start the audio stream via callback
            self._start_audio_stream_with_callback()
            self._stream_ready = True

            if self.signals and self._capture_enabled:  # Check before emit
                self.signals.started.emit()

            while self._is_running:
                with self._lock:
                    if self._stop_requested:
                        self._is_running = False
                        break
                QThread.msleep(50)

            self._is_running = False

            # Diagnostics before stopping
            frames_count = len(self.frames) if hasattr(self, "frames") else 0
            buffer_size = (
                self.audio_buffer.get_size()
                if hasattr(self.audio_buffer, "get_size")
                else "unknown"
            )
            logger.info(
                f"[DIAGNOSTICS] Stopping AudioCaptureRunnable. Collected {frames_count} frames, buffer size: {buffer_size}"
            )

            self._stop_audio_stream()

            if self.signals:  # Check before emit
                try:
                    self.signals.stopped.emit()
                except RuntimeError:
                    logger.warning(
                        "AudioCaptureSignals (C++) deleted before signals.stopped."
                    )

        except Exception as e:
            logger.error(f"Error in the audio capture thread: {e}", exc_info=True)
            self._is_running = False
            if self.signals:  # Check before emit
                try:
                    self.signals.error.emit(str(e))
                except RuntimeError:
                    logger.warning(
                        f"AudioCaptureSignals (C++) deleted before signals.error for '{e}'."
                    )
        finally:
            self._is_running = False
            self._stream_ready = False
            self._capture_enabled = False
            self._stop_requested = True  # Make sure a stop is requested for any remaining callbacks
            # Critically important: clear the reference to the signals object.
            # This prevents using self.signals in _on_audio_data if the callback is called after run() exits.
            # The application owns the object, so it is deleted in the GUI thread, after
            # the signals already sent, and not here with its last Python reference.
            signals, self.signals = self.signals, None
            if signals is not None:
                signals.release()

    def stop(self):
        """Request to stop audio capture."""
        with self._lock:  # Thread-safe flag setting
            self._stop_requested = True
        logger.info("Request to stop AudioCaptureRunnable received.")

    def can_reuse(self) -> bool:
        """Returns True while the worker can be activated for a new recording."""
        return bool(self.signals is not None and not self._stop_requested)

    def begin_capture(self) -> bool:
        """Starts a new session without reopening the already warmed-up microphone."""
        with self._lock:
            if self._stop_requested or self.signals is None:
                return False
            self.frames = []
            self.audio_buffer.clear()
            self._audio_data_call_count = 0
            self._total_data_received = 0
            self._start_active = True
            self._capture_enabled = True
            stream_ready = self._stream_ready

        if stream_ready and self.signals:
            self.signals.started.emit()
        return True

    def pause_capture(self) -> bool:
        """Stops accumulating sound while keeping the PyAudio stream open."""
        with self._lock:
            if self.signals is None:
                return False
            self._capture_enabled = False
        return True

    def _initialize_audio(self):
        """Initialization of PyAudio and the audio stream."""
        try:
            self._pyaudio = pyaudio.PyAudio()
        except Exception as e:
            logger.error(f"Failed to initialize PyAudio: {e}")
            raise RuntimeError(QCoreApplication.translate(
                "VoiceMessages",
                "Не удалось инициализировать PyAudio: {e}",
            ).format(e=e))

    def _start_audio_stream(self):
        """Start the audio capture stream (blocking mode)"""
        try:
            self._stream = self._pyaudio.open(
                format=self.format,
                channels=self.channels,
                rate=self.rate,
                input=True,
                frames_per_buffer=self.chunk,
            )
        except Exception as e:
            logger.error(f"Failed to open the audio stream: {e}")
            raise RuntimeError(QCoreApplication.translate(
                "VoiceMessages",
                "Не удалось открыть аудиопоток: {e}",
            ).format(e=e))

    def _start_audio_stream_with_callback(self):
        """Start the audio stream using a callback function"""
        try:
            logger.info("Attempting to open audio stream with callback.")
            if self._pyaudio is None:
                logger.error(
                    "PyAudio instance (self._pyaudio) is None before opening stream. Attempting to initialize."
                )
                self._initialize_audio()  # Attempt to initialize if not done yet
                if self._pyaudio is None:
                    logger.error(
                        "PyAudio instance is still None after re-attempting initialization. Aborting stream opening."
                    )
                    raise RuntimeError("PyAudio not initialized.")

            logger.info("Available input audio devices:")
            try:
                default_input_device_index = (
                    self._pyaudio.get_default_input_device_info()["index"]
                )
                logger.info(f"Default input device index: {default_input_device_index}")
                for i in range(self._pyaudio.get_device_count()):
                    dev_info = self._pyaudio.get_device_info_by_index(i)
                    # if dev_info.get('maxInputChannels') > 0:
                    # logger.info(f"  Device {i}: {dev_info.get('name')}, "
                    #             f"Max Input Channels: {dev_info.get('maxInputChannels')}, "
                    #             f"Default Sample Rate: {dev_info.get('defaultSampleRate')}, "
                    #             f"Host API: {self._pyaudio.get_host_api_info_by_index(dev_info.get('hostApi'))['name']}")
            except Exception as e_dev_log:
                logger.error(f"Error logging audio devices: {e_dev_log}")

            logger.info(
                f"Opening stream with parameters: format={self.format}, channels={self.channels}, "
                f"rate={self.rate}, chunk_size={self.chunk}, input=True, input_device_index=None (default)"
            )

            # Use a callback function to process audio data in real time
            self._stream = self._pyaudio.open(
                format=self.format,  # Fixed 16-bit format
                channels=self.channels,  # Always 1 channel (mono)
                rate=self.rate,  # Fixed 16 kHz rate
                input=True,  # Input stream (microphone capture)
                frames_per_buffer=self.chunk,  # Buffer size
                stream_callback=self._on_audio_data,  # Callback function
            )
            logger.info(
                f"Audio stream started with parameters: {self.rate} Hz, {self.channels} channel(s), format {self.format}"
            )
            # Start the thread
            self._stream.start_stream()
        except Exception as e:
            logger.error(f"Failed to open the audio stream with a callback: {e}")
            raise RuntimeError(QCoreApplication.translate(
                "VoiceMessages",
                "Не удалось открыть аудиопоток с callback: {e}",
            ).format(e=e))

    def _stop_audio_stream(self):
        """Stopping and cleaning up the audio stream"""
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
                self._stream = None
            except Exception as e:
                logger.warning(f"Error while closing the audio stream: {e}")

        if self._pyaudio:
            try:
                self._pyaudio.terminate()
                self._pyaudio = None
            except Exception as e:
                logger.warning(f"Error while shutting down PyAudio: {e}")

    def _measure_and_emit_volume(self, audio_data):
        """Volume measurement and signal sending"""
        try:
            # Conversion of bytes to a numpy array
            audio_array = np.frombuffer(audio_data, dtype=np.int16)

            # Volume level calculation (RMS)
            if len(audio_array) > 0:
                # Conversion to the range from -1 to 1
                normalized = audio_array.astype(np.float32) / 32768.0

                # Root mean square calculation
                rms = np.sqrt(np.mean(normalized**2))

                # Normalization to the 0-1 range on a logarithmic scale
                # (more natural for human perception)
                if rms > 0:
                    log_volume = np.log10(
                        rms * 9 + 1
                    )  # Scaling for better display
                    volume_level = min(1.0, max(0.0, log_volume))
                else:
                    volume_level = 0.0

                # Sending the signal with the volume level
                self.signals.volume_changed.emit(volume_level)
        except Exception as e:
            logger.warning(f"Error while measuring volume: {e}")
            # Do not propagate the exception, so that recording is not interrupted
