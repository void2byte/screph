"""Read-only cursor presentation driven by the actor's cached observation."""
from PySide6.QtCore import QObject, Slot
from shiboken6 import isValid


class CachedObservationTarget:
    """Adapt scene geometry without invoking a QWidgetTarget resolver."""

    def __init__(self, actor, command_id):
        self.actor, self.command_id = actor, command_id

    def isVisible(self):
        return (isValid(self.actor)
                and self.actor.observation_state.command_id == self.command_id
                and self.actor.observation_state.phase in {"acquiring", "observed"}
                and self.actor.target_snapshot.available)

    def rect(self):
        return self.actor.mapFromScene(self.actor.target_snapshot.rect).boundingRect()

    def mapTo(self, host, point):
        return self.actor.viewport().mapTo(host, point)


class ObservationPresentation(QObject):
    """Retain lifecycle cancellation after the scenario's observe step returns."""

    def __init__(self, actor, cursor, on_changed, parent):
        super().__init__(parent)
        self.actor, self.cursor, self.on_changed = actor, cursor, on_changed
        self.command_id = None
        actor.observationChanged.connect(self._changed)
        actor.destroyed.connect(self._actor_destroyed)

    def start(self, command_id, duration):
        self.command_id = command_id
        target = CachedObservationTarget(self.actor, command_id)
        self.cursor.set_pointer_mode("read_only_observation")
        self.cursor.point(lambda: target if target.isVisible() else None,
                          duration, reduced_motion=False)
        self.actor.raise_()

    @Slot(object)
    def _changed(self, state):
        if self.command_id is None or state.command_id != self.command_id:
            return
        if state.phase in {"cancelled", "target_unavailable"}:
            # This signal is synchronous with target loss and public commands;
            # no scenario timer or another actor frame may keep the frame alive.
            self.command_id = None
            if isValid(self.cursor):
                self.cursor.stop()
        self.on_changed(state)

    @Slot()
    def _actor_destroyed(self):
        # QObject destruction cannot publish through the actor's own signal.
        # A sibling cursor can still be alive; clear it without reading actor.
        self.command_id = None
        if isValid(self.cursor):
            self.cursor.stop()

    def close(self):
        self.command_id = None
        if isValid(self.actor):
            self.actor.observationChanged.disconnect(self._changed)
            self.actor.destroyed.disconnect(self._actor_destroyed)
        self.on_changed = None
        self.deleteLater()
