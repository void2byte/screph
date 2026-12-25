"""Dense Farneback optical-flow baseline with compact metrics."""

from __future__ import annotations

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket

from ..contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)
from vision.cv_algorithms.dense_motion import (
    FARNEBACK_DENSE_FLOW_DEFAULTS,
    compute_farneback_dense_flow,
)

FARNEBACK_OPTICAL_FLOW_OUTPUT_KIND = "optical_flow_metric"
FARNEBACK_OPTICAL_FLOW_SCHEMA_VERSION = "screph.temporal.optical_flow_metric.v1"
FARNEBACK_OPTICAL_FLOW_COORDINATE_SPACE = "source_image_px"
FARNEBACK_OPTICAL_FLOW_CLOCK_DOMAIN = "timeline_frame"
FARNEBACK_OPTICAL_FLOW_UNITS = {
    "mean_magnitude": "px/frame",
    "max_magnitude": "px/frame",
    "active_ratio": "ratio",
    "mean_angle_radians": "rad",
}


def _optical_flow_contract_payload() -> dict[str, object]:
    return {
        "schema_version": FARNEBACK_OPTICAL_FLOW_SCHEMA_VERSION,
        "coordinate_space": FARNEBACK_OPTICAL_FLOW_COORDINATE_SPACE,
        "clock_domain": FARNEBACK_OPTICAL_FLOW_CLOCK_DOMAIN,
        "units": dict(FARNEBACK_OPTICAL_FLOW_UNITS),
    }


class FarnebackOpticalFlowProcessor:
    processor_id = "screph.opencv.optical_flow_farneback.v1"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self) -> None:
        self._previous = None
        self._params = {}

    def open(self, context: TemporalExecutionContext) -> None:
        self._previous = None
        self._params = dict(context.params)

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if packet.image is None:
            raise RuntimeError("Optical flow requires an image packet.")
        gray = cv2.cvtColor(packet.image, cv2.COLOR_BGR2GRAY)
        if self._previous is None:
            self._previous = gray
            return TemporalObservation(
                packet.sequence_number,
                packet.source_frame_ref,
                FARNEBACK_OPTICAL_FLOW_OUTPUT_KIND,
                {
                    **_optical_flow_contract_payload(),
                    "mean_magnitude": 0.0,
                    "max_magnitude": 0.0,
                    "warmup": True,
                },
                empty=True,
            )
        flow = compute_farneback_dense_flow(
            self._previous,
            gray,
            self._params,
        )
        self._previous = gray
        magnitude, angle = cv2.cartToPolar(flow[..., 0], flow[..., 1])
        threshold = max(0.0, float(self._params.get("magnitude_threshold", 0.5)))
        active = magnitude >= threshold
        grid_step = max(4, int(self._params.get("grid_step", 32)))
        max_vectors = max(0, int(self._params.get("max_vectors", 256)))
        vectors = []
        for y in range(grid_step // 2, flow.shape[0], grid_step):
            for x in range(grid_step // 2, flow.shape[1], grid_step):
                dx, dy = float(flow[y, x, 0]), float(flow[y, x, 1])
                if float(magnitude[y, x]) < threshold:
                    continue
                vectors.append({"x": float(x), "y": float(y), "dx": dx, "dy": dy})
                if len(vectors) >= max_vectors:
                    break
            if len(vectors) >= max_vectors:
                break
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            FARNEBACK_OPTICAL_FLOW_OUTPUT_KIND,
            {
                **_optical_flow_contract_payload(),
                "mean_magnitude": float(magnitude.mean()),
                "max_magnitude": float(np.max(magnitude)) if magnitude.size else 0.0,
                "active_ratio": float(active.mean()),
                "mean_angle_radians": (
                    float(angle[active].mean()) if np.any(active) else 0.0
                ),
                "vectors": vectors,
                "warmup": False,
            },
            empty=not bool(np.any(active)),
        )

    def reset(self, reason: str) -> None:
        del reason
        self._previous = None

    def close(self, reason: str) -> None:
        del reason
        self._previous = None

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()


__all__ = [
    "FARNEBACK_DENSE_FLOW_DEFAULTS",
    "FARNEBACK_OPTICAL_FLOW_CLOCK_DOMAIN",
    "FARNEBACK_OPTICAL_FLOW_COORDINATE_SPACE",
    "FARNEBACK_OPTICAL_FLOW_OUTPUT_KIND",
    "FARNEBACK_OPTICAL_FLOW_SCHEMA_VERSION",
    "FARNEBACK_OPTICAL_FLOW_UNITS",
    "FarnebackOpticalFlowProcessor",
    "compute_farneback_dense_flow",
]
