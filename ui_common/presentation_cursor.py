"""Shared presentation cursor with live, clipped target highlighting."""
from contextlib import contextmanager
from math import hypot, isfinite
from time import monotonic
from weakref import ref

from PySide6.QtCore import QElapsedTimer, QPoint, QPointF, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QPolygonF, QRegion
from PySide6.QtWidgets import QGraphicsView, QWidget

from ui_common.demo_timing import DemoTiming
from ui_common.cursor_placement import place_near_cursor
from ui_common.highlight_overlay import HighlightOverlay, visible_widget_global_rect
from ui_common.highlight_style import YELLOW
from ui_common.presentation_input import PresentationInputFeedback


_MODIFIERS = ((Qt.KeyboardModifier.ControlModifier, "Ctrl"),
              (Qt.KeyboardModifier.ShiftModifier, "Shift"),
              (Qt.KeyboardModifier.AltModifier, "Alt"),
              (Qt.KeyboardModifier.MetaModifier, "Meta"))


class DemoCursor(HighlightOverlay):
    action_planned = Signal(object)

    def __init__(self, parent, *, timing=None):
        self._input_feedback = None
        self._drawing_suppressed = False
        super().__init__(parent, object_name="cvDemoCursor")
        self.timing = timing or DemoTiming()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._refresh)
        self._highlight_timer = QTimer(self)
        self._highlight_timer.setInterval(33)
        self._highlight_timer.timeout.connect(self._refresh_highlight)
        self.clock = QElapsedTimer()
        self._now = monotonic
        self.resolve = None
        self._highlight_resolve = None
        self.position = QPointF()
        self.start = QPointF()
        self.target_rect = None
        self._has_position = False
        self.reduced_motion = False
        self.duration = 1
        self._pulse_at = None
        self._pulse_position = QPointF()
        self._click_waves = []
        self._pulse_pending_press = False
        self._held_buttons = {}
        self._held_keys = {}
        self._observed_press = None
        self._key_at = None
        self._key_text = ""
        self._key_position = QPointF()
        self._paused_at = None
        self._intent = None
        self._action_serial = 0
        self.action_forecast = None
        self._work_target = None
        self._input_feedback = PresentationInputFeedback(self)
        self.hide()

    @contextmanager
    def intent(self, kind, *, lead_seconds=0., action_seconds=0., identity=None):
        """Author the next gesture before pointer travel, without another wait.

        Durations use the caller's existing presentation budget. This value is
        observational: it cannot change the cursor, input or scenario clock.
        """
        if kind not in {"click", "drag", "move"}:
            raise ValueError("Unknown cursor intent: " + kind)
        if not all(isfinite(value) and value >= 0 for value in (lead_seconds, action_seconds)):
            raise ValueError("Cursor intent durations must be finite and nonnegative")
        if identity is None:
            self._action_serial += 1
            identity = self._action_serial
        previous = self._intent
        intent = (identity, kind, max(0., lead_seconds), max(0., action_seconds))
        self._intent = intent
        try:
            yield
        finally:
            if self._intent is intent:
                self._intent = previous

    def _announce_action(self, travel_seconds, *, kind="move", identity=None, in_action=False):
        if self.target_rect is None:
            return
        lead, action = 0., 0.
        if self._intent is not None:
            identity, kind, lead, action = self._intent
        if identity is None:
            self._action_serial += 1
            identity = self._action_serial
        self.action_forecast = dict(id=identity, kind=kind,
            lead_s=travel_seconds+lead if kind in {"click", "drag"} and not in_action else 0.,
            duration_s=travel_seconds if in_action else travel_seconds+lead+action,
            from_point=QPointF(self.position), target_rect=QRectF(self.target_rect),
            issued_at=self._now())
        if self._work_target is not None:
            self.action_forecast.update(self._work_target)
        self.action_planned.emit(dict(self.action_forecast))

    def _rectangle(self, target):
        host = self.parentWidget()
        if target is None or not target.isVisible():
            return QRect()
        if isinstance(target, QWidget):
            return visible_widget_global_rect(target, host)
        # VisibleTarget and CanvasTarget already expose their logical geometry.
        rectangle = target.rect().translated(target.mapTo(host, QPoint()))
        return rectangle.intersected(host.rect()).translated(host.mapToGlobal(QPoint()))

    def _set_target(self, target, *, animate=False, transition_seconds=None):
        base = getattr(target, "target", target)
        widget = base if isinstance(base, QWidget) else getattr(base, "widget", None)
        self._work_target = None
        if isinstance(widget, QWidget):
            local = QRectF(target.rect()).translated(QPointF(target.mapTo(widget, QPoint())))
            canvas = isinstance(widget, QGraphicsView) or isinstance(widget.parentWidget(), QGraphicsView)
            self._work_target = dict(work_widget=ref(widget), work_full_widget=not canvas,
                                     work_local_rect=local)
        rectangle = self._rectangle(target)
        self.set_highlights(rectangle, raise_overlay=False, animate=animate,
                            transition_seconds=transition_seconds)
        self.target_rect = QRect(self._target) if self._target.isValid() else None
        return self.target_rect

    def _refresh_highlight(self, *, animate=False, transition_seconds=None):
        if self._highlight_resolve is None:
            return
        try:
            target = self._highlight_resolve()
            if target is not None and hasattr(target, "is_alive") and not target.is_alive():
                target = None
            self._set_target(target, animate=animate, transition_seconds=transition_seconds)
            if target is not None:
                # A scrolled-out target must be tracked so its frame reappears
                # when the user scrolls it back into view. Stop only on expiry.
                return
        except (RuntimeError, ReferenceError):
            self.set_highlights(QRect())
            self.target_rect = None
        self._highlight_resolve = None
        self._highlight_timer.stop()
        self.resolve = None
        self.hide()

    def point(self, resolve, duration, *, reduced_motion, adaptive=True):
        self.reduced_motion = reduced_motion
        self.resolve = resolve
        self._highlight_resolve = resolve
        requested = max(1, duration)
        previous_target = QRect(self._target)
        self._refresh_highlight(animate=True,
                                transition_seconds=min(.5, self.timing.highlight_transition, requested / 1000))
        if adaptive and self._has_position and self.target_rect is not None:
            centre = self.target_rect.center()
            distance = hypot(centre.x() - self.position.x(), centre.y() - self.position.y())
            requested = min(requested, max(min(self.timing.pointer_min_move * 1000, requested),
                                           distance / self.timing.pointer_reference_distance * requested))
        self.duration = requested
        # The frame shares the existing travel budget, including adaptive short
        # moves. No extra settle or pre-click delay is introduced.
        if self._target != previous_target and self._transition_start is not None:
            self._transition_seconds = min(.5, self.timing.highlight_transition, requested / 1000)
        self.start = QPointF(self.position)
        self._announce_action(requested / 1000)
        self.clock.start()
        if self._highlight_resolve is not None:
            self._highlight_timer.start()
        self.timer.start()
        self._refresh()
        return self.duration

    def _feedback_active(self):
        now = self._now()
        return (bool(self._held_buttons or self._held_keys)
                or (self._pulse_at is not None and now - self._pulse_at < self.timing.click_pulse)
                or (self._key_at is not None and
                    now - self._key_at < self.timing.key_hold + self.timing.key_feedback))

    def finish_point(self):
        """Latch current geometry after travel/hover reflow without another delay."""
        if self._paused_at is not None or self._highlight_resolve is None:
            return
        self._refresh_highlight()
        if self.target_rect is None:
            return
        self.position = QPointF(self.target_rect.center())
        self._has_position = True
        self.resolve = None
        self._refresh()

    def _motion_active(self):
        return self.resolve is not None

    def _refresh(self):
        if self._highlight_resolve is not None:
            self._refresh_highlight()
        if self.resolve is not None:
            if self.target_rect is None:
                self.resolve = None
            else:
                end = QPointF(self.target_rect.center())
                fraction = 1.0 if self.reduced_motion else min(1.0, self.clock.elapsed() / self.duration)
                self.position = self.start + (end - self.start) * fraction
                self._has_position = True
                self.show()
                self.raise_()
                if fraction >= 1:
                    self.resolve = None
        if self.resolve is None and not self._feedback_active():
            self.timer.stop()
        self._request_repaint()

    def _start_feedback(self):
        if self._paused_at is None:
            self.timer.start()
        self._request_repaint()

    def click_pulse(self):
        now = self._now()
        forecast = self.action_forecast
        if (forecast is None or forecast["kind"] == "move"
                or now > forecast["issued_at"] + forecast["duration_s"]):
            with self.intent("click", action_seconds=self.timing.click_hold+self.timing.feedback):
                self._announce_action(0.)
        if self._observed_press is not None:
            when, position = self._observed_press
            if now - when < .075 and (position - self.position).manhattanLength() <= 2:
                return  # Legacy post-click feedback shares the observed wave.
        self._add_click_wave(now)
        self._pulse_pending_press = True

    def _add_click_wave(self, now):
        self._pulse_at = now
        self._pulse_position = QPointF(self.position)
        self._click_waves = [(when, point) for when, point in self._click_waves
                             if now - when < self.timing.click_pulse][-5:]
        self._click_waves.append((now, QPointF(self.position)))
        self._start_feedback()

    def key_pulse(self, text):
        self._key_at = self._now()
        self._key_text = text
        self._key_position = QPointF(self.position)
        self._start_feedback()

    def mouse_press(self, button=Qt.MouseButton.LeftButton, *, position=None,
                    modifiers=Qt.KeyboardModifier.NoModifier):
        if position is not None and self.rect().contains(position.toPoint()):
            self.position = QPointF(position)
            self._has_position = True
        if button not in self._held_buttons:
            reuse = (self._pulse_pending_press and self._pulse_at is not None
                     and self._now() - self._pulse_at < .075
                     and (self._pulse_position - self.position).manhattanLength() <= 2)
            if not reuse:
                self._add_click_wave(self._now())
            self._held_buttons[button] = modifiers
            self._observed_press = (self._now(), QPointF(self.position))
        self._pulse_pending_press = False
        self._start_feedback()

    def mouse_release(self, button=Qt.MouseButton.LeftButton):
        self._held_buttons.pop(button, None)
        self._start_feedback()

    def key_press(self, key, *, modifiers=Qt.KeyboardModifier.NoModifier, masked=False):
        modifier_names = {Qt.Key.Key_Control: "Ctrl", Qt.Key.Key_Shift: "Shift",
                          Qt.Key.Key_Alt: "Alt", Qt.Key.Key_Meta: "Meta"}
        label = (self.tr("Клавиша") if masked else modifier_names.get(key) or
                 QKeySequence(Qt.Key(key)).toString(QKeySequence.SequenceFormat.NativeText))
        self._held_keys[key] = (label, modifiers)
        self.key_pulse(self._feedback_label())

    def key_release(self, key):
        released = self._held_keys.pop(key, None)
        if released is not None:
            label, modifiers = released
            self._key_text = "+".join(dict.fromkeys(
                [name for flag, name in _MODIFIERS if modifiers & flag] + [label]))
            self._key_position = QPointF(self.position)
            self._key_at = self._now() - self.timing.key_hold
        flag = {Qt.Key.Key_Control: Qt.KeyboardModifier.ControlModifier,
                Qt.Key.Key_Shift: Qt.KeyboardModifier.ShiftModifier,
                Qt.Key.Key_Alt: Qt.KeyboardModifier.AltModifier,
                Qt.Key.Key_Meta: Qt.KeyboardModifier.MetaModifier}.get(key)
        if flag is not None:
            self._held_buttons = {button: modifiers & ~flag for button, modifiers in self._held_buttons.items()}
            self._held_keys = {held: (label, modifiers & ~flag)
                               for held, (label, modifiers) in self._held_keys.items()}
        self._start_feedback()

    def _feedback_label(self):
        modifiers = Qt.KeyboardModifier.NoModifier
        for flags in self._held_buttons.values():
            modifiers |= flags
        for _label, flags in self._held_keys.values():
            modifiers |= flags
        labels = [name for flag, name in _MODIFIERS if modifiers & flag]
        for label, _flags in self._held_keys.values():
            for component in label.split("+"):
                if component and component not in labels:
                    labels.append(component)
        buttons = ((Qt.MouseButton.LeftButton, self.tr("ЛКМ")),
                   (Qt.MouseButton.RightButton, self.tr("ПКМ")),
                   (Qt.MouseButton.MiddleButton, self.tr("СКМ")))
        for button, label in buttons:
            if button in self._held_buttons:
                labels.append(label)
        return "+".join(labels)

    def pause(self):
        if self._paused_at is None:
            self._paused_at = self._now()
            self.timer.stop()
            self._highlight_timer.stop()
            self.pause_effects()
            self._travel_remaining = max(1, self.duration - self.clock.elapsed()) if self.resolve else None

    def resume(self):
        if self._paused_at is None:
            return
        paused = self._now() - self._paused_at
        self._paused_at = None
        if self._pulse_at is not None:
            self._pulse_at += paused
        self._click_waves = [(when + paused, point) for when, point in self._click_waves]
        if self.action_forecast is not None:
            self.action_forecast["issued_at"] += paused
        if self._key_at is not None:
            self._key_at += paused
        if self.resolve is not None and self._travel_remaining is not None:
            self.start = QPointF(self.position)
            self.duration = self._travel_remaining
            self.clock.start()
        if self._highlight_resolve is not None:
            self._highlight_timer.start()
            self._refresh_highlight()
        if self.resolve is not None or self._feedback_active():
            self.timer.start()
        self.resume_effects()
        self._request_repaint()

    def stop(self, *, keep_position=False):
        self._input_feedback.reset()
        self.timer.stop()
        self._highlight_timer.stop()
        self.resolve = None
        self._highlight_resolve = None
        self._pulse_at = self._key_at = None
        self._click_waves.clear()
        self._held_buttons.clear()
        self._held_keys.clear()
        self._observed_press = None
        self._pulse_pending_press = False
        self._paused_at = None
        self._intent = None
        self.action_forecast = None
        self.action_planned.emit(None)
        self.resume_effects()
        if keep_position:
            return
        self.target_rect = None
        self._has_position = False
        self.set_highlights(QRect())
        self.hide()

    def set_host(self, host):
        """Transfer the same pointer between owned windows without a corner jump."""
        positioned, paused = self._has_position, self._paused_at is not None
        position = self.mapToGlobal(self.position.toPoint()) if positioned else None
        self.stop()
        self.setParent(host)
        self.setGeometry(host.rect())
        if position is not None:
            self.position = QPointF(host.mapFromGlobal(position))
            self._has_position = True
        if paused:
            self.pause()

    def showEvent(self, event):
        super().showEvent(event)
        if self._input_feedback is not None:
            self._input_feedback.start()
            if self._paused_at is None and (self._motion_active() or self._feedback_active()):
                self.timer.start()

    def hideEvent(self, event):
        if self._input_feedback is not None:
            self._input_feedback.stop()
        self.timer.stop()
        self._held_buttons.clear()
        self._held_keys.clear()
        super().hideEvent(event)

    def _feedback_badge(self):
        held = self._feedback_label()
        now = self._now() if self._paused_at is None else self._paused_at
        feedback = self._key_at is not None and now - self._key_at < self.timing.key_hold + self.timing.key_feedback
        if not held and not feedback:
            return None
        label = held or self._key_text
        rectangle = self.fontMetrics().boundingRect(label).adjusted(-8, -5, 8, 5)
        position = self.position if held else self._key_position
        avoid = self.target_rect.adjusted(-6, -6, 6, 6) if self.target_rect is not None else None
        rectangle.moveTopLeft(place_near_cursor(position.toPoint(), rectangle.size(), self.rect(),
                                               gap=22, avoid=avoid))
        return label, rectangle, bool(held)

    def _effect_region(self):
        region = super()._effect_region()
        if not self._has_position:
            return region
        unit = self.fontMetrics().height() / 16
        if not self.reduced_motion:
            region |= QRegion(QRectF(self.position - QPointF(4, 4),
                                   self.position + QPointF(16 * unit + 4, 24 * unit + 4)).toAlignedRect())
        if self._held_buttons:
            region |= QRegion(QRectF(self.position - QPointF(14, 14),
                                   self.position + QPointF(14, 14)).toAlignedRect())
        now = self._now() if self._paused_at is None else self._paused_at
        for when, position in self._click_waves:
            if 0 <= now - when < self.timing.click_pulse:
                region |= QRegion(QRectF(position - QPointF(37, 37), position + QPointF(37, 37)).toAlignedRect())
        badge = self._feedback_badge()
        if badge is not None:
            region |= QRegion(badge[1].adjusted(-2, -2, 2, 2))
        return region

    @contextmanager
    def without_drawing(self):
        """Synchronous clean capture keeps input receipts and clocks intact."""
        previous = self._drawing_suppressed
        self._drawing_suppressed = True
        try:
            yield
        finally:
            self._drawing_suppressed = previous
            self._request_repaint()

    def paintEvent(self, event):
        if self._drawing_suppressed:
            return
        super().paintEvent(event)
        if not self._has_position:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._held_buttons:
            fill = QColor(YELLOW)
            fill.setAlpha(72)
            painter.setBrush(fill)
            painter.setPen(QPen(QColor("#142433"), 4))
            painter.drawEllipse(self.position, 10, 10)
            painter.setPen(QPen(YELLOW, 2))
            painter.drawEllipse(self.position, 10, 10)
        now = self._now() if self._paused_at is None else self._paused_at
        for when, position in self._click_waves:
            age = now - when
            if not 0 <= age < self.timing.click_pulse:
                continue
            fraction = age / self.timing.click_pulse
            color = QColor(YELLOW)
            color.setAlpha(220 if self.reduced_motion else round(220 * (1 - fraction)))
            radius = 16 if self.reduced_motion else 5 + 25 * (1 - (1 - fraction) ** 2)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(10, 25, 43, color.alpha()), 4))
            painter.drawEllipse(position, radius, radius)
            painter.setPen(QPen(color, 2))
            painter.drawEllipse(position, radius, radius)
        if not self.reduced_motion:
            point = self.position
            unit = self.fontMetrics().height() / 16
            painter.setPen(QPen(QColor("#142433"), 1.5))
            painter.setBrush(QColor("#ffffff"))
            painter.drawPolygon(QPolygonF([point, point + QPointF(0, 20) * unit,
                                          point + QPointF(5.5, 15.5) * unit,
                                          point + QPointF(9, 24) * unit,
                                          point + QPointF(13, 22) * unit,
                                          point + QPointF(9, 14) * unit,
                                          point + QPointF(16, 14) * unit]))
        badge = self._feedback_badge()
        if badge is not None:
            label, rectangle, held = badge
            painter.setPen(QPen(self.palette().windowText().color(), 1))
            painter.setBrush(self.palette().window().color().darker(125) if held else self.palette().window())
            painter.drawRoundedRect(rectangle, 4, 4)
            painter.setPen(self.palette().windowText().color())
            painter.drawText(rectangle, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()
