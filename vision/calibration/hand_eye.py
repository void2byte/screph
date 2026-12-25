"""Robot pose calibration with explicit frame directions; never moves hardware."""
from dataclasses import dataclass
import math

import cv2
import numpy as np

from .advanced_geometry import closure_error, inverse, matrix4
from .contracts import CalibrationError, checked_text
from .rig import _mean_transform


@dataclass(frozen=True)
class PoseSample:
    uid: str
    T_base_from_gripper: tuple
    T_camera_from_target: tuple
    robot_timestamp_ns: int
    image_timestamp_ns: int
    clock_domain: str

    def __post_init__(self):
        checked_text(self.uid, "pose identity")
        checked_text(self.clock_domain, "pose clock domain")
        for key in ("T_base_from_gripper", "T_camera_from_target"):
            object.__setattr__(self, key, tuple(map(tuple, matrix4(getattr(self, key), key))))
        for stamp in (self.robot_timestamp_ns, self.image_timestamp_ns):
            if type(stamp) is not int or not 0 <= stamp < 2**63:
                raise CalibrationError("Robot/image exposure times must be integer nanoseconds")


def _admit(samples, validation_ids, max_skew_ms):
    samples = tuple(samples)
    if not 10 <= len(samples) <= 200 or any(not isinstance(sample, PoseSample) for sample in samples):
        raise CalibrationError("Robot calibration requires 10 to 200 matched pose samples")
    held = tuple(validation_ids)
    if len({sample.uid for sample in samples}) != len(samples) or len(set(held)) != len(held) or not set(held) <= {sample.uid for sample in samples}:
        raise CalibrationError("Duplicate/unknown robot pose or validation identity")
    signatures = {(sample.T_base_from_gripper, sample.T_camera_from_target) for sample in samples}
    if len(signatures) != len(samples):
        raise CalibrationError("Repeated pose geometry cannot provide independent robot validation")
    if len({sample.clock_domain for sample in samples}) != 1:
        raise CalibrationError("Robot/image pose clocks require one explicit mapped clock domain")
    if type(max_skew_ms) not in (int, float) or not math.isfinite(max_skew_ms) or max_skew_ms <= 0:
        raise CalibrationError("Pose skew limit must be positive milliseconds")
    if any(abs(sample.robot_timestamp_ns - sample.image_timestamp_ns) / 1e6 > max_skew_ms for sample in samples):
        raise CalibrationError("Robot/image matched pose time skew exceeds the bound")
    train = [sample for sample in samples if sample.uid not in held]
    if len(train) < 8 or len(held) < 2:
        raise CalibrationError("Robot solve requires eight training and two independent poses")
    first = np.asarray(train[0].T_base_from_gripper)
    logs = np.asarray([cv2.Rodrigues((inverse(first) @ np.asarray(sample.T_base_from_gripper))[:3, :3])[0].ravel() for sample in train[1:]])
    singular = np.linalg.svd(logs, compute_uv=False)
    if singular[0] < 0.15 or singular[1] < singular[0] * 0.05:
        raise CalibrationError("Robot rotation excitation is degenerate; use diverse nonparallel rotation axes")
    return samples, train, held, singular.tolist()


def _tolerances(rotation_tolerance_deg, translation_tolerance_mm):
    if any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0
           for value in (rotation_tolerance_deg, translation_tolerance_mm)):
        raise CalibrationError("Robot closure tolerances must be positive degrees/millimetres")


