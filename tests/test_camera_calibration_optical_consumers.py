"""Numerical and lineage evidence for optical consumers."""
from dataclasses import replace
import json
import cv2
import numpy as np
import pytest
from camera_calibration.application.recipes import CalibrationApplicationError, execute_correction, make_correction_recipe
from camera_calibration.domain.profile import create_external_profile
from camera_calibration.domain.binding import AcquisitionGeometry, ProfileRef, SourceBinding
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.methods.core.spatial import CVSpatialState, CVSpatialUpdate, remap_box_xyxy
from vision.calibration.mapping import PixelMapping


def profile(model="pinhole_brown5"):
    return create_external_profile(name="Known optic", model=model, image_size=(320, 240),
        K=((230, 0, 160), (0, 225, 120), (0, 0, 1)),
        D=(-.2, .04, .001, -.002, .001) if model == "pinhole_brown5" else (-.03, .003, -.0004, .00005),
        format_name="manual", format_version="1", source_sha256="a"*64)


@pytest.mark.parametrize("model", ("pinhole_brown5", "opencv_fisheye4"))
def test_optical_roundtrip_and_mask_sampling_with_crop_resize(model):
    mapping = PixelMapping.lens(profile(model))
    raw = np.array([[35, 35], [150, 75], [280, 210]], float)
    np.testing.assert_allclose(mapping.inverted().map_points(mapping.map_points(raw)), raw, atol=1e-5)
    state = CVSpatialState.identity(image_shape_value=(240, 320, 3)).apply_update(
        CVSpatialUpdate.from_mapping(mapping, output_shape=(240, 320, 3)))
    state = state.apply_update(CVSpatialUpdate.from_matrix([[.5,0,-15],[0,.5,-10],[0,0,1]], output_shape=(100,130,3)))
    restored = CVSpatialState.from_data(json.loads(json.dumps(state.to_data())))
    np.testing.assert_allclose(restored.map_points_current_to_base(restored.map_points_base_to_current(raw)), raw, atol=1e-5)
    with pytest.raises(ValueError, match="Nonlinear"):
        restored.current_to_base_matrix()
    mask = np.zeros((100,130),np.uint8); mask[30:50,30:60] = 7
    remapped = restored.remap_mask_current_to_base(mask)
    assert set(np.unique(remapped)) == {0,7} and remapped.shape == (240,320)
    assert np.count_nonzero(remapped) > np.count_nonzero(mask)
    boundary = restored.current_to_base_transform().boundary((20,15,110,85))
    box = remap_box_xyxy((20,15,110,85), restored.current_to_base_transform())
    assert np.all(boundary >= np.asarray(box[:2])-1e-8) and np.all(boundary <= np.asarray(box[2:])+1e-8)


@pytest.mark.parametrize("model", ("pinhole_brown5", "opencv_fisheye4"))
def test_recipe_pixels_match_opencv_and_require_exact_source(model):
    optic = profile(model)
    binding = SourceBinding("source-A","revision1","Camera-A","operator_confirmed","focus-fixed",AcquisitionGeometry((320,240),"full"),ProfileRef.of(optic))
    recipe = make_correction_recipe(optic,binding)
    image = np.random.default_rng(14).integers(0,256,(240,320,3),np.uint8)
    actual,mapping,support,receipt = execute_correction(image,recipe,source_binding=binding)
    K,D = np.array(optic.K),np.array(optic.D)
    expected = cv2.fisheye.undistortImage(image,K,D,Knew=K,new_size=optic.image_size) if model == "opencv_fisheye4" else cv2.undistort(image,K,D,None,K)
    assert np.max(np.abs(actual.astype(float)-expected.astype(float))) <= 8
    assert np.mean(np.abs(actual.astype(float)-expected.astype(float))) < .02
    assert support.shape == image.shape[:2] and receipt["profile_digest"] == optic.digest
    for incompatible in (None,replace(binding,camera_identity="Camera-B"),replace(binding,lens_state="refocused")):
        with pytest.raises(CalibrationApplicationError,match="Source identity"):
            execute_correction(image,recipe,source_binding=incompatible)
    with pytest.raises(CalibrationApplicationError,match="double correction"):
        execute_correction(actual,recipe,source_binding=binding,prior_mapping=mapping)
    bad = json.loads(json.dumps(recipe)); bad["profile"]["K"][0][0] += 1
    with pytest.raises(CalibrationApplicationError,match="digest"):
        execute_correction(image,bad,source_binding=binding)


