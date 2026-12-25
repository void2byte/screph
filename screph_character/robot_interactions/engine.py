"""One state owner for travel, contact reactions, recovery and replanning.

The planner handles known geometry. This controller handles changing geometry;
it never clicks, moves or changes the controls used as obstacles.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import math

from .geometry import Body, Point, Rect, World, body_rect, colliding, inside, swept_hit
from .boost import BoostSegment, boost_segment
from .local_travel import LocalTravelSegment, local_travel_segments
from ..movement_settings import MovementSettings
from .planner import (Segment, plan_route, FLIGHT_IGNITION, FLIGHT_SETTLE, FLIGHT_AREA,
                      FLIGHT_RAMP, FLIGHT_MAX_ACCELERATION)


def distance(a, b):
    return math.hypot(a.x-b.x, a.y-b.y)


@dataclass(frozen=True)
class MotionFrame:
    position: Point
    action: str = "idle"
    progress: float = 0.0
    direction: float = 1.0
    crouched: bool = False
    velocity: Point = Point(0., 0.)
    acceleration: Point = Point(0., 0.)
    airborne: bool = False
    thrust: float = 0.0
    flight_phase: str = ""
    boost_lean: float | None = None


class MotionEngine:
    def __init__(self, body: Body, position: Point, *, movement_settings=None):
        self.body, self.position = body, position
        self.movement_settings = movement_settings or MovementSettings()
        self.goal = None
        self.speed = 100.0
        self.prefer_jump = False
        self.direction = 1.0
        self.clock = 0.0
        self.segments = deque()
        self.elapsed = 0.0
        self.reaction = None
        self.reaction_elapsed = 0.0
        self.reaction_duration = 0.0
        self.followup = deque()
        self.pending_plan = False
        self.blocked = False
        self.reached = True
        self._world = None
        self._revision = -1
        self._route_obstacles = ()
        self._route_bounds = None
        self._cooldowns = {}
        self._events = deque(maxlen=160)
        self._segment_started = False
        self._edge_at_goal = False
        self._crouched = False
        self._hover = False
        self._pass_contacts = {}
        self._arrival_contacts_pending = False
        self._jetpack_requested = False
        self._short_jetpack_requested = False
        self._budgeted_travel = False

    @property
    def movement_settings(self):
        return self._movement_settings

    @movement_settings.setter
    def movement_settings(self, value):
        if not isinstance(value, MovementSettings):
            raise TypeError("movement_settings must be MovementSettings")
        self._movement_settings = value

    @property
    def busy(self):
        return bool(self.reaction or self.segments or self.pending_plan)

    @property
    def frame(self):
        if self.reaction:
            return MotionFrame(self.position, self.reaction,
                               min(1.0, self.reaction_elapsed/self.reaction_duration), self.direction,
                               self._crouched)
        if self.segments:
            part = self.segments[0]
            motion = part.motion(self.elapsed)
            return MotionFrame(self.position, part.action,
                               min(1.0, self.elapsed/part.duration), self.direction,
                               self._crouched or part.action == "duck_under",
                               motion.velocity, motion.acceleration, part.airborne,
                               motion.thrust, motion.flight_phase,
                               part.lean if isinstance(part, BoostSegment) else None)
        return MotionFrame(self.position, "blocked" if self.blocked else "idle", direction=self.direction,
                           crouched=self._crouched, airborne=self._hover,
                           thrust=.35 if self._hover else 0.,
                           flight_phase="hover" if self._hover else "")

    def _emit(self, action, key=""):
        self._events.append({"action": action, "obstacle": key, "time": round(self.clock, 4),
                             "feet": [round(self.position.x, 3), round(self.position.y, 3)]})

    def drain_events(self):
        events = list(self._events)
        self._events.clear()
        return events

    def stop(self):
        self._crouched = self.frame.crouched
        self.goal = None
        self.segments.clear()
        self.followup.clear()
        self.reaction = None
        self.pending_plan = self.blocked = False
        self.elapsed = 0.0
        self._edge_at_goal = False
        self.reached = True
        self._hover = False
        self._jetpack_requested = False
        self._short_jetpack_requested = False
        self._budgeted_travel = False

    def place(self, point, world, *, allow_overlap=False):
        self.stop()
        self._crouched = False
        self._pass_contacts.clear()
        self._arrival_contacts_pending = allow_overlap
        self.position = (self._clamp(point, world.bounds) if allow_overlap else
                         self._nearest_safe(point, world) or self._clamp(point, world.bounds))
        self._world, self._revision = world, world.revision
        self.reached = True

    def uses_jetpack(self, point, *, prefer_jump=False):
        """Classify the requested intent before either owner plans its route."""
        return (not prefer_jump and not self.frame.crouched
                and abs(point.y-self.position.y) >= max(10., self.body.height*.18))

    def request_move(self, point, world, *, speed=100, prefer_jump=False):
        self.stop()
        self._pass_contacts.clear()
        self._arrival_contacts_pending = False
        self.goal = point
        self.reached = False
        self.speed = max(12.0, float(speed))
        self.prefer_jump = prefer_jump
        # Classify the requested trip before the ground planner can turn a
        # vertical jet into obstacle detours. Explicit jumps and ground detour
        # legs retain their collision mechanics even when drawn in the air.
        self._jetpack_requested = self.uses_jetpack(point, prefer_jump=prefer_jump)
        self._short_jetpack_requested = self.movement_settings.is_short(
            self.position, self._clamp(point, world.bounds), world.bounds)
        self._world, self._revision = world, world.revision
        if abs(point.x-self.position.x) > 1:
            self.direction = 1.0 if point.x > self.position.x else -1.0
        self._plan(world)

    def request_boost(self, point, world, *, duration):
        """Execute one direct flight; contacts never change its position or clock."""
        if self.movement_settings.is_short(self.position, point, world.bounds):
            return self.request_local_travel(point, world, duration=duration)
        self._request_timed_travel(point, world,
                                   (boost_segment(self.position, point, duration=duration),))

    def request_local_travel(self, point, world, *, duration):
        """Keep the same presentation budget while walking and hovering upright."""
        self._request_timed_travel(point, world,
                                   local_travel_segments(self.position, point, duration=duration))

    def _request_timed_travel(self, point, world, parts):
        self.stop()
        self._budgeted_travel = True
        self._crouched = False
        self._arrival_contacts_pending = False
        self.goal, self.reached = point, False
        self._world, self._revision = world, world.revision
        self.direction = 1. if point.x >= self.position.x else -1.
        self._segment_started = False
        self.segments.extend(parts)

    def _brush(self, start, end, world):
        """Emit each intersected solid once per pass; this never owns UI mutation."""
        for obstacle in world.obstacles:
            if obstacle.key in self._pass_contacts:
                continue
            local = World(world.bounds, (obstacle,), world.revision)
            if swept_hit(start, end, self.body, local) is not None:
                self._emit("brush", obstacle.key)
        self._pass_contacts = {obstacle.key: obstacle.rect for obstacle in
                               colliding(end, self.body, world)}

    def _eased_flight(self, part):
        # Downward acceleration stays below gravity support, so bottom nozzles
        # never need an upward exhaust. Ignition and settle belong to travel.
        minimum_travel = math.sqrt(distance(part.start, part.end)*math.pi /
                                   (2*FLIGHT_RAMP*FLIGHT_AREA*FLIGHT_MAX_ACCELERATION))
        return replace(part, airborne=True,
                       duration=max(part.duration/FLIGHT_AREA, minimum_travel)
                       +FLIGHT_IGNITION+FLIGHT_SETTLE)

    def _plan_jetpack(self, requested, world):
        """One direct ordinary jet, bounded by the view and timed by speed."""
        self.goal = self._clamp(requested, world.bounds)
        self.blocked = (not inside(self.position, self.body, world.bounds)
                        or not inside(self.goal, self.body, world.bounds))
        if self.blocked:
            self._emit("blocked")
            return
        if self.goal != requested:
            self._edge_at_goal = True
            self._emit("goal_adjusted")
        if distance(self.position, self.goal) <= 1e-7:
            self._arrive()
            return
        if self._short_jetpack_requested:
            length = abs(self.goal.x-self.position.x)+abs(self.goal.y-self.position.y)
            parts = local_travel_segments(self.position, self.goal,
                                          duration=max(.08, length/self.speed))
            # Ordinary speed-based motion retains its acceleration bound.
            # Bounded presentation moves keep their caller's exact budget.
            self.segments.extend(replace(part, duration=max(part.duration,
                math.sqrt(10/math.sqrt(3)*distance(part.start, part.end)/FLIGHT_MAX_ACCELERATION)))
                for part in parts)
            return
        part = Segment("walk", self.position, self.goal,
                       max(.08, distance(self.position, self.goal)/self.speed))
        self.segments.append(self._eased_flight(part))

    def _plan(self, world):
        self._route_obstacles = world.obstacles
        self._route_bounds = world.bounds
        was_crouched = self.frame.crouched
        self.pending_plan = False
        self.segments.clear()
        self.elapsed = 0.0
        self._segment_started = False
        self._hover = False
        if self.goal is None:
            return
        requested = self.goal
        if self._jetpack_requested:
            self._crouched = False
            self._plan_jetpack(requested, world)
            return
        # A geometry change or a click must not make the robot stand up into
        # the ceiling mid-passage. Replan at its current height until it is clear.
        self._crouched = was_crouched and not self._can_stand(world)
        body = Body(self.body.width, self.body.crouch_height) if self._crouched else self.body
        path = plan_route(self.position, requested, body, world,
                          speed=self.speed*(.65 if self._crouched else 1),
                          prefer_jump=self.prefer_jump, allow_special=not self._crouched)
        self.goal = path.goal
        self.blocked = path.blocked
        if path.blocked:
            self._emit("blocked")
            return
        for part in path.segments:
            if self._crouched:
                part = replace(part, action="duck_under")
            elif (part.action in {"walk", "detour"} and not part.lift
                  and abs(part.end.y-part.start.y) >= max(10., self.body.height*.18)):
                part = self._eased_flight(part)
            self.segments.append(part)
        if path.clamped:
            self._edge_at_goal = not inside(requested, self.body, world.bounds)
            self._emit("goal_adjusted")
        if not self.segments and not self.reaction:
            self._arrive()

    def _arrive(self):
        if self._edge_at_goal:
            self._edge_at_goal = False
            self._react("edge_balance", .48)
        else:
            self.reached = True
            self._emit("arrived")

    def _react(self, action, seconds, key="", *, resume=False, recover=False):
        self._crouched = self.frame.crouched
        self.segments.clear()
        self.elapsed = 0.0
        self.followup.clear()
        self.reaction = action
        self.reaction_elapsed = 0.0
        self.reaction_duration = seconds
        self.pending_plan = resume and self.goal is not None
        if recover:
            self.followup.append(("recover", .42))
        self._emit(action, key)
        self._hover = False

    def _supported(self, world):
        """Only exact feet tangency is support; the plane has no guessed floor."""
        if abs(self.position.y-world.bounds.bottom) < 1e-6:
            return True
        half = self.body.half_width
        return any(abs(self.position.y-item.rect.top) < 1e-6
                   and self.position.x+half > item.rect.left
                   and self.position.x-half < item.rect.right
                   for item in world.obstacles)

    def _clamp(self, point, bounds):
        half = self.body.width/2
        height = self.body.crouch_height if self.frame.crouched else self.body.height
        return Point(max(bounds.left+half, min(bounds.right-half, point.x)),
                     max(bounds.top+height, min(bounds.bottom, point.y)))

    def _can_stand(self, world):
        return (inside(self.position, self.body, world.bounds)
                and not colliding(self.position, self.body, world))

    def _nearest_safe(self, point, world):
        point = self._clamp(point, world.bounds)
        crouched = self.frame.crouched
        body = self.body
        if inside(point, body, world.bounds, crouched=crouched) and not colliding(point, body, world, crouched=crouched):
            return point
        candidates = []
        for item in colliding(point, body, world, crouched=crouched):
            rect, half = item.rect, body.width/2
            candidates.extend((Point(rect.left-half-.5, point.y), Point(rect.right+half+.5, point.y),
                               Point(point.x, rect.top-.5), Point(point.x, rect.bottom+self.body.height+.5)))
        # Corners and expanding rings also handle multiple overlapping controls.
        for radius in (self.body.width, self.body.height, self.body.height*2, self.body.height*4):
            candidates.extend(Point(point.x+math.cos(i*math.pi/8)*radius,
                                    point.y+math.sin(i*math.pi/8)*radius) for i in range(16))
        valid = [candidate for candidate in candidates
                 if inside(candidate, body, world.bounds, crouched=crouched)
                 and not colliding(candidate, body, world, crouched=crouched)]
        return min(valid, key=lambda candidate: distance(candidate, point)) if valid else None

    def _contact(self, obstacle, world):
        rect = obstacle.rect
        if rect.top >= self.position.y-self.body.height*.30:
            action = "stumble"
        elif rect.bottom <= self.position.y-self.body.height*.55:
            action = "head_bump"
        else:
            action = "bump"
        safe = self._nearest_safe(self.position, world)
        if safe is not None:
            self.position = safe
        self._cooldowns[obstacle.key] = self.clock+1.2
        self._react(action, .56 if action == "stumble" else .36,
                    obstacle.key, resume=True, recover=True)

    def _route_changed(self, world):
        # A local query can discover a nearby control without any QWidget
        # geometry change. Plan its ground crossing while runup remains free.
        self._revision = world.revision
        if self._route_bounds == world.bounds and self._route_obstacles == world.obstacles:
            return
        self._route_obstacles = world.obstacles
        self._route_bounds = world.bounds
        if not inside(self.position, self.body, world.bounds, crouched=self.frame.crouched):
            safe = self._nearest_safe(self.position, world)
            if safe is not None:
                self.position = safe
            self._react("edge_balance", .55, resume=True)
            return
        if self.reaction or self.goal is None or self.reached:
            return
        if self.segments:
            part = self.segments[0]
            imminent = part.motion(min(part.duration, self.elapsed+.22)).position
            hit = swept_hit(self.position, imminent, self.body, world,
                            crouched=part.action == "duck_under")
            if hit is not None:
                self._react("brake", .32, hit.key, resume=True)
                return
        self._emit("replan")
        self._plan(world)

    def notify_press(self, key, world):
        if self.segments and (self._jetpack_requested
                or isinstance(self.segments[0], (BoostSegment, LocalTravelSegment))):
            return
        item = next((item for item in world.obstacles if item.key == key), None)
        if item is None or self.reaction or self._cooldowns.get("press:"+key, 0) > self.clock:
            return
        box = body_rect(self.position, self.body, crouched=self.frame.crouched)
        gap_x = max(item.rect.left-box.right, box.left-item.rect.right, 0)
        gap_y = max(item.rect.top-box.bottom, box.top-item.rect.bottom, 0)
        if math.hypot(gap_x, gap_y) <= self.body.width*.75:
            self._cooldowns["press:"+key] = self.clock+1.0
            self._react("yield", .65, key, resume=True)

    def advance(self, seconds, world, *, nearby_world=None):
        """Use local snapshots, optionally refreshed for each actual movement step.

        nearby_world(start, end, body) supplies only solids near that sweep.
        Free travel keeps destination overlaps until it leaves them; a later
        ordinary move restores ground collision handling explicitly.
        """
        if nearby_world is not None:
            world = nearby_world(self.position, self.position, self.body)
        self._world = world
        timed_travel = bool(self.segments and self._budgeted_travel)
        free_flying = bool(self.segments and (timed_travel or self._jetpack_requested))
        if self._crouched and self._can_stand(world):
            self._crouched = False
        # Collisions from moving/appearing widgets are checked even while idle.
        hits = (() if free_flying else
                colliding(self.position, self.body, world, crouched=self.frame.crouched))
        if self._arrival_contacts_pending and not free_flying:
            self._brush(self.position, self.position, world)
            self._arrival_contacts_pending = False
        if not free_flying:
            # An unchanged overlap is the free-flight handoff. A widget which
            # moves into the idle body is a new ordinary collision, even if its
            # stable key was already touched during travel.
            self._pass_contacts = {hit.key: hit.rect for hit in hits
                                   if self._pass_contacts.get(hit.key) == hit.rect}
        hits = tuple(hit for hit in hits if hit.key not in self._pass_contacts)
        if hits and not free_flying:
            hit = hits[0]
            if not self.reaction and self._cooldowns.get(hit.key, 0) <= self.clock:
                self._contact(hit, world)
            else:
                safe = self._nearest_safe(self.position, world)
                if safe is not None:
                    self.position = safe
        # Free flight never invokes collision recovery, braking or replanning.
        if not free_flying:
            self._route_changed(world)
        else:
            if not timed_travel:
                if not inside(self.position, self.body, world.bounds):
                    self.position = self._clamp(self.position, world.bounds)
                    self._react("edge_balance", .55, resume=True)
                elif not inside(self.goal, self.body, world.bounds):
                    self._plan(world)
            self._revision = world.revision
            self._route_obstacles = world.obstacles
            self._route_bounds = world.bounds
        limit = sum(part.duration for part in self.segments)-self.elapsed if timed_travel else .25
        remaining = max(0.0, min(float(seconds), limit))
        while remaining > 1e-9:
            dt = min(.02, remaining)
            if not self.reaction and self.segments:
                dt = min(dt, self.segments[0].duration-self.elapsed)
            remaining -= dt
            self.clock += dt
            if self.reaction:
                self.reaction_elapsed += dt
                if self.reaction_elapsed >= self.reaction_duration:
                    if self.followup:
                        self.reaction, self.reaction_duration = self.followup.popleft()
                        self.reaction_elapsed = 0.0
                        self._emit(self.reaction)
                    else:
                        self.reaction = None
                        if self.pending_plan:
                            self._plan(world)
                        elif not self.segments and self.goal is not None:
                            self._arrive()
                continue
            if self.pending_plan:
                self._plan(world)
            if not self.segments:
                continue
            part = self.segments[0]
            if not self._segment_started:
                if abs(part.end.x-part.start.x) > 1:
                    self.direction = 1 if part.end.x > part.start.x else -1
                self._emit(part.action, part.obstacle_key)
                self._segment_started = True
            elapsed = min(part.duration, self.elapsed+dt)
            if elapsed >= part.duration-1e-9:
                elapsed = part.duration
            candidate = part.motion(elapsed).position
            if nearby_world is not None:
                world = nearby_world(self.position, candidate, self.body)
                self._world = world
            crouched = self._crouched or part.action == "duck_under"
            bounded_part = self._budgeted_travel
            free_flight = bounded_part or self._jetpack_requested
            if free_flight:
                self._brush(self.position, candidate, world)
                hit = None
            else:
                hit = swept_hit(self.position, candidate, self.body, world, crouched=crouched)
            outside = not inside(candidate, self.body, world.bounds, crouched=crouched)
            if ((not free_flight and hit is not None)
                    or (outside and not bounded_part)):
                if hit is not None:
                    self._react("brake", .28, hit.key, resume=True)
                else:
                    self._react("edge_balance", .5, resume=True)
                break
            self.position, self.elapsed = candidate, elapsed
            if elapsed >= part.duration:
                self.position = part.end
                self._crouched = crouched and not self._can_stand(world)
                self.segments.popleft()
                self.elapsed = 0.0
                self._segment_started = False
                if self.segments and abs(self.segments[0].end.x-self.position.x) > 1:
                    self.direction = 1. if self.segments[0].end.x > self.position.x else -1.
                if part.action in {"step_over", "hop_over"}:
                    # Keep the remaining route, but let the knees absorb landing.
                    saved = self.segments.copy()
                    self._react("landing", .16)
                    self.segments = saved
                elif not self.segments:
                    self._hover = part.airborne and not self._supported(world)
                    self._arrive()
        return self.frame
