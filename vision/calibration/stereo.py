"""Paired offline stereo with declared exposure clocks and independent checks."""
from dataclasses import dataclass
import math

import cv2
import numpy as np

from .advanced_geometry import CameraGeometry, estimate_pose, points_checked, rms
from .contracts import CalibrationError, checked_text


@dataclass(frozen=True)
class StereoPair:
    uid: str
    object_points_mm: tuple
    left_points: tuple
    right_points: tuple
    left_timestamp_ns: int | None = None
    right_timestamp_ns: int | None = None
    clock_domain: str = ""
    static_verified: bool = False
    static_protocol: str = ""

    def __post_init__(self):
        checked_text(self.uid, "pair identity")
        objects = points_checked(self.object_points_mm, 3, "stereo target", minimum=6)
        left = points_checked(self.left_points, 2, "left correspondences", minimum=6)
        right = points_checked(self.right_points, 2, "right correspondences", minimum=6)
        if len(objects) != len(left) or len(left) != len(right):
            raise CalibrationError("Stereo correspondences must have identical point identities/order")
        if type(self.static_verified) is not bool:
            raise CalibrationError("Static confirmation must be boolean")
        for stamp in (self.left_timestamp_ns, self.right_timestamp_ns):
            if stamp is not None and (type(stamp) is not int or not 0 <= stamp <= 2**63 - 1):
                raise CalibrationError("Exposure timestamps must be integer nanoseconds")
        checked_text(self.clock_domain, "exposure clock domain", empty=True)
        checked_text(self.static_protocol, "static protocol", empty=True)
        if self.static_verified and not self.static_protocol:
            raise CalibrationError("Asynchronous static pairs require an explicit immobility protocol")
        object.__setattr__(self, "object_points_mm", tuple(map(tuple, objects)))
        object.__setattr__(self, "left_points", tuple(map(tuple, left)))
        object.__setattr__(self, "right_points", tuple(map(tuple, right)))

    def timing(self, max_skew_ms):
        if self.static_verified:
            return {"protocol": "operator_verified_static", "clock_domain": self.clock_domain,
                    "static_protocol": self.static_protocol, "skew_ms": None if self.left_timestamp_ns is None or self.right_timestamp_ns is None
                    else abs(self.left_timestamp_ns - self.right_timestamp_ns) / 1e6}
        if self.left_timestamp_ns is None or self.right_timestamp_ns is None or not self.clock_domain:
            raise CalibrationError("Moving pairs require exposure timestamps in one declared clock domain")
        skew = abs(self.left_timestamp_ns - self.right_timestamp_ns) / 1e6
        if skew > max_skew_ms:
            raise CalibrationError("Stereo exposure skew exceeds the configured bound")
        return {"protocol": "exposure_timestamps", "clock_domain": self.clock_domain, "skew_ms": skew}


def rectified_points(camera, points, rotation, projection):
    normalized = camera.normalized(points)
    rays = np.column_stack((normalized, np.ones(len(normalized)))) @ np.asarray(rotation).T
    if not np.isfinite(rays).all() or (rays[:, 2] <= 0).any():
        raise CalibrationError("Stereo rectification rays lie outside the forward image domain")
    # Like OpenCV undistortPoints, P's baseline column belongs to triangulation;
    # point rectification uses only the virtual camera's 3x3 intrinsics.
    pixels = rays @ np.asarray(projection)[:, :3].T
    return pixels[:, :2] / pixels[:, 2, None]


