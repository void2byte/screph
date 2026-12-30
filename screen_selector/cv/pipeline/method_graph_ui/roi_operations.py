"""Join detections and place named outputs of the per-object graph."""
import json
from collections.abc import Mapping

import numpy as np

from vision.calibration.mapping import PixelMapping
from vision.cv_algorithms.detection_records import copy_detection_records
from ...methods.core.spatial import CVSpatialState, ensure_spatial_state, normalize_source_identity, remap_mask
from ...programmable.values import CVValuePayload


def _space(frame):
    return ensure_spatial_state(frame.data, base_image=frame.base_image, current_image=frame.image)


def check_detection_space(record, identity, state):
    if record.get("coordinate_space", "input_image_px") != "input_image_px":
        raise ValueError("Detections must use the connected image's input_image_px coordinate space.")
    if "source_identity" in record and dict(normalize_source_identity(record)) != identity:
        raise ValueError("Detection and connected image have incompatible source identity.")
    if "spatial" in record and record["spatial"] != state.to_data():
        raise ValueError("Detection and connected image have incompatible spatial coordinates.")


def collect_detections(groups, source_ports, input_frames):
    if not groups or len(groups) != len(source_ports) or len(groups) != len(input_frames):
        raise ValueError("Each detections input needs a connected source and an object list.")
    result = []
    for group, (node, port), frame in zip(groups, source_ports, input_frames.values(), strict=True):
        identity = dict(normalize_source_identity(frame.data))
        state = _space(frame)
        seen = {}
        for index, record in enumerate(copy_detection_records(group)):
            check_detection_space(record, identity, state)
            local = record.get("id", index)
            occurrence = seen.get(local, 0)
            seen[local] = occurrence + 1
            origin = {"node_id": node, "port": port, "index": index, "local_id": record.get("id")}
            if "origin" in record:
                origin["upstream"] = record["origin"]
            record["origin"] = origin
            # A JSON tuple separates numeric indices from text IDs, even with arbitrary delimiters.
            record["id"] = json.dumps([node, port, local, occurrence], ensure_ascii=False, separators=(",", ":"))
            result.append(record)
    return result


def _output_mapping(spatial, parent, shape):
    if not isinstance(spatial, dict) or not {"base_to_current", "current_to_base"} <= spatial.keys():
        raise ValueError("The mask output has no spatial mapping.")
    child = CVSpatialState.from_data(spatial)
    if child.base_shape[:2] != parent.base_shape[:2] or child.current_shape[:2] != shape:
        raise ValueError("ROI mask dimensions do not match its output mapping or base image.")
    if child.pixel_mapping is not None or parent.pixel_mapping is not None:
        mapping = child.current_to_base_transform()
        if not isinstance(mapping, PixelMapping):
            mapping = PixelMapping.from_matrix(mapping)
        return mapping.then(parent.base_to_current_transform())
    matrix = parent.base_to_current_matrix() @ child.current_to_base_matrix()
    inverse = child.base_to_current_matrix() @ parent.current_to_base_matrix()
    if not np.isfinite(matrix).all() or not np.allclose(matrix @ inverse, np.eye(3)):
        raise ValueError("ROI mask mapping is not invertible.")
    return matrix


def _place(canvas, mask, mapping):
    # Most ROI bodies retain the crop grid. Avoid a full-image warp per object.
    if isinstance(mapping, np.ndarray):
        x, y = np.rint(mapping[:2, 2]).astype(int)
        if np.array_equal(mapping, [[1, 0, x], [0, 1, y], [0, 0, 1]]):
            left, top = max(x, 0), max(y, 0)
            right, bottom = min(x + mask.shape[1], canvas.shape[1]), min(y + mask.shape[0], canvas.shape[0])
            if right > left and bottom > top:
                region = canvas[top:bottom, left:right]
                np.maximum(region, mask[top-y:bottom-y, left-x:right-x], out=region)
            return
    # OpenCV does not warp boolean or 32-bit integer arrays directly.
    raster = mask if mask.dtype in (np.uint8, np.uint16, np.int16, np.float32, np.float64) else mask.astype(np.float64)
    placed = remap_mask(raster, mapping, canvas.shape)
    np.maximum(canvas, placed.astype(canvas.dtype, copy=False), out=canvas)


def place_roi_masks(payload, key, frame):
    from .composition_runtime import ROI_BATCH_SCHEMA

    batch = payload.value if isinstance(payload, CVValuePayload) else None
    if not isinstance(batch, Mapping) or batch.get("schema") != ROI_BATCH_SCHEMA or not isinstance(batch.get("items"), list):
        raise ValueError("Connect the results of a per-object graph.")
    identity = normalize_source_identity(frame.data)
    if not identity or normalize_source_identity(batch) != identity:
        raise ValueError("ROI results and parent image must refer to the same source revision.")
    parent = _space(frame)
    stats = dict(processed=0, skipped=0, errors=0)
    canvas = None
    for item in batch["items"]:
        if not isinstance(item, Mapping):
            raise ValueError("Invalid ROI result record.")
        if item.get("status") in ("error", "skipped"):
            stats["errors" if item["status"] == "error" else "skipped"] += 1
            continue
        if item.get("status") != "ok" or not isinstance(item.get("outputs"), Mapping):
            raise ValueError("Invalid ROI result status or outputs.")
        roi = item.get("roi")
        if not isinstance(roi, Mapping) or roi.get("spatial") != parent.to_data():
            raise ValueError("ROI results do not match the connected parent coordinates.")
        mask = item["outputs"].get(key)
        if (not isinstance(mask, np.ndarray) or mask.ndim != 2 or not mask.size
                or mask.dtype.kind not in "buif" or not np.isfinite(mask).all()):
            raise ValueError(f"Expected a mask at ROI output '{key}'.")
        spaces = item.get("output_spatial")
        mapping = _output_mapping(spaces.get(key) if isinstance(spaces, Mapping) else None, parent, mask.shape)
        if canvas is None:
            canvas = np.zeros(frame.image.shape[:2], dtype=mask.dtype)
        elif not np.can_cast(mask.dtype, canvas.dtype):
            canvas = canvas.astype(np.result_type(canvas.dtype, mask.dtype))
        _place(canvas, mask, mapping)
        stats["processed"] += 1
    if canvas is None:
        if stats["errors"]:
            raise ValueError("No ROI masks were produced because processing failed.")
        canvas = np.zeros(frame.image.shape[:2], dtype=np.uint8)
    return {"mask": canvas, "values": CVValuePayload(stats)}
