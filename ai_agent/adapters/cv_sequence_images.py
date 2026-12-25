"""Explicit, bounded sequence attachments over frozen Capture reader ports."""

from dataclasses import dataclass, replace
from threading import Event
from uuid import uuid4

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import TemporalInputSnapshot, TemporalReadSpec

from ..chat.transient_images import AgentImageError, AgentTransientImage


MAX_SEQUENCE_IMAGES = 3
MAX_SEQUENCE_IMAGE_EDGE = 1024
MAX_SEQUENCE_IMAGE_PIXELS = 3 * MAX_SEQUENCE_IMAGE_EDGE ** 2


class SequenceFrameGapError(AgentImageError):
    """The source gave no pixels for a frozen frame; ``gap`` is Capture's reason."""

    def __init__(self, gap) -> None:
        super().__init__("agent.sequence.frame_decode_failed")
        self.gap = gap


@dataclass(frozen=True)
class PreparedSequenceImages:
    snapshot: TemporalInputSnapshot
    reader: object
    source_identity: dict
    frame_indices: tuple[int, ...]


def source_identity(context):
    return {"project_ref": context.project_ref, "project_revision": context.project_revision,
            "timeline_id": context.timeline_id, "timeline_revision": context.timeline_revision}


def prepare_sequence_images(context, source_service):
    if not context.source_ready or context.scope is None:
        raise AgentImageError("agent.sequence.source_unavailable")
    scope = context.scope
    indices = tuple(dict.fromkeys((scope.start_frame, (scope.start_frame + scope.end_frame) // 2, scope.end_frame)))
    entries = []
    for index in indices:
        frozen = source_service.freeze_range(index, index)
        if (frozen.timeline_id, frozen.timeline_revision) != (context.timeline_id, context.timeline_revision):
            raise AgentImageError("agent.sequence.source_stale")
        if len(frozen.entries) != 1:
            raise AgentImageError("agent.sequence.frame_identity_invalid")
        entries.append(replace(frozen.entries[0], sequence_number=len(entries)))
    snapshot = TemporalInputSnapshot("agent-samples-" + uuid4().hex, tuple(entries),
                                     context.timeline_id, context.timeline_revision)
    return PreparedSequenceImages(snapshot, source_service.create_reader(snapshot), source_identity(context), indices)


def decode_sequence_images(prepared, cancelled: Event | None = None):
    """Worker-only decode; close the exact reader on every exit path."""
    images = []
    reader = prepared.reader
    reason = "failed"
    try:
        if cancelled is not None and cancelled.is_set():
            raise AgentImageError("agent.sequence.attachment_cancelled")
        reader.open(TemporalReadSpec(prepared.snapshot, reader.implementation_id, "RGB"))
        for index, entry in zip(prepared.frame_indices, prepared.snapshot.entries):
            if cancelled is not None and cancelled.is_set():
                raise AgentImageError("agent.sequence.attachment_cancelled")
            packet = reader.read_next()
            if packet is not None and not packet.has_image:
                raise SequenceFrameGapError(packet.gap)
            if (packet is None or packet.source_frame_ref != entry.source_frame_ref
                    or packet.timeline_placement != entry.timeline_placement):
                raise AgentImageError("agent.sequence.frame_decode_failed")
            material = packet.image
            if (not isinstance(material, np.ndarray) or material.dtype != np.uint8
                    or material.ndim != 3 or material.shape[2] not in {3, 4}):
                raise AgentImageError("agent.sequence.frame_pixels_invalid")
            height, width = material.shape[:2]
            if min(width, height) <= 0 or width * height > 24_000_000:
                raise AgentImageError("agent.sequence.frame_pixel_limit")
            scale = min(1.0, MAX_SEQUENCE_IMAGE_EDGE / max(width, height))
            out_width, out_height = max(1, int(width * scale)), max(1, int(height * scale))
            if (out_width, out_height) != (width, height):
                material = cv2.resize(material, (out_width, out_height), interpolation=cv2.INTER_AREA)
            rgba = np.empty((out_height, out_width, 4), dtype=np.uint8)
            rgba[:, :, :3] = material[:, :, :3] if packet.color_space == "RGB" else material[:, :, 2::-1]
            rgba[:, :, 3] = material[:, :, 3] if material.shape[2] == 4 else 255
            images.append(AgentTransientImage(
                image_id="sequence-frame-" + uuid4().hex, width=out_width, height=out_height,
                rgba=rgba.tobytes(), label=f"Sequence frame {index}",
                source={"kind": "sequence_frame", **prepared.source_identity,
                        "frame_index": index, "source_frame_ref": entry.source_frame_ref.to_dict(),
                        "timeline_placement": entry.timeline_placement.to_dict() if entry.timeline_placement else None,
                        "source_size": [width, height], "preview_size": [out_width, out_height],
                        "coordinate_space": "source_image_px",
                        "transmission_scope": "explicit_sample_only"},
            ))
        reason = "completed"
        return tuple(images)
    finally:
        reader.close(reason)


def require_current_sequence_image(image, context, source_service):
    source = image.source
    if (source.get("kind") != "sequence_frame"
            or type(source.get("frame_index")) is not int
            or not 0 <= source["frame_index"] < context.source_frame_count or any(
        source.get(key) != value for key, value in source_identity(context).items()
    )):
        raise AgentImageError("agent.sequence.source_stale")
    frozen = source_service.freeze_range(source["frame_index"], source["frame_index"])
    if (len(frozen.entries) != 1 or frozen.timeline_id != context.timeline_id
            or frozen.timeline_revision != context.timeline_revision
            or frozen.entries[0].source_frame_ref.to_dict() != dict(source["source_frame_ref"])):
        raise AgentImageError("agent.sequence.source_stale")
