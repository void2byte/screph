"""Finite extension point for model-backed sequence operations.

Each contribution declares parameters, models, input semantics and typed
outputs. The common host handles execution, publication and UI generation.
"""
from __future__ import annotations

from dataclasses import dataclass

from runtime.ml.sequence_environment import SequenceModelEnvironment
from screen_selector.cv.temporal.contracts import TemporalExecutionCapability
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment, TemporalOutputField, TemporalOutputSchema,
    TemporalPresentationKind, TemporalValueKind,
)
from screen_selector.cv.temporal.provider_capability import (
    TemporalProviderCapabilityContract, TemporalResetSemantics, TemporalSeedKind,
)
from vision.sequence_models.assets import sequence_model_assets
from .registry import TemporalProviderDescriptor, TemporalProviderParam
from screph_process.messages import QT_TRANSLATE_NOOP


@dataclass(frozen=True, slots=True)
class SequenceModelProvider:
    provider_id: str
    display_name: str
    adapter_id: str
    method_id: str
    output_family: str
    params: tuple[TemporalProviderParam, ...] = ()

    def __post_init__(self):
        if self.output_family not in {"tracks", "flow", "mask"}:
            raise ValueError("Unsupported sequence model output family")
        if not sequence_model_assets(self.adapter_id):
            raise ValueError("A sequence model contribution requires pinned compatible assets")


_TRACK_PARAMS = (
    TemporalProviderParam("confidence", QT_TRANSLATE_NOOP("VideoCvWorkspace", "Порог детектора"), "float", 0.1, 0.001, 1.0, 0.01),
    TemporalProviderParam("iou", QT_TRANSLATE_NOOP("VideoCvWorkspace", "Порог NMS"), "float", 0.7, 0.0, 1.0, 0.01),
    TemporalProviderParam("image_size", QT_TRANSLATE_NOOP("VideoCvWorkspace", "Размер входа модели"), "int", 640, 128, 2048, 32),
    TemporalProviderParam("max_detections", QT_TRANSLATE_NOOP(
        "VideoCvWorkspace",
        "Максимум объектов",
    ), "int", 300, 1, 1000),
    TemporalProviderParam("track_high_thresh", QT_TRANSLATE_NOOP(
        "VideoCvWorkspace",
        "Порог первого сопоставления",
    ), "float", 0.25, 0.0, 1.0, 0.01),
    TemporalProviderParam("track_low_thresh", QT_TRANSLATE_NOOP(
        "VideoCvWorkspace",
        "Порог второго сопоставления",
    ), "float", 0.1, 0.0, 1.0, 0.01),
    TemporalProviderParam("new_track_thresh", QT_TRANSLATE_NOOP(
        "VideoCvWorkspace",
        "Порог нового трека",
    ), "float", 0.25, 0.0, 1.0, 0.01),
    TemporalProviderParam("track_buffer", QT_TRANSLATE_NOOP(
        "VideoCvWorkspace",
        "Хранить потерянные треки, кадров",
    ), "int", 30, 1, 1000),
    TemporalProviderParam("match_thresh", QT_TRANSLATE_NOOP(
        "VideoCvWorkspace",
        "Порог сопоставления",
    ), "float", 0.8, 0.0, 1.0, 0.01),
    TemporalProviderParam("frame_rate", QT_TRANSLATE_NOOP(
        "VideoCvWorkspace",
        "Частота выбранных кадров",
    ), "int", 30, 1, 240),
)
_FLOW_PARAMS = (
    TemporalProviderParam("num_flow_updates", QT_TRANSLATE_NOOP("VideoCvWorkspace", "Итерации RAFT"), "int", 12, 1, 32),
    TemporalProviderParam("grid_step", QT_TRANSLATE_NOOP("VideoCvWorkspace", "Шаг векторов"), "int", 24, 1, 1024),
    TemporalProviderParam("max_vectors", QT_TRANSLATE_NOOP("VideoCvWorkspace", "Максимум векторов"), "int", 400, 0, 10000),
)
POPULAR_SEQUENCE_PROVIDERS = (
    SequenceModelProvider("ultralytics.yolo_bytetrack.v1", "YOLO11 + ByteTrack",
                          "ultralytics.bytetrack", "track_objects", "tracks", _TRACK_PARAMS),
    SequenceModelProvider("ultralytics.yolo_botsort.v1", "YOLO11 + BoT-SORT",
                          "ultralytics.botsort", "track_objects", "tracks", _TRACK_PARAMS),
    SequenceModelProvider("torchvision.raft_small.v1", "RAFT Small",
                          "torchvision.raft_small", "optical_flow", "flow", _FLOW_PARAMS),
    SequenceModelProvider("torchvision.raft_large.v1", "RAFT Large",
                          "torchvision.raft_large", "optical_flow", "flow", _FLOW_PARAMS),
    SequenceModelProvider("meta.sam2_worker.v1", "SAM 2.1 · Video Segmentation",
                          "meta.sam2", "propagate_prompt_mask", "mask"),
)


def _field(name, label, kind, unit="", role="value", required=True, plottable=False):
    return TemporalOutputField(name, label, kind, unit=unit, role=role, required=required, plottable=plottable)


