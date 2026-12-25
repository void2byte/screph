"""Model for managing recording and performance statistics."""

import logging
import psutil
from time import monotonic
from typing import Optional, Any
from PySide6.QtCore import QObject, Signal, QTimer

logger = logging.getLogger(__name__)



# The counter shows the memory of the whole process. Screph with its panels
# loaded takes 600-800 MB before the first frame, so the former fixed 500 MB
# threshold painted the counter as a warning in every session.
_MEMORY_WARNING_FLOOR_MB = 1536.0
_MEMORY_WARNING_RAM_SHARE = 0.25


def default_memory_warning_threshold_mb() -> float:
    """A quarter of the physical memory, but not less than 1.5 GB."""
    try:
        total_mb = psutil.virtual_memory().total / 1024 / 1024
    except Exception:
        return 2048.0
    return max(_MEMORY_WARNING_FLOOR_MB, total_mb * _MEMORY_WARNING_RAM_SHARE)

class StatisticsManager(QObject):
    """Manages recording statistics and performance monitoring."""

    # Signals
    stats_updated = Signal(dict)  # recording statistics
    memory_updated = Signal(float, bool)  # memory_mb, is_warning
    fps_calculated = Signal(float)  # actual_fps

    def __init__(self, parent=None):
        super().__init__(parent)

        # Recording statistics
        self._recording_start_time: Optional[float] = None
        self._total_frames = 0
        self._target_fps = 4
        self._actual_fps = 0.0

        # Pause state
        self._is_paused = False
        self._pause_start_time: Optional[float] = None
        self._total_pause_duration = 0.0  # in seconds

        # Memory monitoring
        self._memory_usage_mb = 0.0
        self._memory_warning_threshold = default_memory_warning_threshold_mb()

        # Timer for updating statistics
        self._monitoring_enabled = False
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(1000)
        self._stats_timer.timeout.connect(self._update_stats)

        # Timer for memory monitoring
        self._memory_timer = QTimer(self)
        self._memory_timer.setInterval(2000)
        self._memory_timer.timeout.connect(self._update_memory_usage)

    def start_monitoring(self, stats_interval: int = 1000, memory_interval: int = 2000):
        """Starts statistics monitoring.

        Args:
            stats_interval: Statistics update interval in ms
            memory_interval: Memory update interval in ms
        """
        self._stats_timer.setInterval(stats_interval)
        self._memory_timer.setInterval(memory_interval)
        self._monitoring_enabled = True
        self._resume_monitoring()
        logger.info("Statistics monitoring started")

    def _resume_monitoring(self):
        if self._monitoring_enabled and not self._is_paused:
            self._stats_timer.start()
            self._memory_timer.start()

    def stop_monitoring(self):
        """Stops statistics monitoring."""
        self._monitoring_enabled = False
        self._stats_timer.stop()
        self._memory_timer.stop()
        logger.info("Statistics monitoring stopped")

    def start_recording_session(self, target_fps: Optional[int] = None):
        """Starts a new recording session.

        Args:
            target_fps: Target FPS
        """
        self._recording_start_time = monotonic()
        self._total_frames = 0
        if target_fps is not None:
            self._target_fps = int(target_fps)
        self._actual_fps = 0.0
        self._is_paused = False
        self._pause_start_time = None
        self._total_pause_duration = 0.0
        self._resume_monitoring()

        logger.info(f"Recording session started with FPS: {self._target_fps}")

    def end_recording_session(self):
        """Ends the recording session."""
        self._recording_start_time = None
        self._is_paused = False
        self._pause_start_time = None
        self._total_pause_duration = 0.0
        self._resume_monitoring()
        logger.info("Recording session ended")

    def add_frame(self, frame=None):
        """Registers the addition of a new frame.

        Args:
            frame: Frame (optional, for compatibility)
        """
        self._total_frames += 1
        self._calculate_actual_fps()

    def set_total_frames(self, count: int):
        """Sets the total number of frames.

        Args:
            count: Number of frames
        """
        self._total_frames = count
        self._calculate_actual_fps()

    def set_target_fps(self, fps: int):
        """Sets the target FPS.

        Args:
            fps: Target FPS
        """
        self._target_fps = fps

    def _calculate_actual_fps(self):
        """Computes the actual FPS, taking pause time into account."""
        active_recording_time = self.get_active_recording_duration()
        if active_recording_time > 0:
            self._actual_fps = self._total_frames / active_recording_time
        else:
            self._actual_fps = 0.0

        self.fps_calculated.emit(self._actual_fps)

    def _update_stats(self):
        """Updates the recording statistics."""
        self._calculate_actual_fps()
        stats = {
            "total_frames": self._total_frames,
            "target_fps": self._target_fps,
            "actual_fps": self._actual_fps,
            "duration": self.get_recording_duration(),
            "is_recording": self._recording_start_time is not None,
        }

        self.stats_updated.emit(stats)

    def _update_memory_usage(self):
        """Updates the memory usage information."""
        try:
            process = psutil.Process()
            memory_info = process.memory_info()
            self._memory_usage_mb = memory_info.rss / 1024 / 1024

            is_warning = self._memory_usage_mb > self._memory_warning_threshold
            self.memory_updated.emit(self._memory_usage_mb, is_warning)

        except Exception as e:
            logger.error(f"Error getting memory information: {e}")
            self.memory_updated.emit(0.0, False)

    def get_recording_duration(self) -> float:
        """Returns the total recording duration in seconds.

        Returns:
            Recording duration, or 0 if recording has not started
        """
        if self._recording_start_time is None:
            return 0.0

        return monotonic() - self._recording_start_time

    def get_active_recording_duration(self) -> float:
        """Returns the active recording duration (excluding pauses) in seconds."""
        if self._recording_start_time is None:
            return 0.0

        end_time = self._pause_start_time if self._is_paused else monotonic()
        return max(
            0.0, end_time - self._recording_start_time - self._total_pause_duration
        )

    def get_total_pause_duration(self) -> float:
        """Returns the total pause time in seconds."""
        total_pause = self._total_pause_duration

        if self._is_paused and self._pause_start_time is not None:
            current_pause = monotonic() - self._pause_start_time
            total_pause += current_pause

        return total_pause

    def is_paused(self) -> bool:
        """Returns True if recording is paused."""
        return self._is_paused

    def get_stats_dict(self) -> dict:
        """Returns the current statistics as a dictionary.

        Returns:
            dict: Dictionary with the current statistics
        """
        return {
            "total_frames": self._total_frames,
            "target_fps": self._target_fps,
            "actual_fps": round(self._actual_fps, 2),
            "recording_duration": round(self.get_recording_duration(), 2),
            "active_recording_duration": round(self.get_active_recording_duration(), 2),
            "total_pause_duration": round(self.get_total_pause_duration(), 2),
            "memory_usage_mb": round(self._memory_usage_mb, 2),
            "is_recording": self._recording_start_time is not None,
            "is_paused": self._is_paused,
        }

    def get_current_stats(self) -> dict:
        """Returns the current statistics (alias for get_stats_dict).

        Returns:
            Dictionary with statistics
        """
        return self.get_stats_dict()

    def update_stats(self, stats: Any):
        if stats is None:
            return
        if isinstance(stats, dict):
            frames_captured = stats.get("frames_captured", stats.get("frame_count"))
            capture_fps = stats.get("capture_fps", stats.get("fps"))
            session_duration = stats.get("session_duration", stats.get("duration"))
            memory_mb = stats.get("memory_usage_mb", stats.get("memory_mb"))
        else:
            frames_captured = getattr(stats, "frames_captured", None)
            capture_fps = getattr(stats, "capture_fps", None)
            session_duration = getattr(stats, "session_duration", None)
            memory_mb = getattr(stats, "memory_usage_mb", None)

        if isinstance(frames_captured, (int, float)):
            self._total_frames = int(frames_captured)
        if isinstance(capture_fps, (int, float)):
            self._actual_fps = float(capture_fps)
        if isinstance(memory_mb, (int, float)):
            self._memory_usage_mb = float(memory_mb)

        payload = {}
        if isinstance(frames_captured, (int, float)):
            payload["frame_count"] = int(frames_captured)
        if isinstance(capture_fps, (int, float)):
            payload["fps"] = float(capture_fps)
        if isinstance(session_duration, (int, float)):
            payload["recording_time"] = float(session_duration)
        if isinstance(memory_mb, (int, float)):
            payload["memory_mb"] = float(memory_mb)

        if payload:
            self.stats_updated.emit(payload)

    def get_memory_usage(self) -> tuple[float, bool]:
        """Returns memory usage.

        Returns:
            Tuple (memory_mb, is_warning)
        """
        is_warning = self._memory_usage_mb > self._memory_warning_threshold
        return self._memory_usage_mb, is_warning

    def set_memory_warning_threshold(self, threshold_mb: float):
        """Sets the memory warning threshold.

        Args:
            threshold_mb: Threshold in megabytes
        """
        self._memory_warning_threshold = threshold_mb
        logger.info(f"Memory warning threshold set: {threshold_mb} MB")

    def pause_recording(self):
        """Pause recording and stop the statistics timers."""
        if not self._is_paused and self._recording_start_time is not None:
            self._is_paused = True
            self._pause_start_time = monotonic()

            # Stop the timers
            self._stats_timer.stop()
            self._memory_timer.stop()

            logger.debug("Recording paused, timers stopped")

    def resume_recording(self):
        """Resume recording and restart the statistics timers."""
        if self._is_paused and self._pause_start_time is not None:
            # Compute the pause time
            pause_duration = monotonic() - self._pause_start_time
            self._total_pause_duration += pause_duration

            self._is_paused = False
            self._pause_start_time = None

            # Restart the timers
            self._resume_monitoring()

            logger.debug(f"Recording resumed, the pause lasted {pause_duration:.2f} s")

    def stop_recording(self):
        """Stops recording and resets the statistics."""
        self._recording_start_time = None
        self._total_frames = 0
        self._actual_fps = 0.0

        # Reset the pause state
        self._is_paused = False
        self._pause_start_time = None
        self._total_pause_duration = 0.0

        # Stop the timers
        self._stats_timer.stop()
        self._memory_timer.stop()

        logger.debug("Recording stopped, statistics and pause state reset")
