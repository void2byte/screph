"""Explicit projection of temporal providers into sequence task profiles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Protocol

from .contracts import (
    SEQUENCE_BOUNDED_EXECUTABLE_INPUT_PATTERNS,
    SequenceInputAnchorRole,
    SequenceInputBoundaryPolicy,
    SequenceInputCapability,
    SequenceInputPattern,
    SequenceInputPolicy,
    SequenceMethodCardSnapshot,
    SequenceTaskProfileSnapshot,
)
from .input_focus import default_sequence_input_policy
from screph_process.messages import translate


GENERAL_SEQUENCE_PROFILE_ID = "sequences.general"
GENERAL_TRACKING_PROFILE_ID = "tracking.general_object_2d"

_GENERAL_INPUT_CAPABILITIES = (
    *(
        SequenceInputCapability(pattern, True)
        for pattern in SEQUENCE_BOUNDED_EXECUTABLE_INPUT_PATTERNS
    ),
    SequenceInputCapability(
        SequenceInputPattern.MULTI_STREAM,
        False,
        issue_code="sequence_multi_stream_source_contract_unavailable",
        owner="capture.temporal_sources",
        reason=(
            "Capture does not expose a synchronized multi-source snapshot "
            "through the current Sequence execution seam."
        ),
    ),
    SequenceInputCapability(
        SequenceInputPattern.OFFLINE_GLOBAL,
        False,
        issue_code="sequence_offline_global_execution_contract_unavailable",
        owner="cv.temporal.execution",
        reason=(
            "The current temporal executor owns bounded range execution, "
            "not an offline-global materialization contract."
        ),
    ),
)


class TemporalProviderDescriptorLike(Protocol):
    provider_id: str
    display_name: str
    output_kinds: tuple[str, ...]
    available: bool
    unavailable_reason: str
    requires_seed_bbox: bool
    method_id: str
    algorithm_id: str
    implementation_id: str
    params: tuple[object, ...]
    sequence_default_execution_supported: bool
    sequence_default_execution_issue_codes: tuple[str, ...]
    output_schemas: tuple[object, ...]
    capability: object


@dataclass(frozen=True, slots=True)
class TemporalMethodProjection:
    method_id: str
    input_pattern: SequenceInputPattern
    profile_ids: tuple[str, ...]
    input_policy: SequenceInputPolicy | None = None


# Exact semantic IDs are deliberate. Unknown providers stay visible but
# unavailable until their owner declares sequence semantics.
TEMPORAL_METHOD_PROJECTIONS: dict[str, TemporalMethodProjection] = {
    "detect_motion": TemporalMethodProjection(
        "detect_motion",
        SequenceInputPattern.STATEFUL_STREAM,
        (GENERAL_SEQUENCE_PROFILE_ID,),
    ),
    "estimate_optical_flow": TemporalMethodProjection(
        "estimate_optical_flow",
        SequenceInputPattern.FRAME_PAIR,
        (GENERAL_SEQUENCE_PROFILE_ID,),
        SequenceInputPolicy(
            SequenceInputPattern.FRAME_PAIR,
            minimum_samples=2,
            pair_delta=1,
            anchor_role=SequenceInputAnchorRole.TARGET,
            boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
        ),
    ),
    "detect_activity_events": TemporalMethodProjection(
        "detect_activity_events",
        SequenceInputPattern.SEGMENT_OR_EVENT,
        (GENERAL_SEQUENCE_PROFILE_ID,),
    ),
    "detect_scene_boundaries": TemporalMethodProjection(
        "detect_scene_boundaries",
        SequenceInputPattern.SEGMENT_OR_EVENT,
        (GENERAL_SEQUENCE_PROFILE_ID,),
    ),
    "track_single_bbox": TemporalMethodProjection(
        "track_single_bbox",
        SequenceInputPattern.STATEFUL_STREAM,
        (GENERAL_SEQUENCE_PROFILE_ID, GENERAL_TRACKING_PROFILE_ID),
    ),
    "propagate_prompt_mask": TemporalMethodProjection(
        "propagate_prompt_mask",
        SequenceInputPattern.STATEFUL_STREAM,
        (GENERAL_SEQUENCE_PROFILE_ID, GENERAL_TRACKING_PROFILE_ID),
    ),
    "associate_detections": TemporalMethodProjection(
        "associate_detections",
        SequenceInputPattern.STATEFUL_STREAM,
        (GENERAL_SEQUENCE_PROFILE_ID, GENERAL_TRACKING_PROFILE_ID),
    ),
    "stabilize_camera_motion": TemporalMethodProjection(
        "stabilize_camera_motion",
        SequenceInputPattern.STATEFUL_STREAM,
        (GENERAL_SEQUENCE_PROFILE_ID,),
    ),
    "estimate_visual_odometry": TemporalMethodProjection(
        "estimate_visual_odometry",
        SequenceInputPattern.STATEFUL_STREAM,
        (GENERAL_SEQUENCE_PROFILE_ID,),
    ),
}


def build_default_sequence_profiles() -> tuple[SequenceTaskProfileSnapshot, ...]:
    return (
        SequenceTaskProfileSnapshot(
            profile_id=GENERAL_SEQUENCE_PROFILE_ID,
            profile_version="1",
            display_name=translate("CVMessages", "Обработка последовательностей"),
            description=(
                translate(
                    "CVMessages",
                    "Общие методы над парами, диапазонами, событиями и потоками кадров.",
                )
            ),
            method_ids=tuple(TEMPORAL_METHOD_PROJECTIONS),
            input_patterns=SEQUENCE_BOUNDED_EXECUTABLE_INPUT_PATTERNS,
            input_capabilities=_GENERAL_INPUT_CAPABILITIES,
            inventory_kind="run",
            inspector_sections=("source", "method", "output", "quality", "provenance"),
            timeline_lanes=("range", "events", "metrics", "issues"),
        ),
        SequenceTaskProfileSnapshot(
            profile_id=GENERAL_TRACKING_PROFILE_ID,
            profile_version="1",
            display_name=translate("CVMessages", "Трекинг объектов (2D)"),
            description=(
                translate(
                    "CVMessages",
                    "Tracking-специализация общего пространства: кандидаты, наблюдения, "
                    "разрывы и качество треков.",
                )
            ),
            method_ids=("track_single_bbox", "propagate_prompt_mask"),
            input_patterns=(SequenceInputPattern.STATEFUL_STREAM,),
            input_capabilities=(
                SequenceInputCapability(
                    SequenceInputPattern.STATEFUL_STREAM,
                    True,
                ),
            ),
            inventory_kind="track",
            inspector_sections=(
                "track",
                "observation",
                "quality_issue",
                "provenance",
            ),
            timeline_lanes=("tracks", "gaps", "lost", "events", "metrics", "review"),
        ),
    )


def project_temporal_providers(
    descriptors: Iterable[TemporalProviderDescriptorLike],
) -> tuple[SequenceMethodCardSnapshot, ...]:
    cards = []
    for descriptor in descriptors:
        semantic_method_id = str(
            descriptor.method_id or descriptor.provider_id
        ).strip()
        projection = TEMPORAL_METHOD_PROJECTIONS.get(semantic_method_id)
        descriptor_policy, descriptor_issue = _descriptor_policy(descriptor)
        declared = projection is not None or descriptor_policy is not None
        available = bool(descriptor.available and declared)
        if descriptor_issue:
            available = False
            unavailable_reason = descriptor_issue
            input_pattern = SequenceInputPattern.OFFLINE_GLOBAL
            input_policy = default_sequence_input_policy(input_pattern)
            profile_ids = (GENERAL_SEQUENCE_PROFILE_ID,)
        elif not declared:
            unavailable_reason = (
                translate(
                    "CVMessages",
                    "Метод не объявил точный input pattern для пространства "
                    "«Последовательности».",
                )
            )
            input_pattern = SequenceInputPattern.OFFLINE_GLOBAL
            input_policy = default_sequence_input_policy(input_pattern)
            profile_ids: tuple[str, ...] = (GENERAL_SEQUENCE_PROFILE_ID,)
        else:
            unavailable_reason = (
                "" if descriptor.available else str(descriptor.unavailable_reason or "")
            )
            if descriptor_policy is not None:
                input_pattern = descriptor_policy.input_pattern
                input_policy = descriptor_policy
                profile_ids = tuple(
                    str(item)
                    for item in (
                        getattr(descriptor, "sequence_profile_ids", ())
                        or (GENERAL_SEQUENCE_PROFILE_ID,)
                    )
                )
            else:
                assert projection is not None
                input_pattern = projection.input_pattern
                input_policy = (
                    projection.input_policy
                    or default_sequence_input_policy(input_pattern)
                )
                profile_ids = projection.profile_ids
        cards.append(
            SequenceMethodCardSnapshot(
                provider_id=str(descriptor.provider_id),
                method_id=semantic_method_id,
                display_name=str(descriptor.display_name),
                input_pattern=input_pattern,
                output_kinds=tuple(str(item) for item in descriptor.output_kinds),
                profile_ids=profile_ids,
                available=available,
                input_policy=input_policy,
                output_schemas=tuple(
                    getattr(descriptor, "output_schemas", ()) or ()
                ),
                unavailable_reason=unavailable_reason,
                requires_seed_bbox=bool(descriptor.requires_seed_bbox),
                algorithm_id=str(descriptor.algorithm_id or ""),
                implementation_id=str(descriptor.implementation_id or ""),
                compiled_plan_digest=str(
                    getattr(descriptor, "compiled_plan_digest", "") or ""
                ),
                authored_artifact_ref=str(
                    getattr(descriptor, "authored_artifact_ref", "") or ""
                ),
                default_execution_supported=bool(
                    getattr(
                        descriptor,
                        "sequence_default_execution_supported",
                        False,
                    )
                ),
                default_execution_issue_codes=tuple(
                    str(item)
                    for item in getattr(
                        descriptor,
                        "sequence_default_execution_issue_codes",
                        (),
                    )
                    if str(item or "").strip()
                ),
                default_params={
                    str(getattr(param, "name", "")): getattr(
                        param,
                        "default",
                        None,
                    )
                    for param in getattr(descriptor, "params", ()) or ()
                    if str(getattr(param, "name", "") or "").strip()
                },
                provider_capability=dict(
                    descriptor.capability.to_dict()
                ),
            )
        )
    return tuple(
        sorted(cards, key=lambda item: (item.display_name.casefold(), item.provider_id))
    )


def _descriptor_policy(
    descriptor: TemporalProviderDescriptorLike,
) -> tuple[SequenceInputPolicy | None, str]:
    raw_pattern = str(
        getattr(descriptor, "sequence_input_pattern", "") or ""
    ).strip()
    if not raw_pattern:
        return None, ""
    try:
        pattern = SequenceInputPattern(raw_pattern)
        default = default_sequence_input_policy(pattern)
        policy = SequenceInputPolicy(
            input_pattern=pattern,
            minimum_samples=int(
                getattr(
                    descriptor,
                    "sequence_minimum_samples",
                    default.minimum_samples,
                )
            ),
            pair_delta=int(
                getattr(
                    descriptor,
                    "sequence_pair_delta",
                    default.pair_delta,
                )
            ),
            look_behind=int(
                getattr(
                    descriptor,
                    "sequence_look_behind",
                    default.look_behind,
                )
            ),
            look_ahead=int(
                getattr(
                    descriptor,
                    "sequence_look_ahead",
                    default.look_ahead,
                )
            ),
            anchor_role=SequenceInputAnchorRole(
                str(
                    getattr(
                        descriptor,
                        "sequence_anchor_role",
                        default.anchor_role.value,
                    )
                )
            ),
            boundary_policy=SequenceInputBoundaryPolicy(
                str(
                    getattr(
                        descriptor,
                        "sequence_boundary_policy",
                        default.boundary_policy.value,
                    )
                )
            ),
        )
    except (TypeError, ValueError) as exc:
        return None, (
            translate(
                "CVMessages",
                "Метод объявил некорректный sequence input policy: {name}: {exc}",
            ).format(name=type(exc).__name__, exc=exc)
        )
    return policy, ""


__all__ = [
    "GENERAL_SEQUENCE_PROFILE_ID",
    "GENERAL_TRACKING_PROFILE_ID",
    "TEMPORAL_METHOD_PROJECTIONS",
    "TemporalMethodProjection",
    "build_default_sequence_profiles",
    "project_temporal_providers",
]
