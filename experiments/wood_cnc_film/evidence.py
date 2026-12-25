"""Reproducible numerical evidence for the wood concept film, no machine I/O."""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from cnc_runtime.toolpath import transform

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "codex_artifacts/wood-defect-toolpaths-20261018"
SOURCE = OUTPUT / "source/wood_cnc_toolpaths"


def read_paths(name):
    with (SOURCE / name).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    points = np.array([[float(row[k]) for k in ("x_mm", "y_mm", "z_mm")] for row in rows])
    rapid = np.array([row["motion"] == "G0" for row in rows])
    feed = np.array([2500.0 if r else float(row["feed_mm_min"] or 100) for row, r in zip(rows, rapid)])
    duration = np.linalg.norm(np.diff(points, axis=0, prepend=points[:1]), axis=1) / feed * 60
    return dict(rows=rows, points=points, rapid=rapid, time=np.cumsum(duration))


def pose_points(points, pose):
    return np.asarray(transform(np.asarray(points, dtype=float), SimpleNamespace(**pose)))


def prepare():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    geometry = json.loads((SOURCE / "geometry.json").read_text(encoding="utf-8"))
    width, height = geometry["stock"]["width_mm"], geometry["stock"]["height_mm"]
    photo = cv2.imread(str(SOURCE / "source_pine.jpg"))
    assert photo is not None
    expected_hash = geometry["source"]["sha256"]
    assert hashlib.sha256((SOURCE / "source_pine.jpg").read_bytes()).hexdigest() == expected_hash
    small = cv2.resize(photo, (640, 360), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(OUTPUT / "photo-640.jpg"), small, [cv2.IMWRITE_JPEG_QUALITY, 25])
    small = cv2.imread(str(OUTPUT / "photo-640.jpg"))
    report = {"kind": "computational-demo-only", "source_sha256": expected_hash,
              "scale": "assumed 300 mm photo window; not a measured physical board",
              "low_resolution": [640, 360], "paths": {}, "registration": [],
              "physical_machining": False, "new_low_resolution_agent_run": False}
    for name in ("trajectories_A.csv", "trajectories_B_pockets_T2.csv"):
        data = read_paths(name)
        points, rapid = data["points"], data["rapid"]
        assert np.isfinite(points).all()
        assert np.all(points[:, 0] >= 0) and np.all(points[:, 0] <= width)
        assert np.all(points[:, 1] >= 0) and np.all(points[:, 1] <= height)
        xy_move = np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1) > 0.001
        unsafe = rapid[1:] & xy_move & (np.minimum(points[:-1, 2], points[1:, 2]) < 4.999)
        assert not unsafe.any(), name
        report["paths"][name] = {"points": len(points), "ideal_feed_time_s": float(data["time"][-1]),
                                 "min_z_mm": float(points[:, 2].min()), "unsafe_xy_rapids": int(unsafe.sum()),
                                 "sha256": hashlib.sha256((SOURCE / name).read_bytes()).hexdigest()}
    # Independent sampled clearance check: max 0.15 mm along each cut segment.
    # Lipschitz distance bound makes the reported lower bound conservative.
    a = read_paths("trajectories_A.csv")
    samples = []
    for i in range(1, len(a["points"])):
        if not a["rapid"][i] and min(a["points"][i-1:i+1, 2]) < 0:
            start, end = a["points"][i-1:i+1, :2]
            n = max(2, math.ceil(np.linalg.norm(end-start) / 0.15) + 1)
            samples.extend(np.linspace(start, end, n))
    polygons = geometry["knots"] + geometry["preserved_defects"]
    clearance = min(-cv2.pointPolygonTest(np.array(p["observed_polygon_mm"], np.float32),
                                         tuple(map(float, point)), True)
                    for p in polygons for point in samples) - 1.0 - 0.075
    assert clearance > 0
    report["engraving_clearance_lower_bound_mm"] = float(clearance)

    background = cv2.imread(str(ROOT / "experiments/cnc_vision/table-background-synthetic.png"))
    assert background is not None
    background = cv2.resize(background, (1600, 1000), interpolation=cv2.INTER_AREA)
    sift = cv2.SIFT_create(nfeatures=8000, contrastThreshold=0.015)
    reference_keys, reference_desc = sift.detectAndCompute(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), None)
    expected_poses = [dict(x=230.0, y=160.0, angle=17.0), dict(x=180.0, y=270.0, angle=-22.0),
                      dict(x=350.0, y=90.0, angle=32.0)]
    local_corners = np.array([[0, height], [width, height], [width, 0], [0, 0]])
    input_corners = np.float32([[0, 0], [photo.shape[1]-1, 0],
                                [photo.shape[1]-1, photo.shape[0]-1], [0, photo.shape[0]-1]])
    for case, expected in enumerate(expected_poses):
        target = pose_points(local_corners, expected)
        destination = np.float32(np.column_stack((target[:, 0]*2, (500-target[:, 1])*2)))
        matrix = cv2.getPerspectiveTransform(input_corners, destination)
        board = cv2.warpPerspective(photo, matrix, (1600, 1000))
        mask = cv2.warpPerspective(np.full(photo.shape[:2], 255, np.uint8), matrix, (1600, 1000))
        frame = background.copy()
        frame[mask > 0] = board[mask > 0]
        # A simulated camera frame with a separate resampling/compression step.
        frame = cv2.convertScaleAbs(frame, alpha=0.96, beta=3)
        path = OUTPUT / f"table-pose-{case+1}.jpg"
        cv2.imwrite(str(path), frame, [cv2.IMWRITE_JPEG_QUALITY, 65])
        frame = cv2.imread(str(path))
        target_keys, target_desc = sift.detectAndCompute(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), None)
        pairs = cv2.BFMatcher().knnMatch(reference_desc, target_desc, k=2)
        good = [first for first, second in pairs if first.distance < 0.68*second.distance]
        reference_px = np.float64([reference_keys[m.queryIdx].pt for m in good])
        target_px = np.float64([target_keys[m.trainIdx].pt for m in good])
        reference_mm = np.column_stack((reference_px[:, 0]*width/640, (360-reference_px[:, 1])*height/360))
        target_mm = np.column_stack((target_px[:, 0]/2, 500-target_px[:, 1]/2))
        _, inliers = cv2.estimateAffinePartial2D(reference_mm, target_mm, method=cv2.RANSAC,
                                                ransacReprojThreshold=1.1, maxIters=4000)
        assert inliers is not None
        selection = inliers[:, 0].astype(bool)
        assert selection.sum() >= 20, (len(reference_keys), len(target_keys), len(good), int(selection.sum()))
        source_inliers, target_inliers = reference_mm[selection], target_mm[selection]
        source_mean, target_mean = source_inliers.mean(axis=0), target_inliers.mean(axis=0)
        u, _, vt = np.linalg.svd((source_inliers-source_mean).T @ (target_inliers-target_mean))
        rotation = vt.T @ u.T
        assert np.linalg.det(rotation) > 0
        translation = target_mean - rotation @ source_mean
        actual = dict(x=float(translation[0]), y=float(translation[1]),
                      angle=float(np.degrees(np.arctan2(rotation[1, 0], rotation[0, 0]))))
        errors = np.linalg.norm(pose_points(local_corners, actual)-target, axis=1)
        assert errors.max() < 0.8, errors
        # Reuse production CNC Runtime rigid XY transform; Z must remain unchanged.
        transformed = pose_points(a["points"], actual)
        assert np.array_equal(transformed[:, 2], a["points"][:, 2])
        assert np.allclose(np.linalg.norm(np.diff(transformed[:, :2], axis=0), axis=1),
                           np.linalg.norm(np.diff(a["points"][:, :2], axis=0), axis=1))
        entry = dict(frame=path.name, expected_pose=expected, detected_pose=actual,
                     matches=len(good), inliers=int(selection.sum()), max_corner_error_mm=float(errors.max()),
                     reference_inliers_px=reference_px[selection][:60].tolist(),
                     target_inliers_px=target_px[selection][:60].tolist())
        report["registration"].append(entry)
        np.save(OUTPUT / f"transformed-pose-{case+1}.npy", transformed)
    report["passed"] = True
    (OUTPUT / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    data = prepare()
    print(json.dumps({k: v for k, v in data.items() if k != "registration"}, ensure_ascii=False, indent=2))
    print("Registration:", [(r["inliers"], round(r["max_corner_error_mm"], 3)) for r in data["registration"]])
