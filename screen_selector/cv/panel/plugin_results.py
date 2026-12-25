"""Detached read-only projection of the active CV owner's final publication."""
from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
import json
import uuid

import cv2
import numpy as np

from mode_plugins.authoring import AuthoringScope
from screen_selector.cv.methods.core.spatial import CVSpatialState


MAX_PIXELS = 24_000_000
MAX_CONTOURS = 4096
MAX_POINTS = 262_144
MAX_METADATA_BYTES = 512 * 1024


def _plain_copy(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if len(raw.encode("utf-8")) > MAX_METADATA_BYTES:
        raise ValueError("extension_cv_results_metadata_limit")
    return json.loads(raw)


class CVResultsService:
    """GUI-only read port; never computes, republishes, saves or edits results."""
    LIMIT = 8

    def __init__(self, panel, *, guard):
        self.scope = AuthoringScope(panel, guard)
        self._snapshots = OrderedDict()

    def _current(self):
        from .current_publication import validated_current_publication
        self.scope.admit()
        worker, publication, observation, identity = validated_current_publication(self.scope.panel)
        return worker, publication, observation, (self.scope.project_identity(), identity)

    def snapshot(self):
        worker, publication, observation, identity = self._current()
        request, frame = worker.request, worker.frame
        image = request.image
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                or image.ndim not in {2, 3} or (image.ndim == 3 and image.shape[2] not in {1, 3, 4})
                or image.shape[0] * image.shape[1] > MAX_PIXELS):
            raise ValueError("extension_cv_results_image_unavailable_or_limit")
        contours = frame.contours
        if contours is None:
            raise ValueError("extension_cv_results_contours_unavailable")
        if len(contours) > MAX_CONTOURS:
            raise ValueError("extension_cv_results_contour_limit")
        point_count = sum(np.asarray(contour).size // 2 for contour in contours)
        if point_count > MAX_POINTS:
            raise ValueError("extension_cv_results_point_limit")
        frame_data = dict(frame.data or {})
        spatial_data = frame_data.get("spatial")
        payload_space = dict(frame_data.get("payload_spaces") or {}).get(
            "contours", frame_data.get("payload_space", "current"),
        )
        if payload_space not in {"base_roi", "current"}:
            raise ValueError("extension_cv_results_mapping_unavailable")
        working = frame.working_image
        if (payload_space != "base_roi" and spatial_data is None
                and isinstance(working, np.ndarray) and working.shape[:2] != image.shape[:2]):
            raise ValueError("extension_cv_results_mapping_unavailable")
        spatial = CVSpatialState.from_data(spatial_data, default_shape=image.shape)
        if spatial.base_shape and spatial.base_shape[:2] != image.shape[:2]:
            raise ValueError("extension_cv_results_mapping_unavailable")
        copied = []
        mapped_count = 0
        for index, contour in enumerate(contours):
            points = np.asarray(contour)
            if (points.ndim not in {2, 3} or points.shape[-1] != 2
                    or (points.ndim == 3 and points.shape[1] != 1) or not points.size
                    or not np.issubdtype(points.dtype, np.number) or not np.isfinite(points).all()):
                raise ValueError("extension_cv_results_contour_invalid")
            # Outer pipeline publication already remaps its geometry while
            # retaining the working image's spatial state. Honor that declared
            # payload space instead of transforming the contour twice.
            mapped = (points.astype(np.float64, copy=True).reshape(-1, 2) if payload_space == "base_roi"
                      else spatial.remap_contours_current_to_base([points], round_values=False)[0].reshape(-1, 2))
            mapped_count += len(mapped)
            if mapped_count > MAX_POINTS or not np.isfinite(mapped).all():
                raise ValueError("extension_cv_results_point_limit_or_invalid")
            bbox = list(cv2.boundingRect(mapped.astype(np.float32)))
            copied.append({"index": index, "polygon": mapped.tolist(), "bbox": bbox,
                           "largest_dimension_px": max(bbox[2:])})
        recipe = request.execution_recipe()
        snapshot_id = "extension-cv-result-" + uuid.uuid4().hex
        metadata = _plain_copy({
            "snapshot_id": snapshot_id, "project_id": publication.project_id,
            "project_generation": publication.project_generation,
            "job_id": publication.run_id, "result_id": publication.run_id + ":result",
            "recipe_hash": publication.recipe_digest, "context_digest": publication.context_digest,
            "method_id": request.mode, "ui_mode": request.ui_mode,
            "parameter_revision": observation.parameter_revision,
            "source": recipe.lineage.to_dict(), "input": request.roi_input_token(),
            "roi_rect": list(request.roi_rect), "input_shape": list(image.shape),
            "coordinates": "base_roi_px", "status": frame.normalized_status().value,
            "image_sha256": sha256(np.ascontiguousarray(image).tobytes()).hexdigest(),
        })
        # The contour projection has its own point budget, independent of small
        # provenance metadata; large valid contours are never silently truncated.
        metadata["contours"] = copied
        result_image = np.array(image, copy=True)
        result_image.setflags(write=False)
        metadata["image"] = result_image
        if self._current()[3] != identity:
            raise RuntimeError("extension_cv_results_stale")
        self._snapshots[snapshot_id] = identity
        while len(self._snapshots) > self.LIMIT:
            self._snapshots.popitem(last=False)
        return metadata

    def is_current(self, snapshot_id):
        # Lifecycle errors remain explicit even for an unknown/expired token.
        current = self._current()[3]
        return self._snapshots.get(snapshot_id) == current
