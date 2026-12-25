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
    QSizePolicy,
    QSlider,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui_common.assets import load_icon
from screen_selector.shared.translation import TranslationManager

from . import capture_ui_tokens as tokens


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
        controls_variant: str = "full",
    ):
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.layout_mode = layout_mode
        self.controls_variant = controls_variant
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
        self._root_layout: Optional[QVBoxLayout | QHBoxLayout] = None
        self._compact_mode = False
        self._accessory_buttons: list[QToolButton] = []
        self.record_icon = None
        self.record_pause_icon = None
        self.play_icon = None
        self.pause_icon = None
        self._recording_state = "stopped"
        self._playback_state = "stopped"
        self._has_frames = False
        self._source_type = "screen"
        self._current_frame = 0
        self._total_frames = 0
        self._frame_context_text = ""
        self._setup_ui()
        self.retranslate_ui()
        self._apply_enabled_state()

    def _setup_ui(self) -> None:
        self.timeline_group = QGroupBox(self)
        self.timeline_group.setMaximumHeight(tokens.TIMELINE_GROUP_MAX_HEIGHT)
        self._timeline_layout = QVBoxLayout(self.timeline_group)
        self._timeline_layout.setContentsMargins(*tokens.MARGINS)
        self._timeline_layout.setSpacing(tokens.SPACING_COMPACT)

        self.timeline_slider = QSlider(Qt.Orientation.Horizontal, self.timeline_group)
        self.timeline_slider.setMinimum(0)
        self.timeline_slider.setMaximum(0)
        self.timeline_slider.setStyleSheet(tokens.TIMELINE_SLIDER_QSS)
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
        self.controls_group.setMaximumHeight(tokens.GROUP_MAX_HEIGHT)
        self._controls_layout = QHBoxLayout(self.controls_group)
        self._controls_layout.setContentsMargins(*tokens.MARGINS)
        self._controls_layout.setSpacing(tokens.SPACING_COMPACT)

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

        _btn_sz = tokens.BUTTON_SIZE
        for button in (
            self.record_pause_btn,
            self.stop_btn,
            self.first_frame_btn,
            self.prev_frame_btn,
            self.play_btn,
            self.next_frame_btn,
            self.last_frame_btn,
        ):
            button.setFixedSize(_btn_sz, _btn_sz)
            button.setMinimumWidth(tokens.BUTTON_MIN_WIDTH)

        # Apply hover/pressed visual feedback on navigation buttons
        for nav_btn in (
            self.first_frame_btn,
            self.prev_frame_btn,
            self.next_frame_btn,
            self.last_frame_btn,
        ):
            nav_btn.setStyleSheet(tokens.NAV_BUTTON_QSS)

        if self.layout_mode == "inline":
            self._root_layout = QHBoxLayout(self)
            self._root_layout.addWidget(self.controls_group, 0)
            self._root_layout.addWidget(self.timeline_group, 1)
            self._root_layout.setAlignment(
                self.controls_group,
                Qt.AlignmentFlag.AlignTop,
            )
            self.controls_group.setSizePolicy(
                QSizePolicy.Policy.Maximum,
                QSizePolicy.Policy.Fixed,
            )
            self.timeline_group.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )
        else:
            self._root_layout = QVBoxLayout(self)
            self._root_layout.addWidget(self.timeline_group)
            self._root_layout.addWidget(self.controls_group)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(tokens.SPACING)
        for attribute, object_name in (
            ("record_pause_btn", "captureRecordPauseButton"),
            ("stop_btn", "captureStopButton"),
            ("first_frame_btn", "captureFirstFrameButton"),
            ("prev_frame_btn", "capturePreviousFrameButton"),
            ("play_btn", "capturePlayPauseButton"),
            ("next_frame_btn", "captureNextFrameButton"),
            ("last_frame_btn", "captureLastFrameButton"),
            ("timeline_slider", "captureTimelineSlider"),
            ("playback_speed_spin", "capturePlaybackSpeedSpin"),
        ):
            getattr(self, attribute).setObjectName(object_name)
        self._apply_controls_variant()

    def _apply_controls_variant(self) -> None:
        step_only = self.controls_variant == "step_only"
        for widget in (
            self.record_pause_btn,
            self.stop_btn,
            self.first_frame_btn,
            self.play_btn,
            self.last_frame_btn,
            self.playback_speed_spin,
            self.loop_checkbox,
        ):
            if widget is not None:
                widget.setVisible(not step_only)
        if self.controls_group is not None and step_only:
            self.controls_group.setSizePolicy(
                QSizePolicy.Policy.Maximum,
                QSizePolicy.Policy.Fixed,
            )
        elif self.controls_group is not None:
            self.controls_group.setSizePolicy(
                QSizePolicy.Policy.Preferred,
                QSizePolicy.Policy.Fixed,
            )

    def set_controls_variant(self, variant: str) -> None:
        normalized = str(variant or "full")
        if normalized not in {"full", "step_only"}:
            raise ValueError(f"Unsupported timeline controls variant: {variant!r}.")
        if normalized == self.controls_variant:
            return
        self.controls_variant = normalized
        self._apply_controls_variant()

    def timeline_widget(self) -> QGroupBox:
        return self.timeline_group

    def controls_widget(self) -> QGroupBox:
        return self.controls_group

    def set_timeline_accessory_actions(self, actions) -> None:
        """Use the same host-owned accessory contract as the advanced timeline."""
        actions = [action for action in actions or () if action is not None]
        while len(self._accessory_buttons) < len(actions):
            button = QToolButton(self.controls_group)
            button.setObjectName("timelineAccessoryButton")
            button.setAutoRaise(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            self._controls_layout.addWidget(button)
            self._accessory_buttons.append(button)
        for index, button in enumerate(self._accessory_buttons):
            action = actions[index] if index < len(actions) else None
            if action is not None:
                button.setDefaultAction(action)
                button.setAccessibleName(action.text())
            button.setVisible(action is not None)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        c = self._compact_mode
        if self.timeline_group is not None:
            self.timeline_group.setMaximumHeight(tokens.timeline_group_max_height(c))
        if self.controls_group is not None:
            self.controls_group.setMaximumHeight(tokens.group_max_height(c))
        if self._timeline_layout is not None:
            self._timeline_layout.setContentsMargins(*tokens.margins(c))
            self._timeline_layout.setSpacing(tokens.spacing(c))
        if self._controls_layout is not None:
            self._controls_layout.setContentsMargins(*tokens.margins(c))
            self._controls_layout.setSpacing(tokens.spacing(c))
        if self._root_layout is not None:
            self._root_layout.setSpacing(tokens.spacing(c))
        _btn_sz = tokens.button_size(c)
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
                button.setFixedSize(_btn_sz, _btn_sz)
        if self.playback_speed_spin is not None:
            self.playback_speed_spin.setFixedWidth(tokens.speed_spin_width(c))
            self.playback_speed_spin.setMaximumHeight(tokens.control_height(c))
        if self.loop_checkbox is not None:
            self.loop_checkbox.setMaximumHeight(tokens.control_height(c))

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
        if self.timeline_slider:
            self.timeline_slider.setToolTip(
                self.tr("Перетащите ползунок, чтобы перейти к кадру записи.")
            )
        for control in (
            self.record_pause_btn,
            self.stop_btn,
            self.first_frame_btn,
            self.prev_frame_btn,
            self.play_btn,
            self.next_frame_btn,
            self.last_frame_btn,
            self.timeline_slider,
            self.playback_speed_spin,
        ):
            if control is not None:
                control.setAccessibleName(control.toolTip())
        self._update_frame_labels()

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

    def set_timeline_frame_context(self, text: str) -> None:
        self._frame_context_text = str(text or "").strip()
        self._update_frame_labels()

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        self._has_frames = total_frames > 0
        self._current_frame = max(0, int(current_frame))
        self._total_frames = max(0, int(total_frames))
        if self.timeline_slider:
            self.timeline_slider.blockSignals(True)
            self.timeline_slider.setMaximum(max(0, self._total_frames - 1))
            self.timeline_slider.setValue(self._current_frame)
            self.timeline_slider.blockSignals(False)
        self._update_frame_labels()
        self._apply_enabled_state()

    def update_timeline_position(self, frame_index: int) -> None:
        self._current_frame = max(0, int(frame_index))
        if self.timeline_slider:
            self.timeline_slider.blockSignals(True)
            self.timeline_slider.setValue(self._current_frame)
            self.timeline_slider.blockSignals(False)
        self._update_frame_labels()

    def _update_frame_labels(self) -> None:
        if self.current_frame_label:
            display_frame = self._current_frame + 1 if self._total_frames else 0
            frame_text = self.tr("Кадр: {}").format(display_frame)
            if self._frame_context_text:
                frame_text = f"{frame_text} · {self._frame_context_text}"
            self.current_frame_label.setText(frame_text)
            self.current_frame_label.setToolTip(
                self._frame_context_text if self._frame_context_text else frame_text
            )
        if self.total_frames_label:
            self.total_frames_label.setText(
                self.tr("Всего: {}").format(self._total_frames)
            )

    def _apply_enabled_state(self) -> None:
        supports_recording = self._source_type in {"screen", "camera", "stream"}
        is_starting = self._recording_state == "starting"
        is_recording = self._recording_state in {"starting", "recording"}
        is_paused = self._recording_state == "paused"
        is_playing = self._playback_state == "playing"
        has_frames = self._has_frames

        if self.record_pause_btn:
            self.record_pause_btn.setEnabled(supports_recording and not is_starting)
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
