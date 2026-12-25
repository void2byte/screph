"""Actual Industrial plane consumer across nonlinear CV and a nonzero ROI."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from camera_calibration.application.advanced import advanced_to_dict
from screen_selector.cv.methods import get_method_by_step_type
from screen_selector.cv.methods.core.spatial import CVSpatialState, CVSpatialUpdate, write_spatial_state
from screen_selector.cv.methods.core.types import CVResultStatus
from vision.calibration.mapping import PixelMapping
from tests.test_camera_calibration_advanced import plane_fixture


def CalibratedPlaneMeasureStep():
    method = get_method_by_step_type("calibrated_plane_measure")
    assert method is not None
    return method


def test_industrial_plane_actual_nonlinear_mapping_distance_and_exact_ref():
    plane, camera, _, _, pixels = plane_fixture()
    artifact = advanced_to_dict(plane)
    profile = SimpleNamespace(model=camera.model, image_size=camera.image_size, K=camera.K, D=camera.D,
                              digest=camera.lens_ref["digest"])
    spatial = CVSpatialState.identity(image_shape_value=(480, 640, 3))
    spatial = spatial.apply_update(CVSpatialUpdate.from_mapping(PixelMapping.lens(profile), output_shape=(480, 640, 3)))
    crop = [[.5, 0., -100.], [0., .5, -75.], [0., 0., 1.]]
    spatial = spatial.apply_update(CVSpatialUpdate.from_matrix(crop, output_shape=(150, 200, 3), reason="crop_resize"))
    current = spatial.map_points_base_to_current(pixels[:2])
    params = {"plane_calibration": json.dumps(artifact), "x1": current[0, 0], "y1": current[0, 1],
              "x2": current[1, 0], "y2": current[1, 1]}
    image = np.zeros((150, 200, 3), np.uint8)
    result = CalibratedPlaneMeasureStep().run_as_step(image, params, {"base_img": np.zeros((480, 640, 3), np.uint8),
                                                                   "data": write_spatial_state({}, spatial)})
    assert result.status == CVResultStatus.OK
    measurement = result.data["industrial"]["measurements"][0]
    assert measurement["value"] == pytest.approx(60, abs=1e-4)
    assert measurement["plane_ref"]["digest"] == artifact["digest"]
    assert measurement["measurement_basis"] == "exact_calibrated_plane"
    typed = result.values.value["measurements"][0]
    assert typed["quantities"]["distance"]["unit"] == "mm"
    assert typed["basis"]["plane_ref"]["digest"] == artifact["digest"]
    assert "pixel_mapping" in result.values.value["source"]["spatial"]


def test_industrial_plane_initial_roi_requires_origin_then_preserves_mm():
    plane, _, _, _, pixels = plane_fixture()
    artifact = advanced_to_dict(plane)
    roi_pixels = pixels[:2] - [200, 150]
    image = np.zeros((150, 200, 3), np.uint8)
    params = {"plane_calibration": artifact, "x1": roi_pixels[0, 0], "y1": roi_pixels[0, 1],
              "x2": roi_pixels[1, 0], "y2": roi_pixels[1, 1]}
    step = CalibratedPlaneMeasureStep()
    assert step.run_as_step(image, params, {"base_img": image}).status == CVResultStatus.USER_CONFIG_ERROR
    params["raw_from_base_json"] = json.dumps([[1., 0., 200.], [0., 1., 150.], [0., 0., 1.]])
    result = step.run_as_step(image, params, {"base_img": image})
    assert result.status == CVResultStatus.OK
    assert result.data["industrial"]["measurements"][0]["value"] == pytest.approx(60, abs=1e-4)
    mapping = PixelMapping.from_data(result.values.value["measurements"][0]["basis"]["raw_from_base"])
    np.testing.assert_allclose(mapping.map_points([[0, 0]]), [[200, 150]])
    params["object_height_mm"] = 3.
    assert step.run_as_step(image, params, {"base_img": image}).status == CVResultStatus.USER_CONFIG_ERROR


def test_industrial_plane_contour_outputs_metric_area_and_perimeter():
    plane, camera, pose, _, _ = plane_fixture()
    objects = np.array([[20., 20., 0.], [80., 20., 0.], [80., 60., 0.], [20., 60., 0.]])
    contour = camera.project(objects, pose).reshape(-1, 1, 2)
    image = np.zeros((480, 640, 3), np.uint8)
    params = {"plane_calibration": advanced_to_dict(plane), "measurement": "contours"}
    result = CalibratedPlaneMeasureStep().run_as_step(image, params, {"base_img": image, "contours": [contour]})
    assert result.status == CVResultStatus.OK
    measurement = result.data["industrial"]["measurements"][0]
    assert measurement["area_mm2"] == pytest.approx(2400, abs=3)
    assert measurement["perimeter_mm"] == pytest.approx(200, abs=.1)
    assert result.values.value["measurements"][0]["quantities"]["area"] == {
        "value": measurement["area_mm2"], "unit": "mm2"}
