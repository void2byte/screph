"""Jetpack articulation from actual acceleration, independent of head tracking."""
import math

from .robot_interactions.geometry import Point
from .robot_interactions.poses import InteractionPose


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
