"""A single-image manual task; no execution, persistence or Canvas access."""

from collections.abc import Mapping

import numpy as np

from .domain.sources import UavFrameInput, UavSourceBundle
from .domain.task_card import UavTaskCard


def make_manual_object_task(
    frame: UavFrameInput,
    source: UavSourceBundle,
    roi: Mapping[str, int],
    *,
    task_id: str,
    goal: str,
) -> UavTaskCard:
    # These are internal validation codes; the dialog renders translated text.
    if (
        source.source_kind != "image_file"
        or tuple(source.media_refs) != (frame.source_ref,)
        or frame.image.dtype != np.uint8
        or frame.image.ndim != 3
        or frame.image.shape[2] != 3
    ):
        raise ValueError("uav_manual_object_source_invalid")
    keys = ("x", "y", "width", "height")
    if set(roi) != set(keys) or any(type(roi[k]) is not int for k in keys):
        raise ValueError("uav_manual_object_roi_invalid")
    x, y, width, height = (roi[k] for k in keys)
    image_height, image_width = frame.image.shape[:2]
    if (
        min(x, y) < 0 or min(width, height) <= 0
        or x + width > image_width or y + height > image_height
    ):
        raise ValueError("uav_manual_object_roi_invalid")
    return UavTaskCard(
        task_id=task_id, source_ref=frame.source_ref, goal=goal,
        target_type="OBJECT_CANDIDATE", source_bundle=source,
        roi={"space": "frame_px", **roi},
    )
