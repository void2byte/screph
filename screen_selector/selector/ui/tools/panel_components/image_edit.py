"""Collapsible "Image" block of the tools panel.

The block projects :class:`ImageEditController`; the draft, its history and
the Canvas tool belong to the controller. The block is collapsed by default
and sits between the tools and actions groups.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.image_edit import (
    AutoContrast,
    BrightnessContrast,
    Equalize,
    FillRect,
    Flatten,
    Flip,
    Gamma,
    Grayscale,
    ImageEditError,
    Invert,
    Opacity,
    Pad,
    Pixelate,
    RegionAlpha,
    Resize,
    Rotate,
    Threshold,
)
from ui_common.compact_icons import set_compact_icon

if TYPE_CHECKING:
    from screen_selector.selector.application.image_edit_controller import (
        ImageEditController,
    )
    from ..panel import ToolsPanel

# (section, ((operation key, glyph), ...)); order is the visual order.
SECTIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("area", (
        ("select", "select-area"), ("object", "object-frame"),
        ("crop", "crop"), ("trim", "trim"),
    )),
    ("geometry", (
        ("rotate_left", "rotate-left"), ("rotate_right", "rotate-right"),
        ("flip_h", "flip-horizontal"), ("flip_v", "flip-vertical"),
        ("resize", "resize"), ("pad", "pad"),
    )),
    ("alpha", (
        ("opacity", "opacity"), ("color_alpha", "pipette"),
        ("alpha_outside", "alpha-outside"), ("alpha_inside", "alpha-inside"),
        ("flatten", "flatten"),
    )),
    ("tone", (
        ("brightness", "brightness"), ("gamma", "gamma"),
        ("auto_contrast", "auto-contrast"), ("equalize", "equalize"),
        ("grayscale", "grayscale"), ("invert", "invert"), ("threshold", "threshold"),
    )),
    ("redact", (("pixelate", "pixelate"), ("fill", "fill-rect"))),
)
RECT_OPERATIONS = frozenset({"crop", "alpha_outside", "alpha_inside", "pixelate", "fill"})


@dataclass(frozen=True)
class _ParamSpec:
    key: str
    minimum: float
    maximum: float
    default: float
    decimals: int = 0
    suffix: str = ""


PARAMS: dict[str, tuple[_ParamSpec, ...]] = {
    "opacity": (_ParamSpec("percent", 0, 100, 50, suffix=" %"),),
    "brightness": (_ParamSpec("brightness", -100, 100, 0), _ParamSpec("contrast", -100, 100, 0)),
    "gamma": (_ParamSpec("gamma", 0.1, 5.0, 1.0, decimals=2),),
    "threshold": (_ParamSpec("level", 0, 255, 128),),
    "resize": (_ParamSpec("percent", 1, 800, 50, suffix=" %"),),
    "pad": (_ParamSpec("margin", 0, 2000, 16, suffix=" px"),),
    "color_alpha": (_ParamSpec("tolerance", 0, 128, 16),),
    "pixelate": (_ParamSpec("block", 2, 64, 12, suffix=" px"),),
}


class _ParamRow:
    """Caption, slider and spin box editing one value."""

    def __init__(self, parent: QWidget, layout: QVBoxLayout, on_change) -> None:
        self.spec: _ParamSpec | None = None
        self.caption = QLabel(parent)
        self.caption.setWordWrap(True)
        self.slider = QSlider(Qt.Orientation.Horizontal, parent)
        self.slider.setMinimumWidth(40)
        self.spin = QDoubleSpinBox(parent)
        self.spin.setFixedWidth(58)
        self.spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.slider, 1)
        row.addWidget(self.spin)
        layout.addWidget(self.caption)
        layout.addLayout(row)
        self.slider.valueChanged.connect(self._slider_changed)
        self.spin.valueChanged.connect(self._spin_changed)
        self._on_change = on_change
        self.set_visible(False)

    def _scale(self) -> float:
        return float(10 ** (self.spec.decimals if self.spec else 0))

    def configure(self, spec: _ParamSpec | None) -> None:
        self.spec = spec
        self.set_visible(spec is not None)
        if spec is None:
            return
        scale = self._scale()
        with QSignalBlocker(self.slider), QSignalBlocker(self.spin):
            self.slider.setRange(int(round(spec.minimum * scale)), int(round(spec.maximum * scale)))
            self.slider.setValue(int(round(spec.default * scale)))
            self.spin.setDecimals(spec.decimals)
            self.spin.setRange(spec.minimum, spec.maximum)
            self.spin.setSingleStep(1.0 / scale)
            self.spin.setSuffix(spec.suffix)
            self.spin.setValue(spec.default)

    def value(self) -> float:
        return float(self.spin.value())

    def set_visible(self, visible: bool) -> None:
        for widget in (self.caption, self.slider, self.spin):
            widget.setVisible(visible)

    def _slider_changed(self, value: int) -> None:
        with QSignalBlocker(self.spin):
            self.spin.setValue(value / self._scale())
        self._on_change()

    def _spin_changed(self, value: float) -> None:
        with QSignalBlocker(self.slider):
            self.slider.setValue(int(round(value * self._scale())))
        self._on_change()


class ImageEditBlock(QGroupBox):
    """Collapsed-by-default projection of the source-image edit draft."""

    PENDING_DELAY_MS = 60

    def __init__(self, panel: "ToolsPanel") -> None:
        super().__init__(panel)
        self.setObjectName("ToolsPanelImageEdit")
        self._panel = panel
        self._controller: ImageEditController | None = None
        self._canvas = None
        self._param_kind = ""
        self._last_color: tuple[int, int, int] | None = None
        self._buttons: dict[str, QToolButton] = {}
        self._captions: dict[str, QLabel] = {}
        self._pending_timer = QTimer(self)
        self._pending_timer.setSingleShot(True)
        self._pending_timer.setInterval(self.PENDING_DELAY_MS)
        self._pending_timer.timeout.connect(self._update_pending)

        layout = QVBoxLayout(self)
        margin = panel.GROUP_MARGIN
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(panel.GROUP_SPACING)

        self.toggle = QToolButton(self)
        self.toggle.setObjectName("ToolsPanelImageEditToggle")
        self.toggle.setCheckable(True)
        self.toggle.setChecked(False)
        self.toggle.setFixedSize(panel.BTN_WIDTH_L, panel.BTN_HEIGHT)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setAutoRaise(True)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.setStyleSheet("QToolButton { font-weight: bold; text-align: left; }")
        self.toggle.toggled.connect(self.set_expanded)
        layout.addWidget(self.toggle)

        self.body = QWidget(self)
        self.body.setObjectName("ToolsPanelImageEditBody")
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(4)
        layout.addWidget(self.body)

        self.status_label = QLabel(self.body)
        self.status_label.setObjectName("ToolsPanelImageEditStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setFixedWidth(panel.BTN_WIDTH_L)
        self.status_label.setStyleSheet("color: palette(mid);")
        body.addWidget(self.status_label)

        columns = max(1, (panel.BTN_WIDTH_L + 4) // (panel.BTN_WIDTH_S + 4))
        for section, operations in SECTIONS:
            caption = QLabel(self.body)
            caption.setObjectName(f"ToolsPanelImageEditSection_{section}")
            caption.setStyleSheet("color: palette(mid); font-size: 8pt;")
            # A long translation wraps inside the fixed column, never widens it.
            caption.setWordWrap(True)
            caption.setFixedWidth(panel.BTN_WIDTH_L)
            self._captions[section] = caption
            body.addWidget(caption)
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(4)
            grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            body.addLayout(grid)
            for index, (key, glyph) in enumerate(operations):
                button = self._tool_button(f"ToolsPanelImageEdit_{key}", glyph)
                button.setCheckable(key in {"select", "color_alpha"} or key in PARAMS)
                button.clicked.connect(lambda _checked=False, op=key: self._on_operation(op))
                self._buttons[key] = button
                row, column = divmod(index, columns)
                grid.addWidget(button, row, column)

        self.params = QWidget(self.body)
        self.params.setObjectName("ToolsPanelImageEditParams")
        self.params.setFixedWidth(panel.BTN_WIDTH_L)
        params = QVBoxLayout(self.params)
        params.setContentsMargins(0, 4, 0, 0)
        params.setSpacing(2)
        self.params_title = QLabel(self.params)
        self.params_title.setStyleSheet("font-weight: bold;")
        self.params_title.setWordWrap(True)
        self.params_title.setFixedWidth(panel.BTN_WIDTH_L)
        params.addWidget(self.params_title)
        self._rows = [_ParamRow(self.params, params, self._schedule_pending) for _ in range(2)]
        self.interpolation = QComboBox(self.params)
        self.interpolation.setObjectName("ToolsPanelImageEditInterpolation")
        self.interpolation.addItem("", "nearest")
        self.interpolation.addItem("", "smooth")
        self.interpolation.setFixedWidth(panel.BTN_WIDTH_L)
        self.interpolation.currentIndexChanged.connect(self._schedule_pending)
        params.addWidget(self.interpolation)
        color_row = QHBoxLayout()
        color_row.setContentsMargins(0, 0, 0, 0)
        color_row.setSpacing(4)
        self.color_swatch = QLabel(self.params)
        self.color_swatch.setObjectName("ToolsPanelImageEditColor")
        self.color_swatch.setFixedSize(panel.BTN_WIDTH_S, panel.BTN_HEIGHT)
        self.pick_button = self._tool_button("ToolsPanelImageEditPick", "pipette")
        self.pick_button.setCheckable(True)
        self.pick_button.clicked.connect(self._toggle_pick)
        self.background_button = self._tool_button("ToolsPanelImageEditBackground", "target")
        self.background_button.clicked.connect(self._guess_background)
        color_row.addWidget(self.color_swatch)
        color_row.addWidget(self.pick_button)
        color_row.addWidget(self.background_button)
        color_row.addStretch(1)
        self.color_widgets = (self.color_swatch, self.pick_button, self.background_button)
        params.addLayout(color_row)
        self.square_button = panel._create_button(on_click=self._pad_square)
        self.square_button.setObjectName("ToolsPanelImageEditSquare")
        params.addWidget(self.square_button)
        confirm_row = QHBoxLayout()
        confirm_row.setContentsMargins(0, 0, 0, 0)
        confirm_row.setSpacing(4)
        self.confirm_button = panel._create_button(
            text="✓", width=panel.BTN_WIDTH_M, align_left=False, on_click=self._confirm_params
        )
        self.confirm_button.setObjectName("ToolsPanelImageEditConfirm")
        self.discard_button = panel._create_button(
            text="×", width=panel.BTN_WIDTH_M, align_left=False, on_click=self._discard_params
        )
        self.discard_button.setObjectName("ToolsPanelImageEditDiscard")
        confirm_row.addWidget(self.confirm_button)
        confirm_row.addWidget(self.discard_button)
        confirm_row.addStretch(1)
        params.addLayout(confirm_row)
        self.params.setVisible(False)
        body.addWidget(self.params)

        history = QHBoxLayout()
        history.setContentsMargins(0, 4, 0, 0)
        history.setSpacing(4)
        self.undo_button = self._tool_button("ToolsPanelImageEditUndo", "undo")
        self.redo_button = self._tool_button("ToolsPanelImageEditRedo", "redo")
        self.reset_button = self._tool_button("ToolsPanelImageEditReset", "reset")
        self.save_file_button = self._tool_button("ToolsPanelImageEditSaveFile", "download")
        self.undo_button.clicked.connect(lambda: self._call("undo"))
        self.redo_button.clicked.connect(lambda: self._call("redo"))
        self.reset_button.clicked.connect(lambda: self._call("reset"))
        self.save_file_button.clicked.connect(self._save_to_file)
        for button in (self.undo_button, self.redo_button, self.reset_button, self.save_file_button):
            history.addWidget(button)
        history.addStretch(1)
        body.addLayout(history)

        self.commit_button = panel._create_button(on_click=self._commit)
        self.commit_button.setObjectName("ToolsPanelImageEditCommit")
        body.addWidget(self.commit_button)
        self.cancel_button = panel._create_button(on_click=lambda: self._call("cancel"))
        self.cancel_button.setObjectName("ToolsPanelImageEditCancel")
        body.addWidget(self.cancel_button)

        self.body.setVisible(False)
        self.retranslate_ui()
        self.refresh()

    # -- composition ---------------------------------------------------------------

    def _tool_button(self, name: str, glyph: str) -> QToolButton:
        panel = self._panel
        button = QToolButton(self.body)
        button.setObjectName(name)
        button.setFixedSize(panel.BTN_WIDTH_S, panel.BTN_HEIGHT)
        button.setAutoRaise(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setProperty("imageEditGlyph", glyph)
        button.setStyleSheet(
            "QToolButton { border:1px solid palette(mid); border-radius:4px; }"
            "QToolButton:hover { background:palette(alternate-base); }"
            "QToolButton:checked { border-color:palette(highlight);"
            " background:palette(alternate-base); }"
        )
        return button

    def bind(self, controller: "ImageEditController", canvas=None) -> None:
        if self._controller is not None:
            self._controller.state_changed.disconnect(self.refresh)
        self._controller = controller
        self._canvas = canvas
        controller.state_changed.connect(self.refresh)
        signal = getattr(canvas, "source_image_changed", None)
        if signal is not None:
            signal.connect(lambda _source: self.refresh())
        self.refresh()

    @property
    def expanded(self) -> bool:
        return self.toggle.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.body.setVisible(expanded)
        self._refresh_panel_size()

    def _refresh_panel_size(self) -> None:
        # The scrolled panel takes its minimum height from the layout; hidden
        # sections must not keep their cached height.
        self.body.layout().invalidate()
        self.layout().invalidate()
        # The parent layout caches this widget's hint until updateGeometry.
        self.updateGeometry()
        self._panel.layout.invalidate()
        self._panel.refresh_scroll_content_size()

    # -- operations ----------------------------------------------------------------

    def _call(self, name: str) -> None:
        controller = self._controller
        if controller is None:
            return
        if name in {"undo", "redo", "reset", "cancel"}:
            self._close_params()
        getattr(controller, name)()

    def _on_operation(self, key: str) -> None:
        controller = self._controller
        if controller is None:
            self.refresh()
            return
        if key in PARAMS:
            if self._param_kind == key:
                self._discard_params()
                return
            self._settle_params()
            if key == "pixelate" and controller.require_rect() is None:
                self.refresh()
                return
            if not controller.ensure_session():
                self.refresh()
                return
            self._open_params(key)
            return
        self._settle_params()
        if key == "select":
            mode = "rect" if controller.tool_mode != "rect" else ""
            controller.set_tool_mode(mode)
            return
        if key == "object":
            controller.use_selected_object_rect()
        elif key == "crop":
            controller.crop_to_rect()
        elif key == "trim":
            controller.trim()
        elif key in {"alpha_outside", "alpha_inside", "fill"}:
            rect = controller.require_rect()
            if rect is not None:
                if key == "fill":
                    controller.apply(FillRect(rect))
                else:
                    keep = "inside" if key == "alpha_outside" else "outside"
                    controller.apply(RegionAlpha(rect, keep=keep))
        else:
            operation = {
                "rotate_left": lambda: Rotate(3),
                "rotate_right": lambda: Rotate(1),
                "flip_h": lambda: Flip("horizontal"),
                "flip_v": lambda: Flip("vertical"),
                "flatten": lambda: Flatten(),
                "auto_contrast": lambda: AutoContrast(),
                "equalize": lambda: Equalize(),
                "grayscale": lambda: Grayscale(),
                "invert": lambda: Invert(),
            }[key]()
            controller.apply(operation)
        self.refresh()

    def _open_params(self, kind: str) -> None:
        self._param_kind = kind
        specs = PARAMS[kind]
        for row, spec in zip(self._rows, specs + (None,) * (len(self._rows) - len(specs))):
            row.configure(spec)
        self.interpolation.setVisible(kind == "resize")
        for widget in self.color_widgets:
            widget.setVisible(kind == "color_alpha")
        self.square_button.setVisible(kind == "pad")
        self.params.setVisible(True)
        self.retranslate_ui()
        self._update_pending()
        self.refresh()

    def _close_params(self) -> None:
        self._pending_timer.stop()
        if self._controller is not None and self._controller.tool_mode == "pick":
            self._controller.set_tool_mode("")
        self._param_kind = ""
        self.params.setVisible(False)
        self.refresh()

    def _settle_params(self) -> None:
        """Keep the previewed step when the user moves on to another one."""
        if not self._param_kind:
            return
        self._pending_timer.stop()
        self._update_pending()
        if self._controller is not None:
            self._controller.confirm_pending()
        self._close_params()

    def _confirm_params(self) -> None:
        self._settle_params()

    def _discard_params(self) -> None:
        if self._controller is not None:
            self._controller.discard_pending()
        self._close_params()

    def _schedule_pending(self, *_args) -> None:
        if self._param_kind:
            self._pending_timer.start()

    def _pending_operation(self):
        controller = self._controller
        kind = self._param_kind
        first = self._rows[0].value()
        second = self._rows[1].value()
        if kind == "opacity":
            return Opacity(int(first))
        if kind == "brightness":
            return BrightnessContrast(int(first), int(second))
        if kind == "gamma":
            return Gamma(first)
        if kind == "threshold":
            return Threshold(int(first))
        if kind == "resize":
            return Resize(first, str(self.interpolation.currentData() or "nearest"))
        if kind == "pad":
            margin = int(first)
            return Pad(margin, margin, margin, margin) if margin else None
        if kind == "color_alpha":
            return controller.color_to_alpha_operation(int(first))
        if kind == "pixelate":
            rect = controller.session.rect if controller.session is not None else None
            return None if rect is None else Pixelate(rect, int(first))
        return None

    def _update_pending(self) -> None:
        controller = self._controller
        if controller is None or not self._param_kind:
            return
        try:
            operation = self._pending_operation()
        except ImageEditError:
            operation = None
        controller.set_pending(operation)

    def _toggle_pick(self) -> None:
        controller = self._controller
        if controller is not None:
            controller.set_tool_mode("pick" if controller.tool_mode != "pick" else "")

    def _guess_background(self) -> None:
        if self._controller is not None and self._controller.guess_background_color() is not None:
            self._schedule_pending()

    def _pad_square(self) -> None:
        controller = self._controller
        if controller is None:
            return
        controller.discard_pending()
        self._close_params()
        controller.pad_to_square()

    def _commit(self) -> None:
        self._settle_params()
        if self._controller is not None:
            self._controller.commit_to_timeline()

    def _save_to_file(self) -> None:
        controller = self._controller
        if controller is None or not controller.active:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Сохранить изображение"),
            "edited.png",
            self.tr("Изображение PNG (*.png)"),
        )
        if path:
            if not path.lower().endswith(".png"):
                path += ".png"
            controller.save_to_file(path)

    # -- projection ------------------------------------------------------------------

    def refresh(self) -> None:
        controller = self._controller
        summary = controller.summary() if controller is not None else {"active": False}
        active = bool(summary.get("active"))
        has_source = bool(controller is not None and (active or controller.has_source()))
        if not active and self._param_kind:
            self._pending_timer.stop()
            self._param_kind = ""
            self.params.setVisible(False)
        has_rect = active and summary.get("rect") is not None
        for key, button in self._buttons.items():
            enabled = has_source and (key not in RECT_OPERATIONS or has_rect)
            if key == "pixelate" and self._param_kind == "pixelate":
                enabled = True
            button.setEnabled(enabled)
            with QSignalBlocker(button):
                if key == "select":
                    button.setChecked(controller is not None and controller.tool_mode == "rect")
                elif key in PARAMS or key == "color_alpha":
                    button.setChecked(self._param_kind == key)
        if controller is not None:
            with QSignalBlocker(self.pick_button):
                self.pick_button.setChecked(controller.tool_mode == "pick")
            color = controller.picked_color
            self.color_swatch.setStyleSheet(
                "border:1px solid palette(mid); border-radius:4px;"
                + (f" background: rgb{tuple(color)};" if color else "")
            )
            if self._param_kind == "color_alpha" and color != self._last_color:
                self._last_color = color
                self._schedule_pending()
        self.undo_button.setEnabled(active and bool(summary.get("can_undo")))
        self.redo_button.setEnabled(active and bool(summary.get("can_redo")))
        self.reset_button.setEnabled(active and bool(summary.get("modified")))
        self.save_file_button.setEnabled(active)
        deciding = bool(summary.get("decision_pending"))
        self.commit_button.setEnabled(active and bool(summary.get("modified")) and not deciding)
        self.cancel_button.setEnabled(active and not deciding)
        self.commit_button.setVisible(active)
        self.cancel_button.setVisible(active)
        self._refresh_texts(summary, has_source)
        self._refresh_panel_size()

    def _refresh_texts(self, summary: dict, has_source: bool) -> None:
        title = self.tr("Изображение")
        if summary.get("active"):
            title = self.tr("Изображение ●")
        self.toggle.setText(title)
        self.toggle.setAccessibleName(self.tr("Правка исходного изображения"))
        if not has_source:
            status = self.tr("Нет изображения для правки.")
        elif not summary.get("active"):
            status = self.tr("Правка не меняет исходный кадр: результат станет новым кадром или файлом.")
        else:
            width, height = summary["size"]
            status = self.tr("Черновик: шагов {steps} · {width}×{height}").format(
                steps=summary["steps"], width=width, height=height
            )
            rect = summary.get("rect")
            if rect is not None:
                status += "\n" + self.tr("Область {width}×{height}").format(width=rect.w, height=rect.h)
        self.status_label.setText(status)

    def retranslate_ui(self) -> None:
        self.setTitle("")
        self.setToolTip(self.tr(
            "Правка исходного изображения Canvas: обрезка, поворот, прозрачность, "
            "тон и скрытие данных. Изменения видны как черновик поверх Canvas; "
            "исходный кадр и его разметка не меняются. «Новым кадром» добавляет "
            "результат в конец таймлайна, «В файл» сохраняет PNG."
        ))
        self.toggle.setToolTip(self.tr("Показать или скрыть инструменты правки изображения"))
        captions = {
            "area": self.tr("Область"),
            "geometry": self.tr("Геометрия"),
            "alpha": self.tr("Прозрачность"),
            "tone": self.tr("Цвет и контраст"),
            "redact": self.tr("Скрыть данные"),
        }
        for section, caption in self._captions.items():
            caption.setText(captions[section])
        texts = {
            "select": (self.tr("Выделить область"), self.tr("Протяните рамку на изображении. Её используют обрезка, прозрачность и скрытие данных.")),
            "object": (self.tr("Рамка объекта"), self.tr("Взять область выбранного на Canvas объекта.")),
            "crop": (self.tr("Обрезать по области"), self.tr("Оставить только выделенную область.")),
            "trim": (self.tr("Обрезать поля"), self.tr("Убрать однотонные или прозрачные поля по краям.")),
            "rotate_left": (self.tr("Повернуть влево"), self.tr("Поворот на 90° против часовой стрелки.")),
            "rotate_right": (self.tr("Повернуть вправо"), self.tr("Поворот на 90° по часовой стрелке.")),
            "flip_h": (self.tr("Отразить по горизонтали"), self.tr("Зеркально слева направо.")),
            "flip_v": (self.tr("Отразить по вертикали"), self.tr("Зеркально сверху вниз.")),
            "resize": (self.tr("Масштаб…"), self.tr("Изменить размер в процентах. «Чёткое» сохраняет пиксели интерфейса для поиска по шаблону.")),
            "pad": (self.tr("Поля…"), self.tr("Добавить прозрачные поля или дополнить до квадрата (letterbox).")),
            "opacity": (self.tr("Непрозрачность…"), self.tr("Общая прозрачность изображения.")),
            "color_alpha": (self.tr("Цвет в прозрачность…"), self.tr("Сделать фон выбранного цвета прозрачным: маска для поиска по шаблону.")),
            "alpha_outside": (self.tr("Прозрачно вне области"), self.tr("Оставить видимой только выделенную область, остальное — прозрачное.")),
            "alpha_inside": (self.tr("Прозрачно в области"), self.tr("Сделать выделенную область прозрачной (исключить из сравнения).")),
            "flatten": (self.tr("Убрать прозрачность"), self.tr("Наложить изображение на белый фон.")),
            "brightness": (self.tr("Яркость и контраст…"), self.tr("Ручная настройка яркости и контраста.")),
            "gamma": (self.tr("Гамма…"), self.tr("Осветлить или затемнить средние тона.")),
            "auto_contrast": (self.tr("Автоконтраст"), self.tr("Растянуть диапазон яркости, отбросив 0,5 % крайних значений.")),
            "equalize": (self.tr("Выравнивание гистограммы"), self.tr("Адаптивное выравнивание (CLAHE) для тёмных и неконтрастных кадров.")),
            "grayscale": (self.tr("Оттенки серого"), self.tr("Убрать цвет, чтобы распознавание не зависело от него.")),
            "invert": (self.tr("Инвертировать"), self.tr("Негатив: светлый текст на тёмном фоне и наоборот.")),
            "threshold": (self.tr("Порог…"), self.tr("Чёрно-белое изображение по порогу яркости: подготовка к OCR и маскам.")),
            "pixelate": (self.tr("Пикселизировать область…"), self.tr("Скрыть данные в области крупными блоками. Надёжнее размытия.")),
            "fill": (self.tr("Закрасить область"), self.tr("Залить выделенную область чёрным.")),
        }
        for key, button in self._buttons.items():
            label, description = texts[key]
            set_compact_icon(button, label, glyph=button.property("imageEditGlyph"), tooltip=description)
        for button, label, description in (
            (self.undo_button, self.tr("Отменить шаг"), self.tr("Отменить последний шаг правки.")),
            (self.redo_button, self.tr("Повторить шаг"), self.tr("Вернуть отменённый шаг.")),
            (self.reset_button, self.tr("Сбросить шаги"), self.tr("Вернуться к исходному изображению, не закрывая правку.")),
            (self.save_file_button, self.tr("В файл…"), self.tr("Сохранить результат как PNG с прозрачностью.")),
            (self.pick_button, self.tr("Пипетка"), self.tr("Щёлкните по изображению, чтобы выбрать цвет.")),
            (self.background_button, self.tr("Цвет фона"), self.tr("Взять самый частый цвет по краям изображения.")),
        ):
            set_compact_icon(button, label, glyph=button.property("imageEditGlyph"), tooltip=description)
        self.commit_button.setText(self.tr("Новым кадром"))
        self.commit_button.setToolTip(self.tr(
            "Добавить результат новым кадром в конец таймлайна и показать его. "
            "Исходный кадр и его разметка не меняются."
        ))
        self.cancel_button.setText(self.tr("Отменить правку"))
        self.cancel_button.setToolTip(self.tr("Закрыть черновик без изменений."))
        self.square_button.setText(self.tr("До квадрата"))
        self.square_button.setToolTip(self.tr("Дополнить прозрачными полями до квадрата."))
        self.confirm_button.setToolTip(self.tr("Принять шаг"))
        self.confirm_button.setAccessibleName(self.tr("Принять шаг"))
        self.discard_button.setToolTip(self.tr("Отклонить шаг"))
        self.discard_button.setAccessibleName(self.tr("Отклонить шаг"))
        self.interpolation.setItemText(0, self.tr("Чёткое (пиксели)"))
        self.interpolation.setItemText(1, self.tr("Сглаженное"))
        row_captions = {
            "percent": self.tr("Значение"),
            "brightness": self.tr("Яркость"),
            "contrast": self.tr("Контраст"),
            "gamma": self.tr("Гамма"),
            "level": self.tr("Порог яркости"),
            "margin": self.tr("Поля с каждой стороны"),
            "tolerance": self.tr("Допуск цвета"),
            "block": self.tr("Размер блока"),
        }
        for row in self._rows:
            if row.spec is not None:
                row.caption.setText(row_captions.get(row.spec.key, row.spec.key))
        if self._param_kind:
            self.params_title.setText(texts[self._param_kind][0].rstrip("…"))
        summary = self._controller.summary() if self._controller is not None else {"active": False}
        has_source = bool(
            self._controller is not None
            and (summary.get("active") or self._controller.has_source())
        )
        self._refresh_texts(summary, has_source)
