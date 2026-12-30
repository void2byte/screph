"""Independent, smoothly animated body/head directions for the vector robot."""
import math


class FacingController:
    VIEWS = ("auto", "front", "left", "right", "shoulder")

    def __init__(self):
        self.view = "auto"
        self.body_yaw = self.head_yaw = 0.0
        self.turning = False
        self.walk_time = 0.0
        self.heading = 1

    def set_view(self, view):
        if view not in self.VIEWS:
            raise ValueError(view)
        self.turning = self.turning or view != self.view
        self.view = view
        if view in {"left", "right"}:
            self.heading = -1 if view == "left" else 1

    def advance(self, seconds, *, action="idle", direction=1, command="idle"):
        dt = max(0.0, min(seconds, .25))
        moving = action in {"walk", "detour", "step_over", "hop_over", "duck_under"}
        self.walk_time = self.walk_time+dt if moving else 0.0
        direction = 1 if direction >= 0 else -1
        if moving:
            self.heading = direction
        else:
            direction = self.heading
        if command == "point" or self.view == "front":
            body, head = 0.0, 0.0
        elif self.view in {"left", "right"}:
            body = head = -1.0 if self.view == "left" else 1.0
        elif self.view == "shoulder":
            body, head = direction, 0.0
        elif moving:
            body = direction*.92
            # A brief look back does not turn the walking body around.
            head = 0.0 if self.walk_time % 7 > 4.8 else direction*.95
        elif command in {"wave", "thumbs_up", "peace", "celebrate"}:
            body, head = direction*.35, 0.0
        else:
            body, head = 0.0, 0.0
        self.body_yaw += (body-self.body_yaw)*(1-math.exp(-dt/.12))
        self.head_yaw += (head-self.head_yaw)*(1-math.exp(-dt/.16))
        self.turning = max(abs(body-self.body_yaw), abs(head-self.head_yaw)) > .01
        if command == "point" and abs(self.body_yaw) <= .015:
            self.body_yaw = 0.0  # The existing exact planar arm IK starts here.
        return self.body_yaw, self.head_yaw
