"""Bounded planning around UI controls, with analytically checked action paths.

The plane has no global floor: every goal is a feet coordinate. A lift changes
only the displayed/path feet position; target controls remain ordinary solids.
"""

from dataclasses import dataclass
import heapq
from math import hypot, sin, cos, pi

from .geometry import (EPSILON, Body, Obstacle, Point, Rect, World,
                       _axis_interval, colliding, inside, swept_hit)

CLEARANCE = .8
MAX_CORNER_OBSTACLES = 48
MAX_EXPANSIONS = 200
FLIGHT_IGNITION = .12
FLIGHT_SETTLE = .14
FLIGHT_RAMP = .25
FLIGHT_AREA = 1 - FLIGHT_RAMP
FLIGHT_MAX_ACCELERATION = 360.0


@dataclass(frozen=True)
class SegmentMotion:
    position: Point
    velocity: Point
    acceleration: Point
    flight_phase: str = ""
    thrust: float = 0.


@dataclass(frozen=True)
class Segment:
    action: str
    start: Point
    end: Point
    duration: float
    lift: float = 0.0
    obstacle_key: str = ""
    airborne: bool = False

    def position(self, progress: float) -> Point:
        p = max(0., min(1., progress))
        return Point(self.start.x + (self.end.x - self.start.x) * p,
                     self.start.y + (self.end.y - self.start.y) * p
                     - 4 * self.lift * p * (1 - p))

    def motion(self, elapsed: float) -> SegmentMotion:
        """Time law over the checked path; flight never changes its geometry.

        A cosine velocity ramp has zero acceleration at seams, and its exact
        integral guarantees monotonic travel with no overshoot. Ignition and
        settling are inside the segment duration, so arrival waits for both.
        """
        elapsed = max(0., min(self.duration, elapsed))
        dx, dy = self.end.x-self.start.x, self.end.y-self.start.y
        zero = Point(0., 0.)
        if not self.airborne:
            p = elapsed / self.duration
            return SegmentMotion(self.position(p),
                                 Point(dx/self.duration, (dy-4*self.lift*(1-2*p))/self.duration),
                                 Point(0., 8*self.lift/self.duration**2))
        if elapsed < FLIGHT_IGNITION:
            return SegmentMotion(self.start, zero, zero, "ignite",
                                 .55+.45*elapsed/FLIGHT_IGNITION)
        travel = self.duration-FLIGHT_IGNITION-FLIGHT_SETTLE
        if elapsed >= FLIGHT_IGNITION+travel:
            settling = (elapsed-FLIGHT_IGNITION-travel)/FLIGHT_SETTLE
            return SegmentMotion(self.end, zero, zero, "settle", .72*(1-settling))
        q = (elapsed-FLIGHT_IGNITION)/travel
        ramp = FLIGHT_RAMP

        def integral(t):
            return .5*(t-ramp/pi*sin(pi*t/ramp))

        if q < ramp:
            p = integral(q)/FLIGHT_AREA
            speed = .5*(1-cos(pi*q/ramp))
            acceleration = .5*pi/ramp*sin(pi*q/ramp)
            phase = "accelerate"
        elif q > 1-ramp:
            p = 1-integral(1-q)/FLIGHT_AREA
            speed = .5*(1-cos(pi*(1-q)/ramp))
            acceleration = -.5*pi/ramp*sin(pi*(1-q)/ramp)
            phase = "brake"
        else:
            p = (q-ramp/2)/FLIGHT_AREA
            speed, acceleration, phase = 1., 0., "cruise"
        velocity = Point(dx*speed/(FLIGHT_AREA*travel), dy*speed/(FLIGHT_AREA*travel))
        accel = Point(dx*acceleration/(FLIGHT_AREA*travel**2),
                      dy*acceleration/(FLIGHT_AREA*travel**2))
        # Gravity supplies part of descent; upward acceleration and braking a
        # descent require more visible thrust than hover or descent acceleration.
        thrust = max(.3, min(1.5, .8-accel.y/500+abs(accel.x)/900))
        return SegmentMotion(self.position(p), velocity, accel, phase, thrust)


