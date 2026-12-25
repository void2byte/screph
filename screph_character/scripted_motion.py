"""Authored phased performances, sampled purely on the existing actor clock.

Rig/prop drawings and gesture scores are original project code. The damped
oscillator response in settle is adapted from Daniel Holden's Spring-It-On
common.h, commit 4d97b497a78e40c7b47d49e8a9da27e4aa5616d6 (MIT).
Copyright (c) 2021 Daniel Holden. See THIRD_PARTY_NOTICES.md for the license.
"""
from dataclasses import dataclass, field
import math

from .presentation.recovery import NEUTRAL_ANGLES


def smooth(value):
    u = max(0., min(1., value))
    return u*u*u*(u*(6*u-15)+10)


def settle(value):
    """Small overshoot, zero initial velocity, exact authored endpoint."""
    u = max(0., min(1., value))
    decay, frequency = 7., 11.
    def response(t):
        return 1-math.exp(-decay*t)*(math.cos(frequency*t)+decay/frequency*math.sin(frequency*t))
    end_speed = math.exp(-decay)*(frequency+decay*decay/frequency)*math.sin(frequency)
    # An endpoint correction turns an asymptotic oscillator into a finite
    # authored beat with exactly zero endpoint velocity; it is not a physics
    # simulation and does not advance hidden state when the clock is paused.
    return response(u)+(1-response(1))*smooth(u)-end_speed*(u*u*u-u*u)


def track(fraction, keys):
    """Accelerate/decelerate each beat; authored holds keep exactly still."""
    for (at, start), (until, end) in zip(keys, keys[1:]):
        if fraction <= until:
            weight = settle((fraction-at)/(until-at))
            return start+(end-start)*weight
    return keys[-1][1]


def envelope(fraction):
    return smooth(fraction/.16)*smooth((1-fraction)/.18)


@dataclass(frozen=True)
class Prop:
    kind: str
    side: str = "r"
    opacity: float = 1.
    phase: float = 0.


@dataclass
class PerformanceFrame:
    angles: dict = field(default_factory=lambda: dict(NEUTRAL_ANGLES))
    hands: dict = field(default_factory=lambda: {"l": "relaxed", "r": "relaxed"})
    palms: dict = field(default_factory=dict)
    lean: float = 0.
    bob: float = 0.
    squash: float = 1.
    pitch: float = 0.
    tilt: float = 0.
    yaw: float = 0.
    props: tuple = ()
    phase: str = "anticipation"


def aim_hand(frame, side, target, *, pointing=True):
    """Two-link IK including index finger. Both hands may share one target."""
    dx, dy = target[0]-(-32 if side == "l" else 32), target[1]+10
    length = 53. if pointing else 28.
    distance = max(abs(length-32)+.1, min(32+length-.1, math.hypot(dx, dy)))
    elbow = math.acos(max(-1., min(1., (distance*distance-32**2-length**2)/(64*length))))
    if side == "l":
        elbow = -elbow
    shoulder = math.atan2(dy, dx)-math.atan2(length*math.sin(elbow), 32+length*math.cos(elbow))
    frame.angles.update({side+"a": math.degrees(shoulder), side+"f": math.degrees(elbow)})
    frame.hands[side] = "point" if pointing else "open"


