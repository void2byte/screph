"""Histogram/levels/LUT controls for non-destructive canvas display."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.application.qimage_array import qimage_rgba_view
from screen_selector.selector.domain.display_transform import (
    DisplayTransform,
    RAW_DISPLAY_TRANSFORM,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from ui_common.assets import load_icon

from .layer_labels import sampled_layer_text, sampled_layer_tooltip


class HistogramDisplayWidget(QWidget):
    MINIMUM_WORKING_HEIGHT = 280

    transform_changed = Signal(object)

    MAX_HISTOGRAM_PIXELS = 1_000_000

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorHistogramDisplay")
        self.setMinimumSize(0, self.MINIMUM_WORKING_HEIGHT)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.MinimumExpanding,
        )
        self._source: CanvasImageSource | None = None
        self._source_layer = "material:source"
        self._state = RAW_DISPLAY_TRANSFORM
        self._updating = True

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        controls = QGridLayout()
        self.title_label = QLabel(self)
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self.channel_combo = QComboBox(self)
        self.channel_combo.setMinimumWidth(0)
        self.channel_combo.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        self.channel_combo.addItem("", "rgb")
        self.channel_combo.addItem("", "red")
        self.channel_combo.addItem("", "green")
        self.channel_combo.addItem("", "blue")
        self.channel_combo.addItem("", "gray")
        self.reset_button = QPushButton(self)
        self.reset_button.setIcon(load_icon("workspace_reset.svg"))
        self.reset_button.setIconSize(QSize(16, 16))
        self.reset_button.setFixedSize(28, 24)
        self.display_badge = QLabel(self)
        self.display_badge.setObjectName("selectorDisplayOnlyBadge")
        self.display_badge.setStyleSheet(
            "QLabel { color: palette(highlighted-text); "
            "background: palette(highlight); border-radius: 3px; "
            "padding: 2px 5px; }"
        )
        self.source_badge = QLabel(self)
        self.source_badge.setObjectName("selectorPixelSourceBadge")
        self.source_badge.setStyleSheet(
            "QLabel { color: palette(text); background: palette(midlight); "
            "border-radius: 3px; padding: 2px 5px; }"
        )
        for badge in (self.source_badge, self.display_badge):
            badge.setMinimumWidth(0)
            badge.setSizePolicy(
                QSizePolicy.Policy.Ignored,
                QSizePolicy.Policy.Preferred,
            )
        controls.addWidget(self.title_label, 0, 0, 1, 2)
        controls.addWidget(self.reset_button, 0, 2)
        controls.addWidget(self.channel_combo, 1, 0, 1, 3)
        controls.addWidget(self.source_badge, 2, 0, 1, 2)
        controls.addWidget(self.display_badge, 2, 2)
        controls.setColumnStretch(1, 1)
        root.addLayout(controls)

        # The LUT builds a full colour-map menu, including optional plotting
        # libraries. A hidden analysis dock only needs the source and levels.
        self.image_item = None
        self.histogram = None
        self._histogram_key = None

        self.channel_combo.currentIndexChanged.connect(
            self._handle_channel_changed
        )
        self.reset_button.clicked.connect(self.reset_transform)
        self._updating = False
        self.retranslate_ui()
        self._update_badge()
        self.setEnabled(False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._ensure_histogram()

    def _ensure_histogram(self) -> None:
        if self.histogram is not None:
            return
        import pyqtgraph as pg

        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.histogram = pg.HistogramLUTWidget(
            self,
            orientation="horizontal",
            gradientPosition="bottom",
        )
        self.histogram.item.setImageItem(self.image_item)
        self.layout().addWidget(self.histogram, 1)
        self.histogram.item.setLevels(self._state.low, self._state.high)
        self._update_histogram_image()
        # Restoring the current presentation must not emit a user edit.
        self.histogram.item.sigLevelsChanged.connect(self._emit_transform)
        self.histogram.item.sigLookupTableChanged.connect(self._handle_lookup_changed)

    def retranslate_ui(self) -> None:
        self.title_label.setText(self.tr("Гистограмма и уровни"))
        self.channel_combo.setItemText(0, self.tr("RGB вместе"))
        self.channel_combo.setItemText(1, self.tr("Красный"))
        self.channel_combo.setItemText(2, self.tr("Зелёный"))
        self.channel_combo.setItemText(3, self.tr("Синий"))
        self.channel_combo.setItemText(4, self.tr("Серый + LUT"))
        self.reset_button.setText("")
        self.reset_button.setToolTip(self.tr("Сбросить параметры отображения"))
        self.reset_button.setAccessibleName(
            self.tr("Сбросить параметры отображения")
        )
        self.display_badge.setText(self.tr("Только отображение"))
        self._render_source_badge()

    def set_source(self, source: CanvasImageSource | None) -> None:
        self._source = source
        if source is None:
            self.setEnabled(False)
            if self.image_item is not None:
                self.image_item.clear()
            self._histogram_key = None
            return
        self.setEnabled(True)
        self._update_histogram_image()

    def set_source_layer(self, sampled_layer: str) -> None:
        self._source_layer = str(sampled_layer or "material:source")
        self._render_source_badge()

    def source_layer(self) -> str:
        """Stable ``layer:presentation`` id shown by the source badge."""
        return self._source_layer

    def _render_source_badge(self) -> None:
        self.source_badge.setText(sampled_layer_text(self._source_layer))
        self.source_badge.setToolTip(sampled_layer_tooltip(self._source_layer))

    def reset_transform(self) -> None:
        self._updating = True
        self.channel_combo.setCurrentIndex(0)
        if self.histogram is not None:
            self.histogram.item.gradient.loadPreset("grey")
            self.histogram.item.setLevels(0.0, 255.0)
        self._updating = False
        self._state = RAW_DISPLAY_TRANSFORM
        self._update_histogram_image()
        self._update_badge()
        self.transform_changed.emit(self._state)

    def set_transform(self, transform: DisplayTransform) -> None:
        state = transform.normalized()
        index = self.channel_combo.findData(state.channel)
        if index < 0:
            raise ValueError(f"Unknown display channel: {state.channel!r}")
        self._updating = True
        self.channel_combo.setCurrentIndex(index)
        if self.histogram is not None:
            self.histogram.item.setLevels(state.low, state.high)
        self._updating = False
        self._state = state
        self._update_histogram_image()
        self._update_badge()

    def _handle_channel_changed(self) -> None:
        if self._updating:
            return
        self._ensure_histogram()
        self._update_histogram_image()
        self._emit_transform()

    def _handle_lookup_changed(self) -> None:
        if self._updating:
            return
        if self.channel_combo.currentData() != "gray":
            # HistogramLUTWidget may publish this signal while its gradient is
            # initialized or repainted.  A presentation channel change must
            # remain an explicit user action; otherwise merely showing the
            # analysis dock can turn the canvas grayscale.
            return
        self._emit_transform()

    def _update_histogram_image(self) -> None:
        if self._source is None or self.histogram is None:
            return
        channel = str(self.channel_combo.currentData() or "rgb")
        key = (
            int(self._source.image.cacheKey()),
            int(self._source.width),
            int(self._source.height),
            channel,
        )
        if key == self._histogram_key:
            # Same pixels and channel: the histogram already shows them. Each
            # pane activation (every press on the Canvas) re-applied the same
            # transform and rebuilt it (about 100 ms on a 1920x1032 frame).
            self._updating = True
            self.histogram.item.setLevels(self._state.low, self._state.high)
            self._updating = False
            return
        rgba = qimage_rgba_view(self._source.image)
        pixel_count = int(self._source.width * self._source.height)
        step = max(
            1,
            int(
                math.ceil(
                    math.sqrt(pixel_count / self.MAX_HISTOGRAM_PIXELS)
                )
            ),
        )
        rgb = rgba[::step, ::step, :3]
        if channel == "red":
            values = rgb[..., 0]
        elif channel == "green":
            values = rgb[..., 1]
        elif channel == "blue":
            values = rgb[..., 2]
        else:
            values = np.rint(
                rgb[..., 0].astype(np.float32) * 0.299
                + rgb[..., 1].astype(np.float32) * 0.587
                + rgb[..., 2].astype(np.float32) * 0.114
            ).astype(np.uint8)
        self._updating = True
        self.image_item.setImage(
            np.ascontiguousarray(values),
            autoLevels=False,
            levels=(0, 255),
        )
        self.histogram.item.setLevels(self._state.low, self._state.high)
        self._updating = False
        self._histogram_key = key

    def _emit_transform(self) -> None:
        if self._updating:
            return
        low, high = self.histogram.item.getLevels()
        lookup = self.histogram.item.gradient.getLookupTable(
            256,
            alpha=True,
        )
        state = DisplayTransform(
            channel=str(self.channel_combo.currentData() or "rgb"),
            low=float(low),
            high=float(high),
            lookup_table=tuple(
                tuple(int(value) for value in row)
                for row in np.asarray(lookup)
            ),
        ).normalized()
        self._state = state
        self._update_badge()
        self.transform_changed.emit(state)

    def _update_badge(self) -> None:
        self.display_badge.setVisible(self._state.active)
