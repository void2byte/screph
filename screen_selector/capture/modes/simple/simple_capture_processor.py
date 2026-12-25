"""Full-fledged module for simple burst capture of images with lossless compression."""

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtCore import QCoreApplication, QObject, QRect, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication

from ...domain.image_output import prepare_image_for_output, save_new_capture_image
from ...domain.image_series import create_image_series_directory, image_series_filename
from utils.app_paths import get_runtime_file, resolve_runtime_path

logger = logging.getLogger(__name__)


class CaptureSettings:
    """Settings for screen capture."""

    def __init__(self):
        self.fps = 30
        self.quality = 95
        self.format = "PNG"  # Save format (PNG for lossless compression)
        self.output_dir = str(get_runtime_file("screen_selector", "capture", "captures"))
        self.filename_template = "capture_{timestamp}_{index:06d}"
        self.max_frames = 1000  # Maximum number of frames in a series
        self.auto_cleanup = True  # Automatic cleanup of old files
        self.compression_level = 0  # PNG compression level (0-9)
        self.grayscale = False
        self.channel = "none"
        self.strip_alpha = True


class CaptureStats:
    """Capture statistics."""

    def __init__(self):
        self.total_frames = 0
        self.successful_captures = 0
        self.failed_captures = 0
        self.total_size_bytes = 0
        self.start_time = None
        self.end_time = None
        self.average_fps = 0.0
        self.average_frame_size = 0
        self.frame_width = None
        self.frame_height = None

    def get_duration(self) -> float:
        """Returns the capture duration in seconds."""
        if self.start_time and self.end_time:
            return (self.end_time - self.start_time).total_seconds()
        return 0.0

    def get_compression_ratio(self) -> float:
        """Returns the compression ratio."""
        if self.total_frames > 0 and self.average_frame_size > 0:
            width = self.frame_width or 1920
            height = self.frame_height or 1080
            uncompressed_size = self.total_frames * width * height * 3
            return (
                uncompressed_size / self.total_size_bytes
                if self.total_size_bytes > 0
                else 1.0
            )
        return 1.0


