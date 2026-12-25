"""Two finite approach poses with conservative clearance of the final front rig.

This is a final-pose check, not a new walking planner. Route clearance remains
the existing ``Body`` model. The actor must finish with neutral legs, the other
arm relaxed, front body, no lean/squash, no thrust, and the exact pointing IK.
All values below are local rig units from BrandRobot's paint geometry.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from .geometry import EPSILON, Body, Point, Rect, World, colliding, inside
from .planner import plan_route


# Head projection has |x| <= hypot(55, 13) + .7 < 58, including shell
# stroke. About the (0, -35) pivot, |dy| <= 85.7 < 86. Attention clamps
# tilt to +/-8 degrees, expression adds [-6, 0], so |tilt| <= 14 degrees.
# Thus |x'| <= 58 + 86*sin(14) < 79 and
# y' >= -35 - 86 - 58*sin(14) > -136. Its highest possible bottom is
# -35 + .7 + 58*sin(14) + 6 < -14 (expression bob is [0, 6]).
# All yaw values [-1, 1] are covered, including residual attention settling.
_HEAD = Rect(-79., -136., 79., -14.)
# Front torso includes the neck and dormant jetpack tank/nozzle strokes.
# Tank belt extends to 31 + 15/2 + 1 + 1.3/2 = 40.15 on either side.
_TORSO = Rect(-41., -39., 41., 46.)
# NEUTRAL_ANGLES legs/shoes have |x| < 33 and y < 96. Their entire paint,
# including hip/knee capsules and shoe stroke, fits this conservative box.
_LEGS = Rect(-36., 32., 36., 100.)
_FOOT_Y = 100.
_SHOULDER_Y = -10.
_SHOULDER_X = 32.
_MIN_REACH = 21.1
_MAX_REACH = 84.8
_GAP = 2.


@dataclass(frozen=True)
class ApproachCandidate:
    """Scene geometry; side denotes the robot's side of the target."""

    side: str
    feet: Point
    point: Point
    core: tuple[Rect, ...]
    arms: tuple[Rect, ...]
    envelopes: tuple[Rect, ...]
    arm_angles: tuple[tuple[str, float], ...]


def _scene_rect(rect: Rect, feet: Point, scale: float) -> Rect:
    origin_y = feet.y - _FOOT_Y * scale
    return Rect(feet.x + rect.left * scale, origin_y + rect.top * scale,
                feet.x + rect.right * scale, origin_y + rect.bottom * scale)


def _vector(angle: float, length: float) -> Point:
    return Point(math.cos(angle) * length, math.sin(angle) * length)


def _add(a: Point, b: Point) -> Point:
    return Point(a.x + b.x, a.y + b.y)


def _capsule_box(a: Point, b: Point, radius: float) -> Rect:
    return Rect(min(a.x, b.x) - radius, min(a.y, b.y) - radius,
                max(a.x, b.x) + radius, max(a.y, b.y) + radius)


def _arm_boxes(side: str, upper: float, lower: float) -> tuple[Rect, ...]:
    shoulder = Point(-32. if side == "l" else 32., _SHOULDER_Y)
    elbow = _add(shoulder, _vector(upper, 32.))
    wrist = _add(elbow, _vector(upper + lower, 28.))
    # Painted ink widths are 12 and 10 (round caps); all point/relaxed
    # palm, finger and thumb paint is within radius 28 of the wrist.
    # AABB over-approximation may reject a narrow gap, never allow overlap.
    return (_capsule_box(shoulder, elbow, 6.),
            _capsule_box(elbow, wrist, 5.),
            _capsule_box(wrist, wrist, 28.))


def _outward_offset(side: str, target: Rect, scale: float, body: Body,
                    world: World) -> float | None:
    """Nearest free Body boundary along one outward ray at the fixed height.

    Expand each vertically intersecting obstacle by the Body half width.
    Sorting these forbidden open intervals allows one finite pass: move to an
    interval's far edge only when it contains the current offset. Touching is
    free, matching Rect.intersects; gaps never cause an unnecessary move.
    """
    feet_y = (target.top + target.bottom) / 2. + (_FOOT_Y - _SHOULDER_Y) * scale
    edge = target.left if side == "left" else target.right
    intervals = []
    for obstacle in world.obstacles:
        rect = obstacle.rect
        if feet_y - body.height >= rect.bottom - EPSILON or feet_y <= rect.top + EPSILON:
            continue
        if side == "left":
            intervals.append((edge - rect.right - body.half_width,
                              edge - rect.left + body.half_width))
        else:
            intervals.append((rect.left - body.half_width - edge,
                              rect.right + body.half_width - edge))
    offset = (_HEAD.right + _GAP) * scale
    maximum = (_SHOULDER_X + _MAX_REACH) * scale
    for near, far in sorted(intervals):
        if near + EPSILON < offset < far - EPSILON:
            if far - EPSILON > maximum:
                return None
            # A translated endpoint can round one ULP above the reach bound.
            # Use the exact reachable endpoint only within the collision model's
            # existing tangency tolerance; final_clearance still verifies it.
            offset = min(far, maximum)
    return offset