@dataclass(frozen=True)
class PathPlan:
    segments: tuple[Segment, ...]
    goal: Point
    blocked: bool = False
    clamped: bool = False


def _distance(a: Point, b: Point) -> float:
    return hypot(b.x - a.x, b.y - a.y)


def _free(point: Point, body: Body, world: World) -> bool:
    return inside(point, body, world.bounds) and not colliding(point, body, world)


def _feet_bounds(body: Body, bounds: Rect) -> Rect:
    return Rect(bounds.left + body.half_width, bounds.top + body.height,
                bounds.right - body.half_width, bounds.bottom)


def _clamp(point: Point, bounds: Rect) -> Point:
    return Point(min(bounds.right, max(bounds.left, point.x)),
                 min(bounds.bottom, max(bounds.top, point.y)))


def _configuration_rect(obstacle: Obstacle, body: Body) -> Rect:
    rect = obstacle.rect
    return Rect(rect.left - body.half_width, rect.top,
                rect.right + body.half_width, rect.bottom + body.height)


def _corners(rect: Rect) -> tuple[Point, ...]:
    return (Point(rect.left, rect.top), Point(rect.right, rect.top),
            Point(rect.left, rect.bottom), Point(rect.right, rect.bottom))


def _safe_goal(goal: Point, body: Body, world: World,
               feet_bounds: Rect) -> tuple[Point, bool]:
    bounded = _clamp(goal, feet_bounds)
    if _free(bounded, body, world):
        return bounded, bounded != goal
    candidates: set[Point] = set()
    # Project onto the four sides as well as corners: a large button must not
    # push a nearby click all the way to its distant corner.
    for obstacle in world.obstacles:
        rect = _configuration_rect(obstacle, body).expanded(CLEARANCE)
        candidates.update(_clamp(p, feet_bounds) for p in _corners(rect))
        candidates.update((_clamp(Point(rect.left, bounded.y), feet_bounds),
                           _clamp(Point(rect.right, bounded.y), feet_bounds),
                           _clamp(Point(bounded.x, rect.top), feet_bounds),
                           _clamp(Point(bounded.x, rect.bottom), feet_bounds)))
    ordered = sorted(candidates, key=lambda p: (_distance(p, bounded), p.x, p.y))
    for point in ordered:
        if _distance(point, bounded) > max(body.height * 1.25, body.width):
            break
        if _free(point, body, world):
            return point, True
    return bounded, bounded != goal


def _y_range(segment: Segment, lo: float, hi: float) -> tuple[float, float]:
    values = [segment.position(lo).y, segment.position(hi).y]
    if segment.lift > EPSILON:
        vertex = .5 - (segment.end.y - segment.start.y) / (8 * segment.lift)
        if lo < vertex < hi:
            values.append(segment.position(vertex).y)
    return min(values), max(values)


def _segment_safe(segment: Segment, body: Body, world: World) -> bool:
    """Exact quadratic/slab test; no sparse sampling and no ignored target."""
    crouched = segment.action == "duck_under"
    height = body.crouch_height if crouched else body.height
    ymin, ymax = _y_range(segment, 0., 1.)
    bounds = world.bounds
    if (min(segment.start.x, segment.end.x) - body.half_width < bounds.left - EPSILON
            or max(segment.start.x, segment.end.x) + body.half_width > bounds.right + EPSILON
            or ymin - height < bounds.top - EPSILON
            or ymax > bounds.bottom + EPSILON):
        return False
    for obstacle in world.obstacles:
        rect = obstacle.rect
        interval = _axis_interval(segment.start.x, segment.end.x,
                                  rect.left - body.half_width,
                                  rect.right + body.half_width)
        if interval is None:
            continue
        ymin, ymax = _y_range(segment, *interval)
        if ymax > rect.top + EPSILON and ymin < rect.bottom + height - EPSILON:
            return False
    return True


def _segment(action: str, start: Point, end: Point, speed: float,
             lift: float = 0., key: str = "") -> Segment:
    factor = .65 if action == "duck_under" else .82 if lift else 1.
    length = _distance(start, end) + (2 * lift if lift else 0.)
    return Segment(action, start, end, max(.08, length / (speed * factor)), lift, key)


