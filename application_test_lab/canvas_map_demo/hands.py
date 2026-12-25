"""One set of gestures for the lesson: immediate for the check, travelling for viewers.

Both variants deliver the same Qt input to the same widgets. ``MapHands`` acts at
once; ``PresentedHands`` first moves the drawn pointer, paces the gesture and waits
for the narration. The user's own cursor and keyboard are never taken.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider
from shiboken6 import isValid

from ..canvas_actions.harness import ActionFailed
from ..guided_tour.visibility import PositionedTarget, VisibleTarget
from ..window_input import test_input

LEFT = Qt.MouseButton.LeftButton


class AreaTarget:
    """A rectangle inside a widget that the pointer outlines; empty once a node has left the map."""

    def __init__(self, widget, area):
        self.widget, self._area = widget, area

    def area(self):
        try:
            return self._area()
        except ActionFailed:
            return QRect()

    def rect(self):
        return QRect(QPoint(), self.area().size())

    def mapTo(self, parent, point):
        return self.widget.mapTo(parent, self.area().topLeft() + point)


def _slider_option(slider):
    option = QStyleOptionSlider()
    slider.initStyleOption(option)
    return option


def slider_point(slider, value):
    """Centre of the handle when the slider shows ``value``."""
    style, option = slider.style(), _slider_option(slider)
    groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, slider)
    handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, slider)
    span = groove.width() - handle.width()
    offset = QStyle.sliderPositionFromValue(slider.minimum(), slider.maximum(), value, span, option.upsideDown)
    return QPoint(groove.left() + offset + handle.width() // 2, handle.center().y())


class MapHands:
    presenting = False

    def __init__(self, ex):
        self.ex = ex
        self._under = None

    def _arrive(self, widget):
        """The widget the pointer left forgets it: no hint or highlight stays behind."""
        last, self._under = self._under, widget
        if last is not None and last is not widget and isValid(last):
            QApplication.sendEvent(last, QEvent(QEvent.Type.Leave))

    # --- pacing: only viewers need it ----------------------------------------------------
    def pause(self, seconds):
        yield self.ex.settle(0.02)

    def cue(self, fraction):
        """A position in the current sentence; the check never waits for speech."""
        if False:
            yield

    # --- pointer -------------------------------------------------------------------------
    def point(self, widget, position=None, area=None):
        self._hover(widget, position, area)
        yield self.ex.settle(0.03)

    def _hover(self, widget, position, area):
        local = position() if position is not None else area().center() if area is not None else widget.rect().center()
        self._arrive(widget)
        test_input().move(widget, QPoint(local))

    def enter(self, widget, position):
        """The pointer comes over a widget that reacts to it (a stack of frames)."""
        local = QPointF(position())
        self._arrive(widget)
        QApplication.sendEvent(widget, QEnterEvent(
            local, QPointF(widget.mapTo(widget.window(), local.toPoint())), QPointF(widget.mapToGlobal(local.toPoint()))))
        yield self.ex.settle(0.03)

    def leave(self, widget):
        QApplication.sendEvent(widget, QEvent(QEvent.Type.Leave))
        yield self.ex.settle(0.03)

    def click(self, widget, position=None):
        test_input().click(widget, QPoint(position()) if position is not None else widget.rect().center(), LEFT)
        yield self.ex.settle(0.03)

    def drag(self, widget, start, end, seconds=1.5):
        """One held gesture between two points of a widget; returns after the release."""
        start, end = QPointF(start), QPointF(end)
        hand = test_input()
        hand.press(widget, start.toPoint(), LEFT)
        for step in range(1, 11):
            hand.move(widget, (start + (end - start) * step / 10).toPoint(), buttons=LEFT)
        hand.release(widget, end.toPoint(), LEFT)
        yield self.ex.settle(0.03)

    def wheel(self, widget, position, delta):
        test_input().wheel(widget, QPoint(position()), delta)
        yield self.ex.settle(0.03)

    def pinch(self, widget, anchor, turn, steps=8):
        """A touchpad zoom by a part of one wheel notch; ``anchor`` gets the factor still to go."""
        delta = round(120 * turn / steps)
        for left in range(steps, 0, -1) if delta else ():
            test_input().wheel(widget, QPoint(anchor(2 ** (delta * left / 120))), delta)
            yield self.ex.settle(0.03)

    def slide(self, slider, value, seconds=1.2):
        """Take the handle and move it, as a user does."""
        yield from self.drag(slider, slider_point(slider, slider.value()), slider_point(slider, value), seconds)

    def key(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier, *, send=None):
        if send is None:
            test_input().key(widget, key, modifiers)
        else:
            send(key, modifiers)
        yield self.ex.settle(0.03)

    # --- popups --------------------------------------------------------------------------
    def choose_view(self, button, title):
        """The list of map views: open it, take one entry by its text."""
        menu = yield from self._open_menu(button)
        action = next((item for item in menu.actions() if item.text().replace("&", "") == title), None)
        if action is None:
            raise AssertionError("No map view " + title)
        yield from self._take(menu, action)
        yield self.ex.wait(lambda: not menu.isVisible(), "Список представлений закрылся", 5)

    def _open_menu(self, button):
        # QToolButton opens its menu in a nested event loop, which would stop this
        # cooperative route; the same menu opens under the button without one.
        menu = button.menu()
        menu.popup(button.mapToGlobal(QPoint(0, button.height())))
        yield self.ex.wait(menu.isVisible, "Список представлений открыт", 5)
        return menu

    def _take(self, menu, action):
        test_input().click(menu, menu.actionGeometry(action).center(), LEFT)
        yield self.ex.settle(0.05)

    def inside(self, popup):
        """Work inside a popup window until ``outside``."""
        if False:
            yield

    def outside(self):
        if False:
            yield


class PresentedHands(MapHands):
    presenting = True

    def __init__(self, ex):
        super().__init__(ex)
        self.presentation = ex.presentation
        self.cursor = ex.presentation.cursor
        self._home = None

    @property
    def _host(self):
        return self.cursor.parentWidget()

    def pause(self, seconds):
        yield self.ex.settle(seconds * 100 / self.ex.parameters.get("speed_percent", 100))

    def cue(self, fraction):
        from ..program_overview.cues import wait_for_cue
        yield from wait_for_cue(self.ex, fraction)

    def _travel(self, target, widget):
        self._arrive(widget)
        name = widget.objectName() or type(widget).__name__
        host = self._host
        from ..demo_timing import emit_timing
        seconds = self.cursor.point(lambda: VisibleTarget(target, host, allow_disabled=True),
                                    round(self.presentation.timing.pointer_move * 1000),
                                    reduced_motion=self.ex.parameters.get("reduced_motion", False)) / 1000
        emit_timing(self.ex, "pointer_start", target=name, planned_s=round(seconds, 3))
        yield self.ex.settle(seconds)
        self.cursor.finish_point()
        emit_timing(self.ex, "pointer_end", target=name)

    def _target(self, widget, position, area):
        if area is not None:
            return AreaTarget(widget, area)
        return PositionedTarget(widget, lambda: QPoint(position())) if position is not None else widget

    def point(self, widget, position=None, area=None):
        yield from self._travel(self._target(widget, position, area), widget)
        yield from super().point(widget, position, area)

    def enter(self, widget, position):
        yield from self._travel(self._target(widget, position, None), widget)
        yield from super().enter(widget, position)

    def click(self, widget, position=None):
        yield from self._travel(self._target(widget, position, None), widget)
        yield self.ex.settle(self.presentation.timing.before_click)
        self.cursor.click_pulse()
        hand, local = test_input(), QPoint(position()) if position is not None else widget.rect().center()
        hand.press(widget, local, LEFT)
        yield self.ex.settle(self.presentation.timing.click_hold)
        if isValid(widget):
            hand.release(widget, local, LEFT)
        yield self.ex.settle(self.presentation.timing.feedback)

    def drag(self, widget, start, end, seconds=1.5):
        start, end = QPointF(start), QPointF(end)
        yield from self._travel(PositionedTarget(widget, start.toPoint), widget)
        yield self.ex.settle(self.presentation.timing.before_click)
        hand, host, last = test_input(), self._host, [start]
        self.cursor.click_pulse()
        hand.press(widget, start.toPoint(), LEFT)

        def place(progress):
            progress = progress * progress * (3 - 2 * progress)
            return start + (end - start) * progress

        def follow(progress):
            last[0] = place(progress)
            hand.move(widget, last[0].toPoint(), buttons=LEFT)

        try:
            self.cursor.trace(
                lambda progress: VisibleTarget(PositionedTarget(widget, lambda: place(progress).toPoint()), host,
                                               allow_disabled=True),
                round(seconds * 1000), on_progress=follow,
                reduced_motion=self.ex.parameters.get("reduced_motion", False))
            yield self.ex.wait(lambda: not self.cursor.tracing, "Указатель закончил перетаскивание", seconds + 10)
            if self.cursor.trace_error:
                raise RuntimeError(self.cursor.trace_error)
            follow(1.0)
        finally:
            if self.cursor.tracing:
                self.cursor.stop()
            if isValid(widget):
                hand.release(widget, last[0].toPoint(), LEFT)
        yield self.ex.settle(self.presentation.timing.feedback)

    def wheel(self, widget, position, delta):
        test_input().wheel(widget, QPoint(position()), delta)
        yield self.ex.settle(0.22)

    def key(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier, *, send=None):
        from PySide6.QtCore import QKeyCombination
        from PySide6.QtGui import QKeySequence
        self.cursor.key_pulse(QKeySequence(QKeyCombination(modifiers, key)).toString(
            QKeySequence.SequenceFormat.NativeText))
        yield from super().key(widget, key, modifiers, send=send)
        yield self.ex.settle(self.presentation.timing.key_feedback)

    def _open_menu(self, button):
        yield from self._travel(button, button)
        yield self.ex.settle(self.presentation.timing.before_click)
        self.cursor.click_pulse()
        yield self.ex.settle(self.presentation.timing.click_hold)
        menu = yield from super()._open_menu(button)
        yield from self.inside(menu)
        return menu

    def _take(self, menu, action):
        try:
            menu.setActiveAction(action)
            yield from self._travel(AreaTarget(menu, lambda: menu.actionGeometry(action)), menu)
            yield self.ex.settle(self.presentation.timing.before_click)
            self.cursor.click_pulse()
            yield self.ex.settle(self.presentation.timing.click_hold)
        finally:
            yield from self.outside()
        yield from super()._take(menu, action)

    def inside(self, popup):
        if self._home is None:
            self._home = self._host
        self.cursor.set_host(popup)
        if False:
            yield

    def outside(self):
        if self._home is not None and isValid(self._home):
            self.cursor.set_host(self._home)
        self._home = None
        if False:
            yield
