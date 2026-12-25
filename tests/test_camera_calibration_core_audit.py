"""Numerical admission, immutable evidence and atomic calibration drafts."""
from dataclasses import asdict, replace
import hashlib

import cv2
import numpy as np
from PIL import Image, PngImagePlugin
import pytest

from camera_calibration.application.datasets import _validate, SCHEMA
from camera_calibration.application.exports import RECIPE_KEY, export_image
from camera_calibration.application.recipes import CalibrationApplicationError, execute_correction, make_correction_recipe
from camera_calibration.application.session import CalibrationSession
from camera_calibration.application.worker import _undistort, load_image
from camera_calibration.domain import create_external_profile, create_profile
from camera_calibration.domain.binding import AcquisitionGeometry, ProfileRef, SourceBinding
from camera_calibration.domain.profile import canonical_bytes
from camera_calibration.persistence import profile_from_dict, profile_to_dict, save_profile
from tests.test_camera_calibration_core import synthetic
from vision.calibration import CalibrationError, TargetSpec, solve_calibration
from vision.calibration.advanced_geometry import CameraGeometry
from vision.calibration.mapping import PixelMapping
from vision.calibration.stereo import rectified_points


def optic(*, model="pinhole_brown5", distortion=None):
    return create_external_profile(name="Audit lens", model=model, image_size=(320, 240),
        K=((220., 0., 160.), (0., 220., 120.), (0., 0., 1.)),
        D=distortion if distortion is not None else (0.,) * (5 if model == "pinhole_brown5" else 4),
        format_name="manual", format_version="v1", source_sha256="a" * 64)


def test_strong_admissible_brown_inversion_recovers_rays_and_mapping():
    profile = optic(distortion=(-.3, .01, 0., 0., 0.))
    camera = CameraGeometry.from_profile(profile)
    rays = np.array([[.65, .48, 1.], [.75, .5, 1.]])
    raw = camera.project(rays, np.eye(4))
    np.testing.assert_allclose(camera.normalized(raw), rays[:, :2], atol=1e-8)
    projection = np.column_stack((np.asarray(profile.K), np.array([-100., 0., 0.])))
    corrected = rectified_points(camera, raw, np.eye(3), projection)
    np.testing.assert_allclose(corrected, rays[:, :2] * [220., 220.] + [160., 120.], atol=1e-6)
    mapping = PixelMapping.lens(profile)
    np.testing.assert_allclose(mapping.inverted().map_points(mapping.map_points(raw)), raw, atol=1e-6)
    # Inversion cannot invent a ray for an unreachable peripheral raw point.
    with pytest.raises(CalibrationError, match="converged domain"):
        mapping.map_points([[319., 239.]])
    # Pull-sampled image correction needs the forward optical map, including
    # zero border, and is independent of that unreachable input point.
    image = np.full((240, 320, 3), 255, np.uint8)
    corrected, _, support, _ = execute_correction(image, make_correction_recipe(profile))
    assert corrected.shape == image.shape and np.all(support == 255)


@pytest.mark.parametrize("model,distortion", [
    ("opencv_fisheye4", (-.12, 0., 0., 0.)),
    ("pinhole_brown5", (-.3, .01, 0., 0., 0.)),
])
def test_nonconverged_optical_coordinates_fail_closed(model, distortion):
    profile = optic(model=model, distortion=distortion)
    for invert in (PixelMapping.lens(profile).map_points, CameraGeometry.from_profile(profile).normalized):
        with pytest.raises(CalibrationError, match="converged domain"):
            invert([[500., 500.]])


def test_advanced_geometry_cannot_bypass_folding_admission():
    with pytest.raises(CalibrationError, match="folds"):
        CameraGeometry("pinhole_brown5", (320, 240),
            ((220., 0., 160.), (0., 220., 120.), (0., 0., 1.)), (-10., 0., 0., 0., 0.),
            {"id": "folded", "revision": 1, "digest": "a" * 64})


def test_linear_support_excludes_pixels_mixed_with_zero_border():
    profile = optic(distortion=(.1, .01, 0., 0., 0.))
    image = np.full((240, 320, 3), 255, np.uint8)
    corrected, _, support, receipt = execute_correction(image, make_correction_recipe(profile))
    full_samples = (corrected[..., 0] == 255)
    np.testing.assert_array_equal(support == 255, full_samples)
    assert np.any((corrected[..., 0] > 0) & ~full_samples)
    assert receipt["valid_fraction"] == np.mean(full_samples)


