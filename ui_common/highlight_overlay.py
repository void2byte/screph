"""Shared, input-transparent highlighting in global Qt logical coordinates."""
from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QPoint, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QPainter, QRegion
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from .demo_timing import DemoTiming
from .highlight_style import FRAME_STROKE, highlight_frame, paint_highlight


def visible_widget_global_rect(widget: QWidget, host: QWidget) -> QRect:
    """Clip a live widget to its ancestors and its owning presentation host."""
    if not isValid(widget) or not isValid(host) or not widget.isVisible():
        return QRect()
    rectangle = QRect(widget.mapToGlobal(QPoint()), widget.size())
    ancestor = widget
    while ancestor is not None:
        rectangle = rectangle.intersected(QRect(ancestor.mapToGlobal(QPoint()), ancestor.size()))
        if ancestor is host:
            return rectangle
        ancestor = ancestor.parentWidget()
    return QRect()


class HighlightOverlay(QWidget):
    """The same frame painter for context picking and demonstration targets."""

    target_changed = Signal(QRectF)

    def __init__(self, parent: QWidget, *, object_name="uiHighlightOverlay") -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._target = QRect()
        self._selected: tuple[QRect, ...] = ()
        self._now = monotonic
        self._reduced_motion = False
        self._effects_paused_at = None
        self._transition_start = None
        self._transition_seconds = 0
        self._fading_frames = ()
        self._target_start_opacity = 1.0
        self._last_effect_region = QRegion()
        self._animation_timer = QTimer(self)
        self._animation_timer.setInterval(33)
        self._animation_timer.timeout.connect(self._animate)
        self.setGeometry(parent.rect())
        self.show()

    @property
    def reduced_motion(self):
        return self._reduced_motion

    @reduced_motion.setter
    def reduced_motion(self, enabled):
        self._reduced_motion = bool(enabled)
        if enabled:
            self._transition_start = None
            self._fading_frames = ()
        self._sync_animation()
        self._request_repaint()

    def _effect_time(self):
        return self._now() if self._effects_paused_at is None else self._effects_paused_at

    def _transition_fraction(self):
        if self._transition_start is None:
            return 1.0
        return min(1.0, max(0.0, (self._effect_time() - self._transition_start) / self._transition_seconds))

    @property
    def frame_rect(self):
        return QRectF(self._target)

    def _visible_frames(self):
        fraction = self._transition_fraction()
        frames = [(rectangle, opacity * (1 - fraction))
                  for rectangle, opacity in self._fading_frames if fraction < 1]
        if self._target.isValid():
            opacity = self._target_start_opacity + (1 - self._target_start_opacity) * fraction
            frames.append((self.frame_rect, opacity))
        return tuple((rectangle, opacity) for rectangle, opacity in frames if opacity > 0)

    def set_highlights(self, hovered: QRect, selected: tuple[QRect, ...] = (), *,
                       raise_overlay=True, animate=True, transition_seconds=None) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        origin = parent.mapToGlobal(QPoint())
        target = hovered.translated(-origin).intersected(parent.rect())
        changed = target != self._target
        if changed:
            previous = self._visible_frames()
            seconds = DemoTiming().highlight_transition if transition_seconds is None else transition_seconds
            self._transition_seconds = min(.5, max(0.0, seconds))
            if (animate and not self.reduced_motion and (previous or target.isValid())
                    and self._transition_seconds > 0):
                # Each outline remains on its object. A travelling/morphing box
                # can imply that the object itself is being dragged or resized.
                self._fading_frames = tuple((rect, alpha) for rect, alpha in previous
                                            if rect != QRectF(target) and alpha > .04)[-6:]
                self._target_start_opacity = next((alpha for rect, alpha in previous
                                                  if rect == QRectF(target)), 0.0)
                self._transition_start = self._effect_time()
            else:
                self._transition_start = None
                self._fading_frames = ()
            self._target = target
        self._selected = tuple(item.translated(-origin).intersected(parent.rect()) for item in selected)
        self.setGeometry(parent.rect())
        if raise_overlay:
            self.raise_()
        self._sync_animation()
        self._request_repaint()
        if changed:
            self.target_changed.emit(QRectF(target))

    def _drawing_bounds(self, rectangle):
        origin = self.mapToGlobal(QPoint())
        global_rectangle = rectangle.translated(origin).toAlignedRect()
        desktop = QRect()
        for screen in QGuiApplication.screens():
            if screen.geometry().intersects(global_rectangle):
                desktop = desktop.united(screen.geometry())
        return QRectF(self.rect()).intersected(QRectF(desktop.translated(-origin)))

    def _frame_region(self, rectangle):
        bounds = self._drawing_bounds(rectangle)
        frame = highlight_frame(rectangle, bounds)
        if not frame.isValid():
            return QRegion()
        margin = FRAME_STROKE / 2 + 1  # Include antialiasing in the dirty region.
        outer = frame.adjusted(-margin, -margin, margin, margin).toAlignedRect()
        inner = frame.adjusted(margin, margin, -margin, -margin).toAlignedRect()
        region = QRegion(outer) - QRegion(inner) if inner.isValid() else QRegion(outer)
        return region.intersected(QRegion(bounds.toAlignedRect()))

    def _effect_region(self):
        region = QRegion()
        for rectangle in self._selected:
            region |= self._frame_region(QRectF(rectangle))
        for rectangle, _opacity in self._visible_frames():
            region |= self._frame_region(rectangle)
        return region

    def _request_repaint(self):
        region = self._effect_region()
        self.update(region | self._last_effect_region)
        self._last_effect_region = region

    def _sync_animation(self):
        active = (self.isVisible() and not self.reduced_motion and self._effects_paused_at is None
                  and self._transition_start is not None)
        if active and not self._animation_timer.isActive():
            self._animation_timer.start()
        elif not active:
            self._animation_timer.stop()

    def _animate(self):
        if self._transition_fraction() >= 1:
            self._transition_start = None
            self._fading_frames = ()
        self._sync_animation()
        self._request_repaint()

    def pause_effects(self):
        if self._effects_paused_at is None:
            self._effects_paused_at = self._now()
        self._animation_timer.stop()

    def resume_effects(self):
        if self._effects_paused_at is not None:
            paused = self._now() - self._effects_paused_at
            if self._transition_start is not None:
                self._transition_start += paused
            self._effects_paused_at = None
        self._sync_animation()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_animation()

    def hideEvent(self, event):
        self._animation_timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setClipRect(self.rect())
        for rectangle in self._selected:
            rectangle = QRectF(rectangle)
            paint_highlight(painter, rectangle, bounds=self._drawing_bounds(rectangle), selected=True)
        for rectangle, opacity in self._visible_frames():
            paint_highlight(painter, rectangle, bounds=self._drawing_bounds(rectangle), opacity=opacity)
        painter.end()
