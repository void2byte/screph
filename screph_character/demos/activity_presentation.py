"""Explicit action scopes around an existing demonstration presentation.

The original presentation keeps its cursor, timing, barriers and lifecycle.
Only executing an action generator opens follower activity;
creating a generator or displaying text does not. No cursor signal is observed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt

if TYPE_CHECKING:
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation


def _position_region(widget, position):
    if position is None:
        return None

    def region():
        point = QPointF(position())
        return QRectF(point.x() - 5, point.y() - 5, 11, 11).intersected(
            QRectF(widget.rect()))

    return region


class ActivityPresentation:
    """Compose a DemoPresentation with a ``begin(widget, kind, region)/end`` follower.

    ``region`` is an optional lazy rectangle in the target widget's local
    coordinates. Internal calls such as the original click's point operation
    remain within one outer action scope. The wrapper neither creates a second
    presentation nor registers another deferred presentation cleanup.
    """

    def __init__(self, original: DemoPresentation, follower):
        self.original = original
        self.follower = follower

    @property
    def timing(self):
        return self.original.timing

    @timing.setter
    def timing(self, value):
        self.original.timing = value

    @property
    def cursor(self):
        return self.original.cursor

    @property
    def overlay(self):
        return self.original.overlay

    @property
    def host(self):
        return self.original.host

    @property
    def ex(self):
        return self.original.ex

    @property
    def panel_focus(self):
        return self.original.panel_focus

    @property
    def parameters(self):
        return self.original.parameters

    def set_host(self, host):
        return self.original.set_host(host)

    def present(self, title, text):
        return self.original.present(title, text)

    def avoid(self, widget):
        return self.original.avoid(widget)

    def close(self):
        return self.original.close()

    def _settle(self, seconds):
        return self.original._settle(seconds)

    def _click_widget(self, widget, *, position=None,
                      modifiers=Qt.KeyboardModifier.NoModifier):
        return self.original._click_widget(widget, position=position, modifiers=modifiers)

    def _action(self, widget, kind, action, *, region=None):
        token = self.follower.begin(widget, kind=kind, region=region)
        try:
            return (yield from action())
        finally:
            self.follower.end(token)

    def point(self, widget, *, position=None, allow_disabled=False):
        return (yield from self._action(
            widget, "point",
            lambda: self.original.point(widget, position=position, allow_disabled=allow_disabled),
            region=_position_region(widget, position)))

    def click(self, widget, *, position=None,
              modifiers=Qt.KeyboardModifier.NoModifier, after_click=None):
        return (yield from self._action(
            widget, "click", lambda: self.original.click(
                widget, position=position, modifiers=modifiers, after_click=after_click),
            region=_position_region(widget, position)))

    def key(self, widget, key, *, modifiers=Qt.KeyboardModifier.NoModifier):
        return (yield from self._action(
            widget, "key", lambda: self.original.key(widget, key, modifiers=modifiers)))

    def choose(self, widget, value, *, role=Qt.ItemDataRole.UserRole, index=None):
        return (yield from self._action(
            widget, "choose", lambda: self.original.choose(widget, value, role=role, index=index)))

    def processing_method(self, panel, key):
        return (yield from self._action(
            panel.single_method_box, "choose", lambda: self.original.processing_method(panel, key)))

    def processing_view(self, panel, key):
        return (yield from self._action(
            panel.processing_view_tabs, "choose", lambda: self.original.processing_view(panel, key)))

    def reveal(self, review, index, label=""):
        viewport = review.viewport()
        bounds = review.regions[index].bounds

        def region():
            scene_rect = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
            return review.viewportTransform().mapRect(scene_rect).intersected(QRectF(viewport.rect()))

        return (yield from self._action(
            viewport, "reveal", lambda: self.original.reveal(review, index, label), region=region))
