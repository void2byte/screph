"""Bounded, pixel-free completed request references and saved-result hydration."""

from dataclasses import dataclass, fields, replace
import hashlib
import json

import cv2
import numpy as np
from PySide6.QtGui import QImage

from screen_selector.cv.async_ops.processing import CVApplyRequest, readonly_image_snapshot
from screen_selector.cv.methods.core.types import CVFrame
from .background_contracts import canonical_json


def image_digest(image):
    array = np.asarray(image)
    return hashlib.sha256(str((array.shape, array.dtype.str)).encode() + array.tobytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class SavedBackgroundResult:
    target: object
    request_json: str
    image_sha256: str
    run_id: str

    @classmethod
    def capture(cls, target, request, receipt):
        payload = {field.name: getattr(request, field.name) for field in fields(request)
                   if field.name not in {"image", "roi_shape_mask"}}
        return cls(target, canonical_json(payload), image_digest(request.image), receipt.run_id)


def _output_to_roi(contract, request):
    from screen_selector.cv.artifacts_2d import FrameTransform2D
    from vision.calibration.mapping import PixelMapping
    transform = FrameTransform2D.from_data(contract["output_to_source_transform"])
    if not transform.valid or transform.direction != "source_to_target":
        raise ValueError("Saved CV output mapping is invalid")
    window = request.roi_input_token()["roi_window_px"]
    offset = np.array([[1, 0, -window["x"]], [0, 1, -window["y"]], [0, 0, 1]], dtype=float)
    if transform.pixel_mapping is not None:
        return transform.pixel_mapping.then(PixelMapping.from_matrix(offset))
    return offset @ np.asarray(transform.matrix)


def frame_from_saved_metadata(metadata, request):
    """Read saved outputs, mapping cropped artifacts back into the original ROI."""
    from screen_selector.cv.image_artifacts.reader import read_cv_image
    from screen_selector.cv.methods.core.spatial import remap_mask, remap_contours, remap_detection_items
    from screen_selector.cv.programmable.values import CVValuePayload
    from screen_selector.cv.utils.contour_preview import build_contours_preview_qimage
    from screen_selector.cv.utils.roi import numpy_mask_to_qimage
    frame = CVFrame.from_roi_image(np.array(request.image, copy=True))
    frame.metrics = dict(metadata.get("metrics") or {})
    payloads = dict(metadata.get("result_payloads") or {})
    spatial = dict(payloads.get("spatial_mapping") or {})
    if payloads.get("contours") is not None:
        mapping = _output_to_roi(payloads.get("contours_coordinate_contract") or spatial, request)
        frame.contours = remap_contours(payloads["contours"], mapping)
    for key in ("detections", "elements"):
        value = payloads.get(key)
        if value is not None:
            setattr(frame, key, remap_detection_items(value, _output_to_roi(spatial, request)))
    frame.text = payloads.get("text")
    if payloads.get("values") is not None:
        frame.values = CVValuePayload.from_data(payloads["values"])
    assets = list(metadata.get("assets") or [])
    for asset in assets:
        if asset.get("kind") != "mask" or not asset.get("path"):
            continue
        mask = read_cv_image(asset["path"], cv2.IMREAD_GRAYSCALE)
        frame.mask = remap_mask(mask, _output_to_roi(asset["coordinate_contract"], request), request.image.shape)
        break
    if frame.contours:
        frame.preview_qimg = build_contours_preview_qimage(frame.contours, reference_image=frame.image)
    elif frame.mask is not None:
        frame.preview_qimg = numpy_mask_to_qimage(frame.mask)
    else:
        primary = str(metadata.get("primary_output_artifact_ref") or "")
        asset = next((item for item in assets if item.get("artifact_ref") == primary and item.get("path")), None)
        if asset is not None and asset.get("kind") in {"cutout", "grayscale", "image", "preview"}:
            image = read_cv_image(asset["path"], cv2.IMREAD_UNCHANGED)
            image = remap_mask(image, _output_to_roi(asset["coordinate_contract"], request), request.image.shape)
            if image.ndim == 2:
                frame.preview_qimg = numpy_mask_to_qimage(image)
            else:
                rgba = cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA if image.shape[2] == 4 else cv2.COLOR_BGR2RGBA)
                frame.preview_qimg = QImage(rgba.data, rgba.shape[1], rgba.shape[0], rgba.strides[0], QImage.Format.Format_RGBA8888).copy()
    return frame


def restore_saved_background_result(panel, saved):
    from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope
    from screen_selector.selector.application.background_cv_target import element_processing_identity, validate_background_target
    from .background_projection import restore_background_result
    if active_authoring_scope(panel) is not None:
        return False
    target = saved.target
    current = panel.current_selection_context_token()
    if replace(current, source_revision=target.context.source_revision) != target.context:
        return False
    element = panel.mw.selection_manager.get_element_by_id(target.element_id)
    if element is None:
        return False
    validate_background_target(panel.mw, replace(target, binding_before_json=element_processing_identity(element)))
    entry = next((entry for entry in element.image_series if entry.cv_run_id == saved.run_id), None)
    if entry is None:
        return False
    metadata = dict(entry.cv_metadata or {})
    payload = json.loads(saved.request_json)
    if metadata.get("execution_recipe_hash") != payload["execution_recipe_hash"] or metadata.get("run_id") != saved.run_id:
        raise ValueError("Saved CV result identity differs from the accepted receipt")
    snapshot = panel.context_ports.input.capture_selected_roi(panel)
    if snapshot is None or image_digest(snapshot.image) != saved.image_sha256:
        return False
    request = CVApplyRequest(**payload, image=readonly_image_snapshot(snapshot.image), roi_shape_mask=snapshot.roi_shape_mask)
    frame = frame_from_saved_metadata(metadata, request)
    return restore_background_result(panel, target, request, frame)