def test_saved_optical_frame_transform_roundtrip_and_inverse():
    mapping = PixelMapping.lens(profile()).inverted().then([[1,0,20],[0,1,30],[0,0,1]])
    frame = FrameTransform2D(matrix=np.eye(3),model="optical",pixel_mapping=mapping,
        direction="source_to_target",source_space="cv_output_px",target_space="canonical_source_px",
        source_frame_ref="artifact:corrected",target_frame_ref="artifact:raw",source_size=(320,240),target_size=(640,480),valid=True)
    restored = FrameTransform2D.from_data(json.loads(json.dumps(frame.to_data())))
    points = [(50.,50.),(200.,150.)]
    np.testing.assert_allclose(restored.inverse().map_points(restored.map_points(points)),points,atol=1e-5)
    with pytest.raises(ValueError,match="nonlinear"):
        restored.normalized_matrix()


def test_cv_step_and_standalone_recipe_use_same_pixels_and_lineage():
    from screen_selector.cv.methods.preprocess.calibration import CameraUndistortStep
    from screen_selector.cv.methods.core.types import CVFrame
    image = np.zeros((240,320,3),np.uint8); image[80:160,80:240] = 255
    recipe = make_correction_recipe(profile()); frame = CVFrame.from_roi_image(image)
    step = CameraUndistortStep()
    result = step.run_as_step(image,{"recipe_json":json.dumps(recipe)},frame.to_pipeline_state())
    out = frame.apply_result(result)
    expected,_,_,_ = execute_correction(image,recipe)
    np.testing.assert_array_equal(out.working_image,expected)
    state = CVSpatialState.from_data(out.data["spatial"])
    assert state.pixel_mapping.optical_digests == (recipe["profile"]["digest"],)
    repeated = step.run_as_step(out.working_image,{"recipe_json":json.dumps(recipe)},out.to_pipeline_state())
    assert repeated.issues[0].code == "already_corrected"


def test_visual_odometry_exact_profile_rejects_another_same_size_camera():
    from screen_selector.cv.temporal.processors.visual_odometry import normalize_monocular_visual_odometry_params, monocular_visual_odometry_calibration_ref, CalibratedMonocularVisualOdometryProcessor
    from screen_selector.cv.temporal import TemporalExecutionContext
    from screen_selector.capture.application.temporal_reader import DecodedFramePacket
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef
    from camera_calibration.application.recipes import visual_odometry_parameters
    optic = profile("opencv_fisheye4")
    params = {**visual_odometry_parameters(optic),"calibration_sources":[{"asset_id":"a","asset_revision_id":"r"}]}
    normalized = normalize_monocular_visual_odometry_params(params)
    assert normalized["camera_profile"]["D"] == list(optic.D)
    assert monocular_visual_odometry_calibration_ref(normalized) == "camera_profile_sha256:"+optic.digest
    processor = CalibratedMonocularVisualOdometryProcessor()
    processor.open(TemporalExecutionContext(run_id="exact-profile", params=params))
    image = np.zeros((240,320,3),np.uint8)
    good = DecodedFramePacket(0,SourceFrameRef("a","r",source_frame_ordinal=0),None,image,"BGR")
    processor.process(good)
    bad = DecodedFramePacket(1,SourceFrameRef("different-camera","r",source_frame_ordinal=1),None,image,"BGR")
    with pytest.raises(RuntimeError,match="another source"):
        processor.process(bad)
    processor.close("test_completed")


@pytest.mark.parametrize("kind",("checkerboard","charuco"))
def test_printed_target_detects_exact_geometry(tmp_path,kind):
    from vision.calibration import TargetSpec,detect_target
    from vision.calibration.target_documents import save_target_document
    from PIL import Image
    target = TargetSpec(kind=kind,columns=7,rows=5,square_size=25,metric=True)
    path = tmp_path/"target.png"; save_target_document(path,target)
    assert detect_target(cv2.imread(str(path)),target,"printed").observation is not None
    with Image.open(path) as loaded:
        assert "screph.calibration.target" in loaded.info
        assert abs(loaded.info["dpi"][0]-121.92)<.02
