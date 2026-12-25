"""Expressive poses layered over the character's independent face/lip animation."""
from dataclasses import dataclass, field
import math


@dataclass
class InteractionPose:
    angles: dict = field(default_factory=dict)
    hands: dict = field(default_factory=dict)
    emotion: str = "friendly"
    lean: float = 0.0
    squash: float = 1.0
    face_tilt: float = 0.0


def pose_for(frame, seconds):
    action, progress, direction = frame.action, frame.progress, frame.direction
    stride = math.sin(seconds*11)
    pose = InteractionPose()
    if action in {"walk", "detour"}:
        pose.angles.update(ll=96+24*stride, lk=-8-14*max(0, stride),
                           rl=84-24*stride, rk=8+14*max(0, -stride),
                           la=112-18*stride, ra=68+18*stride)
        pose.face_tilt = direction*2
        pose.emotion = "curious" if action == "detour" else "friendly"
    elif action == "step_over":
        lift = math.sin(math.pi*progress)
        pose.angles.update(ll=96+48*lift, lk=-8-64*lift,
                           rl=84-25*lift, rk=8+42*lift, la=145, lf=-35, ra=35, rf=35)
        pose.hands = {"l":"open", "r":"open"}
        pose.emotion, pose.lean = "focused", 5*direction*lift
    elif action == "hop_over":
        tuck = math.sin(math.pi*progress)
        pose.angles.update(ll=96+44*tuck, lk=-8-50*tuck,
                           rl=84-44*tuck, rk=8+50*tuck, la=210, lf=-25, ra=-30, rf=25)
        pose.hands = {"l":"open", "r":"open"}
        pose.emotion = "happy"
        pose.lean = direction*4*math.sin(2*math.pi*progress)
    elif action == "duck_under":
        pose.squash = .55
        pose.angles.update(ll=115+12*stride, lk=-35, rl=65-12*stride, rk=35,
                           la=145, lf=-60, ra=35, rf=60)
        pose.emotion = "focused"
    elif action in {"bump", "head_bump", "stumble"}:
        pulse = math.sin(math.pi*progress)
        pose.emotion = "surprised"
        pose.hands = {"l":"open", "r":"open"}
        pose.lean = direction*pulse*(23 if action == "stumble" else -14)
        pose.squash = 1-.12*pulse
        pose.angles.update(la=205+18*math.sin(progress*16), lf=-25,
                           ra=-25-18*math.sin(progress*16), rf=25)
        if action == "stumble":
            pose.angles.update(ll=132, lk=-48, rl=56, rk=50)
        if action == "head_bump":
            pose.angles.update(la=235, lf=-70, ra=-55, rf=70)
        pose.face_tilt = -direction*10*pulse
    elif action == "recover":
        pose.lean = -direction*7*(1-progress)
        pose.squash = .88+.12*progress
        pose.angles.update(la=145-33*progress, ra=35+33*progress)
        pose.emotion = "curious"
    elif action == "brake":
        pose.lean = -direction*10*math.sin(math.pi*progress)
        pose.angles.update(la=160, lf=-45, ra=20, rf=45, ll=120, lk=-24, rl=60, rk=24)
        pose.hands = {"l":"open", "r":"open"}
        pose.emotion = "surprised"
    elif action == "edge_balance":
        pose.lean = direction*11*math.sin(math.pi*progress)
        pose.angles.update(la=180, lf=-15, ra=0, rf=15, ll=100, lk=-10, rl=70, rk=25)
        pose.hands = {"l":"open", "r":"open"}
        pose.emotion = "surprised"
    elif action == "landing":
        pose.squash = .80+.20*progress
        pose.angles.update(ll=114-18*progress, lk=-28+22*progress,
                           rl=66+18*progress, rk=28-22*progress)
    elif action == "yield":
        pose.angles.update(ra=-10, rf=-80)
        pose.hands["r"] = "open"
        pose.emotion = "curious"
    elif action == "blocked":
        pose.angles.update(la=165, lf=-65, ra=15, rf=65)
        pose.hands = {"l":"open", "r":"open"}
        pose.face_tilt = 6*math.sin(seconds*1.8)
        pose.emotion = "curious"
    if frame.crouched:
        pose.squash = min(pose.squash, .55)
    return pose
