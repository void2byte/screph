"""Playback controller for recorded frames."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from math import isfinite
import time
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)
_FRAME_SWITCH_SLOW_MS = 120.0


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


class PlaybackController(QObject):
    """Controls playback of frames from the frame manager."""

    playback_started = Signal()
    playback_stopped = Signal()
    frame_changed = Signal(int)
    playback_finished = Signal()
    error_occurred = Signal(str)

    def __init__(
        self,
        frame_manager: "FrameManager",
        capture_settings: "CaptureSettings",
        parent=None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.capture_settings = capture_settings

        self._playback_state = "stopped"
        self._playback_completed = False
        self._current_frame_index = 0
        self._playback_timer: Optional[QTimer] = None
        self._loop_playback = False
        self._playback_speed = 1.0
        self._playback_scope = "whole"
        self._playback_ranges: tuple[tuple[int, int], ...] = ()
        self._playback_frame_filter: tuple[tuple[int, int], ...] | None = None

        self._setup_playback_timer()
        self._connect_signals()
        logger.info("PlaybackController initialized")

    def _setup_playback_timer(self):
        """Creates the playback timer and synchronizes it with the FPS."""
        self._playback_timer = QTimer(self)
        self._playback_timer.timeout.connect(self._next_playback_frame)
        self.capture_settings.fps_changed.connect(self._update_playback_interval)
        self._update_playback_interval(self.capture_settings.fps)

    def _connect_signals(self):
        """Connects the frame manager signals."""
        self.frame_manager.frames_cleared.connect(self._on_frames_cleared)
        self.frame_manager.frame_count_changed.connect(self._on_frame_count_changed)
        self.frame_manager.current_frame_changed.connect(self._on_current_frame_changed)

    def _update_playback_interval(self, fps: int):
        """Use the current video's nominal rate, or the configured viewing rate."""
        frame_rate = float(fps)
        for clip in self.frame_manager.get_timeline_media_clips():
            if int(clip["start_frame"]) <= self._current_frame_index <= int(clip["end_frame"]):
                if clip["source_kind"] == "video_file":
                    media_rate = float(clip["fps"])
                    if isfinite(media_rate) and media_rate > 0:
                        frame_rate = media_rate
                break
        duration_getter = getattr(self.frame_manager, "get_frame_duration_ns", None)
        duration_ns = duration_getter(self._current_frame_index) if callable(duration_getter) else None
        duration_ms = (
            float(duration_ns) / 1_000_000.0
            if duration_ns is not None and isfinite(float(duration_ns)) and float(duration_ns) > 0
            else 1000.0 / frame_rate
        )
        interval_ms = int(round(duration_ms / self._playback_speed))
        interval_ms = max(1, interval_ms)
        if self._playback_timer and self._playback_timer.interval() != interval_ms:
            self._playback_timer.setInterval(interval_ms)
        logger.debug(
            "Playback interval updated: %sms (FPS=%s, speed=%sx)",
            interval_ms,
            frame_rate,
            self._playback_speed,
        )

    def _on_frames_cleared(self):
        """Resets playback after the frames are cleared."""
        self.stop_playback()
        self._playback_completed = False
        self._playback_ranges = ()
        if self._playback_frame_filter is not None:
            self._playback_frame_filter = ()
        self._current_frame_index = 0
        self._update_playback_interval(self.capture_settings.fps)
        self.frame_changed.emit(0)
        logger.debug("Frames cleared, playback stopped")

    def _on_frame_count_changed(self, count: int):
        """Normalizes the current index after the number of frames changes."""
        self.stop_playback()
        self._playback_ranges = self._normalize_playback_ranges(self._playback_ranges)
        if self._playback_frame_filter is not None:
            self._playback_frame_filter = self._normalize_playback_ranges(
                self._playback_frame_filter, limit=None,
            )
        self._playback_completed = False
        if self._current_frame_index >= count:
            self._current_frame_index = max(0, count - 1)
            self.frame_changed.emit(self._current_frame_index)

        if count == 0 and self._playback_state == "playing":
            self.stop_playback()
        self._update_playback_interval(self.capture_settings.fps)

    def _on_current_frame_changed(self, frame_index: int):
        """Keeps playback navigation in sync with direct FrameManager changes."""
        self._playback_completed = False
        frame_count = self.frame_manager.get_frame_count()
        if frame_count <= 0:
            self._current_frame_index = 0
            return
        self._current_frame_index = max(0, min(int(frame_index), frame_count - 1))
        if self.is_playing and not self._frame_in_playback_scope(self._current_frame_index):
            self.stop_playback()
        self._update_playback_interval(self.capture_settings.fps)

    def _normalize_playback_ranges(self, ranges, *, limit=4096) -> tuple[tuple[int, int], ...]:
        frame_count = self.frame_manager.get_frame_count()
        normalized = []
        for index, pair in enumerate(ranges):
            if limit is not None and index >= limit:
                raise ValueError("Too many playback ranges")
            start, end = pair
            if any(isinstance(value, bool) or not isinstance(value, int) for value in (start, end)):
                raise ValueError("Playback endpoints must be integer frame indices")
            start, end = min(start, end), max(start, end)
            if frame_count <= 0 or end < 0 or start >= frame_count:
                continue
            normalized.append((max(0, start), min(frame_count - 1, end)))
        merged = []
        for start, end in sorted(normalized):
            if merged and start <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return tuple(merged)

    def set_playback_ranges(self, ranges, mode: str = "whole") -> None:
        """Set zero-based inclusive ranges; a changed scope pauses playback."""
        if mode not in {"whole", "active", "selected"}:
            raise ValueError("Unknown playback scope")
        normalized = self._normalize_playback_ranges(ranges)
        if mode == "whole":
            normalized = ()
        if (mode, normalized) == (self._playback_scope, self._playback_ranges):
            return
        self.stop_playback()
        self._playback_completed = False
        self._playback_scope = mode
        self._playback_ranges = normalized

    @property
    def playback_scope(self) -> str:
        return self._playback_scope

    @property
    def playback_ranges(self) -> tuple[tuple[int, int], ...]:
        return self._playback_ranges

    def set_playback_frame_filter(self, ranges: Sequence | None) -> None:
        """Intersect playback with a transient presentation snapshot.

        None removes the filter; an empty sequence explicitly permits no
        frames. The finite snapshot can contain more than 4096 sparse runs,
        unlike interactive interval selection. No durable selection is changed.
        """
        if ranges is not None and (not isinstance(ranges, Sequence)
                                   or isinstance(ranges, (str, bytes))):
            raise ValueError("Playback frame filter requires a finite range sequence")
        normalized = (None if ranges is None else
                      self._normalize_playback_ranges(ranges, limit=None))
        if normalized == self._playback_frame_filter:
            return
        self.stop_playback()
        self._playback_completed = False
        self._playback_frame_filter = normalized

    @property
    def playback_frame_filter(self) -> tuple[tuple[int, int], ...] | None:
        return self._playback_frame_filter

    def _effective_playback_ranges(self) -> tuple[tuple[int, int], ...]:
        count = self.frame_manager.get_frame_count()
        if count <= 0:
            return ()
        ranges = ((0, count - 1),) if self._playback_scope == "whole" else self._playback_ranges
        if self._playback_frame_filter is None:
            return ranges
        result = []
        left = right = 0
        allowed = self._playback_frame_filter
        while left < len(ranges) and right < len(allowed):
            first, last = max(ranges[left][0], allowed[right][0]), min(ranges[left][1], allowed[right][1])
            if first <= last:
                result.append((first, last))
            if ranges[left][1] < allowed[right][1]:
                left += 1
            else:
                right += 1
        return tuple(result)

    def _frame_in_playback_scope(self, frame: int) -> bool:
        return any(start <= frame <= end for start, end in self._effective_playback_ranges())

    def start_playback(self):
        """Starts playback."""
        if self._playback_state == "playing":
            logger.warning("Playback is already running")
            return

        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                self.error_occurred.emit(QCoreApplication.translate(
                    "CaptureMessages",
                    "Нет кадров для воспроизведения",
                ))
                return

            ranges = self._effective_playback_ranges()
            if not ranges:
                self.error_occurred.emit(self.tr("Нет выбранных интервалов для воспроизведения"))
                return
            if self._playback_completed or not self._frame_in_playback_scope(self._current_frame_index):
                self._playback_completed = False
                self._current_frame_index = ranges[0][0]
                self.frame_changed.emit(self._current_frame_index)

            self._playback_state = "playing"
            self._update_playback_interval(self.capture_settings.fps)
            self._playback_timer.start()
            self.playback_started.emit()
            logger.info(
                "Playback started from frame %s", self._current_frame_index
            )
        except Exception as exc:
            logger.error("Error while starting playback: %s", exc)
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Ошибка при запуске воспроизведения: {exc}",
                ).format(exc=exc)
            )

    def stop_playback(self):
        """Stops playback."""
        if self._playback_state == "stopped":
            return

        try:
            if self._playback_timer:
                self._playback_timer.stop()
            self._playback_state = "stopped"
            self.playback_stopped.emit()
            logger.info("Playback stopped")
        except Exception as exc:
            logger.error("Error while stopping playback: %s", exc)

    def toggle_playback(self):
        """Toggles the playback state."""
        if self._playback_state == "playing":
            self.stop_playback()
        else:
            self.start_playback()

    def _next_playback_frame(self):
        """Goes to the next frame while playback is active."""
        if self._playback_state != "playing":
            return

        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                self.stop_playback()
                return

            ranges = self._effective_playback_ranges()
            if not ranges:
                self.stop_playback()
                return
            next_frame_index = None
            for start, end in ranges:
                if self._current_frame_index < start:
                    next_frame_index = start
                    break
                if start <= self._current_frame_index < end:
                    next_frame_index = self._current_frame_index + 1
                    break
            if next_frame_index is None:
                if self._loop_playback:
                    next_frame_index = ranges[0][0]
                else:
                    self.stop_playback()
                    self._playback_completed = True
                    self.playback_finished.emit()
                    return

            self._current_frame_index = next_frame_index
            self._update_playback_interval(self.capture_settings.fps)
            self.frame_changed.emit(self._current_frame_index)
        except Exception as exc:
            logger.error("Error while going to the next frame: %s", exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при воспроизведении: {exc}",
            ).format(exc=exc))

    def go_to_frame(self, frame_index: int):
        """Goes to the specified frame."""
        self._playback_completed = False
        switch_started = time.perf_counter()
        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                logger.debug(
                    "frame_switch.playback.no_frames requested=%s elapsed_ms=%.1f",
                    frame_index,
                    _elapsed_ms(switch_started),
                )
                return

            requested_frame = int(frame_index)
            frame_index = max(0, min(requested_frame, frame_count - 1))
            if self.is_playing and not self._frame_in_playback_scope(frame_index):
                self.stop_playback()
            previous_frame = self._current_frame_index
            logger.debug(
                "frame_switch.playback.request requested=%s normalized=%s previous=%s "
                "total=%s playing=%s",
                requested_frame,
                frame_index,
                previous_frame,
                frame_count,
                self.is_playing,
            )
            if frame_index == self._current_frame_index:
                logger.debug(
                    "frame_switch.playback.noop frame=%s elapsed_ms=%.1f",
                    frame_index,
                    _elapsed_ms(switch_started),
                )
                return

            self._current_frame_index = frame_index
            self._update_playback_interval(self.capture_settings.fps)
            emit_started = time.perf_counter()
            self.frame_changed.emit(self._current_frame_index)
            emit_ms = _elapsed_ms(emit_started)
            total_ms = _elapsed_ms(switch_started)
            log_method = (
                logger.warning if total_ms >= _FRAME_SWITCH_SLOW_MS else logger.debug
            )
            log_method(
                "frame_switch.playback.done frame=%s previous=%s "
                "signal_handlers_ms=%.1f total_ms=%.1f",
                frame_index,
                previous_frame,
                emit_ms,
                total_ms,
            )
        except Exception as exc:
            logger.error("Error while going to frame %s: %s", frame_index, exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при переходе к кадру: {exc}",
            ).format(exc=exc))

    def next_frame(self):
        """Goes to the next frame in manual mode."""
        if self._playback_state == "playing":
            logger.warning("Cannot step through frames during playback")
            return
        frame_count = self.frame_manager.get_frame_count()
        if self._current_frame_index < frame_count - 1:
            self.go_to_frame(self._current_frame_index + 1)

    def prev_frame(self):
        """Goes to the previous frame in manual mode."""
        if self._playback_state == "playing":
            logger.warning("Cannot step through frames during playback")
            return
        if self._current_frame_index > 0:
            self.go_to_frame(self._current_frame_index - 1)

    def first_frame(self):
        """Goes to the first frame."""
        self.go_to_frame(0)

    def last_frame(self):
        """Goes to the last frame."""
        frame_count = self.frame_manager.get_frame_count()
        if frame_count > 0:
            self.go_to_frame(frame_count - 1)

    def set_playback_speed(self, speed: float):
        """Sets the playback speed."""
        speed = max(0.1, min(5.0, float(speed)))
        if speed != self._playback_speed:
            self._playback_speed = speed
            self._update_playback_interval(self.capture_settings.fps)
            logger.info("Playback speed set: %sx", speed)

    def set_loop_playback(self, loop: bool):
        """Enables or disables loop playback."""
        self._loop_playback = bool(loop)
        logger.info(
            "Loop playback: %s",
            "включено" if self._loop_playback else "выключено",
        )

    @property
    def playback_state(self) -> str:
        """Returns the current playback state."""
        return self._playback_state

    @property
    def is_playing(self) -> bool:
        """Shows whether playback is running."""
        return self._playback_state == "playing"

    @property
    def current_frame_index(self) -> int:
        """Returns the index of the current frame."""
        return self._current_frame_index

    @property
    def playback_speed(self) -> float:
        """Returns the current playback speed."""
        return self._playback_speed

    @property
    def loop_playback(self) -> bool:
        """Returns the loop playback state."""
        return self._loop_playback

    def get_current_frame(self):
        """Returns the current frame or `None`."""
        return self.frame_manager.get_frame(self._current_frame_index)

    def get_frame_info(self) -> dict:
        """Returns summary information about the playback state."""
        frame_count = self.frame_manager.get_frame_count()
        return {
            "current_frame": self._current_frame_index,
            "total_frames": frame_count,
            "current_frame_1based": self._current_frame_index + 1,
            "playback_state": self._playback_state,
            "playback_speed": self._playback_speed,
            "loop_playback": self._loop_playback,
            "has_frames": frame_count > 0,
        }

    def cleanup(self):
        """Releases the controller's resources."""
        try:
            if self._playback_state == "playing":
                self.stop_playback()
            if self._playback_timer:
                self._playback_timer.stop()
                self._playback_timer = None
            logger.info("PlaybackController cleaned up")
        except Exception as exc:
            logger.error("Error while cleaning up PlaybackController: %s", exc)
