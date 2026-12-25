"""Permanent status-bar presentation of the live source pixel."""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from screen_selector.selector.domain.pixel_probe import PixelProbe
from ui_common.assets import load_icon


class PixelStatusWidget(QWidget):
    copy_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorPixelStatus")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 2, 0)
        layout.setSpacing(8)

        self.coordinate_label = QLabel(self)
        self.coordinate_label.setObjectName("selectorPixelCoordinate")
        self.swatch_label = QLabel(self)
        self.swatch_label.setObjectName("selectorPixelSwatch")
        self.swatch_label.setFixedSize(16, 16)
        self.color_label = QLabel(self)
        self.color_label.setObjectName("selectorPixelColor")
        self.hsv_label = QLabel(self)
        self.hsv_label.setObjectName("selectorPixelHsv")
        self.view_label = QLabel(self)
        self.view_label.setObjectName("selectorPixelViewState")
        self.copy_button = QToolButton(self)
        self.copy_button.setObjectName("selectorPixelCopy")
        self.copy_button.setIcon(load_icon("action_copy.svg"))
        self.copy_button.setIconSize(QSize(14, 14))
        self.copy_button.setFixedSize(22, 20)
        self.copy_button.setAutoRaise(True)
        self.copy_button.clicked.connect(self.copy_requested.emit)

        layout.addWidget(self.coordinate_label)
        layout.addWidget(self.swatch_label)
        layout.addWidget(self.color_label)
        layout.addWidget(self.hsv_label)
        layout.addWidget(self.view_label)
        layout.addWidget(self.copy_button)

        self._probe = PixelProbe()
        self._view_state = {
            "scale": 1.0,
            "interpolation": "nearest",
            "grid_enabled": False,
        }
        self.retranslate_ui()
        self.set_probe(self._probe)
        self.set_view_state(self._view_state)

    def retranslate_ui(self) -> None:
        self.copy_button.setText("")
        self.copy_button.setToolTip(
            self.tr("Копировать координаты и цвет пикселя (Ctrl+C)")
        )
        self.copy_button.setAccessibleName(
            self.tr("Копировать данные пикселя")
        )
        self._refresh_probe_text()
        self._refresh_view_text()

    def set_probe(self, probe: PixelProbe) -> None:
        self._probe = probe
        self._refresh_probe_text()

    def set_view_state(self, state: object) -> None:
        if isinstance(state, dict):
            self._view_state = dict(state)
        self._refresh_view_text()

    def _refresh_probe_text(self) -> None:
        probe = self._probe
        self.swatch_label.setStyleSheet(
            "QLabel { border: 1px solid palette(mid); "
            "background: transparent; }"
        )
        if probe.error_code == "source_image_missing":
            self.coordinate_label.setText(self.tr("Нет изображения"))
            self.color_label.setText("")
            self.hsv_label.setText("")
            self.copy_button.setEnabled(False)
            return
        if probe.error_code:
            self.coordinate_label.setText(self.tr("PIXEL ERROR"))
            self.coordinate_label.setToolTip(probe.error_message)
            self.color_label.setText("")
            self.hsv_label.setText("")
            self.copy_button.setEnabled(False)
            return
        self.coordinate_label.setToolTip("")
        if not probe.inside_image or probe.rgba is None:
            self.coordinate_label.setText("x —  y —")
            self.color_label.setText("SRC —")
            self.hsv_label.setText("HSV —")
            self.copy_button.setEnabled(False)
            return

        r, g, b, _alpha = probe.rgba
        hue, saturation, value = probe.hsv_degrees or (0, 0, 0)
        self.coordinate_label.setText(f"x {probe.x}  y {probe.y}")
        self.color_label.setText(f"SRC  RGB {r} {g} {b}  {probe.hex_color}")
        self.hsv_label.setText(f"H {hue}°  S {saturation}%  V {value}%")
        self.swatch_label.setStyleSheet(
            "QLabel { border: 1px solid palette(mid); "
            f"background-color: rgb({r}, {g}, {b}); }}"
        )
        self.copy_button.setEnabled(True)

    def _refresh_view_text(self) -> None:
        scale = float(self._view_state.get("scale", 1.0) or 1.0)
        interpolation_code = str(
            self._view_state.get("interpolation", "nearest") or "nearest"
        )
        interpolation = self._interpolation_text(interpolation_code)
        grid_visible = bool(
            self._view_state.get(
                "grid_visible",
                self._view_state.get("grid_enabled", False),
            )
        )
        grid_label = self.tr("сетка")
        grid_suffix = f" · {grid_label}" if grid_visible else ""
        lut_active = bool(
            self._view_state.get("display_transform_active", False)
        )
        lut_suffix = " · LUT" if lut_active else ""
        self.view_label.setText(
            f"{int(round(scale * 100.0))}% · {interpolation}"
            f"{grid_suffix}{lut_suffix}"
        )

    def _interpolation_text(self, interpolation: str) -> str:
        if interpolation == "nearest":
            return self.tr("ближайший")
        if interpolation == "linear":
            return self.tr("линейный")
        return interpolation