@pytest.mark.parametrize("geometry,error", [
    (AcquisitionGeometry((640, 480), "another-mode"), "acquisition raster"),
    (AcquisitionGeometry((320, 240), "raw", processing_chain=("lens_corrected",)), "unprocessed raw"),
])
def test_direct_recipe_cannot_bypass_raw_source_binding_guards(geometry, error):
    profile = optic()
    binding = SourceBinding("source", "revision", "hardware-camera", "hardware", "fixed-focus", geometry, ProfileRef.of(profile))
    with pytest.raises(CalibrationApplicationError, match=error):
        make_correction_recipe(profile, binding)


def test_export_retains_exact_correction_and_rejects_raw_changed_or_relabelled_pixels(tmp_path):
    profile = optic(distortion=(.1, .01, 0., 0., 0.))
    profile_path, raw_path = tmp_path / "profile.json", tmp_path / "raw.png"
    save_profile(profile_path, profile)
    image = np.random.default_rng(101).integers(0, 256, (240, 320, 3), np.uint8)
    assert cv2.imwrite(str(raw_path), image)
    destination = tmp_path / "export.png"
    destination.write_bytes(b"previous publication")
    payload = {"image_path": raw_path, "profile_path": profile_path, "path": destination}
    with pytest.raises(ValueError, match="original correction evidence"):
        export_image(payload, tmp_path)
    assert destination.read_bytes() == b"previous publication"
    directory = tmp_path / "worker"
    directory.mkdir()
    result = _undistort({"image_path": raw_path, "profile_path": profile_path}, directory)
    corrected = result["image_path"]
    with Image.open(corrected) as original:
        evidence = original.info[RECIPE_KEY]
    export_image({**payload, "image_path": corrected}, tmp_path)
    with Image.open(destination) as exported:
        assert exported.info[RECIPE_KEY] == evidence
    with pytest.raises(ValueError, match="corrected"):
        load_image(corrected)
    other_path = tmp_path / "other.json"
    save_profile(other_path, optic())
    with pytest.raises(ValueError, match="another calibration"):
        export_image({**payload, "image_path": corrected, "profile_path": other_path}, tmp_path)
    info = PngImagePlugin.PngInfo()
    info.add_itxt(RECIPE_KEY, evidence)
    Image.fromarray(np.zeros_like(image)).save(corrected, pnginfo=info)
    with pytest.raises(ValueError, match="pixels differ"):
        export_image({**payload, "image_path": corrected}, tmp_path)


def test_solved_report_cannot_omit_pixels_and_claim_independent_validation():
    views, _, _ = synthetic()
    profile = create_profile(solve_calibration(views, validation_ids=[v.uid for v in views[-3:]]), TargetSpec(), "Audit")
    data = profile_to_dict(profile)
    data["report"]["observation_digests"] = []
    data["digest"] = hashlib.sha256(canonical_bytes({key: value for key, value in data.items() if key != "digest"})).hexdigest()
    with pytest.raises(CalibrationError, match="digests do not match"):
        profile_from_dict(data)


def test_invalid_sample_batch_preserves_revision_profile_and_previous_samples():
    views, _, _ = synthetic()
    item = {"uid": views[0].uid, "name": "view", "path": "raw.png", "observation": asdict(views[0])}
    session = CalibrationSession(profile_path="previous-profile.json")
    bad = {**item, "uid": "different-id"}
    with pytest.raises(ValueError, match="sample_identity"):
        session.add([item, bad], automatic=False)
    assert not session.samples and session.revision == 0 and session.profile_path == "previous-profile.json"
    session.add([item], automatic=False)
    with pytest.raises(ValueError, match="sample_identity"):
        session.add([item], automatic=False)
    assert len(session.samples) == 1 and session.revision == 1


def test_reencoding_same_geometry_cannot_be_admitted_as_an_independent_view():
    views, _, _ = synthetic()
    repeated = replace(views[0], uid="new-id", image_digest="b" * 64)
    items = [{"uid": view.uid, "name": view.uid, "path": "raw.png", "observation": asdict(view), "role": "training"}
        for view in (views[0], repeated)]
    session = CalibrationSession()
    session.add(items, automatic=False)
    assert session.samples[1].reason == "duplicate_correspondences" and session.samples[1].role == "excluded"
    with pytest.raises(ValueError, match="duplicate_correspondences"):
        session.set_role(1, "validation")
    with pytest.raises(CalibrationError, match="Duplicate target correspondences"):
        _validate({"schema": SCHEMA, "target": asdict(TargetSpec()), "model": "pinhole_brown5", "items": items})