def solve_hand_eye(samples, validation_ids, *, configuration="eye_in_hand", max_skew_ms=2.0,
                   rotation_tolerance_deg=1.0, translation_tolerance_mm=1.0):
    if configuration not in ("eye_in_hand", "eye_to_hand"):
        raise CalibrationError("Unknown hand-eye configuration")
    _tolerances(rotation_tolerance_deg, translation_tolerance_mm)
    samples, train, held, excitation = _admit(samples, validation_ids, max_skew_ms)
    gripper = [np.asarray(sample.T_base_from_gripper) for sample in train]
    if configuration == "eye_to_hand":
        gripper = [inverse(transform) for transform in gripper]
    target = [np.asarray(sample.T_camera_from_target) for sample in train]
    rotation, translation = cv2.calibrateHandEye([pose[:3, :3] for pose in gripper], [pose[:3, 3] for pose in gripper],
                                                [pose[:3, :3] for pose in target], [pose[:3, 3] for pose in target],
                                                method=cv2.CALIB_HAND_EYE_PARK)
    solution = np.eye(4)
    solution[:3, :3], solution[:3, 3] = rotation, translation.ravel()
    solution = matrix4(solution.tolist(), "hand-eye solution")

    def closure(sample):
        robot = np.asarray(sample.T_base_from_gripper)
        return (robot if configuration == "eye_in_hand" else inverse(robot)) @ solution @ np.asarray(sample.T_camera_from_target)

    reference = _mean_transform([closure(sample) for sample in train])
    reports = [{"uid": sample.uid, "held_out": sample.uid in held,
                **closure_error(reference, closure(sample))} for sample in samples]
    held_reports = [row for row in reports if row["held_out"]]
    transform_key = "T_gripper_from_camera" if configuration == "eye_in_hand" else "T_base_from_camera"
    reference_key = "T_base_from_target" if configuration == "eye_in_hand" else "T_gripper_from_target"
    return {"task": "hand_eye", "configuration": configuration, "units": "mm", transform_key: solution.tolist(),
            reference_key: reference.tolist(), "closure_errors": reports, "rotation_excitation_singular_values": excitation,
            "rotation_tolerance_deg": float(rotation_tolerance_deg), "translation_tolerance_mm": float(translation_tolerance_mm),
            "qualified": all(row["rotation_deg"] <= rotation_tolerance_deg and row["translation_mm"] <= translation_tolerance_mm for row in held_reports),
            "clock_domain": samples[0].clock_domain, "max_skew_ms": float(max_skew_ms),
            "solver_provenance": "OpenCV " + cv2.__version__ + " calibrateHandEye PARK; fixed independent closure controls"}


def solve_robot_world(samples, validation_ids, *, max_skew_ms=2.0, rotation_tolerance_deg=1.0, translation_tolerance_mm=1.0):
    _tolerances(rotation_tolerance_deg, translation_tolerance_mm)
    samples, train, held, excitation = _admit(samples, validation_ids, max_skew_ms)
    camera = [np.asarray(sample.T_camera_from_target) for sample in train]
    base_to_gripper = [inverse(np.asarray(sample.T_base_from_gripper)) for sample in train]
    rw, tw, rc, tc = cv2.calibrateRobotWorldHandEye([pose[:3, :3] for pose in camera], [pose[:3, 3] for pose in camera],
                                                   [pose[:3, :3] for pose in base_to_gripper], [pose[:3, 3] for pose in base_to_gripper],
                                                   method=cv2.CALIB_ROBOT_WORLD_HAND_EYE_SHAH)
    world_from_base, camera_from_gripper = np.eye(4), np.eye(4)
    world_from_base[:3, :3], world_from_base[:3, 3] = rw, tw.ravel()
    camera_from_gripper[:3, :3], camera_from_gripper[:3, 3] = rc, tc.ravel()
    world_from_base = matrix4(world_from_base.tolist(), "world-from-base solution")
    camera_from_gripper = matrix4(camera_from_gripper.tolist(), "camera-from-gripper solution")
    base_from_world, gripper_from_camera = inverse(world_from_base), inverse(camera_from_gripper)
    reports = [{"uid": sample.uid, "held_out": sample.uid in held,
                **closure_error(base_from_world, np.asarray(sample.T_base_from_gripper) @ gripper_from_camera @ np.asarray(sample.T_camera_from_target))}
               for sample in samples]
    return {"task": "robot_world", "units": "mm", "T_base_from_world": base_from_world.tolist(),
            "T_gripper_from_camera": gripper_from_camera.tolist(), "closure_errors": reports,
            "rotation_excitation_singular_values": excitation, "clock_domain": samples[0].clock_domain,
            "max_skew_ms": float(max_skew_ms), "rotation_tolerance_deg": float(rotation_tolerance_deg),
            "translation_tolerance_mm": float(translation_tolerance_mm),
            "qualified": all(row["rotation_deg"] <= rotation_tolerance_deg and row["translation_mm"] <= translation_tolerance_mm
                             for row in reports if row["held_out"]),
            "solver_provenance": "OpenCV " + cv2.__version__ + " calibrateRobotWorldHandEye SHAH; independent closure controls"}
