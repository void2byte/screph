"""Explicit provider selection without fallback between implementations."""

from __future__ import annotations

from dataclasses import dataclass, field
import platform
import sys
from typing import Any, Callable, Mapping

from screen_selector.cv.temporal.output_schema import (
    TemporalEventContract,
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)
from screen_selector.cv.temporal.runner import TemporalProcessor
from screen_selector.cv.temporal.provider_capability import (
    TemporalProviderCapabilityContract,
    TemporalResetSemantics,
    TemporalSeedKind,
)
from screen_selector.cv.temporal.contracts import TemporalExecutionCapability
from screph_process.messages import translate


@dataclass(frozen=True, slots=True)
class TemporalProviderDescriptor:
    provider_id: str
    display_name: str
    capability: TemporalProviderCapabilityContract
    params: tuple["TemporalProviderParam", ...] = ()
    algorithm_id: str = ""
    implementation_id: str = ""
    implementation_version: str = ""
    runtime_id: str = "python"
    target: str = "cpu"
    dependency_versions: Mapping[str, str] = field(default_factory=dict)
    model_assets: tuple[Mapping[str, str], ...] = ()
    supports_live: bool = True
    presentation_support: str = "none"
    sequence_input_pattern: str = ""
    sequence_minimum_samples: int = 1
    sequence_pair_delta: int = 1
    sequence_look_behind: int = 0
    sequence_look_ahead: int = 0
    sequence_anchor_role: str = "sample"
    sequence_boundary_policy: str = "require_complete"
    sequence_profile_ids: tuple[str, ...] = ()
    sequence_default_execution_supported: bool = False
    sequence_default_execution_issue_codes: tuple[str, ...] = ()
    model_adapter_id: str = ""
    model_ids: tuple[str, ...] = ()
    runtime_component_id: str = ""

    def __post_init__(self) -> None:
        if not isinstance(
            self.capability,
            TemporalProviderCapabilityContract,
        ):
            raise TypeError(
                "Temporal provider requires a typed capability contract."
            )
        default_execution_issues = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in (self.sequence_default_execution_issue_codes or ())
                if str(item or "").strip()
            )
        )
        if (
            self.sequence_default_execution_supported
            and default_execution_issues
        ):
            raise ValueError(
                "A default-executable temporal provider cannot declare "
                "default execution issues."
            )
        if self.sequence_default_execution_supported and self.requires_seed_bbox:
            raise ValueError(
                "A seed-bound temporal provider cannot declare default "
                "Sequence execution."
            )
        object.__setattr__(
            self,
            "sequence_default_execution_issue_codes",
            default_execution_issues,
        )

    def provenance(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "algorithm_id": self.algorithm_id or self.provider_id,
            "implementation_id": self.implementation_id or self.provider_id,
            "implementation_version": self.implementation_version,
            "runtime_id": self.runtime_id,
            "runtime_version": platform.python_version(),
            "target": self.target,
            "dependency_versions": dict(self.dependency_versions or {}),
            "model_assets": [dict(item) for item in self.model_assets],
            "model_adapter_id": self.model_adapter_id,
            "runtime_component_id": self.runtime_component_id,
            "presentation_support": self.presentation_support,
            "sequence_input_pattern": self.sequence_input_pattern,
            "sequence_minimum_samples": self.sequence_minimum_samples,
            "sequence_pair_delta": self.sequence_pair_delta,
            "sequence_look_behind": self.sequence_look_behind,
            "sequence_look_ahead": self.sequence_look_ahead,
            "sequence_anchor_role": self.sequence_anchor_role,
            "sequence_boundary_policy": self.sequence_boundary_policy,
            "sequence_default_execution_supported": (
                self.sequence_default_execution_supported
            ),
            "sequence_default_execution_issue_codes": (
                self.sequence_default_execution_issue_codes
            ),
            "output_schemas": [item.to_dict() for item in self.output_schemas],
            "provider_capability": self.capability.to_dict(),
        }

    @property
    def output_kinds(self) -> tuple[str, ...]:
        return self.capability.output_kinds

    @property
    def output_schemas(self) -> tuple[TemporalOutputSchema, ...]:
        return self.capability.output_schemas

    @property
    def available(self) -> bool:
        return self.capability.ready

    @property
    def unavailable_reason(self) -> str:
        return self.capability.message

    @property
    def unavailable_code(self) -> str:
        return self.capability.issue_code

    @property
    def repair_action(self) -> str:
        return self.capability.repair_action

    @property
    def requires_seed_bbox(self) -> bool:
        return self.capability.requires_seed_bbox

    @property
    def method_id(self) -> str:
        return self.capability.method_id


