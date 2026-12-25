from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot

from ..state import TimelineBackendSnapshot, frame_to_timestamp_ms
from .source_timing import media_timeline_frame_rate, source_timing_snapshot


class CaptureBridge(QObject):
    snapshot_ready = Signal(object)
    frame_count_changed = Signal(int)
    current_frame_changed = Signal(int)
    source_type_changed = Signal(str)

    def __init__(
        self,
        frame_source: object | None,
        source_type: str = "screen",
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._frame_source = frame_source
        self._source_type = source_type or "screen"
        self._connections: list[tuple[object, object]] = []

    def _connect(self, signal_name: str, slot: object) -> None:
        signal = getattr(self._frame_source, signal_name, None)
        if signal is None or not hasattr(signal, "connect"):
            return
        signal.connect(slot)
        self._connections.append((signal, slot))

    def _frame_count(self) -> int:
        getter = getattr(self._frame_source, "get_frame_count", None)
        if callable(getter):
            return max(0, int(getter()))
        return 0

    def _current_frame(self) -> int:
        getter = getattr(self._frame_source, "get_current_frame_number", None)
        if callable(getter):
            return max(0, int(getter()))
        return max(
            0,
            int(getattr(self._frame_source, "current_frame_index", 0) or 0),
        )

    def _has_external_source(self) -> bool:
        frame_manager = getattr(self._frame_source, "frame_manager", None)
        checker = getattr(frame_manager, "has_external_source", None)
        if callable(checker):
            return bool(checker())
        return False

    def _frame_rate(self) -> float:
        media_rate = media_timeline_frame_rate(self._frame_source)
        if media_rate is not None:
            return media_rate
        getter = getattr(self._frame_source, "get_fps", None)
        if callable(getter):
            try:
                return max(0.0, float(getter()))
            except (TypeError, ValueError):
                return 0.0
        capture_settings = getattr(self._frame_source, "capture_settings", None)
        fps = getattr(capture_settings, "fps", 0)
        try:
            return max(0.0, float(fps))
        except (TypeError, ValueError):
            return 0.0

    def _detect_source_type(self) -> str:
        source_settings = getattr(self._frame_source, "source_settings", None)
        if source_settings is not None:
            source_type = getattr(source_settings, "source_type", None)
            if source_type:
                return str(source_type)
        return self._source_type

    @Slot()
    def bind(self) -> None:
        self._connect("frame_count_changed", self._on_frame_count_changed)
        self._connect("current_frame_changed", self._on_current_frame_changed)
        self._connect("source_settings_changed", self._on_source_settings_changed)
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
        self.snapshot_ready.emit(
            TimelineBackendSnapshot(
                source_type=self._detect_source_type(),
                frame_count=self._frame_count(),
                frame_rate=self._frame_rate(),
                current_frame=self._current_frame(),
                current_timestamp_ms=frame_to_timestamp_ms(
                    self._current_frame(),
                    self._frame_rate(),
                ),
                has_external_source=self._has_external_source(),
                **source_timing_snapshot(self._frame_source),
            )
        )

    @Slot(int)
    def _on_frame_count_changed(self, frame_count: int) -> None:
        normalized = max(0, int(frame_count))
        self.frame_count_changed.emit(normalized)
        self.snapshot_ready.emit(
            TimelineBackendSnapshot(
                frame_count=normalized,
                frame_rate=self._frame_rate(),
                **source_timing_snapshot(self._frame_source),
            )
        )

    @Slot(int)
    def _on_current_frame_changed(self, frame_index: int) -> None:
        normalized = max(0, int(frame_index))
        self.current_frame_changed.emit(normalized)
        self.snapshot_ready.emit(
            TimelineBackendSnapshot(
                current_frame=normalized,
                current_timestamp_ms=frame_to_timestamp_ms(
                    normalized,
                    self._frame_rate(),
                ),
                frame_rate=self._frame_rate(),
                **source_timing_snapshot(self._frame_source),
            )
        )

    @Slot(object)
    def _on_source_settings_changed(self, source_settings: object) -> None:
        source_type = getattr(source_settings, "source_type", self._source_type)
        normalized = str(source_type or self._source_type)
        self._source_type = normalized
        self.source_type_changed.emit(normalized)
        self.snapshot_ready.emit(TimelineBackendSnapshot(source_type=normalized))
