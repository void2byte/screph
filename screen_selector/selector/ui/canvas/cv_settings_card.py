"""The processing settings of one region, written over the image without a panel behind them.

The card only shows steps and values it is given and reports what the person asks for.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QPainter, QPainterPath, QPen, QPolygonF, QRegion
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.methods.core.param_controls import create_param_control, show_param_value
from screen_selector.selector.ui.canvas.widgets.outlined_text import (
    OUTLINE_MARGIN,
    TEXT_FILL,
    TEXT_OUTLINE,
    draw_outlined_path,
    outlined_text_path,
)
from ui_common.agent_glow import agent_ink
from ui_common.icons import themed_icon

# Between the region and the card; the line from one to the other is drawn here.
GAP = 30
EDGE = 6
LABEL_WIDTH = 150
CHIP_WIDTH = 170
TEXT_FIELD_WIDTH = 180
MIN_CONTENT_HEIGHT = 90

# Text stands on the image itself; only a field gets a dark translucent ground,
# otherwise its digits cannot be read while they are being edited.
_STYLE = """
#canvasCVSettingsCard QScrollArea, #canvasCVSettingsCard QWidget#cvSettingsContent {
    background: transparent; border: none; }
#canvasCVSettingsCard QAbstractSpinBox, #canvasCVSettingsCard QComboBox,
#canvasCVSettingsCard QLineEdit, #canvasCVSettingsCard QPlainTextEdit {
    background: rgba(0, 0, 0, 150); color: white; border: 1px solid rgba(255, 255, 255, 110);
    border-radius: 3px; padding: 1px 4px; }
#canvasCVSettingsCard QAbstractSpinBox QLineEdit { background: transparent; border: none; padding: 0; }
#canvasCVSettingsCard QAbstractSpinBox:focus, #canvasCVSettingsCard QComboBox:focus,
#canvasCVSettingsCard QLineEdit:focus { border-color: palette(highlight); }
#canvasCVSettingsCard QCheckBox, #canvasCVSettingsCard QLabel {
    background: rgba(0, 0, 0, 120); color: white; border-radius: 3px; padding: 2px 5px; }
#canvasCVSettingsCard QToolButton, #canvasCVSettingsCard QPushButton {
    background: rgba(0, 0, 0, 150); color: white; border: 1px solid rgba(255, 255, 255, 110);
    border-radius: 3px; padding: 2px 6px; }
#canvasCVSettingsCard QToolButton:hover, #canvasCVSettingsCard QPushButton:hover {
    border-color: white; }
#canvasCVSettingsCard QPushButton:checked { border: 2px solid palette(highlight); padding: 1px 5px; }
#canvasCVSettingsCard QPushButton[stepOff="true"] {
    color: rgba(255, 255, 255, 140); border-style: dashed; }
