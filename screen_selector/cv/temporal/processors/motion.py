"""Native stateful motion baseline using OpenCV background subtraction."""

from __future__ import annotations

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket

from ..contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)


MOG2_MOTION_METRIC_OUTPUT_KIND = "motion_metric"
MOG2_MOTION_METRIC_SCHEMA_VERSION = (
    "screph.temporal.motion_metric.mog2.v1"
)
MOG2_MOTION_METRIC_COORDINATE_SPACE = "timeline_frame"
MOG2_MOTION_METRIC_UNITS = {
    "motion_ratio": "ratio",
    "moving_pixels": "processing_px_count",
    "reference_frames": "frame",
}
MOG2_MOTION_REGIONS_OUTPUT_KIND = "motion_regions"
MOG2_MOTION_REGIONS_SCHEMA_VERSION = (
    "screph.temporal.motion_regions.mog2.v1"
)
MOG2_MOTION_REGIONS_COORDINATE_SPACE = "source_image_px"
MOG2_MOTION_REGIONS_UNITS = {
    "region_count": "count",
    "reference_frames": "frame",
}
MOG2_MOTION_CLOCK_DOMAIN = "timeline_frame"


def _motion_contract_payload(
    *,
    schema_version: str,
    coordinate_space: str,
    units: dict[str, str],
) -> dict[str, object]:
    return {
        "schema_version": schema_version,
        "coordinate_space": coordinate_space,
        "clock_domain": MOG2_MOTION_CLOCK_DOMAIN,
        "units": dict(units),
    }


class MotionMog2Processor:
    processor_id = "screph.opencv.motion_mog2.v1"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self) -> None:
        self._subtractor = None
        self._params: dict[str, object] = {}
        self._processed = 0

    def open(self, context: TemporalExecutionContext) -> None:
        if self._subtractor is not None:
            raise RuntimeError("MOG2 motion processor is already open.")
        self._params = dict(context.params)
        self._processed = 0
        history = max(1, int(self._params.get("history", 120)))
        threshold = max(0.0, float(self._params.get("var_threshold", 16.0)))
        shadows = bool(self._params.get("detect_shadows", False))
        self._subtractor = cv2.createBackgroundSubtractorMOG2(
            history=history,
            varThreshold=threshold,
            detectShadows=shadows,
        )

    def process(
        self,
        packet: DecodedFramePacket,
    ) -> tuple[TemporalObservation, TemporalObservation]:
        if self._subtractor is None or packet.image is None:
            raise RuntimeError("MOG2 processor requires an open image packet.")
        mask = self._subtractor.apply(packet.image)
        self._processed += 1
        if bool(self._params.get("detect_shadows", False)):
            mask = np.where(mask == 255, 255, 0).astype(np.uint8)
        kernel_size = max(1, int(self._params.get("morphology_kernel", 3)))
        if kernel_size % 2 == 0:
            kernel_size += 1
        kernel = np.ones((kernel_size, kernel_size), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        scale = float(self._params.get("_processing_scale", 1.0))
        roi = self._params.get("analysis_roi")
        if isinstance(roi, (list, tuple)) and len(roi) == 4:
            x, y, width, height = (round(float(value) * scale) for value in roi)
            allowed = np.zeros_like(mask)
            x1, y1 = max(0, x), max(0, y)
            x2, y2 = min(mask.shape[1], x + max(0, width)), min(mask.shape[0], y + max(0, height))
            if x2 <= x1 or y2 <= y1:
                raise ValueError("Analysis ROI does not intersect the processed frame.")
            allowed[y1:y2, x1:x2] = 255
            mask = cv2.bitwise_and(mask, allowed)
        for exclusion in self._params.get("exclusion_masks") or ():
            if not isinstance(exclusion, (list, tuple)) or len(exclusion) != 4:
                raise ValueError("Exclusion masks must use xywh rectangles.")
            x, y, width, height = (round(float(value) * scale) for value in exclusion)
            cv2.rectangle(mask, (max(0, x), max(0, y)), (max(0, x + width), max(0, y + height)), 0, -1)
        reference_frames = max(0, int(self._params.get("reference_frames", 0)))
        warmup = self._processed <= reference_frames
        minimum_area = max(0.0, float(self._params.get("minimum_area", 25.0)))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        regions = []
        for contour in (() if warmup else contours):
            area = float(cv2.contourArea(contour))
            if area < minimum_area:
                continue
            x, y, width, height = cv2.boundingRect(contour)
            simplified = cv2.approxPolyDP(contour, max(1.0, cv2.arcLength(contour, True) * 0.01), True)
            regions.append(
                {
                    "bbox": [x, y, width, height], "area": area, "confidence": 1.0,
                    "outline": [[float(point[0][0]), float(point[0][1])] for point in simplified],
                }
            )
        moving_pixels = int(np.count_nonzero(mask))
        motion_ratio = moving_pixels / float(mask.size)
        regions_observation = TemporalObservation(
            sequence_number=packet.sequence_number,
            source_frame_ref=packet.source_frame_ref,
            output_kind=MOG2_MOTION_REGIONS_OUTPUT_KIND,
            payload={
                **_motion_contract_payload(
                    schema_version=MOG2_MOTION_REGIONS_SCHEMA_VERSION,
                    coordinate_space=MOG2_MOTION_REGIONS_COORDINATE_SPACE,
                    units=MOG2_MOTION_REGIONS_UNITS,
                ),
                "regions": regions,
                "region_count": len(regions),
                "moving_pixels": moving_pixels,
                "motion_ratio": motion_ratio,
                "warmup": warmup,
                "reference_frames": reference_frames,
            },
            empty=warmup or not regions,
        )
        metric_observation = TemporalObservation(
            sequence_number=packet.sequence_number,
            source_frame_ref=packet.source_frame_ref,
            output_kind=MOG2_MOTION_METRIC_OUTPUT_KIND,
            payload={
                **_motion_contract_payload(
                    schema_version=MOG2_MOTION_METRIC_SCHEMA_VERSION,
                    coordinate_space=MOG2_MOTION_METRIC_COORDINATE_SPACE,
                    units=MOG2_MOTION_METRIC_UNITS,
                ),
                "moving_pixels": moving_pixels,
                "motion_ratio": motion_ratio,
                "warmup": warmup,
                "reference_frames": reference_frames,
            },
            empty=warmup,
        )
        return regions_observation, metric_observation

    def reset(self, reason: str) -> None:
        del reason
        params = dict(self._params)
        self._subtractor = None
        self._processed = 0
        self.open(TemporalExecutionContext("reset", params))

    def close(self, reason: str) -> None:
        del reason
        self._subtractor = None

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()


__all__ = [
    "MOG2_MOTION_CLOCK_DOMAIN",
    "MOG2_MOTION_METRIC_COORDINATE_SPACE",
    "MOG2_MOTION_METRIC_OUTPUT_KIND",
    "MOG2_MOTION_METRIC_SCHEMA_VERSION",
    "MOG2_MOTION_METRIC_UNITS",
    "MOG2_MOTION_REGIONS_COORDINATE_SPACE",
    "MOG2_MOTION_REGIONS_OUTPUT_KIND",
    "MOG2_MOTION_REGIONS_SCHEMA_VERSION",
    "MOG2_MOTION_REGIONS_UNITS",
    "MotionMog2Processor",
]
