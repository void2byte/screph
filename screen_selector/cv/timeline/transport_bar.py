from __future__ import annotations

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QPushButton,
    QWidget,
)


class TransportBar(QWidget):
    record_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    first_frame_requested = Signal()
    previous_frame_requested = Signal()
    next_frame_requested = Signal()
    last_frame_requested = Signal()
    play_requested = Signal()
    pause_requested = Signal()
    stop_requested = Signal()
    playback_speed_changed = Signal(float)
    loop_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._recording_state = "stopped"
        self._playback_state = "stopped"
        self._source_type = "screen"
        self._layout: QHBoxLayout | None = None
        self._compact_mode = False
        self._build_ui()

    def _build_ui(self) -> None:
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)

        self.record_button = QPushButton("Record", self)
        self.record_stop_button = QPushButton("Stop Rec", self)
        self.first_button = QPushButton("|<", self)
        self.previous_button = QPushButton("<", self)
        self.play_button = QPushButton("Play", self)
        self.next_button = QPushButton(">", self)
        self.last_button = QPushButton(">|", self)
        self.stop_button = QPushButton("Stop", self)
        self.speed_spin = QDoubleSpinBox(self)
        self.loop_checkbox = QCheckBox("Loop", self)

        self.speed_spin.setRange(0.25, 5.0)
        self.speed_spin.setSingleStep(0.25)
        self.speed_spin.setValue(1.0)
        self.speed_spin.setSuffix("x")

        self.record_button.clicked.connect(self._on_record_button_clicked)
        self.record_stop_button.clicked.connect(self.stop_clicked.emit)
        self.first_button.clicked.connect(self.first_frame_requested.emit)
        self.previous_button.clicked.connect(self.previous_frame_requested.emit)
        self.play_button.clicked.connect(self._on_play_button_clicked)
        self.next_button.clicked.connect(self.next_frame_requested.emit)
        self.last_button.clicked.connect(self.last_frame_requested.emit)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.speed_spin.valueChanged.connect(self.playback_speed_changed.emit)
        self.loop_checkbox.toggled.connect(self.loop_toggled.emit)

        for widget in (
            self.record_button,
            self.record_stop_button,
            self.first_button,
            self.previous_button,
            self.play_button,
            self.next_button,
            self.last_button,
            self.stop_button,
            self.speed_spin,
            self.loop_checkbox,
        ):
            self._layout.addWidget(widget)
        self._layout.addStretch(1)
        self._apply_enabled_state()

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        if self._layout is not None:
            self._layout.setSpacing(4 if self._compact_mode else 6)
        max_height = 24 if self._compact_mode else 16777215
        for widget in (
            self.record_button,
            self.record_stop_button,
            self.first_button,
            self.previous_button,
            self.play_button,
            self.next_button,
            self.last_button,
            self.stop_button,
            self.speed_spin,
            self.loop_checkbox,
        ):
            widget.setMaximumHeight(max_height)

    def _on_record_button_clicked(self) -> None:
        if self._recording_state == "recording":
            self.pause_clicked.emit()
            return
        self.record_clicked.emit()

    def _on_play_button_clicked(self) -> None:
        if self._playback_state == "playing":
            self.pause_requested.emit()
            return
        self.play_requested.emit()

    def _apply_enabled_state(self) -> None:
        supports_recording = self._source_type in {"screen", "camera", "stream"}
        is_recording = self._recording_state == "recording"
        is_paused = self._recording_state == "paused"
        playback_enabled = not is_recording

        self.record_button.setEnabled(supports_recording)
        self.record_stop_button.setEnabled(is_recording or is_paused)
        self.first_button.setEnabled(playback_enabled)
        self.previous_button.setEnabled(playback_enabled)
        self.play_button.setEnabled(playback_enabled)
        self.next_button.setEnabled(playback_enabled)
        self.last_button.setEnabled(playback_enabled)
        self.stop_button.setEnabled(playback_enabled)
        self.speed_spin.setEnabled(playback_enabled)
        self.loop_checkbox.setEnabled(playback_enabled)

    @Slot(str)
    def set_recording_state(self, state: str) -> None:
        self._recording_state = str(state or "stopped")
        if self._recording_state == "recording":
            self.record_button.setText("Pause Rec")
        elif self._recording_state == "paused":
            self.record_button.setText("Resume Rec")
        else:
            self.record_button.setText("Record")
        self._apply_enabled_state()

    @Slot(str)
    def set_source_type(self, source_type: str) -> None:
        self._source_type = str(source_type or "screen")
        self._apply_enabled_state()

    @Slot(str)
    def set_playback_state(self, state: str) -> None:
        self._playback_state = str(state or "stopped")
        self.play_button.setText(
            "Pause" if self._playback_state == "playing" else "Play"
        )

    @Slot(float)
    def set_playback_speed(self, speed: float) -> None:
        self.speed_spin.blockSignals(True)
        self.speed_spin.setValue(max(0.25, min(5.0, float(speed))))
        self.speed_spin.blockSignals(False)

    @Slot(bool)
    def set_loop_enabled(self, enabled: bool) -> None:
        self.loop_checkbox.blockSignals(True)
        self.loop_checkbox.setChecked(bool(enabled))
        self.loop_checkbox.blockSignals(False)

    @Slot(bool)
    def set_controls_enabled(self, enabled: bool) -> None:
        if not enabled:
            self.first_button.setEnabled(False)
            self.previous_button.setEnabled(False)
            self.play_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.last_button.setEnabled(False)
            self.stop_button.setEnabled(False)
            self.speed_spin.setEnabled(False)
            self.loop_checkbox.setEnabled(False)
            return
        self._apply_enabled_state()
