"""OpenCV MIL single-object tracking baseline with an explicit seed box."""

from __future__ import annotations

import cv2
import math
from collections.abc import Mapping

from screen_selector.capture.application.temporal_reader import DecodedFramePacket

from ..contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)


TRACK_OBSERVATION_OUTPUT_KIND = "track_observation"
TRACK_OBSERVATION_SCHEMA_VERSION = (
    "screph.temporal.track_observation.bbox.v1"
)
TRACK_OBSERVATION_COORDINATE_SPACE = "source_image_px"
TRACK_OBSERVATION_CLOCK_DOMAIN = "timeline_frame"
TRACK_OBSERVATION_UNITS = {"confidence": "ratio"}


def _track_observation_contract_payload(
    *,
    algorithm: str,
) -> dict[str, object]:
    return {
        "schema_version": TRACK_OBSERVATION_SCHEMA_VERSION,
        "coordinate_space": TRACK_OBSERVATION_COORDINATE_SPACE,
        "clock_domain": TRACK_OBSERVATION_CLOCK_DOMAIN,
        "units": dict(TRACK_OBSERVATION_UNITS),
        "algorithm": algorithm,
    }


def _processing_seed_bbox(params: Mapping, *, algorithm: str) -> tuple[int, int, int, int]:
    raw = params.get("seed_bbox")
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError(f"{algorithm} tracker requires seed_bbox=[x, y, width, height].")
    scale = float(params.get("_processing_scale", 1.0))
    values = tuple(float(value) for value in raw)
    if not math.isfinite(scale) or scale <= 0 or not all(map(math.isfinite, values)):
        raise ValueError(f"{algorithm} tracker seed_bbox and processing scale must be finite.")
    bbox = tuple(int(round(value * scale)) for value in values)
    if values[0] < 0 or values[1] < 0 or bbox[2] <= 1 or bbox[3] <= 1:
        raise ValueError(
            f"{algorithm} tracker seed_bbox must be non-negative with width and height "
            "> 1 at the processing scale."
        )
    return bbox


def _validate_seed_image_bounds(bbox: tuple[int, int, int, int], image) -> None:
    x, y, width, height = bbox
    if x + width > image.shape[1] or y + height > image.shape[0]:
        raise ValueError("Tracker seed_bbox extends outside the processing image.")


class TrackerMilProcessor:
    processor_id = "screph.opencv.tracker_mil.v1"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self) -> None:
        self._tracker = None
        self._seed_bbox: tuple[int, int, int, int] | None = None
        self._track_id = ""
        self._initialized = False

    def open(self, context: TemporalExecutionContext) -> None:
        self._seed_bbox = _processing_seed_bbox(context.params, algorithm="MIL")
        self._track_id = str(context.params.get("track_id") or "track_1")
        factory = getattr(cv2, "TrackerMIL_create", None)
        if not callable(factory):
            raise RuntimeError("OpenCV TrackerMIL is unavailable in this build.")
        self._tracker = factory()
        self._initialized = False

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if self._tracker is None or self._seed_bbox is None or packet.image is None:
            raise RuntimeError("MIL tracker requires an open image packet.")
        keyframe = not self._initialized
        if keyframe:
            _validate_seed_image_bounds(self._seed_bbox, packet.image)
            initialized = self._tracker.init(packet.image, self._seed_bbox)
            if initialized is False:
                raise RuntimeError("OpenCV MIL tracker rejected the seed bbox.")
            self._initialized = True
            ok, bbox = True, self._seed_bbox
        else:
            ok, bbox = self._tracker.update(packet.image)
        normalized = [float(value) for value in bbox] if ok else []
        return TemporalObservation(
            sequence_number=packet.sequence_number,
            source_frame_ref=packet.source_frame_ref,
            output_kind=TRACK_OBSERVATION_OUTPUT_KIND,
            payload={
                **_track_observation_contract_payload(
                    algorithm="opencv.mil",
                ),
                "track_id": self._track_id,
                "bbox": normalized,
                "state": "tracked" if ok else "lost",
                # OpenCV returns a status, not a model score. A seed is not an update.
                **({} if keyframe else {"update_ok": bool(ok)}),
                "keyframe": keyframe,
            },
            empty=not ok,
        )

    def reset(self, reason: str) -> None:
        raise RuntimeError(f"MIL tracker cannot cross a discontinuity: {reason}")

    def close(self, reason: str) -> None:
        del reason
        self._tracker = None
        self._initialized = False

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()


__all__ = [
    "TRACK_OBSERVATION_CLOCK_DOMAIN",
    "TRACK_OBSERVATION_COORDINATE_SPACE",
    "TRACK_OBSERVATION_OUTPUT_KIND",
    "TRACK_OBSERVATION_SCHEMA_VERSION",
    "TRACK_OBSERVATION_UNITS",
    "TrackerMilProcessor",
]
