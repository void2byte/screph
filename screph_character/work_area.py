"""Active UI work asks a settled actor to move aside, never to disappear."""
from math import hypot

from PySide6.QtCore import QPointF, QRectF

from .robot_interactions.geometry import Rect
from .work_area_geometry import WORK_AREA_CLEARANCE, nearest_safe_feet, visible_envelope


class WorkAreaProtection:
    MAX_RECEIPTS = 1024
    SETTLE_SECONDS = .6
    MOVE_INTERVAL = 6.
    RETRY_INTERVAL = 1.
    MIN_MOVE_SECONDS = .9
    MAX_MOVE_SECONDS = 2.
    MOVE_SPEED = 120.

    def __init__(self, actor):
        self.actor = actor
        self.identity = None
        self._resolve = None
        self.regions = ()
        self.overlapping = False
        self.records = []
        self.dropped_receipts = 0
        self._last = None
        self._time = self._overlap_age = self._next_attempt = self._next_move = 0.
        self._pending = None

    @property
    def avoiding(self):
        return self.actor.relocation.active and self.actor.relocation.owner is self

    def _record(self, event, **data):
        self.records.append(dict(event=event, identity=str(self.identity),
            elapsed=round(self._time, 4), overlapping=self.overlapping,
            rig_opacity=self.actor.robot.opacity(), **data))
        dropped = max(0, len(self.records)-self.MAX_RECEIPTS)
        self.dropped_receipts += dropped
        del self.records[:-self.MAX_RECEIPTS]

    def protect(self, identity, resolve):
        self.identity, self._resolve = identity, resolve
        self.actor._update_foreground()

    def refresh(self):
        """Synchronous geometry only: safe during paint/command updates and pauses."""
        previous_regions = self.regions
        self.regions = tuple(QRectF(rect) for rect in self._resolve()) if self._resolve is not None else ()
        if self.regions != previous_regions:
            self._overlap_age = 0.
        envelope = visible_envelope(self.actor)
        self.overlapping = any(envelope.intersects(Rect(r.left(), r.top(), r.right(), r.bottom()))
                               for r in self.regions if not r.isEmpty())
        travelling = self.actor.relocation.active or self.actor.motion.busy
        reason = ("moving_aside" if self.avoiding else "travelling_through_work" if travelling else
                  "active_work_overlap") if self.overlapping else "safe" if self.regions else "released"
        stamp = self.identity, self.overlapping, reason
        if stamp != self._last:
            self._record("work_state", reason=reason,
                protected_regions=[[r.x(), r.y(), r.width(), r.height()] for r in self.regions],
                visible_envelope=[envelope.left, envelope.top, envelope.right, envelope.bottom])
            self._last = stamp

    def advance(self, seconds):
        """Use the actor's frame clock; explicit travel, gestures and editing have priority."""
        if seconds <= 0 or self.actor._stopped:
            return
        self._time += seconds
        actor = self.actor
        if self._pending is not None and not self.avoiding:
            self._finish_pending()
        if (not self.overlapping or actor.busy or actor.editor_position_owned
                or not actor.isVisible() or not actor.power.powered):
            self._overlap_age = 0.
            return
        self._overlap_age += seconds
        if (self._overlap_age < self.SETTLE_SECONDS or self._time < self._next_move
                or self._time < self._next_attempt):
            return
        self._next_attempt = self._time+self.RETRY_INTERVAL
        origin = actor.motion.position
        # A local correction cannot turn into another pursuit across the window.
        reach = self.MOVE_SPEED*self.MAX_MOVE_SECONDS
        search = Rect(origin.x-reach, origin.y-reach, origin.x+reach, origin.y+reach)
        protected = tuple(Rect(r.left(), r.top(), r.right(), r.bottom()).expanded(WORK_AREA_CLEARANCE)
                          for r in self.regions if not r.isEmpty())
        workload = {}
        goal = nearest_safe_feet(actor, origin, search, protected, workload=workload)
        distance = hypot(goal.x-origin.x, goal.y-origin.y) if goal is not None else 0.
        if goal is None or distance > reach or distance < .5:
            self._record("avoidance_unavailable", reason="no_local_safe_pose", endpoint_workload=workload)
            return
        duration = max(self.MIN_MOVE_SECONDS, distance/self.MOVE_SPEED)
        # Explicit boost never spends the automatic CRT quota or hides the rig.
        accepted = actor.relocate_to(QPointF(goal.x, goal.y-actor.FOOT_Y*actor.character_scale),
                                     seconds=duration, style="boost")
        if accepted:
            actor.relocation.owner = self
            self._pending = goal, self._time, str(self.identity)
            self._next_move = self._time+self.MOVE_INTERVAL
            self._overlap_age = 0.
        self._record("avoidance_started" if accepted else "avoidance_unavailable",
                     reason="active_work_overlap" if accepted else "relocation_rejected",
                     origin=[origin.x, origin.y], destination=[goal.x, goal.y],
                     duration_s=duration, distance_px=distance, method="boost", endpoint_workload=workload)

    def _finish_pending(self):
        if self._pending is not None:
            goal, started, identity = self._pending
            position = self.actor.motion.position
            reached = hypot(goal.x-position.x, goal.y-position.y) < .5
            self._record("avoidance_finished", work_identity=identity,
                         status="reached" if reached else "interrupted", duration_s=self._time-started)
            self._pending = None

    def stop(self):
        if self.avoiding:
            self.actor.relocation.cancel()
        self._finish_pending()
        self.clear()

    def clear(self):
        # A disappearing highlight must not interrupt a correction already in flight.
        self.identity, self._resolve = None, None
        self._overlap_age = 0.
        self.actor._update_foreground()
