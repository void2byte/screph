"""Exact interval bounds and playback scope controls, without Capture state."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSpinBox, QWidget


class TimelineIntervalBoundsEditor(QWidget):
    bounds_requested = Signal(str, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._selection_id = ""
        self._frame_count = 0
        self._last_bounds = (0, 0)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.start_label = QLabel(self)
        self.end_label = QLabel(self)
        self.start_spin = QSpinBox(self)
        self.end_spin = QSpinBox(self)
        self.count_label = QLabel(self)
        self.start_spin.setObjectName("timelineIntervalStart")
        self.end_spin.setObjectName("timelineIntervalEnd")
        self.count_label.setObjectName("timelineIntervalCount")
        for spin in (self.start_spin, self.end_spin):
            spin.setRange(1, 1)
            spin.setKeyboardTracking(False)
            spin.editingFinished.connect(self._commit_bounds)
        self.start_spin.valueChanged.connect(self._start_changed)
        self.end_spin.valueChanged.connect(self._end_changed)
        self.start_label.setBuddy(self.start_spin)
        self.end_label.setBuddy(self.end_spin)
        for widget in (self.start_label, self.start_spin, self.end_label, self.end_spin, self.count_label):
            layout.addWidget(widget)
        self.retranslate_ui()
        self.setEnabled(False)

    def set_frame_count(self, count: int) -> None:
        self._frame_count = max(0, int(count))
        for spin in (self.start_spin, self.end_spin):
            spin.blockSignals(True)
            spin.setMaximum(max(1, self._frame_count))
            spin.blockSignals(False)
        self.setEnabled(bool(self._selection_id) and self._frame_count > 0)
        self._update_count()

    def set_selection(self, selection) -> None:
        interval = getattr(selection, "interval", None)
        selection_id = str(getattr(selection, "selection_id", "") or "") if interval else ""
        start = interval.normalized_start_frame if interval else 0
        end = interval.normalized_end_frame if interval else 0
        if selection_id and selection_id == self._selection_id and (start, end) == self._last_bounds:
            self.setEnabled(self._frame_count > 0)
            self._update_count()
            return
        self._selection_id = selection_id
        self._last_bounds = (start, end)
        for spin, value in ((self.start_spin, start + 1), (self.end_spin, end + 1)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.setEnabled(bool(self._selection_id) and self._frame_count > 0)
        self._update_count()

    def _start_changed(self, value: int) -> None:
        if value > self.end_spin.value():
            self.end_spin.setValue(value)
        self._update_count()

    def _end_changed(self, value: int) -> None:
        if value < self.start_spin.value():
            self.start_spin.setValue(value)
        self._update_count()

    def _update_count(self) -> None:
        count = self.end_spin.value() - self.start_spin.value() + 1 if self._selection_id and self._frame_count else 0
        self.count_label.setText(self.tr("Кадров: {count}").format(count=count))

    def _commit_bounds(self) -> None:
        if not self.isEnabled() or not self._selection_id:
            return
        bounds = (self.start_spin.value() - 1, self.end_spin.value() - 1)
        if bounds != self._last_bounds:
            self._last_bounds = bounds
            self.bounds_requested.emit(self._selection_id, *bounds)

    def retranslate_ui(self) -> None:
        self.start_label.setText(self.tr("Начало"))
        self.end_label.setText(self.tr("Конец"))
        self.start_spin.setAccessibleName(self.tr("Первый кадр интервала"))
        self.end_spin.setAccessibleName(self.tr("Последний кадр интервала"))
        tooltip = self.tr("Номера кадров начинаются с 1. Обе границы включены.")
        self.start_spin.setToolTip(tooltip)
        self.end_spin.setToolTip(tooltip)
        self._update_count()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


class TimelinePlaybackScopePicker(QObject):
    """What playback covers: three exclusive menu actions owned by the header.

    The choice is made rarely, so it lives in the playback menu and not in a
    list on the strip. The owner adds ``actions`` to its menu.
    """

    scope_changed = Signal(str)
    MODES = ("whole", "active", "selected")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.group = QActionGroup(self)
        self.group.setExclusive(True)
        self.actions = {}
        for mode in self.MODES:
            action = QAction(self)
            action.setObjectName(f"timelinePlaybackScope_{mode}")
            action.setCheckable(True)
            action.setData(mode)
            action.toggled.connect(
                lambda checked, mode=mode: checked and self.scope_changed.emit(mode))
            self.group.addAction(action)
            self.actions[mode] = action
        self.actions["whole"].setChecked(True)
        self.retranslate_ui()

    @property
    def mode(self) -> str:
        return self.group.checkedAction().data()

    def set_mode(self, mode: str) -> None:
        if mode not in self.MODES:
            raise ValueError("Unknown playback scope")
        self.actions[mode].setChecked(True)

    def summary(self) -> str:
        """The current choice as one sentence for the playback button tooltip."""
        return {
            "whole": self.tr("Воспроизводится весь таймлайн"),
            "active": self.tr("Воспроизводится активный интервал"),
            "selected": self.tr("Воспроизводятся все выбранные интервалы"),
        }[self.mode]

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802 - mirrors the widget API of its owner
        self.group.setEnabled(bool(enabled))

    def setVisible(self, visible: bool) -> None:  # noqa: N802
        self.group.setVisible(bool(visible))

    def retranslate_ui(self) -> None:
        for mode, text in zip(self.MODES, (
                self.tr("Весь таймлайн"), self.tr("Активный интервал"),
                self.tr("Все выбранные интервалы"))):
            self.actions[mode].setText(text)
        self.actions["selected"].setToolTip(
            self.tr("Выбранные интервалы воспроизводятся по порядку, пропуская промежутки."))
