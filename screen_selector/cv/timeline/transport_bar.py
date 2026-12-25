from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QLocale, QPoint, QRect, Signal, Slot
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QSizePolicy, QWidget


from ..widgets.flow_layout import FlowLayout
from ui_common.compact_icons import set_compact_icon
from .header_controls import control_group, menu_button, set_icon_with_text, tool_button

# Steps offered in the playback menu; any other speed set elsewhere is shown too.
PLAYBACK_SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0, 5.0)


class _RowCenteredFlowLayout(FlowLayout):
    """Flow rows whose items share one vertical centre line.

    The base flow places every item at the top of its row, so a lone label
    (the status text) sits higher than the buttons next to it. Rows still wrap
    only between whole groups. The gap between groups is wider than the gap
    between rows: groups must read apart, wrapped rows must stay one strip.
    """

    ROW_SPACING = 3

    def _arrange(self, rect, *, apply):
        margins = self.contentsMargins()
        area = rect.marginsRemoved(margins)
        rows, row, x = [], [], area.x()
        for index in range(self.count()):
            item = self.itemAt(index)
            if item is None or item.isEmpty():
                continue
            size = item.sizeHint().expandedTo(item.minimumSize())
            if row and x + size.width() > area.right() + 1:
                rows.append(row)
                row, x = [], area.x()
            row.append((item, size))
            x += size.width() + self.spacing()
        if row:
            rows.append(row)
        y = area.y()
        for index, items in enumerate(rows):
            height = max(size.height() for _item, size in items)
            if apply:
                x = area.x()
                for item, size in items:
                    top = y + (height - size.height()) // 2
                    item.setGeometry(QRect(QPoint(x, top), size))
                    x += size.width() + self.spacing()
            y += height + (self.ROW_SPACING if index < len(rows) - 1 else 0)
        return y - rect.y() + margins.bottom()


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

    GROUP_SPACING = 12
    COMPACT_GROUP_SPACING = 9

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        controls_variant: str = "full",
    ):
        super().__init__(parent)
        self._recording_state = "stopped"
        self._playback_state = "stopped"
        self._source_type = "screen"
        self._controls_variant = str(controls_variant or "full")
        self._layout: FlowLayout | None = None
        self._compact_mode = False
        self._controls_enabled = False
        self._frame_count = 0
        self._current_frame = 0
        self._playback_speed = 1.0
        self._build_ui()

    def _build_ui(self) -> None:
        self._layout = _RowCenteredFlowLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(self.GROUP_SPACING)

        self.record_button = tool_button(self, "timelineRecord")
        self.record_stop_button = tool_button(self, "timelineRecordStop")
        self.first_button = tool_button(self, "timelineFirst")
        self.previous_button = tool_button(self, "timelinePrevious")
        self.play_button = tool_button(self, "timelinePlay")
        self.next_button = tool_button(self, "timelineNext")
        self.last_button = tool_button(self, "timelineLast")
        self.stop_button = tool_button(self, "timelineStop")
        # Speed, loop and (in the header) the played range: set rarely, so
        # they share one button that shows the speed and opens the choices.
        self.playback_button = menu_button(self, "timelinePlaybackOptions")
        self.playback_button.setCheckable(True)
        self.playback_menu = self.playback_button.menu()
        self.playback_menu.setObjectName("timelinePlaybackMenu")
        self._build_playback_menu()

        self.record_button.clicked.connect(self._on_record_button_clicked)
        self.record_stop_button.clicked.connect(self.stop_clicked.emit)
        self.first_button.clicked.connect(self.first_frame_requested.emit)
        self.previous_button.clicked.connect(self.previous_frame_requested.emit)
        self.play_button.clicked.connect(self._on_play_button_clicked)
        self.next_button.clicked.connect(self.next_frame_requested.emit)
        self.last_button.clicked.connect(self.last_frame_requested.emit)
        self.stop_button.clicked.connect(self.stop_requested.emit)

        self._record_group = control_group(
            self, (self.record_button, self.record_stop_button), "timelineRecordGroup"
        )
        self._navigation_group = control_group(
            self,
            (
                self.first_button,
                self.previous_button,
                self.play_button,
                self.next_button,
                self.last_button,
                self.stop_button,
            ),
            "timelineTransportGroup",
        )
        self._options_group = control_group(
            self, (self.playback_button,), "timelinePlaybackGroup"
        )
        self._mount_items()
        self.retranslate_ui()
        self._apply_controls_variant()
        self._apply_enabled_state()

    def _build_playback_menu(self) -> None:
        menu = self.playback_menu
        self.speed_section = menu.addSection("")
        self._speed_group = QActionGroup(menu)
        self._speed_group.setExclusive(True)
        self.speed_actions = {}
        for speed in PLAYBACK_SPEEDS:
            action = menu.addAction(self._speed_text(speed))
            action.setObjectName(f"timelineSpeed_{round(speed * 100)}")
            action.setCheckable(True)
            action.setData(speed)
            self._speed_group.addAction(action)
            self.speed_actions[speed] = action
        # A speed set by settings or an agent that is not one of the steps.
        self.custom_speed_action = menu.addAction("")
        self.custom_speed_action.setObjectName("timelineSpeedCustom")
        self.custom_speed_action.setCheckable(True)
        self.custom_speed_action.setVisible(False)
        self._speed_group.addAction(self.custom_speed_action)
        self._speed_group.triggered.connect(self._on_speed_action_triggered)
        menu.addSeparator()
        self.loop_action = menu.addAction("")
        self.loop_action.setObjectName("timelineLoop")
        self.loop_action.setCheckable(True)
        self.loop_action.triggered.connect(self._on_loop_action_triggered)

    @staticmethod
    def _speed_text(speed: float) -> str:
        return QLocale().toString(float(speed), "g", 3) + "×"

    def _mount_items(self) -> None:
        """Add the strip's groups in reading order; the flow wraps between them."""
        for group in (self._record_group, self._navigation_group, self._options_group):
            self._layout.addWidget(group)

    def _apply_controls_variant(self) -> None:
        step_only = self._controls_variant == "step_only"
        self._record_group.setVisible(not step_only)
        self._options_group.setVisible(not step_only)
        for widget in (
            self.record_button,
            self.record_stop_button,
            self.first_button,
            self.play_button,
            self.last_button,
            self.stop_button,
            self.playback_button,
        ):
            widget.setVisible(not step_only)
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Preferred,
        )

    def set_controls_variant(self, variant: str) -> None:
        normalized = str(variant or "full")
        if normalized not in {"full", "step_only"}:
            raise ValueError(f"Unsupported transport controls variant: {variant!r}.")
        if normalized == self._controls_variant:
            return
        self._controls_variant = normalized
        self._apply_controls_variant()

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        if self._layout is not None:
            self._layout.setSpacing(
                self.COMPACT_GROUP_SPACING if self._compact_mode else self.GROUP_SPACING
            )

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

    def _on_speed_action_triggered(self, action) -> None:
        speed = float(action.data())
        self._playback_speed = speed
        self._refresh_playback_button()
        self.playback_speed_changed.emit(speed)

    def _on_loop_action_triggered(self, checked: bool) -> None:
        self._refresh_playback_button()
        self.loop_toggled.emit(bool(checked))

    def _apply_enabled_state(self) -> None:
        supports_recording = self._source_type in {"screen", "camera", "stream"}
        is_starting = self._recording_state == "starting"
        is_recording = self._recording_state in {"starting", "recording"}
        is_paused = self._recording_state == "paused"
        playback_enabled = (
            self._controls_enabled and self._frame_count > 0 and not is_recording
        )

        self.record_button.setEnabled(supports_recording and not is_starting)
        self.record_stop_button.setEnabled(is_recording or is_paused)
        self.first_button.setEnabled(playback_enabled and self._current_frame > 0)
        self.previous_button.setEnabled(playback_enabled and self._current_frame > 0)
        self.play_button.setEnabled(playback_enabled)
        self.next_button.setEnabled(
            playback_enabled and self._current_frame < self._frame_count - 1
        )
        self.last_button.setEnabled(
            playback_enabled and self._current_frame < self._frame_count - 1
        )
        self.stop_button.setEnabled(playback_enabled)
        self.playback_button.setEnabled(playback_enabled)

    @Slot(str)
    def set_recording_state(self, state: str) -> None:
        self._recording_state = str(state or "stopped")
        if self._recording_state == "recording":
            label = QCoreApplication.translate("TransportBar", "Пауза зап.")
            tooltip = QCoreApplication.translate("TransportBar", "Приостановить запись кадров")
            glyph = "record-pause"
        elif self._recording_state == "paused":
            label = QCoreApplication.translate("TransportBar", "Продолж. зап.")
            tooltip = QCoreApplication.translate("TransportBar", "Продолжить запись кадров")
            glyph = "record-resume"
        else:
            label = QCoreApplication.translate("TransportBar", "Запись")
            tooltip = QCoreApplication.translate("TransportBar", "Начать запись кадров")
            glyph = "record"
        set_compact_icon(self.record_button, label, glyph=glyph, tooltip=tooltip)
        self._apply_enabled_state()

    @Slot(str)
    def set_source_type(self, source_type: str) -> None:
        self._source_type = str(source_type or "screen")
        self._apply_enabled_state()

    @Slot(str)
    def set_playback_state(self, state: str) -> None:
        self._playback_state = str(state or "stopped")
        label = (
            QCoreApplication.translate("TransportBar", "Пауза")
            if self._playback_state == "playing"
            else QCoreApplication.translate("TransportBar", "Пуск")
        )
        tooltip = (
            QCoreApplication.translate("TransportBar", "Пауза (Пробел)")
            if self._playback_state == "playing"
            else QCoreApplication.translate("TransportBar", "Воспроизвести (Пробел)")
        )
        set_compact_icon(self.play_button, label,
                         glyph="pause" if self._playback_state == "playing" else "play",
                         tooltip=tooltip)

    @Slot(float)
    def set_playback_speed(self, speed: float) -> None:
        self._playback_speed = max(0.25, min(5.0, float(speed)))
        step = next((value for value in PLAYBACK_SPEEDS
                     if abs(value - self._playback_speed) < 1e-6), None)
        self.custom_speed_action.setVisible(step is None)
        if step is None:
            self.custom_speed_action.setData(self._playback_speed)
            self.custom_speed_action.setText(self._speed_text(self._playback_speed))
            self.custom_speed_action.setChecked(True)
        else:
            self.speed_actions[step].setChecked(True)
        self._refresh_playback_button()

    def playback_speed(self) -> float:
        return self._playback_speed

    @Slot(bool)
    def set_loop_enabled(self, enabled: bool) -> None:
        self.loop_action.setChecked(bool(enabled))
        self._refresh_playback_button()

    def _playback_scope_summary(self) -> tuple[str, bool]:
        """Text of the played range and whether it narrows playback."""
        return "", False

    def _refresh_playback_button(self) -> None:
        """Keep rarely changed playback choices readable without opening the menu."""
        speed = self._speed_text(self._playback_speed)
        looping = self.loop_action.isChecked()
        scope, narrowed = self._playback_scope_summary()
        lines = [QCoreApplication.translate("TransportBar", "Скорость: {speed}").format(speed=speed)]
        lines.append(
            QCoreApplication.translate("TransportBar", "Повтор по кругу включён") if looping
            else QCoreApplication.translate("TransportBar", "Повтор по кругу выключен")
        )
        if scope:
            lines.append(scope)
        set_icon_with_text(
            self.playback_button, speed,
            QCoreApplication.translate("TransportBar", "Параметры воспроизведения"),
            glyph="loop" if looping else "speed", tooltip="\n".join(lines),
        )
        # Highlighted while playback is limited to intervals or repeats.
        self.playback_button.setChecked(looping or narrowed)

    @Slot(bool)
    def set_controls_enabled(self, enabled: bool) -> None:
        self._controls_enabled = bool(enabled)
        self._apply_enabled_state()

    def set_frame_position(self, current_frame: int, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        self._current_frame = max(
            0, min(int(current_frame), max(0, self._frame_count - 1))
        )
        self._apply_enabled_state()

    def retranslate_ui(self) -> None:
        set_compact_icon(self.record_stop_button,
                         QCoreApplication.translate("TransportBar", "Остановить запись"),
                         glyph="record-stop")
        set_compact_icon(self.stop_button,
                         QCoreApplication.translate("TransportBar", "Остановить воспроизведение"),
                         glyph="stop")
        for button, glyph, text in (
            (self.first_button, "first-frame",
             QCoreApplication.translate("TransportBar", "Первый кадр (Home)")),
            (self.previous_button, "frame-prev",
             QCoreApplication.translate("TransportBar", "Предыдущий кадр (←)")),
            (self.next_button, "frame-next",
             QCoreApplication.translate("TransportBar", "Следующий кадр (→)")),
            (self.last_button, "last-frame",
             QCoreApplication.translate("TransportBar", "Последний кадр (End)")),
        ):
            set_compact_icon(button, text, glyph=glyph)
        self.speed_section.setText(
            QCoreApplication.translate("TransportBar", "Скорость воспроизведения"))
        for speed, action in self.speed_actions.items():
            action.setText(self._speed_text(speed))
        if self.custom_speed_action.isVisible():
            self.custom_speed_action.setText(self._speed_text(self._playback_speed))
        self.loop_action.setText(
            QCoreApplication.translate("TransportBar", "Повторять воспроизведение"))
        self.loop_action.setToolTip(QCoreApplication.translate(
            "TransportBar", "Дойдя до конца, воспроизведение начинается заново"))
        self.set_recording_state(self._recording_state)
        self.set_playback_state(self._playback_state)
        self.playback_button._timeline_presentation = None
        self._refresh_playback_button()
