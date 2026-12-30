"""Neutral detection-series association contracts and detachable MOT adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import metadata, util
import math
from typing import Any, Callable, Mapping
from time import perf_counter

import numpy as np

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from .contracts import TemporalExecutionCapability, TemporalExecutionContext, TemporalObservation
from .output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)
from .processors.motion import (
    MOG2_MOTION_REGIONS_SCHEMA_VERSION,
    MotionMog2Processor,
)
from .processors.tracker_mil import (
    TRACK_OBSERVATION_CLOCK_DOMAIN,
    TRACK_OBSERVATION_COORDINATE_SPACE,
    TRACK_OBSERVATION_SCHEMA_VERSION,
    TRACK_OBSERVATION_UNITS,
)


DETECTION_OBSERVATION_OUTPUT_KIND = "detection_observation"
DETECTION_OBSERVATION_SCHEMA_VERSION = (
    "screph.temporal.detection_observation.bbox.v1"
)
DETECTION_OBSERVATION_COORDINATE_SPACE = "source_image_px"
DETECTION_OBSERVATION_CLOCK_DOMAIN = "timeline_frame"
DETECTION_OBSERVATION_UNITS = {
    "confidence": "ratio",
    "detection_count": "count",
}
MOTION_REGION_DETECTION_PRODUCER_ID = MotionMog2Processor.processor_id
MOTION_REGION_SEMANTIC_TYPE = "cv.semantic.moving_region.v1"
MOTION_REGION_NORFAIR_PROVIDER_ID = (
    "screph.opencv.motion_mog2_to_norfair.v1"
)
MOTION_REGION_BYTETRACK_PROVIDER_ID = (
    "screph.opencv.motion_mog2_to_bytetrack.v1"
)
MOTION_REGION_BOTSORT_PROVIDER_ID = (
    "screph.opencv.motion_mog2_to_botsort.v1"
)

DETECTION_OBSERVATION_SCHEMA = TemporalOutputSchema(
    output_kind=DETECTION_OBSERVATION_OUTPUT_KIND,
    schema_version=DETECTION_OBSERVATION_SCHEMA_VERSION,
    alignment=TemporalOutputAlignment.FRAME,
    presentation_kinds=(
        TemporalPresentationKind.TABLE,
        TemporalPresentationKind.CANVAS,
    ),
    preferred_presentation=TemporalPresentationKind.TABLE,
    coordinate_space=DETECTION_OBSERVATION_COORDINATE_SPACE,
    clock_domain=DETECTION_OBSERVATION_CLOCK_DOMAIN,
    fields=(
        TemporalOutputField(
            "detection_id",
            "Detection",
            TemporalValueKind.TEXT,
            role="entity_id",
        ),
        TemporalOutputField(
            "class_id",
            "Class ID",
            TemporalValueKind.INTEGER,
        ),
        TemporalOutputField(
            "class_name",
            "Class",
            TemporalValueKind.TEXT,
            role="entity_type",
        ),
        TemporalOutputField(
            "confidence",
            "Confidence",
            TemporalValueKind.FLOAT,
            unit=DETECTION_OBSERVATION_UNITS["confidence"],
            role="confidence",
        ),
        TemporalOutputField(
            "detection_count",
            "Frame detections",
            TemporalValueKind.INTEGER,
            unit=DETECTION_OBSERVATION_UNITS["detection_count"],
        ),
        TemporalOutputField(
            "producer_id",
            "Producer",
            TemporalValueKind.TEXT,
        ),
    ),
)


def _detection_observation_contract_payload() -> dict[str, object]:
    return {
        "schema_version": DETECTION_OBSERVATION_SCHEMA_VERSION,
        "coordinate_space": DETECTION_OBSERVATION_COORDINATE_SPACE,
        "clock_domain": DETECTION_OBSERVATION_CLOCK_DOMAIN,
        "units": dict(DETECTION_OBSERVATION_UNITS),
    }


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


@dataclass(frozen=True, slots=True)
class Detection:
    bbox: tuple[float, float, float, float]
    confidence: float
    class_id: int = 0
    detection_id: str = ""

    def __post_init__(self) -> None:
        if (
            len(self.bbox) != 4
            or any(not math.isfinite(float(value)) for value in self.bbox)
            or self.bbox[2] <= 0
            or self.bbox[3] <= 0
        ):
            raise ValueError("Detection bbox must be positive xywh geometry.")
        if (
            not math.isfinite(float(self.confidence))
            or not 0 <= self.confidence <= 1
        ):
            raise ValueError("Detection confidence must be in [0, 1].")
        if isinstance(self.class_id, bool) or not isinstance(self.class_id, int):
            raise TypeError("Detection class_id must be an integer.")
        object.__setattr__(
            self,
            "bbox",
            tuple(float(value) for value in self.bbox),
        )
        object.__setattr__(self, "confidence", float(self.confidence))
        object.__setattr__(self, "detection_id", str(self.detection_id or ""))


@dataclass(frozen=True, slots=True)
class DetectionFrame:
    sequence_number: int
    source_frame_ref: SourceFrameRef
    detections: tuple[Detection, ...]
    image: np.ndarray | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class AssociatedTrackObservation:
    sequence_number: int
    source_frame_ref: SourceFrameRef
    track_id: str
    bbox: tuple[float, float, float, float]
    confidence: float
    class_id: int
    backend_id: str


@dataclass(frozen=True, slots=True)
class AssociationBackendDescriptor:
    backend_id: str
    algorithm_id: str
    implementation_id: str
    implementation_version: str
    available: bool
    unavailable_reason: str
    unavailable_code: str
    repair_action: str
    input_kinds: tuple[str, ...] = ("detections",)
    output_kinds: tuple[str, ...] = ("track_observation",)

    def __post_init__(self) -> None:
        if not isinstance(self.available, bool):
            raise TypeError("association backend available must be a boolean.")
        reason = str(self.unavailable_reason or "").strip()
        code = str(self.unavailable_code or "").strip()
        repair_action = str(self.repair_action or "").strip()
        if not self.available and (not reason or not code or not repair_action):
            raise ValueError(
                "unavailable association backend requires a reason, code, and repair action."
            )
        if self.available and (reason or code or repair_action):
            raise ValueError(
                "available association backend cannot have unavailable diagnostics."
            )
        input_kinds = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in tuple(self.input_kinds or ())
                if str(item or "").strip()
            )
        )
        output_kinds = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in tuple(self.output_kinds or ())
                if str(item or "").strip()
            )
        )
        if not input_kinds or not output_kinds:
            raise ValueError(
                "association backend input/output kinds must not be empty."
            )
        object.__setattr__(self, "input_kinds", input_kinds)
        object.__setattr__(self, "output_kinds", output_kinds)
        object.__setattr__(self, "unavailable_reason", reason)
        object.__setattr__(self, "unavailable_code", code)
        object.__setattr__(self, "repair_action", repair_action)

    @property
    def provenance(self) -> Mapping[str, Any]:
        return {
            "method_id": "associate_detections",
            "algorithm_id": self.algorithm_id,
            "implementation_id": self.implementation_id,
            "implementation_version": self.implementation_version,
            "runtime_id": "python.in_process",
            "target": "cpu",
        }


class TemporalAssociationBackendRegistry:
    def __init__(self) -> None:
        self._entries: dict[str, tuple[AssociationBackendDescriptor, Callable[[], Any] | None]] = {}

    def register(self, descriptor: AssociationBackendDescriptor, factory: Callable[[], Any] | None) -> None:
        if descriptor.backend_id in self._entries:
            raise ValueError(f"Duplicate association backend: {descriptor.backend_id}")
        if descriptor.available and factory is None:
            raise ValueError("Available association backend requires a session factory.")
        self._entries[descriptor.backend_id] = (descriptor, factory)

    def descriptors(self) -> tuple[AssociationBackendDescriptor, ...]:
        return tuple(item[0] for item in self._entries.values())

    def descriptor(self, backend_id: str) -> AssociationBackendDescriptor:
        entry = self._entries.get(backend_id)
        if entry is None:
            raise LookupError(f"Unknown association backend: {backend_id}")
        return entry[0]

    def create(self, backend_id: str, params: Mapping[str, Any] | None = None):
        entry = self._entries.get(backend_id)
        if entry is None:
            raise LookupError(f"Unknown association backend: {backend_id}")
        descriptor, factory = entry
        if not descriptor.available or factory is None:
            raise RuntimeError(
                f"Association backend {backend_id!r} is unavailable: {descriptor.unavailable_reason}"
            )
        session = factory()
        session.open(dict(params or {}))
        session.execution_provenance = dict(descriptor.provenance)
        return session


@dataclass(frozen=True, slots=True)
class AssociationBenchmarkResult:
    backend_id: str
    elapsed_ms: float
    frame_count: int
    observation_count: int
    provenance: Mapping[str, Any]


def benchmark_association_backends(
    registry: TemporalAssociationBackendRegistry,
    backend_ids: tuple[str, ...],
    frames: tuple[DetectionFrame, ...],
    *,
    params_by_backend: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[AssociationBenchmarkResult, ...]:
    if len(set(backend_ids)) != len(backend_ids):
        raise ValueError("A/B benchmark backend ids must be unique.")
    expected_refs = tuple(frame.source_frame_ref for frame in frames)
    results = []
    for backend_id in backend_ids:
        session = registry.create(backend_id, dict((params_by_backend or {}).get(backend_id) or {}))
        started = perf_counter()
        count = 0
        try:
            for index, frame in enumerate(frames):
                if frame.source_frame_ref != expected_refs[index]:
                    raise RuntimeError("A/B benchmark source refs changed during execution.")
                count += len(session.process(frame))
        finally:
            session.close("benchmark_completed")
        results.append(
            AssociationBenchmarkResult(
                backend_id, (perf_counter() - started) * 1000.0,
                len(frames), count, dict(session.execution_provenance),
            )
        )
    return tuple(results)


class DetectionSeriesTemporalProcessor:
    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    def __init__(self, backend_registry: TemporalAssociationBackendRegistry, backend_id: str, detections_by_ref: Mapping[SourceFrameRef, tuple[Detection, ...]]) -> None:
        self.processor_id = f"associate_detections:{backend_id}"
        self._registry = backend_registry
        self._backend_id = backend_id
        self._detections_by_ref = dict(detections_by_ref)
        self._session = None
        self.execution_provenance = dict(self._registry.descriptor(backend_id).provenance)

    def open(self, context: TemporalExecutionContext) -> None:
        self._session = self._registry.create(self._backend_id, context.params)

    def process(self, packet: DecodedFramePacket):
        if self._session is None or packet.image is None:
            raise RuntimeError("Detection association requires an open session and image packet.")
        associated = self._session.process(
            DetectionFrame(
                packet.sequence_number, packet.source_frame_ref,
                tuple(self._detections_by_ref.get(packet.source_frame_ref, ())), packet.image,
            )
        )
        if not associated:
            return TemporalObservation(
                packet.sequence_number, packet.source_frame_ref, "association_frame",
                {"backend_id": self._backend_id, "track_count": 0}, empty=True,
            )
        return tuple(
            TemporalObservation(
                item.sequence_number, item.source_frame_ref, "track_observation",
                {
                    **_track_observation_contract_payload(
                        algorithm=self._registry.descriptor(
                            self._backend_id
                        ).algorithm_id,
                    ),
                    "track_id": item.track_id, "bbox": list(item.bbox),
                    "state": "tracked", "confidence": item.confidence,
                    "confidence_kind": "association_backend_score",
                    "class_id": item.class_id, "backend_id": item.backend_id,
                    "keyframe": False,
                },
            )
            for item in associated
        )

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()

    def reset(self, reason: str) -> None:
        if self._session is not None:
            self._session.close(f"reset:{reason}")
        self._session = None
        raise RuntimeError("Detection association must be restarted at a discontinuity boundary.")

    def close(self, reason: str) -> None:
        if self._session is not None:
            self._session.close(reason)
        self._session = None


class MotionRegionAssociationProcessor:
    """Compose the existing MOG2 box producer with one explicit MOT backend."""

    temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE

    _COMMON_DEFAULTS: Mapping[str, object] = {
        "history": 120,
        "var_threshold": 16.0,
        "minimum_area": 25.0,
        "morphology_kernel": 3,
        "detect_shadows": False,
        "reference_frames": 1,
    }
    _BACKEND_DEFAULTS: Mapping[str, Mapping[str, object]] = {
        "norfair.native": {
            "distance_function": "euclidean",
            "distance_threshold": 60.0,
            "hit_counter_max": 15,
        },
        "boxmot.bytetrack": {
            "min_conf": 0.1,
            "track_thresh": 0.45,
            "match_thresh": 0.8,
            "track_buffer": 25,
            "frame_rate": 30,
        },
        "boxmot.botsort": {
            "cmc_method": "orb",
            "track_high_thresh": 0.5,
            "track_low_thresh": 0.1,
            "new_track_thresh": 0.6,
            "match_thresh": 0.8,
            "frame_rate": 30,
        },
    }

    def __init__(
        self,
        backend_registry: TemporalAssociationBackendRegistry,
        backend_id: str,
        *,
        processor_id: str,
    ) -> None:
        normalized_processor_id = str(processor_id or "").strip()
        if not normalized_processor_id:
            raise ValueError("Motion association processor_id is required.")
        self.processor_id = normalized_processor_id
        self._registry = backend_registry
        self._backend_id = str(backend_id or "").strip()
        descriptor = self._registry.descriptor(self._backend_id)
        if self._backend_id not in self._BACKEND_DEFAULTS:
            raise ValueError(
                f"Unsupported product association backend: {self._backend_id}"
            )
        self._motion = MotionMog2Processor()
        self._session = None
        self._params: dict[str, object] = {}
        self.execution_provenance = {
            **dict(descriptor.provenance),
            "producer_id": MOTION_REGION_DETECTION_PRODUCER_ID,
            "producer_schema_version": MOG2_MOTION_REGIONS_SCHEMA_VERSION,
            "semantic_type_ref": MOTION_REGION_SEMANTIC_TYPE,
            "output_schemas": [DETECTION_OBSERVATION_SCHEMA.to_dict()],
        }

    @property
    def backend_id(self) -> str:
        return self._backend_id

    def normalize_params(
        self,
        params: Mapping[str, Any] | None,
    ) -> dict[str, object]:
        raw = dict(params or {})
        defaults = {
            **dict(self._COMMON_DEFAULTS),
            **dict(self._BACKEND_DEFAULTS[self._backend_id]),
        }
        passthrough = {
            "analysis_roi",
            "exclusion_masks",
            "_processing_scale",
        }
        unknown = tuple(
            sorted(set(raw).difference(defaults).difference(passthrough))
        )
        if unknown:
            raise ValueError(
                "Unsupported motion-association parameters: "
                + ", ".join(unknown)
            )
        normalized = {**defaults, **raw}

        normalized["history"] = _bounded_int(
            normalized["history"], "history", minimum=1, maximum=5000
        )
        normalized["var_threshold"] = _bounded_float(
            normalized["var_threshold"],
            "var_threshold",
            minimum=0.0,
            maximum=255.0,
            minimum_inclusive=False,
        )
        normalized["minimum_area"] = _bounded_float(
            normalized["minimum_area"],
            "minimum_area",
            minimum=0.0,
            maximum=1_000_000.0,
        )
        kernel = _bounded_int(
            normalized["morphology_kernel"],
            "morphology_kernel",
            minimum=1,
            maximum=31,
        )
        if kernel % 2 == 0:
            raise ValueError("morphology_kernel must be an odd integer.")
        normalized["morphology_kernel"] = kernel
        if not isinstance(normalized["detect_shadows"], bool):
            raise TypeError("detect_shadows must be a boolean.")
        normalized["reference_frames"] = _bounded_int(
            normalized["reference_frames"],
            "reference_frames",
            minimum=0,
            maximum=10_000,
        )

        if self._backend_id == "norfair.native":
            if str(normalized["distance_function"]) != "euclidean":
                raise ValueError(
                    "Product Norfair composition supports euclidean distance."
                )
            normalized["distance_threshold"] = _bounded_float(
                normalized["distance_threshold"],
                "distance_threshold",
                minimum=0.0,
                maximum=100_000.0,
                minimum_inclusive=False,
            )
            normalized["hit_counter_max"] = _bounded_int(
                normalized["hit_counter_max"],
                "hit_counter_max",
                minimum=1,
                maximum=10_000,
            )
        elif self._backend_id == "boxmot.bytetrack":
            for name in ("min_conf", "track_thresh", "match_thresh"):
                normalized[name] = _bounded_float(
                    normalized[name],
                    name,
                    minimum=0.0,
                    maximum=1.0,
                )
            for name in ("track_buffer", "frame_rate"):
                normalized[name] = _bounded_int(
                    normalized[name],
                    name,
                    minimum=1,
                    maximum=100_000,
                )
        else:
            if str(normalized["cmc_method"]) != "orb":
                raise ValueError(
                    "Product BoT-SORT composition supports ORB CMC."
                )
            for name in (
                "track_high_thresh",
                "track_low_thresh",
                "new_track_thresh",
                "match_thresh",
            ):
                normalized[name] = _bounded_float(
                    normalized[name],
                    name,
                    minimum=0.0,
                    maximum=1.0,
                )
            normalized["frame_rate"] = _bounded_int(
                normalized["frame_rate"],
                "frame_rate",
                minimum=1,
                maximum=100_000,
            )

        if "analysis_roi" in normalized:
            normalized["analysis_roi"] = _normalized_xywh(
                normalized["analysis_roi"],
                "analysis_roi",
            )
        if "exclusion_masks" in normalized:
            masks = normalized["exclusion_masks"]
            if not isinstance(masks, (list, tuple)):
                raise TypeError("exclusion_masks must be a sequence.")
            normalized["exclusion_masks"] = [
                _normalized_xywh(item, "exclusion_masks")
                for item in masks
            ]
        if "_processing_scale" in normalized:
            normalized["_processing_scale"] = _bounded_float(
                normalized["_processing_scale"],
                "_processing_scale",
                minimum=0.0,
                maximum=1.0,
                minimum_inclusive=False,
            )
        return normalized

    def open(self, context: TemporalExecutionContext) -> None:
        if self._session is not None:
            raise RuntimeError(
                "Motion-region association processor is already open."
            )
        params = self.normalize_params(context.params)
        self._params = dict(params)
        self._motion.open(
            TemporalExecutionContext(context.run_id, params)
        )
        try:
            self._session = self._registry.create(
                self._backend_id,
                params,
            )
        except Exception:
            self._motion.close("association_open_failed")
            self._params = {}
            raise

    def process(
        self,
        packet: DecodedFramePacket,
    ) -> tuple[TemporalObservation, ...]:
        if self._session is None or packet.image is None:
            raise RuntimeError(
                "Motion-region association requires an open image packet."
            )
        regions_observation, _metric_observation = self._motion.process(packet)
        raw_regions = tuple(
            regions_observation.payload.get("regions") or ()
        )
        normalized_regions = sorted(
            (_normalized_motion_region(item) for item in raw_regions),
            key=lambda item: item[0],
        )
        detections = tuple(
            Detection(
                bbox=bbox,
                confidence=confidence,
                class_id=0,
                detection_id=(
                    f"motion_{packet.sequence_number:08d}_{index:04d}"
                ),
            )
            for index, (bbox, confidence) in enumerate(
                normalized_regions,
                start=1,
            )
        )
        associated = tuple(
            self._session.process(
                DetectionFrame(
                    packet.sequence_number,
                    packet.source_frame_ref,
                    detections,
                    packet.image,
                )
            )
        )
        detection_count = len(detections)
        detection_observations = tuple(
            TemporalObservation(
                packet.sequence_number,
                packet.source_frame_ref,
                DETECTION_OBSERVATION_OUTPUT_KIND,
                {
                    **_detection_observation_contract_payload(),
                    "detection_id": item.detection_id,
                    "bbox": list(item.bbox),
                    "class_id": item.class_id,
                    "class_name": "moving_region",
                    "entity_type": MOTION_REGION_SEMANTIC_TYPE,
                    "semantic_type_ref": MOTION_REGION_SEMANTIC_TYPE,
                    "confidence": item.confidence,
                    "confidence_kind": "foreground_fill_ratio",
                    "detection_count": detection_count,
                    "producer_id": MOTION_REGION_DETECTION_PRODUCER_ID,
                    "producer_schema_version": (
                        MOG2_MOTION_REGIONS_SCHEMA_VERSION
                    ),
                },
            )
            for item in detections
        ) or (
            TemporalObservation(
                packet.sequence_number,
                packet.source_frame_ref,
                DETECTION_OBSERVATION_OUTPUT_KIND,
                {
                    **_detection_observation_contract_payload(),
                    "detection_id": "",
                    "bbox": [],
                    "class_id": 0,
                    "class_name": "moving_region",
                    "entity_type": MOTION_REGION_SEMANTIC_TYPE,
                    "semantic_type_ref": MOTION_REGION_SEMANTIC_TYPE,
                    "confidence": 0.0,
                    "confidence_kind": "foreground_fill_ratio",
                    "detection_count": 0,
                    "producer_id": MOTION_REGION_DETECTION_PRODUCER_ID,
                    "producer_schema_version": (
                        MOG2_MOTION_REGIONS_SCHEMA_VERSION
                    ),
                },
                empty=True,
            ),
        )
        backend_descriptor = self._registry.descriptor(self._backend_id)
        track_observations = tuple(
            TemporalObservation(
                item.sequence_number,
                item.source_frame_ref,
                "track_observation",
                {
                    **_track_observation_contract_payload(
                        algorithm=backend_descriptor.algorithm_id,
                    ),
                    "track_id": item.track_id,
                    "bbox": list(item.bbox),
                    "state": "tracked",
                    "confidence": item.confidence,
                    "confidence_kind": "association_backend_score",
                    "class_id": item.class_id,
                    "class_name": "moving_region",
                    "entity_type": MOTION_REGION_SEMANTIC_TYPE,
                    "semantic_type_ref": MOTION_REGION_SEMANTIC_TYPE,
                    "backend_id": item.backend_id,
                    "detection_producer_id": (
                        MOTION_REGION_DETECTION_PRODUCER_ID
                    ),
                    "source_detection_count": detection_count,
                    "keyframe": False,
                },
            )
            for item in associated
        ) or (
            TemporalObservation(
                packet.sequence_number,
                packet.source_frame_ref,
                "track_observation",
                {
                    **_track_observation_contract_payload(
                        algorithm=backend_descriptor.algorithm_id,
                    ),
                    "track_id": "",
                    "bbox": [],
                    "state": "empty",
                    "class_id": 0,
                    "class_name": "moving_region",
                    "entity_type": MOTION_REGION_SEMANTIC_TYPE,
                    "semantic_type_ref": MOTION_REGION_SEMANTIC_TYPE,
                    "backend_id": self._backend_id,
                    "detection_producer_id": (
                        MOTION_REGION_DETECTION_PRODUCER_ID
                    ),
                    "source_detection_count": detection_count,
                    "keyframe": False,
                },
                empty=True,
            ),
        )
        return (*detection_observations, *track_observations)

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()

    def reset(self, reason: str) -> None:
        if self._session is None:
            raise RuntimeError(
                "Motion-region association processor is not open."
            )
        self._session.close(f"reset:{reason}")
        self._session = self._registry.create(
            self._backend_id,
            self._params,
        )
        self._motion.reset(reason)

    def close(self, reason: str) -> None:
        try:
            if self._session is not None:
                self._session.close(reason)
        finally:
            self._session = None
            self._motion.close(reason)
            self._params = {}


def _bounded_int(
    value: object,
    name: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an integer.")
    if isinstance(value, (float, np.floating)):
        numeric = float(value)
        if not math.isfinite(numeric) or not numeric.is_integer():
            raise TypeError(f"{name} must be an integer.")
    try:
        normalized = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TypeError(f"{name} must be an integer.") from exc
    if normalized < minimum or normalized > maximum:
        raise ValueError(
            f"{name} must be within {minimum}..{maximum}."
        )
    return normalized


def _bounded_float(
    value: object,
    name: str,
    *,
    minimum: float,
    maximum: float,
    minimum_inclusive: bool = True,
) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be numeric.")
    try:
        normalized = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TypeError(f"{name} must be numeric.") from exc
    if (
        not math.isfinite(normalized)
        or normalized > maximum
        or (
            normalized < minimum
            if minimum_inclusive
            else normalized <= minimum
        )
    ):
        left = "[" if minimum_inclusive else "("
        raise ValueError(
            f"{name} must be within {left}{minimum}, {maximum}]."
        )
    return normalized


def _normalized_xywh(value: object, name: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise TypeError(f"{name} must use xywh geometry.")
    bbox = [float(item) for item in value]
    if (
        any(not math.isfinite(item) for item in bbox)
        or bbox[2] <= 0
        or bbox[3] <= 0
    ):
        raise ValueError(f"{name} must use finite positive xywh geometry.")
    return bbox


def _normalized_motion_region(
    value: object,
) -> tuple[tuple[float, float, float, float], float]:
    if not isinstance(value, Mapping):
        raise TypeError("Motion region payload must be a mapping.")
    bbox_values = _normalized_xywh(value.get("bbox"), "motion region bbox")
    bbox = tuple(bbox_values)
    try:
        area = float(value.get("area"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise TypeError("Motion region area must be numeric.") from exc
    if not math.isfinite(area) or area < 0:
        raise ValueError("Motion region area must be finite and non-negative.")
    confidence = max(0.0, min(1.0, area / (bbox[2] * bbox[3])))
    return bbox, confidence


class NorfairAssociationSession:
    backend_id = "norfair.native"

    def open(self, params: Mapping[str, Any]) -> None:
        from norfair import Tracker
        self._tracker = Tracker(
            distance_function=str(params.get("distance_function") or "euclidean"),
            distance_threshold=float(params.get("distance_threshold", 60.0)),
            initialization_delay=0,
            hit_counter_max=max(1, int(params.get("hit_counter_max", 15))),
        )

    def process(self, frame: DetectionFrame) -> tuple[AssociatedTrackObservation, ...]:
        from norfair import Detection as NorfairDetection
        detections = []
        for item in frame.detections:
            x, y, width, height = item.bbox
            detections.append(
                NorfairDetection(
                    points=np.asarray([[x, y], [x + width, y + height]], dtype=np.float32),
                    scores=np.asarray([item.confidence, item.confidence], dtype=np.float32),
                    label=item.class_id,
                    data=item,
                )
            )
        tracked = self._tracker.update(detections=detections)
        observations = []
        for item in tracked:
            estimate = np.asarray(item.estimate, dtype=float)
            x1, y1 = estimate[0]
            x2, y2 = estimate[-1]
            last = item.last_detection.data if item.last_detection is not None else None
            observations.append(
                AssociatedTrackObservation(
                    frame.sequence_number, frame.source_frame_ref, str(item.global_id),
                    (float(x1), float(y1), float(x2 - x1), float(y2 - y1)),
                    float(last.confidence if last is not None else 0.0),
                    int(item.label or 0), self.backend_id,
                )
            )
        return tuple(observations)

    def close(self, reason: str) -> None:
        del reason
        self._tracker = None


class BoxMotByteTrackSession:
    backend_id = "boxmot.bytetrack"

    def open(self, params: Mapping[str, Any]) -> None:
        from boxmot.trackers.bytetrack.bytetrack import ByteTrack
        self._tracker = ByteTrack(
            min_conf=float(params.get("min_conf", 0.1)),
            track_thresh=float(params.get("track_thresh", 0.45)),
            match_thresh=float(params.get("match_thresh", 0.8)),
            track_buffer=max(1, int(params.get("track_buffer", 25))),
            frame_rate=max(1, int(params.get("frame_rate", 30))),
        )

    def process(self, frame: DetectionFrame) -> tuple[AssociatedTrackObservation, ...]:
        if frame.image is None:
            raise ValueError("BoxMOT association requires the source frame image.")
        dets = _boxmot_detection_rows(frame)
        tracked = self._tracker.update(dets, frame.image)
        return _boxmot_track_observations(frame, tracked, self.backend_id)

    def close(self, reason: str) -> None:
        del reason
        self._tracker = None


class BoxMotBotSortSession:
    backend_id = "boxmot.botsort"

    def open(self, params: Mapping[str, Any]) -> None:
        from boxmot.trackers.botsort.botsort import BotSort
        self._tracker = BotSort(
            reid_model=None,
            with_reid=False,
            cmc_method=str(params.get("cmc_method") or "orb"),
            track_high_thresh=float(params.get("track_high_thresh", 0.5)),
            track_low_thresh=float(params.get("track_low_thresh", 0.1)),
            new_track_thresh=float(params.get("new_track_thresh", 0.6)),
            match_thresh=float(params.get("match_thresh", 0.8)),
            frame_rate=max(1, int(params.get("frame_rate", 30))),
        )

    def process(self, frame: DetectionFrame) -> tuple[AssociatedTrackObservation, ...]:
        if frame.image is None:
            raise ValueError("BoxMOT association requires the source frame image.")
        tracked = self._tracker.update(_boxmot_detection_rows(frame), frame.image)
        return _boxmot_track_observations(frame, tracked, self.backend_id)

    def close(self, reason: str) -> None:
        del reason
        self._tracker = None


def _boxmot_detection_rows(frame: DetectionFrame) -> np.ndarray:
    rows = []
    for item in frame.detections:
        x, y, width, height = item.bbox
        rows.append([x, y, x + width, y + height, item.confidence, item.class_id])
    return np.asarray(rows, dtype=np.float32).reshape((-1, 6))


def _boxmot_track_observations(frame: DetectionFrame, tracked, backend_id: str):
    return tuple(
        AssociatedTrackObservation(
            frame.sequence_number, frame.source_frame_ref, str(int(row[4])),
            (float(row[0]), float(row[1]), float(row[2] - row[0]), float(row[3] - row[1])),
            float(row[5]), int(row[6]), backend_id,
        )
        for row in np.asarray(tracked)
    )


def build_association_backend_registry() -> TemporalAssociationBackendRegistry:
    registry = TemporalAssociationBackendRegistry()
    norfair_available = util.find_spec("norfair") is not None
    boxmot_available = util.find_spec("boxmot") is not None
    registry.register(
        AssociationBackendDescriptor(
            backend_id="norfair.native",
            algorithm_id="norfair.distance_tracker",
            implementation_id="norfair.native",
            implementation_version=(metadata.version("norfair") if norfair_available else ""),
            available=norfair_available,
            unavailable_reason=("" if norfair_available else "Python package 'norfair' is not installed."),
            unavailable_code=("" if norfair_available else "backend_missing_dependency"),
            repair_action=("" if norfair_available else "install_python_package:norfair"),
        ),
        NorfairAssociationSession if norfair_available else None,
    )
    registry.register(
        AssociationBackendDescriptor(
            backend_id="boxmot.bytetrack",
            algorithm_id="bytetrack",
            implementation_id="boxmot.bytetrack",
            implementation_version=(metadata.version("boxmot") if boxmot_available else ""),
            available=boxmot_available,
            unavailable_reason=("" if boxmot_available else "Python package 'boxmot' is not installed."),
            unavailable_code=("" if boxmot_available else "backend_missing_dependency"),
            repair_action=("" if boxmot_available else "install_python_package:boxmot"),
        ),
        BoxMotByteTrackSession if boxmot_available else None,
    )
    registry.register(
        AssociationBackendDescriptor(
            backend_id="boxmot.botsort",
            algorithm_id="botsort",
            implementation_id="boxmot.botsort",
            implementation_version=(metadata.version("boxmot") if boxmot_available else ""),
            available=boxmot_available,
            unavailable_reason=("" if boxmot_available else "Python package 'boxmot' is not installed."),
            unavailable_code=("" if boxmot_available else "backend_missing_dependency"),
            repair_action=("" if boxmot_available else "install_python_package:boxmot"),
        ),
        BoxMotBotSortSession if boxmot_available else None,
    )
    return registry


__all__ = [
    "AssociatedTrackObservation", "AssociationBackendDescriptor", "AssociationBenchmarkResult", "BoxMotByteTrackSession", "BoxMotBotSortSession",
    "DETECTION_OBSERVATION_CLOCK_DOMAIN", "DETECTION_OBSERVATION_COORDINATE_SPACE",
    "DETECTION_OBSERVATION_OUTPUT_KIND", "DETECTION_OBSERVATION_SCHEMA",
    "DETECTION_OBSERVATION_SCHEMA_VERSION", "DETECTION_OBSERVATION_UNITS",
    "Detection", "DetectionFrame", "DetectionSeriesTemporalProcessor",
    "MOTION_REGION_DETECTION_PRODUCER_ID", "MOTION_REGION_SEMANTIC_TYPE",
    "MOTION_REGION_NORFAIR_PROVIDER_ID",
    "MOTION_REGION_BYTETRACK_PROVIDER_ID",
    "MOTION_REGION_BOTSORT_PROVIDER_ID",
    "MotionRegionAssociationProcessor", "NorfairAssociationSession",
    "TemporalAssociationBackendRegistry", "benchmark_association_backends", "build_association_backend_registry",
]
