"""Connected rig bundle adjustment with fixed lens geometry and held-out views."""
from dataclasses import dataclass
from itertools import combinations
import math

import cv2
import numpy as np

from .advanced_geometry import (CameraGeometry, bounded_least_squares, closure_error,
                               estimate_pose, inverse, pose_matrix, pose_vector, points_checked, rms)
from .contracts import CalibrationError, checked_text


@dataclass(frozen=True)
class RigView:
    uid: str
    object_points_mm: tuple
    observations: dict
    clock_domain: str = ""
    static_verified: bool = False
    static_protocol: str = ""

    def __post_init__(self):
        checked_text(self.uid, "rig view identity")
        points = points_checked(self.object_points_mm, 3, "rig target", minimum=6)
        if not isinstance(self.observations, dict) or not 2 <= len(self.observations) <= 12:
            raise CalibrationError("Rig views require 2 to 12 camera observations")
        for camera_id, row in self.observations.items():
            checked_text(camera_id, "rig camera identity")
            if not isinstance(row, dict) or set(row) != {"image_points", "timestamp_ns"}:
                raise CalibrationError("Rig observation requires image_points and timestamp_ns")
            pixels = points_checked(row["image_points"], 2, "rig pixels", minimum=6)
            if len(pixels) != len(points):
                raise CalibrationError("Rig observations require the same declared point order")
            stamp = row["timestamp_ns"]
            if stamp is not None and (type(stamp) is not int or not 0 <= stamp < 2**63):
                raise CalibrationError("Rig exposure time must be integer nanoseconds")
        if type(self.static_verified) is not bool:
            raise CalibrationError("Rig static confirmation must be boolean")
        checked_text(self.clock_domain, "rig clock", empty=True)
        checked_text(self.static_protocol, "rig static protocol", empty=True)
        if self.static_verified and not self.static_protocol:
            raise CalibrationError("Static rig views require a declared immobility protocol")
        object.__setattr__(self, "object_points_mm", tuple(map(tuple, points)))

    def timing(self, max_skew_ms):
        stamps = [row["timestamp_ns"] for row in self.observations.values()]
        if not self.static_verified and (not self.clock_domain or None in stamps):
            raise CalibrationError("Moving rig views require exposure times and a common clock")
        skew = None if None in stamps else (max(stamps) - min(stamps)) / 1e6
        if not self.static_verified and skew > max_skew_ms:
            raise CalibrationError("Rig exposure skew exceeds the declared bound")
        return {"uid": self.uid, "clock_domain": self.clock_domain, "skew_ms": skew,
                "protocol": "operator_verified_static" if self.static_verified else "exposure_timestamps",
                "static_protocol": self.static_protocol}


def _mean_transform(transforms):
    mean_rotation = np.mean([transform[:3, :3] for transform in transforms], axis=0)
    u, _, v = np.linalg.svd(mean_rotation)
    rotation = u @ np.diag((1, 1, np.linalg.det(u @ v))) @ v
    result = np.eye(4)
    result[:3, :3] = rotation
    result[:3, 3] = np.mean([transform[:3, 3] for transform in transforms], axis=0)
    return result


