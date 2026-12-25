"""Read-only evidence of an accepted ROI calculation; no second result store."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json

import numpy as np

from screen_selector.cv.methods.core.types import CVResultStatus
from .constants import get_current_algo_mode_key, get_current_algo_ui_mode


@dataclass(frozen=True, slots=True)
class CVResultReceipt:
    job_id: str
    owner_id: str
    context_key: str
    input_json: str
    method_id: str
    ui_mode: str
    params_json: str
    parameter_revision: int
    recipe_hash: str
    mask_digest: str
    edge_pixels: int
    pixels: int


@dataclass(frozen=True, slots=True)
class CVPublishedResultObservation:
    """Identity of final owner publication, without retaining a second frame."""
    job_id: str
    worker_identity: int
    parameter_revision: int


def input_matches_current(panel, input_payload: dict) -> bool:
    """Compare applied material revisions, including any upstream processing."""
    if not input_payload:
        return True
    from .execution_context import CVPanelRole
    if getattr(getattr(panel, "execution_context", None), "role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE:
        # Personal panels have an owner-scoped input port, not the main ROI router.
        # The publication owner separately validates the recipe/source lineage.
        port = getattr(getattr(panel, "context_ports", None), "input", None)
        if port is None:
            return False
        try:
            snapshot = port.capture_full_image(panel)
        except (KeyError, RuntimeError, TypeError, ValueError):
            return False
        return bool(snapshot is not None and snapshot.roi_input_token_payload() == input_payload)
    descriptor = getattr(getattr(panel, "roi_source_router", None), "descriptor", None)
    token = getattr(descriptor, "token", None)
    if token is None or not descriptor.available:
        return False
    return all(input_payload.get(key) == value for key, value in token.to_dict().items())


def remember_accepted_result(panel, request, result) -> None:
    """Called by the CV publication owner only after successful finalization."""
    frame = result.value.frame
    mask = frame.mask
    panel._accepted_apply_receipt = None
    panel._published_result_observation = None
    published_worker = getattr(getattr(getattr(panel, "context_ports", None), "result", None), "last_result", None)
    if (frame.normalized_status() in {CVResultStatus.OK, CVResultStatus.OK_EMPTY}
            and published_worker is not None and published_worker.frame is frame):
        policy = getattr(panel, "automatic_compute", None)
        revision = request.automatic_revision
        # Saved manual projections use -1 for scheduling admission only. The
        # original request is restored here by the publication owner afterward.
        if revision < 0 and policy is not None:
            revision = policy.revision
        panel._published_result_observation = CVPublishedResultObservation(
            result.request.job_id, id(published_worker), revision,
        )
    if request.mode not in {"Edges", "Color", "AdaptiveThreshold", "Hough-Circles", "Seg-GrabCut"} or request.ui_mode != "single_method":
        return  # Bounded mask projection for teaching consumers; never certify a pipeline.
    if frame.normalized_status() not in {CVResultStatus.OK, CVResultStatus.OK_EMPTY}:
        return
    if not isinstance(mask, np.ndarray) or mask.size == 0:
        return
    panel._accepted_apply_receipt = CVResultReceipt(
        job_id=result.request.job_id, owner_id=request.owner_id,
        context_key=request.context_revision, input_json=request.input_token_json,
        method_id=request.mode, ui_mode=request.ui_mode, params_json=request.params_json,
        parameter_revision=request.automatic_revision,
        recipe_hash=request.execution_recipe_hash,
        mask_digest=hashlib.sha256(np.ascontiguousarray(mask).tobytes()).hexdigest(),
        edge_pixels=int(np.count_nonzero(mask)), pixels=int(mask.size),
    )


def current_result_receipt(panel) -> CVResultReceipt | None:
    """A previous preview is not evidence for newly edited parameters or pixels."""
    receipt = getattr(panel, "_accepted_apply_receipt", None)
    if receipt is None or getattr(panel, "_cv_shutdown", False):
        return None
    if receipt.owner_id != panel.execution_context.owner_id:
        return None
    if getattr(panel, "_selection_context_status", "") == "editing":
        return None
    if receipt.context_key != panel.current_selection_context_token().stable_key:
        return None
    if receipt.recipe_hash != getattr(panel, "_last_execution_recipe_hash", ""):
        return None
    if not input_matches_current(panel, json.loads(receipt.input_json or "{}")):
        return None
    policy = getattr(panel, "automatic_compute", None)
    if policy is not None and receipt.parameter_revision != policy.revision:
        return None
    if (receipt.method_id != get_current_algo_mode_key(panel)
            or receipt.ui_mode != get_current_algo_ui_mode(panel)):
        return None
    if receipt.ui_mode != "single_method":
        return None  # This narrow projection does not certify pipeline drafts.
    if json.loads(receipt.params_json) != panel.method_params_editor.get_params():
        return None
    return receipt