def _special_crossing(start: Point, goal: Point, obstacle: Obstacle,
                      body: Body, world: World, speed: float,
                      prefer_jump: bool) -> tuple[Segment, ...] | None:
    dx, dy = goal.x - start.x, goal.y - start.y
    if abs(dx) <= EPSILON:
        # A vertical overhead passage is still a legitimate duck, provided
        # both posture transitions have room and the entire sweep is free.
        duck = _segment("duck_under", start, goal, speed, key=obstacle.key)
        return (duck,) if _free(goal, body, world) and _segment_safe(duck, body, world) else None
    rect = obstacle.rect
    config = _configuration_rect(obstacle, body)
    entry = min((config.left - start.x) / dx, (config.right - start.x) / dx)
    leave = max((config.left - start.x) / dx, (config.right - start.x) / dx)
    if leave <= 0 or entry >= 1:
        return None

    def line(t: float) -> Point:
        return Point(start.x + dx * t, start.y + dy * t)

    # Stand before lowering and after rising. Other nearby controls are checked
    # during the entire passage, including the approach and departure points.
    padding = (CLEARANCE + 1.) / abs(dx)
    a, b = line(max(0., entry - padding)), line(min(1., leave + padding))
    if _free(a, body, world) and _free(b, body, world):
        duck = _segment("duck_under", a, b, speed, key=obstacle.key)
        approach = _segment("walk", start, a, speed)
        if _segment_safe(approach, body, world) and _segment_safe(duck, body, world):
            parts = (approach, duck) if _distance(start, a) > EPSILON else (duck,)
            return parts

    # The small/medium-control classification is local to this route's feet,
    # so arbitrary free endpoints do not impose an artificial global floor.
    if abs(dy) > body.height * .4 or rect.width > body.width * 3.5:
        return None
    crossing_y = line(max(0., min(1., (entry + leave) / 2))).y
    rise = crossing_y - rect.top
    if rise <= EPSILON or rise > body.height * .85:
        return None
    step = rise <= body.height * .32 and rect.width <= body.width * 2.4
    action = "step_over" if step and not prefer_jump else "hop_over"
    runup = max(body.width * .85, rise * .9)
    a_t, b_t = max(0., entry - runup / abs(dx)), min(1., leave + runup / abs(dx))
    a, b = line(a_t), line(b_t)
    if not _free(a, body, world) or not _free(b, body, world):
        return None
    approach = _segment("walk", start, a, speed)
    if not _segment_safe(approach, body, world):
        return None
    # Solve clearance at both horizontal slab edges. A parabolic lift may need
    # more than the obstacle rise, because the body reaches an edge before apex.
    span = b_t - a_t
    if span <= EPSILON:
        return None
    edge_ps = ((max(a_t, entry) - a_t) / span,
               (min(b_t, leave) - a_t) / span)
    lift = 0.
    for p in edge_ps:
        denominator = 4 * p * (1 - p)
        if denominator <= EPSILON:
            return None
        linear_y = a.y + (b.y - a.y) * p
        lift = max(lift, (linear_y - rect.top + CLEARANCE) / denominator)
    if lift > body.height * (1.35 if action == "hop_over" else .65):
        return None
    crossing = _segment(action, a, b, speed, lift, obstacle.key)
    if not _segment_safe(crossing, body, world):
        return None
    return (approach, crossing) if _distance(start, a) > EPSILON else (crossing,)


