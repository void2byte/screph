"""Optical mappings preserve curved geometry and reject invalid acquisition."""
import json
from dataclasses import replace

import cv2
import numpy as np
import pytest

from camera_calibration.application.recipes import make_correction_recipe, execute_correction, CalibrationApplicationError
from camera_calibration.domain import create_external_profile
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.methods.core.spatial import remap_contour, remap_detection_items
from screen_selector.cv.results.cv_saver import _map_contours_points
from vision.calibration.mapping import PixelMapping, _optics_digest
from vision.calibration.contracts import CalibrationError


def profile(model="pinhole_brown5"):
    return create_external_profile(name="Curve fixture", model=model, image_size=(320,240),
        K=((220.,0.,160.), (0.,220.,120.), (0.,0.,1.)),
        D=(-.12,.01,0.,0.,0.) if model == "pinhole_brown5" else (0.,0.,0.,0.),
        format_name="manual", format_version="manual-v1", source_sha256="a"*64)


@pytest.mark.parametrize("model", ("pinhole_brown5", "opencv_fisheye4"))
def test_polyline_and_saved_contour_keep_curved_optical_boundary(model):
    mapping = PixelMapping.lens(profile(model))
    line = np.array([[35., 25.], [285., 25.]])
    dense = mapping.map_polyline(line)
    assert len(dense) > 2
    np.testing.assert_allclose(dense[[0,-1]], mapping.map_points(line), atol=1e-10)
    # The middle of this straight input lies off the chord in optical space.
    assert abs(dense[len(dense)//2,1] - np.mean(dense[[0,-1],1])) > .5
    payload = remap_detection_items({"geometry_type": "polyline", "points": line.tolist()}, mapping)
    np.testing.assert_allclose(payload["points"], dense)
    contour = np.array([[35.,25.], [285.,25.], [285.,210.], [35.,210.]])
    current = remap_contour(contour.reshape(-1,1,2), mapping, round_values=False)
    assert current.shape[1:] == (1,2) and len(current) > len(contour)
    saved = _map_contours_points([contour.tolist()], mapping)
    np.testing.assert_allclose(saved[0], current.reshape(-1,2))


def test_optical_payload_corruption_and_folding_fail_closed():
    data = PixelMapping.lens(profile()).to_data()
    data["steps"][0]["D"] = [0., 0., 0., 0., 0.]
    with pytest.raises(CalibrationError, match="content digest"):
        PixelMapping.from_data(data)
    data["steps"][0]["D"] = [-10., 0., 0., 0., 0.]
    data["steps"][0]["optics_sha256"] = _optics_digest(data["steps"][0])
    with pytest.raises(CalibrationError, match="folds"):
        PixelMapping.from_data(data)
    data = PixelMapping.lens(profile()).to_data()
    data["steps"][0]["profile_digest"] = "z" * 64
    with pytest.raises(CalibrationError, match="profile digest"):
        PixelMapping.from_data(data)


def test_acquisition_with_internal_projective_horizon_is_rejected():
    horizon = [[1.6,0,-159.9],[1.2,.001,-120],[.01,0,-1]]
    with pytest.raises(CalibrationApplicationError, match="affine"):
        make_correction_recipe(profile(), raw_from_input=horizon)


def test_curve_sampling_budget_and_bad_boundary_are_explicit():
    mapping = PixelMapping.lens(profile())
    points = [[0,0] if index % 2 else [200,200] for index in range(300)]
    with pytest.raises(CalibrationError, match="8192"):
        mapping.map_polyline(points)
    with pytest.raises(CalibrationError, match="boundary"):
        mapping.boundary((2,3,1,4))
    with pytest.raises(CalibrationError, match="boundary"):
        mapping.boundary((0,0,10,10), samples_per_edge=1000000)


@pytest.mark.parametrize("model", ("pinhole_brown5", "opencv_fisheye4"))
def test_recipe_matches_opencv_and_mask_labels_survive_roundtrip(model):
    optic = profile(model)
    y, x = np.mgrid[:240,:320]
    image = np.stack((x % 256, y % 256, (x+y) % 256), axis=-1).astype(np.uint8)
    corrected, mapping, support, receipt = execute_correction(image, make_correction_recipe(optic))
    K, D = np.asarray(optic.K), np.asarray(optic.D)
    if model == "opencv_fisheye4":
        mx, my = cv2.fisheye.initUndistortRectifyMap(K,D,np.eye(3),K,(320,240),cv2.CV_32FC1)
    else:
        mx, my = cv2.initUndistortRectifyMap(K,D,None,K,(320,240),cv2.CV_32FC1)
    expected = cv2.remap(image,mx,my,cv2.INTER_LINEAR)
    np.testing.assert_array_equal(corrected,expected)
    assert support.shape == image.shape[:2] and receipt["mapping"] == mapping.to_data()
    labels = np.where(x < 160, 2, 7).astype(np.uint8)
    assert set(np.unique(mapping.warp(labels, labels.shape))) <= {0,2,7}
    points = [[70.,60.],[160.,120.],[245.,180.]]
    np.testing.assert_allclose(mapping.inverted().map_points(mapping.map_points(points)), points, atol=1e-6)
    with pytest.raises(CalibrationApplicationError, match="double correction"):
        execute_correction(image, make_correction_recipe(optic), prior_mapping=mapping)


def test_optical_frame_transform_serializes_and_invalid_transform_cannot_present():
    mapping = PixelMapping.lens(profile())
    frame = FrameTransform2D(matrix=np.eye(3), model="optical", pixel_mapping=mapping,
        direction="source_to_target", source_space="raw_px", target_space="undistorted_px",
        source_frame_ref="raw", target_frame_ref="corrected", source_size=(320,240), target_size=(320,240), valid=True)
    restored = FrameTransform2D.from_data(json.loads(json.dumps(frame.to_data())))
    np.testing.assert_allclose(restored.map_points([[40.,30.]]), mapping.map_points([[40.,30.]]))
    assert restored.pixel_transform().to_data() == mapping.to_data()
    with pytest.raises(ValueError, match="nonlinear"):
        restored.normalized_matrix()
    with pytest.raises(ValueError, match="invalid"):
        replace(restored, valid=False).pixel_transform()
