"""Jetpack articulation from actual acceleration, independent of head tracking."""
import math
from dataclasses import replace

from PySide6.QtCore import QPointF

from .robot_interactions.geometry import Point
from .robot_interactions.poses import InteractionPose


def glide_anchor(start, end, progress, seconds):
    """A shallow arch with sine easing supplied by the caller. Return the motion of the jetpack too.

    The vertical offset peaks at mid-flight. Its derivative changes sign before landing.
    Keep the centre inside the host on a trip from or to its upper edge.
    """
    delta = end - start
    travel = math.hypot(delta.x(), delta.y())
    lift = min(45., .085 * travel, max(0., min(start.y(), end.y()) - 30.) + abs(delta.y()) * .16)
    u = progress
    anchor = start + delta * u - QPointF(0., 4 * lift * u * (1. - u))
    # u = (1 - cos(pi * t)) / 2. A rest or an interruption leaves no thrust override.
    if not 0. < u < 1. or travel < 8.:
        return anchor, None
    omega = math.pi / seconds
    rate = omega * math.sqrt(u * (1 - u))
    acceleration = omega ** 2 * (.5 - u)
    tangent = delta - QPointF(0., 4 * lift * (1 - 2 * u))
    velocity = tangent * rate
    inertia = tangent * acceleration + QPointF(0., 8 * lift * rate ** 2)
    # The existing flight rig follows the same acceleration used for thrust.
    # Ease the pose into and out of a hover; avoid snapping at the endpoints.
    blend = min(1., rate * seconds * 2.)
    push = Point(inertia.x() * blend, inertia.y() * blend)
    return anchor, (Point(velocity.x(), velocity.y()), push)


def glide_frame(frame, glide):
    velocity, push = glide
    thrust = .35 + min(.55, math.hypot(velocity.x, velocity.y) / 580.) - .12 * math.tanh(push.y / 150.)
    return replace(frame, airborne=True, thrust=thrust, acceleration=push, velocity=velocity,
                   flight_phase="travel", direction=-1. if velocity.x < 0 else 1.)


def exhaust_vector(frame):
    """Normalized exhaust opposite thrust, including upward gravity support."""
    if frame.flight_phase == "hover":
        # Local vertical travel retains the ordinary downward hover jet even
        # when a short presentation budget demands large kinematic acceleration.
        return Point(0., 1.)
    x, y = -frame.acceleration.x, 440.-frame.acceleration.y
    length = math.hypot(x, y)
    return Point(x/length, y/length) if length > 1e-9 else Point(0., 1.)


def _smoothstep(value):
    value = max(0., min(1., value))
    return value*value*(3.-2.*value)


def _boost_pose(frame, seconds):
    progress = max(0., min(1., frame.progress))
    blend = _smoothstep(progress/.14)*_smoothstep((1.-progress)/.18)
    # Local up becomes the travel direction when the actor rotates the torso.
    # Keep the limbs streamlined in cruise; their inertia folds them as the
    # acceleration reverses at the end of the same continuous flight.
    braking = max(0., -math.tanh(frame.acceleration.x*frame.direction/700.))
    lift = math.tanh(frame.acceleration.y/700.)
    flutter = math.sin(seconds*17.)*1.5
    rest = dict(la=112., ra=68., lf=-18., rf=18.,
                ll=96., rl=84., lk=-6., rk=6.)
    streamlined = dict(la=-82.+32.*braking+flutter,
                       ra=-98.-28.*braking-flutter,
                       lf=-8.-18.*braking, rf=8.+18.*braking,
                       ll=94.+28.*braking+8.*lift,
                       rl=86.-28.*braking-8.*lift,
                       lk=-7.-31.*braking, rk=7.+31.*braking)
    return InteractionPose(
        angles={key: rest[key]+(angle-rest[key])*blend
                for key, angle in streamlined.items()},
        hands={"l": "fist", "r": "fist"}, emotion="focused",
        lean=(90.*frame.direction if frame.boost_lean is None else frame.boost_lean)*blend,
        face_tilt=-6.*frame.direction*braking*blend,
    )


def flight_pose(frame, seconds):
    """Limbs trail opposite acceleration and reverse during braking.

    Screen Y grows downward. Positive Y acceleration raises the arms and
    folds the legs upward; negative Y acceleration leaves them hanging down.
    Cruise keeps a loose hover pose rather than continuing a walking stride.
    """
    pose = InteractionPose()
    if not frame.airborne:
        return pose
    if frame.action == "boost":
        return _boost_pose(frame, seconds)
    vertical = math.tanh(frame.acceleration.y/165.)
    horizontal = math.tanh(frame.acceleration.x/165.) * frame.direction
    flutter = math.sin(seconds*5.2)*1.4
    # At accelerate-up the arm segments hang almost vertically. Brake-up
    # reverses the inertial load: shoulders rise, elbows and knees fold up.
    pose.angles.update(la=140+48*vertical+12*horizontal+flutter,
                       ra=40-48*vertical+12*horizontal-flutter,
                       lf=-24-18*vertical, rf=24+18*vertical,
                       ll=120+48*vertical+8*horizontal,
                       rl=60-48*vertical+8*horizontal,
                       lk=-28-12*vertical, rk=28+12*vertical)
    pose.hands = {"l": "relaxed", "r": "relaxed"}
    pose.lean = -7*horizontal*frame.direction
    pose.emotion = "focused"
    if frame.flight_phase == "ignite":
        pose.squash = .97
    elif frame.flight_phase == "settle":
        # Thrust fades only after speed reaches zero; articulation follows.
        blend = max(0., min(1., frame.thrust/.72))
        rest = dict(la=112, ra=68, lf=-18, rf=18, ll=96, rl=84, lk=-6, rk=6)
        pose.angles = {key: rest[key]+(value-rest[key])*blend
                       for key, value in pose.angles.items()}
        pose.emotion = "friendly"
    return pose
