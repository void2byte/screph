"""Native and detachable PySceneDetect scene-boundary processors."""

from __future__ import annotations

from importlib import metadata, util

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket

from ..contracts import TemporalExecutionCapability, TemporalExecutionContext, TemporalObservation


SCENE_BOUNDARY_OUTPUT_KIND = "scene_boundary"
SCENE_BOUNDARY_COORDINATE_SPACE = "timeline_frame"
SCENE_BOUNDARY_CLOCK_DOMAIN = "timeline_frame"
NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION = (
    "screph.temporal.scene_boundary.native_difference.v1"
)
NATIVE_SCENE_BOUNDARY_UNITS = {"score": "ratio"}
PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION = (
    "screph.temporal.scene_boundary.pyscenedetect_content.v1"
)
PYSCENEDETECT_BOUNDARY_UNITS = {"score": "content_score"}


def _scene_boundary_contract_payload(
    *,
    schema_version: str,
    units: dict[str, str],
) -> dict[str, object]:
    return {
        "schema_version": schema_version,
        "coordinate_space": SCENE_BOUNDARY_COORDINATE_SPACE,
        "clock_domain": SCENE_BOUNDARY_CLOCK_DOMAIN,
        "units": dict(units),
    }


class NativeSceneDifferenceProcessor:
    processor_id = "screph.native.scene_difference.v1"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self) -> None:
        self._previous = None
        self._threshold = 0.35
        self._minimum_gap = 8
        self._last_boundary = -10**12

    def open(self, context: TemporalExecutionContext) -> None:
        self._previous = None
        self._threshold = float(context.params.get("threshold", 0.35))
        self._minimum_gap = max(1, int(context.params.get("minimum_gap", 8)))
        self._last_boundary = -10**12

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if packet.image is None:
            raise RuntimeError("Scene difference requires an image packet.")
        gray = cv2.cvtColor(packet.image, cv2.COLOR_BGR2GRAY)
        if self._previous is None:
            score = 0.0
        else:
            score = float(np.mean(cv2.absdiff(gray, self._previous))) / 255.0
        boundary = score >= self._threshold and packet.sequence_number - self._last_boundary >= self._minimum_gap
        if boundary:
            self._last_boundary = packet.sequence_number
        self._previous = gray
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            SCENE_BOUNDARY_OUTPUT_KIND,
            {
                **_scene_boundary_contract_payload(
                    schema_version=NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION,
                    units=NATIVE_SCENE_BOUNDARY_UNITS,
                ),
                "score": score,
                "boundary": boundary,
                "algorithm": "native.scene_difference",
            },
        )

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()

    def reset(self, reason: str) -> None:
        del reason
        self._previous = None
        self._last_boundary = -10**12

    def close(self, reason: str) -> None:
        del reason
        self._previous = None


class PySceneDetectContentProcessor:
    processor_id = "third_party.pyscenedetect.content.v1"
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self) -> None:
        self._detector = None
        self._stats = None
        self._fps = 30.0

    def open(self, context: TemporalExecutionContext) -> None:
        if not pyscenedetect_availability()[0]:
            raise RuntimeError("PySceneDetect dependency is unavailable.")
        from scenedetect import FrameTimecode, StatsManager
        from scenedetect.detectors import ContentDetector
        self._frame_timecode = FrameTimecode
        self._fps = float(context.params.get("fps", 30.0))
        self._stats = StatsManager()
        self._detector = ContentDetector(
            threshold=float(context.params.get("threshold", 27.0)),
            min_scene_len=max(1, int(context.params.get("minimum_gap", 15))),
        )
        self._detector.stats_manager = self._stats

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if self._detector is None or packet.image is None:
            raise RuntimeError("PySceneDetect processor requires an open image packet.")
        frame_num = self._frame_timecode(packet.sequence_number, fps=self._fps)
        cuts = tuple(self._detector.process_frame(frame_num, packet.image) or ())
        boundary = bool(cuts)
        metric_keys = tuple(self._detector.get_metrics() or ())
        metric_values = tuple(
            self._stats.get_metrics(packet.sequence_number, metric_keys) or ()
        )
        metrics = dict(zip(metric_keys, metric_values))
        score = float(metrics.get("content_val", 0.0) or 0.0)
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            SCENE_BOUNDARY_OUTPUT_KIND,
            {
                **_scene_boundary_contract_payload(
                    schema_version=PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION,
                    units=PYSCENEDETECT_BOUNDARY_UNITS,
                ),
                "score": score,
                "boundary": boundary,
                "algorithm": "pyscenedetect.content",
            },
        )

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()

    def reset(self, reason: str) -> None:
        raise RuntimeError(f"PySceneDetect session must be recreated after discontinuity: {reason}")

    def close(self, reason: str) -> None:
        del reason
        self._detector = None
        self._stats = None


def pyscenedetect_availability() -> tuple[bool, str, str]:
    if util.find_spec("scenedetect") is None:
        return False, "", "Python package 'scenedetect' is not installed in the selected runtime."
    try:
        version = metadata.version("scenedetect")
    except metadata.PackageNotFoundError:
        version = "unknown"
    return True, version, ""


__all__ = [
    "NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION",
    "NATIVE_SCENE_BOUNDARY_UNITS",
    "NativeSceneDifferenceProcessor",
    "PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION",
    "PYSCENEDETECT_BOUNDARY_UNITS",
    "PySceneDetectContentProcessor",
    "SCENE_BOUNDARY_CLOCK_DOMAIN",
    "SCENE_BOUNDARY_COORDINATE_SPACE",
    "SCENE_BOUNDARY_OUTPUT_KIND",
    "pyscenedetect_availability",
]
