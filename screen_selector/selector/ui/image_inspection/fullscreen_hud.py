"""Compact image-inspection HUD shown when selector docks/status are hidden."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

from screen_selector.selector.domain.pixel_probe import PixelProbe


class FullscreenInspectionHud(QFrame):
    def __init__(self, viewport, parent=None) -> None:
        super().__init__(viewport if parent is None else parent)
        self.setObjectName("selectorFullscreenInspectionHud")
        self.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True,
        )
        self.setWindowFlags(Qt.WindowType.Widget)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            "#selectorFullscreenInspectionHud {"
            "background: rgba(24, 24, 24, 190);"
            "border: 1px solid rgba(255, 255, 255, 80);"
            "border-radius: 6px;"
            "color: white;"
            "}"
            "#selectorFullscreenInspectionHud QLabel { color: white; }"
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(10)
        self.coordinate_label = QLabel(self)
        self.color_label = QLabel(self)
        self.view_label = QLabel(self)
        layout.addWidget(self.coordinate_label)
        layout.addWidget(self.color_label)
        layout.addWidget(self.view_label)

        self._viewport = viewport
        self._probe = PixelProbe()
        self._view_state: dict[str, object] = {}
        self._fullscreen_active = False
        if self._viewport is not None:
            self._viewport.installEventFilter(self)
        self.retranslate_ui()
        self.hide()

    def retranslate_ui(self) -> None:
        self._refresh()

    def set_fullscreen_active(self, active: bool) -> None:
        self._fullscreen_active = bool(active)
        self.setVisible(self._fullscreen_active)
        if self._fullscreen_active:
            self._reposition()
            self.raise_()

    def set_probe(self, probe: PixelProbe) -> None:
        self._probe = probe
        self._refresh()

    def set_view_state(self, state: object) -> None:
        if isinstance(state, dict):
            self._view_state = dict(state)
        self._refresh()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._viewport and event.type() == QEvent.Type.Resize:
            self._reposition()
        return super().eventFilter(watched, event)

    def _refresh(self) -> None:
        probe = self._probe
        if probe.error_code == "source_image_missing":
            self.coordinate_label.setText(self.tr("Нет изображения"))
            self.color_label.setText("")
        elif probe.error_code:
            self.coordinate_label.setText(self.tr("PIXEL ERROR"))
            self.color_label.setText(probe.error_message)
        elif not probe.inside_image or probe.rgba is None:
            self.coordinate_label.setText("x —  y —")
            self.color_label.setText("SRC —")
        else:
            r, g, b, _alpha = probe.rgba
            self.coordinate_label.setText(f"x {probe.x}  y {probe.y}")
            self.color_label.setText(f"RGB {r} {g} {b} · {probe.hex_color}")

        scale = float(self._view_state.get("scale", 1.0) or 1.0)
        interpolation_code = str(
            self._view_state.get("interpolation", "nearest") or "nearest"
        )
        interpolation = self._interpolation_text(interpolation_code)
        grid_enabled = bool(self._view_state.get("grid_enabled", False))
        display_transform_active = bool(
            self._view_state.get("display_transform_active", False)
        )
        suffixes = []
        if grid_enabled:
            suffixes.append(self.tr("сетка"))
        if display_transform_active:
            suffixes.append("LUT")
        suffix = f" · {' · '.join(suffixes)}" if suffixes else ""
        self.view_label.setText(
            f"{int(round(scale * 100.0))}% · {interpolation}{suffix}"
        )
        self.adjustSize()
        self._reposition()

    def _interpolation_text(self, interpolation: str) -> str:
        if interpolation == "nearest":
            return self.tr("ближайший")
        if interpolation == "linear":
            return self.tr("линейный")
        return interpolation

    def _reposition(self) -> None:
        if self._viewport is None:
            return
        margin = 14
        x = max(margin, (self._viewport.width() - self.width()) // 2)
        y = max(margin, self._viewport.height() - self.height() - margin)
        self.move(x, y)