def _candidate(side: str, target: Rect, scale: float, offset: float) -> ApproachCandidate | None:
    center_y = (target.top + target.bottom) / 2.
    point = Point(target.left if side == "left" else target.right, center_y)
    feet = Point(point.x - offset if side == "left" else point.x + offset,
                 center_y + (_FOOT_Y - _SHOULDER_Y) * scale)
    arm = "r" if side == "left" else "l"
    # Use the chosen displacement directly rather than subtracting large scene
    # coordinates. Shoulder and anchor have the same Y by construction.
    maximum = (_SHOULDER_X + _MAX_REACH) * scale
    if offset > maximum:
        return None
    # Preserve the exact endpoint when scene-unit multiplication/division would
    # round 84.8 upward. This is not clamping an unreachable pointing target.
    distance = _MAX_REACH if offset == maximum else offset / scale - _SHOULDER_X
    if not _MIN_REACH <= distance <= _MAX_REACH:
        return None
    dx, dy = (distance if arm == "r" else -distance), 0.
    # Same 32/53 solve as RobotActor._aim: second link is forearm plus
    # the 25-unit index tip used by BrandRobot.finger_tip.
    # Reject unreachable offsets above; never clamp the hand to a nearer point.
    lower = math.acos((distance**2 - 32.**2 - 53.**2) / (2. * 32. * 53.))
    if arm == "l":
        lower = -lower
    upper = math.atan2(dy, dx) - math.atan2(53. * math.sin(lower),
                                           32. + 53. * math.cos(lower))
    other = "l" if arm == "r" else "r"
    # Match the actor's NEUTRAL_ANGLES, rather than painter fallback defaults.
    other_upper, other_lower = (112., -18.) if other == "l" else (68., 18.)
    local_arms = (_arm_boxes(arm, upper, lower)
                  + _arm_boxes(other, math.radians(other_upper), math.radians(other_lower)))
    core = tuple(_scene_rect(rect, feet, scale) for rect in (_HEAD, _TORSO))
    arms = tuple(_scene_rect(rect, feet, scale) for rect in local_arms)
    legs = _scene_rect(_LEGS, feet, scale)
    angles = ((arm + "a", math.degrees(upper)), (arm + "f", math.degrees(lower)))
    return ApproachCandidate(side, feet, point, core, arms, core + arms + (legs,), angles)


def _contained(rect: Rect, bounds: Rect) -> bool:
    return (rect.left >= bounds.left - EPSILON and rect.top >= bounds.top - EPSILON
            and rect.right <= bounds.right + EPSILON
            and rect.bottom <= bounds.bottom + EPSILON)


def _valid_rect(rect: Rect) -> bool:
    return (all(math.isfinite(value) for value in
                (rect.left, rect.top, rect.right, rect.bottom))
            and rect.width > 0 and rect.height > 0)


def final_clearance(candidate: ApproachCandidate, target: Rect,
                    avoids: tuple[Rect, ...], *, body: Body, world: World) -> bool:
    """Recheck a cached final pose against the current target/world geometry."""
    if (not _valid_rect(target) or not _valid_rect(world.bounds)
            or any(not _valid_rect(rect) for rect in avoids)):
        return False
    edge = target.left if candidate.side == "left" else target.right
    if candidate.point != Point(edge, (target.top + target.bottom) / 2.):
        return False
    if (not inside(candidate.feet, body, world.bounds)
            or colliding(candidate.feet, body, world)):
        return False
    if any(not _contained(rect, world.bounds) for rect in candidate.envelopes):
        return False
    if any(rect.intersects(target) for rect in candidate.core):
        return False
    return not any(rect.intersects(avoid) for rect in candidate.envelopes for avoid in avoids)


def approach_candidates(target: Rect, avoids: tuple[Rect, ...], *, scale: float,
                        body: Body, world: World, start: Point,
                        speed: float = 100., require_route: bool = True,
                        uses_jetpack=None, ground_world=None) -> tuple[ApproachCandidate, ...]:
    """Check exactly left and right, ordered by feet distance from ``start``.

    Each side gets one nearest outward Body-clear offset, bounded by the actual
    pointing IK reach, at the original height and edge anchor. ``avoids`` is the
    caller's bounded protected list. No 2D search, target resizing, ignored
    obstacle, or route-goal clamping is permitted. Invalid geometry and
    unreachable poses produce no candidate. Scale/body/speed errors raise.
    ``world`` always validates the local final pose. ``uses_jetpack(feet)``
    bypasses ground route checks for explicit flight intent; ``ground_world()``
    supplies a whole-window route snapshot only when a ground pose needs it.
    """
    if any(not math.isfinite(value) or value <= 0 for value in
           (scale, speed, body.width, body.height)):
        raise ValueError("Scale, body dimensions and movement speed must be finite and positive")
    if (not _valid_rect(target) or not _valid_rect(world.bounds)
            or any(not _valid_rect(rect) for rect in avoids)
            or any(not _valid_rect(obstacle.rect) for obstacle in world.obstacles)
            or not all(math.isfinite(value) for value in (start.x, start.y))):
        return ()
    options = []
    for side in ("left", "right"):
        offset = _outward_offset(side, target, scale, body, world)
        if offset is not None:
            candidate = _candidate(side, target, scale, offset)
            if candidate is not None:
                options.append(candidate)
    options.sort(key=lambda item: math.hypot(item.feet.x - start.x, item.feet.y - start.y))
    accepted = []
    for candidate in options:
        if not final_clearance(candidate, target, avoids, body=body, world=world):
            continue
        if not require_route or (uses_jetpack is not None and uses_jetpack(candidate.feet)):
            # Free flight crosses intermediate geometry. Final pose protection
            # stays identical, including the complete pointing hand.
            accepted.append(candidate)
            continue
        route = plan_route(start, candidate.feet, body,
                           ground_world() if ground_world is not None else world, speed=speed)
        if not route.blocked and not route.clamped and route.goal == candidate.feet:
            accepted.append(candidate)
    return tuple(accepted)
