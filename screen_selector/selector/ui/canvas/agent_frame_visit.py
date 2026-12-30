"""A temporary visit to a frame, and the work visible on the primary viewport."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QRegion
from PySide6.QtWidgets import QWidget

from screen_selector.capture.domain.temporal_identity import TimelinePlacement
from screen_selector.selector.application.canvas.workspace.viewport_update import (
    canvas_viewport_update, place_canvas_point_at_viewport_position,
)
from ui_common.agent_glow import draw_agent_border

from .agent_monitor_picture import FrameOutlines
from .companion_target import current_frame, shows_placement


@dataclass(frozen=True)
class FrameVisit:
    """Keep addresses, not copies of the user's pixels or the agent's mutable position."""

    home: TimelinePlacement
    away: TimelinePlacement
    scale: float
    center: QPointF

    @classmethod
    def start(cls, window, manager, destination):
        frame = manager.get_current_frame_number()
        try:
            home = manager.timeline_mapping_service().resolve_placement(frame)
        except (ValueError, LookupError):
            return None
        if not shows_placement(window, home, frame):
            return None
        pane = window.canvas_workspace.primary_pane()
        view, viewport = pane.canvas_view, pane.scroll_area.viewport()
        center = view.map_widget_to_canvas(view.mapFrom(viewport, QRectF(viewport.rect()).center()))
        return cls(home, destination, view.scale_factor, center)

    def return_index(self, places, current):
        # A manual jump ends the visit, even if the agent has also moved since the click.
        if current is None or places.locate(self.away)[0] != current:
            return None
        return places.locate(self.home)[0]

    def show(self, window, current):
        """A close-up on the user's frame may put the work entirely outside the viewport."""
        if not shows_placement(window, self.away, current):
            return
        pane = window.canvas_workspace.primary_pane()
        window.view_transform.zoom_manager.fit_to_viewport(pane.canvas_view, pane.scroll_area)

    def restore(self, window, current):
        if not shows_placement(window, self.home, current):
            return
        pane = window.canvas_workspace.primary_pane()
        view, area = pane.canvas_view, pane.scroll_area
        with canvas_viewport_update(view):
            view.set_scale_factor(self.scale)
            place_canvas_point_at_viewport_position(view, area, self.center, QRectF(area.viewport().rect()).center())


class AgentCanvasHighlight(QWidget):
    """An input-transparent viewport edge. Nothing here enters the image, project or undo history."""

    def __init__(self, window):
        pane = window.canvas_workspace.primary_pane()
        super().__init__(pane.scroll_area.viewport())
        self.setObjectName("agentCanvasHighlight")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()
        self._window = window
        self._view = pane.canvas_view
        self._view.installEventFilter(self)
        self._view.view_state_changed.connect(self._reproject)
        self._line = None
        self._visiting = False
        self._outlines = None

    def present(self, line, *, visiting=False):
        rect = self.parentWidget().rect()
        if line != self._line or self._visiting != visiting or self.geometry() != rect:
            self._line, self._visiting = line, visiting
            self._outlines = FrameOutlines.from_place(line.place) if line and visiting else None
            self.setGeometry(rect)
            if self._outlines is None or self._outlines.focus.isEmpty():
                # Ordinary work only needs the perimeter. Do not blend an
                # extra full-size widget on every Canvas pan or paint.
                self.setMask(QRegion(rect) - QRegion(rect.adjusted(13, 13, -13, -13)))
            else:
                self.clearMask()
            self.update()
        self.setVisible(line is not None)

    def _reproject(self, *_):
        if self._outlines is not None:
            self.update()

    def eventFilter(self, watched, event):
        if watched is self._view and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self._reproject()
        return False

    def paintEvent(self, _event):
        # Selection precedes publication. The old image must never inherit the new halo.
        if (self._line is None or self._window.capture_bridge.pending_frame_publication() is not None
                or not current_frame(self._window, self._line)):
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self._outlines is not None:
                view = self._view
                a = view.mapTo(self.parentWidget(), view.map_canvas_to_widget(QPointF()))
                b = view.mapTo(self.parentWidget(), view.map_canvas_to_widget(QPointF(*self._outlines.size)))
                self._outlines.draw_outlines(painter, QRectF(a, b))
            draw_agent_border(painter, QRectF(self.rect()), 12.)
