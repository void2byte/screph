"""Bounded transient images from the current, accepted CV publication."""

from __future__ import annotations

from uuid import uuid4

import numpy as np
from PySide6.QtCore import QCoreApplication

from ..chat.transient_images import AgentTransientImage
from .cv_result_regions import _canvas_for_panel, _published_run


MAX_RUN_IMAGE_EDGE = 2048
MAX_RUN_IMAGES_PER_TURN = 6
MAX_RUN_IMAGE_PIXELS_PER_TURN = 16_000_000


def inspect_run_image(panel, runs, still_current, job_id, image_kind, parent):
    """The approved original authorizes derived pixels, never the converse."""
    run, frame = _published_run(panel, runs, still_current, job_id)
    canvas = _canvas_for_panel(panel)
    source = canvas.image_source
    lineage = run.request.execution_recipe().lineage
    pixel_input = parent.source.get("pixel_input", {})
    digest = str(run.input_token.get("canonical_source_sha256") or "").removeprefix("sha256:")
    current_digest = str(source.context.source_image_sha256 or "").removeprefix("sha256:")
    if (parent.source.get("kind") != "canvas" or not digest or digest != current_digest
            or str(pixel_input.get("source_ref") or "") != str(lineage.canonical_source_ref)
            or pixel_input.get("source_revision") != lineage.source_revision
            or str(source.source_ref or "") != str(lineage.canonical_source_ref)
            or int(canvas.source_revision) != lineage.source_revision
            or str(pixel_input.get("frame_ref") or "") != str(source.frame_ref or "")):
        raise ValueError("CV result does not belong to the approved source frame")
    if image_kind not in {"result", "mask"}:
        raise ValueError("Unknown CV result image kind")
    declared = dict(getattr(frame, "data", {}) or {}).get("declared_result_kinds")
    if declared is not None:
        if (not isinstance(declared, (list, tuple, set, frozenset))
                or ("image" if image_kind == "result" else "mask") not in declared):
            raise ValueError("CV publication did not declare this raster output")
    # working_image is an execution convenience that can fall back to the
    # source/base image. Source pixels are not evidence of a raster result.
    material = frame.image if image_kind == "result" else frame.mask
    if not isinstance(material, np.ndarray) or material.dtype != np.uint8:
        raise ValueError("CV result has no uint8 image for this output")
    if material.ndim not in {2, 3} or (material.ndim == 3 and material.shape[2] not in {1, 3, 4}):
        raise ValueError("CV output is not a supported grayscale, BGR or BGRA image")
    height, width = material.shape[:2]
    if min(width, height) <= 0 or width * height > 24_000_000:
        raise ValueError("CV result image exceeds the material pixel limit")
    # Select one bounded raster before allocating RGBA. Keep original result
    # dimensions explicit; preview coordinates never authorize Canvas markup.
    scale = min(1.0, MAX_RUN_IMAGE_EDGE / max(width, height))
    out_width, out_height = max(1, int(width * scale)), max(1, int(height * scale))
    if (out_width, out_height) != (width, height):
        import cv2
        material = cv2.resize(material, (out_width, out_height), interpolation=cv2.INTER_NEAREST)
    rgba = np.empty((out_height, out_width, 4), dtype=np.uint8)
    if material.ndim == 2 or material.shape[2] == 1:
        rgba[:, :, :3] = material.reshape(out_height, out_width, 1)
        rgba[:, :, 3] = 255
    else:
        rgba[:, :, :3] = material[:, :, :3][:, :, ::-1]
        rgba[:, :, 3] = material[:, :, 3] if material.shape[2] == 4 else 255
    image = AgentTransientImage(
        image_id="cv-run-image-" + uuid4().hex, width=out_width, height=out_height,
        rgba=rgba.tobytes(), label=QCoreApplication.translate("AgentCVRunImages", "CV result image")
            if image_kind == "result" else QCoreApplication.translate("AgentCVRunImages", "CV result mask"),
        source={"kind": "cv_run_preview", "parent_image_id": parent.image_id,
                "parent_sha256": parent.reference()["sha256"], "job_id": job_id,
                "runtime_job_id": run.runtime_job_id, "recipe_hash": run.request.execution_recipe_hash,
                "image_kind": image_kind, "source_revision": lineage.source_revision,
                "result_size": [width, height], "preview_size": [out_width, out_height],
                "roi_rect_source": list(run.request.roi_rect)},
    )
    return image


def run_image_manifest(image):
    return {"format": "cv_run_preview", "size": [image.width, image.height],
            "coordinate_rule": "Preview of the named CV output; resizing and CV spatial transforms may apply. "
                               "Use published detection/element candidates for Canvas geometry; this image ID cannot authorize markup.",
            "items": [image.reference()]}
