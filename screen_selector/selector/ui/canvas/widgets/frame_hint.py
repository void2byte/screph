"""Compact, non-interactive action/status hint beside the active frame.

The hint has no background: it would hide the markup under it. Its text is
white with a black outline so it stays readable on any image content, and it
is shown only while the pointer is over its Canvas pane.
"""

import math

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import QLabel

from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_geometry,
)
from screen_selector.selector.ui.canvas.widgets.outlined_text import (
    OUTLINE_MARGIN,
    draw_outlined_text,
    outlined_text_path,
)
from screen_selector.selector.ui.authoring.frames.attention import reason_for
from screen_selector.selector.ui.authoring.frames.context import edit_reason, item_for


class FrameActionHint(QLabel):
    """One explicitly owned hint per pane; receives prepared document status."""

    MAX_WIDTH = 440

    def __init__(self, view):
        super().__init__(view)
        self.setObjectName("canvasFrameActionHint")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAutoFillBackground(False)
        self.setWordWrap(True)
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)
        self.has_status = False
        # Wrap width chosen by fit_to_text; painting re-wraps at the same width
        # so the lines never differ from the measured size.
        self._wrap_width = None
        self.hide()

    def _padding(self) -> float:
        return OUTLINE_MARGIN + 1

    def fit_to_text(self, max_width: int) -> None:
        """Size the label to its outlined text wrapped within ``max_width``."""
        padding = self._padding()
        self._wrap_width = max(1.0, max_width - 2 * padding)
        _path, size = outlined_text_path(self.font(), self.text(), self._wrap_width)
        self.resize(
            max(1, math.ceil(size.width() + 2 * padding)),
            max(1, math.ceil(size.height() + 2 * padding)),
        )

    def setText(self, text):
        self._wrap_width = None
        super().setText(text)

    def paintEvent(self, event):
        padding = self._padding()
        rect = QRectF(self.rect()).adjusted(padding, padding, -padding, -padding)
        if self._wrap_width is not None:
            rect.setWidth(self._wrap_width)
        painter = QPainter(self)
        try:
            draw_outlined_text(painter, rect, self.text(), self.font())
        finally:
            painter.end()

    def refresh(self, controller):
        view = controller.view
        self.has_status = False
        active = item_for(controller, controller.selection_subject)
        active_geometry = frame_geometry(active)
        from screen_selector.selector.ui.authoring.frames.contour import contour_editing_active
        view._input_adapter.contour_keyboard_enabled = (
            contour_editing_active(controller)
            and active_geometry is not None
            and bool(active_geometry.points)
        )
        label = view.frame_action_hint
        if not view.cursor_action_hint.pointer_active:
            # The pane's pointer state is the single owner of "pointer over
            # this Canvas": a hint must not outlive the pointer leaving it.
            label.hide()
            return
        subject = controller.selection_subject
        if controller.hover_element_id:
            subject = SelectionSubject.element(controller.hover_element_id)
        elif controller.hover_feature_id:
            subject = SelectionSubject.feature(controller.hover_feature_id)
        if subject.kind.value not in {"element", "feature"}:
            label.hide()
            return
        item = item_for(controller, subject)
        geometry = frame_geometry(item)
        visible = (
            controller.is_element_visible(subject.id)
            if subject.kind.value == "element"
            else controller.is_feature_visible(subject.id)
        )
        if geometry is None or not visible:
            label.hide()
            return
        b = geometry.bounds
        from screen_selector.selector.ui.canvas.interaction.frames.picking import describe_subject

        text = describe_subject(controller, subject) + " · " + QCoreApplication.translate(
            "FrameActions", "{width} × {height} px"
        ).format(width=round(b.width), height=round(b.height))
        action = edit_reason(controller, (subject,)) or reason_for(controller, subject)
        if view._input_adapter.contour_keyboard_enabled:
            state = controller.frame_action_state
            action = QCoreApplication.translate(
                "FrameActions",
                "Вершины: Tab · Enter · Delete; G — сетка, +/− — шаг {step} px",
            ).format(step=state.grid_size) + ("\n" + action if action else "")
        self.has_status = bool(action)
        if controller.selection_set:
            text += QCoreApplication.translate(
                "FrameActions", " · выбрано: {count}"
            ).format(count=len(controller.selection_set))
        label.setText(text + ("\n" + action if action else ""))
        viewport = view.visibleRegion().boundingRect()
        if viewport.isEmpty():
            label.hide()
            return
        label.fit_to_text(max(1, min(self.MAX_WIDTH, viewport.width() - 12)))
        point = view.map_canvas_to_widget(QPointF(b.left, b.bottom)).toPoint()
        frame_rect = QRectF(
            view.map_canvas_to_widget(QPointF(b.left, b.top)),
            view.map_canvas_to_widget(QPointF(b.right, b.bottom)),
        )
        if not QRectF(viewport).intersects(frame_rect):
            label.hide()
            return
        x = max(viewport.left(), min(point.x(), viewport.right() - label.width()))
        y = max(viewport.top(), min(point.y() + 6, viewport.bottom() - label.height()))
        label.move(x, y)
        label.show()
        label.raise_()
