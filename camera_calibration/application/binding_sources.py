"""Content identity for already frozen UAV input bundles; no acquisition or UI."""
import hashlib

from camera_calibration.domain.profile import canonical_bytes
from vision.calibration import CalibrationError


def uav_input_identity(inputs):
    frames = getattr(inputs, "frames", None)
    if not isinstance(frames, dict) or not frames or len(frames) > 10000:
        raise CalibrationError("UAV calibration requires a bounded frozen input bundle")
    identities = []
    sizes = set()
    for key, frame in sorted(frames.items()):
        image = getattr(frame, "image", None)
        if image is None or image.ndim not in (2, 3) or not image.size:
            raise CalibrationError("UAV calibration input image is unavailable")
        sizes.add((image.shape[1], image.shape[0]))
        identities.append({"source_ref": key, "content_hash": frame.content_hash})
        if frame.metadata.get("processing_chain") or frame.metadata.get("camera_correction") or frame.metadata.get("calibration_recipe"):
            raise CalibrationError("UAV optics require raw inputs")
    if len(sizes) != 1:
        raise CalibrationError("UAV calibration inputs have different raster geometry")
    return hashlib.sha256(canonical_bytes({"frames": identities})).hexdigest(), sizes.pop()
