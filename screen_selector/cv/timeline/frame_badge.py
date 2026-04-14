from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget


class FrameBadge(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._frame_count = 0
        self._current_frame = 0
        self._current_timestamp_ms = 0
        self._playback_state = "stopped"

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.frame_label = QLabel(self)
        self.timestamp_label = QLabel(self)
        self.state_label = QLabel(self)

        layout.addWidget(self.frame_label)
        layout.addWidget(self.timestamp_label)
        layout.addWidget(self.state_label)
        layout.addStretch(1)
        self._refresh_labels()

    def _refresh_labels(self) -> None:
        current_display = self._current_frame + 1 if self._frame_count > 0 else 0
        self.frame_label.setText(f"Frame: {current_display}/{self._frame_count}")
        self.timestamp_label.setText(f"Time: {self._current_timestamp_ms} ms")
        self.state_label.setText(f"State: {self._playback_state}")

    @Slot(int)
    def set_frame_count(self, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        self._refresh_labels()

    @Slot(int)
    def set_current_frame(self, frame_index: int) -> None:
        self._current_frame = max(0, int(frame_index))
        self._refresh_labels()

    @Slot(int)
    def set_current_timestamp(self, timestamp_ms: int) -> None:
        self._current_timestamp_ms = max(0, int(timestamp_ms))
        self._refresh_labels()

    @Slot(str)
    def set_playback_state(self, state: str) -> None:
        self._playback_state = str(state or "stopped")
        self._refresh_labels()
