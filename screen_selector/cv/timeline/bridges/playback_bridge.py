from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from ..state import TimelineBackendSnapshot, frame_to_timestamp_ms
from .source_timing import media_timeline_frame_rate, source_timing_snapshot


class PlaybackBridge(QObject):
    snapshot_ready = Signal(object)
    playback_state_changed = Signal(str)
    current_frame_changed = Signal(int)
    error_occurred = Signal(str)

    def __init__(self, playback_backend: object | None, parent: QObject | None = None):
        super().__init__(parent)
        self._backend = playback_backend
        self._connections: list[tuple[object, object]] = []

    def _connect(self, signal_name: str, slot: object) -> None:
        signal = getattr(self._backend, signal_name, None)
        if signal is None or not hasattr(signal, "connect"):
            return
        signal.connect(slot)
        self._connections.append((signal, slot))

    def _call_backend(self, method_name: str, *args: Any) -> None:
        method = getattr(self._backend, method_name, None)
        if callable(method):
            method(*args)

    def _read_info(self) -> dict[str, Any]:
        info_getter = getattr(self._backend, "get_frame_info", None)
        if callable(info_getter):
            info = info_getter()
            if isinstance(info, dict):
                return info
        return {
            "current_frame": getattr(self._backend, "current_frame_index", 0),
            "playback_state": getattr(self._backend, "playback_state", "stopped"),
            "playback_speed": getattr(self._backend, "playback_speed", 1.0),
            "loop_playback": getattr(self._backend, "loop_playback", False),
            "frame_rate": self._read_frame_rate(),
            "total_frames": 0,
        }

    def _read_frame_rate(self) -> float:
        media_rate = media_timeline_frame_rate(self._backend)
        if media_rate is not None:
            return media_rate
        getter = getattr(self._backend, "get_fps", None)
        if callable(getter):
            try:
                return max(0.0, float(getter()))
            except (TypeError, ValueError):
                return 0.0
        capture_settings = getattr(self._backend, "capture_settings", None)
        fps = getattr(capture_settings, "fps", 0)
        try:
            return max(0.0, float(fps))
        except (TypeError, ValueError):
            return 0.0

    @Slot()
    def bind(self) -> None:
        self._connect("frame_changed", self._on_frame_changed)
        self._connect("playback_started", self._on_playback_started)
        self._connect("playback_stopped", self._on_playback_stopped)
        self._connect("error_occurred", self._on_error)
        self.sync_now()

    @Slot()
    def unbind(self) -> None:
        for signal, slot in reversed(self._connections):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()

    @Slot()
    def sync_now(self) -> None:
        info = self._read_info()
        media_rate = media_timeline_frame_rate(self._backend)
        frame_rate = (
            media_rate if media_rate is not None
            else float(info.get("frame_rate") or self._read_frame_rate() or 0.0)
        )
        snapshot = TimelineBackendSnapshot(
            frame_count=int(info.get("total_frames") or 0),
            frame_rate=frame_rate,
            current_frame=int(info.get("current_frame") or 0),
            current_timestamp_ms=frame_to_timestamp_ms(
                int(info.get("current_frame") or 0),
                frame_rate,
            ),
            playback_state=str(info.get("playback_state") or "stopped"),
            playback_speed=float(info.get("playback_speed") or 1.0),
            loop_enabled=bool(info.get("loop_playback")),
            **source_timing_snapshot(self._backend),
        )
        self.snapshot_ready.emit(snapshot)

    @Slot()
    def request_play(self) -> None:
        self._call_backend("start_playback")

    @Slot()
    def request_pause(self) -> None:
        pause_method = getattr(self._backend, "pause_playback", None)
        if callable(pause_method):
            pause_method()
            return
        self._call_backend("stop_playback")

    @Slot()
    def request_stop(self) -> None:
        self._call_backend("stop_playback")

    @Slot()
    def request_first_frame(self) -> None:
        self._call_backend("first_frame")

    @Slot()
    def request_previous_frame(self) -> None:
        self._call_backend("prev_frame")

    @Slot()
    def request_next_frame(self) -> None:
        self._call_backend("next_frame")

    @Slot()
    def request_last_frame(self) -> None:
        self._call_backend("last_frame")

    @Slot(int)
    def request_go_to_frame(self, frame_index: int) -> None:
        self._call_backend("go_to_frame", int(frame_index))

    @Slot(float)
    def request_set_playback_speed(self, speed: float) -> None:
        self._call_backend("set_playback_speed", float(speed))

    @Slot(bool)
    def request_set_loop_enabled(self, enabled: bool) -> None:
        self._call_backend("set_loop_playback", bool(enabled))

    @Slot(object, str)
    def request_set_playback_ranges(self, ranges: object, mode: str) -> None:
        self._call_backend("set_playback_ranges", ranges, mode)

    @Slot(object)
    def request_set_playback_frame_filter(self, ranges: object) -> None:
        self._call_backend("set_playback_frame_filter", ranges)

    @Slot(int)
    def _on_frame_changed(self, frame_index: int) -> None:
        normalized_frame = int(frame_index)
        self.current_frame_changed.emit(normalized_frame)
        self.snapshot_ready.emit(
            TimelineBackendSnapshot(
                current_frame=normalized_frame,
                current_timestamp_ms=frame_to_timestamp_ms(
                    normalized_frame,
                    self._read_frame_rate(),
                ),
                frame_rate=self._read_frame_rate(),
                **source_timing_snapshot(self._backend),
            )
        )

    @Slot()
    def _on_playback_started(self) -> None:
        self.playback_state_changed.emit("playing")
        self.snapshot_ready.emit(TimelineBackendSnapshot(playback_state="playing"))

    @Slot()
    def _on_playback_stopped(self) -> None:
        self.playback_state_changed.emit("stopped")
        self.snapshot_ready.emit(TimelineBackendSnapshot(playback_state="stopped"))

    @Slot(str)
    def _on_error(self, message: str) -> None:
        normalized = str(message or "")
        self.error_occurred.emit(normalized)
        self.snapshot_ready.emit(TimelineBackendSnapshot(status_message=normalized))