def solve_stereo(left, right, pairs, validation_ids, *, max_skew_ms=2.0, validation_tolerance_px=1.0, dimension_tolerance_mm=2.0):
    if not isinstance(left, CameraGeometry) or not isinstance(right, CameraGeometry):
        raise CalibrationError("Stereo requires two exact lens geometries")
    if left.image_size != right.image_size or left.model != right.model:
        raise CalibrationError("Stereo currently requires equal raw sizes and one explicit lens model family")
    if left.lens_ref == right.lens_ref:
        raise CalibrationError("Stereo requires distinct camera lens identities")
    if any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0
           for value in (max_skew_ms, validation_tolerance_px, dimension_tolerance_mm)):
        raise CalibrationError("Stereo skew/error tolerances must be positive")
    pairs = tuple(pairs)
    if not 8 <= len(pairs) <= 100 or any(not isinstance(pair, StereoPair) for pair in pairs):
        raise CalibrationError("Stereo requires 8 to 100 paired observations")
    ids = [pair.uid for pair in pairs]
    signatures = [(pair.object_points_mm, pair.left_points, pair.right_points) for pair in pairs]
    held = tuple(validation_ids)
    if len(set(ids)) != len(ids) or len(set(signatures)) != len(signatures):
        raise CalibrationError("Duplicate stereo identities or paired geometry")
    if len(set(held)) != len(held) or not set(held) <= set(ids):
        raise CalibrationError("Unknown or duplicate stereo validation identity")
    train = [pair for pair in pairs if pair.uid not in held]
    controls = [pair for pair in pairs if pair.uid in held]
    if len(train) < 6 or len(controls) < 2:
        raise CalibrationError("Stereo requires six training and two independent pairs")
    if sum(len(pair.object_points_mm) for pair in pairs) > 50_000:
        raise CalibrationError("Stereo solve exceeds 50000 paired point correspondences")
    timings = [{"uid": pair.uid, **pair.timing(max_skew_ms)} for pair in pairs]
    domains = {pair.clock_domain for pair in pairs if not pair.static_verified}
    if len(domains) > 1:
        raise CalibrationError("Stereo exposure timestamps use incompatible clock domains")
    # Pose estimation also checks all raw raster bounds.
    poses = [estimate_pose(pair.object_points_mm, pair.left_points, left) for pair in train]
    for pair in pairs:
        estimate_pose(pair.object_points_mm, pair.right_points, right)
    normals = np.asarray([pose[:3, 2] for pose in poses])
    if np.max(np.linalg.norm(normals - normals.mean(axis=0), axis=1)) < 0.03:
        raise CalibrationError("Stereo target poses lack rotation diversity")
    k1, k2, d1, d2 = map(np.asarray, (left.K, right.K, left.D, right.D))
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-9)
    if left.model == "opencv_fisheye4":
        objects = [np.asarray(pair.object_points_mm, float).reshape(-1, 1, 3) for pair in train]
        lpoints = [np.asarray(pair.left_points, float).reshape(-1, 1, 2) for pair in train]
        rpoints = [np.asarray(pair.right_points, float).reshape(-1, 1, 2) for pair in train]
        fit = cv2.fisheye.stereoCalibrate(objects, lpoints, rpoints, k1.copy(), d1.copy(), k2.copy(), d2.copy(),
                                        left.image_size, flags=cv2.fisheye.CALIB_FIX_INTRINSIC, criteria=criteria)
        training_rms, rotation, translation = fit[0], fit[5], fit[6]
        r1, r2, p1, p2, q = cv2.fisheye.stereoRectify(k1, d1, k2, d2, left.image_size, rotation, translation,
                                                     flags=cv2.CALIB_ZERO_DISPARITY, balance=0.0)
        rois = None
    else:
        objects = [np.asarray(pair.object_points_mm, np.float32) for pair in train]
        lpoints = [np.asarray(pair.left_points, np.float32) for pair in train]
        rpoints = [np.asarray(pair.right_points, np.float32) for pair in train]
        fit = cv2.stereoCalibrate(objects, lpoints, rpoints, k1.copy(), d1.copy(), k2.copy(), d2.copy(),
                                 left.image_size, flags=cv2.CALIB_FIX_INTRINSIC, criteria=criteria)
        training_rms, rotation, translation = fit[0], fit[5], fit[6]
        r1, r2, p1, p2, q, roi1, roi2 = cv2.stereoRectify(k1, d1, k2, d2, left.image_size, rotation, translation,
                                                        flags=cv2.CALIB_ZERO_DISPARITY, alpha=0)
        rois = [list(roi1), list(roi2)]
    baseline = float(np.linalg.norm(translation))
    if not np.isfinite(baseline) or baseline <= 1e-6:
        raise CalibrationError("Stereo baseline is zero or invalid")
    transform = np.eye(4)
    transform[:3, :3], transform[:3, 3] = rotation, translation.ravel()
    reports = []
    disparity_axis = 0 if abs(p2[0, 3]) >= abs(p2[1, 3]) else 1
    epipolar_axis = 1 - disparity_axis
    for pair in pairs:
        pose = estimate_pose(pair.object_points_mm, pair.left_points, left)
        left_residual = left.project(pair.object_points_mm, pose) - np.asarray(pair.left_points)
        right_residual = right.project(pair.object_points_mm, transform @ pose) - np.asarray(pair.right_points)
        a = rectified_points(left, pair.left_points, r1, p1)
        b = rectified_points(right, pair.right_points, r2, p2)
        triangulated = cv2.triangulatePoints(p1, p2, a.T, b.T)
        if (np.abs(triangulated[3]) < 1e-12).any():
            raise CalibrationError("Stereo controls triangulate at infinity")
        xyz = (triangulated[:3] / triangulated[3]).T
        if (xyz[:, 2] <= 0).any():
            raise CalibrationError("Stereo controls triangulate behind camera")
        # Independent dimensions are invariant to board pose, unlike a fitted alignment.
        reference = np.asarray(pair.object_points_mm)
        length_errors = np.linalg.norm(xyz[1:] - xyz[0], axis=1) - np.linalg.norm(reference[1:] - reference[0], axis=1)
        reports.append({"uid": pair.uid, "held_out": pair.uid in held,
                        "cross_reprojection_rms_px": rms(np.vstack((left_residual, right_residual))),
                        "epipolar_rms_px": float(np.sqrt(np.mean((a[:, epipolar_axis] - b[:, epipolar_axis]) ** 2))),
                        "dimension_rms_mm": float(np.sqrt(np.mean(length_errors ** 2)))})
    validation = [row for row in reports if row["held_out"]]
    validation_rms = float(np.sqrt(np.mean([row["cross_reprojection_rms_px"] ** 2 for row in validation])))
    return {"task": "stereo", "units": "mm", "T_right_from_left": transform.tolist(),
            "left_lens_ref": left.lens_ref, "right_lens_ref": right.lens_ref,
            "image_size": list(left.image_size), "baseline_mm": baseline,
            "rectification": {"R_left": r1.tolist(), "R_right": r2.tolist(), "P_left": p1.tolist(),
                              "P_right": p2.tolist(), "Q": q.tolist(), "valid_rois": rois,
                              "disparity_axis": "x" if disparity_axis == 0 else "y",
                              "disparity_convention": ("x" if disparity_axis == 0 else "y") + "_left_rectified - "
                              + ("x" if disparity_axis == 0 else "y") + "_right_rectified"},
            "training_rms_px": float(training_rms), "validation_rms_px": validation_rms,
            "validation_tolerance_px": float(validation_tolerance_px), "dimension_tolerance_mm": float(dimension_tolerance_mm), "pairs": reports,
            "timing": timings, "max_skew_ms": float(max_skew_ms),
            "qualified": bool(all(row["cross_reprojection_rms_px"] <= validation_tolerance_px
                                  and row["epipolar_rms_px"] <= validation_tolerance_px
                                  and row["dimension_rms_mm"] <= dimension_tolerance_mm for row in validation)),
            "solver_provenance": "OpenCV " + cv2.__version__ + " stereoCalibrate FIX_INTRINSIC",
            "warnings": ["Depth requires a separate correspondence algorithm and qualified distance range"]}


