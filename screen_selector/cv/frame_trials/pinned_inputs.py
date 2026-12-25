"""Run a shared pinned draft against the actual Canvas source, in isolation."""
from dataclasses import replace
from hashlib import sha256
import json
import math
import time

import numpy as np

from runtime.qt_jobs import JobCancelled, JobDeadlineExceeded, JobRequest
from screen_selector.cv.async_ops.processing import execute_cv_apply_request, readonly_image_snapshot
from screen_selector.cv.methods.core.types import is_problem_status
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot

MAX_INPUT_BYTES = 128 * 1024 * 1024


def _image(snapshot):
    image = snapshot.image
    if not isinstance(image, np.ndarray) or image.ndim not in (2, 3) or image.size == 0 or image.dtype.hasobject:
        raise ValueError("Pinned processing requires a non-empty raster source")
    if image.nbytes > MAX_INPUT_BYTES:
        raise ValueError("Pinned input exceeds the 128 MiB budget")
    if snapshot.data_kind != "image" or snapshot.presentation_id or snapshot.ancestor_execution_recipe:
        raise ValueError("Pinned processing requires the actual source image")
    if snapshot.roi_shape_mask is not None:
        raise ValueError("Pinned source must be a full rectangular image")
    return image


def _raw_digest(image):
    # Shape and dtype belong to the content identity; identical byte buffers
    # reshaped into different material must not share a cached result.
    digest = sha256()
    digest.update(json.dumps({"shape": list(image.shape), "dtype": image.dtype.str}, sort_keys=True).encode())
    digest.update(image.tobytes(order="C"))
    return digest.hexdigest()


def source_key(snapshot: CVPanelInputSnapshot) -> str:
    image = _image(snapshot)
    identity = {"canonical_source_ref": snapshot.canonical_source_ref,
                "content_sha256": _raw_digest(image)}
    return sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def bind_pinned_request(template, source: CVPanelInputSnapshot, run_id):
    """Keep the pinned rectangle/draft; replace only actual input authority."""
    image = _image(source)
    raw_digest = _raw_digest(image)
    source_shape = tuple(image.shape)
    if template.is_full_image:
        rect = (0., 0., float(image.shape[1]), float(image.shape[0]))
    else:
        values = tuple(template.roi_rect)
        if len(values) != 4 or any(not math.isfinite(value) or value != int(value) for value in values):
            raise ValueError("Pinned ROI requires integer source-pixel coordinates")
        x, y, width, height = map(int, values)
        if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.shape[1] or y + height > image.shape[0]:
            raise ValueError("Pinned ROI does not fit the current source")
        rect = tuple(float(value) for value in values)
        image = image[y:y + height, x:x + width]
    image = readonly_image_snapshot(image)
    recipe = template.execution_recipe()
    if len(recipe.inputs) != 1:
        raise ValueError("Pinned processing requires one actual source input")
    if template.roi_shape_mask is not None and not np.all(template.roi_shape_mask):
        raise ValueError("Pinned processing requires a rectangular ROI")
    if template.calibration_source_json or recipe.execution_settings.get("calibration_source"):
        raise ValueError("Pinned processing cannot transfer another source's calibration")
    binding = replace(source.recipe_input(input_id=recipe.inputs[0].input_id),
                      shape=tuple(image.shape), dtype=str(image.dtype))
    recipe = replace(recipe, recipe_id=f"pinned-input:{run_id}", lineage=source.lineage, inputs=(binding,),
                     execution_settings={**dict(recipe.execution_settings), "frame_trial": {
                         "kind": "pinned_canvas_input", "canonical_source_ref": source.canonical_source_ref,
                         "source_revision": source.source_revision, "context_revision": source.context_revision,
                         "source_content_sha256": raw_digest, "input_sha256": sha256(image.tobytes()).hexdigest(),
                         "roi_rect": list(rect), "source_shape": list(source_shape)}})
    return replace(template, image=image, roi_rect=rect, execution_recipe_json=json.dumps(recipe.to_dict()),
                   execution_recipe_hash=recipe.recipe_hash, context_revision=f"pinned:{run_id}:{raw_digest}",
                   input_token_json="", roi_shape_mask=None, force_save=False, auto_save_on_apply=False,
                   persistence_admission=None, series_target_element_id="", series_annotation="",
                   series_replace_image_path="", save_mask_as_new=False)


def execute_pinned(template, source: CVPanelInputSnapshot, store, run_id, token):
    """Persist one exact current-input result; never publishes ordinary ROI state."""
    state = "failed"
    provenance = {"canonical_source_ref": source.canonical_source_ref,
                  "source_revision": source.source_revision, "context_revision": source.context_revision}
    try:
        token.checkpoint()
        request = bind_pinned_request(template, source, run_id)
        token.checkpoint()
        job = JobRequest(run_id, "cv_pinned_input", 0, request.context_revision, time.monotonic(), None)
        result = execute_cv_apply_request(job, token, request)
        token.checkpoint()
        failed = is_problem_status(result.frame.normalized_status())
        error = "; ".join(issue.message for issue in result.frame.normalized_issues()) if failed else ""
        text = str(result.frame.text or "")
        if result.frame.values is not None:
            text += "\n" + str(result.frame.values)
        store.write_frame(run_id, 0, image=result.frame.preview_qimg, result=result,
                          text=text[:32000], status="failed" if failed else "completed", error=error,
                          elapsed_ms=result.duration_ms,
                          source={**provenance, "execution_recipe": request.execution_recipe().to_dict()})
        state = "failed" if failed else "completed"
    except (JobCancelled, JobDeadlineExceeded):
        state = "cancelled"
        raise
    except Exception as exc:
        store.write_frame(run_id, 0, image=None, status="failed", error=str(exc), source=provenance)
        raise
    finally:
        if token.is_cancelled:
            state = "cancelled"
        store.finish_run(run_id, state)
    return store.inspect_run(run_id)
