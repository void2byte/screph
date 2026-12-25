from __future__ import annotations

import logging
logger = logging.getLogger(__name__)
canvas_logger = logging.getLogger("screen_selector.canvas_runtime")

from PySide6.QtCore import QCoreApplication, QEvent, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.pixel_probe import PixelProbe
from ui_common.assets import load_icon

from .magnifier_view import MagnifierView
from .magnifier_host import MagnifierHost
from .layers_widget import CanvasLayersWidget


class CopyableStableValueCell(QWidget):
    """Stable pixel value cell with an overlay copy button."""

    COPY_BUTTON_SIZE = 18
    COPY_BUTTON_RIGHT_MARGIN = 5
    MIN_VISIBLE_WIDTH_FOR_COPY_BUTTON = 20

    def __init__(
        self,
        *,
        value_widget: QWidget,
        copy_button: QToolButton,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.value_widget = value_widget
        self.copy_button = copy_button
        self.setMinimumHeight(max(24, value_widget.sizeHint().height()))
        self.setSizePolicy(
            QSizePolicy.Policy.Minimum,
            QSizePolicy.Policy.Fixed,
        )

        self.value_widget.setParent(self)
        self.copy_button.setParent(self)
        self.copy_button.raise_()
        self._position_copy_button()

    def refresh_content_width(self) -> None:
        self.value_widget.setMinimumWidth(self._preferred_value_width())
        self.updateGeometry()

    def _preferred_value_width(self) -> int:
        if isinstance(self.value_widget, QLabel):
            return self.value_widget.fontMetrics().horizontalAdvance(
                self.value_widget.text()
            ) + 8
        return self.value_widget.sizeHint().width()

    def sizeHint(self):
        hint = super().sizeHint()
        return hint.expandedTo(
            self.minimumSizeHint()
        )

    def minimumSizeHint(self):
        value_size = self.value_widget.minimumSizeHint()
        width = self._preferred_value_width() + 26
        height = max(24, value_size.height(), self.copy_button.height())
        return value_size.expandedTo(QSize(width, height))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.value_widget.setGeometry(self.rect())
        self._position_copy_button()

    def _position_copy_button(self) -> None:
        visible_rect = self._visible_cell_rect()
        visible = (
            not visible_rect.isNull()
            and visible_rect.width() >= self.MIN_VISIBLE_WIDTH_FOR_COPY_BUTTON
        )
        self.copy_button.setVisible(visible)
        if not visible:
            return
        button_w = min(
            max(self.COPY_BUTTON_SIZE, self.copy_button.width()),
            max(1, visible_rect.width()),
        )
        button_h = min(
            max(self.COPY_BUTTON_SIZE, self.copy_button.height()),
            max(1, visible_rect.height()),
        )
        right_aligned_x = (
            visible_rect.right()
            - self.COPY_BUTTON_RIGHT_MARGIN
            - button_w
            + 1
        )
        max_visible_x = visible_rect.right() - button_w + 1
        x = max(
            visible_rect.left(),
            min(right_aligned_x, max_visible_x, self.width() - button_w),
        )
        y = max(
            visible_rect.top(),
            min(
                visible_rect.top() + (visible_rect.height() - button_h) // 2,
                self.height() - button_h,
            ),
        )
        self.copy_button.setGeometry(x, y, button_w, button_h)
        self.copy_button.raise_()

    def _visible_cell_rect(self) -> QRect:
        scroll_area = self._ancestor_scroll_area()
        if scroll_area is None:
            return self.rect()
        viewport = scroll_area.viewport()
        top_left = self.mapFrom(viewport, viewport.rect().topLeft())
        viewport_rect = QRect(top_left, viewport.size())
        return self.rect().intersected(viewport_rect)

    def _ancestor_scroll_area(self) -> QScrollArea | None:
        widget = self.parentWidget()
        while widget is not None:
            if isinstance(widget, QScrollArea):
                return widget
            widget = widget.parentWidget()
        return None


class ImageInspectionPanel(QWidget):
    copy_requested = Signal()
    grid_toggled = Signal(bool)
    navigator_toggled = Signal(bool)
    layer_state_changed = Signal(str, bool, float, bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorImageInspectionPanel")
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(8)

        # 1. Pixel details group (instant live vs delayed stable grid layout)
        self.pixel_group = QGroupBox(self)
        pixel_group_layout = QVBoxLayout(self.pixel_group)
        pixel_group_layout.setContentsMargins(6, 6, 6, 6)
        pixel_group_layout.setSpacing(0)

        self.pixel_info_scroll = QScrollArea(self.pixel_group)
        self.pixel_info_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.pixel_info_scroll.setWidgetResizable(False)
        self.pixel_info_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.pixel_info_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.pixel_info_content = QWidget(self.pixel_info_scroll)
        pixel_layout = QGridLayout(self.pixel_info_content)
        self.pixel_layout = pixel_layout
        self.pixel_info_scroll.setWidget(self.pixel_info_content)
        self.pixel_info_scroll.viewport().installEventFilter(self)
        self.pixel_info_scroll.horizontalScrollBar().valueChanged.connect(
            lambda _value: self._position_stable_copy_buttons()
        )
        pixel_group_layout.addWidget(self.pixel_info_scroll)
        self._stable_copy_buttons: dict[str, QToolButton] = {}
        self._stable_value_cells: list[CopyableStableValueCell] = []

        self.hdr_param = QLabel(self.tr("Параметр"), self.pixel_group)
        self.hdr_live = QLabel(self.tr("Под курсором"), self.pixel_group)
        self.hdr_stable = QLabel(self.tr("После 0.5с"), self.pixel_group)
        self.hdr_pinned = self.hdr_stable
        self.copy_stable_all_button = self._make_copy_button("all")
        stable_header = CopyableStableValueCell(
            value_widget=self.hdr_stable,
            copy_button=self.copy_stable_all_button,
            parent=self.pixel_group,
        )
        self._stable_value_cells.append(stable_header)

        bold_font = self.font()
        bold_font.setBold(True)
        self.hdr_param.setFont(bold_font)
        self.hdr_live.setFont(bold_font)
        self.hdr_stable.setFont(bold_font)

        pixel_layout.addWidget(self.hdr_param, 0, 0)
        pixel_layout.addWidget(self.hdr_live, 0, 1)
        pixel_layout.addWidget(stable_header, 0, 2)

        self.lbl_coord = QLabel(self.tr("Координаты:"), self.pixel_group)
        self.lbl_color = QLabel(self.tr("Цвет:"), self.pixel_group)
        self.lbl_rgb = QLabel("RGB / HEX:", self.pixel_group)
        self.lbl_hsv = QLabel("HSV:", self.pixel_group)
        self.lbl_source = QLabel(self.tr("Источник:"), self.pixel_group)

        self.coordinate_value = QLabel(self.pixel_group)
        self.swatch = QLabel(self.pixel_group)
        self.swatch.setFixedSize(40, 24)
        self.rgb_value = QLabel(self.pixel_group)
        self.hsv_value = QLabel(self.pixel_group)
        self.source_value = QLabel(self.pixel_group)
        self.source_value.setVisible(False)
        for label in (
            self.coordinate_value,
            self.rgb_value,
            self.hsv_value,
            self.source_value,
        ):
            self._configure_value_label(label)

        self.stable_coordinate_value = QLabel(self.pixel_group)
        self.stable_swatch = QLabel(self.pixel_group)
        self.stable_swatch.setFixedSize(40, 24)
        self.stable_rgb_value = QLabel(self.pixel_group)
        self.stable_hsv_value = QLabel(self.pixel_group)
        self.stable_source_value = QLabel(self.pixel_group)
        for label in (
            self.stable_coordinate_value,
            self.stable_rgb_value,
            self.stable_hsv_value,
            self.stable_source_value,
        ):
            self._configure_value_label(label)
        # Backward-compatible attribute names for older local tests/tools;
        # the UI label no longer exposes a Pin concept.
        self.pin_coordinate_value = self.stable_coordinate_value
        self.pin_swatch = self.stable_swatch
        self.pin_rgb_value = self.stable_rgb_value
        self.pin_hsv_value = self.stable_hsv_value
        self.pin_source_value = self.stable_source_value

        pixel_layout.addWidget(self.lbl_coord, 1, 0)
        pixel_layout.addWidget(self.coordinate_value, 1, 1)
        pixel_layout.addWidget(
            self._copyable_stable_row(self.stable_coordinate_value, "coord"),
            1,
            2,
        )

        pixel_layout.addWidget(self.lbl_color, 2, 0)
        pixel_layout.addWidget(self.swatch, 2, 1)
        pixel_layout.addWidget(
            self._copyable_stable_row(self.stable_swatch, "color"),
            2,
            2,
        )

        pixel_layout.addWidget(self.lbl_rgb, 3, 0)
        pixel_layout.addWidget(self.rgb_value, 3, 1)
        pixel_layout.addWidget(
            self._copyable_stable_row(self.stable_rgb_value, "rgb"),
            3,
            2,
        )

        pixel_layout.addWidget(self.lbl_hsv, 4, 0)
        pixel_layout.addWidget(self.hsv_value, 4, 1)
        pixel_layout.addWidget(
            self._copyable_stable_row(self.stable_hsv_value, "hsv"),
            4,
            2,
        )

        pixel_layout.addWidget(self.lbl_source, 5, 0)
        pixel_layout.addWidget(
            self._copyable_stable_row(self.stable_source_value, "source"),
            5,
            2,
        )
        pixel_layout.setColumnStretch(0, 0)
        pixel_layout.setColumnStretch(1, 0)
        pixel_layout.setColumnStretch(2, 1)
        root.addWidget(self.pixel_group)

        # Magnifier is now configured via ToolsPanel.
        # We just need a hidden container to host the MagnifierView when it is not detached.
        self.magnifier_container = QWidget(self)
        self.magnifier_container.setVisible(False)

        container_layout = QVBoxLayout(self.magnifier_container)
        container_layout.setContentsMargins(0, 0, 0, 0)

        self.magnifier_view = MagnifierView(self.magnifier_container)
        container_layout.addWidget(self.magnifier_view)

        root.addWidget(self.magnifier_container)

        # 3. View group controls
        self.view_group = QGroupBox(self)
        view_layout = QHBoxLayout(self.view_group)
        self.grid_button = QPushButton(self.view_group)
        self.grid_button.setIcon(load_icon("action_grid.svg"))
        self.grid_button.setIconSize(QSize(16, 16))
        self.grid_button.setFixedSize(28, 24)
        self.grid_button.setCheckable(True)
        self.grid_button.setChecked(True)
        self.grid_button.toggled.connect(self.grid_toggled.emit)
        self.navigator_button = QPushButton(self.view_group)
        self.navigator_button.setIcon(load_icon("workspace_minimap.svg"))
        self.navigator_button.setIconSize(QSize(16, 16))
        self.navigator_button.setFixedSize(28, 24)
        self.navigator_button.setCheckable(True)
        self.navigator_button.setChecked(True)
        self.navigator_button.toggled.connect(self.navigator_toggled.emit)
        self.view_state_label = QLabel(self.view_group)
        view_layout.addWidget(self.grid_button)
        view_layout.addWidget(self.navigator_button)
        view_layout.addWidget(self.view_state_label, 1)
        root.addWidget(self.view_group)

        # 4. Layers list
        self.layers_widget = CanvasLayersWidget(self)
        self.layers_widget.layer_state_changed.connect(
            self.layer_state_changed.emit
        )
        root.addWidget(self.layers_widget)
        root.addStretch(1)

        # 5. Initialize magnifier host
        self.magnifier_host = MagnifierHost(
            magnifier_view=self.magnifier_view,
            embedded_layout=self.magnifier_container.layout(),
            parent=self,
        )

        self._probe = PixelProbe()
        self._live_probe = PixelProbe()
        self._view_state: dict[str, object] = {}
        self._magnifier_enabled = False
        self.retranslate_ui()
        self.set_probe(self._probe)
        self.set_live_probe(self._live_probe)
        self._refresh_pixel_info_scroll()

    def retranslate_ui(self) -> None:
        self.pixel_group.setTitle(self.tr("Пиксель"))
        self.view_group.setTitle(self.tr("Просмотр"))
        self.grid_button.setText("")
        self.grid_button.setToolTip(self.tr("Показать или скрыть пиксельную сетку"))
        self.grid_button.setAccessibleName(self.tr("Пиксельная сетка"))
        self.navigator_button.setText("")
        self.navigator_button.setToolTip(self.tr("Показать или скрыть миникарту"))
        self.navigator_button.setAccessibleName(self.tr("Миникарта изображения"))
        self.layers_widget.retranslate_ui()
        if self._view_state:
            self.set_view_state(self._view_state)

        self.hdr_param.setText(self.tr("Параметр"))
        self.hdr_live.setText(self.tr("Под курсором"))
        self.hdr_stable.setText(self.tr("После 0.5с"))
        self.lbl_coord.setText(self.tr("Координаты:"))
        self.lbl_color.setText(self.tr("Цвет:"))
        self.lbl_source.setText(self.tr("Источник:"))
        for key, button in self._stable_copy_buttons.items():
            if key == "all":
                button.setToolTip(self.tr("Копировать все стабильные значения"))
            else:
                button.setToolTip(self.tr("Копировать это стабильное значение"))

    def set_navigator_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.navigator_button.isChecked() == enabled:
            return
        self.navigator_button.blockSignals(True)
        self.navigator_button.setChecked(enabled)
        self.navigator_button.blockSignals(False)

    def set_source(self, source: CanvasImageSource | None) -> None:
        canvas_logger.info(
            "Canvas inspection source changed: available=%s size=%sx%s "
            "source_ref=%s frame_ref=%s",
            source is not None,
            source.width if source is not None else 0,
            source.height if source is not None else 0,
            source.source_ref if source is not None else "",
            source.frame_ref if source is not None else "",
        )
        self.magnifier_view.set_source(source)

    def set_magnifier_visible(self, visible: bool) -> None:
        visible = bool(visible)
        self._magnifier_enabled = visible
        if hasattr(self, "magnifier_host"):
            self.magnifier_host.set_visible(visible)
        else:
            self.magnifier_container.setVisible(visible)

    def is_magnifier_enabled(self) -> bool:
        return bool(self._magnifier_enabled)

    def set_probe(self, probe: PixelProbe) -> None:
        self._probe = probe
        self._apply_live_probe_to_magnifier(probe)
        self._update_stable_display(probe)

    def set_live_probe(self, probe: PixelProbe) -> None:
        self._live_probe = probe
        self._apply_live_probe_to_magnifier(probe)
        self._update_live_display(probe)

    def _apply_live_probe_to_magnifier(self, probe: PixelProbe) -> None:
        self.magnifier_view.set_probe(probe)

        if hasattr(self, "magnifier_host") and self.magnifier_host.is_follow_cursor:
            if probe.inside_image and self.is_magnifier_enabled():
                from PySide6.QtGui import QCursor
                self.magnifier_host.update_position(QCursor.pos())
                floating = self.magnifier_host._floating_window
                if floating and not floating.isVisible():
                    floating.show()
            else:
                floating = self.magnifier_host._floating_window
                if floating and floating.isVisible():
                    floating.hide()

    def _make_copy_button(self, key: str) -> QToolButton:
        button = QToolButton(self.pixel_group)
        button.setIcon(load_icon("action_copy.svg"))
        button.setIconSize(QSize(14, 14))
        button.setAutoRaise(True)
        button.setFixedSize(
            CopyableStableValueCell.COPY_BUTTON_SIZE,
            CopyableStableValueCell.COPY_BUTTON_SIZE,
        )
        button.clicked.connect(lambda _checked=False, k=key: self._copy_stable_value(k))
        self._stable_copy_buttons[key] = button
        return button

    def _copyable_stable_row(
        self,
        value_widget: QWidget,
        key: str,
    ) -> CopyableStableValueCell:
        row = CopyableStableValueCell(
            value_widget=value_widget,
            copy_button=self._make_copy_button(key),
            parent=self.pixel_group,
        )
        self._stable_value_cells.append(row)
        return row

    @staticmethod
    def _configure_value_label(label: QLabel) -> None:
        label.setWordWrap(False)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        label.setSizePolicy(
            QSizePolicy.Policy.Minimum,
            QSizePolicy.Policy.Fixed,
        )

    def _update_live_display(self, probe: PixelProbe) -> None:
        if probe.error_code == "source_image_missing":
            self.coordinate_value.setText(self.tr("Нет изображения"))
            self.rgb_value.setText("—")
            self.hsv_value.setText("—")
            self.source_value.setText("—")
            self._set_swatch_color(self.swatch, None)
            return
        if probe.error_code:
            self.coordinate_value.setText(self.tr("Ошибка"))
            self.coordinate_value.setToolTip(probe.error_message)
            self.rgb_value.setText("—")
            self.hsv_value.setText("—")
            self.source_value.setText(probe.source_ref or "—")
            self._set_swatch_color(self.swatch, None)
            return
        self.coordinate_value.setToolTip("")
        if not probe.inside_image or probe.rgba is None:
            self.coordinate_value.setText("x —  y —")
            self.rgb_value.setText("—")
            self.hsv_value.setText("—")
            self.source_value.setText(probe.source_ref or "SRC")
            self._set_swatch_color(self.swatch, None)
            return
        r, g, b, alpha = probe.rgba
        hue, saturation, value = probe.hsv_degrees or (0, 0, 0)
        self.coordinate_value.setText(f"{probe.x},{probe.y}")
        self.rgb_value.setText(probe.hex_color)
        self.rgb_value.setToolTip(f"{r}, {g}, {b}, A {alpha}\n{probe.hex_color}")
        self.hsv_value.setText(f"{hue}° {saturation}% {value}%")
        self.source_value.setToolTip(probe.source_ref or "SRC")
        self._set_swatch_color(self.swatch, (r, g, b))

    def _update_stable_display(self, probe: PixelProbe | None) -> None:
        self._set_stable_copy_enabled(
            bool(probe and probe.inside_image and probe.rgba is not None and not probe.error_code)
        )
        if probe is None:
            self.stable_coordinate_value.setText("—")
            self.stable_rgb_value.setText("—")
            self.stable_hsv_value.setText("—")
            self.stable_source_value.setText("—")
            self._set_swatch_color(self.stable_swatch, None)
            self._refresh_stable_value_cells()
            return
        if probe.error_code:
            self.stable_coordinate_value.setText(self.tr("Ошибка"))
            self.stable_coordinate_value.setToolTip(probe.error_message)
            self.stable_rgb_value.setText("—")
            self.stable_hsv_value.setText("—")
            self.stable_source_value.setText(probe.source_ref or "—")
            self._set_swatch_color(self.stable_swatch, None)
            self._refresh_stable_value_cells()
            return
        self.stable_coordinate_value.setToolTip("")
        if not probe.inside_image or probe.rgba is None:
            self.stable_coordinate_value.setText("x —  y —")
            self.stable_rgb_value.setText("—")
            self.stable_hsv_value.setText("—")
            self.stable_source_value.setText(probe.source_ref or "SRC")
            self._set_swatch_color(self.stable_swatch, None)
            self._refresh_stable_value_cells()
            return
        r, g, b, alpha = probe.rgba
        hue, saturation, value = probe.hsv_degrees or (0, 0, 0)
        self.stable_coordinate_value.setText(f"x {probe.x}  y {probe.y}")
        self.stable_rgb_value.setText(f"{r}, {g}, {b}, A {alpha}  {probe.hex_color}")
        self.stable_hsv_value.setText(f"{hue}°, {saturation}%, {value}%")
        self.stable_source_value.setText(probe.source_ref or "SRC")
        self._set_swatch_color(self.stable_swatch, (r, g, b))
        self._refresh_stable_value_cells()

    def _refresh_stable_value_cells(self) -> None:
        for cell in self._stable_value_cells:
            cell.refresh_content_width()
            cell._position_copy_button()
        self._refresh_pixel_info_scroll()

    def _position_stable_copy_buttons(self) -> None:
        for cell in self._stable_value_cells:
            cell._position_copy_button()

    def _refresh_pixel_info_scroll(self) -> None:
        if not hasattr(self, "pixel_info_content"):
            return
        content_size = self.pixel_layout.sizeHint()
        viewport_size = self.pixel_info_scroll.viewport().size()
        width = max(content_size.width(), viewport_size.width())
        height = max(content_size.height(), 1)
        target_size = QSize(width, height)
        if self.pixel_info_content.minimumSize() != target_size:
            self.pixel_info_content.setMinimumSize(target_size)
        if self.pixel_info_content.size() != target_size:
            self.pixel_info_content.resize(target_size)
        scroll_bar = self.pixel_info_scroll.horizontalScrollBar()
        scroll_bar.setPageStep(max(1, viewport_size.width()))
        scroll_bar.setRange(0, max(0, width - viewport_size.width()))
        self._position_stable_copy_buttons()

    def eventFilter(self, watched, event) -> bool:
        if (
            watched is getattr(self.pixel_info_scroll, "viewport", lambda: None)()
            and event.type() == QEvent.Type.Resize
        ):
            self._position_stable_copy_buttons()
        return super().eventFilter(watched, event)

    def _set_stable_copy_enabled(self, enabled: bool) -> None:
        for button in self._stable_copy_buttons.values():
            button.setEnabled(enabled)

    def _copy_stable_value(self, key: str) -> None:
        text = self._stable_copy_text(key)
        if not text:
            logger.error("Cannot copy stable pixel value '%s': no stable pixel", key)
            return
        app = QApplication.instance()
        if app is None:
            logger.error("Cannot copy stable pixel value '%s': QApplication is missing", key)
            return
        app.clipboard().setText(text)

    def _stable_copy_text(self, key: str) -> str:
        probe = self._probe
        if not probe.inside_image or probe.rgba is None or probe.error_code:
            return ""
        r, g, b, alpha = probe.rgba
        hue, saturation, value = probe.hsv_degrees or (0, 0, 0)
        values = {
            "coord": f"x {probe.x}  y {probe.y}",
            "color": probe.hex_color,
            "rgb": f"{r}, {g}, {b}, A {alpha}\n{probe.hex_color}",
            "hsv": f"{hue}°, {saturation}%, {value}%",
            "source": probe.source_ref or "SRC",
        }
        if key == "all":
            return "\n".join(
                (
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Координаты: {coord}",
                    ).format(coord=values['coord']),
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Цвет: {color}",
                    ).format(color=values['color']),
                    f"RGB / HEX: {values['rgb']}",
                    f"HSV: {values['hsv']}",
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Источник: {source}",
                    ).format(source=values['source']),
                )
            )
        return values.get(key, "")

    @staticmethod
    def _compact_source_ref(source_ref: str) -> str:
        source = str(source_ref or "SRC")
        source = source.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
        return source or "SRC"

    def _set_swatch(self, rgb: tuple[int, int, int] | None) -> None:
        self._set_swatch_color(self.swatch, rgb)

    def _set_swatch_color(self, swatch_widget: QLabel, rgb: tuple[int, int, int] | None) -> None:
        background = "transparent"
        if rgb is not None:
            background = f"rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"
        swatch_widget.setStyleSheet(
            "QLabel { border: 1px solid palette(mid); "
            f"background-color: {background}; }}"
        )

    def set_view_state(self, state: object) -> None:
        if not isinstance(state, dict):
            return
        self._view_state = dict(state)
        scale = float(state["scale"])
        self.magnifier_view.set_canvas_scale(scale)
        interpolation_code = str(
            state.get("interpolation", "nearest") or "nearest"
        )
        interpolation = self._interpolation_text(interpolation_code)
        grid_enabled = bool(state.get("grid_enabled", False))
        lut_active = bool(state.get("display_transform_active", False))
        lut_suffix = " · LUT" if lut_active else ""
        self.view_state_label.setText(
            f"{int(round(scale * 100.0))}% · {interpolation}{lut_suffix}"
        )
        if self.grid_button.isChecked() != grid_enabled:
            self.grid_button.blockSignals(True)
            self.grid_button.setChecked(grid_enabled)
            self.grid_button.blockSignals(False)

    def _interpolation_text(self, interpolation: str) -> str:
        if interpolation == "nearest":
            return self.tr("ближайший")
        if interpolation == "linear":
            return self.tr("линейный")
        return interpolation

    def clear_pin(self) -> None:
        logger.warning(
            "ImageInspectionPanel.clear_pin called after Pin UI removal; "
            "stable pixel is controlled by hover delay."
        )



    def cleanup(self) -> None:
        if hasattr(self, "magnifier_host"):
            self.magnifier_host.cleanup()
