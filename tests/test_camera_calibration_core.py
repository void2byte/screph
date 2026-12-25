"""Seeded raw-pixel numerical evidence, independent of Qt/camera hardware."""
from dataclasses import replace
import hashlib

import cv2
import numpy as np
import pytest

from vision.calibration import CalibrationError, Observation, TargetSpec, check_undistortion_geometry, detect_target, solve_calibration, undistort_image
from vision.calibration.detection import target_board
from vision.calibration.geometry import project_points
from camera_calibration.domain import create_profile
from camera_calibration.domain.profile import canonical_bytes
from camera_calibration.persistence import decode_profile, encode_profile, load_profile, profile_from_dict, profile_to_dict, save_profile


def synthetic(model="pinhole_brown5", *, heldout_noise=0.0):
    rng = np.random.default_rng(4211)
    focal = 500 if model == "opencv_fisheye4" else 850
    K = np.array(((focal, 0, 640), (0, focal - 10, 480), (0, 0, 1)), dtype=float)
    D = np.array((-.13, .045, .0007, -.0005, .003) if model == "pinhole_brown5" else (-.07, .01, -.003, .0005))
    objects = np.zeros((54, 3))
    objects[:, :2] = np.mgrid[0:9, 0:6].T.reshape(-1, 2) * .04
    objects[:, :2] -= (0.16, 0.10)
    observations = []
    for i in range(15):
        rvec = rng.uniform(-.55, .55, 3)
        if model == "opencv_fisheye4":
            # Wide ray-angle coverage is needed to identify all four powers.
            tvec = np.array((rng.uniform(-.32, .32), rng.uniform(-.23, .23), rng.uniform(.35, .65)))
        else:
            tvec = np.array((rng.uniform(-.23, .23), rng.uniform(-.16, .16), rng.uniform(.70, 1.05)))
        pixels = project_points(objects, rvec, tvec, K, D, model)
        pixels += rng.normal(0, .04 if i < 12 else heldout_noise, pixels.shape)
        assert (pixels > 0).all() and (pixels < (1280, 960)).all()
        observations.append(Observation(f"view-{i}", (1280, 960), objects, pixels, hashlib.sha256(f"frame-{i}".encode()).hexdigest()))
    return observations, K, D


@pytest.mark.parametrize("model", ("pinhole_brown5", "opencv_fisheye4"))
def test_seeded_solver_recovers_known_intrinsics_and_validates_independent_views(model):
    observations, K, D = synthetic(model)
    result = solve_calibration(observations, model, tuple(v.uid for v in observations[-3:]))
    np.testing.assert_allclose(np.asarray(result.K)[:2], K[:2], atol=2.0, rtol=.003)
    np.testing.assert_allclose(result.D, D, atol=.1)
    assert result.training_rms < .09
    assert result.heldout_rms < .2
    assert len(result.D) == (5 if model == "pinhole_brown5" else 4)
    assert len(result.training_ids) == 12 and len(result.validation_ids) == 3
    assert all(v.held_out == (v.uid in result.validation_ids) for v in result.view_errors)
    raw = np.zeros((960, 1280, 3), np.uint8)
    corrected = undistort_image(raw, result)
    assert corrected.shape == raw.shape and corrected.dtype == raw.dtype


@pytest.mark.parametrize("model", ("pinhole_brown5", "opencv_fisheye4"))
def test_heldout_pixels_do_not_change_solved_intrinsics(model):
    clean, _, _ = synthetic(model)
    noisy, _, _ = synthetic(model, heldout_noise=2.0)
    ids = tuple(v.uid for v in clean[-3:])
    result = solve_calibration(clean, model, ids)
    changed = solve_calibration(noisy, model, ids)
    assert result.K == changed.K and result.D == changed.D
    assert changed.heldout_rms > 2.0 and changed.training_rms == result.training_rms
    assert "heldout_error_exceeds_training_error" in changed.warnings


def test_admission_rejects_duplicates_dimensions_and_missing_holdout():
    observations, _, _ = synthetic()
    with pytest.raises(CalibrationError, match="held-out"):
        solve_calibration(observations)
    with pytest.raises(CalibrationError, match="digest"):
        solve_calibration([*observations[:10], replace(observations[10], image_digest=observations[0].image_digest)])
    with pytest.raises(CalibrationError, match="dimensions"):
        solve_calibration([*observations[:10], replace(observations[10], image_size=(1400, 960))])
    with pytest.raises(CalibrationError, match="identities"):
        solve_calibration(observations, validation_ids=("missing",))
    exploratory = solve_calibration(observations[:8], min_validation_views=0)
    assert exploratory.heldout_rms is None and "no_independent_validation" in exploratory.warnings


def test_invalid_observation_points_are_rejected():
    observations, _, _ = synthetic()
    observation = observations[0]
    pixels = np.asarray(observation.image_points)
    pixels[0] = (float("nan"), 0)
    with pytest.raises(CalibrationError, match="Non-finite"):
        replace(observation, image_points=pixels)
    with pytest.raises(CalibrationError, match="Degenerate"):
        replace(observation, object_points=np.zeros((54, 3)))
    with pytest.raises(CalibrationError, match="correspondences"):
        solve_calibration([observation, replace(observation, uid="new-id", image_digest="0" * 64)])


@pytest.fixture(scope="module")
def profile():
    observations, _, _ = synthetic()
    result = solve_calibration(observations, validation_ids=tuple(v.uid for v in observations[-3:]))
    return create_profile(result, TargetSpec(square_size=.04, metric=True), "Test optic", "Camera A")


