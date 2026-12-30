"""Detachable OpenCV-contrib single-object tracker implementations."""

from __future__ import annotations

import cv2

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from ..contracts import TemporalExecutionCapability, TemporalExecutionContext, TemporalObservation
from .tracker_mil import (
    TRACK_OBSERVATION_OUTPUT_KIND,
    _track_observation_contract_payload,
    _processing_seed_bbox,
    _validate_seed_image_bounds,
)


def opencv_tracker_factory(algorithm: str):
    name = f"Tracker{algorithm.upper()}_create"
    direct = getattr(cv2, name, None)
    legacy = getattr(getattr(cv2, "legacy", None), name, None)
    return direct if callable(direct) else legacy if callable(legacy) else None


class _OpenCvContribTrackerProcessor:
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE
    algorithm = ""
    processor_id = ""

    def __init__(self) -> None:
        self._tracker = None
        self._seed_bbox = None
        self._track_id = "track_1"
        self._initialized = False

    def open(self, context: TemporalExecutionContext) -> None:
        factory = opencv_tracker_factory(self.algorithm)
        if factory is None:
            raise RuntimeError(f"OpenCV {self.algorithm} tracker is unavailable in this runtime.")
        self._seed_bbox = _processing_seed_bbox(context.params, algorithm=self.algorithm)
        self._track_id = str(context.params.get("track_id") or "track_1")
        self._tracker = factory()
        self._initialized = False

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if self._tracker is None or packet.image is None:
            raise RuntimeError(f"OpenCV {self.algorithm} tracker requires an open image packet.")
        keyframe = not self._initialized
        if keyframe:
            _validate_seed_image_bounds(self._seed_bbox, packet.image)
            initialized = self._tracker.init(packet.image, self._seed_bbox)
            if initialized is False:
                raise RuntimeError(f"OpenCV {self.algorithm} tracker rejected seed_bbox.")
            self._initialized = True
            ok, bbox = True, self._seed_bbox
        else:
            ok, bbox = self._tracker.update(packet.image)
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            TRACK_OBSERVATION_OUTPUT_KIND,
            {
                **_track_observation_contract_payload(
                    algorithm=f"opencv.{self.algorithm.lower()}",
                ),
                "track_id": self._track_id,
                "bbox": [float(value) for value in bbox] if ok else [],
                "state": "tracked" if ok else "lost",
                # OpenCV returns a status, not a model score. A seed is not an update.
                **({} if keyframe else {"update_ok": bool(ok)}),
                "keyframe": keyframe,
                "algorithm": f"opencv.{self.algorithm.lower()}",
            },
            empty=not ok,
        )

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()

    def reset(self, reason: str) -> None:
        raise RuntimeError(f"OpenCV {self.algorithm} tracker cannot cross discontinuity: {reason}")

    def close(self, reason: str) -> None:
        del reason
        self._tracker = None
        self._initialized = False


class TrackerCsrtProcessor(_OpenCvContribTrackerProcessor):
    algorithm = "CSRT"
    processor_id = "screph.opencv.tracker_csrt.v1"


class TrackerKcfProcessor(_OpenCvContribTrackerProcessor):
    algorithm = "KCF"
    processor_id = "screph.opencv.tracker_kcf.v1"


__all__ = ["TrackerCsrtProcessor", "TrackerKcfProcessor", "opencv_tracker_factory"]