def sample(name, fraction, seconds, *, side="r", target=None, region=None, reduced_motion=False):
    f = max(0., min(1., fraction))
    pose = PerformanceFrame()
    pose.phase = "anticipation" if f < .16 else "release" if f > .82 else "action"
    # Reduced motion retains the semantic pose/props but removes shakes, hops,
    # dance oscillation, body scaling and smoke drift.
    beat = .48 if reduced_motion else f
    t = seconds*beat
    pulse = math.sin(t*7)
    a, h = pose.angles, pose.hands
    if name == "wave":
        a.update({side+"a": -15 if side == "r" else 195,
                  side+"f": (-1 if side == "r" else 1)*(70-15*pulse)})
        h[side] = "wave"
    elif name in {"thumbs_up", "peace"}:
        upper, lower = (-10, 10) if name == "thumbs_up" else (-20, -55)
        a.update({side+"a": upper if side == "r" else 180-upper,
                  side+"f": lower if side == "r" else -lower})
        h[side] = name
    elif name in {"celebrate", "success"}:
        a.update(la=220, lf=-15, ra=-40, rf=15, lk=-12, rk=12)
        h.update(l="open", r="peace")
        pose.bob = track(beat, ((0,0),(.18,3),(.32,-9),(.5,0),(.64,-5),(.8,0),(1,0)))
        pose.squash = track(beat, ((0,1),(.18,.95),(.32,1.035),(.5,1),(.8,1),(1,1)))
    elif name == "bow":
        pose.lean = track(beat, ((0,0),(.16,-4),(.42,18),(.66,18),(1,0)))
        pose.pitch = 7
        a.update(la=60, lf=-120, ra=120, rf=90)
        h.update(l="open", r="open")
    elif name == "salute":
        aim_hand(pose, "r", (43,-100), pointing=False)
        pose.palms["r"] = -20
        pose.pitch = -2
    elif name == "nod":
        pose.pitch = track(beat, ((0,0),(.2,-3),(.4,8),(.58,-2),(.76,6),(1,0)))
    elif name == "shake_head":
        pose.yaw = track(beat, ((0,0),(.2,-.35),(.42,.35),(.62,-.24),(.8,.18),(1,0)))
    elif name in {"point_both", "present", "measure"}:
        target = target if target is not None else (0,-55)
        if name == "measure" and region is not None:
            goals = ((region[0],region[1]),(region[2],region[1]))
        else:
            goals = (target,target)
        for hand, goal in zip(("l","r"), goals):
            aim_hand(pose, hand, goal, pointing=name != "present")
        pose.pitch = -2
    elif name == "explain":
        a.update(la=165+10*pulse, lf=-65, ra=15-10*pulse, rf=65)
        h.update(l="open", r="open")
        pose.tilt = 3*math.sin(t*2)
    elif name == "compare":
        a.update(la=165, lf=-40, ra=15, rf=40)
        h.update(l="open", r="open")
        pose.yaw = track(beat, ((0,0),(.26,-.28),(.46,-.28),(.7,.28),(.85,.28),(1,0)))
        pose.lean = 3*math.sin(t*2)
    elif name in {"shrug", "error"}:
        a.update(la=165, lf=-90, ra=15, rf=90)
        h.update(l="open", r="open")
        pose.pitch, pose.tilt = -4, -6 if name == "error" else 6
        pose.bob = -3
    elif name in {"think", "wait"}:
        aim_hand(pose, "r", (14,-53), pointing=False)
        a.update(la=65, lf=-115)
        h["l"] = "fist"
        pose.pitch, pose.tilt = 3, -6
        if name == "wait":
            a.update(ra=145, rf=-150, la=30, lf=110)
            pose.props = (Prop("watch", "l"),)
            pose.pitch = 7
    elif name == "listen":
        aim_hand(pose, "r", (63,-86), pointing=False)
        pose.tilt, pose.pitch = -8, -2
    elif name == "search":
        aim_hand(pose, "r", (55,-79), pointing=False)
        pose.props = (Prop("magnifier", "r"),)
        pose.yaw = .18*math.sin(t*2)
    elif name == "facepalm":
        aim_hand(pose, "r", (10,-85), pointing=False)
        pose.palms["r"] = -95
        pose.pitch, pose.lean = 7, -4
    elif name in {"nervous", "nervous_smoke"}:
        a.update(la=25+3*pulse, lf=-90, ra=155-3*pulse, rf=90)
        h.update(l="fist", r="fist")
        pose.tilt = 1.5*pulse
        pose.bob = .8*math.sin(t*13)
        if name == "nervous_smoke":
            # Retrieve -> light -> inhale -> exhale -> put away. Props follow
            # the actual wrist, not independent screen-space tweens.
            reach = track(beat, ((0,0),(.15,0),(.3,1),(.48,1),(.6,.65),(.75,.65),(1,0)))
            aim_hand(pose, "r", (23,-56), pointing=False)
            a.update(ra=68+((a["ra"]-68+180)%360-180)*reach,
                     rf=18+((a["rf"]-18+180)%360-180)*reach)
            pose.palms["r"] = 0
            pose.props = (Prop("cigarette", "r", envelope(f), beat),)
            if .2 <= beat <= .46:
                aim_hand(pose, "l", (0,-25), pointing=False)
                pose.props += (Prop("lighter", "l", smooth((beat-.2)/.06)*smooth((.46-beat)/.05), beat),)
                pose.phase = "lighting"
            elif .46 < beat < .64:
                pose.phase = "inhale"
            elif .64 <= beat <= .84:
                pose.props += (Prop("smoke", "r", envelope(f), 0 if reduced_motion else (beat-.64)/.2),)
                pose.pitch = track(beat, ((0,0),(.64,0),(.75,-6),(.9,0),(1,0)))
                pose.phase = "exhale"
    elif name == "coffee":
        reach = track(beat, ((0,0),(.2,.1),(.4,1),(.64,1),(.84,.1),(1,0)))
        aim_hand(pose, "r", (52-36*reach,5-59*reach), pointing=False)
        pose.palms["r"] = -90+20*reach
        pose.props = (Prop("mug", "r", envelope(f), reach),)
        pose.pitch = -4*reach
        pose.phase = "sip" if .4 <= f <= .64 else pose.phase
    elif name == "dance":
        a.update(la=190+25*pulse, lf=-40, ra=-10-25*pulse, rf=40,
                 ll=96+10*pulse, rl=84+10*pulse, lk=-10-6*pulse, rk=10-6*pulse)
        h.update(l="open", r="peace")
        pose.lean, pose.bob, pose.tilt = 7*pulse, -4*abs(pulse), -4*pulse
    elif name == "stretch":
        a.update(la=235, lf=-10, ra=-55, rf=10)
        h.update(l="open", r="open")
        pose.lean = track(beat, ((0,0),(.3,-7),(.5,-7),(.7,7),(.84,7),(1,0)))
        pose.pitch = -7
    else:
        raise ValueError("Unknown scripted character action: "+str(name))
    if reduced_motion:
        pose.lean, pose.bob, pose.squash = 0., 0., 1.
    return pose
