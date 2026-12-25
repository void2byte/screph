"""Bounded visual feedback for receipts already applied by domain owners.

Resolvers and reveal callbacks come from local UI owners. This module sends no
input and never applies, delays, replays, or reverses the domain action.
"""

from collections import deque
from dataclasses import dataclass
from itertools import islice
from typing import Callable

from PySide6.QtCore import QObject, QPoint, QRect, QThread, QTimer, Qt, Signal, QElapsedTimer
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QWidget
from shiboken6 import isValid

from .cursor_placement import place_near_cursor
from .demo_timing import DemoTiming
from .highlight_overlay import visible_widget_global_rect
from .presentation_cursor import DemoCursor


MAX_STEPS = 12
MAX_TEXT = 512


@dataclass(frozen=True)
class ActionPresentationStep:
    host: QWidget
    resolve: Callable[[], object]
    text: str
    is_current: Callable[[], bool] | None = None
    reveal: Callable[[], object] | None = None

    def __post_init__(self):
        if not isinstance(self.host, QWidget) or not callable(self.resolve):
            raise TypeError("Presentation steps require a widget host and local target resolver")
        if not isinstance(self.text, str):
            raise TypeError("Presentation text must be a string")
        if any(value is not None and not callable(value) for value in (self.is_current, self.reveal)):
            raise TypeError("Presentation guards and reveal callbacks must be callable")
        object.__setattr__(self, "text", self.text[:MAX_TEXT])


