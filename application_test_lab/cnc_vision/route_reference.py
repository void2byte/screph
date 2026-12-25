"""Independent rapid-motion estimates from the exported NC program.

Test evidence only. This module never chooses or changes a runtime route.
Acceleration estimates are an ideal simultaneous-axis model, not controller
telemetry or a physical cycle-time qualification.
"""
import math

from .batch_reference import moves


def axis_seconds(distance, velocity, acceleration):
    distance = abs(float(distance))
    if not all(math.isfinite(x) for x in (distance, velocity, acceleration)):
        raise AssertionError("Kinematic inputs must be finite")
    if velocity <= 0 or acceleration <= 0:
        raise AssertionError("Axis speed and acceleration must be positive")
    if distance <= velocity * velocity / acceleration:
        return 2 * math.sqrt(distance / acceleration)
    return distance / velocity + velocity / acceleration


def rapid_estimate(program, *, velocity_mm_s, acceleration_mm_s2, initial_xyz=None):
    """Measure actual G0 moves; retain unknown initial position explicitly."""
    if len(velocity_mm_s) != 3 or len(acceleration_mm_s2) != 3:
        raise AssertionError("XYZ kinematics require three components")
    position = list(initial_xyz) if initial_xyz is not None else [None] * 3
    known = []
    unknown = []
    for motion in moves(program):
        end = [value if value is not None else old
               for value, old in zip(motion["end"], position)]
        if motion["kind"] == 0:
            if None in position or None in end:
                unknown.append(motion["line"])
            else:
                delta = [b - a for a, b in zip(position, end)]
                seconds = max(axis_seconds(d, v, a) for d, v, a
                              in zip(delta, velocity_mm_s, acceleration_mm_s2))
                known.append({"line": motion["line"], "from": position,
                              "to": end, "seconds": seconds,
                              "xy_mm": math.hypot(delta[0], delta[1]),
                              "xyz_mm": math.sqrt(sum(d*d for d in delta))})
        position = end
    return {"known_rapid_moves": len(known),
            "unknown_initial_motion_lines": unknown,
            "xy_length_mm": sum(x["xy_mm"] for x in known),
            "xyz_length_mm": sum(x["xyz_mm"] for x in known),
            "estimated_seconds": sum(x["seconds"] for x in known),
            "velocity_mm_s": list(velocity_mm_s),
            "acceleration_mm_s2": list(acceleration_mm_s2),
            "model": "ideal simultaneous axes, rest at each G0 endpoint",
            "physical_cycle_time_verified": False, "moves": known}
