"""
Module for capturing audio from the microphone using PySide6.
Implementation of a class for recording audio with PyAudio in a Qt application

Optimised version that uses QThreadPool instead of creating a
QThread for every recording, which reduces overhead and improves performance.
"""

import os
import sys
import time
import wave
import logging
import numpy as np
import pyaudio
from typing import Optional, List, Dict, Any, Tuple, BinaryIO

from PySide6.QtCore import QObject, Signal, Slot, QThreadPool

# Import the new optimised components
from voice_control.microphone.qt_audio_runnable import AudioCaptureRunnable

# Logging setup
logger = logging.getLogger(__name__)


def _clean_audio_log_text(value: object, *, fallback: str = "") -> str:
    text = str(value or fallback or "")
    for encoding in ("cp1251", "latin1"):
        try:
            repaired = text.encode(encoding).decode("utf-8")
        except UnicodeError:
            continue
        if repaired and repaired != text:
            return repaired
    return text


class QtAudioCapture(QObject):
    """
    Class for capturing audio from the microphone using QThreadPool.

    Optimised version that uses AudioCaptureRunnable instead of
    accessing QAudioSource directly, to reduce the load on the main GUI thread.

    It can:
    - Get the list of available audio input devices
    - Select an input device
    - Record audio from the microphone
    - Get the sound volume level
    - Save the recorded audio to a WAV file
    """

    # Signals
    recording_started = Signal()  # Signal that recording has started
    recording_stopped = Signal()  # Signal that recording has finished
    volume_changed = Signal(float)  # Signal of a volume change (0.0 - 1.0)

    def __init__(self, parent=None):
        """
        Initialization of the audio capture object.

        Args:
            parent: Parent Qt object (None by default)
        """
        super().__init__(parent)

        # Parameter initialization
        self.current_device_index = 0
        self.available_devices = []
        self.is_recording = False
        self.start_time = 0
        self.last_recording_duration = 0.0

        # Audio format settings
        self.sample_rate = 16000  # Sample rate (Hz) - lowered to work better with speech recognition
        self.sample_size = 16  # Sample size (bits)
        self.channels = 1  # Number of channels (1 is mono)
        self.chunk_size = 1024  # Chunk size for reading

        # Audio recording object and thread pool
        self.audio_capture_runnable = None
        self.thread_pool = QThreadPool.globalInstance()

        # Cached data of the last recording
        self._cached_audio_data = b""
        self._cached_metadata = (16000, 1, 2)  # rate, channels, sample_width

        # Get the maximum number of threads and reserve an extra thread for the UI
        max_threads = max(2, self.thread_pool.maxThreadCount())
        logger.debug("Audio thread pool max threads: %s", max_threads)

        # Input device initialization
        self._init_audio_devices()

    def _init_audio_devices(self):
        """Initialization of audio input devices."""
        try:
            # Use PyAudio to get the device list
            p = pyaudio.PyAudio()

            # Get the device list
            self.available_devices = []
            device_count = p.get_device_count()

            for i in range(device_count):
                try:
                    device_info = p.get_device_info_by_index(i)
                    # Keep only input devices
                    if device_info.get("maxInputChannels", 0) > 0:
                        device_name = _clean_audio_log_text(
                            device_info.get("name"),
                            fallback=f"Device {i}",
                        )
                        self.available_devices.append(
                            {
                                "index": i,
                                "name": device_name,
                                "channels": device_info.get("maxInputChannels", 1),
                                "sample_rate": int(
                                    device_info.get("defaultSampleRate", 44100)
                                ),
                            }
                        )
                        # logger.info("Found audio input device: %s", device_name)
                except Exception as e:
                    logger.warning(
                        "Could not read audio input device %s info: %s",
                        i,
                        e,
                    )

            # If there are available devices, select the first one
            if self.available_devices:
                self.set_device(self.available_devices[0]["index"])
            else:
                logger.warning("No audio input devices are available")

            # Release resources
            p.terminate()

        except Exception as e:
            logger.error("Audio initialization failed: %s", e)

    def get_available_devices(self) -> List[Dict[str, Any]]:
        """
        Get the list of available audio input devices.

        Returns:
            List of dictionaries with device information:
            [{'index': int, 'name': str, 'channels': int, 'sample_rate': int}, ...]
        """
        # If the devices are not initialized yet, initialize them
        if not self.available_devices:
            self._init_audio_devices()

        return self.available_devices

    def set_device(self, device_index: int) -> bool:
        """
        Set the input device by index.

        Args:
            device_index: Device index

        Returns:
            True if the device was set successfully, otherwise False
        """
        # Find the device by index
        device = None
        for dev in self.available_devices:
            if dev["index"] == device_index:
                device = dev
                break

        if not device:
            logger.error("Audio input device index %s was not found", device_index)
            return False

        # Save the current device index
        self.current_device_index = device_index
        logger.info(
            "Selected audio input device: %s",
            _clean_audio_log_text(device.get("name"), fallback=f"Device {device_index}"),
        )

        # Restart recording if it was active
        was_recording = self.is_recording
        if was_recording:
            self.stop_recording()

        # Apply the device settings
        self.channels = min(
            device.get("channels", 1), 1
        )  # Limit to 1 channel for speech recognition

        # Resume recording if needed
        if was_recording:
            self.start_recording()

        return True

    def start_recording(self) -> bool:
        """
        Start audio recording using a QRunnable in the thread pool.

        Returns:
            True if recording was started successfully, otherwise False
        """
        if self.is_recording:
            logger.warning("Audio recording is already running")
            return False

        try:
            self._cached_audio_data = b""

            runnable = self.audio_capture_runnable
            can_reuse = getattr(runnable, "can_reuse", None)
            if runnable is not None and callable(can_reuse) and can_reuse():
                if runnable.begin_capture():
                    self.is_recording = True
                    self.start_time = time.time()
                    logger.info(
                        "Audio recording started using the pre-warmed microphone stream"
                    )
                    return True

            # Forcibly clear the previous recording object to prevent
            # data from previous recordings accumulating
            if self.audio_capture_runnable:
                self.audio_capture_runnable = None
                logger.debug("Previous AudioCaptureRunnable object was cleared")

            # Create a new object for recording audio in a separate thread
            # Increase the ring buffer size to ~15 MB
            bytes_per_second = (
                self.sample_rate * self.channels * 2
            )  # sample_width=2 (paInt16)
            target_buffer_bytes = 15 * 1024 * 1024  # 15 MB
            max_buffer_seconds = float(target_buffer_bytes) / float(bytes_per_second)
            self.audio_capture_runnable = self._create_runnable(
                max_buffer_seconds=max_buffer_seconds,
                start_active=True,
            )

            # Start the task in the thread pool
            self.thread_pool.start(self.audio_capture_runnable)

            # Mark the start of recording
            self.is_recording = True
            self.start_time = time.time()
            logger.info("Audio recording started in the thread pool")

            return True

        except Exception as e:
            logger.error("Failed to start audio recording: %s", e)
            return False

    def _max_buffer_seconds(self) -> float:
        bytes_per_second = self.sample_rate * self.channels * 2
        return float(15 * 1024 * 1024) / float(bytes_per_second)

    def _create_runnable(
        self, *, max_buffer_seconds: float, start_active: bool
    ) -> AudioCaptureRunnable:
        runnable = AudioCaptureRunnable(
            format=pyaudio.paInt16,
            channels=self.channels,
            rate=self.sample_rate,
            chunk=self.chunk_size,
            max_buffer_seconds=max_buffer_seconds,
            start_active=start_active,
        )
        runnable.signals.started.connect(self._on_recording_started)
        runnable.signals.stopped.connect(self._on_recording_stopped)
        runnable.signals.error.connect(self._on_recording_error)
        runnable.signals.volume_changed.connect(self.volume_changed)
        return runnable

    def _ensure_warm_runnable(self) -> Optional[AudioCaptureRunnable]:
        runnable = self.audio_capture_runnable
        if runnable is not None and runnable.can_reuse():
            return runnable
        try:
            runnable = self._create_runnable(
                max_buffer_seconds=self._max_buffer_seconds(),
                start_active=False,
            )
            self.audio_capture_runnable = runnable
            self.thread_pool.start(runnable)
            logger.info("Microphone warm-up started")
            return runnable
        except Exception:
            logger.exception("Failed to pre-warm the microphone")
            self.audio_capture_runnable = None
            return None

    def prewarm_microphone(self) -> bool:
        """Open an idle stream for the next recording without keeping it forever."""

        if self.is_recording:
            return True
        return self._ensure_warm_runnable() is not None

    def release_prewarmed_microphone(self) -> None:
        """Release a one-shot warm stream when no recording consumed it."""

        if self.is_recording:
            return
        self.shutdown_warm_microphone()

    def shutdown_warm_microphone(self) -> None:
        """Fully releases the warmed-up microphone stream."""
        runnable = self.audio_capture_runnable
        if runnable is None:
            return
        try:
            runnable.stop()
        except Exception:
            logger.exception("Failed to stop the warm microphone stream")
        self.audio_capture_runnable = None

    @Slot()
    def _on_recording_started(self):
        """Handler of the recording-started signal"""
        logger.debug("Audio recording started signal received")
        self.recording_started.emit()

    @Slot()
    def _on_recording_stopped(self):
        """Handler of the recording-finished signal"""
        logger.debug("Audio recording stopped signal received")
        was_recording = self.is_recording
        self.is_recording = False
        if was_recording:
            self.recording_stopped.emit()

    @Slot(str)
    def _on_recording_error(self, error_message):
        """Handler of the recording-error signal"""
        error_text = _clean_audio_log_text(error_message)
        logger.error("[DIAGNOSTICS] Audio recording error: %s", error_text)
        was_recording = self.is_recording

        # Log the state before clearing
        if self.audio_capture_runnable:
            frames_count = len(getattr(self.audio_capture_runnable, "frames", []))
            buffer_exists = (
                hasattr(self.audio_capture_runnable, "audio_buffer")
                and self.audio_capture_runnable.audio_buffer is not None
            )
            logger.warning(
                "[DIAGNOSTICS] Before clearing runnable after error: "
                "frames=%s, buffer_exists=%s",
                frames_count,
                buffer_exists,
            )

        self.is_recording = False
        # Clear the recording object on error
        logger.warning(
            "[DIAGNOSTICS] Clearing audio_capture_runnable after error: %s",
            error_text,
        )
        self.audio_capture_runnable = None
        if was_recording:
            self.recording_stopped.emit()

    def get_last_recording_duration(self) -> float:
        """
        Returns the duration of the last recording in seconds.

        Returns:
            Duration of the last recording in seconds.
        """
        return self.last_recording_duration

    def stop_recording(self) -> bool:
        """
        Stop audio recording.

        Returns:
            True if recording was stopped successfully, otherwise False
        """
        if not self.is_recording:
            logger.warning("[DIAGNOSTICS] Audio recording is not running")
            return False

        try:
            # Stop recording in the thread
            if self.audio_capture_runnable:
                # Log the state before stopping
                frames_count = len(getattr(self.audio_capture_runnable, "frames", []))
                buffer_exists = (
                    hasattr(self.audio_capture_runnable, "audio_buffer")
                    and self.audio_capture_runnable.audio_buffer is not None
                )
                runnable_running = getattr(
                    self.audio_capture_runnable, "_is_running", "unknown"
                )
                logger.info(
                    "[DIAGNOSTICS] Before stop: frames=%s, buffer_exists=%s, "
                    "_is_running=%s",
                    frames_count,
                    buffer_exists,
                    runnable_running,
                )

                self.audio_capture_runnable.stop()
                logger.info("[DIAGNOSTICS] stop() was called for runnable")

                # Calculate the recording duration
                duration = time.time() - self.start_time
                self.last_recording_duration = duration
                logger.info(
                    "[DIAGNOSTICS] Audio recording stop requested; duration=%.2f sec",
                    duration,
                )

                # Log the state after stopping, but before clearing
                frames_count_after = len(
                    getattr(self.audio_capture_runnable, "frames", [])
                )
                logger.info(
                    "[DIAGNOSTICS] After stop before cleanup: frames=%s",
                    frames_count_after,
                )

                # Cache the data before clearing the runnable
                self._cache_audio_data()

                # REASON FOR CLEARING the runnable:
                # 1. Prevent data accumulating between recordings
                # 2. Release resources (PyAudio stream, buffers)
                # 3. Guarantee a clean state for the next recording
                # 4. Avoid memory leaks across repeated recordings
                logger.info(
                    "[DIAGNOSTICS] Clearing audio_capture_runnable after normal stop "
                    "to release resources"
                )
                self.audio_capture_runnable = None
                logger.debug(
                    "[DIAGNOSTICS] AudioCaptureRunnable object was cleared after stop"
                )

                return True
            else:
                logger.error("[DIAGNOSTICS] Recording object is not initialized")
                logger.warning(
                    "[DIAGNOSTICS] audio_capture_runnable is already None in "
                    "stop_recording"
                )
                self.is_recording = False
                self.recording_stopped.emit()
                return False

        except Exception as e:
            logger.error("[DIAGNOSTICS] Failed to stop audio recording: %s", e)
            self.is_recording = False
            # Clear the recording object on a stop error
            self.audio_capture_runnable = None
            self.recording_stopped.emit()
            return False

    def _cache_audio_data(self):
        """Caches the audio data from the runnable before it is cleared"""
        if not self.audio_capture_runnable:
            logger.warning("[DIAGNOSTICS] No runnable is available for audio caching")
            return

        try:
            # Get the audio parameters
            rate = self.audio_capture_runnable.rate
            channels = self.audio_capture_runnable.channels
            sample_width = self.audio_capture_runnable.sample_width
            self._cached_metadata = (rate, channels, sample_width)

            # Try to get the data from frames
            if (
                hasattr(self.audio_capture_runnable, "frames")
                and self.audio_capture_runnable.frames
            ):
                frames_count = len(self.audio_capture_runnable.frames)
                self._cached_audio_data = b"".join(self.audio_capture_runnable.frames)
                logger.info(
                    "[DIAGNOSTICS] Cached audio from frames: frames=%s",
                    frames_count,
                )
            # If frames is empty, try the buffer
            elif (
                hasattr(self.audio_capture_runnable, "audio_buffer")
                and self.audio_capture_runnable.audio_buffer
            ):
                buffer_data = self.audio_capture_runnable.audio_buffer.get_all_bytes()
                self._cached_audio_data = buffer_data
                logger.info("[DIAGNOSTICS] Cached audio from buffer")
            else:
                self._cached_audio_data = b""
                logger.warning("[DIAGNOSTICS] No audio data is available for caching")

        except Exception as e:
            logger.error("[DIAGNOSTICS] Failed to cache audio data: %s", e)
            self._cached_audio_data = b""

    def get_recorded_data(self) -> tuple:
        """
        Get the recorded audio data with format metadata.

        Returns:
            tuple: A tuple (raw_data, sample_rate, channels, sample_width) with the audio data and its parameters:
                raw_data (bytes): Raw bytes of the audio recording
                sample_rate (int): Sample rate in Hz
                channels (int): Number of channels
                sample_width (int): Sample width in bytes (2 for int16)
        """
        logger.debug(
            "[DIAGNOSTICS] get_recorded_data called; "
            "audio_capture_runnable_exists=%s",
            self.audio_capture_runnable is not None,
        )

        # If the runnable still exists, get the data directly
        if self.audio_capture_runnable:
            logger.debug("[DIAGNOSTICS] Reading audio data directly from runnable")
            return self._get_data_from_runnable()

        # If the runnable is cleared, use the cached data
        logger.info("[DIAGNOSTICS] Using cached audio data")
        rate, channels, sample_width = self._cached_metadata
        return (self._cached_audio_data, rate, channels, sample_width)

    def _get_data_from_runnable(self) -> tuple:
        """Gets data directly from the runnable"""
        if not self.audio_capture_runnable:
            logger.warning(
                "[DIAGNOSTICS] AudioCaptureRunnable is missing; returning empty data"
            )
            return (b"", 16000, 1, 2)

        # Get the audio parameters
        rate = self.audio_capture_runnable.rate
        channels = self.audio_capture_runnable.channels
        sample_width = self.audio_capture_runnable.sample_width

        # Try to get the data from frames
        if (
            hasattr(self.audio_capture_runnable, "frames")
            and self.audio_capture_runnable.frames
        ):
            frames_count = len(self.audio_capture_runnable.frames)
            logger.info(
                "[DIAGNOSTICS] Reading audio data from frames: frames=%s",
                frames_count,
            )
            raw_data = b"".join(self.audio_capture_runnable.frames)
            logger.info("[DIAGNOSTICS] Audio data from frames is ready")
            return (raw_data, rate, channels, sample_width)

        # If frames is empty or missing, try the buffer
        if (
            hasattr(self.audio_capture_runnable, "audio_buffer")
            and self.audio_capture_runnable.audio_buffer
        ):
            logger.info(
                "[DIAGNOSTICS] Frames are empty or missing; reading from audio_buffer"
            )
            buffer_data = self.audio_capture_runnable.audio_buffer.get_all_bytes()
            logger.info("[DIAGNOSTICS] Audio data from buffer is ready")
            return (buffer_data, rate, channels, sample_width)

        # If both sources are unavailable
        logger.warning("[DIAGNOSTICS] Neither frames nor audio_buffer contains data")
        logger.warning(
            "[DIAGNOSTICS] frames attribute available: %s",
            hasattr(self.audio_capture_runnable, "frames"),
        )
        logger.warning(
            "[DIAGNOSTICS] audio_buffer attribute available: %s",
            hasattr(self.audio_capture_runnable, "audio_buffer"),
        )

        if hasattr(self.audio_capture_runnable, "frames"):
            logger.warning(
                "[DIAGNOSTICS] frames is empty: %s",
                len(self.audio_capture_runnable.frames) == 0,
            )
        if hasattr(self.audio_capture_runnable, "audio_buffer"):
            logger.warning(
                "[DIAGNOSTICS] audio_buffer is empty: %s",
                self.audio_capture_runnable.audio_buffer is None,
            )

        return (b"", rate, channels, sample_width)

    def save_to_wav(self, file_path: str) -> bool:
        """
        Save the recorded audio data to a WAV file.

        Args:
            file_path: Path of the file to save

        Returns:
            True if the file was saved successfully, otherwise False
        """
        # Get the recorded data
        audio_data = self.get_recorded_data()

        if not audio_data:
            logger.warning("No audio data is available to save")
            return False

        try:
            # Create the directory if needed
            os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)

            # Open the file for writing
            with wave.open(file_path, "wb") as wf:
                wf.setnchannels(self.channels)
                wf.setsampwidth(self.sample_size // 8)  # Convert bits to bytes
                wf.setframerate(self.sample_rate)
                wf.writeframes(audio_data)

            logger.info("Audio was saved to file: %s", file_path)
            return True
        except Exception as e:
            logger.error("Failed to save WAV file: %s", e)
            return False

    def get_recording_duration(self) -> float:
        """
        Get the current recording duration in seconds.

        Returns:
            Recording duration in seconds, or 0 if nothing is being recorded
        """
        if not self.is_recording:
            return 0.0

        return time.time() - self.start_time

    def get_last_seconds(self, seconds: float) -> bytearray:
        """
        Get the last N seconds of the recording.

        Args:
            seconds: Number of seconds to get

        Returns:
            The last N seconds of the recording as a bytearray
        """
        if not self.audio_capture_runnable or not self.is_recording:
            return bytearray()

        # Get data from the audio buffer
        return bytearray(
            self.audio_capture_runnable.audio_buffer.get_last_seconds(seconds)
        )


# Usage example
if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication

    # Create the Qt application
    app = QApplication(sys.argv)

    # Logging setup through the global configuration
    if not logging.getLogger().hasHandlers():
        try:
            from logging_config import ensure_logging_configured

            ensure_logging_configured(log_level=logging.INFO)
        except ImportError:
            logging.basicConfig(level=logging.INFO)

    # Create the audio capture object
    audio_capture = QtAudioCapture()

    # Get the list of available devices
    devices = audio_capture.get_available_devices()
    for device in devices:
        print(f"Index: {device['index']}, Name: {device['name']}")

    # Select the first device
    if devices:
        audio_capture.set_device(devices[0]["index"])

    # Start recording
    audio_capture.start_recording()

    # Wait 5 seconds
    time.sleep(5)

    # Stop recording
    audio_capture.stop_recording()

    # Exit the application
    sys.exit(0)
