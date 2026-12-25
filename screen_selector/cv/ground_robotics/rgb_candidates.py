"""GR-RGB-1: read-only projection of one published common CV completion.

This seam neither executes CV nor publishes artifacts/review/canonical markup.
The caller supplies the completion and its publication receipt from the same
owner callback, plus a fresh input/parameter snapshot. It is not a validator
for arbitrary, independently supplied frames or a substitute for job ownership.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import TYPE_CHECKING, Any, Mapping

import cv2
import numpy as np

from .domain.markup import (
    GroundRoboticsMarkupRefPackage,
    map_ground_robotics_evidence_to_markup_refs,
)

if TYPE_CHECKING:
    from screen_selector.cv.async_ops.processing import (
        CVApplyPublication,
        CVApplyWorkerResult,
    )
    from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot


@dataclass(frozen=True, slots=True)
class GroundRgbCandidates:
    """Transient candidate package and detached JSON evidence, not a saved run."""

    markup_refs: GroundRoboticsMarkupRefPackage
    evidence_json: str

    def evidence(self) -> dict[str, Any]:
        return json.loads(self.evidence_json)


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def _digest(value: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()


def build_ground_rgb_candidates(
    completed: CVApplyWorkerResult,
    *,
    publication: CVApplyPublication,
    current_input: CVPanelInputSnapshot,
    current_recipe_hash: str,
    current_context_key: str,
    current_params: Mapping[str, Any],
    run_id: str,
) -> GroundRgbCandidates:
    """Project actual ROI contours, never a fixture's expected bounding box.

    Only canonical-source, BGR uint8, scale=1, rectangular, single-method
    Connected Components is admitted. ``run_id`` is the caller's existing job/
    execution identity, not a new source ID. A new run gets new candidate IDs;
    retrying the identical completion is deterministic. No source-keyed store
    is written and no fictitious durable artifact reference is manufactured.
    """
    request, frame = completed.request, completed.frame
    recipe = request.execution_recipe()  # Existing owner validates its hash.
    if (publication.accepted is not True or publication.reason != "published"
            or publication.execution_recipe_hash != request.execution_recipe_hash
            or current_recipe_hash != request.execution_recipe_hash):
        raise ValueError("Ground RGB result is unpublished or its recipe is stale.")
    if not current_context_key or request.context_revision != current_context_key:
        raise ValueError("Ground RGB selection/project context is stale.")
    if (request.mode != "Connected-Components" or request.ui_mode != "single_method"
            or request.execution_mode != "ui" or request.pipeline_json
            or request.method_flow_json or request.roi_shape_mask is not None
            or current_input.roi_shape_mask is not None or recipe.lineage.derived
            or current_input.presentation_id or current_input.data_kind != "image"):
        raise ValueError("Ground RGB requires the canonical single-method rectangle path.")
    if (recipe.cv_mode not in {"general", "ground_robotics"}
            or request.cv_app_mode != recipe.cv_mode):
        raise ValueError("Ground RGB does not consume another domain profile.")
    steps = [step for node in recipe.nodes for step in node.steps]
    params = json.loads(request.params_json)
    if (len(steps) != 1 or steps[0].method_key not in {
            "Connected-Components", "connected_components"}
            or dict(steps[0].params) != params or dict(current_params) != params
            or params.get("thresh_method") != "otsu"
            or float(params.get("_processing_scale", 1)) != 1):
        raise ValueError("Ground RGB method parameters do not match the current recipe.")
    if (len(recipe.inputs) != 1
            or recipe.inputs[0].to_dict() != current_input.recipe_input().to_dict()
            or recipe.lineage.to_dict() != current_input.lineage.to_dict()
            or request.roi_input_token() != current_input.roi_input_token_payload()):
        raise ValueError("Ground RGB source/input context is stale.")
    if (str(recipe.inputs[0].color_space).upper() != "BGR"
            or recipe.inputs[0].mapping_ref != "identity"):
        raise ValueError("Ground RGB expects BGR with identity source mapping.")
    rect = tuple(request.roi_rect)
    if (len(rect) != 4 or not all(np.isfinite(v) and float(v).is_integer() for v in rect)
            or min(rect[:2]) < 0 or min(rect[2:]) <= 0
            or tuple(current_input.rect) != rect):
        raise ValueError("Ground RGB ROI is invalid or stale.")
    ox, oy, width, height = (int(v) for v in rect)
    image = request.image
    current_image = current_input.image
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
            or image.shape != (height, width, 3) or image.flags.writeable
            or not isinstance(current_image, np.ndarray)
            or current_image.dtype != image.dtype or current_image.shape != image.shape
            or _digest(image) != _digest(current_image)):
        raise ValueError("Ground RGB ROI pixels changed or are not a frozen BGR image.")
    if (not isinstance(frame.base_image, np.ndarray)
            or frame.base_image.dtype != image.dtype or frame.base_image.shape != image.shape
            or _digest(frame.base_image) != _digest(image)):
        raise ValueError("Ground RGB completion does not match its input pixels.")
    normalized_status = frame.normalized_status()
    status = str(getattr(normalized_status, "value", normalized_status))
    if status not in {"ok", "ok_empty"} or frame.normalized_issues():
        raise ValueError("Ground RGB requires a successful, issue-free CV result.")
    mask = frame.mask
    if (not isinstance(mask, np.ndarray) or mask.dtype != np.uint8
            or mask.shape != (height, width)
            or not np.all((mask == 0) | (mask == 255))):
        raise ValueError("Ground RGB requires an unscaled binary ROI mask.")
    contours = list(frame.contours) if frame.contours is not None else []
    if len(contours) > 1:
        raise ValueError("Ground RGB first slice supports at most one candidate.")
    if bool(contours) != bool(np.count_nonzero(mask)) or (status == "ok_empty" and contours):
        raise ValueError("Ground RGB empty result and geometry disagree.")
    run_id = str(run_id or "").strip()
    if not run_id:
        raise ValueError("Ground RGB requires the existing execution run_id.")
    provenance = {
        "run_id": run_id,
        "owner_id": request.owner_id,
        "selection_context": request.context_revision,
        "source": recipe.lineage.to_dict(),
        "roi_xywh": [ox, oy, width, height],
        "roi_bgr_sha256": _digest(image),
        "mask_sha256": _digest(mask),
        "execution_recipe_hash": recipe.recipe_hash,
        "method": request.mode,
        "params": params,
        "coordinate_space": "image_px",
    }
    rows = []
    for contour in contours:
        points = np.asarray(contour)
        if (points.dtype != np.int32 or points.ndim != 3 or points.shape[1:] != (1, 2)
                or len(points) < 3 or np.any(points[:, 0, 0] < 0)
                or np.any(points[:, 0, 1] < 0) or np.any(points[:, 0, 0] >= width)
                or np.any(points[:, 0, 1] >= height)):
            raise ValueError("Ground RGB contour is outside the declared ROI.")
        x, y, w, h = cv2.boundingRect(points)
        contour_digest = _digest(points)
        scope = hashlib.sha256(
            (_json(provenance) + ":" + contour_digest).encode("utf-8")
        ).hexdigest()
        rows.append({
            "obstacle_id": f"rgb_{scope}",
            "geometry": {"type": "bbox", "space": "image_px", "bbox": {
                "x": ox + x, "y": oy + y, "width": w, "height": h}},
            "roi_bbox_xywh": [x, y, w, h],
            "contour_sha256": contour_digest,
            "mask_pixels": int(np.count_nonzero(mask)),
            "contour_area_px2": float(cv2.contourArea(points)),
            "provenance": provenance,
            "semantic_state": "unreviewed_geometric_candidate",
        })
    source_id = recipe.lineage.canonical_source_ref
    evidence = {"status": "ok" if rows else "ok_empty", "provenance": provenance,
                "obstacles": rows}
    package = map_ground_robotics_evidence_to_markup_refs(evidence, source_id=source_id)
    return GroundRgbCandidates(package, _json(evidence))