@dataclass(frozen=True, slots=True)
class TemporalProviderParam:
    name: str
    label: str
    kind: str
    default: Any
    min_value: float | int | None = None
    max_value: float | int | None = None
    step: float | int = 1
    value_rule: str = ""
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()


class TemporalProviderRegistry:
    def __init__(self) -> None:
        self._descriptors: dict[str, TemporalProviderDescriptor] = {}
        self._factories: dict[str, Callable[[], TemporalProcessor]] = {}

    def register(
        self,
        descriptor: TemporalProviderDescriptor,
        factory: Callable[[], TemporalProcessor] | None,
    ) -> None:
        provider_id = descriptor.provider_id.strip()
        if not provider_id:
            raise ValueError("Temporal provider_id must not be empty.")
        if provider_id in self._descriptors:
            raise ValueError(f"Duplicate temporal provider: {provider_id}")
        if descriptor.available and factory is None:
            raise ValueError(f"Available provider requires a factory: {provider_id}")
        self._descriptors[provider_id] = descriptor
        if factory is not None:
            self._factories[provider_id] = factory

    def descriptors(self) -> tuple[TemporalProviderDescriptor, ...]:
        return tuple(self._descriptors.values())

    def descriptor(self, provider_id: str) -> TemporalProviderDescriptor:
        normalized = str(provider_id or "").strip()
        descriptor = self._descriptors.get(normalized)
        if descriptor is None:
            raise LookupError(f"Unknown temporal provider: {normalized}")
        return descriptor

    def create(self, provider_id: str) -> TemporalProcessor:
        descriptor = self._descriptors.get(provider_id)
        if descriptor is None:
            raise LookupError(f"Unknown temporal provider: {provider_id}")
        if not descriptor.available:
            raise TemporalProviderUnavailableError(
                provider_id,
                descriptor.unavailable_code,
                descriptor.unavailable_reason or "no reason reported",
                descriptor.repair_action,
            )
        factory = self._factories.get(provider_id)
        if factory is None:
            raise RuntimeError(f"Temporal provider factory is missing: {provider_id}")
        processor = factory()
        if (
            getattr(processor, "temporal_capability", None)
            is not descriptor.capability.execution_capability
        ):
            raise RuntimeError(
                "Temporal provider processor/capability mismatch: "
                f"{provider_id}"
            )
        setattr(processor, "execution_provenance", descriptor.provenance())
        return processor

    def normalize_params(
        self,
        provider_id: str,
        params: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """Apply the exact processor-owned parameter contract before submit."""

        processor = self.create(str(provider_id or "").strip())
        normalizer = getattr(processor, "normalize_params", None)
        return (
            dict(normalizer(dict(params or {})))
            if callable(normalizer)
            else dict(params or {})
        )

    def resolve_output_schema(
        self,
        provider_id: str,
        output_kind: str,
    ) -> TemporalOutputSchema | None:
        """Resolve an exact declared provider/output schema."""

        descriptor = self._descriptors.get(str(provider_id or "").strip())
        if descriptor is None:
            return None
        normalized_kind = str(output_kind or "").strip()
        return next(
            (
                item
                for item in descriptor.output_schemas
                if item.output_kind == normalized_kind
            ),
            None,
        )


def build_default_temporal_provider_registry(*, sequence_model_environment=None) -> TemporalProviderRegistry:
    from importlib import metadata as package_metadata, util as import_util
    import cv2
    from screen_selector.cv.temporal.processors.motion import (
        MOG2_MOTION_CLOCK_DOMAIN,
        MOG2_MOTION_METRIC_COORDINATE_SPACE,
        MOG2_MOTION_METRIC_OUTPUT_KIND,
        MOG2_MOTION_METRIC_SCHEMA_VERSION,
        MOG2_MOTION_METRIC_UNITS,
        MOG2_MOTION_REGIONS_COORDINATE_SPACE,
        MOG2_MOTION_REGIONS_OUTPUT_KIND,
        MOG2_MOTION_REGIONS_SCHEMA_VERSION,
        MOG2_MOTION_REGIONS_UNITS,
        MotionMog2Processor,
    )
    from screen_selector.cv.temporal.processors.tracker_mil import (
        TrackerMilProcessor,
    )
    from screen_selector.cv.temporal.processors.activity_event import (
        ACTIVITY_EVENT_CLOCK_DOMAIN,
        ACTIVITY_EVENT_COORDINATE_SPACE,
        ACTIVITY_EVENT_OUTPUT_KIND,
        ACTIVITY_EVENT_SCHEMA_VERSION,
        ACTIVITY_EVENT_UNITS,
        ActivityEventProcessor,
    )
    from screen_selector.cv.temporal.processors.optical_flow import (
        FarnebackOpticalFlowProcessor,
    )
    from screen_selector.cv.temporal.processors.scene_boundary import (
        NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION,
        NATIVE_SCENE_BOUNDARY_UNITS,
        NativeSceneDifferenceProcessor,
        PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION,
        PYSCENEDETECT_BOUNDARY_UNITS,
        PySceneDetectContentProcessor,
        SCENE_BOUNDARY_CLOCK_DOMAIN,
        SCENE_BOUNDARY_COORDINATE_SPACE,
        SCENE_BOUNDARY_OUTPUT_KIND,
        pyscenedetect_availability,
    )
    from screen_selector.cv.temporal.processors.tracker_opencv import (
        TrackerCsrtProcessor, TrackerKcfProcessor, opencv_tracker_factory,
    )
    from screen_selector.cv.temporal.association import (
        DETECTION_OBSERVATION_OUTPUT_KIND,
        DETECTION_OBSERVATION_SCHEMA,
        MOTION_REGION_BOTSORT_PROVIDER_ID,
        MOTION_REGION_BYTETRACK_PROVIDER_ID,
        MOTION_REGION_NORFAIR_PROVIDER_ID,
        MotionRegionAssociationProcessor,
        build_association_backend_registry,
    )

    def scene_boundary_output_schema(
        schema_version: str,
        units: Mapping[str, str],
    ) -> TemporalOutputSchema:
        return TemporalOutputSchema(
            output_kind=SCENE_BOUNDARY_OUTPUT_KIND,
            schema_version=schema_version,
            alignment=TemporalOutputAlignment.FRAME,
            presentation_kinds=(
                TemporalPresentationKind.TABLE,
                TemporalPresentationKind.PLOT,
            ),
            preferred_presentation=TemporalPresentationKind.PLOT,
            coordinate_space=SCENE_BOUNDARY_COORDINATE_SPACE,
            clock_domain=SCENE_BOUNDARY_CLOCK_DOMAIN,
            fields=(
                TemporalOutputField(
                    "score",
                    "Boundary score",
                    TemporalValueKind.FLOAT,
                    unit=units["score"],
                    plottable=True,
                ),
                TemporalOutputField(
                    "boundary",
                    "Boundary",
                    TemporalValueKind.BOOLEAN,
                ),
                TemporalOutputField(
                    "algorithm",
                    "Algorithm",
                    TemporalValueKind.TEXT,
                ),
            ),
        )

    motion_metric_output_schema = TemporalOutputSchema(
        output_kind=MOG2_MOTION_METRIC_OUTPUT_KIND,
        schema_version=MOG2_MOTION_METRIC_SCHEMA_VERSION,
        alignment=TemporalOutputAlignment.FRAME,
        presentation_kinds=(
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.PLOT,
        ),
        preferred_presentation=TemporalPresentationKind.PLOT,
        coordinate_space=MOG2_MOTION_METRIC_COORDINATE_SPACE,
        clock_domain=MOG2_MOTION_CLOCK_DOMAIN,
        fields=(
            TemporalOutputField(
                "motion_ratio",
                "Motion ratio",
                TemporalValueKind.FLOAT,
                unit=MOG2_MOTION_METRIC_UNITS["motion_ratio"],
                plottable=True,
            ),
            TemporalOutputField(
                "moving_pixels",
                "Moving pixels",
                TemporalValueKind.INTEGER,
                unit=MOG2_MOTION_METRIC_UNITS["moving_pixels"],
            ),
            TemporalOutputField(
                "warmup",
                "Warmup",
                TemporalValueKind.BOOLEAN,
            ),
            TemporalOutputField(
                "reference_frames",
                "Reference frames",
                TemporalValueKind.INTEGER,
                unit=MOG2_MOTION_METRIC_UNITS["reference_frames"],
            ),
        ),
    )
    motion_regions_output_schema = TemporalOutputSchema(
        output_kind=MOG2_MOTION_REGIONS_OUTPUT_KIND,
        schema_version=MOG2_MOTION_REGIONS_SCHEMA_VERSION,
        alignment=TemporalOutputAlignment.FRAME,
        presentation_kinds=(
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.CANVAS,
        ),
        preferred_presentation=TemporalPresentationKind.TABLE,
        coordinate_space=MOG2_MOTION_REGIONS_COORDINATE_SPACE,
        clock_domain=MOG2_MOTION_CLOCK_DOMAIN,
        fields=(
            TemporalOutputField(
                "region_count",
                "Regions",
                TemporalValueKind.INTEGER,
                unit=MOG2_MOTION_REGIONS_UNITS["region_count"],
            ),
            TemporalOutputField(
                "warmup",
                "Warmup",
                TemporalValueKind.BOOLEAN,
            ),
            TemporalOutputField(
                "reference_frames",
                "Reference frames",
                TemporalValueKind.INTEGER,
                unit=MOG2_MOTION_REGIONS_UNITS["reference_frames"],
            ),
        ),
    )
    from .sequence_models import sequence_model_output_schemas
    track_observation_output_schema = sequence_model_output_schemas("tracks")[0]

    def capability(
        method_id: str,
        output_schemas: tuple[TemporalOutputSchema, ...],
        *,
        seeds: tuple[TemporalSeedKind, ...] = (),
        graph_outputs: tuple[tuple[str, tuple[str, ...]], ...] = (),
        reset_supported: bool = True,
        live_supported: bool = True,
        ready: bool = True,
        issue_code: str = "",
        message: str = "",
        repair_action: str = "",
    ) -> TemporalProviderCapabilityContract:
        return TemporalProviderCapabilityContract(
            method_id=method_id,
            execution_capability=(
                TemporalExecutionCapability.STATEFUL_SEQUENCE
            ),
            reset_semantics=(
                TemporalResetSemantics.RESET_STATE
                if reset_supported
                else TemporalResetSemantics.FAIL_ON_GAP
            ),
            supported_gap_policies=(
                ("reset", "fail", "explicit_gap")
                if reset_supported
                else ("fail",)
            ),
            supported_directions=("forward", "backward"),
            supported_scopes=(
                (
                    "offline_range",
                    "offline_clip",
                    "offline_timeline",
                    "window_preview",
                    "live",
                )
                if live_supported
                else (
                    "offline_range",
                    "offline_clip",
                    "offline_timeline",
                    "window_preview",
                )
            ),
            output_schemas=output_schemas,
            required_seed_kinds=seeds,
            graph_outputs=graph_outputs,
            ready=ready,
            issue_code=issue_code,
            message=message,
            repair_action=repair_action,
        )
    association_registry = build_association_backend_registry()
    association_provider_specs = (
        (
            MOTION_REGION_NORFAIR_PROVIDER_ID,
            "norfair.native",
            "Moving regions → Norfair",
            (
                TemporalProviderParam(
                    "distance_threshold",
                    "Association distance",
                    "float",
                    60.0,
                    0.01,
                    100_000.0,
                    1.0,
                ),
                TemporalProviderParam(
                    "hit_counter_max",
                    "Track memory",
                    "int",
                    15,
                    1,
                    10_000,
                    1,
                ),
            ),
        ),
        (
            MOTION_REGION_BYTETRACK_PROVIDER_ID,
            "boxmot.bytetrack",
            "Moving regions → ByteTrack",
            (
                TemporalProviderParam(
                    "min_conf",
                    "Minimum confidence",
                    "float",
                    0.1,
                    0.0,
                    1.0,
                    0.01,
                ),
                TemporalProviderParam(
                    "track_thresh",
                    "Track threshold",
                    "float",
                    0.45,
                    0.0,
                    1.0,
                    0.01,
                ),
                TemporalProviderParam(
                    "match_thresh",
                    "Match threshold",
                    "float",
                    0.8,
                    0.0,
                    1.0,
                    0.01,
                ),
                TemporalProviderParam(
                    "track_buffer",
                    "Track buffer",
                    "int",
                    25,
                    1,
                    100_000,
                    1,
                ),
            ),
        ),
        (
            MOTION_REGION_BOTSORT_PROVIDER_ID,
            "boxmot.botsort",
            "Moving regions → BoT-SORT",
            (
                TemporalProviderParam(
                    "track_high_thresh",
                    "High threshold",
                    "float",
                    0.5,
                    0.0,
                    1.0,
                    0.01,
                ),
                TemporalProviderParam(
                    "track_low_thresh",
                    "Low threshold",
                    "float",
                    0.1,
                    0.0,
                    1.0,
                    0.01,
                ),
                TemporalProviderParam(
                    "new_track_thresh",
                    "New track threshold",
                    "float",
                    0.6,
                    0.0,
                    1.0,
                    0.01,
                ),
                TemporalProviderParam(
                    "match_thresh",
                    "Match threshold",
                    "float",
                    0.8,
                    0.0,
                    1.0,
                    0.01,
                ),
            ),
        ),
    )
    motion_detection_params = (
        TemporalProviderParam(
            "history",
            "Background history",
            "int",
            120,
            1,
            5000,
            1,
        ),
        TemporalProviderParam(
            "var_threshold",
            "Motion threshold",
            "float",
            16.0,
            0.01,
            255.0,
            0.5,
        ),
        TemporalProviderParam(
            "minimum_area",
            "Minimum region area",
            "float",
            25.0,
            0.0,
            1_000_000.0,
            1.0,
        ),
        TemporalProviderParam(
            "morphology_kernel",
            "Morphology kernel",
            "int",
            3,
            1,
            31,
            2,
            "odd_int",
        ),
        TemporalProviderParam(
            "detect_shadows",
            "Detect shadows",
            "bool",
            False,
        ),
        TemporalProviderParam(
            "reference_frames",
            "Warmup frames",
            "int",
            1,
            0,
            10_000,
            1,
        ),
    )

    registry = TemporalProviderRegistry()
    registry.register(
        TemporalProviderDescriptor(
            provider_id=MotionMog2Processor.processor_id,
            display_name="OpenCV MOG2 Motion",
            capability=capability(
                "detect_motion",
                (
                    motion_metric_output_schema,
                    motion_regions_output_schema,
                ),
                graph_outputs=(("temporal_motion_detector", (MOG2_MOTION_METRIC_OUTPUT_KIND, MOG2_MOTION_REGIONS_OUTPUT_KIND)),),
            ),
            params=(
                TemporalProviderParam("history", "История фона", "int", 120, 1, 5000, 1),
                TemporalProviderParam(
                    "var_threshold", "Порог вариации", "float", 16.0, 0.1, 255.0, 0.5
                ),
                TemporalProviderParam(
                    "minimum_area", "Минимальная площадь", "float", 25.0, 0.0, 1_000_000.0, 1.0
                ),
                TemporalProviderParam(
                    "morphology_kernel", "Ядро морфологии", "int", 3, 1, 31, 2, "odd_int"
                ),
                TemporalProviderParam("detect_shadows", "Определять тени", "bool", False),
                TemporalProviderParam("reference_frames", translate(
                    "CVMessages",
                    "Кадры обучения фона",
                ), "int", 0, 0, 10000, 1),
            ),
            algorithm_id="opencv.mog2",
            implementation_id="screph.opencv.motion_mog2",
            implementation_version="1",
            dependency_versions={"opencv": cv2.__version__, "python": sys.version.split()[0]},
            presentation_support="plot",
            sequence_input_pattern="stateful_stream",
            sequence_minimum_samples=1,
            sequence_anchor_role="sample",
            sequence_boundary_policy="require_complete",
            sequence_default_execution_supported=True,
        ),
        MotionMog2Processor,
    )
    tracker_factory = getattr(cv2, "TrackerMIL_create", None)
    tracker_available = callable(tracker_factory)
    registry.register(
        TemporalProviderDescriptor(
            provider_id=TrackerMilProcessor.processor_id,
            display_name="OpenCV MIL Tracker",
            capability=capability(
                "track_single_bbox",
                (track_observation_output_schema,),
                graph_outputs=(("temporal_tracker", ("track_observation",)),),
                seeds=(TemporalSeedKind.BBOX,),
                reset_supported=False,
                ready=tracker_available,
                issue_code=("" if tracker_available else "backend_missing_dependency"),
                message=("" if tracker_available else "OpenCV TrackerMIL is unavailable"),
            ),
            algorithm_id="opencv.mil",
            implementation_id="screph.opencv.tracker_mil",
            implementation_version="1",
            dependency_versions={"opencv": cv2.__version__, "python": sys.version.split()[0]},
            presentation_support="table",
            sequence_input_pattern="stateful_stream",
            sequence_minimum_samples=1,
            sequence_anchor_role="sample",
            sequence_boundary_policy="require_complete",
        ),
        TrackerMilProcessor if tracker_available else None,
    )
    for tracker_class, algorithm in (
        (TrackerCsrtProcessor, "CSRT"), (TrackerKcfProcessor, "KCF")
    ):
        available = opencv_tracker_factory(algorithm) is not None
        registry.register(
            TemporalProviderDescriptor(
                provider_id=tracker_class.processor_id,
                display_name=f"OpenCV {algorithm} Tracker",
                capability=capability(
                    "track_single_bbox",
                    (track_observation_output_schema,),
                    graph_outputs=(("temporal_tracker", ("track_observation",)),),
                    seeds=(TemporalSeedKind.BBOX,),
                    reset_supported=False,
                    ready=available,
                    issue_code=("" if available else "backend_missing_dependency"),
                    message=(
                        ""
                        if available
                        else f"OpenCV {algorithm} requires an isolated opencv-contrib-python runtime profile."
                    ),
                    repair_action=(
                        "" if available else "install_runtime_profile:opencv-contrib-tracking"
                    ),
                ),
                algorithm_id=f"opencv.{algorithm.lower()}",
                implementation_id=f"screph.opencv.tracker_{algorithm.lower()}",
                implementation_version="1",
                dependency_versions={"opencv": cv2.__version__, "python": sys.version.split()[0]},
                presentation_support="table",
                sequence_input_pattern="stateful_stream",
                sequence_minimum_samples=1,
                sequence_anchor_role="sample",
                sequence_boundary_policy="require_complete",
            ),
            tracker_class if available else None,
        )
    for (
        provider_id,
        backend_id,
        display_name,
        backend_params,
    ) in association_provider_specs:
        backend = association_registry.descriptor(backend_id)
        registry.register(
            TemporalProviderDescriptor(
                provider_id=provider_id,
                display_name=display_name,
                capability=capability(
                    "associate_detections",
                    (
                        DETECTION_OBSERVATION_SCHEMA,
                        track_observation_output_schema,
                    ),
                    graph_outputs=(("temporal_tracker", ("track_observation",)),
                                   ("temporal_motion_detector", (DETECTION_OBSERVATION_SCHEMA.output_kind,))),
                    ready=backend.available,
                    issue_code=(
                        "" if backend.available else backend.unavailable_code
                    ),
                    message=(
                        "" if backend.available else backend.unavailable_reason
                    ),
                    repair_action=(
                        "" if backend.available else backend.repair_action
                    ),
                ),
                params=(*motion_detection_params, *backend_params),
                algorithm_id=backend.algorithm_id,
                implementation_id=(
                    "screph.opencv.motion_mog2_to_"
                    + backend.implementation_id
                ),
                implementation_version="1",
                dependency_versions={
                    "opencv": cv2.__version__,
                    backend.implementation_id: (
                        backend.implementation_version
                    ),
                    "python": sys.version.split()[0],
                },
                presentation_support="table",
                sequence_input_pattern="stateful_stream",
                sequence_minimum_samples=2,
                sequence_anchor_role="sample",
                sequence_boundary_policy="require_complete",
                sequence_profile_ids=(
                    "sequences.general",
                    "tracking.general_object_2d",
                ),
                sequence_default_execution_supported=True,
            ),
            (
                lambda backend_id=backend_id, provider_id=provider_id: (
                    MotionRegionAssociationProcessor(
                        association_registry,
                        backend_id,
                        processor_id=provider_id,
                    )
                )
            )
            if backend.available
            else None,
        )
    registry.register(
        TemporalProviderDescriptor(
            provider_id=FarnebackOpticalFlowProcessor.processor_id,
            display_name="OpenCV Farneback Optical Flow",
            params=(
                TemporalProviderParam("pyr_scale", "Масштаб пирамиды", "float", 0.5, 0.1, 0.9, 0.05),
                TemporalProviderParam("levels", "Уровни пирамиды", "int", 3, 1, 8, 1),
                TemporalProviderParam("window_size", "Размер окна", "int", 15, 3, 51, 2, "odd_int"),
                TemporalProviderParam("iterations", "Итерации", "int", 3, 1, 10, 1),
                TemporalProviderParam("poly_n", "Размер полинома", "int", 5, 5, 7, 2, "odd_int"),
                TemporalProviderParam("poly_sigma", "Сигма полинома", "float", 1.2, 0.1, 3.0, 0.1),
                TemporalProviderParam("magnitude_threshold", "Порог потока", "float", 0.5, 0.0, 50.0, 0.1),
                TemporalProviderParam("grid_step", "Шаг сетки векторов", "int", 32, 4, 256, 1),
                TemporalProviderParam("max_vectors", "Максимум векторов", "int", 256, 0, 4096, 1),
            ),
            algorithm_id="opencv.farneback",
            implementation_id="screph.opencv.optical_flow_farneback",
            implementation_version="1",
            dependency_versions={"opencv": cv2.__version__, "python": sys.version.split()[0]},
            sequence_input_pattern="frame_pair",
            sequence_minimum_samples=2,
            sequence_pair_delta=1,
            sequence_anchor_role="target",
            sequence_boundary_policy="require_complete",
            sequence_default_execution_supported=True,
            capability=capability(
                "estimate_optical_flow",
                (
                    sequence_model_output_schemas("flow")[0],
                ),
                graph_outputs=(("temporal_motion_detector", ("optical_flow_metric",)),),
            ),
        ),
        FarnebackOpticalFlowProcessor,
    )
    registry.register(
        TemporalProviderDescriptor(
            provider_id=ActivityEventProcessor.processor_id,
            display_name="OpenCV Activity Events",
            params=(
                TemporalProviderParam("pixel_threshold", "Порог пикселя", "int", 20, 1, 255, 1),
                TemporalProviderParam("active_ratio", "Доля активности", "float", 0.01, 0.0, 1.0, 0.005),
                TemporalProviderParam("minimum_frames", "Минимум кадров", "int", 2, 1, 120, 1),
            ),
            algorithm_id="native.frame_difference_event",
            implementation_id="screph.native.activity_event",
            implementation_version="1",
            dependency_versions={"opencv": cv2.__version__, "python": sys.version.split()[0]},
            presentation_support="table",
            sequence_input_pattern="sliding_window",
            sequence_minimum_samples=1,
            sequence_look_behind=15,
            sequence_look_ahead=15,
            sequence_anchor_role="center",
            sequence_boundary_policy="clip",
            sequence_default_execution_supported=True,
            capability=capability(
                "detect_activity_events",
                (
                TemporalOutputSchema(
                    output_kind=ACTIVITY_EVENT_OUTPUT_KIND,
                    schema_version=ACTIVITY_EVENT_SCHEMA_VERSION,
                    alignment=TemporalOutputAlignment.SEGMENT,
                    presentation_kinds=(
                        TemporalPresentationKind.TABLE,
                    ),
                    preferred_presentation=(
                        TemporalPresentationKind.TABLE
                    ),
                    coordinate_space=ACTIVITY_EVENT_COORDINATE_SPACE,
                    clock_domain=ACTIVITY_EVENT_CLOCK_DOMAIN,
                    fields=(
                        TemporalOutputField(
                            "event_id",
                            "Event",
                            TemporalValueKind.TEXT,
                            role="event_id",
                        ),
                        TemporalOutputField(
                            "event_type",
                            "Type",
                            TemporalValueKind.TEXT,
                            role="event_type",
                        ),
                        TemporalOutputField(
                            "state",
                            "State",
                            TemporalValueKind.TEXT,
                            role="event_state",
                        ),
                        TemporalOutputField(
                            "activity_ratio",
                            "Activity",
                            TemporalValueKind.FLOAT,
                            unit=ACTIVITY_EVENT_UNITS["activity_ratio"],
                            role="event_value",
                        ),
                    ),
                    event=TemporalEventContract(
                        event_id_path="event_id",
                        event_type_path="event_type",
                        state_path="state",
                    ),
                ),
                ),
            ),
        ),
        ActivityEventProcessor,
    )
    registry.register(
        TemporalProviderDescriptor(
            provider_id=NativeSceneDifferenceProcessor.processor_id,
            display_name="Native Scene Difference",
            params=(
                TemporalProviderParam("threshold", "Порог смены сцены", "float", 0.35, 0.0, 1.0, 0.01),
                TemporalProviderParam("minimum_gap", "Минимальный интервал сцен", "int", 8, 1, 10000, 1),
            ),
            algorithm_id="native.scene_difference",
            implementation_id="screph.native.scene_difference",
            implementation_version="1",
            dependency_versions={"opencv": cv2.__version__, "python": sys.version.split()[0]},
            presentation_support="plot",
            sequence_input_pattern="stateful_stream",
            sequence_minimum_samples=1,
            sequence_anchor_role="sample",
            sequence_boundary_policy="require_complete",
            sequence_default_execution_supported=True,
            capability=capability(
                "detect_scene_boundaries",
                (
                scene_boundary_output_schema(
                    NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION,
                    NATIVE_SCENE_BOUNDARY_UNITS,
                ),
                ),
            ),
        ),
        NativeSceneDifferenceProcessor,
    )
    scene_available, scene_version, scene_reason = pyscenedetect_availability()
    registry.register(
        TemporalProviderDescriptor(
            provider_id=PySceneDetectContentProcessor.processor_id,
            display_name="PySceneDetect Content",
            params=(
                TemporalProviderParam("threshold", "Порог смены сцены", "float", 27.0, 0.1, 255.0, 0.5),
                TemporalProviderParam("minimum_gap", "Минимальный интервал сцен", "int", 15, 1, 10000, 1),
                TemporalProviderParam("fps", "FPS анализа", "float", 30.0, 0.1, 1000.0, 0.1),
            ),
            algorithm_id="pyscenedetect.content",
            implementation_id="pyscenedetect.native",
            implementation_version=scene_version,
            dependency_versions={"scenedetect": scene_version, "python": sys.version.split()[0]},
            presentation_support="plot",
            sequence_input_pattern="stateful_stream",
            sequence_minimum_samples=1,
            sequence_anchor_role="sample",
            sequence_boundary_policy="require_complete",
            sequence_default_execution_supported=True,
            capability=capability(
                "detect_scene_boundaries",
                (
                scene_boundary_output_schema(
                    PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION,
                    PYSCENEDETECT_BOUNDARY_UNITS,
                ),
                ),
                ready=scene_available,
                issue_code=("" if scene_available else "backend_missing_dependency"),
                message=("" if scene_available else scene_reason),
                repair_action=(
                    "" if scene_available else "install_runtime_profile:pyscenedetect"
                ),
            ),
        ),
        PySceneDetectContentProcessor if scene_available else None,
    )
    from .sequence_models import register_sequence_model_providers
    register_sequence_model_providers(registry, environment=sequence_model_environment)
    return registry


class TemporalProviderUnavailableError(RuntimeError):
    def __init__(self, provider_id: str, code: str, reason: str, repair_action: str = "") -> None:
        self.provider_id = provider_id
        self.code = code
        self.reason = reason
        self.repair_action = repair_action
        super().__init__(
            f"Temporal provider {provider_id!r} is unavailable [{code}]: {reason}"
            + (f"; repair={repair_action}" if repair_action else "")
        )


__all__ = [
    "TemporalProviderDescriptor",
    "TemporalProviderRegistry",
    "TemporalProviderParam",
    "TemporalProviderUnavailableError",
    "build_default_temporal_provider_registry",
]