def _drawn_shape(token: dict) -> dict:
    return {key: value for key, value in dict(token.get("selection_geometry") or {}).items() if key != "source"}


def restore_element_saved_result(panel):
    """Hydrate the authoritative saved single-operation run, even after reopen."""
    from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope
    from screen_selector.cv.deferred_binding import element_binding, binding_matches_request
    from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph
    from screen_selector.selector.application.authoring.availability import source_affinity
    from screen_selector.selector.application.authoring.cv_state import saved_state, CanvasCVLifecycle
    from screen_selector.shared.selection_context import SelectionContextToken
    from screen_selector.selector.application.background_cv_target import (
        element_processing_identity, element_source_identity, project_identity,
    )
    from .background_contracts import BackgroundCVTarget
    from .background_capture import editor_identity
    from .background_projection import restore_background_result
    if active_authoring_scope(panel) is not None or getattr(panel, "_params_dirty", False):
        return False
    current = panel.current_selection_context_token()
    element = panel.mw.selection_manager.get_element_by_id(current.element_id)
    if element is None:
        return False
    state = saved_state(element)
    if state is None or state.state is not CanvasCVLifecycle.READY:
        return False
    run_id = state.result["run_id"]
    entry = next((item for item in element.image_series if item.cv_run_id == run_id), None)
    binding = element_binding(element)
    if entry is None or binding["ui_mode"] != "single_method":
        return False
    metadata = dict(entry.cv_metadata or {})
    config = dict(metadata.get("config_snapshot") or {})
    saved_info = dict(config.get("metadata") or {})
    context = SelectionContextToken.from_value(saved_info.get("selection_context"))
    # A durable run belongs to this loaded element. Project paths, ephemeral source
    # revisions and the name of the saved image can change; frame and geometry cannot.
    context = replace(context, project_ref=current.project_ref, source_revision=current.source_revision)
    moved = context.source_ref != current.source_ref
    if replace(context, source_ref=current.source_ref) != current:
        return False
    recipe = CVExecutionRecipeGraph.from_dict(config.get("execution_recipe_graph") or metadata.get("execution_recipe"))
    if recipe.recipe_hash != metadata.get("execution_recipe_hash"):
        raise ValueError("Saved CV recipe identity changed")
    snapshot = panel.context_ports.input.capture_selected_roi(panel)
    if snapshot is None or snapshot.presentation_id:
        return False
    original_token = dict(saved_info.get("roi_input_provenance") or {})
    token = snapshot.roi_input_token_payload()
    shown, computed = (str(value.get("canonical_source_sha256") or "") for value in (token, original_token))
    # The receipt is current, so the run describes the object's own image under whatever
    # digest it had then (Save writes the same pixels as another file). Without that
    # identity only an equal digest proves the image which is shown.
    if source_affinity(element, shown, current.frame_ref) != "current" and (
            shown != computed or moved and not computed):
        return False
    for key in ("roi_window_px", "roi_shape_mask_sha256"):
        if token.get(key) != original_token.get(key):
            return False
    if _drawn_shape(token) != _drawn_shape(original_token):
        return False
    source_path = str(dict(metadata.get("roi_source_asset") or {}).get("path")
                      or metadata.get("source_image_path") or "")
    if not source_path:
        return False
    from screen_selector.cv.image_artifacts.reader import read_cv_image
    saved_pixels = read_cv_image(source_path, cv2.IMREAD_COLOR)
    if not np.array_equal(saved_pixels, snapshot.image):
        return False
    request = CVApplyRequest(
        image=readonly_image_snapshot(snapshot.image), mode=binding["mode"], ui_mode="single_method",
        pipeline_runtime="", params_json=canonical_json(config.get("single_method_params") or config.get("canonical_params") or {}),
        settings_json="{}", owner_id="saved-run:" + str(run_id),
        execution_recipe_json=canonical_json(recipe.to_dict()), execution_recipe_hash=recipe.recipe_hash,
        roi_rect=snapshot.rect, force_save=False, context_revision=current.stable_key,
        input_token_json=canonical_json(token), roi_shape_mask=snapshot.roi_shape_mask,
        cv_app_mode=binding["cv_mode"],
        calibration_source_json=canonical_json(recipe.execution_settings["calibration_source"]) if recipe.execution_settings.get("calibration_source") else "",
    )
    if not binding_matches_request(binding, request):
        return False
    generation, project_ref, session = project_identity(panel.mw)
    target = BackgroundCVTarget("saved-run:" + str(run_id), element.id, element.uuid_val,
        generation, project_ref, session, canonical_json(current.to_dict()),
        canonical_json(element.geometry_v1.to_payload()), element_source_identity(element),
        element_processing_identity(element), editor_identity(panel))
    return restore_background_result(panel, target, request, frame_from_saved_metadata(metadata, request))