def _detour(start: Point, goal: Point, body: Body, world: World,
             speed: float, blocker_key: str) -> tuple[Segment, ...] | None:
    """Lazy A* visibility graph, capped at 196 corners and 200 expansions."""
    feet_bounds = _feet_bounds(body, world.bounds)
    # Selecting nearby corner sources bounds the graph even for huge UI trees;
    # every edge still checks ALL solids, so exhaustion is a safe blocked plan.
    obstacles = sorted(world.obstacles, key=lambda o: (
        _distance(start, Point((o.rect.left + o.rect.right) / 2,
                               (o.rect.top + o.rect.bottom) / 2)), o.key))
    points = [start, goal]
    seen = {start, goal}
    for obstacle in obstacles[:MAX_CORNER_OBSTACLES]:
        for point in _corners(_configuration_rect(obstacle, body).expanded(CLEARANCE)):
            point = _clamp(point, feet_bounds)
            if point not in seen and _free(point, body, world):
                seen.add(point)
                points.append(point)
    # Bounds corners can connect routes around obstacle chains close to edges.
    for point in _corners(feet_bounds):
        if point not in seen and _free(point, body, world):
            points.append(point)
            seen.add(point)
    queue = [(_distance(start, goal), 0., 0)]
    costs = {0: 0.}
    parents: dict[int, int] = {}
    closed: set[int] = set()
    edge_cache: dict[tuple[int, int], bool] = {}
    while queue and len(closed) < MAX_EXPANSIONS:
        _, cost, node = heapq.heappop(queue)
        if node in closed:
            continue
        if node == 1:
            indices = [1]
            while indices[-1] != 0:
                indices.append(parents[indices[-1]])
            indices.reverse()
            return tuple(_segment("detour", points[a], points[b], speed,
                                  key=blocker_key)
                         for a, b in zip(indices, indices[1:]))
        closed.add(node)
        for other, point in enumerate(points):
            if other in closed:
                continue
            next_cost = cost + _distance(points[node], point)
            if next_cost >= costs.get(other, float("inf")):
                continue
            edge = min(node, other), max(node, other)
            if edge not in edge_cache:
                edge_cache[edge] = swept_hit(points[node], point, body, world) is None
            if not edge_cache[edge]:
                continue
            costs[other], parents[other] = next_cost, node
            heapq.heappush(queue, (next_cost + _distance(point, goal), next_cost, other))
    return None


def plan_route(start: Point, goal: Point, body: Body, world: World, *,
               speed: float = 100, prefer_jump: bool = False,
               allow_special: bool = True) -> PathPlan:
    """Return a safe route, a visibly adjusted goal, or an explicit blocked plan.

    A blocked plan has no movement segments. Segment.position is the exact
    trajectory used by clearance validation and must also drive animation.
    """
    if body.width <= 0 or body.height <= 0 or speed <= 0:
        raise ValueError("Body dimensions and movement speed must be positive")
    bounds = _feet_bounds(body, world.bounds)
    if bounds.width < 0 or bounds.height < 0 or not _free(start, body, world):
        return PathPlan((), goal, blocked=True)
    goal, clamped = _safe_goal(goal, body, world, bounds)
    if not _free(goal, body, world):
        return PathPlan((), goal, blocked=True, clamped=clamped)
    if _distance(start, goal) <= EPSILON:
        return PathPlan((), goal, clamped=clamped)
    current = start
    segments: list[Segment] = []
    for _ in range(8):
        blocker = swept_hit(current, goal, body, world)
        if blocker is None:
            if _distance(current, goal) > EPSILON:
                movement = _segment("walk", current, goal, speed)
                # An explicit jump command remains meaningful on open ground.
                # Only the original direct route gets this optional arc; short
                # departure tails after a control crossing remain plain walks.
                if allow_special and prefer_jump and not segments:
                    for fraction in (.35, .24, .14, .07):
                        hop = _segment("hop_over", current, goal, speed,
                                       lift=body.height * fraction)
                        if _segment_safe(hop, body, world):
                            movement = hop
                            break
                segments.append(movement)
            return PathPlan(tuple(segments), goal, clamped=clamped)
        crossing = (_special_crossing(current, goal, blocker, body, world,
                                      speed, prefer_jump) if allow_special else None)
        if crossing is None:
            detour = _detour(current, goal, body, world, speed, blocker.key)
            if detour is None:
                return PathPlan((), goal, blocked=True, clamped=clamped)
            return PathPlan(tuple(segments) + detour, goal, clamped=clamped)
        segments.extend(crossing)
        current = crossing[-1].end
        if _distance(current, goal) <= EPSILON:
            return PathPlan(tuple(segments), goal, clamped=clamped)
    # A dense line of more than eight special crossings still gets an ordinary
    # route; the action cap never permits skipping a known control.
    detour = _detour(current, goal, body, world, speed, "")
    if detour is None:
        return PathPlan((), goal, blocked=True, clamped=clamped)
    return PathPlan(tuple(segments) + detour, goal, clamped=clamped)