def rectify_stereo_images(left_image, right_image, left, right, result):
    """Actual rectified rasters and common valid support, no depth inference."""
    from .detection import checked_image
    if result.get("task") != "stereo" or result["left_lens_ref"] != left.lens_ref or result["right_lens_ref"] != right.lens_ref:
        raise CalibrationError("Rectification lens identities differ from the solved pair")
    outputs, masks = [], []
    for image, camera, side in ((left_image, left, "left"), (right_image, right, "right")):
        image = checked_image(image)
        if (image.shape[1], image.shape[0]) != camera.image_size:
            raise CalibrationError("Rectification requires the exact raw raster size")
        rect = result["rectification"]
        rotation, projection = np.asarray(rect["R_" + side]), np.asarray(rect["P_" + side])
        build = cv2.fisheye.initUndistortRectifyMap if camera.model == "opencv_fisheye4" else cv2.initUndistortRectifyMap
        mx, my = build(np.asarray(camera.K), np.asarray(camera.D), rotation, projection,
                       camera.image_size, cv2.CV_32FC1)
        mask = (mx >= 0) & (my >= 0) & (mx < image.shape[1] - 1) & (my < image.shape[0] - 1)
        outputs.append(cv2.remap(image, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT))
        masks.append(mask)
    return outputs[0], outputs[1], masks[0] & masks[1]
