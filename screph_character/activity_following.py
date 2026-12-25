"""Action-scoped attention and platform selection, independent of the script host."""
from collections import OrderedDict, deque
from dataclasses import dataclass
from math import hypot
from time import perf_counter
from weakref import ref

from PySide6.QtCore import QPoint, QPointF, QRectF
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from .activity_policy import ActivityPolicy
from .activity_surfaces import choose_landing, resolve_landing, landing_under_feet
from .proximity import choose_proximity_pose
from .robot_interactions.geometry import Point, Rect, body_rect, colliding, inside
from .work_area_geometry import WORK_AREA_CLEARANCE, visible_envelope


@dataclass
class _Scope:
    widget: object
    region: object
    kind: str
    registered: bool = False
    region_key: object = None
    cached_region: Rect | None = None
    protected: object = None
    protected_regions: tuple = ()
    stop_choice: str = "landing"
    stop_choice_index: int = 0
    stop_applied: bool = False


class ActivityFollower:
    """Observe generator BEGIN/END scopes; idle cursor positions are not work.

    Supply the same active clock and actor as the owning animation loop. No
    timers or blocking waits are created. A move callback may record the cue;
    it receives a scene anchor and keyword seconds, and returns acceptance.
    """
    RETRY_INTERVAL = 1.
    def __init__(self, actor, clock, *, move=None, proximity_fraction=None, travel_seconds=.5):
        if not .2 <= travel_seconds <= 2.:
            raise ValueError("Activity travel duration must be between .2 and 2 seconds")
        self._actor, self._clock, self._move = actor, clock, move
        self.travel_seconds = travel_seconds
        initial = actor()
        bounds = self._bounds(initial) or Rect(0, 0, 1, 1)
        self.policy = ActivityPolicy(bounds=bounds, proximity_fraction=proximity_fraction)
        self._scopes = OrderedDict()
        self._serial = 0
        self._stop_serial = 0
        self._pending = None
        self._pending_record = None
        self._next_attempt = 0.
        self.records = deque(maxlen=128)
        self.diagnostics = dict(batches=0, attempts=0,
                                last_status="idle", last_quadrant=None,
                                last_batch_attempts=0, last_planning_ms=0., max_planning_ms=0.)

    def reset(self):
        """Reset for a new host or a rebased active clock."""
        self._cancel_pending()
        self._scopes.clear()
        self.policy.reset()
        self._next_attempt = 0.

    def _measure_attempt(self, started, *, status, attempts, quadrant):
        milliseconds = (perf_counter() - started) * 1000
        stats = self.diagnostics
        stats.update(last_status=status, last_quadrant=list(quadrant),
                     last_batch_attempts=attempts, last_planning_ms=round(milliseconds, 3),
                     max_planning_ms=round(max(milliseconds, stats["max_planning_ms"]), 3))
        stats["batches"] += 1
        stats["attempts"] += attempts

    def clear_scopes(self):
        """Clear scene activity while retaining quarter attention and cooldown."""
        self._cancel_pending()
        self._scopes.clear()
        self.policy.clear_scopes(self._clock())

    @staticmethod
    def _bounds(actor):
        if actor is None or not isValid(actor):
            return None
        bounds = actor.world.snapshot_near(body_rect(actor.motion.position, actor.body)).bounds
        return bounds if bounds.width > 0 and bounds.height > 0 else None

    def begin(self, widget, *, kind="action", region=None, protected=None):
        self._serial += 1
        token = self._serial
        if self.policy.proximity_fraction is not None:
            self._next_attempt = 0.
        if isinstance(widget, QWidget) and isValid(widget):
            actor = self._actor()
            bounds = self._bounds(actor)
            if bounds is not None:
                self.policy.set_bounds(bounds, self._clock())
            while len(self._scopes) >= self.policy.max_scopes:
                self.end(next(iter(self._scopes)))
            # Balanced pairs are deterministic semantic stops, not frame samples.
            self._stop_serial += 1
            choice = "landing" if self._stop_serial % 2 else "hover"
            self._scopes[token] = _Scope(ref(widget), region, kind, protected=protected,
                stop_choice=choice, stop_choice_index=self._stop_serial)
            self._refresh(token, self._scopes[token], self._clock())
        return token

    def end(self, token):
        scope = self._scopes.pop(token, None)
        if scope is not None and self._pending is not None and self._pending[3] is scope:
            self._cancel_pending()
        if scope is not None and scope.registered:
            self.policy.end(token, self._clock())

    def retarget(self, token, *, kind):
        """Refine one semantic action without ending its accepted relocation."""
        scope = self._scopes.get(token)
        if scope is not None:
            scope.kind = kind

    def _region(self, scope, actor):
        widget = scope.widget()
        if (widget is None or not isValid(widget) or not isValid(actor)
                or not actor.world._belongs(widget) or not widget.isVisibleTo(actor.world.root)):
            return None
        transform = actor.viewportTransform()
        if (not transform.isAffine() or abs(transform.m12()) > 1e-9
                or abs(transform.m21()) > 1e-9 or transform.m11() <= 0 or transform.m22() <= 0):
            return None
        local = QRectF(scope.region() if scope.region is not None else widget.rect())
        if local.isEmpty() or not QRectF(widget.rect()).contains(local):
            return None
        stamp = actor.world.geometry_stamp(scope.cached_region)
        region_key = stamp, local
        if scope.region_key == region_key:
            return scope.cached_region
        root = actor.world.root
        rect = local.translated(QPointF(widget.mapTo(root, QPoint())))
        rect = rect.intersected(actor.world._root_visible_rect(widget))
        host, inverse, offset, _ = actor.world._coordinates()
        rect = rect.intersected(host)
        if rect.isEmpty():
            return None
        scope.cached_region = actor.world._scene_rect(rect, inverse, offset)
        scope.region_key = actor.world.geometry_stamp(scope.cached_region), local
        return scope.cached_region

    def _refresh(self, token, scope, now):
        actor = self._actor()
        rectangle = self._region(scope, actor) if actor is not None else None
        if rectangle is None:
            if scope.registered:
                self.policy.end(token, now)
                scope.registered = False
            return
        old_protected = scope.protected_regions
        if scope.protected is None:
            scope.protected_regions = (rectangle,)
        else:
            mapped = self._region(_Scope(scope.widget, scope.protected, scope.kind), actor)
            scope.protected_regions = (mapped,) if mapped is not None else ()
        if old_protected != scope.protected_regions:
            self._next_attempt = 0.
        if scope.registered:
            self.policy.update(token, rectangle, now)
        else:
            self.policy.begin(token, rectangle, now)
            scope.registered = True

    def _cancel_pending(self):
        if self._pending is not None:
            actor, _, _, _, _, _ = self._pending
            if isValid(actor) and actor.relocation.owner is self:
                actor.relocation.cancel()
            self._pending = None
            if self._pending_record is not None:
                self._pending_record["status"] = "cancelled"
            self._pending_record = None

    @staticmethod
    def _quarter_exclusions(bounds, quarter):
        """Use surface selection's rectangular exclusions to keep a full body in quarter."""
        candidates = (Rect(bounds.left, bounds.top, quarter.left, bounds.bottom),
                      Rect(quarter.right, bounds.top, bounds.right, bounds.bottom),
                      Rect(bounds.left, bounds.top, bounds.right, quarter.top),
                      Rect(bounds.left, quarter.bottom, bounds.right, bounds.bottom))
        return tuple(rect for rect in candidates if rect.width > 0 and rect.height > 0)

    @staticmethod
    def _hover_goal(actor, quarter, protected, search_region):
        world = actor.world.snapshot_near(search_region.expanded(actor.body.width, actor.body.height))
        width, height = actor.body.half_width, actor.body.height
        center = Point((quarter.left + quarter.right) / 2,
                       (quarter.top + quarter.bottom) / 2)
        # Rectangular exclusions produce a finite set of local endpoint poses.
        # The travelled segment is intentionally not tested against UI solids.
        low_x, high_x = max(search_region.left, quarter.left + width), min(search_region.right, quarter.right - width)
        low_y, high_y = max(search_region.top, quarter.top + height), min(search_region.bottom, quarter.bottom)
        if low_x > high_x or low_y > high_y:
            return None
        candidates = [Point(x, y) for x in (low_x, center.x, high_x)
                      for y in (low_y, center.y, high_y)]
        # Four nearby solids and the active target give at most 29 candidates.
        neighbours = sorted((obstacle.rect for obstacle in world.obstacles),
                            key=lambda rect: ((rect.left+rect.right)/2-center.x)**2
                                             + ((rect.top+rect.bottom)/2-center.y)**2)[:4]
        for rect in (protected[0], *neighbours):
            candidates.extend((Point(rect.left-width-1, center.y),
                               Point(rect.right+width+1, center.y),
                               Point(center.x, rect.top-1),
                               Point(center.x, rect.bottom+height+1)))
        safe = [p for p in candidates if search_region.contains(p) and inside(p, actor.body, quarter)
                and not colliding(p, actor.body, world)
                and not any(body_rect(p, actor.body).intersects(rect) for rect in protected)]
        return min(safe, key=lambda p: ((p.x-center.x)**2 + (p.y-center.y)**2,
                         (p.x-actor.motion.position.x)**2 + (p.y-actor.motion.position.y)**2,
                         p.x, p.y), default=None)

    def _destination(self, actor, proposal):
        """Choose one local final pose, preferring a real platform to hovering."""
        if proposal.proximity_region is not None:
            scope = self._scopes[proposal.key]
            self.diagnostics["last_endpoint_workload"] = {}
            return choose_proximity_pose(actor, proposal.region, proposal.proximity_region,
                protected=scope.protected_regions, prefer_landing=scope.stop_choice == "landing",
                workload=self.diagnostics["last_endpoint_workload"])
        quarter = proposal.quadrant_region
        scope = self._scopes[proposal.key]
        protected = [*(region.expanded(WORK_AREA_CLEARANCE)
                       for region in scope.protected_regions or (proposal.region,)),
                     *self._quarter_exclusions(self.policy.bounds, quarter)]
        center_x, center_y = (quarter.left + quarter.right) / 2, (quarter.top + quarter.bottom) / 2
        preferred = Rect(center_x - .5, center_y - .5, center_x + .5, center_y + .5)
        radius = max(actor.body.width * 3, actor.body.height * 2)
        search_region = Rect(max(quarter.left, center_x-radius), max(quarter.top, center_y-radius),
                             min(quarter.right, center_x+radius), min(quarter.bottom, center_y+radius))
        landing = choose_landing(actor, preferred, protected=protected, search_region=search_region)
        if landing is not None:
            return landing, landing.feet, True
        feet = self._hover_goal(actor, quarter, protected, search_region)
        return (None, feet, True) if feet is not None else None

    def _range_evidence(self, actor, feet, area, bounds):
        center = Point(feet.x, feet.y-actor.body.height/2)
        point = Point((area.left+area.right)/2, (area.top+area.bottom)/2)
        offsets = abs(center.x-point.x), abs(center.y-point.y)
        limits = bounds.width*self.policy.proximity_fraction, bounds.height*self.policy.proximity_fraction
        return dict(action_point=[round(point.x, 3), round(point.y, 3)],
                    body_center=[round(center.x, 3), round(center.y, 3)],
                    offsets=[round(value, 3) for value in offsets],
                    limits=[round(value, 3) for value in limits],
                    within_range=all(value <= limit+1e-9 for value, limit in zip(offsets, limits)))

    def advance(self, *, enabled=True):
        actor, now = self._actor(), self._clock()
        if actor is None or not isValid(actor) or not enabled:
            return
        if actor.editor_position_owned or actor.editor_action_busy or actor.presentation.external is not None:
            self._cancel_pending()
            return
        bounds = self._bounds(actor)
        if bounds is not None:
            self.policy.set_bounds(bounds, now)
        for token, scope in list(self._scopes.items()):
            self._refresh(token, scope, now)
        if bounds is None:
            self._cancel_pending()
            return
        if self._pending is not None:
            owner, landing, feet, source, quadrant, proximity = self._pending
            area = self._region(source, actor) if owner is actor else None
            quarter = self.policy.quadrant_region(quadrant)
            protected = (((*(r.expanded(WORK_AREA_CLEARANCE) for r in source.protected_regions),) if proximity else
                          (*(r.expanded(WORK_AREA_CLEARANCE)
                             for r in source.protected_regions or (area,)),
                           *self._quarter_exclusions(self.policy.bounds, quarter))) if area is not None else ())
            outside_proximity = False
            if proximity and area is not None and self._pending_record is not None and self._pending_record["within_range"]:
                cx, cy = (area.left+area.right)/2, (area.top+area.bottom)/2
                fraction = self.policy.proximity_fraction
                outside_proximity = (abs(feet.x-cx) > bounds.width*fraction
                                     or abs(feet.y-actor.body.height/2-cy) > bounds.height*fraction)
            if (area is None or not inside(feet, actor.body, bounds if proximity else quarter)
                    or outside_proximity
                    or (any(visible_envelope(actor, feet, settled=True).intersects(r) for r in protected) if proximity else
                        any(body_rect(feet, actor.body).intersects(r) for r in protected))):
                self._cancel_pending()
            elif actor.relocation.owner is not self:
                if self._pending_record is not None:
                    self._pending_record["status"] = "superseded"
                self._pending_record = None
                self._pending = None  # A newer explicit cue owns the actor.
            elif actor.relocation.active:
                current = resolve_landing(actor, landing, protected=protected) if landing is not None else None
                if landing is not None and (current is None or current.feet != feet):
                    self._cancel_pending()
            else:
                self._pending = None
                if self._pending_record is not None:
                    self._pending_record["status"] = actor.relocation.phase
                    if proximity:
                        self._pending_record["actual_proximity"] = self._range_evidence(
                            actor, actor.motion.position, area, bounds)
                self._pending_record = None
                if actor.relocation.phase == "reached" and landing is not None:
                    current = resolve_landing(actor, landing, protected=protected)
                    if current is not None:
                        actor.support.attach(current)
                elif actor.relocation.phase == "reached" and proximity:
                    actor.support.force_hover()
                return
        if actor.busy or not actor.power.powered or now < self._next_attempt:
            return
        position = actor.motion.position
        if self.policy.proximity_fraction is not None:
            position = Point(position.x, position.y-actor.body.height/2)
            if self._scopes:
                scope = self._scopes[next(reversed(self._scopes))]
                if any(visible_envelope(actor).intersects(r.expanded(WORK_AREA_CLEARANCE))
                       for r in scope.protected_regions):
                    position = None
        proposal = self.policy.decision(now, position)
        if proposal is None:
            if self.policy.proximity_fraction is not None and self._scopes:
                scope = self._scopes[next(reversed(self._scopes))]
                if scope.registered and not scope.stop_applied:
                    protected = tuple(r.expanded(WORK_AREA_CLEARANCE) for r in scope.protected_regions)
                    landing = (landing_under_feet(actor, actor.motion.position, protected=protected)
                               if scope.stop_choice == "landing" else None)
                    if landing is not None:
                        actor.support.attach(landing)
                    else:
                        actor.support.force_hover()
                    scope.stop_applied = True
                    self.records.append(dict(elapsed=now, kind=scope.kind, status="already_near",
                        stop_choice=scope.stop_choice, stop_choice_index=scope.stop_choice_index,
                        actual_stop="landing" if landing is not None else "hover",
                        stop_fallback="no_safe_platform_at_current_stop" if landing is None and scope.stop_choice == "landing" else None,
                        destination=[actor.motion.position.x, actor.motion.position.y], within_range=True))
            return
        self._next_attempt = now + self.RETRY_INTERVAL
        planning_started = perf_counter()
        candidate = self._destination(actor, proposal)
        if candidate is None:
            if proposal.proximity_region is not None:
                self.records.append(dict(elapsed=now, kind=self._scopes[proposal.key].kind,
                    proximity_fraction=self.policy.proximity_fraction,
                    stop_choice=self._scopes[proposal.key].stop_choice,
                    stop_choice_index=self._scopes[proposal.key].stop_choice_index,
                    stop_fallback="no_visible_safe_pose",
                    endpoint_workload=dict(self.diagnostics["last_endpoint_workload"]),
                    within_range=False, proximity_status="no_safe_pose", status="no_destination"))
            self._measure_attempt(planning_started, status="no_destination", attempts=0,
                                  quadrant=proposal.quadrant)
            return
        landing, feet, within_range = candidate
        if proposal.proximity_region is not None and (
                abs(feet.x-actor.motion.position.x) < .5 and abs(feet.y-actor.motion.position.y) < .5):
            # An impossible range must not cause repeated travel to the same
            # nearest safe pose. Geometry/target changes are reconsidered at
            # the bounded planning interval, without another motion command.
            self._measure_attempt(planning_started, status="nearest_safe_pose", attempts=0,
                                  quadrant=proposal.quadrant)
            if landing is None:
                actor.support.force_hover()
            self._scopes[proposal.key].stop_applied = True
            return
        anchor = QPointF(feet.x, feet.y-actor.FOOT_Y*actor.character_scale)
        travel_origin = actor.motion.position
        distance = hypot(feet.x-travel_origin.x, feet.y-travel_origin.y)
        travel_seconds = self.travel_seconds
        accepted = (self._move(anchor, seconds=travel_seconds) if self._move is not None else
                    actor.relocate_to(anchor, seconds=travel_seconds))
        if accepted:
            self._scopes[proposal.key].stop_applied = True
            actor.relocation.owner = self
            self.policy.commit(proposal, now)
            self._pending = actor, landing, feet, self._scopes[proposal.key], proposal.quadrant, proposal.proximity_region is not None
            record = dict(elapsed=now, active_seconds=proposal.active_seconds,
                                     kind=self._scopes[proposal.key].kind,
                                     surface=landing.support_key if landing else None,
                                     quadrant=list(proposal.quadrant),
                                     attempts=1,
                                     planning_ms=round((perf_counter() - planning_started) * 1000, 3),
                                     origin=[travel_origin.x, travel_origin.y],
                                     distance_px=round(distance, 3),
                                     travel_seconds=travel_seconds,
                                     planned_mean_speed_px_s=round(distance/travel_seconds, 3),
                                     distance_fraction=max(abs(feet.x-travel_origin.x)/bounds.width,
                                                           abs(feet.y-travel_origin.y)/bounds.height),
                                     teleport_reason=("origin_outside_view" if not inside(travel_origin, actor.body, bounds)
                                                      else "distant_move_quota") if actor.relocation.method == "teleport" else None,
                                     destination=[feet.x, feet.y], method=actor.relocation.method,
                                     status="moving")
            if proposal.proximity_region is not None:
                scope = self._scopes[proposal.key]
                record.update(proximity_fraction=self.policy.proximity_fraction,
                              endpoint_workload=dict(self.diagnostics["last_endpoint_workload"]),
                              stop_choice=scope.stop_choice, stop_choice_index=scope.stop_choice_index,
                              actual_stop="landing" if landing is not None else "hover",
                              stop_fallback="no_local_safe_platform" if landing is None and scope.stop_choice == "landing" else None,
                              within_range=within_range,
                              proximity_status="within_range" if within_range else "nearest_safe_pose",
                              planned_proximity=self._range_evidence(actor, feet, proposal.region, bounds))
            self.records.append(record)
            self._pending_record = record
        self._measure_attempt(planning_started, status="accepted" if accepted else "rejected",
                              attempts=1, quadrant=proposal.quadrant)
