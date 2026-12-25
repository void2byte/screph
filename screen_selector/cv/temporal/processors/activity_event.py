"""Frame-difference activity event baseline with explicit interval states."""

from __future__ import annotations

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket

from ..contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)


ACTIVITY_EVENT_OUTPUT_KIND = "temporal_event"
ACTIVITY_EVENT_SCHEMA_VERSION = "screph.temporal.activity_event.v1"
ACTIVITY_EVENT_COORDINATE_SPACE = "timeline_frame"
ACTIVITY_EVENT_CLOCK_DOMAIN = "timeline_frame"
ACTIVITY_EVENT_UNITS = {"activity_ratio": "ratio"}


def _activity_event_contract_payload() -> dict[str, object]:
    return {
        "schema_version": ACTIVITY_EVENT_SCHEMA_VERSION,
        "coordinate_space": ACTIVITY_EVENT_COORDINATE_SPACE,
        "clock_domain": ACTIVITY_EVENT_CLOCK_DOMAIN,
        "units": dict(ACTIVITY_EVENT_UNITS),
    }


class ActivityEventProcessor:
    processor_id = "screph.opencv.activity_event.v1"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self) -> None:
        self._previous = None
        self._params = {}
        self._active = False
        self._streak = 0
        self._event_counter = 0
        self._last_packet = None

    def open(self, context: TemporalExecutionContext) -> None:
        self._params = dict(context.params)
        self._previous = None
        self._active = False
        self._streak = 0
        self._event_counter = 0
        self._last_packet = None

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if packet.image is None:
            raise RuntimeError("Activity event processor requires an image packet.")
        gray = cv2.cvtColor(packet.image, cv2.COLOR_BGR2GRAY)
        ratio = 0.0
        if self._previous is not None:
            delta = cv2.absdiff(self._previous, gray)
            pixel_threshold = int(self._params.get("pixel_threshold", 20))
            ratio = float(np.mean(delta >= pixel_threshold))
        self._previous = gray
        self._last_packet = packet
        active_now = ratio >= float(self._params.get("active_ratio", 0.01))
        self._streak = self._streak + 1 if active_now else 0
        minimum_frames = max(1, int(self._params.get("minimum_frames", 2)))
        transition = "inactive"
        if not self._active and self._streak >= minimum_frames:
            self._active = True
            self._event_counter += 1
            transition = "begin"
        elif self._active and active_now:
            transition = "active"
        elif self._active and not active_now:
            self._active = False
            transition = "end"
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            ACTIVITY_EVENT_OUTPUT_KIND,
            {
                **_activity_event_contract_payload(),
                "event_id": f"activity_{self._event_counter}",
                "event_type": "activity",
                "state": transition,
                "activity_ratio": ratio,
            },
            empty=transition == "inactive",
        )

    def reset(self, reason: str) -> None:
        del reason
        self._previous = None
        self._active = False
        self._streak = 0
        self._last_packet = None

    def close(self, reason: str) -> None:
        del reason
        self._previous = None
        self._last_packet = None

    def flush(self) -> tuple[TemporalObservation, ...]:
        if not self._active or self._last_packet is None:
            return ()
        packet = self._last_packet
        self._active = False
        return (
            TemporalObservation(
                packet.sequence_number,
                packet.source_frame_ref,
                ACTIVITY_EVENT_OUTPUT_KIND,
                {
                    **_activity_event_contract_payload(),
                    "event_id": f"activity_{self._event_counter}",
                    "event_type": "activity", "state": "end",
                    "activity_ratio": 0.0, "flushed": True,
                },
            ),
        )


__all__ = [
    "ACTIVITY_EVENT_CLOCK_DOMAIN",
    "ACTIVITY_EVENT_COORDINATE_SPACE",
    "ACTIVITY_EVENT_OUTPUT_KIND",
    "ACTIVITY_EVENT_SCHEMA_VERSION",
    "ACTIVITY_EVENT_UNITS",
    "ActivityEventProcessor",
]