def sequence_model_output_schemas(family):
    F, I, T, B = (TemporalValueKind.FLOAT, TemporalValueKind.INTEGER,
                  TemporalValueKind.TEXT, TemporalValueKind.BOOLEAN)
    if family == "tracks":
        kinds = (("track_observation", "screph.temporal.track_observation.bbox.v1", (
            _field("track_id", "Track", T, role="entity_id"),
            _field("state", "State", T, role="state"),
            _field("confidence", "Confidence", F, "ratio", "confidence", required=False),
            _field("update_ok", "Tracker update succeeded", B, required=False),
            _field("confidence_kind", "Score source", T, required=False),
            _field("keyframe", "Keyframe", B), _field("algorithm", "Algorithm", T, required=False),
        )),)
    elif family == "flow":
        kinds = (("optical_flow_metric", "screph.temporal.optical_flow_metric.v1", (
            _field("mean_magnitude", "Mean magnitude", F, "px/frame", plottable=True),
            _field("max_magnitude", "Max magnitude", F, "px/frame", plottable=True),
            _field("active_ratio", "Active ratio", F, "ratio", required=False, plottable=True),
            _field("mean_angle_radians", "Mean angle", F, "rad", required=False, plottable=True),
            _field("warmup", "Warmup", B, required=False),
        )),)
    else:
        kinds = (
            ("sequence_frame_staged", "screph.temporal.sequence_frame_staged.v1", (
                _field("state", "State", T, role="state"),
            )),
            ("track_mask_observation", "screph.temporal.track_mask_observation.v1", (
                _field("track_id", "Track", T, role="entity_id"),
                _field("state", "State", T, role="state"),
                _field("artifact_hash", "Mask artifact", T),
                _field("mask_byte_count", "Mask bytes", I, "byte"),
                _field("coverage_ratio", "Coverage", F, "ratio"),
                _field("width", "Width", I, "px"), _field("height", "Height", I, "px"),
            )),
        )
    return tuple(TemporalOutputSchema(
        output_kind=kind, schema_version=version,
        alignment=TemporalOutputAlignment.PAIR if family == "flow" else TemporalOutputAlignment.FRAME,
        presentation_kinds=((TemporalPresentationKind.TABLE, TemporalPresentationKind.CANVAS) if family == "tracks" else
                            (TemporalPresentationKind.TABLE, TemporalPresentationKind.PLOT) if family == "flow" else
                            (TemporalPresentationKind.TABLE,)),
        preferred_presentation=TemporalPresentationKind.PLOT if family == "flow" else TemporalPresentationKind.TABLE,
        coordinate_space="source_image_px", clock_domain="timeline_frame", fields=fields,
    ) for kind, version, fields in kinds)


def register_sequence_model_providers(registry, *, environment=None, contributions=POPULAR_SEQUENCE_PROVIDERS):
    """Register reviewed contributions; factories remain inert until execution.

    `ready` here describes the host adapter, not installed model/device
    qualification. Model setup is checked for the selected configuration in
    prepare_execution and in the explicit UI check.
    """
    from screen_selector.cv.temporal.processors.sequence_model import SequenceModelProcessor

    environment = environment or SequenceModelEnvironment()
    registry.sequence_model_environment = environment
    for contribution in contributions:
        assets = sequence_model_assets(contribution.adapter_id)
        offline = contribution.output_family == "mask"
        capability = TemporalProviderCapabilityContract(
            method_id=contribution.method_id,
            execution_capability=TemporalExecutionCapability.STATEFUL_SEQUENCE,
            reset_semantics=(TemporalResetSemantics.FAIL_ON_GAP if offline else TemporalResetSemantics.RESET_STATE),
            supported_gap_policies=("fail",) if offline else ("reset", "fail", "explicit_gap"),
            supported_directions=("forward", "backward"),
            supported_scopes=(("offline_range", "offline_clip", "offline_timeline") if offline else
                              ("offline_range", "offline_clip", "offline_timeline", "live")),
            output_schemas=sequence_model_output_schemas(contribution.output_family),
            graph_outputs={
                "tracks": (("temporal_tracker", ("track_observation",)),),
                "mask": (("temporal_tracker", ("track_mask_observation",)),),
                "flow": (("temporal_motion_detector", ("optical_flow_metric",)),),
            }[contribution.output_family],
            required_seed_kinds=(TemporalSeedKind.BBOX,) if offline else (),
        )
        descriptor = TemporalProviderDescriptor(
            provider_id=contribution.provider_id, display_name=contribution.display_name,
            capability=capability,
            params=(TemporalProviderParam("model_id", "Модель", "choice", assets[0].model_id,
                                          choices=tuple((a.model_id, a.display_name) for a in assets)),
                    TemporalProviderParam("device", "Устройство", "choice", "cpu",
                                          choices=(("cpu", "CPU"), ("cuda", "CUDA"))),
                    *contribution.params),
            algorithm_id=contribution.adapter_id, implementation_id=contribution.adapter_id,
            implementation_version="1", runtime_id="ml.runtime", target="selected_cpu_or_cuda",
            supports_live=not offline, presentation_support="table" if offline else "canvas",
            sequence_input_pattern="frame_pair" if contribution.output_family == "flow" else "stateful_stream",
            sequence_minimum_samples=2 if contribution.output_family == "flow" else 1,
            sequence_anchor_role="target" if contribution.output_family == "flow" else "sample",
            sequence_profile_ids=("sequences.general", "tracking.general_object_2d")
                if contribution.output_family == "tracks" else ("sequences.general",),
            sequence_default_execution_supported=not offline,
            sequence_default_execution_issue_codes=("temporal_provider_seed_required",) if offline else (),
            model_adapter_id=contribution.adapter_id, model_ids=tuple(a.model_id for a in assets),
            runtime_component_id="ml.runtime",
        )
        registry.register(descriptor, lambda c=contribution: SequenceModelProcessor(c, environment))
