from __future__ import annotations

from PySide6.QtCore import QPoint, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractSpinBox, QHBoxLayout, QLabel, QSpinBox, QToolTip, QWidget,
)


class FrameBadge(QWidget):
    go_to_frame_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._frame_count = 0
        self._current_frame = 0
        self._current_timestamp_ms = 0
        self._frame_rate = 0.0
        self._time_known: bool | None = None
        self._timestamp_quality = "unknown"
        self._source_timestamp_ns: int | None = None
        self._navigation_enabled = False
        self.rejection_text = ""
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self.frame_label = QLabel(self)
        self.frame_spin = QSpinBox(self)
        self.frame_spin.setObjectName("timelineFrameNumber")
        self.frame_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.frame_spin.setKeyboardTracking(False)
        self.frame_spin.setRange(0, 0)
        self.frame_spin.valueChanged.connect(self._request_frame)
        self.total_label = QLabel(self)
        self.timestamp_label = QLabel(self)
        self.frame_label.setBuddy(self.frame_spin)
        # The play button shows whether playback runs; the badge names the frame.
        for widget in (
            self.frame_label,
            self.frame_spin,
            self.total_label,
            self.timestamp_label,
        ):
            self._layout.addWidget(widget)
        self.retranslate_ui()

    def _refresh_labels(self) -> None:
        self.total_label.setText(f"/ {self._frame_count}")
        self.total_label.setToolTip(self.tr("Всего кадров на таймлайне: {count}").format(count=self._frame_count))
        time_known = self._time_known if self._time_known is not None else self._frame_rate > 0
        # Still images have no timeline time: a bare dash after "Frame 1 / 3"
        # read as an unfinished value, so the field appears only with a time.
        self.timestamp_label.setVisible(bool(time_known and self._frame_count))
        if time_known and self._frame_count:
            seconds, milliseconds = divmod(self._current_timestamp_ms, 1000)
            minutes, seconds = divmod(seconds, 60)
            hours, minutes = divmod(minutes, 60)
            self.timestamp_label.setText(
                ("≈ " if self._time_known is not None and self._timestamp_quality == "derived_cfr" else "")
                + f"{hours:02}:{minutes:02}:{seconds:02}.{milliseconds:03}"
            )
        else:
            self.timestamp_label.setText("—")
        if self._timestamp_quality == "exact_pts" and time_known:
            tooltip = self.tr("Время таймлайна по исходным PTS")
        elif self._timestamp_quality == "derived_cfr" and self._time_known is not None and time_known:
            tooltip = self.tr("Приблизительное время таймлайна: часть длительностей рассчитана по номинальной частоте кадров")
        elif self._time_known is False:
            tooltip = self.tr("Время неизвестно: длительность источника не задана")
        else:
            tooltip = self.tr("Время текущего кадра")
        if self._source_timestamp_ns is not None:
            tooltip += "\n" + self.tr("Исходный PTS: {timestamp} нс").format(timestamp=self._source_timestamp_ns)
        self.timestamp_label.setToolTip(tooltip)
        self.timestamp_label.setAccessibleDescription(tooltip)
        self.frame_spin.setEnabled(self._navigation_enabled and self._frame_count > 0)
        # Preserve a number being typed while playback continues to report frames.
        if not (self.frame_spin.hasFocus() and self.frame_spin.lineEdit().isModified()):
            previous = self.frame_spin.blockSignals(True)
            try:
                self.frame_spin.setValue(
                    self._current_frame + 1 if self._frame_count else 0
                )
            finally:
                self.frame_spin.blockSignals(previous)

    def _request_frame(self, value: int) -> None:
        if self.rejection_text:
            self.rejection_text = ""
            self.frame_spin.setAccessibleDescription("")
        if (
            self._navigation_enabled
            and self._frame_count
            and value - 1 != self._current_frame
        ):
            self.go_to_frame_requested.emit(value - 1)

    def reject_frame_request(self, reason: str) -> None:
        """Restore the current frame number and say why the entry was refused."""
        self.frame_spin.lineEdit().setModified(False)
        previous = self.frame_spin.blockSignals(True)
        try:
            self.frame_spin.setValue(self._current_frame + 1 if self._frame_count else 0)
        finally:
            self.frame_spin.blockSignals(previous)
        self.rejection_text = str(reason)
        self.frame_spin.setAccessibleDescription(self.rejection_text)
        if self.frame_spin.isVisible():
            QToolTip.showText(
                self.frame_spin.mapToGlobal(QPoint(0, self.frame_spin.height())),
                self.rejection_text,
                self.frame_spin,
            )

    def set_navigation_enabled(self, enabled: bool) -> None:
        self._navigation_enabled = bool(enabled)
        self._refresh_labels()

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._layout.setSpacing(4 if enabled else 6)

    @Slot(int)
    def set_frame_count(self, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        self._current_frame = min(self._current_frame, max(0, self._frame_count - 1))
        previous = self.frame_spin.blockSignals(True)
        try:
            self.frame_spin.setRange(1 if self._frame_count else 0, self._frame_count)
        finally:
            self.frame_spin.blockSignals(previous)
        self._refresh_labels()

    @Slot(int)
    def set_current_frame(self, frame_index: int) -> None:
        self._current_frame = max(
            0, min(int(frame_index), max(0, self._frame_count - 1))
        )
        self._refresh_labels()

    @Slot(int)
    def set_current_timestamp(self, timestamp_ms: int) -> None:
        self._current_timestamp_ms = max(0, int(timestamp_ms))
        self._refresh_labels()

    def set_frame_rate(self, frame_rate: float) -> None:
        self._frame_rate = float(frame_rate)
        self._refresh_labels()

    def set_time_context(self, time_known: bool, timestamp_quality: str,
                         source_timestamp_ns: int | None = None) -> None:
        self._time_known = bool(time_known)
        self._timestamp_quality = str(timestamp_quality)
        self._source_timestamp_ns = source_timestamp_ns
        self._refresh_labels()

    def retranslate_ui(self) -> None:
        self.frame_label.setText(self.tr("Кадр"))
        self.frame_spin.setAccessibleName(self.tr("Номер кадра"))
        self.frame_spin.setToolTip(self.tr("Введите номер кадра и нажмите Enter"))
        self.timestamp_label.setAccessibleName(self.tr("Время текущего кадра"))
        self._refresh_labels()
