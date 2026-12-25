"""One exact, portable optical recipe for the GUI and executable programs."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json

import cv2
import numpy as np

from camera_calibration.domain.binding import SourceBinding
from camera_calibration.domain.profile import canonical_bytes
from camera_calibration.persistence.codec import profile_from_dict, profile_to_dict
from vision.calibration.mapping import PixelMapping


class CalibrationApplicationError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def make_correction_recipe(profile, binding=None, *, input_size=None, raw_from_input=None):
    if binding is not None and binding.profile_ref.digest != profile.digest:
        raise CalibrationApplicationError("profile_mismatch", "Binding references another calibration")
    payload = {"schema": "screph.optical-recipe.v1", "implementation": "opencv-remap-linear.v1",
        "opencv_version": cv2.__version__, "profile": profile_to_dict(profile),
        "source_binding": binding.to_dict() if binding is not None else None,
        "input_size": list(input_size or profile.image_size), "input_space": "raw",
        "output_space": "undistorted", "raw_from_input": np.asarray(raw_from_input if raw_from_input is not None else np.eye(3)).tolist(),
        "interpolation": "linear", "border": "zero"}
    payload["digest"] = hashlib.sha256(canonical_bytes(payload)).hexdigest()
    parse_recipe(payload)
    return payload


def parse_recipe(value):
    if isinstance(value, str):
        if len(value.encode("utf-8")) > 1_000_000:
            raise CalibrationApplicationError("recipe_budget", "Optical recipe exceeds 1 MB")
        value = json.loads(value)
    required = {"schema", "implementation", "opencv_version", "profile", "source_binding", "input_size", "input_space", "output_space", "raw_from_input", "interpolation", "border", "digest"}
    if not isinstance(value, dict) or set(value) != required or value["schema"] != "screph.optical-recipe.v1":
        raise CalibrationApplicationError("recipe_schema", "Unsupported optical recipe")
    value = json.loads(canonical_bytes(value))
    digest = value.pop("digest")
    if digest != hashlib.sha256(canonical_bytes(value)).hexdigest():
        raise CalibrationApplicationError("recipe_integrity", "Optical recipe digest mismatch")
    value["digest"] = digest
    if (value["implementation"], value["interpolation"], value["border"], value["input_space"], value["output_space"]) != ("opencv-remap-linear.v1", "linear", "zero", "raw", "undistorted"):
        raise CalibrationApplicationError("recipe_unsupported", "Unsupported correction implementation or image space")
    if value["opencv_version"] != cv2.__version__:
        raise CalibrationApplicationError("runtime_version_mismatch", "Recipe requires OpenCV " + str(value["opencv_version"]))
    profile = profile_from_dict(value["profile"])
    binding = SourceBinding.from_dict(value["source_binding"]) if value["source_binding"] is not None else None
    if binding is not None and (binding.profile_ref.id, binding.profile_ref.revision, binding.profile_ref.digest) != (profile.id, profile.revision, profile.digest):
        raise CalibrationApplicationError("profile_mismatch", "Recipe binding references another profile")
    if binding is not None:
        if binding.geometry.image_size != profile.image_size:
            raise CalibrationApplicationError("geometry_mismatch", "Binding acquisition raster differs from the calibrated raw image")
        if binding.geometry.processing_chain:
            raise CalibrationApplicationError("already_corrected", "Optical source binding requires an unprocessed raw acquisition")
    from vision.calibration.contracts import image_size_checked
    width, height = image_size_checked(value["input_size"])
    raw_from_input = PixelMapping.from_matrix(value["raw_from_input"])
    matrix = np.asarray(value["raw_from_input"], dtype=np.float64)
    if not np.allclose(matrix[2], (0, 0, 1), atol=1e-12, rtol=0):
        raise CalibrationApplicationError("acquisition_transform_unsupported", "Input crop/resize/orientation requires an affine transform without a projective horizon")
    corners = raw_from_input.map_points([[0, 0], [width-1, 0], [width-1, height-1], [0, height-1]])
    if np.any(corners < -1e-6) or np.any(corners > np.asarray(profile.image_size)-1+1e-6):
        raise CalibrationApplicationError("geometry_mismatch", "Input crop/resize falls outside the calibrated image")
    return value, profile, binding


def execute_correction(image, recipe, *, source_binding=None, input_space="raw", prior_mapping=None):
    value, profile, binding = parse_recipe(recipe)
    if input_space != "raw" or (prior_mapping is not None and prior_mapping.optical_digests):
        raise CalibrationApplicationError("already_corrected", "Lens correction requires raw pixels; double correction is blocked")
    if binding is not None:
        actual = SourceBinding.from_dict(source_binding) if isinstance(source_binding, dict) else source_binding
        if actual != binding:
            raise CalibrationApplicationError("source_mismatch", "Source identity, revision, optics or sensor mode does not match the saved binding")
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim not in (2, 3) or (image.shape[1], image.shape[0]) != tuple(value["input_size"]):
        raise CalibrationApplicationError("geometry_mismatch", "Image dimensions/type do not match the saved recipe")
    raw_from_input = PixelMapping.from_matrix(value["raw_from_input"])
    mapping = raw_from_input.then(PixelMapping.lens(profile)).then(raw_from_input.inverted())
    output = mapping.warp(image, image.shape, interpolation=cv2.INTER_LINEAR)
    # Use the same interpolation footprint as the corrected raster. Nearest
    # support wrongly admits edge pixels whose linear sample mixes zero border.
    sampled_support = mapping.warp(np.full(image.shape[:2], 255, np.uint8), image.shape,
        interpolation=cv2.INTER_LINEAR)
    support = np.where(sampled_support == 255, 255, 0).astype(np.uint8)
    receipt = {"profile_digest": profile.digest, "recipe_digest": value["digest"],
        "input_space": "raw", "output_space": "undistorted", "valid_fraction": float(np.count_nonzero(support)/support.size),
        "mapping": mapping.to_data(), "opencv_version": cv2.__version__}
    return output, mapping, support, receipt


def visual_odometry_parameters(profile):
    """Exact embedded profile, consumed by the temporal owner without UI lookup."""
    return {"camera_profile": profile_to_dict(profile)}


def uav_calibration_bundle(profile, *, source_ref=""):
    from screen_selector.cv.uav.domain.calibration import UavCameraCalibrationBundle
    return UavCameraCalibrationBundle(profile.digest, profile.model,
        {"width": profile.image_size[0], "height": profile.image_size[1]},
        dict(fx=profile.K[0][0], fy=profile.K[1][1], cx=profile.K[0][2], cy=profile.K[1][2]),
        {"model": profile.model, "coeffs": list(profile.D)}, ("camera", "stream", "video", "image"), source_ref,
        {"camera_profile": profile_to_dict(profile), "origin": profile.origin,
         "qualification": "target_reprojection" if profile.report is not None else "external_unvalidated"})
