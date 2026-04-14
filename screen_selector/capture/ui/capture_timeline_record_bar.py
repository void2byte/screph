"""Transport and timeline blocks for recording, playback, and frame navigation."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from gui.assets import load_icon
from screen_selector.shared.translation import TranslationManager


class CaptureTimelineRecordBar(QWidget):
    record_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    play_clicked = Signal()
    prev_frame_clicked = Signal()
    next_frame_clicked = Signal()
    first_frame_clicked = Signal()
    last_frame_clicked = Signal()
    timeline_changed = Signal(int)
    playback_speed_changed = Signal(float)
    loop_toggled = Signal(bool)

    def __init__(
        self,
        translation_manager: Optional[TranslationManager] = None,
        parent: Optional[QWidget] = None,
        layout_mode: str = "stacked",
    ):
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.layout_mode = layout_mode
        self.controls_group: Optional[QGroupBox] = None
        self.timeline_group: Optional[QGroupBox] = None
        self.timeline_slider: Optional[QSlider] = None
        self.current_frame_label: Optional[QLabel] = None
        self.total_frames_label: Optional[QLabel] = None
        self.record_pause_btn: Optional[QPushButton] = None
        self.stop_btn: Optional[QPushButton] = None
        self.first_frame_btn: Optional[QPushButton] = None
        self.prev_frame_btn: Optional[QPushButton] = None
        self.play_btn: Optional[QPushButton] = None
        self.next_frame_btn: Optional[QPushButton] = None
        self.last_frame_btn: Optional[QPushButton] = None
        self.playback_speed_spin: Optional[QDoubleSpinBox] = None
        self.loop_checkbox: Optional[QCheckBox] = None
        self._timeline_layout: Optional[QVBoxLayout] = None
        self._controls_layout: Optional[QHBoxLayout] = None
        self._root_layout: Optional[QVBoxLayout] = None
        self._compact_mode = False
        self.record_icon = None
        self.record_pause_icon = None
        self.play_icon = None
        self.pause_icon = None
        self._recording_state = "stopped"
        self._playback_state = "stopped"
        self._has_frames = False
        self._source_type = "screen"
        self._setup_ui()
        self.retranslate_ui()
        self._apply_enabled_state()

    def tr(self, text: str) -> str:
        if self.translation_manager:
            return self.translation_manager.translate(text)
        return text

    def _setup_ui(self) -> None:
        self.timeline_group = QGroupBox(self)
        self.timeline_group.setMaximumHeight(84)
        self._timeline_layout = QVBoxLayout(self.timeline_group)
        self._timeline_layout.setContentsMargins(8, 6, 8, 6)
        self._timeline_layout.setSpacing(4)

        self.timeline_slider = QSlider(Qt.Orientation.Horizontal, self.timeline_group)
        self.timeline_slider.setMinimum(0)
        self.timeline_slider.setMaximum(0)
        self.timeline_slider.valueChanged.connect(self.timeline_changed.emit)
        self._timeline_layout.addWidget(self.timeline_slider)

        frame_info_layout = QHBoxLayout()
        frame_info_layout.setContentsMargins(0, 0, 0, 0)
        self.current_frame_label = QLabel(self.timeline_group)
        self.total_frames_label = QLabel(self.timeline_group)
        frame_info_layout.addWidget(self.current_frame_label)
        frame_info_layout.addStretch(1)
        frame_info_layout.addWidget(self.total_frames_label)
        self._timeline_layout.addLayout(frame_info_layout)

        self.controls_group = QGroupBox(self)
        self.controls_group.setMaximumHeight(76)
        self._controls_layout = QHBoxLayout(self.controls_group)
        self._controls_layout.setContentsMargins(8, 8, 8, 8)
        self._controls_layout.setSpacing(4)

        self.record_pause_btn = QPushButton(self.controls_group)
        self.record_pause_btn.clicked.connect(self._on_record_pause_clicked)
        self.record_icon = load_icon("record.svg", QStyle.StandardPixmap.SP_MediaPlay)
        self.record_pause_icon = load_icon(
            "pause.svg", QStyle.StandardPixmap.SP_MediaPause
        )
        self.record_pause_btn.setIcon(self.record_icon)
        self._controls_layout.addWidget(self.record_pause_btn)

        self.stop_btn = QPushButton(self.controls_group)
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        self.stop_btn.setIcon(load_icon("stop.svg", QStyle.StandardPixmap.SP_MediaStop))
        self._controls_layout.addWidget(self.stop_btn)

        self.first_frame_btn = QPushButton(self.controls_group)
        self.first_frame_btn.clicked.connect(self.first_frame_clicked.emit)
        self.first_frame_btn.setIcon(
            load_icon(None, QStyle.StandardPixmap.SP_MediaSeekBackward)
        )
        self._controls_layout.addWidget(self.first_frame_btn)

        self.prev_frame_btn = QPushButton(self.controls_group)
        self.prev_frame_btn.clicked.connect(self.prev_frame_clicked.emit)
        self.prev_frame_btn.setIcon(
            load_icon("prev_frame.svg", QStyle.StandardPixmap.SP_MediaSkipBackward)
        )
        self._controls_layout.addWidget(self.prev_frame_btn)

        self.play_btn = QPushButton(self.controls_group)
        self.play_btn.clicked.connect(self.play_clicked.emit)
        self.play_icon = load_icon("play.svg", QStyle.StandardPixmap.SP_MediaPlay)
        self.pause_icon = load_icon("pause.svg", QStyle.StandardPixmap.SP_MediaPause)
        self.play_btn.setIcon(self.play_icon)
        self._controls_layout.addWidget(self.play_btn)

        self.next_frame_btn = QPushButton(self.controls_group)
        self.next_frame_btn.clicked.connect(self.next_frame_clicked.emit)
        self.next_frame_btn.setIcon(
            load_icon("next_frame.svg", QStyle.StandardPixmap.SP_MediaSkipForward)
        )
        self._controls_layout.addWidget(self.next_frame_btn)

        self.last_frame_btn = QPushButton(self.controls_group)
        self.last_frame_btn.clicked.connect(self.last_frame_clicked.emit)
        self.last_frame_btn.setIcon(
            load_icon(None, QStyle.StandardPixmap.SP_MediaSeekForward)
        )
        self._controls_layout.addWidget(self.last_frame_btn)

        self._controls_layout.addStretch(1)

        self.playback_speed_spin = QDoubleSpinBox(self.controls_group)
        self.playback_speed_spin.setRange(0.25, 5.0)
        self.playback_speed_spin.setSingleStep(0.25)
        self.playback_speed_spin.setValue(1.0)
        self.playback_speed_spin.setFixedWidth(82)
        self.playback_speed_spin.valueChanged.connect(self.playback_speed_changed.emit)
        self._controls_layout.addWidget(self.playback_speed_spin)

        self.loop_checkbox = QCheckBox(self.controls_group)
        self.loop_checkbox.toggled.connect(self.loop_toggled.emit)
        self._controls_layout.addWidget(self.loop_checkbox)

        for button in (
            self.record_pause_btn,
            self.stop_btn,
            self.first_frame_btn,
            self.prev_frame_btn,
            self.play_btn,
            self.next_frame_btn,
            self.last_frame_btn,
        ):
            button.setFixedSize(30, 30)

        if self.layout_mode == "stacked":
            self._root_layout = QVBoxLayout(self)
            self._root_layout.setContentsMargins(0, 0, 0, 0)
            self._root_layout.setSpacing(6)
            self._root_layout.addWidget(self.timeline_group)
            self._root_layout.addWidget(self.controls_group)

    def timeline_widget(self) -> QGroupBox:
        return self.timeline_group

    def controls_widget(self) -> QGroupBox:
        return self.controls_group

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        if self.timeline_group is not None:
            self.timeline_group.setMaximumHeight(72 if self._compact_mode else 84)
        if self.controls_group is not None:
            self.controls_group.setMaximumHeight(64 if self._compact_mode else 76)
        if self._timeline_layout is not None:
            self._timeline_layout.setContentsMargins(
                6 if self._compact_mode else 8,
                4 if self._compact_mode else 6,
                6 if self._compact_mode else 8,
                4 if self._compact_mode else 6,
            )
            self._timeline_layout.setSpacing(2 if self._compact_mode else 4)
        if self._controls_layout is not None:
            self._controls_layout.setContentsMargins(
                6 if self._compact_mode else 8,
                4 if self._compact_mode else 8,
                6 if self._compact_mode else 8,
                4 if self._compact_mode else 8,
            )
            self._controls_layout.setSpacing(3 if self._compact_mode else 4)
        if self._root_layout is not None:
            self._root_layout.setSpacing(4 if self._compact_mode else 6)
        button_size = 26 if self._compact_mode else 30
        for button in (
            self.record_pause_btn,
            self.stop_btn,
            self.first_frame_btn,
            self.prev_frame_btn,
            self.play_btn,
            self.next_frame_btn,
            self.last_frame_btn,
        ):
            if button is not None:
                button.setFixedSize(button_size, button_size)
        if self.playback_speed_spin is not None:
            self.playback_speed_spin.setFixedWidth(74 if self._compact_mode else 82)
            self.playback_speed_spin.setMaximumHeight(24 if self._compact_mode else 16777215)
        if self.loop_checkbox is not None:
            self.loop_checkbox.setMaximumHeight(24 if self._compact_mode else 16777215)

    def retranslate_ui(self) -> None:
        if self.timeline_group:
            self.timeline_group.setTitle(self.tr("Навигация"))
        if self.controls_group:
            self.controls_group.setTitle(self.tr("Управление"))
        if self.record_pause_btn:
            self.record_pause_btn.setToolTip(
                self.tr("Начать запись или поставить на паузу")
            )
        if self.stop_btn:
            self.stop_btn.setToolTip(self.tr("Остановить запись"))
        if self.first_frame_btn:
            self.first_frame_btn.setToolTip(self.tr("Первый кадр"))
        if self.prev_frame_btn:
            self.prev_frame_btn.setToolTip(self.tr("Предыдущий кадр"))
        if self.play_btn:
            self.play_btn.setToolTip(self.tr("Воспроизвести или остановить"))
        if self.next_frame_btn:
            self.next_frame_btn.setToolTip(self.tr("Следующий кадр"))
        if self.last_frame_btn:
            self.last_frame_btn.setToolTip(self.tr("Последний кадр"))
        if self.playback_speed_spin:
            self.playback_speed_spin.setSuffix(self.tr("x"))
            self.playback_speed_spin.setToolTip(
                self.tr("Скорость воспроизведения")
            )
        if self.loop_checkbox:
            self.loop_checkbox.setText(self.tr("Loop"))
            self.loop_checkbox.setToolTip(self.tr("Зациклить воспроизведение"))
        if self.current_frame_label and not self.current_frame_label.text():
            self.current_frame_label.setText(self.tr("Кадр: 0"))
        if self.total_frames_label and not self.total_frames_label.text():
            self.total_frames_label.setText(self.tr("Всего: 0"))

    def _on_record_pause_clicked(self) -> None:
        if self._recording_state == "recording":
            self.pause_clicked.emit()
        else:
            self.record_clicked.emit()

    def set_source_type(self, source_type: str) -> None:
        self._source_type = source_type or "screen"
        self._apply_enabled_state()

    def set_recording_state(self, state: str) -> None:
        self._recording_state = state
        if self.record_pause_btn:
            if state == "recording":
                self.record_pause_btn.setIcon(self.record_pause_icon)
                self.record_pause_btn.setStyleSheet(
                    "QPushButton { background-color: #dc2626; color: white; font-weight: bold; }"
                )
            elif state == "paused":
                self.record_pause_btn.setIcon(self.record_icon)
                self.record_pause_btn.setStyleSheet(
                    "QPushButton { background-color: #f59e0b; color: black; font-weight: bold; }"
                )
            else:
                self.record_pause_btn.setIcon(self.record_icon)
                self.record_pause_btn.setStyleSheet(
                    "QPushButton { background-color: #16a34a; color: white; font-weight: bold; }"
                )
        self._apply_enabled_state()

    def set_playback_state(self, state: str) -> None:
        self._playback_state = state
        if self.play_btn:
            self.play_btn.setIcon(
                self.pause_icon if state == "playing" else self.play_icon
            )
        self._apply_enabled_state()

    def set_playback_speed(self, speed: float) -> None:
        if self.playback_speed_spin is None:
            return
        self.playback_speed_spin.blockSignals(True)
        self.playback_speed_spin.setValue(max(0.25, min(5.0, float(speed))))
        self.playback_speed_spin.blockSignals(False)

    def set_loop_enabled(self, enabled: bool) -> None:
        if self.loop_checkbox is None:
            return
        self.loop_checkbox.blockSignals(True)
        self.loop_checkbox.setChecked(bool(enabled))
        self.loop_checkbox.blockSignals(False)

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        self._has_frames = total_frames > 0
        if self.timeline_slider:
            self.timeline_slider.blockSignals(True)
            self.timeline_slider.setMaximum(max(0, total_frames - 1))
            self.timeline_slider.setValue(max(0, current_frame))
            self.timeline_slider.blockSignals(False)
        if self.current_frame_label:
            self.current_frame_label.setText(
                self.tr("Кадр: {}").format(current_frame + 1 if total_frames else 0)
            )
        if self.total_frames_label:
            self.total_frames_label.setText(self.tr("Всего: {}").format(total_frames))
        self._apply_enabled_state()

    def update_timeline_position(self, frame_index: int) -> None:
        if self.timeline_slider:
            self.timeline_slider.blockSignals(True)
            self.timeline_slider.setValue(max(0, frame_index))
            self.timeline_slider.blockSignals(False)
        if self.current_frame_label:
            self.current_frame_label.setText(
                self.tr("Кадр: {}").format(frame_index + 1)
            )

    def _apply_enabled_state(self) -> None:
        supports_recording = self._source_type in {"screen", "camera", "stream"}
        is_recording = self._recording_state == "recording"
        is_paused = self._recording_state == "paused"
        is_playing = self._playback_state == "playing"
        has_frames = self._has_frames

        if self.record_pause_btn:
            self.record_pause_btn.setEnabled(supports_recording)
        if self.stop_btn:
            self.stop_btn.setEnabled(is_recording or is_paused)

        playback_enabled = has_frames and not is_recording
        for button in (
            self.first_frame_btn,
            self.prev_frame_btn,
            self.play_btn,
            self.next_frame_btn,
            self.last_frame_btn,
        ):
            if button:
                button.setEnabled(playback_enabled)

        if self.first_frame_btn:
            self.first_frame_btn.setEnabled(playback_enabled and not is_playing)
        if self.prev_frame_btn:
            self.prev_frame_btn.setEnabled(playback_enabled and not is_playing)
        if self.next_frame_btn:
            self.next_frame_btn.setEnabled(playback_enabled and not is_playing)
        if self.last_frame_btn:
            self.last_frame_btn.setEnabled(playback_enabled and not is_playing)
        if self.timeline_slider:
            self.timeline_slider.setEnabled(has_frames and not is_recording)
        if self.playback_speed_spin:
            self.playback_speed_spin.setEnabled(playback_enabled)
        if self.loop_checkbox:
            self.loop_checkbox.setEnabled(playback_enabled)
