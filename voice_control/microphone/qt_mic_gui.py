"""
Graphical interface for microphone control using PySide6.
"""

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications

import os
import sys
import time
import logging
from typing import Optional, List, Dict, Any, Tuple
from datetime import datetime

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QComboBox,
    QProgressBar,
    QFileDialog,
    QGroupBox,
)
from PySide6.QtCore import QEvent, Qt, QTimer, Signal, Slot

# Import our audio capture module
from voice_control.microphone.qt_audio_capture import QtAudioCapture
from voice_control.runtime_paths import get_voice_runtime_file

# Logging setup
logger = logging.getLogger(__name__)


class MicrophoneControlWidget(QWidget):
    """
    Widget for microphone control.
    Includes device selection, control buttons and a volume indicator.
    """

    # Signals
    recording_started = Signal()  # Signal that recording has started
    recording_stopped = Signal(str)  # Signal that recording has finished (with the file path)

    def __init__(self, parent=None):
        """
        Initialization of the microphone control widget.

        Args:
            parent: Parent widget (None by default)
        """
        super().__init__(parent)

        # Component initialization
        self.init_ui()

        # Audio capture initialization
        self.audio_capture = QtAudioCapture(self)

        # Connect the signals
        self.audio_capture.recording_started.connect(self.on_recording_started)
        self.audio_capture.recording_stopped.connect(self.on_recording_stopped)
        self.audio_capture.volume_changed.connect(self.on_volume_changed)

        # Fill the device list
        self.refresh_devices()

        # Timer for updating the recording time
        self.timer = QTimer(self)
        self.timer.setInterval(100)  # 100 ms
        self.timer.timeout.connect(self.update_recording_time)

        # Path to the last recorded file
        self.last_recording_path = None

        # Directory for saving recordings
        self.recordings_dir = str(get_voice_runtime_file("recordings"))
        os.makedirs(self.recordings_dir, exist_ok=True)

    def init_ui(self):
        """Initialization of the user interface."""
        # Main layout
        main_layout = QVBoxLayout(self)

        # Device selection group
        device_group = QGroupBox(self.tr("Устройство ввода"))
        device_layout = QHBoxLayout(device_group)

        # Device drop-down list
        self.device_combo = QComboBox()
        device_layout.addWidget(QLabel(self.tr("Микрофон:")))
        device_layout.addWidget(self.device_combo)

        # Device list refresh button
        self.refresh_button = QPushButton(self.tr("Обновить"))
        set_compact_icon(self.refresh_button, self.tr("Обновить"), glyph='refresh')
        self.refresh_button.clicked.connect(self.refresh_devices)
        device_layout.addWidget(self.refresh_button)
        device_layout.addStretch(1)

        main_layout.addWidget(device_group)

        # Recording control group
        control_group = QGroupBox(self.tr("Управление записью"))
        control_layout = QVBoxLayout(control_group)

        # Volume indicator
        volume_layout = QHBoxLayout()
        volume_layout.addWidget(QLabel(self.tr("Громкость:")))

        self.volume_bar = QProgressBar()
        self.volume_bar.setMinimum(0)
        self.volume_bar.setMaximum(100)
        self.volume_bar.setValue(0)
        volume_layout.addWidget(self.volume_bar)

        control_layout.addLayout(volume_layout)

        # Recording time
        time_layout = QHBoxLayout()
        time_layout.addWidget(QLabel(self.tr("Время записи:")))

        self.time_label = QLabel(self.tr("00:00.0"))
        time_layout.addWidget(self.time_label)
        time_layout.addStretch()

        control_layout.addLayout(time_layout)

        # Control buttons
        button_layout = QHBoxLayout()

        self.record_button = QPushButton(self.tr("Начать запись"))
        self.record_button.clicked.connect(self.toggle_recording)
        button_layout.addWidget(self.record_button)

        self.save_button = QPushButton(self.tr("Сохранить запись"))
        self.save_button.clicked.connect(self.save_recording)
        self.save_button.setEnabled(False)
        button_layout.addWidget(self.save_button)

        control_layout.addLayout(button_layout)

        main_layout.addWidget(control_group)
        main_layout.addStretch(1)

        self.retranslate_ui()

    def retranslate_ui(self):
        """Updates the interface translations."""
        set_compact_icon(self.refresh_button, self.tr("Обновить устройства ввода"), glyph="refresh")

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def refresh_devices(self):
        """Refresh the list of available input devices."""
        # Save the current choice
        current_index = self.device_combo.currentIndex()

        # Clear the list
        self.device_combo.clear()

        # Get the device list
        devices = self.audio_capture.get_available_devices()

        # Fill the drop-down list
        for device in devices:
            self.device_combo.addItem(device["name"], device["index"])

        # Restore the selection if possible
        if current_index >= 0 and current_index < self.device_combo.count():
            self.device_combo.setCurrentIndex(current_index)
        elif self.device_combo.count() > 0:
            self.device_combo.setCurrentIndex(0)
            # Set the device
            self.on_device_changed(0)

        # Connect the selection change signal
        self.device_combo.currentIndexChanged.connect(self.on_device_changed)

    @Slot(int)
    def on_device_changed(self, index: int):
        """
        Handler of a change of the selected device.

        Args:
            index: Index of the selected item in the drop-down list
        """
        if index < 0:
            return

        # Get the device index
        device_index = self.device_combo.currentData()

        # Set the device
        if device_index is not None:
            self.audio_capture.set_device(device_index)

    def toggle_recording(self):
        """Toggle the recording state (start/stop)."""
        if self.audio_capture.is_recording:
            # Stop recording
            self.audio_capture.stop_recording()
        else:
            # Start recording
            self.audio_capture.start_recording()

    @Slot()
    def on_recording_started(self):
        """Recording-started handler."""
        # Change the button text
        self.record_button.setText(self.tr("Остановить запись"))

        # Start the timer
        self.timer.start()

        # Disable the save button
        self.save_button.setEnabled(False)

        # Disable device selection
        self.device_combo.setEnabled(False)
        self.refresh_button.setEnabled(False)

        # Emit the signal
        self.recording_started.emit()

    @Slot()
    def on_recording_stopped(self):
        """Recording-finished handler."""
        # Change the button text
        self.record_button.setText(self.tr("Начать запись"))

        # Stop the timer
        self.timer.stop()

        # Enable the save button
        self.save_button.setEnabled(True)

        # Enable device selection
        self.device_combo.setEnabled(True)
        self.refresh_button.setEnabled(True)

        # Generate a file name for the recording
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_path = os.path.join(self.recordings_dir, f"recording_{timestamp}.wav")

        try:
            # Get the audio data as a tuple (raw_data, sample_rate, channels, sample_width)
            logger.info(f"Getting audio data to save to {file_path}")
            audio_data = self.audio_capture.get_recorded_data()

            # Unpack the tuple with audio data and parameters
            raw_data, sample_rate, channels, sample_width = audio_data

            # Check that there is data to write
            if raw_data and len(raw_data) > 0:
                # Save the WAV file with the correct parameters
                import wave

                with wave.open(file_path, "wb") as wav_file:
                    wav_file.setnchannels(channels)
                    wav_file.setsampwidth(sample_width)
                    wav_file.setframerate(sample_rate)
                    wav_file.writeframes(raw_data)

                logger.info(
                    f"WAV file saved: {sample_rate} Hz, {channels} channel(s)"
                )
            else:
                # Create an empty WAV file with the specified parameters
                import wave

                with wave.open(file_path, "wb") as wav_file:
                    wav_file.setnchannels(channels)
                    wav_file.setsampwidth(sample_width)
                    wav_file.setframerate(sample_rate)
                    wav_file.writeframes(b"")

                logger.warning(f"Created an empty WAV file - no audio data")

                # Save the path to the last recording
                self.last_recording_path = file_path

                # Emit the signal with the recording path
                self.recording_stopped.emit(file_path)
                logger.info(f"Emitted the recording_stopped signal with file {file_path}")
        except Exception as e:
            logger.error(f"Error while saving the recording: {e}")

    @Slot(float)
    def on_volume_changed(self, volume: float):
        """
        Volume change handler.

        Args:
            volume: Volume level (0.0 - 1.0)
        """
        # Update the volume indicator
        self.volume_bar.setValue(int(volume * 100))

    @Slot()
    def update_recording_time(self):
        """Update of the displayed recording time."""
        if not self.audio_capture.is_recording:
            return

        # Get the recording duration
        duration = self.audio_capture.get_recording_duration()

        # Format the time (MM:SS.d)
        minutes = int(duration) // 60
        seconds = int(duration) % 60
        deciseconds = int((duration - int(duration)) * 10)

        time_str = f"{minutes:02d}:{seconds:02d}.{deciseconds:1d}"

        # Update the time label
        self.time_label.setText(time_str)

    def save_recording(self):
        """Save the recording to a file chosen by the user."""
        if not self.last_recording_path or not os.path.exists(self.last_recording_path):
            notifications.warning(
                self, self.tr("Ошибка"), self.tr("Нет доступной записи для сохранения")
            )
            return

        # Open the file save dialog
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Сохранить запись"),
            "",
            self.tr("Аудиофайлы (*.wav)"),
        )

        if file_path:
            # Copy the file
            try:
                import shutil

                shutil.copy2(self.last_recording_path, file_path)
                logger.info(f"Recording saved to: {file_path}")
                notifications.information(
                    self,
                    self.tr("Успех"),
                    self.tr("Запись сохранена в:\n{}").format(file_path),
                )
            except Exception as e:
                logger.error(f"Error while saving the recording: {e}")
                notifications.warning(
                    self,
                    self.tr("Ошибка"),
                    self.tr("Не удалось сохранить запись: {}").format(e),
                )


class MicrophoneControlWindow(QMainWindow):
    """Main window for microphone control."""

    def __init__(self):
        """Initialization of the main window."""
        super().__init__()

        # Window setup
        self.setWindowTitle(self.tr("Управление микрофоном"))
        self.setMinimumSize(500, 300)

        # Create the microphone control widget
        self.mic_widget = MicrophoneControlWidget()

        # Set the central widget
        self.setCentralWidget(self.mic_widget)


# Application launch
def main():
    """Main function for launching the application."""
    # Logging setup through the global configuration
    if not logging.getLogger().hasHandlers():
        try:
            from logging_config import ensure_logging_configured

            ensure_logging_configured(log_level=logging.INFO)
        except ImportError:
            logging.basicConfig(level=logging.INFO)

    # Create the Qt application
    try:
        from gui.theme import configure_platform_darkmode

        configure_platform_darkmode()
    except Exception:
        pass
    app = QApplication(sys.argv)
    try:
        from gui.theme import apply_global_theme

        apply_global_theme(app)
    except Exception:
        pass

    # Create and show the window
    window = MicrophoneControlWindow()
    window.show()

    # Start the event loop
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
