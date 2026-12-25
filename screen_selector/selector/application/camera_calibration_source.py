"""Exact Canvas material projection, without probing or opening a capture device."""
import re

from camera_calibration.domain.binding import AcquisitionGeometry
from vision.calibration import CalibrationError
from vision.calibration.contracts import checked_text


def _project_source_descriptor(canvas, descriptor):
    if not isinstance(descriptor, dict) or set(descriptor) != {"source_id", "source_revision", "geometry"}:
        return None
    try:
        checked_text(descriptor["source_id"], "source identity")
        checked_text(descriptor["source_revision"], "source revision")
        geometry = AcquisitionGeometry(**descriptor["geometry"])
    except (ValueError, TypeError):
        return None
    service = getattr(canvas, "camera_calibration_project_service", None)
    binding = service.binding_for_source(descriptor["source_id"]) if service else None
    if binding is not None and (binding.source_revision != descriptor["source_revision"] or binding.geometry != geometry):
        binding = None
    return {"source_id": descriptor["source_id"], "source_revision": descriptor["source_revision"],
            "geometry": geometry, "sensor_mode": geometry.sensor_mode,
            "camera_identity": binding.camera_identity if binding else "",
            "lens_state": binding.lens_state if binding else ""}


def current_capture_calibration_source(window):
    """Fresh Capture lease metadata, including before the first Canvas handoff."""
    canvas = getattr(window, "canvas_controller", None)
    widget = getattr(window, "screen_capture_widget", None)
    controller = getattr(getattr(widget, "controller", None), "source_controller", None)
    getter = getattr(controller, "calibration_source_context", None)
    if canvas is None or not callable(getter):
        return None
    try:
        descriptor = getter()
    except (ValueError, RuntimeError):
        return None
    return _project_source_descriptor(canvas, descriptor)


def current_canvas_calibration_source(canvas):
    """Describe the actual displayed material; settings never supply its identity.

    Portable image-content bindings do not authorize a newly acquired frame or
    silently rediscover a physical camera after restart.
    """
    source = getattr(canvas, "image_source", None)
    context = getattr(source, "context", None)
    digest = getattr(context, "source_image_sha256", "")
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        return None
    size = getattr(context, "raw_size_px", None)
    if not isinstance(size, dict):
        return None
    width, height = size.get("w"), size.get("h")
    image = getattr(source, "image", None)
    if image is None or image.isNull() or (image.width(), image.height()) != (width, height):
        return None
    metadata = getattr(context, "metadata", {})
    if not isinstance(metadata, dict):
        return None
    live = metadata.get("live_source")
    if isinstance(live, dict) and "calibration_source" in live:
        if metadata.get("processing_chain") or metadata.get("camera_correction") or metadata.get("calibration_recipe"):
            return None
        projected = _project_source_descriptor(canvas, live["calibration_source"])
        if projected is not None and projected["geometry"].image_size == (width, height):
            return projected
        return None
    processing = metadata.get("processing_chain", ())
    if not isinstance(processing, (tuple, list)):
        return None
    if metadata.get("camera_correction") or metadata.get("calibration_recipe"):
        processing = tuple(processing) + ("optical-correction",)
    try:
        geometry = AcquisitionGeometry((width, height), f"material-raw:{width}x{height}", processing_chain=processing)
    except CalibrationError:
        return None
    source_id = f"canvas-image:{digest}"
    service = getattr(canvas, "camera_calibration_project_service", None)
    binding = service.binding_for_source(source_id) if service is not None else None
    return {"source_id": source_id, "source_revision": digest,
            "camera_identity": binding.camera_identity if binding else "",
            "lens_state": binding.lens_state if binding else "",
            "sensor_mode": geometry.sensor_mode, "geometry": geometry}


def current_canvas_source_binding(canvas):
    """Only emit admitted exact bindings whose current material still matches."""
    service = getattr(canvas, "camera_calibration_project_service", None)
    source = current_canvas_calibration_source(canvas)
    if service is None or source is None or not service.admission():
        return None
    binding = service.binding_for_source(source["source_id"])
    if binding is None:
        return None
    try:
        service.resolve_for_source(binding.profile_ref, **{key: value for key, value in source.items() if key != "sensor_mode"})
    except CalibrationError:
        return None
    return binding


def calibration_binding_for_panel(panel, *, input_snapshot=None):
    """Freeze the bound identity on the GUI thread before worker dispatch."""
    window = getattr(panel, "mw", None)
    canvas = getattr(window, "canvas_controller", None)
    if canvas is None:
        return None
    if input_snapshot is not None:
        expected_hash = getattr(input_snapshot, "canonical_source_sha256", "")
        context = getattr(getattr(canvas, "image_source", None), "context", None)
        if expected_hash and expected_hash != getattr(context, "source_image_sha256", ""):
            return None
    binding = current_canvas_source_binding(canvas)
    return binding.to_dict() if binding is not None else None
