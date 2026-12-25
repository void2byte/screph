from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QMenu, QSlider, QToolButton, QWidget
from ui_common.compact_icons import set_compact_icon

from .header_controls import GROUP_INNER_SPACING, tool_button


class ZoomControls(QWidget):
    """Scale of the strip: a slider between two steps and one fit button.

    The fit button shows the whole timeline; its arrow opens the two zoom
    presets used less often. The factor is read from the slider tooltip.
    """

    zoom_in_requested = Signal()
    zoom_out_requested = Signal()
    zoom_reset_requested = Signal()
    fit_to_content_requested = Signal()
    fit_to_current_frame_requested = Signal()
    zoom_level_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("timelineZoomGroup")
        self._min_zoom = 0.25
        self._max_zoom = 32.0
        self._zoom_level = 1.0
        self._zoom_enabled = False
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(GROUP_INNER_SPACING)

        self.zoom_out_button = tool_button(self, "timelineZoomOut")
        self.zoom_in_button = tool_button(self, "timelineZoomIn")
        self.fit_content_button = tool_button(self, "timelineZoomFit")
        self.fit_content_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.zoom_menu = QMenu(self.fit_content_button)
        self.zoom_menu.setObjectName("timelineZoomMenu")
        self.zoom_menu.setToolTipsVisible(True)
        self.fit_content_button.setMenu(self.zoom_menu)
        self.fit_content_action = QAction(self)
        self.fit_content_action.setObjectName("timelineZoomFitAction")
        self.fit_current_action = QAction(self)
        self.fit_current_action.setObjectName("timelineZoomCurrent")
        self.reset_action = QAction(self)
        self.reset_action.setObjectName("timelineZoomReset")
        for action in (self.fit_content_action, self.fit_current_action, self.reset_action):
            self.zoom_menu.addAction(action)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.zoom_slider.setRange(0, 1000)
        self.zoom_slider.setSingleStep(20)
        self.zoom_slider.setPageStep(100)
        self.zoom_slider.setMinimumWidth(
            self.fontMetrics().horizontalAdvance("00000000")
        )
        self.zoom_slider.setObjectName("timelineZoomSlider")

        self.zoom_out_button.clicked.connect(self.zoom_out_requested.emit)
        self.zoom_in_button.clicked.connect(self.zoom_in_requested.emit)
        self.fit_content_button.clicked.connect(self.fit_to_content_requested.emit)
        self.fit_content_action.triggered.connect(self.fit_to_content_requested.emit)
        self.fit_current_action.triggered.connect(
            self.fit_to_current_frame_requested.emit
        )
        self.reset_action.triggered.connect(self.zoom_reset_requested.emit)
        self.zoom_slider.valueChanged.connect(self._on_slider_value_changed)

        for widget in (
            self.zoom_out_button,
            self.zoom_slider,
            self.zoom_in_button,
            self.fit_content_button,
        ):
            self._layout.addWidget(widget)
        self.retranslate_ui()

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._layout.setSpacing(GROUP_INNER_SPACING)

    def set_zoom_range(self, min_zoom: float, max_zoom: float) -> None:
        self._min_zoom = max(0.01, float(min_zoom))
        self._max_zoom = max(self._min_zoom, float(max_zoom))
        self.set_zoom_level(self._zoom_level)

    def zoom_text(self) -> str:
        return f"{self._zoom_level:.2f}×"

    @Slot(float)
    def set_zoom_level(self, zoom_level: float) -> None:
        normalized = max(0.01, float(zoom_level))
        changed = normalized != self._zoom_level
        self._zoom_level = normalized
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(self._slider_value_from_zoom(normalized))
        self.zoom_slider.blockSignals(False)
        if changed:
            self._retranslate_slider()
        self._update_enabled_state()

    @Slot(bool)
    def set_zoom_enabled(self, enabled: bool) -> None:
        self._zoom_enabled = bool(enabled)
        self._update_enabled_state()

    def _update_enabled_state(self) -> None:
        enabled = self._zoom_enabled
        self.zoom_out_button.setEnabled(enabled and self._zoom_level > self._min_zoom)
        self.zoom_in_button.setEnabled(enabled and self._zoom_level < self._max_zoom)
        self.fit_content_button.setEnabled(enabled)
        self.zoom_slider.setEnabled(enabled)

    def _retranslate_slider(self) -> None:
        name = self.tr("Масштаб таймлайна")
        self.zoom_slider.setToolTip(f"{name}: {self.zoom_text()}")
        self.zoom_slider.setAccessibleName(name)
        self.zoom_slider.setAccessibleDescription(self.zoom_text())

    def retranslate_ui(self) -> None:
        for button, label, glyph, tooltip in (
            (self.zoom_out_button, self.tr("Уменьшить масштаб таймлайна"), "zoom-out",
             self.tr("Ctrl+колесо над лентой тоже меняет масштаб")),
            (self.zoom_in_button, self.tr("Увеличить масштаб таймлайна"), "zoom-in",
             self.tr("Ctrl+колесо над лентой тоже меняет масштаб")),
            (self.fit_content_button, self.tr("В окно"), "fit",
             self.tr("Вписать весь таймлайн в ширину окна. Стрелка открывает другие масштабы.")),
        ):
            set_compact_icon(button, label, glyph=glyph, tooltip=tooltip)
        # A menu line says the whole action; the short names stay on buttons.
        for action, label, glyph in (
            (self.fit_content_action, self.tr("Вписать весь таймлайн в ширину окна"), "fit"),
            (self.fit_current_action, self.tr("Приблизить область вокруг текущего кадра"), "target"),
            (self.reset_action, self.tr("Вернуть масштаб по умолчанию"), "reset"),
        ):
            set_compact_icon(action, label, glyph=glyph)
        self._retranslate_slider()

    def _slider_value_from_zoom(self, zoom_level: float) -> int:
        normalized = max(self._min_zoom, min(self._max_zoom, float(zoom_level)))
        if self._max_zoom <= self._min_zoom:
            return 0
        ratio = math.log(normalized / self._min_zoom) / math.log(
            self._max_zoom / self._min_zoom
        )
        return max(0, min(1000, int(round(ratio * 1000.0))))

    def _zoom_from_slider_value(self, value: int) -> float:
        if self._max_zoom <= self._min_zoom:
            return self._min_zoom
        ratio = max(0.0, min(1.0, float(value) / 1000.0))
        return self._min_zoom * ((self._max_zoom / self._min_zoom) ** ratio)

    def _on_slider_value_changed(self, value: int) -> None:
        self.zoom_level_requested.emit(self._zoom_from_slider_value(value))