def test_profile_roundtrip_is_immutable_and_atomic(tmp_path, profile):
    path = tmp_path / "calibration.json"
    save_profile(path, profile)
    assert load_profile(path) == profile
    assert profile_from_dict(profile_to_dict(profile)) == profile
    assert decode_profile(encode_profile(profile)) == profile
    assert not list(tmp_path.glob(".screph-calibration-*"))
    with pytest.raises(TypeError):
        profile.K[0][0] = 1
    with pytest.raises(CalibrationError, match="size"):
        undistort_image(np.zeros((480, 640, 3), np.uint8), profile)


def test_profile_rejects_tampering_and_rehashed_wrong_geometry(profile):
    data = profile_to_dict(profile)
    data["K"][0][0] += 2
    with pytest.raises(CalibrationError, match="integrity"):
        profile_from_dict(data)
    data["digest"] = hashlib.sha256(canonical_bytes({k: v for k, v in data.items() if k != "digest"})).hexdigest()
    with pytest.raises(CalibrationError, match="report"):
        profile_from_dict(data)


def test_atomic_failure_keeps_previous_profile_and_cleans_stage(tmp_path, profile, monkeypatch):
    from camera_calibration.persistence import files

    path = tmp_path / "profile.json"
    save_profile(path, profile)
    previous = path.read_bytes()
    def fail_replace(source, destination):
        raise OSError("publication denied")
    monkeypatch.setattr(files.os, "replace", fail_replace)
    with pytest.raises(OSError, match="publication denied"):
        save_profile(path, profile)
    assert path.read_bytes() == previous
    assert not list(tmp_path.glob(".screph-calibration-*"))


@pytest.mark.parametrize("mutation", (
    lambda data: data.update(extra="unrecognized"),
    lambda data: data.update(version=True),
    lambda data: data["D"].append(0),
    lambda data: data["K"][0].__setitem__(0, "850"),
    lambda data: data["K"][0].__setitem__(0, False),
    lambda data: data["K"][2].__setitem__(2, 0),
    lambda data: data["report"]["training_ids"].append(data["report"]["validation_ids"][0]),
))
def test_profile_closed_shape_and_strict_values(profile, mutation):
    data = profile_to_dict(profile)
    mutation(data)
    data["digest"] = hashlib.sha256(canonical_bytes({k: v for k, v in data.items() if k != "digest"})).hexdigest()
    with pytest.raises(CalibrationError):
        profile_from_dict(data)


def test_codec_rejects_duplicate_fields_nonfinite_and_oversized(profile):
    encoded = encode_profile(profile)
    with pytest.raises(CalibrationError):
        decode_profile(encoded[:-1] + b',"version":1}')
    with pytest.raises(CalibrationError):
        decode_profile(b'{"K":NaN}')
    with pytest.raises(CalibrationError, match="size"):
        decode_profile(b" " * 512001)


def test_folding_geometry_is_rejected():
    K = ((100.0, 0., 320.), (0., 100., 240.), (0., 0., 1.))
    with pytest.raises(CalibrationError, match="folds"):
        check_undistortion_geometry("pinhole_brown5", (640, 480), K, (-1., 0., 0., 0., 0.))


def test_invalid_camera_matrices_and_image_inputs():
    K = np.array(((500., 0., 320.), (0., 500., 240.), (0., 0., 1.)))
    bad = K.copy()
    bad[2, 2] += 1e-6
    with pytest.raises(CalibrationError, match="canonical"):
        check_undistortion_geometry("pinhole_brown5", (640, 480), bad, (0.,) * 5)
    bad = K.copy()
    bad[0, 0] = -500
    with pytest.raises(CalibrationError, match="positive"):
        check_undistortion_geometry("pinhole_brown5", (640, 480), bad, (0.,) * 5)
    with pytest.raises(CalibrationError, match="Non-finite"):
        check_undistortion_geometry("pinhole_brown5", (640, 480), K, (float("inf"), 0., 0., 0., 0.))
    with pytest.raises(CalibrationError, match="uint8"):
        detect_target(np.zeros((100, 100, 3), np.float32), TargetSpec(), "invalid-image")


def test_real_checkerboard_detection_and_absent_target():
    target = TargetSpec(columns=9, rows=6, square_size=.04)
    raster = np.full((560, 800), 255, np.uint8)
    for row in range(7):
        for col in range(10):
            if (row + col) % 2 == 0:
                raster[70 + row * 60:70 + (row + 1) * 60, 100 + col * 60:100 + (col + 1) * 60] = 0
    result = detect_target(cv2.cvtColor(raster, cv2.COLOR_GRAY2BGR), target, "checkerboard")
    assert result.observation is not None and len(result.observation.image_points) == 54
    assert result.quality.coverage > .25 and result.quality.blur > 0
    assert detect_target(np.zeros((200, 300, 3), np.uint8), target, "absent").observation is None


def test_real_charuco_detection_generic_correspondences():
    target = TargetSpec(kind="charuco", columns=8, rows=6, square_size=.04)
    board = target_board(target)
    raster = board.generateImage((800, 600), marginSize=30)
    result = detect_target(raster, target, "charuco")
    assert result.observation is not None
    assert len(result.observation.image_points) >= 30
    objects = np.asarray(result.observation.object_points)
    assert (objects[:, 2] == 0).all()
    assert objects[:, 0].max() < target.columns * target.square_size