#canvasCVSettingsCard QScrollBar:vertical { background: rgba(0, 0, 0, 90); width: 8px; border: none; }
#canvasCVSettingsCard QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 170); border-radius: 4px; min-height: 20px; }
#canvasCVSettingsCard QScrollBar::add-line, #canvasCVSettingsCard QScrollBar::sub-line { height: 0; }
#canvasCVSettingsCard QScrollBar::add-page, #canvasCVSettingsCard QScrollBar::sub-page { background: none; }
"""


def choose_place(
    region: QRect, area: QRect, size: QSize, minimum: int, taken: QRect = QRect(),
) -> tuple[str, QRect] | None:
    """The first free side of ``region`` that shows the whole card, else the roomiest one.

    ``taken`` is where another overlay of the view already stands.
    """
    strips = (
        ("right", QRect(QPoint(region.right() + 1, area.top()), area.bottomRight())),
        ("left", QRect(area.topLeft(), QPoint(region.left() - 1, area.bottom()))),
        ("below", QRect(QPoint(area.left(), region.bottom() + 1), area.bottomRight())),
        ("above", QRect(area.topLeft(), QPoint(area.right(), region.top() - 1))),
    )
    best = None
    for side, strip in strips:
        beside = side in {"right", "left"}
        width = size.width() + (GAP if beside else 0)
        height = size.height() + (0 if beside else GAP)
        shown = min(height, strip.height())
        if strip.width() < width:
            continue
        x = {"right": strip.left(), "left": strip.right() - width + 1}.get(
            side, max(area.left(), min(region.left(), area.right() - width + 1)))
        y = {"below": strip.top(), "above": strip.bottom() - shown + 1}.get(
            side, max(area.top(), min(region.top(), area.bottom() - shown + 1)))
        rect = QRect(x, y, width, shown)
        if rect.intersects(taken):
            # Slide along the region past the other overlay, or make do with the rest of the strip.
            aside = rect.translated(*((0, taken.bottom() + 1 - y) if beside
                                      else (taken.left() - 1 - rect.right(), 0)))
            if area.contains(aside):
                rect = aside
            elif side == "above":
                rect.setTop(taken.bottom() + 1)
            else:
                continue
        if rect.height() < max(min(height, minimum), best[1].height() + 1 if best else 0):
            continue
        best = (side, rect)
        if rect.height() == height:
            break
    return best


class OutlinedLabel(QWidget):
    """White text with a dark outline; readable over any image."""

    def __init__(self, text="", parent=None, *, width=LABEL_WIDTH, outline=TEXT_OUTLINE):
        super().__init__(parent)
        self._width, self._outline = width, outline
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)  # The outline eats into a thin stroke.
        self.setFont(font)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_text(text)

    def set_text(self, text: str) -> None:
        self._text = str(text)
        self.setAccessibleName(self._text)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        _path, size = outlined_text_path(self.font(), self._text, self._width)
        return QSize(math.ceil(size.width() + 2 * OUTLINE_MARGIN) + 2,
                     math.ceil(size.height() + 2 * OUTLINE_MARGIN) + 2)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _event) -> None:
        path, _size = outlined_text_path(self.font(), self._text, self._width)
        path.translate(OUTLINE_MARGIN + 1, OUTLINE_MARGIN + 1)
        with QPainter(self) as painter:
            draw_outlined_path(painter, path, self._outline)


class StepChart(QWidget):
    """A chain or a graph from top to bottom: one row of steps per level of dependency."""

    step_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(2, 2, 2, 2)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(14)
        self._steps = ()
        self._chips: dict[str, QPushButton] = {}
        self._agent_steps: frozenset[str] = frozenset()

    def show_steps(self, steps, selected: str, agent_steps) -> None:
        shape = [(step.id, step.title, step.inputs, step.enabled) for step in steps]
        if shape != [(step.id, step.title, step.inputs, step.enabled) for step in self._steps]:
            self._rebuild(steps)
        self._steps = steps
        for step_id, chip in self._chips.items():
            chip.setChecked(step_id == selected)
        self._agent_steps = frozenset(agent_steps)
        self.update()

    def _rebuild(self, steps) -> None:
        for chip in self._chips.values():
            self._grid.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        self._chips.clear()
        rows: dict[int, list] = {}
        for step_id, level in _levels(steps).items():
            rows.setdefault(level, []).append(step_id)
        by_id = {step.id: step for step in steps}
        columns = max((len(row) for row in rows.values()), default=1)
        for level, row in rows.items():
            for index, step_id in enumerate(row):
                step = by_id[step_id]
                chip = QPushButton(self)
                chip.setCheckable(True)
                chip.setFocusPolicy(Qt.FocusPolicy.TabFocus)
                chip.setText(chip.fontMetrics().elidedText(
                    step.title, Qt.TextElideMode.ElideRight, CHIP_WIDTH))
                chip.setProperty("stepOff", not step.enabled)
                chip.setAccessibleName(step.title)
                chip.setToolTip(step.title if step.enabled else QCoreApplication.translate(
                    "CVSettingsCard", "{step}: шаг выключен").format(step=step.title))
                chip.clicked.connect(lambda _checked=False, key=step_id: self.step_selected.emit(key))
                chip.show()
                # Two grid columns per step keep a short row centred under a long one.
                self._grid.addWidget(chip, level, columns - len(row) + 2 * index, 1, 2,
                                     Qt.AlignmentFlag.AlignCenter)
                self._chips[step_id] = chip

    def chip(self, step_id: str) -> QPushButton | None:
        return self._chips.get(step_id)

    def paintEvent(self, _event) -> None:
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for step in self._steps:
                target = self._chips.get(step.id)
                for source in filter(None, map(self._chips.get, step.inputs)):
                    a = QRectF(source.geometry())
                    b = QRectF(target.geometry())
                    start, end = QPointF(a.center().x(), a.bottom()), QPointF(b.center().x(), b.top())
                    path = QPainterPath(start)
                    bend = QPointF(0, max(8.0, (end.y() - start.y()) / 2))
                    path.cubicTo(start + bend, end - bend, end)
                    _draw_link(painter, path)
            for step_id in self._agent_steps & self._chips.keys():
                _draw_agent_outline(painter, self._chips[step_id].geometry())


class _ParameterForm(QWidget):
    """The parameters of one step."""

    value_edited = Signal(str, object, bool)  # name, value, still being dragged

    def __init__(self, step, parent=None):
        super().__init__(parent)
        self._params = {param.name: param for param in step.params}
        self._values = dict(step.values)
        self._controls: dict[str, QWidget] = {}
        self._notes: dict[str, OutlinedLabel] = {}
        form = QFormLayout(self)
        form.setContentsMargins(3, 3, 3, 3)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(5)
        for param in step.params if step.editable else ():
            control = create_param_control(
                param, self._values.get(param.name, param.default), self,
                commit=self._commit,
                preview=lambda name, value: self.value_edited.emit(name, value, True),
                method_key=step.method_key,
            )
            control.setObjectName(f"canvasCVParam_{param.name}")
            control.setAccessibleName(param.label)
            control.setToolTip(param.help)
            if param.kind == "str":
                control.setMinimumWidth(TEXT_FIELD_WIDTH)
            label = OutlinedLabel(param.label, self)
            label.setToolTip(param.help)
            column = QVBoxLayout()
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(1)
            column.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft)
            note = OutlinedLabel("", self, width=CHIP_WIDTH, outline=agent_ink())
            note.hide()
            column.addWidget(note)
            form.addRow(label, column)
            self._controls[param.name], self._notes[param.name] = control, note
        if not self._controls:
            form.addRow(OutlinedLabel(
                QCoreApplication.translate("CVSettingsCard", "Настраивается только в CV-панели")
                if not step.editable
                else QCoreApplication.translate("CVSettingsCard", "Нет параметров"), self))

    def _commit(self, name, value) -> None:
        self._values[name] = value
        self.value_edited.emit(name, value, False)

    def show_values(self, values) -> bool:
        """False when a control cannot show its new value and the form must be rebuilt."""
        for name, control in self._controls.items():
            if name not in values:
                continue
            if not show_param_value(control, self._params[name], values[name]) and (
                    self._values.get(name) != values[name]):
                return False
            self._values[name] = values[name]
        return True

    def show_agent_edits(self, notes) -> None:
        for name, note in self._notes.items():
            note.set_text(notes.get(name, ""))
            note.setVisible(name in notes)
        self.update()

    def control(self, name: str) -> QWidget | None:
        return self._controls.get(name)

    def paintEvent(self, _event) -> None:
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for name, note in self._notes.items():
                if not note.isHidden():
                    _draw_agent_outline(painter, self._controls[name].geometry())


class CVSettingsCard(QWidget):
    value_edited = Signal(str, str, object, bool)  # step, name, value, still being dragged
    step_selected = Signal(str)
    run_requested = Signal()
    panel_requested = Signal()
    dismissed = Signal()
    fold_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("canvasCVSettingsCard")
        self.setStyleSheet(_STYLE)
        self._side = ""
        self._region = QRect()
        self._folded = False
        self._form: _ParameterForm | None = None
        self._form_key = None
        self._root = QVBoxLayout(self)
        self._root.setSpacing(3)
        header = QHBoxLayout()
        header.setSpacing(3)
        self.fold_button = self._button("canvasCVSettingsFold", "up", self.fold_requested)
        self.title = OutlinedLabel("", self, width=260)
        self.run_button = self._button("canvasCVSettingsRun", "play", self.run_requested)
        self.panel_button = self._button("canvasCVSettingsPanel", "vision", self.panel_requested)
        self.close_button = self._button("canvasCVSettingsClose", "close", self.dismissed)
        header.addWidget(self.fold_button)
        header.addWidget(self.title)
        header.addStretch(1)
        for button in (self.run_button, self.panel_button, self.close_button):
            header.addWidget(button)
        self._root.addLayout(header)
        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().setAutoFillBackground(False)
        self._content = QWidget()
        self._content.setObjectName("cvSettingsContent")
        self._column = QVBoxLayout(self._content)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(4)
        self._chart = StepChart(self._content)
        self._chart.step_selected.connect(self.step_selected)
        self._column.addWidget(self._chart)
        self._column.addStretch(1)
        self._scroll.setWidget(self._content)
        self._root.addWidget(self._scroll, 1)
        self.retranslate_ui()
        self.hide()

    def _button(self, name, glyph, signal) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName(name)
        button.setIcon(_icon(glyph))
        button.setIconSize(QSize(14, 14))
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.clicked.connect(lambda _checked=False: signal.emit())
        return button

    def retranslate_ui(self) -> None:
        for button, text in (
            (self.fold_button, QCoreApplication.translate("CVSettingsCard", "Свернуть или развернуть настройки")),
            (self.run_button, QCoreApplication.translate("CVSettingsCard", "Рассчитать")),
            (self.panel_button, QCoreApplication.translate("CVSettingsCard", "Открыть в CV-панели")),
            (self.close_button, QCoreApplication.translate("CVSettingsCard", "Скрыть настройки этой области")),
        ):
            button.setText(text)
            button.setToolTip(text)
            button.setAccessibleName(text)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_scroll"):
            self.retranslate_ui()

    # -- content ---------------------------------------------------------

    def show_steps(self, title, steps, selected, agent_notes) -> None:
        """``agent_notes`` maps (step id, parameter name) to «old → new» of the agent's edits."""
        self.title.set_text(title)
        self._chart.setVisible(len(steps) > 1)
        self._chart.show_steps(steps, selected, {step_id for step_id, _name in agent_notes})
        step = next((step for step in steps if step.id == selected), None)
        key = None if step is None else (step.id, step.params, step.editable)
        if key != self._form_key or (self._form is not None and not self._form.show_values(step.values)):
            if self._form is not None:
                self._column.removeWidget(self._form)
                self._form.hide()
                self._form.deleteLater()
            self._form, self._form_key = None, key
            if step is not None:
                self._form = _ParameterForm(step, self._content)
                self._form.value_edited.connect(
                    lambda name, value, preview, step_id=step.id:
                    self.value_edited.emit(step_id, name, value, preview))
                self._column.insertWidget(1, self._form)
                self._form.show()
        if self._form is not None:
            self._form.show_agent_edits({
                name: note for (step_id, name), note in agent_notes.items() if step_id == selected})

    def set_run_pending(self, pending: bool) -> None:
        """The shown result is behind the settings: the run button says so in words."""
        self.run_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon if pending else Qt.ToolButtonStyle.ToolButtonIconOnly)

    def reveal(self, name: str) -> None:
        control = self._form.control(name) if self._form is not None else None
        if control is not None:
            self._content.layout().activate()
            self._scroll.ensureWidgetVisible(control, 0, 20)

    def field_rect(self, step_id: str, name: str) -> QRect:
        """Where the field is, in the parent's coordinates; its step or the title when hidden."""
        shown = self._form is not None and self._form_key[0] == step_id
        target = self._form.control(name) if shown else self._chart.chip(step_id)
        if self._folded or target is None or not target.isVisible():
            target = self.title
        return QRect(target.mapTo(self.parentWidget(), QPoint()), target.size())

    # -- place -----------------------------------------------------------

    @property
    def folded(self) -> bool:
        return self._folded

    def place(self, region: QRect, area: QRect, folded: bool, taken: QRect = QRect()) -> bool:
        """Stand beside ``region``; all rectangles are in the parent's coordinates.

        False when only the title is shown, by request or for lack of room.
        """
        area = area.adjusted(EDGE, EDGE, -EDGE, -EDGE)
        size = self._full_size()
        found = None if folded else choose_place(
            region, area, size, self._header_height() + MIN_CONTENT_HEIGHT, taken)
        self._set_folded(found is None)
        if found is None:
            size = QSize(self._header_width(), self._header_height())
            found = choose_place(region, area, size, size.height(), taken) or (
                # The region fills the view: one line at the edge covers the least of it.
                "", QRect(area.topLeft(), size))
        side, rect = found
        if (side, region) != (self._side, self._region):
            self._side, self._region = side, QRect(region)
            self._root.setContentsMargins(
                GAP if side == "right" else 0, GAP if side == "below" else 0,
                GAP if side == "left" else 0, GAP if side == "above" else 0)
            self._leave_gap_to_canvas()
            self.update()
        self._allow_scroll(rect.height() < size.height() + (GAP if side in {"above", "below"} else 0))
        if self.geometry() != rect:
            self.setGeometry(rect)
        if self.isHidden():
            self.show()
            self.raise_()
        return not self._folded

    def place_over(self, area: QRect) -> None:
        """Unfold on the person's demand although no side has room."""
        area = area.adjusted(EDGE, EDGE, -EDGE, -EDGE)
        self._set_folded(False)
        self._side = ""
        self._root.setContentsMargins(0, 0, 0, 0)
        self.clearMask()
        size = self._full_size()
        self._allow_scroll(size.height() > area.height())
        self.setGeometry(QRect(area.topLeft(), size.boundedTo(area.size())))
        self.show()
        self.raise_()

    def _allow_scroll(self, allowed: bool) -> None:
        """Without this the bar flashes while the settings of another object are laid out."""
        policy = Qt.ScrollBarPolicy.ScrollBarAsNeeded if allowed else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        if self._scroll.verticalScrollBarPolicy() != policy:
            self._scroll.setVerticalScrollBarPolicy(policy)

    def _set_folded(self, folded: bool) -> None:
        # Placing follows every repaint of the image and must not cause another one.
        if folded != self._folded:
            self._folded = folded
            self._scroll.setVisible(not folded)
            self.fold_button.setIcon(_icon("down" if folded else "up"))

    def _header_height(self) -> int:
        return self._root.itemAt(0).sizeHint().height()

    def _header_width(self) -> int:
        return self._root.itemAt(0).sizeHint().width()

    def _full_size(self) -> QSize:
        self._column.activate()
        content = self._column.sizeHint()
        bar = self._scroll.verticalScrollBar().sizeHint().width()
        return QSize(max(self._header_width(), content.width() + bar),
                     self._header_height() + self._root.spacing() + content.height())

    def _tie(self) -> list[QPointF]:
        """The line from the region's edge to the card, continued under the title."""
        inner = self.rect().marginsRemoved(self._root.contentsMargins())
        if self._side in {"right", "left"}:
            y = inner.top() + self._header_height() + 1
            # A card moved along its region reaches it by a step beside the edge.
            edge = max(self._region.top() - self.y() + 2, min(y, self._region.bottom() - self.y() - 2))
            if self._side == "right":
                near, step, end = 0, 4, inner.left() + self.title.x() - self.fold_button.x() + self.title.width()
            else:
                near, step, end = self.width(), self.width() - 4, inner.left()
            return [QPointF(near, edge), QPointF(step, edge), QPointF(step, y), QPointF(end, y)]
        x = max(10, min(self._region.center().x() - self.x(), self.width() - 10))
        if self._side == "below":
            return [QPointF(x, 0), QPointF(x, inner.top() - 2)]
        return [QPointF(x, self.height()), QPointF(x, inner.bottom() + 2)]

    def _leave_gap_to_canvas(self) -> None:
        """The strip between the region and the card stays the image's: a frame's handle is there."""
        if not self._side:
            self.clearMask()
            return
        shape = QRegion(self.rect().marginsRemoved(self._root.contentsMargins()))
        points = self._tie()
        for start, end in zip(points, points[1:]):
            shape += QRegion(QRectF(start, end).normalized().toAlignedRect().adjusted(-3, -3, 3, 3))
        self.setMask(shape)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._leave_gap_to_canvas()

    def paintEvent(self, _event) -> None:
        if self._side:
            path = QPainterPath()
            path.addPolygon(QPolygonF(self._tie()))
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                _draw_link(painter, path)


def _icon(glyph: str):
    # The buttons keep a dark ground in both themes, as the Timeline does.
    return themed_icon(glyph, surface="timeline")


def _levels(steps) -> dict[str, int]:
    """Longest distance from a step without inputs; a cycle just stops growing."""
    inputs = {step.id: step.inputs for step in steps}
    levels = dict.fromkeys(inputs, 0)
    for _round in steps:
        changed = False
        for step_id, sources in inputs.items():
            level = max((levels[source] + 1 for source in sources if source in levels), default=0)
            if level > levels[step_id]:
                levels[step_id], changed = level, True
        if not changed:
            break
    return levels


def _draw_link(painter, path) -> None:
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for color, width in ((TEXT_OUTLINE, 3.5), (TEXT_FILL, 1.5)):
        painter.setPen(QPen(color, width))
        painter.drawPath(path)


def _draw_agent_outline(painter, rect: QRect) -> None:
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(agent_ink(), 2))
    painter.drawRoundedRect(QRectF(rect).adjusted(-2, -2, 2, 2), 4, 4)


__all__ = ["CVSettingsCard", "OutlinedLabel", "StepChart", "choose_place"]
