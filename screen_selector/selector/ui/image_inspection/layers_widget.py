"""Runtime visibility and opacity controls for fixed canvas render groups."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QLabel,
    QSlider,
    QToolButton,
)

from screen_selector.selector.domain.canvas_layers import (
    CanvasLayerState,
    default_canvas_layers,
)
from ui_common.assets import load_icon


class CanvasLayersWidget(QGroupBox):
    layer_state_changed = Signal(str, bool, float, bool)
    layer_order_changed = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorCanvasLayers")
        layout = QGridLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setColumnStretch(1, 1)
        self._checks: dict[str, QCheckBox] = {}
        self._sliders: dict[str, QSlider] = {}
        self._values: dict[str, QLabel] = {}
        self._locks: dict[str, QToolButton] = {}
        self._up_buttons: dict[str, QToolButton] = {}
        self._down_buttons: dict[str, QToolButton] = {}
        self._order = list(reversed(tuple(default_canvas_layers())))
        states = default_canvas_layers()
        for row, layer_id in enumerate(self._order):
            state = states[layer_id]
            check = QCheckBox(self)
            check.setChecked(state.visible)
            slider = QSlider(Qt.Orientation.Horizontal, self)
            slider.setRange(0, 100)
            slider.setValue(int(round(state.opacity * 100.0)))
            value = QLabel("100%", self)
            value.setMinimumWidth(38)
            lock = QToolButton(self)
            lock.setCheckable(True)
            lock.setChecked(state.locked)
            lock.setFixedSize(22, 22)
            lock.setIconSize(QSize(14, 14))
            lock.setAutoRaise(True)
            up = QToolButton(self)
            up.setIcon(load_icon("action_up.svg"))
            up.setIconSize(QSize(14, 14))
            up.setFixedSize(22, 22)
            up.setAutoRaise(True)
            down = QToolButton(self)
            down.setIcon(load_icon("action_down.svg"))
            down.setIconSize(QSize(14, 14))
            down.setFixedSize(22, 22)
            down.setAutoRaise(True)
            layout.addWidget(check, row, 0)
            layout.addWidget(slider, row, 1)
            layout.addWidget(value, row, 2)
            layout.addWidget(lock, row, 3)
            layout.addWidget(up, row, 4)
            layout.addWidget(down, row, 5)
            self._checks[state.layer_id] = check
            self._sliders[state.layer_id] = slider
            self._values[state.layer_id] = value
            self._locks[state.layer_id] = lock
            self._up_buttons[state.layer_id] = up
            self._down_buttons[state.layer_id] = down
            check.toggled.connect(
                partial(self._handle_check_toggled, state.layer_id)
            )
            slider.valueChanged.connect(
                partial(self._handle_slider_changed, state.layer_id)
            )
            lock.toggled.connect(
                partial(self._handle_lock_toggled, state.layer_id)
            )
            up.clicked.connect(partial(self._move_layer, state.layer_id, -1))
            down.clicked.connect(partial(self._move_layer, state.layer_id, 1))
        self._refresh_order_layout()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("Слои холста"))
        labels = {
            "base": self.tr("Исходное изображение"),
            "cv": self.tr("Наложения результатов"),
            "annotations": self.tr("Элементы и связи"),
            "features": self.tr("Признаки"),
            "agent": self.tr("Предпросмотр агента"),
            "measurements": self.tr("Измерения"),
        }
        for layer_id, text in labels.items():
            self._checks[layer_id].setText(text)
            self._refresh_lock_button(layer_id)
            self._up_buttons[layer_id].setToolTip(self.tr("Поднять слой"))
            self._up_buttons[layer_id].setAccessibleName(self.tr("Поднять слой"))
            self._down_buttons[layer_id].setToolTip(self.tr("Опустить слой"))
            self._down_buttons[layer_id].setAccessibleName(self.tr("Опустить слой"))

    def set_layer_state(self, state: CanvasLayerState) -> None:
        if state.layer_id not in self._checks:
            raise ValueError(f"Unknown canvas layer: {state.layer_id!r}")
        check = self._checks[state.layer_id]
        slider = self._sliders[state.layer_id]
        lock = self._locks[state.layer_id]
        check.blockSignals(True)
        slider.blockSignals(True)
        lock.blockSignals(True)
        check.setChecked(state.visible)
        slider_value = int(round(state.opacity * 100.0))
        slider.setValue(slider_value)
        self._values[state.layer_id].setText(f"{slider_value}%")
        lock.setChecked(state.locked)
        self._refresh_lock_button(state.layer_id)
        lock.blockSignals(False)
        slider.blockSignals(False)
        check.blockSignals(False)

    def _emit_state(self, layer_id: str) -> None:
        self.layer_state_changed.emit(
            layer_id,
            self._checks[layer_id].isChecked(),
            self._sliders[layer_id].value() / 100.0,
            self._locks[layer_id].isChecked(),
        )

    def _handle_check_toggled(
        self,
        layer_id: str,
        _checked: bool,
    ) -> None:
        self._emit_state(layer_id)

    def _handle_slider_changed(
        self,
        layer_id: str,
        slider_value: int,
    ) -> None:
        self._values[layer_id].setText(f"{slider_value}%")
        self._emit_state(layer_id)

    def _handle_lock_toggled(
        self,
        layer_id: str,
        _locked: bool,
    ) -> None:
        self._refresh_lock_button(layer_id)
        self._emit_state(layer_id)

    def _refresh_lock_button(self, layer_id: str) -> None:
        button = self._locks[layer_id]
        locked = button.isChecked()
        button.setText("")
        button.setIcon(
            load_icon("action_lock.svg" if locked else "action_unlock.svg")
        )
        tooltip = (
            self.tr("Разблокировать редактирование слоя")
            if locked
            else self.tr("Заблокировать редактирование слоя")
        )
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)

    def set_layer_stack(self, stack) -> None:
        bottom_to_top = tuple(state.layer_id for state in stack.layers)
        self._order = list(reversed(bottom_to_top))
        self._refresh_order_layout()

    def _move_layer(self, layer_id: str, offset: int) -> None:
        index = self._order.index(layer_id)
        target = index + int(offset)
        if target < 0 or target >= len(self._order):
            return
        self._order[index], self._order[target] = (
            self._order[target],
            self._order[index],
        )
        self._refresh_order_layout()
        self.layer_order_changed.emit(tuple(reversed(self._order)))

    def _refresh_order_layout(self) -> None:
        layout = self.layout()
        for row, layer_id in enumerate(self._order):
            widgets = (
                self._checks[layer_id],
                self._sliders[layer_id],
                self._values[layer_id],
                self._locks[layer_id],
                self._up_buttons[layer_id],
                self._down_buttons[layer_id],
            )
            for column, widget in enumerate(widgets):
                layout.addWidget(widget, row, column)
            self._up_buttons[layer_id].setEnabled(row > 0)
            self._down_buttons[layer_id].setEnabled(row < len(self._order) - 1)