def solve_rig(cameras, views, anchor, validation_ids, *, max_skew_ms=2.0, validation_tolerance_px=1.0):
    if not isinstance(cameras, dict) or not 2 <= len(cameras) <= 12 or anchor not in cameras:
        raise CalibrationError("Rig requires 2 to 12 cameras and an existing anchor")
    if any(not isinstance(camera, CameraGeometry) for camera in cameras.values()):
        raise CalibrationError("Rig requires exact camera geometries")
    for camera_id in cameras:
        checked_text(camera_id, "camera identity")
    if len({(camera.lens_ref["id"], camera.lens_ref["revision"], camera.lens_ref["digest"]) for camera in cameras.values()}) != len(cameras):
        raise CalibrationError("Rig cameras must have distinct exact lens identities")
    for value in (max_skew_ms, validation_tolerance_px):
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise CalibrationError("Rig skew and validation tolerances must be positive")
    views = tuple(views)
    if not 6 <= len(views) <= 40 or any(not isinstance(view, RigView) for view in views):
        raise CalibrationError("Rig requires 6 to 40 views")
    if len({view.uid for view in views}) != len(views):
        raise CalibrationError("Duplicate rig view identities")
    held = tuple(validation_ids)
    if len(set(held)) != len(held) or not set(held) <= {view.uid for view in views}:
        raise CalibrationError("Unknown or duplicate rig validation identities")
    train = [view for view in views if view.uid not in held]
    controls = [view for view in views if view.uid in held]
    if len(train) < 4 or len(controls) < 2:
        raise CalibrationError("Rig requires four training and two independent views")
    if any(not set(view.observations) <= set(cameras) for view in views):
        raise CalibrationError("Rig view refers to an unknown camera")
    if sum(len(view.object_points_mm) * len(view.observations) * 2 for view in train) > 100_000:
        raise CalibrationError("Rig bundle adjustment exceeds 100000 scalar residuals")
    if any(sum(camera_id in view.observations for view in controls) < 2 for camera_id in cameras):
        raise CalibrationError("Each rig camera requires two independent control views")
    timing = [view.timing(max_skew_ms) for view in views]
    if len({view.clock_domain for view in views if not view.static_verified}) > 1:
        raise CalibrationError("Rig views use incompatible clock domains")
    poses = {}
    signatures = set()
    for view in views:
        signature = tuple((key, tuple(map(tuple, row["image_points"]))) for key, row in sorted(view.observations.items()))
        if signature in signatures:
            raise CalibrationError("Duplicate rig correspondences cannot be independent evidence")
        signatures.add(signature)
        for camera_id, row in view.observations.items():
            poses[view.uid, camera_id] = estimate_pose(view.object_points_mm, row["image_points"], cameras[camera_id])
    edges = {}
    for first, second in combinations(sorted(cameras), 2):
        shared = [view for view in train if first in view.observations and second in view.observations]
        if len(shared) < 3:
            continue
        normals = np.asarray([poses[view.uid, first][:3, 2] for view in shared])
        if np.max(np.linalg.norm(normals - normals.mean(axis=0), axis=1)) < 0.03:
            continue
        edges[first, second] = _mean_transform([poses[view.uid, second] @ inverse(poses[view.uid, first]) for view in shared])
    camera_poses = {anchor: np.eye(4)}
    while len(camera_poses) < len(cameras):
        old_count = len(camera_poses)
        for (first, second), transform in edges.items():
            if first in camera_poses and second not in camera_poses:
                camera_poses[second] = transform @ camera_poses[first]
            elif second in camera_poses and first not in camera_poses:
                camera_poses[first] = inverse(transform) @ camera_poses[second]
        if len(camera_poses) == old_count:
            missing = sorted(set(cameras) - set(camera_poses))
            raise CalibrationError("Disconnected or rotation-degenerate rig; add diverse shared views for: " + ", ".join(missing))
    variable_cameras = [key for key in sorted(cameras) if key != anchor]
    initial = []
    for camera_id in variable_cameras:
        initial.extend(pose_vector(camera_poses[camera_id]))
    for view in train:
        first = next(iter(view.observations))
        initial.extend(pose_vector(inverse(camera_poses[first]) @ poses[view.uid, first]))
    camera_count = len(variable_cameras)

    def unpack(vector):
        camera_transforms = {anchor: np.eye(4)}
        camera_transforms.update({key: pose_matrix(vector[index * 6:(index + 1) * 6]) for index, key in enumerate(variable_cameras)})
        targets = {view.uid: pose_matrix(vector[(camera_count + index) * 6:(camera_count + index + 1) * 6])
                   for index, view in enumerate(train)}
        return camera_transforms, targets

    def residual(vector):
        camera_transforms, target_transforms = unpack(vector)
        return np.concatenate([(cameras[key].project(view.object_points_mm, camera_transforms[key] @ target_transforms[view.uid])
                                - np.asarray(row["image_points"])).ravel()
                               for view in train for key, row in view.observations.items()])

    fitted, errors, condition = bounded_least_squares(residual, initial)
    camera_poses, targets = unpack(fitted)
    reports = []
    for view in views:
        if view.uid in targets:
            target = targets[view.uid]
        else:
            first = next(iter(view.observations))
            seed = pose_vector(inverse(camera_poses[first]) @ poses[view.uid, first])
            def held_residual(vector):
                pose = pose_matrix(vector)
                return np.concatenate([(cameras[key].project(view.object_points_mm, camera_poses[key] @ pose)
                                        - np.asarray(row["image_points"])).ravel() for key, row in view.observations.items()])
            target = pose_matrix(bounded_least_squares(held_residual, seed, iterations=15)[0])
        for key, row in view.observations.items():
            transformed = camera_poses[key] @ target
            if ((np.asarray(view.object_points_mm) @ transformed[:3, :3].T + transformed[:3, 3])[:, 2] <= 0).any():
                raise CalibrationError("Rig solution places target behind a camera")
            error = rms(cameras[key].project(view.object_points_mm, transformed) - np.asarray(row["image_points"]))
            reports.append({"uid": view.uid, "camera": key, "held_out": view.uid in held, "rms_px": error})
    control_reports = [row for row in reports if row["held_out"]]
    closures = [{"from": first, "to": second,
                 **closure_error(transform, camera_poses[second] @ inverse(camera_poses[first]))}
                for (first, second), transform in edges.items()]
    return {"task": "rig", "units": "mm", "anchor": anchor,
            "T_camera_from_anchor": {key: matrix.tolist() for key, matrix in camera_poses.items()},
            "lens_refs": {key: camera.lens_ref for key, camera in cameras.items()},
            "training_rms_px": rms(errors.reshape(-1, 2)),
            "validation_rms_px": float(np.sqrt(np.mean([row["rms_px"] ** 2 for row in control_reports]))),
            "validation_tolerance_px": float(validation_tolerance_px), "view_errors": reports,
            "qualified": bool(max(row["rms_px"] for row in control_reports) <= validation_tolerance_px),
            "jacobian_min_max_ratio": condition, "edge_closure": closures, "timing": timing,
            "solver_provenance": "OpenCV " + cv2.__version__ + " PnP + NumPy damped joint camera/target bundle adjustment; fixed K/D"}