class ActionPresentation(QObject):
    step_presented = Signal(int, object)
    step_settled = Signal(int, object)
    finished = Signal()

    def __init__(self, parent=None, *, reduced_motion=False, timing=None):
        self._require_gui_thread()
        super().__init__(parent)
        self.reduced_motion = bool(reduced_motion)
        self.timing = timing or DemoTiming().with_overrides(
            reason="Applied Agent receipts use short pointer travel and bounded caption reading holds",
            pointer_move=0.35, pointer_min_move=0.08, feedback=0.7, reading_multiplier=0.45)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._clock = QElapsedTimer()
        self._queue = deque()
        self._current = None
        self._generation = 0
        self._deadline_ms = 0
        self._settled = False
        self._cursor = None
        self._caption = None
        # View widgets belong to their visible host, which may differ from the
        # QObject owner. Owner teardown must release those widgets as well.
        self.destroyed.connect(lambda: self._owner_destroyed())

    @staticmethod
    def _require_gui_thread():
        app = QApplication.instance()
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError("Action presentation requires the GUI thread")

    @property
    def active(self):
        return self._current is not None or bool(self._queue)

    @property
    def cursor(self):
        return self._cursor

    @property
    def caption(self):
        return self._caption

    def present(self, steps):
        """Replace previous feedback; callers supply only applied receipts."""
        self._require_gui_thread()
        self.cancel()
        bounded = tuple(islice(steps, MAX_STEPS))
        if any(not isinstance(step, ActionPresentationStep) for step in bounded):
            raise TypeError("Expected ActionPresentationStep values")
        self._queue.extend(enumerate(bounded))
        self._advance()

    def cancel(self):
        self._require_gui_thread()
        self._generation += 1
        self._timer.stop()
        self._queue.clear()
        self._current = None
        self._settled = False
        self._release_views()

    def _release_views(self):
        for widget in (self._cursor, self._caption):
            if widget is not None and isValid(widget):
                try:
                    if isinstance(widget, DemoCursor):
                        widget.stop()
                    widget.hide()
                    widget.deleteLater()
                except RuntimeError:
                    pass  # Host teardown may already have destroyed a child.
        self._cursor = self._caption = None

    def _owner_destroyed(self):
        self._queue.clear()
        self._current = None
        self._release_views()

    def _resolve(self, step, *, allow_hidden=False):
        generation = self._generation
        try:
            if not isValid(step.host) or (not allow_hidden and not step.host.isVisible()):
                return None
            if step.is_current is not None and not step.is_current():
                return None
            target = step.resolve()
            if generation != self._generation or not isValid(self):
                return None
            if isinstance(target, QWidget) and not isValid(target):
                return None
            if target is None or (hasattr(target, "is_alive") and not target.is_alive()):
                return None
            if not allow_hidden and not target.isVisible():
                return None
            if not allow_hidden and isinstance(target, QWidget):
                rectangle = visible_widget_global_rect(target, step.host)
                if rectangle.isEmpty():
                    return None
                # Our own overlays ignore input. A sibling over the target's
                # visible centre must not receive a frame suggesting a result
                # the user cannot see. Reveal callbacks get the first chance.
                hit = step.host.childAt(step.host.mapFromGlobal(rectangle.center()))
                if hit is None and target is step.host:
                    hit = target
                if (not target.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                        and hit is not target and not (hit is not None and target.isAncestorOf(hit))):
                    return None
            if not all(callable(getattr(target, method, None)) for method in ("rect", "mapTo")):
                return None
            if not isinstance(target, QWidget):
                rectangle, origin = target.rect(), target.mapTo(step.host, QPoint())
                if not isinstance(rectangle, QRect) or not rectangle.isValid() or not isinstance(origin, QPoint):
                    return None
            return target
        except Exception:
            # Resolver failures are presentation omissions, never action errors.
            return None

    def _views_for(self, host):
        if self._cursor is not None and isValid(self._cursor) and self._cursor.parentWidget() is host:
            return
        self._release_views()
        self._cursor = DemoCursor(host, timing=self.timing)
        self._cursor.setObjectName("agentActionCursor")
        self._caption = QLabel(host)
        self._caption.setObjectName("agentActionCaption")
        self._caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._caption.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._caption.setTextFormat(Qt.TextFormat.PlainText)
        self._caption.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._caption.setWordWrap(True)
        self._caption.setAutoFillBackground(True)
        self._caption.setFrameShape(QFrame.Shape.StyledPanel)
        self._caption.hide()

    def _advance(self):
        self._timer.stop()
        self._current = None
        self._settled = False
        if self._cursor is not None and isValid(self._cursor):
            self._cursor.stop(keep_position=True)
        if self._caption is not None and isValid(self._caption):
            self._caption.hide()
        generation = self._generation
        while self._queue:
            index, step = self._queue.popleft()
            target = self._resolve(step, allow_hidden=True)
            if generation != self._generation or not isValid(self):
                return
            if target is None:
                continue
            try:
                if step.reveal is not None and step.reveal() is False:
                    continue
            except Exception:
                continue
            if generation != self._generation or not isValid(self):
                return
            # Reveal can scroll, reflow or reconstruct controls. Re-resolve from
            # the owner now and on every tracking tick, never retain a QRect.
            target = self._resolve(step)
            if generation != self._generation or not isValid(self):
                return
            if target is None:
                continue
            self._views_for(step.host)
            self._current = (index, step)
            self._caption.setText(step.text)
            try:
                self._cursor.point(lambda: self._resolve(step), round(self.timing.pointer_move * 1000),
                                   reduced_motion=self.reduced_motion)
            except RuntimeError:
                if generation != self._generation or not isValid(self):
                    return
                self._current = None
                continue
            if generation != self._generation or not isValid(self):
                return
            if self._cursor.target_rect is None:
                self._current = None
                continue
            reading = min(4.0, max(self.timing.feedback, self.timing.reading_seconds(step.text)))
            self._deadline_ms = max(1, round(reading * 1000))
            self._place_caption()
            self._timer.start()
            self.step_presented.emit(index, step)
            if generation == self._generation and isValid(self) and self._current == (index, step):
                self._settle_current()
            return
        self._release_views()
        self.finished.emit()

    def _place_caption(self):
        if self._current is None or self._cursor is None or not isValid(self._cursor):
            return
        host = self._current[1].host
        caption = self._caption
        if not isValid(host) or caption is None or not isValid(caption):
            return
        if self._cursor.target_rect is None or not caption.text():
            caption.hide()
            return
        metrics = caption.fontMetrics()
        margin = max(4, metrics.height() // 3)
        caption.setContentsMargins(margin, margin, margin, margin)
        # Qt includes its frame, style and automatic text indent in this hint.
        # FontMetrics alone can underestimate even a short single-line cue.
        caption.setWordWrap(False)
        natural_width = caption.sizeHint().width()
        caption.setWordWrap(True)
        width = min(max(1, host.width()-2*margin), max(1, metrics.averageCharWidth()*48),
                    natural_width)
        height = max(metrics.height()+2*margin, caption.heightForWidth(width))
        caption.resize(width, min(height, max(1, host.height()-2*margin)))
        bounds = host.rect().adjusted(margin, margin, -margin, -margin)
        anchor = self._cursor.target_rect.center()
        caption.move(place_near_cursor(anchor, caption.size(), bounds, gap=metrics.height(),
                                       avoid=self._cursor.target_rect.adjusted(-6, -6, 6, 6),
                                       prefer_above=True))
        caption.show()
        caption.raise_()

    def _settle_current(self):
        """Start reading only after travel reaches the current live geometry."""
        if self._settled or self._current is None:
            return
        index, step = self._current
        generation = self._generation
        target = self._resolve(step)
        if generation != self._generation or not isValid(self):
            return
        cursor = self._cursor
        if target is None or cursor is None or not isValid(cursor):
            self._advance()
            return
        # The pointer and owner timers can be delivered in either order after
        # a GUI stall. Refresh its existing visual motion before judging arrival.
        try:
            cursor._refresh()
        except RuntimeError:
            if generation == self._generation and isValid(self):
                self._advance()
            return
        if generation != self._generation or not isValid(self):
            return
        rectangle = cursor.target_rect
        if rectangle is None or not cursor.isVisible():
            self._advance()
            return
        if cursor.resolve is not None:
            return
        center = rectangle.center()
        if abs(cursor.position.x()-center.x()) > 1 or abs(cursor.position.y()-center.y()) > 1:
            # Geometry may move between the final travel tick and this owner
            # tick. Retarget before first arrival; holding feedback keeps the
            # established stationary pointer behavior during later scrolling.
            try:
                cursor.point(lambda: self._resolve(step), round(self.timing.pointer_move * 1000),
                             reduced_motion=self.reduced_motion)
            except RuntimeError:
                if generation == self._generation and isValid(self):
                    self._advance()
            return
        self._place_caption()
        self._settled = True
        self.step_settled.emit(index, step)
        if generation == self._generation and isValid(self) and self._current == (index, step):
            # Capturing a screenshot or another synchronous observer must not
            # consume the caption's entire readable hold before the GUI paints.
            self._clock.start()

    def _tick(self):
        if self._current is None:
            return
        step = self._current[1]
        generation = self._generation
        target = self._resolve(step)
        if generation != self._generation or not isValid(self):
            return
        if target is None or self._cursor is None or not isValid(self._cursor):
            self._advance()
            return
        self._place_caption()
        if not self._settled:
            self._settle_current()
            return
        if self._clock.elapsed() >= self._deadline_ms:
            self._advance()
