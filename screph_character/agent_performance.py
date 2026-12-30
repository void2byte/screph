"""Short, interruptible gestures for the small character. No application or window state."""

from __future__ import annotations

from PySide6.QtCore import QPointF


class MonitorPerformance:
    """Settle beside a screen, lift to inspect it and lower the hand when the beam is gone."""

    SCALE = .36
    SPEED = 184.

    def __init__(self, actor, flight):
        self.actor, self.flight = actor, flight
        self.identity = None
        self.started = None
        self._hover = False
        self._raise_at = 0.
        self._idle = False

    def release(self):
        self.identity = self.started = None
        self._hover = False
        self._relax()
        self.actor.set_facing("auto")
        self.actor.clear_look()

    def _relax(self):
        if self.actor.mode != "idle":
            self.actor.command("idle")

    def advance(self, now, identity, station, aim, resolve, *, ready, light, gestures, idle, inspecting, lift):
        actor = self.actor
        if identity != self.identity:
            self.identity = identity
            self.started = None
            self._hover = False
            self._relax()
            actor.clear_look()
            actor.emotion("focused", seconds=1.2)
            self._raise_at = now + 12.
        if self._idle != idle:
            self._idle = idle
            self._hover = False
            self._raise_at = now + 12.
        # Idle inspection stays on the right, with a large gap between short changes of height.
        if idle and not inspecting and now >= self._raise_at and not self.flight.moving and self.started is not None:
            self._hover = not self._hover
            self._raise_at = now + (3.4 if self._hover else 15.)
            actor.emotion("curious" if self._hover else "friendly", seconds=1.2)
        # A moving pointer directs the hand, never the character's position.
        aloft = ready and (self.started is None or now - self.started < 2.8
                           or actor.agent_effects.frame is not None or idle and self._hover)
        anchor = station - QPointF(0., min(48., max(12., lift))) if aloft else station
        if (self.flight.target - anchor).manhattanLength() > 2. or self.flight.scale != self.SCALE or (
                not self.flight.moving and (actor.robot.pos() - anchor).manhattanLength() > 2.):
            self.flight.go(anchor, self.SCALE, speed=self.SPEED)
        if actor.facing.view != "left":
            actor.set_facing("left")
        actor.look_at(lambda: actor.agent_effects.aim or aim(), identity=identity)
        if not ready or self.flight.moving and self.started is None:
            return
        if self.started is None:
            self.started = now
            if light:
                actor.show_agent_effect(identity, resolve)
        elapsed = now - self.started
        if gestures and (.16 < elapsed < 1.65 or inspecting and not self.flight.moving):
            actor.point_at(lambda: actor.agent_effects.aim or aim(), identity=identity)
        elif actor.mode == "point":
            actor.command("idle")


class ContactGestures:
    """Look up on a visit. Acknowledge a message only after the actual delivery result."""

    def __init__(self, actor):
        self.actor = actor
        self._next_wave = 0.

    def greet(self, now):
        self.actor.set_facing("auto")
        self.actor.emotion("curious", seconds=1.2)
        if now >= self._next_wave:
            self.actor.wave(seconds=1.1)
            self._next_wave = now + 16.

    def listen(self, active):
        if active:
            self.actor.command("idle")
            self.actor.emotion("focused", seconds=30.)
        else:
            self.actor.clear_emotion()

    def received(self, ok):
        self.actor.react("success" if ok else "error")
        if ok:
            self.actor.gesture("thumbs_up", seconds=1.35)
