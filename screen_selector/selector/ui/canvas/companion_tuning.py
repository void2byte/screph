"""The companion acts out the parameters an agent changes in the processing settings on Canvas."""

from __future__ import annotations

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF

from .companion_focus import WORK_SCALE
from .companion_target import visible_canvas

_LIMIT = 3  # older edits stay as notes at their fields
_REACH = 37.  # from the edge of the field to the middle of the figure
_FIGURE = QRectF(-30., -44., 60., 78.)
_FLIGHT = 260.  # the value is already in the field, so the way to it is short


class CompanionTuning(QObject):
    """Fly to each changed field and pull the new value out of it.

    A person who edits a field needs it, so only the edits of an agent are acted out.
    """

    def __init__(self, owner, settings):
        super().__init__(owner)
        self.owner, self.settings = owner, settings
        self._waiting = []
        self._change = None
        self._playing = False
        settings.field_edited.connect(self._edited)

    @property
    def busy(self) -> bool:
        return self._change is not None or bool(self._waiting)

    def _edited(self, change) -> None:
        self._waiting = [item for item in self._waiting if item.field != change.field]
        if not change.by_agent or not self._wanted():
            return
        self._waiting.append(change)
        del self._waiting[:-_LIMIT]
        self.owner._changed()

    def _wanted(self) -> bool:
        choices = self.owner.preferences
        return self.owner.actor is not None and choices.travel and choices.gestures

    def cancel(self) -> None:
        self._waiting.clear()
        self._change = None
        if self._playing:
            self._playing = False
            self.owner.actor.cancel_skit()

    def _field(self):
        """The changed field in the coordinates of the actor, while it is in sight."""
        rect = self.settings.field_rect(self._change) if self._change is not None else None
        if rect is None:
            return None
        actor = self.owner.actor
        corner = actor.viewport().mapFromGlobal(self._change.viewport.mapToGlobal(rect.topLeft()))
        field = QRectF(QPointF(corner), rect.size())
        return field if actor.sceneRect().contains(field) else None

    def _station(self, field, overlays):
        """Beside the field, on the right where the names of the parameters stay readable."""
        actor = self.owner.actor
        visible = visible_canvas(actor, self.owner.pane.canvas_view)
        taken = []
        for widget in overlays:
            if widget is not None and widget.isVisible():
                corner = actor.viewport().mapFromGlobal(widget.mapToGlobal(QPoint()))
                taken.append(QRectF(corner, widget.size()))
        for x in (field.right() + _REACH, field.left() - _REACH):
            point = QPointF(x, field.center().y())
            figure = _FIGURE.translated(point)
            if visible.contains(figure) and not any(figure.intersects(rect) for rect in taken):
                return point
        return None

    def follow(self, overlays) -> bool:
        """One tick. True while the figure is busy with a field."""
        actor, flight = self.owner.actor, self.owner.flight
        if self.busy and not self._wanted():
            self.cancel()
        if self._playing:
            if actor.skit.busy:
                return True
            self._playing, self._change = False, None
        if self._change is None:
            if not self._waiting:
                return False
            self._change = self._waiting.pop(0)
            self.settings.show_field(self._change)
            return True  # another step of a chain gets its geometry in the next pass of the event loop
        field = self._field()
        station = self._station(field, overlays) if field is not None else None
        if station is None:
            self._change = None
            return bool(self._waiting)
        if (flight.target - station).manhattanLength() > 2. or flight.scale != WORK_SCALE:
            flight.go(station, WORK_SCALE, speed=_FLIGHT)
        if not flight.moving:
            from screph_character import Sight

            sight = Sight(change=(self._change.before_text, self._change.after_text))
            self._playing = actor.play_skit("tune", self._field, sight)
            if not self._playing:
                self._change = None
        return True


__all__ = ["CompanionTuning"]