class SimpleCaptureProcessor(QObject):
    """Full-fledged processor for burst screen capture with lossless compression."""

    # Signals
    frame_captured = Signal(str, int)  # file_path, frame_index
    capture_started = Signal()
    capture_stopped = Signal()
    capture_paused = Signal()
    capture_resumed = Signal()
    error_occurred = Signal(str)
    stats_updated = Signal(object)  # CaptureStats

    def __init__(self, settings: Optional[CaptureSettings] = None):
        """Processor initialization.

        Args:
            settings: Capture settings
        """
        super().__init__()

        self.settings = settings or CaptureSettings()
        self.stats = CaptureStats()

        # Capture state
        self.is_capturing = False
        self.is_paused = False
        self.capture_region = None
        self.current_series_dir = None
        self.frame_index = 0

        # Capture timer
        self.capture_timer = QTimer(self)
        self.capture_timer.timeout.connect(self._capture_frame)

        # Get the screen
        self.screen = QApplication.primaryScreen()

        # Create the output directory
        self._ensure_output_directory()

        logger.info("SimpleCaptureProcessor initialized")

    def update_settings(self, settings: CaptureSettings):
        self.settings = settings
        self._ensure_output_directory()
        if self.is_capturing and not self.is_paused:
            interval_ms = int(1000 / self.settings.fps)
            self.capture_timer.setInterval(interval_ms)

    def _ensure_output_directory(self):
        """Creates the output directory if it does not exist."""
        try:
            output_dir = resolve_runtime_path(
                self.settings.output_dir, "screen_selector", "capture"
            )
            self.settings.output_dir = str(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.error(f"Error while creating the output directory: {e}")

    def set_capture_region(self, region: QRect):
        """Sets the capture area.

        Args:
            region: Capture area
        """
        self.capture_region = region
        logger.info(
            f"Capture area set: {region.width()}x{region.height()} at position ({region.x()}, {region.y()})"
        )

    def start_capture_series(self) -> bool:
        """Starts burst capture of frames.

        Returns:
            True if capture was started successfully
        """
        try:
            if self.is_capturing:
                logger.warning("Capture is already running")
                return False

            if not self.capture_region:
                logger.error("Capture area is not set")
                self.error_occurred.emit(QCoreApplication.translate(
                    "CaptureMessages",
                    "Область захвата не установлена",
                ))
                return False

            # Create a directory for the current series
            self.begin_output_series()

            # Reset the statistics
            self.stats = CaptureStats()
            self.stats.start_time = datetime.now()
            self.frame_index = 0

            # Start capture
            self.is_capturing = True
            self.is_paused = False

            # Set the timer interval
            interval_ms = int(1000 / self.settings.fps)
            self.capture_timer.start(interval_ms)

            self.capture_started.emit()
            logger.info(f"Burst capture started with FPS: {self.settings.fps}")

            return True

        except Exception as e:
            logger.error(f"Error while starting capture: {e}")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при начале захвата: {e}",
            ).format(e=e))
            return False

    def stop_capture_series(self) -> bool:
        """Stops burst capture.

        Returns:
            True if capture was stopped successfully
        """
        try:
            if not self.is_capturing:
                logger.warning("Capture is not running")
                return False

            # Stop the timer
            self.capture_timer.stop()

            # Update the state
            self.is_capturing = False
            self.is_paused = False

            # Finalize the statistics
            self.stats.end_time = datetime.now()
            if self.stats.get_duration() > 0:
                self.stats.average_fps = (
                    self.stats.successful_captures / self.stats.get_duration()
                )

            self.capture_stopped.emit()
            self.stats_updated.emit(self.stats)

            logger.info(
                f"Capture stopped. Frames captured: {self.stats.successful_captures}"
            )

            # Automatic cleanup if enabled
            if self.settings.auto_cleanup:
                self._cleanup_old_series()

            return True

        except Exception as e:
            logger.error(f"Error while stopping capture: {e}")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при остановке захвата: {e}",
            ).format(e=e))
            return False

    def pause_capture(self) -> bool:
        """Pauses capture.

        Returns:
            True if capture was paused successfully
        """
        if not self.is_capturing or self.is_paused:
            return False

        self.capture_timer.stop()
        self.is_paused = True
        self.capture_paused.emit()

        logger.info("Capture paused")
        return True

    def resume_capture(self) -> bool:
        """Resumes capture.

        Returns:
            True if capture was resumed successfully
        """
        if not self.is_capturing or not self.is_paused:
            return False

        interval_ms = int(1000 / self.settings.fps)
        self.capture_timer.start(interval_ms)
        self.is_paused = False
        self.capture_resumed.emit()

        logger.info("Capture resumed")
        return True

    def _capture_frame(self):
        """Captures a single frame."""
        try:
            # Check the frame limit
            if self.frame_index >= self.settings.max_frames:
                logger.info("Frame limit reached, stopping capture")
                self.stop_capture_series()
                return

            # Capture the screen
            pixmap = self.screen.grabWindow(
                0,
                self.capture_region.x(),
                self.capture_region.y(),
                self.capture_region.width(),
                self.capture_region.height(),
            )

            if pixmap.isNull():
                logger.error("Failed to capture a frame")
                self.stats.failed_captures += 1
                return

            # Save the frame
            captured_index = self.frame_index
            file_path = self.save_frame(pixmap)
            if file_path:
                self.stats.successful_captures += 1
                self.stats.total_frames += 1
                if self.stats.frame_width is None or self.stats.frame_height is None:
                    self.stats.frame_width = pixmap.width()
                    self.stats.frame_height = pixmap.height()

                # Update the file size
                try:
                    file_size = os.path.getsize(file_path)
                    self.stats.total_size_bytes += file_size
                    self.stats.average_frame_size = (
                        self.stats.total_size_bytes // self.stats.total_frames
                    )
                except OSError:
                    pass

                self.frame_captured.emit(str(file_path), captured_index)

                # Update the statistics periodically
                if self.frame_index % 30 == 0:  # Every 30 frames
                    self.stats_updated.emit(self.stats)
            else:
                self.stats.failed_captures += 1

        except Exception as e:
            logger.error(f"Error while capturing a frame: {e}")
            self.stats.failed_captures += 1

    def _save_frame(self, pixmap: QPixmap) -> Optional[str]:
        """Saves a frame to a file.

        Args:
            pixmap: Frame to save

        Returns:
            Path to the saved file, or None on error
        """
        try:
            if self.current_series_dir is None:
                self.begin_output_series()

            # Generate the file name
            filename = image_series_filename(
                self.settings.filename_template,
                index=self.frame_index, image_format=self.settings.format,
            )
            file_path = self.current_series_dir / filename

            # Convert to QImage to configure compression
            image = self._prepare_image_for_output(pixmap.toImage())

            # Save with compression settings
            save_new_capture_image(
                image, file_path, image_format=self.settings.format,
                quality=self.settings.quality,
                compression_level=self.settings.compression_level,
            )
            return str(file_path)

        except Exception as e:
            logger.error(f"Error while saving a frame: {e}")
            return None

    def _prepare_image_for_output(self, image: QImage) -> QImage:
        return prepare_image_for_output(
            image,
            grayscale=self.settings.grayscale,
            channel=self.settings.channel,
            strip_alpha=self.settings.strip_alpha,
        )

    def save_frame(self, pixmap: QPixmap) -> Optional[str]:
        path = self._save_frame(pixmap)
        if path is not None:
            self.frame_index += 1
        return path

    def begin_output_series(self) -> Path:
        directory = create_image_series_directory(self.settings.output_dir)
        self.current_series_dir = directory
        self.frame_index = 0
        return directory

    def _cleanup_old_series(self):
        """Cleans up old capture series."""
        try:
            output_path = Path(self.settings.output_dir)
            if not output_path.exists():
                return

            # Get all series directories
            series_dirs = [
                d
                for d in output_path.iterdir()
                if d.is_dir() and d.name.startswith("series_")
            ]

            # Sort by creation time
            series_dirs.sort(key=lambda x: x.stat().st_ctime)

            # Keep only the last 10 series
            max_series = 10
            if len(series_dirs) > max_series:
                for old_dir in series_dirs[:-max_series]:
                    try:
                        import shutil

                        shutil.rmtree(old_dir)
                        logger.info(f"Old series deleted: {old_dir.name}")
                    except Exception as e:
                        logger.error(
                            f"Error while deleting old series {old_dir.name}: {e}"
                        )

        except Exception as e:
            logger.error(f"Error while cleaning up old series: {e}")

    def get_current_stats(self) -> CaptureStats:
        """Returns the current capture statistics.

        Returns:
            Statistics object
        """
        return self.stats

    def get_series_info(self) -> Dict[str, Any]:
        """Returns information about the current series.

        Returns:
            Dictionary with series information
        """
        return {
            "series_dir": (
                str(self.current_series_dir) if self.current_series_dir else None
            ),
            "frame_count": self.frame_index,
            "is_capturing": self.is_capturing,
            "is_paused": self.is_paused,
            "settings": {
                "fps": self.settings.fps,
                "format": self.settings.format,
                "quality": self.settings.quality,
                "max_frames": self.settings.max_frames,
            },
        }

    def capture_frame(self, region: Optional[QRect] = None) -> Optional[QPixmap]:
        """Captures a single frame (public method for compatibility).

        Args:
            region: Capture area (if not specified, the current one is used)

        Returns:
            Captured frame, or None on error
        """
        return self.capture_single_frame(region)

    def capture_single_frame(self, region: Optional[QRect] = None) -> Optional[QPixmap]:
        """Captures a single frame without saving it.

        Args:
            region: Capture area (if not specified, the current one is used)

        Returns:
            Captured frame, or None on error
        """
        try:
            capture_region = region or self.capture_region
            if not capture_region:
                logger.error("Capture area is not set")
                return None

            # Capture the screen
            pixmap = self.screen.grabWindow(
                0,
                capture_region.x(),
                capture_region.y(),
                capture_region.width(),
                capture_region.height(),
            )

            if pixmap.isNull():
                logger.error("Failed to capture a frame")
                return None

            return pixmap

        except Exception as e:
            logger.error(f"Error while capturing a single frame: {e}")
            return None
