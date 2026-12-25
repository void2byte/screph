"""Qt-free contracts for the universal sequence workspace."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
import math
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Mapping

from screen_selector.capture.application.temporal_reader import (
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.payload_contracts import (
    CVPayloadEnvelope,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputSchema,
)

if TYPE_CHECKING:
    from .experiment_manifest import SequenceExperimentLibrarySnapshot
    from screen_selector.cv.tracking.candidates import (
        TrackingCandidateProjection,
    )
    from screen_selector.cv.tracking.quality import TrackingQualityProjection


SEQUENCE_CONTEXT_SCHEMA_VERSION = "sequence-context.v1"
SEQUENCE_PROFILE_SCHEMA_VERSION = "sequence-task-profile.v2"
SEQUENCE_EXECUTION_SCHEMA_VERSION = "sequence-execution.v1"
SEQUENCE_AUTHORING_RECIPE_SCHEMA_VERSION = "sequence-authoring-recipe.v1"
SEQUENCE_SELECTION_SCHEMA_VERSION = "sequence-selection.v1"
SEQUENCE_PRESENTATION_SCHEMA_VERSION = "sequence-result-presentation.v1"
SEQUENCE_INPUT_REF_SCHEMA_VERSION = "sequence-input-ref.v1"
SEQUENCE_BASELINE_REF_SCHEMA_VERSION = "sequence-baseline-ref.v1"
SEQUENCE_COMPARISON_SCHEMA_VERSION = "sequence-run-comparison.v1"
SEQUENCE_SAMPLE_COMPARISON_SCHEMA_VERSION = (
    "sequence-sample-comparison.v1"
)
SEQUENCE_EVIDENCE_HANDOFF_STATE_SCHEMA_VERSION = (
    "sequence-evidence-handoff-state.v1"
)
SEQUENCE_PAYLOAD_BINDING_SCHEMA_VERSION = "sequence-payload-binding.v1"
SEQUENCE_AGENT_CONTEXT_SCHEMA_VERSION = (
    "sequence-agent-context.v1"
)
SEQUENCE_AGENT_CONTEXT_MAX_BYTES = 8192


def _freeze_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): _freeze_json_value(item)
                for key, item in value.items()
            }
        )
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_json_value(item) for item in value)
    return value


def _plain_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _plain_json_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [_plain_json_value(item) for item in value]
    return value


class SequenceInputPattern(str, Enum):
    """How a CV method consumes an ordered source."""

    INDEPENDENT_FRAME = "independent_frame"
    FRAME_PAIR = "frame_pair"
    SLIDING_WINDOW = "sliding_window"
    STATEFUL_STREAM = "stateful_stream"
    MULTI_STREAM = "multi_stream"
    SEGMENT_OR_EVENT = "segment_or_event"
    OFFLINE_GLOBAL = "offline_global"


SEQUENCE_BOUNDED_EXECUTABLE_INPUT_PATTERNS = (
    SequenceInputPattern.INDEPENDENT_FRAME,
    SequenceInputPattern.FRAME_PAIR,
    SequenceInputPattern.SLIDING_WINDOW,
    SequenceInputPattern.STATEFUL_STREAM,
    SequenceInputPattern.SEGMENT_OR_EVENT,
)

SEQUENCE_UNAVAILABLE_INPUT_PATTERN_ISSUES = {
    SequenceInputPattern.MULTI_STREAM: (
        "sequence_multi_stream_source_contract_unavailable"
    ),
    SequenceInputPattern.OFFLINE_GLOBAL: (
        "sequence_offline_global_execution_contract_unavailable"
    ),
}


class SequenceInputAnchorRole(str, Enum):
    """Semantic role of the playhead inside one method input."""

    SAMPLE = "sample"
    REFERENCE = "reference"
    TARGET = "target"
    CENTER = "center"


class SequenceInputBoundaryPolicy(str, Enum):
    """How a representative input behaves at the selected scope boundary."""

    REQUIRE_COMPLETE = "require_complete"
    CLIP = "clip"


@dataclass(frozen=True, slots=True)
class SequenceInputCapability:
    """One explicit profile-level input-pattern capability state."""

    input_pattern: SequenceInputPattern
    available: bool
    issue_code: str = ""
    owner: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.input_pattern, SequenceInputPattern):
            raise TypeError(
                "input_pattern must be a SequenceInputPattern."
            )
        if not isinstance(self.available, bool):
            raise TypeError("available must be a boolean.")
        issue_code = str(self.issue_code or "").strip()
        owner = str(self.owner or "").strip()
        reason = str(self.reason or "").strip()
        if self.available and (issue_code or reason):
            raise ValueError(
                "Available input capability cannot declare an issue."
            )
        if not self.available and (
            not issue_code or not owner or not reason
        ):
            raise ValueError(
                "Unavailable input capability requires issue, owner, and "
                "reason."
            )
        if len(reason) > 512:
            raise ValueError("Input capability reason exceeds its bound.")
        object.__setattr__(self, "issue_code", issue_code)
        object.__setattr__(self, "owner", owner)
        object.__setattr__(self, "reason", reason)


@dataclass(frozen=True, slots=True)
class SequenceInputPolicy:
    """Declared temporal context required by a method contribution."""

    input_pattern: SequenceInputPattern
    minimum_samples: int = 1
    pair_delta: int = 1
    look_behind: int = 0
    look_ahead: int = 0
    anchor_role: SequenceInputAnchorRole = SequenceInputAnchorRole.SAMPLE
    boundary_policy: SequenceInputBoundaryPolicy = (
        SequenceInputBoundaryPolicy.REQUIRE_COMPLETE
    )

    def __post_init__(self) -> None:
        if not isinstance(self.input_pattern, SequenceInputPattern):
            raise TypeError("input_pattern must be a SequenceInputPattern.")
        if self.minimum_samples <= 0:
            raise ValueError("minimum_samples must be positive.")
        if self.pair_delta <= 0:
            raise ValueError("pair_delta must be positive.")
        if self.look_behind < 0 or self.look_ahead < 0:
            raise ValueError("look_behind/look_ahead must be non-negative.")
        if not isinstance(self.anchor_role, SequenceInputAnchorRole):
            raise TypeError("anchor_role must be a SequenceInputAnchorRole.")
        if not isinstance(self.boundary_policy, SequenceInputBoundaryPolicy):
            raise TypeError(
                "boundary_policy must be a SequenceInputBoundaryPolicy."
            )
        if (
            self.input_pattern is SequenceInputPattern.FRAME_PAIR
            and self.minimum_samples < 2
        ):
            raise ValueError("frame_pair policy requires at least two samples.")
        if self.input_pattern is SequenceInputPattern.FRAME_PAIR and (
            self.anchor_role
            not in {
                SequenceInputAnchorRole.REFERENCE,
                SequenceInputAnchorRole.TARGET,
            }
        ):
            raise ValueError(
                "frame_pair anchor_role must be reference or target."
            )
        if self.input_pattern is SequenceInputPattern.SLIDING_WINDOW and (
            self.minimum_samples
            > self.look_behind + self.look_ahead + 1
        ):
            raise ValueError(
                "sliding_window minimum_samples exceeds its declared window."
            )


class SequenceExecutionTarget(str, Enum):
    """Operation requested at the shared temporal execution seam."""

    PREVIEW = "preview"
    RUN = "run"
    RETRY = "retry"


SEQUENCE_EXECUTABLE_TARGETS = (SequenceExecutionTarget.RUN,)
SEQUENCE_EXECUTABLE_SCOPES = ("offline_range",)
SEQUENCE_EXECUTABLE_GAP_POLICIES = (
    "explicit_gap",
    "reset",
    "fail",
)

SEQUENCE_UNAVAILABLE_EXECUTION_TARGET_ISSUES = {
    SequenceExecutionTarget.PREVIEW: (
        "sequence_preview_execution_contract_unavailable"
    ),
    SequenceExecutionTarget.RETRY: (
        "sequence_retry_checkpoint_contract_unavailable"
    ),
}


class SequencePresentationStatus(str, Enum):
    """Explicit state of one bounded result projection."""

    IDLE = "idle"
    LOADING = "loading"
    CANCELLED = "cancelled"
    READY = "ready"
    EMPTY = "empty"
    PARTIAL = "partial"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class SequenceOutputViewKind(str, Enum):
    TABLE = "table"
    PLOT = "plot"
    TRAJECTORY = "trajectory"


@dataclass(frozen=True, slots=True)
class SequenceEvidenceHandoffState:
    """Eligibility/outcome for owner-backed typed evidence publication."""

    status: SequencePresentationStatus
    eligible: bool
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    artifact_path: str = ""
    content_hash: str = ""
    byte_size: int = 0
    schema_version: str = (
        SEQUENCE_EVIDENCE_HANDOFF_STATE_SCHEMA_VERSION
    )

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        if (
            self.schema_version
            != SEQUENCE_EVIDENCE_HANDOFF_STATE_SCHEMA_VERSION
        ):
            raise ValueError(
                "Unsupported Sequence evidence handoff state schema."
            )
        if not isinstance(self.eligible, bool):
            raise TypeError("eligible must be a boolean.")
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        content_hash = str(self.content_hash or "").strip().lower()
        if content_hash and (
            len(content_hash) != 64
            or any(
                character not in "0123456789abcdef"
                for character in content_hash
            )
        ):
            raise ValueError(
                "Sequence evidence content_hash must be a sha256 digest."
            )
        if not isinstance(self.byte_size, int) or isinstance(
            self.byte_size,
            bool,
        ):
            raise TypeError(
                "Sequence evidence byte_size must be an integer."
            )
        if self.byte_size < 0:
            raise ValueError(
                "Sequence evidence byte_size must be non-negative."
            )
        if content_hash and self.byte_size <= 0:
            raise ValueError(
                "Published Sequence evidence requires a positive byte_size."
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "issue_codes", issues)
        object.__setattr__(
            self,
            "message",
            str(self.message or "").strip(),
        )
        object.__setattr__(
            self,
            "artifact_path",
            str(self.artifact_path or "").strip(),
        )
        object.__setattr__(self, "content_hash", content_hash)


@dataclass(frozen=True, slots=True)
class SequenceExecutionPreflight:
    """Bounded readiness result produced before execution delegation."""

    request_id: str
    ready: bool
    issue_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SequenceScope:
    """Inclusive timeline range selected for sequence work."""

    start_frame: int
    end_frame: int
    anchor_frame: int

    def __post_init__(self) -> None:
        if self.start_frame < 0:
            raise ValueError("start_frame must be non-negative.")
        if self.end_frame < self.start_frame:
            raise ValueError("end_frame must not precede start_frame.")
        if not self.start_frame <= self.anchor_frame <= self.end_frame:
            raise ValueError("anchor_frame must be inside the selected range.")

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame + 1

    def to_dict(self) -> dict[str, int]:
        return {
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "anchor_frame": self.anchor_frame,
        }


@dataclass(frozen=True, slots=True)
class SequenceContext:
    """Project/source identity observed by the sequence workspace."""

    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    source_frame_count: int
    scope: SequenceScope | None
    source_snapshot_ref: str = ""
    context_revision: int = 0
    schema_version: str = SEQUENCE_CONTEXT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not str(self.project_ref or "").strip():
            raise ValueError("project_ref must not be empty.")
        if self.project_revision < 0:
            raise ValueError("project_revision must be non-negative.")
        if self.timeline_revision < 0:
            raise ValueError("timeline_revision must be non-negative.")
        if self.source_frame_count < 0:
            raise ValueError("source_frame_count must be non-negative.")
        if self.context_revision < 0:
            raise ValueError("context_revision must be non-negative.")
        if self.source_frame_count == 0 and self.scope is not None:
            raise ValueError("An empty source cannot have a sequence scope.")
        if self.scope is not None and self.scope.end_frame >= self.source_frame_count:
            raise ValueError("Sequence scope exceeds the source frame count.")

    @property
    def source_ready(self) -> bool:
        return bool(self.timeline_id and self.scope is not None)

    @property
    def digest(self) -> str:
        payload = json.dumps(
            self.to_dict(),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project_ref": self.project_ref,
            "project_revision": self.project_revision,
            "timeline_id": self.timeline_id,
            "timeline_revision": self.timeline_revision,
            "source_frame_count": self.source_frame_count,
            "scope": self.scope.to_dict() if self.scope is not None else None,
            "source_snapshot_ref": self.source_snapshot_ref,
            "context_revision": self.context_revision,
        }


@dataclass(frozen=True, slots=True)
class SequenceTimelineSampleRef:
    """Revision-bound link to one Capture-owned timeline sample."""

    context_digest: str
    timeline_id: str
    timeline_revision: int
    timeline_frame_index: int
    schema_version: str = SEQUENCE_INPUT_REF_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not str(self.context_digest or "").strip():
            raise ValueError("context_digest must not be empty.")
        if not str(self.timeline_id or "").strip():
            raise ValueError("timeline_id must not be empty.")
        if self.timeline_revision < 0:
            raise ValueError("timeline_revision must be non-negative.")
        if self.timeline_frame_index < 0:
            raise ValueError("timeline_frame_index must be non-negative.")


@dataclass(frozen=True, slots=True)
class SequenceFramePairRef:
    """Ordered reference/target links for a pairwise method."""

    reference: SequenceTimelineSampleRef
    target: SequenceTimelineSampleRef
    anchor_role: SequenceInputAnchorRole
    schema_version: str = SEQUENCE_INPUT_REF_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.reference, SequenceTimelineSampleRef):
            raise TypeError("reference must be a SequenceTimelineSampleRef.")
        if not isinstance(self.target, SequenceTimelineSampleRef):
            raise TypeError("target must be a SequenceTimelineSampleRef.")
        if self.reference.context_digest != self.target.context_digest:
            raise ValueError("Pair samples belong to different contexts.")
        if (
            self.reference.timeline_id != self.target.timeline_id
            or self.reference.timeline_revision
            != self.target.timeline_revision
        ):
            raise ValueError("Pair samples belong to different timelines.")
        if (
            self.reference.timeline_frame_index
            >= self.target.timeline_frame_index
        ):
            raise ValueError(
                "Pair reference must precede its target in the current "
                "forward-only contract."
            )
        if self.anchor_role not in {
            SequenceInputAnchorRole.REFERENCE,
            SequenceInputAnchorRole.TARGET,
        }:
            raise ValueError(
                "Pair anchor_role must be reference or target."
            )

    @property
    def delta_frames(self) -> int:
        return (
            self.target.timeline_frame_index
            - self.reference.timeline_frame_index
        )

    @property
    def anchor(self) -> SequenceTimelineSampleRef:
        return (
            self.reference
            if self.anchor_role is SequenceInputAnchorRole.REFERENCE
            else self.target
        )


@dataclass(frozen=True, slots=True)
class SequenceWindowRef:
    """Ordered bounded window over Capture-owned timeline samples."""

    first: SequenceTimelineSampleRef
    last: SequenceTimelineSampleRef
    anchor: SequenceTimelineSampleRef
    requested_start_frame: int
    requested_end_frame: int
    clipped_before: int = 0
    clipped_after: int = 0
    schema_version: str = SEQUENCE_INPUT_REF_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name, value in (
            ("first", self.first),
            ("last", self.last),
            ("anchor", self.anchor),
        ):
            if not isinstance(value, SequenceTimelineSampleRef):
                raise TypeError(
                    f"{name} must be a SequenceTimelineSampleRef."
                )
        identity = (
            self.first.context_digest,
            self.first.timeline_id,
            self.first.timeline_revision,
        )
        for sample in (self.last, self.anchor):
            if (
                sample.context_digest,
                sample.timeline_id,
                sample.timeline_revision,
            ) != identity:
                raise ValueError("Window samples belong to different contexts.")
        if (
            self.first.timeline_frame_index
            > self.anchor.timeline_frame_index
            or self.anchor.timeline_frame_index
            > self.last.timeline_frame_index
        ):
            raise ValueError("Window anchor must be inside the actual window.")
        if self.requested_start_frame > self.requested_end_frame:
            raise ValueError("Requested window bounds are reversed.")
        if self.clipped_before < 0 or self.clipped_after < 0:
            raise ValueError("Window clipping counts must be non-negative.")

    @property
    def frame_count(self) -> int:
        return (
            self.last.timeline_frame_index
            - self.first.timeline_frame_index
            + 1
        )

    @property
    def requested_frame_count(self) -> int:
        return self.requested_end_frame - self.requested_start_frame + 1

    @property
    def clipped(self) -> bool:
        return bool(self.clipped_before or self.clipped_after)


SequenceInputRef = (
    SequenceTimelineSampleRef | SequenceFramePairRef | SequenceWindowRef
)


@dataclass(frozen=True, slots=True)
class SequenceActiveInput:
    """Resolved representative sample/pair/window for the current method."""

    input_pattern: SequenceInputPattern
    policy: SequenceInputPolicy
    focus_sample: SequenceTimelineSampleRef
    input_ref: SequenceInputRef | None
    complete: bool
    issue_codes: tuple[str, ...] = ()
    previous_anchor_frame: int | None = None
    next_anchor_frame: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.input_pattern, SequenceInputPattern):
            raise TypeError("input_pattern must be a SequenceInputPattern.")
        if not isinstance(self.policy, SequenceInputPolicy):
            raise TypeError("policy must be a SequenceInputPolicy.")
        if self.policy.input_pattern is not self.input_pattern:
            raise ValueError("Active input pattern does not match its policy.")
        if not isinstance(self.focus_sample, SequenceTimelineSampleRef):
            raise TypeError(
                "focus_sample must be a SequenceTimelineSampleRef."
            )
        if self.input_ref is not None and not isinstance(
            self.input_ref,
            (
                SequenceTimelineSampleRef,
                SequenceFramePairRef,
                SequenceWindowRef,
            ),
        ):
            raise TypeError("input_ref has an unsupported type.")
        object.__setattr__(
            self,
            "issue_codes",
            tuple(
                dict.fromkeys(
                    str(item).strip()
                    for item in self.issue_codes
                    if str(item).strip()
                )
            ),
        )

    @property
    def kind(self) -> str:
        if isinstance(self.input_ref, SequenceFramePairRef):
            return "pair"
        if isinstance(self.input_ref, SequenceWindowRef):
            return "window"
        return "sample"

    @property
    def summary(self) -> str:
        input_ref = self.input_ref
        if isinstance(input_ref, SequenceFramePairRef):
            return (
                f"pair {input_ref.reference.timeline_frame_index} → "
                f"{input_ref.target.timeline_frame_index} "
                f"(Δ{input_ref.delta_frames}, anchor "
                f"{input_ref.anchor_role.value})"
            )
        if isinstance(input_ref, SequenceWindowRef):
            text = (
                f"window {input_ref.first.timeline_frame_index}–"
                f"{input_ref.last.timeline_frame_index} "
                f"({input_ref.frame_count} frames, anchor "
                f"{input_ref.anchor.timeline_frame_index})"
            )
            return text + (" · clipped" if input_ref.clipped else "")
        return f"sample {self.focus_sample.timeline_frame_index}"


@dataclass(frozen=True, slots=True)
class SequenceSelection:
    """Shared transient focus for Inventory, presentation, Timeline and Inspector."""

    context_digest: str
    revision: int
    run_id: str = ""
    timeline_frame_index: int = -1
    sequence_number: int = -1
    observation_ref: str = ""
    output_kind: str = ""
    entity_ref: str = ""
    issue_code: str = ""
    input_ref: SequenceInputRef | None = None
    schema_version: str = SEQUENCE_SELECTION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not str(self.context_digest or "").strip():
            raise ValueError("context_digest must not be empty.")
        if self.revision < 0:
            raise ValueError("selection revision must be non-negative.")
        if self.timeline_frame_index < -1:
            raise ValueError("timeline_frame_index must be -1 or non-negative.")
        if self.sequence_number < -1:
            raise ValueError("sequence_number must be -1 or non-negative.")
        if self.observation_ref and not self.run_id:
            raise ValueError("An observation selection requires run_id.")
        if (self.output_kind or self.entity_ref or self.issue_code) and not self.run_id:
            raise ValueError("Result selection requires run_id.")
        if self.input_ref is not None and not isinstance(
            self.input_ref,
            (
                SequenceTimelineSampleRef,
                SequenceFramePairRef,
                SequenceWindowRef,
            ),
        ):
            raise TypeError("input_ref has an unsupported type.")
        if (
            self.input_ref is not None
            and _input_ref_context_digest(self.input_ref)
            != self.context_digest
        ):
            raise ValueError("input_ref belongs to another Sequence context.")

    @property
    def focused_kind(self) -> str:
        if self.issue_code:
            return "issue"
        if self.observation_ref:
            return "observation"
        if self.entity_ref:
            return "entity"
        if self.output_kind:
            return "output"
        if isinstance(self.input_ref, SequenceFramePairRef):
            return "pair"
        if isinstance(self.input_ref, SequenceWindowRef):
            return "window"
        if isinstance(self.input_ref, SequenceTimelineSampleRef):
            return "sample"
        if self.timeline_frame_index >= 0:
            return "sample"
        if self.run_id:
            return "run"
        return "sequence"


def _input_ref_context_digest(input_ref: SequenceInputRef) -> str:
    if isinstance(input_ref, SequenceFramePairRef):
        return input_ref.reference.context_digest
    if isinstance(input_ref, SequenceWindowRef):
        return input_ref.first.context_digest
    return input_ref.context_digest


@dataclass(frozen=True, slots=True)
class SequencePayloadBinding:
    """Temporal lineage for one common CV payload envelope.

    The binding carries only temporal identity and producer lineage.  The
    common :class:`CVPayloadEnvelope` remains the authority for payload kind,
    schema, spatial metadata, units and payload status.  No value is copied
    into this DTO, so it is safe to pass through Qt-free projections.
    """

    payload_ref: str
    run_id: str
    producer_id: str
    input_ref: SequenceInputRef
    payload_kind: str
    payload_schema_version: str
    clock_domain: str
    recipe_hash: str = ""
    recipe_ref: str = ""
    recipe_digest: str = ""
    stream_id: str = "primary"
    synchronization_generation: int = 0
    anchor_policy: str = "selection_anchor"
    alignment: str = ""
    anchor_frame: int = -1
    coordinate_space: str = ""
    producer_revision: str = ""
    schema_version: str = SEQUENCE_PAYLOAD_BINDING_SCHEMA_VERSION

    def __post_init__(self) -> None:
        def _text(
            value: object,
            field_name: str,
            *,
            required: bool = False,
            max_length: int = 512,
        ) -> str:
            normalized = str(value or "").strip()
            if required and not normalized:
                raise ValueError(f"{field_name} must not be empty.")
            if len(normalized) > max_length:
                raise ValueError(
                    f"{field_name} exceeds its bounded contract."
                )
            return normalized

        schema_version = _text(
            self.schema_version,
            "sequence payload binding schema_version",
            required=True,
            max_length=64,
        )
        if schema_version != SEQUENCE_PAYLOAD_BINDING_SCHEMA_VERSION:
            raise ValueError(
                "Unsupported Sequence payload binding schema version."
            )
        payload_ref = _text(
            self.payload_ref,
            "payload_ref",
            required=True,
            max_length=512,
        )
        if payload_ref.startswith("cvp:") and not payload_ref.startswith(
            "cvp:sha256:"
        ):
            raise ValueError("payload_ref uses an unsupported CV ref prefix.")
        run_id = _text(self.run_id, "run_id", required=True, max_length=256)
        producer_id = _text(
            self.producer_id,
            "producer_id",
            required=True,
            max_length=256,
        )
        if not isinstance(
            self.input_ref,
            (
                SequenceTimelineSampleRef,
                SequenceFramePairRef,
                SequenceWindowRef,
            ),
        ):
            raise TypeError(
                "input_ref must be a Sequence sample, pair or window ref."
            )
        payload_kind = _text(
            self.payload_kind,
            "payload_kind",
            required=True,
            max_length=128,
        )
        payload_schema_version = _text(
            self.payload_schema_version,
            "payload_schema_version",
            required=True,
            max_length=128,
        )
        clock_domain = _text(
            self.clock_domain,
            "clock_domain",
            required=True,
            max_length=128,
        )
        recipe_values = tuple(
            _text(value, field_name, max_length=512)
            for field_name, value in (
                ("recipe_hash", self.recipe_hash),
                ("recipe_ref", self.recipe_ref),
                ("recipe_digest", self.recipe_digest),
            )
        )
        recipe_identities = tuple(value for value in recipe_values if value)
        if not recipe_identities:
            raise ValueError(
                "Sequence payload binding requires recipe identity."
            )
        if len(set(recipe_identities)) != 1:
            raise ValueError(
                "Sequence payload binding recipe identities disagree."
            )
        recipe_identity = recipe_identities[0]
        stream_id = _text(
            self.stream_id,
            "stream_id",
            required=True,
            max_length=128,
        )
        anchor_policy = _text(
            self.anchor_policy,
            "anchor_policy",
            required=True,
            max_length=128,
        )
        coordinate_space = _text(
            self.coordinate_space,
            "coordinate_space",
            max_length=128,
        )
        producer_revision = _text(
            self.producer_revision,
            "producer_revision",
            max_length=256,
        )
        if (
            isinstance(self.input_ref, SequenceFramePairRef)
            and self.input_ref.anchor_role
            not in {
                SequenceInputAnchorRole.REFERENCE,
                SequenceInputAnchorRole.TARGET,
            }
        ):
            raise ValueError("Pair payload binding anchor role is invalid.")
        expected_alignment = (
            "pair"
            if isinstance(self.input_ref, SequenceFramePairRef)
            else "window"
            if isinstance(self.input_ref, SequenceWindowRef)
            else "frame"
        )
        alignment = _text(self.alignment, "alignment", max_length=32)
        if not alignment:
            alignment = expected_alignment
        if alignment != expected_alignment:
            raise ValueError(
                "Sequence payload binding alignment does not match input_ref."
            )
        if isinstance(
            self.input_ref,
            (SequenceFramePairRef, SequenceWindowRef),
        ):
            expected_anchor = self.input_ref.anchor.timeline_frame_index
        else:
            expected_anchor = self.input_ref.timeline_frame_index
        anchor_frame = (
            expected_anchor
            if self.anchor_frame < 0
            else int(self.anchor_frame)
        )
        if anchor_frame != expected_anchor:
            raise ValueError(
                "Sequence payload binding anchor does not match input_ref."
            )
        if self.synchronization_generation < 0:
            raise ValueError(
                "synchronization_generation must be non-negative."
            )
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "payload_ref", payload_ref)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "producer_id", producer_id)
        object.__setattr__(self, "payload_kind", payload_kind)
        object.__setattr__(
            self,
            "payload_schema_version",
            payload_schema_version,
        )
        object.__setattr__(self, "clock_domain", clock_domain)
        object.__setattr__(self, "recipe_hash", recipe_identity)
        object.__setattr__(self, "recipe_ref", recipe_identity)
        object.__setattr__(self, "recipe_digest", recipe_identity)
        object.__setattr__(self, "stream_id", stream_id)
        object.__setattr__(self, "anchor_policy", anchor_policy)
        object.__setattr__(self, "alignment", alignment)
        object.__setattr__(self, "anchor_frame", anchor_frame)
        object.__setattr__(self, "coordinate_space", coordinate_space)
        object.__setattr__(self, "producer_revision", producer_revision)

    @property
    def context_digest(self) -> str:
        return _input_ref_context_digest(self.input_ref)

    @property
    def input_kind(self) -> str:
        return self.alignment

    @property
    def payload_schema(self) -> str:
        return self.payload_schema_version

    @property
    def producer_identity(self) -> str:
        return self.producer_id

    @property
    def span_start_frame(self) -> int:
        if isinstance(self.input_ref, SequenceFramePairRef):
            return self.input_ref.reference.timeline_frame_index
        if isinstance(self.input_ref, SequenceWindowRef):
            return self.input_ref.first.timeline_frame_index
        return self.input_ref.timeline_frame_index

    @property
    def span_end_frame(self) -> int:
        if isinstance(self.input_ref, SequenceFramePairRef):
            return self.input_ref.target.timeline_frame_index
        if isinstance(self.input_ref, SequenceWindowRef):
            return self.input_ref.last.timeline_frame_index
        return self.input_ref.timeline_frame_index

    @property
    def temporal_span(self) -> tuple[int, int]:
        return self.span_start_frame, self.span_end_frame

    @property
    def recipe_identity(self) -> str:
        return self.recipe_hash

    def matches_selection(self, selection: SequenceSelection) -> bool:
        """Return whether the binding belongs to one shared selection state."""

        if not isinstance(selection, SequenceSelection):
            raise TypeError("selection must be a SequenceSelection.")
        return bool(
            selection.context_digest == self.context_digest
            and selection.run_id == self.run_id
            and selection.input_ref == self.input_ref
            and selection.timeline_frame_index == self.anchor_frame
        )

    def validate_envelope(
        self,
        envelope: CVPayloadEnvelope,
    ) -> tuple[str, ...]:
        """Return explicit mismatches; never coerce a mismatched payload."""

        if not isinstance(envelope, CVPayloadEnvelope):
            raise TypeError("envelope must be a CVPayloadEnvelope.")
        issues: list[str] = []
        if envelope.payload_ref != self.payload_ref:
            issues.append("sequence_payload_ref_mismatch")
        if envelope.kind != self.payload_kind:
            issues.append("sequence_payload_kind_mismatch")
        if envelope.schema_version != self.payload_schema_version:
            issues.append("sequence_payload_schema_mismatch")
        if (
            envelope.clock_domain != self.clock_domain
        ):
            issues.append("sequence_payload_clock_domain_mismatch")
        if (
            envelope.coordinate_space != self.coordinate_space
        ):
            issues.append("sequence_payload_coordinate_space_mismatch")
        return tuple(dict.fromkeys(issues))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "payload_ref": self.payload_ref,
            "run_id": self.run_id,
            "recipe_hash": self.recipe_hash,
            "recipe_ref": self.recipe_ref,
            "recipe_digest": self.recipe_digest,
            "producer_id": self.producer_id,
            "producer_revision": self.producer_revision,
            "input_ref": _sequence_input_ref_to_dict(self.input_ref),
            "payload_kind": self.payload_kind,
            "payload_schema_version": self.payload_schema_version,
            "coordinate_space": self.coordinate_space,
            "clock_domain": self.clock_domain,
            "stream_id": self.stream_id,
            "synchronization_generation": self.synchronization_generation,
            "anchor_policy": self.anchor_policy,
            "alignment": self.alignment,
            "anchor_frame": self.anchor_frame,
            "span_start_frame": self.span_start_frame,
            "span_end_frame": self.span_end_frame,
        }

    @classmethod
    def from_envelope(
        cls,
        envelope: CVPayloadEnvelope,
        *,
        run_id: str,
        producer_id: str,
        input_ref: SequenceInputRef,
        recipe_hash: str = "",
        recipe_ref: str = "",
        recipe_digest: str = "",
        stream_id: str = "primary",
        synchronization_generation: int = 0,
        anchor_policy: str = "selection_anchor",
        producer_revision: str = "",
    ) -> "SequencePayloadBinding":
        if not isinstance(envelope, CVPayloadEnvelope):
            raise TypeError("envelope must be a CVPayloadEnvelope.")
        if not envelope.clock_domain:
            raise ValueError(
                "Sequence payload binding requires an explicit clock_domain."
            )
        return cls(
            payload_ref=envelope.payload_ref,
            run_id=run_id,
            producer_id=producer_id,
            input_ref=input_ref,
            payload_kind=envelope.kind,
            payload_schema_version=envelope.schema_version,
            clock_domain=envelope.clock_domain,
            recipe_hash=recipe_hash,
            recipe_ref=recipe_ref,
            recipe_digest=recipe_digest,
            stream_id=stream_id,
            synchronization_generation=synchronization_generation,
            anchor_policy=anchor_policy,
            coordinate_space=envelope.coordinate_space,
            producer_revision=producer_revision,
        )

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "SequencePayloadBinding":
        if not isinstance(value, Mapping):
            raise TypeError("Sequence payload binding must be a mapping.")
        input_ref = _sequence_input_ref_from_mapping(value.get("input_ref"))
        return cls(
            payload_ref=str(value.get("payload_ref") or ""),
            run_id=str(value.get("run_id") or ""),
            producer_id=str(value.get("producer_id") or ""),
            input_ref=input_ref,
            payload_kind=str(value.get("payload_kind") or ""),
            payload_schema_version=str(
                value.get("payload_schema_version")
                or value.get("payload_schema")
                or ""
            ),
            clock_domain=str(value.get("clock_domain") or ""),
            recipe_hash=str(value.get("recipe_hash") or ""),
            recipe_ref=str(value.get("recipe_ref") or ""),
            recipe_digest=str(value.get("recipe_digest") or ""),
            stream_id=str(value.get("stream_id") or "primary"),
            synchronization_generation=int(
                value.get("synchronization_generation", 0) or 0
            ),
            anchor_policy=str(
                value.get("anchor_policy") or "selection_anchor"
            ),
            alignment=str(value.get("alignment") or ""),
            anchor_frame=(
                -1
                if value.get("anchor_frame", -1) is None
                else int(value.get("anchor_frame", -1))
            ),
            coordinate_space=str(value.get("coordinate_space") or ""),
            producer_revision=str(value.get("producer_revision") or ""),
            schema_version=str(
                value.get("schema_version")
                or SEQUENCE_PAYLOAD_BINDING_SCHEMA_VERSION
            ),
        )


def _sequence_sample_ref_to_dict(
    value: SequenceTimelineSampleRef,
) -> dict[str, Any]:
    return {
        "context_digest": value.context_digest,
        "timeline_id": value.timeline_id,
        "timeline_revision": value.timeline_revision,
        "timeline_frame_index": value.timeline_frame_index,
        "schema_version": value.schema_version,
    }


def _sequence_input_ref_to_dict(
    value: SequenceInputRef,
) -> dict[str, Any]:
    if isinstance(value, SequenceFramePairRef):
        return {
            "kind": "pair",
            "reference": _sequence_sample_ref_to_dict(value.reference),
            "target": _sequence_sample_ref_to_dict(value.target),
            "anchor_role": value.anchor_role.value,
            "schema_version": value.schema_version,
        }
    if isinstance(value, SequenceWindowRef):
        return {
            "kind": "window",
            "first": _sequence_sample_ref_to_dict(value.first),
            "last": _sequence_sample_ref_to_dict(value.last),
            "anchor": _sequence_sample_ref_to_dict(value.anchor),
            "requested_start_frame": value.requested_start_frame,
            "requested_end_frame": value.requested_end_frame,
            "clipped_before": value.clipped_before,
            "clipped_after": value.clipped_after,
            "schema_version": value.schema_version,
        }
    return {
        "kind": "frame",
        **_sequence_sample_ref_to_dict(value),
    }


def _sequence_sample_ref_from_mapping(
    value: object,
) -> SequenceTimelineSampleRef:
    if not isinstance(value, Mapping):
        raise TypeError("Sequence sample ref must be a mapping.")
    return SequenceTimelineSampleRef(
        context_digest=str(value.get("context_digest") or ""),
        timeline_id=str(value.get("timeline_id") or ""),
        timeline_revision=int(value.get("timeline_revision", -1)),
        timeline_frame_index=int(value.get("timeline_frame_index", -1)),
        schema_version=str(
            value.get("schema_version") or SEQUENCE_INPUT_REF_SCHEMA_VERSION
        ),
    )


def _sequence_input_ref_from_mapping(
    value: object,
) -> SequenceInputRef:
    if not isinstance(value, Mapping):
        raise TypeError("Sequence input_ref must be a mapping.")
    kind = str(value.get("kind") or "").strip().lower()
    if kind == "pair" or (
        isinstance(value.get("reference"), Mapping)
        and isinstance(value.get("target"), Mapping)
    ):
        return SequenceFramePairRef(
            reference=_sequence_sample_ref_from_mapping(value.get("reference")),
            target=_sequence_sample_ref_from_mapping(value.get("target")),
            anchor_role=SequenceInputAnchorRole(
                str(value.get("anchor_role") or "")
            ),
            schema_version=str(
                value.get("schema_version") or SEQUENCE_INPUT_REF_SCHEMA_VERSION
            ),
        )
    if kind == "window" or (
        isinstance(value.get("first"), Mapping)
        and isinstance(value.get("last"), Mapping)
        and isinstance(value.get("anchor"), Mapping)
    ):
        return SequenceWindowRef(
            first=_sequence_sample_ref_from_mapping(value.get("first")),
            last=_sequence_sample_ref_from_mapping(value.get("last")),
            anchor=_sequence_sample_ref_from_mapping(value.get("anchor")),
            requested_start_frame=int(value.get("requested_start_frame", -1)),
            requested_end_frame=int(value.get("requested_end_frame", -1)),
            clipped_before=int(value.get("clipped_before", 0) or 0),
            clipped_after=int(value.get("clipped_after", 0) or 0),
            schema_version=str(
                value.get("schema_version") or SEQUENCE_INPUT_REF_SCHEMA_VERSION
            ),
        )
    return _sequence_sample_ref_from_mapping(value)


@dataclass(frozen=True, slots=True)
class SequenceMethodCardSnapshot:
    provider_id: str
    method_id: str
    display_name: str
    input_pattern: SequenceInputPattern
    output_kinds: tuple[str, ...]
    profile_ids: tuple[str, ...]
    available: bool
    input_policy: SequenceInputPolicy | None = None
    output_schemas: tuple[TemporalOutputSchema, ...] = ()
    unavailable_reason: str = ""
    requires_seed_bbox: bool = False
    algorithm_id: str = ""
    implementation_id: str = ""
    authoring_revision: int = 0
    parameter_revision: int = 0
    authoring_context_digest: str = ""
    recipe_digest: str = ""
    compiled_plan_digest: str = ""
    authored_artifact_ref: str = ""
    capability_ready: bool | None = None
    capability_issue_codes: tuple[str, ...] = ()
    default_execution_supported: bool = False
    default_execution_issue_codes: tuple[str, ...] = ()
    default_params: Mapping[str, Any] = field(default_factory=dict)
    provider_capability: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        schemas = tuple(self.output_schemas or ())
        if any(not isinstance(item, TemporalOutputSchema) for item in schemas):
            raise TypeError(
                "output_schemas must contain TemporalOutputSchema values."
            )
        object.__setattr__(self, "output_schemas", schemas)
        default_execution_issues = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in (self.default_execution_issue_codes or ())
                if str(item or "").strip()
            )
        )
        if self.default_execution_supported and default_execution_issues:
            raise ValueError(
                "A default-executable Sequence method cannot declare "
                "default execution issues."
            )
        if self.default_execution_supported and self.requires_seed_bbox:
            raise ValueError(
                "A seed-bound Sequence method cannot use default execution."
            )
        object.__setattr__(
            self,
            "default_execution_issue_codes",
            default_execution_issues,
        )
        object.__setattr__(
            self,
            "default_params",
            _freeze_json_value(dict(self.default_params or {})),
        )
        object.__setattr__(
            self,
            "provider_capability",
            _freeze_json_value(dict(self.provider_capability or {})),
        )


@dataclass(frozen=True, slots=True)
class SequenceTaskProfileSnapshot:
    """Resolved contribution used by the shared workspace."""

    profile_id: str
    profile_version: str
    display_name: str
    description: str
    method_ids: tuple[str, ...]
    input_patterns: tuple[SequenceInputPattern, ...]
    inventory_kind: str
    inspector_sections: tuple[str, ...]
    timeline_lanes: tuple[str, ...]
    canonical_mapping_available: bool = False
    input_capabilities: tuple[SequenceInputCapability, ...] = ()
    schema_version: str = SEQUENCE_PROFILE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        patterns = tuple(self.input_patterns or ())
        if any(
            not isinstance(item, SequenceInputPattern)
            for item in patterns
        ):
            raise TypeError(
                "input_patterns must contain SequenceInputPattern values."
            )
        if len(patterns) != len(set(patterns)):
            raise ValueError("input_patterns must be unique.")
        capabilities = tuple(self.input_capabilities or ())
        if not capabilities:
            capabilities = tuple(
                SequenceInputCapability(item, True)
                for item in patterns
            )
        if any(
            not isinstance(item, SequenceInputCapability)
            for item in capabilities
        ):
            raise TypeError(
                "input_capabilities must contain "
                "SequenceInputCapability values."
            )
        capability_patterns = tuple(
            item.input_pattern for item in capabilities
        )
        if len(capability_patterns) != len(set(capability_patterns)):
            raise ValueError(
                "input_capabilities must have unique patterns."
            )
        available_patterns = tuple(
            item.input_pattern
            for item in capabilities
            if item.available
        )
        if available_patterns != patterns:
            raise ValueError(
                "input_patterns must exactly match available input "
                "capabilities in declaration order."
            )
        object.__setattr__(self, "input_patterns", patterns)
        object.__setattr__(self, "input_capabilities", capabilities)


@dataclass(frozen=True, slots=True)
class SequenceRunRow:
    run_id: str
    processor_id: str
    status: str
    requested_count: int
    visited_count: int
    issue_count: int
    stale: bool
    stale_reason: str = ""

    @property
    def coverage_text(self) -> str:
        return f"{self.visited_count}/{self.requested_count}"


@dataclass(frozen=True, slots=True)
class SequenceRunDetail:
    run_id: str
    processor_id: str
    project_ref: str
    timeline_id: str
    timeline_revision: int
    input_snapshot_hash: str
    config_hash: str
    recipe_hash: str
    execution_scope: str
    parameter_revision: int
    implementation_id: str = ""
    runtime_id: str = ""
    authored_recipe_digest: str = ""
    compiled_plan_digest: str = ""
    capability_ready: bool | None = None
    status: str = ""
    stale: bool = False


@dataclass(frozen=True, slots=True)
class SequenceBaselineRef:
    """Transient ref to one immutable, completed ADR-017 run."""

    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    run_id: str
    input_snapshot_hash: str
    evaluation_protocol_ref: str = ""
    schema_version: str = SEQUENCE_BASELINE_REF_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name, value in (
            ("project_ref", self.project_ref),
            ("timeline_id", self.timeline_id),
            ("run_id", self.run_id),
            ("input_snapshot_hash", self.input_snapshot_hash),
        ):
            if not str(value or "").strip():
                raise ValueError(f"{name} must not be empty.")
        if self.project_revision < 0 or self.timeline_revision < 0:
            raise ValueError(
                "Baseline project/timeline revisions must be non-negative."
            )

    def matches_context(self, context: SequenceContext) -> bool:
        return bool(
            self.project_ref == context.project_ref
            and self.project_revision == context.project_revision
            and self.timeline_id == context.timeline_id
            and self.timeline_revision == context.timeline_revision
        )


@dataclass(frozen=True, slots=True)
class SequenceObservationProjection:
    """Bounded, presentation-safe observation summary for one active sample."""

    observation_ref: str
    source_frame_ref: SourceFrameRef
    sequence_number: int
    output_kind: str
    empty: bool
    payload_preview: str
    entity_ref: str = ""
    state: str = ""
    confidence: float | None = None
    payload_truncated: bool = False
    spatial_geometry: Mapping[str, Any] = field(default_factory=dict)
    typed_values: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not str(self.observation_ref or "").strip():
            raise ValueError("observation_ref must not be empty.")
        if not isinstance(self.source_frame_ref, SourceFrameRef):
            raise TypeError("source_frame_ref must be a SourceFrameRef.")
        if self.sequence_number < 0:
            raise ValueError("sequence_number must be non-negative.")
        if not str(self.output_kind or "").strip():
            raise ValueError("output_kind must not be empty.")
        if len(self.payload_preview) > 512:
            raise ValueError("payload_preview exceeds the presentation budget.")
        geometry = _freeze_json_value(self.spatial_geometry)
        if not isinstance(geometry, Mapping):
            raise TypeError("spatial_geometry must be a mapping.")
        object.__setattr__(self, "spatial_geometry", geometry)
        typed_values = _freeze_json_value(self.typed_values)
        if not isinstance(typed_values, Mapping):
            raise TypeError("typed_values must be a mapping.")
        if len(json.dumps(_plain_json_value(typed_values), ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")) > 8192:
            raise ValueError("typed_values exceeds its bounded evidence contract.")
        object.__setattr__(self, "typed_values", typed_values)


@dataclass(frozen=True, slots=True)
class SequenceSampleProjection:
    """All bounded observations placed at one visible timeline sample."""

    timeline_frame_index: int
    sequence_number: int
    observations: tuple[SequenceObservationProjection, ...] = ()
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0:
            raise ValueError("timeline_frame_index must be non-negative.")
        if self.sequence_number < 0:
            raise ValueError("sequence_number must be non-negative.")
        object.__setattr__(self, "observations", tuple(self.observations))
        object.__setattr__(
            self,
            "issue_codes",
            tuple(dict.fromkeys(str(item) for item in self.issue_codes if item)),
        )


@dataclass(frozen=True, slots=True)
class SequenceTimelinePoint:
    """Small viewport row; it never embeds observation payloads."""

    timeline_frame_index: int
    sequence_number: int
    observation_count: int
    output_kinds: tuple[str, ...] = ()
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0:
            raise ValueError("timeline_frame_index must be non-negative.")
        if self.sequence_number < 0:
            raise ValueError("sequence_number must be non-negative.")
        if self.observation_count < 0:
            raise ValueError("observation_count must be non-negative.")
        object.__setattr__(
            self,
            "output_kinds",
            tuple(dict.fromkeys(str(item) for item in self.output_kinds if item)),
        )
        object.__setattr__(
            self,
            "issue_codes",
            tuple(dict.fromkeys(str(item) for item in self.issue_codes if item)),
        )


@dataclass(frozen=True, slots=True)
class SequenceOutputColumn:
    path: str
    label: str
    value_kind: str
    unit: str = ""

    def __post_init__(self) -> None:
        if not str(self.path or "").strip():
            raise ValueError("Sequence output column path must not be empty.")
        if not str(self.label or "").strip():
            raise ValueError("Sequence output column label must not be empty.")


@dataclass(frozen=True, slots=True)
class SequenceOutputRow:
    timeline_frame_index: int
    sequence_number: int
    values: tuple[Any, ...]
    selected: bool = False
    empty: bool = False

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0 or self.sequence_number < 0:
            raise ValueError(
                "Sequence output row frame/sequence must be non-negative."
            )
        normalized = tuple(self.values)
        for value in normalized:
            if value is None or isinstance(value, (bool, int, str)):
                continue
            if isinstance(value, float) and math.isfinite(value):
                continue
            raise TypeError(
                "Sequence output rows accept only finite scalar values."
            )
        object.__setattr__(self, "values", normalized)


@dataclass(frozen=True, slots=True)
class SequenceEventInterval:
    """One schema-bound event interval clipped to the selected window."""

    event_id: str
    event_type: str
    start_frame: int
    end_frame: int
    first_sequence: int
    last_sequence: int
    observation_count: int
    terminal_state: str
    clipped_before: bool = False
    clipped_after: bool = False
    selected: bool = False

    def __post_init__(self) -> None:
        if not str(self.event_id or "").strip():
            raise ValueError("Sequence event_id must not be empty.")
        if not str(self.event_type or "").strip():
            raise ValueError("Sequence event_type must not be empty.")
        if self.start_frame < 0 or self.end_frame < self.start_frame:
            raise ValueError("Sequence event frame interval is invalid.")
        if (
            self.first_sequence < 0
            or self.last_sequence < self.first_sequence
        ):
            raise ValueError("Sequence event sequence interval is invalid.")
        if self.observation_count <= 0:
            raise ValueError(
                "Sequence event observation_count must be positive."
            )
        if not str(self.terminal_state or "").strip():
            raise ValueError("Sequence event terminal_state is required.")


@dataclass(frozen=True, slots=True)
class SequencePlotPoint:
    timeline_frame_index: int
    sequence_number: int
    value: float
    selected: bool = False

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0 or self.sequence_number < 0:
            raise ValueError(
                "Sequence plot point frame/sequence must be non-negative."
            )
        value = float(self.value)
        if not math.isfinite(value):
            raise ValueError("Sequence plot point value must be finite.")
        object.__setattr__(self, "value", value)


@dataclass(frozen=True, slots=True)
class SequencePlotSeries:
    path: str
    label: str
    unit: str
    points: tuple[SequencePlotPoint, ...]

    def __post_init__(self) -> None:
        if not str(self.path or "").strip():
            raise ValueError("Sequence plot series path must not be empty.")
        if not str(self.label or "").strip():
            raise ValueError("Sequence plot series label must not be empty.")
        points = tuple(self.points)
        if not points:
            raise ValueError("Sequence plot series must contain a point.")
        object.__setattr__(self, "points", points)


@dataclass(frozen=True, slots=True)
class SequenceBooleanPoint:
    """Exact persisted Boolean value; None means missing, never false."""

    timeline_frame_index: int
    sequence_number: int
    value: bool | None
    selected: bool = False

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0 or self.sequence_number < 0:
            raise ValueError("Boolean point frame/sequence must be non-negative.")
        if self.value is not None and not isinstance(self.value, bool):
            raise TypeError("Boolean point value must be bool or None.")


@dataclass(frozen=True, slots=True)
class SequenceBooleanLane:
    path: str
    label: str
    points: tuple[SequenceBooleanPoint, ...]

    def __post_init__(self) -> None:
        if not str(self.path or "").strip() or not str(self.label or "").strip():
            raise ValueError("Boolean lane requires a path and label.")
        points = tuple(self.points)
        if not points or any(not isinstance(point, SequenceBooleanPoint) for point in points):
            raise TypeError("Boolean lane requires typed Boolean points.")
        object.__setattr__(self, "points", points)


@dataclass(frozen=True, slots=True)
class SequenceTrajectoryPoint:
    timeline_frame_index: int
    sequence_number: int
    x: float
    y: float
    segment_index: int = 0
    selected: bool = False
    state: str = ""

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0 or self.sequence_number < 0:
            raise ValueError(
                "Sequence trajectory point frame/sequence must be "
                "non-negative."
            )
        if self.segment_index < 0:
            raise ValueError(
                "Sequence trajectory segment index must be non-negative."
            )
        x = float(self.x)
        y = float(self.y)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError(
                "Sequence trajectory coordinates must be finite."
            )
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)
        object.__setattr__(self, "state", str(self.state or "").strip())


@dataclass(frozen=True, slots=True)
class SequenceTransform2DSample:
    """Validated selected transform without exposing its payload mapping."""

    timeline_frame_index: int
    sequence_number: int
    transform_kind: str
    model: str
    direction: str
    source_space: str
    target_space: str
    translation_unit: str
    rotation_unit: str
    frame_convention: str
    matrix: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    valid: bool
    source_frame_ordinal: int | None = None
    target_frame_ordinal: int | None = None
    overlap_ratio: float | None = None
    inlier_count: int = 0
    sample_count: int = 0
    residual: float | None = None

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0 or self.sequence_number < 0:
            raise ValueError(
                "Sequence transform frame/sequence must be non-negative."
            )
        normalized_text = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "transform_kind",
                "model",
                "direction",
                "source_space",
                "target_space",
                "translation_unit",
                "rotation_unit",
                "frame_convention",
            )
        }
        if any(not value for value in normalized_text.values()):
            raise ValueError(
                "Sequence transform contract fields must not be empty."
            )
        if not isinstance(self.valid, bool):
            raise TypeError("Sequence transform valid must be a boolean.")
        try:
            matrix = tuple(
                tuple(float(value) for value in row)
                for row in self.matrix
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise TypeError(
                "Sequence transform matrix must contain numeric values."
            ) from exc
        if len(matrix) != 3 or any(len(row) != 3 for row in matrix):
            raise ValueError(
                "Sequence transform matrix must be exactly 3x3."
            )
        if any(
            not math.isfinite(value)
            for row in matrix
            for value in row
        ):
            raise ValueError(
                "Sequence transform matrix values must be finite."
            )
        ordinals = (
            self.source_frame_ordinal,
            self.target_frame_ordinal,
        )
        if any(item is not None and item < 0 for item in ordinals):
            raise ValueError(
                "Sequence transform frame ordinals must be non-negative."
            )
        if self.inlier_count < 0 or self.sample_count < 0:
            raise ValueError(
                "Sequence transform counts must be non-negative."
            )
        if self.inlier_count > self.sample_count:
            raise ValueError(
                "Sequence transform inlier count exceeds sample count."
            )
        overlap_ratio = (
            None
            if self.overlap_ratio is None
            else float(self.overlap_ratio)
        )
        if (
            overlap_ratio is not None
            and (
                not math.isfinite(overlap_ratio)
                or not 0.0 <= overlap_ratio <= 1.0
            )
        ):
            raise ValueError(
                "Sequence transform overlap ratio must be in [0, 1]."
            )
        residual = (
            None if self.residual is None else float(self.residual)
        )
        if (
            residual is not None
            and (not math.isfinite(residual) or residual < 0.0)
        ):
            raise ValueError(
                "Sequence transform residual must be finite and non-negative."
            )
        for name, value in normalized_text.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, "matrix", matrix)
        object.__setattr__(self, "overlap_ratio", overlap_ratio)
        object.__setattr__(self, "residual", residual)

    @property
    def translation_x(self) -> float:
        return self.matrix[0][2]

    @property
    def translation_y(self) -> float:
        return self.matrix[1][2]

    @property
    def rotation_radians(self) -> float:
        return math.atan2(self.matrix[1][0], self.matrix[0][0])

    @property
    def scale(self) -> float:
        return math.hypot(self.matrix[0][0], self.matrix[1][0])


@dataclass(frozen=True, slots=True)
class SequencePose3DSample:
    """Validated selected SE(3) pose with explicit calibration and scale."""

    timeline_frame_index: int
    sequence_number: int
    pose_kind: str
    direction: str
    source_space: str
    target_space: str
    translation_unit: str
    rotation_unit: str
    scale_status: str
    frame_convention: str
    calibration_ref: str
    trajectory_x_axis: str
    trajectory_y_axis: str
    matrix: tuple[
        tuple[float, float, float, float],
        tuple[float, float, float, float],
        tuple[float, float, float, float],
        tuple[float, float, float, float],
    ]
    valid: bool
    source_frame_ordinal: int | None = None
    target_frame_ordinal: int | None = None
    inlier_count: int = 0
    sample_count: int = 0
    residual: float | None = None

    def __post_init__(self) -> None:
        if self.timeline_frame_index < 0 or self.sequence_number < 0:
            raise ValueError(
                "Sequence pose frame/sequence must be non-negative."
            )
        normalized_text = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "pose_kind",
                "direction",
                "source_space",
                "target_space",
                "translation_unit",
                "rotation_unit",
                "scale_status",
                "frame_convention",
                "calibration_ref",
                "trajectory_x_axis",
                "trajectory_y_axis",
            )
        }
        if any(not value for value in normalized_text.values()):
            raise ValueError("Sequence pose contract fields must not be empty.")
        axes = (
            normalized_text["trajectory_x_axis"],
            normalized_text["trajectory_y_axis"],
        )
        if (
            any(axis not in {"x", "y", "z"} for axis in axes)
            or axes[0] == axes[1]
        ):
            raise ValueError(
                "Sequence pose trajectory axes must be distinct x/y/z axes."
            )
        if not isinstance(self.valid, bool):
            raise TypeError("Sequence pose valid must be a boolean.")
        try:
            matrix = tuple(
                tuple(float(value) for value in row)
                for row in self.matrix
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise TypeError(
                "Sequence pose matrix must contain numeric values."
            ) from exc
        if len(matrix) != 4 or any(len(row) != 4 for row in matrix):
            raise ValueError("Sequence pose matrix must be exactly 4x4.")
        if any(
            not math.isfinite(value)
            for row in matrix
            for value in row
        ):
            raise ValueError("Sequence pose matrix values must be finite.")
        if any(
            item is not None and item < 0
            for item in (
                self.source_frame_ordinal,
                self.target_frame_ordinal,
            )
        ):
            raise ValueError(
                "Sequence pose frame ordinals must be non-negative."
            )
        if (
            self.inlier_count < 0
            or self.sample_count < 0
            or self.inlier_count > self.sample_count
        ):
            raise ValueError("Sequence pose counts are invalid.")
        residual = (
            None if self.residual is None else float(self.residual)
        )
        if (
            residual is not None
            and (not math.isfinite(residual) or residual < 0.0)
        ):
            raise ValueError(
                "Sequence pose residual must be finite and non-negative."
            )
        for name, value in normalized_text.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, "matrix", matrix)
        object.__setattr__(self, "residual", residual)

    @property
    def translation_x(self) -> float:
        return self.matrix[0][3]

    @property
    def translation_y(self) -> float:
        return self.matrix[1][3]

    @property
    def translation_z(self) -> float:
        return self.matrix[2][3]

    def trajectory_coordinates(self) -> tuple[float, float]:
        coordinates = {
            "x": self.translation_x,
            "y": self.translation_y,
            "z": self.translation_z,
        }
        return (
            coordinates[self.trajectory_x_axis],
            coordinates[self.trajectory_y_axis],
        )


@dataclass(frozen=True, slots=True)
class SequenceOutputPresentation:
    """Schema-validated typed view over one bounded result slice."""

    status: SequencePresentationStatus
    view_kind: SequenceOutputViewKind
    output_kind: str
    schema_version: str
    alignment: str
    coordinate_space: str
    clock_domain: str
    input_kind: str
    input_start_frame: int
    input_end_frame: int
    anchor_frame: int
    columns: tuple[SequenceOutputColumn, ...] = ()
    rows: tuple[SequenceOutputRow, ...] = ()
    event_intervals: tuple[SequenceEventInterval, ...] = ()
    series: tuple[SequencePlotSeries, ...] = ()
    boolean_lanes: tuple[SequenceBooleanLane, ...] = ()
    trajectory_points: tuple[SequenceTrajectoryPoint, ...] = ()
    trajectory_gap_frames: tuple[int, ...] = ()
    trajectory_kind: str = ""
    calibration_required: bool = False
    calibration_ref: str = ""
    transform_2d_expected: bool = False
    transform_2d: SequenceTransform2DSample | None = None
    pose_3d_expected: bool = False
    pose_3d: SequencePose3DSample | None = None
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    payload_bindings: tuple[SequencePayloadBinding, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        view_kind = (
            self.view_kind
            if isinstance(self.view_kind, SequenceOutputViewKind)
            else SequenceOutputViewKind(str(self.view_kind))
        )
        if not str(self.output_kind or "").strip():
            raise ValueError("Sequence output presentation needs output_kind.")
        if not str(self.schema_version or "").strip():
            raise ValueError(
                "Sequence output presentation needs schema_version."
            )
        if self.input_start_frame < 0:
            raise ValueError("input_start_frame must be non-negative.")
        if self.input_end_frame < self.input_start_frame:
            raise ValueError("input_end_frame precedes input_start_frame.")
        if not self.input_start_frame <= self.anchor_frame <= self.input_end_frame:
            raise ValueError("anchor_frame must be inside the typed input.")
        columns = tuple(self.columns)
        rows = tuple(self.rows)
        event_intervals = tuple(self.event_intervals)
        series = tuple(self.series)
        boolean_lanes = tuple(self.boolean_lanes)
        if any(not isinstance(item, SequenceBooleanLane) for item in boolean_lanes):
            raise TypeError("boolean_lanes must contain SequenceBooleanLane values.")
        trajectory_points = tuple(self.trajectory_points)
        trajectory_gap_frames = tuple(
            dict.fromkeys(int(item) for item in self.trajectory_gap_frames)
        )
        if any(item < 0 for item in trajectory_gap_frames):
            raise ValueError(
                "Trajectory gap frames must be non-negative."
            )
        if any(len(item.values) != len(columns) for item in rows):
            raise ValueError(
                "Sequence output row width does not match its columns."
            )
        if any(
            not isinstance(item, SequenceEventInterval)
            for item in event_intervals
        ):
            raise TypeError(
                "event_intervals must contain SequenceEventInterval values."
            )
        if event_intervals and self.alignment != "segment":
            raise ValueError(
                "Event intervals require segment-aligned output."
            )
        if view_kind is SequenceOutputViewKind.PLOT and not (series or boolean_lanes) and (
            status in {
                SequencePresentationStatus.READY,
                SequencePresentationStatus.PARTIAL,
            }
        ):
            raise ValueError("Ready plot presentation requires a series.")
        if (
            view_kind is SequenceOutputViewKind.TRAJECTORY
            and not trajectory_points
            and status
            in {
                SequencePresentationStatus.READY,
                SequencePresentationStatus.PARTIAL,
            }
        ):
            raise ValueError(
                "Ready trajectory presentation requires trajectory points."
            )
        trajectory_kind = str(self.trajectory_kind or "").strip()
        if (
            view_kind is SequenceOutputViewKind.TRAJECTORY
            and not trajectory_kind
        ):
            raise ValueError(
                "Trajectory presentation requires trajectory_kind."
            )
        calibration_ref = str(self.calibration_ref or "").strip()
        if self.calibration_required and not calibration_ref and status in {
            SequencePresentationStatus.READY,
            SequencePresentationStatus.PARTIAL,
        }:
            raise ValueError(
                "Ready calibration-required trajectory needs calibration_ref."
            )
        transform_2d = self.transform_2d
        if (
            transform_2d is not None
            and not isinstance(transform_2d, SequenceTransform2DSample)
        ):
            raise TypeError(
                "transform_2d must be a SequenceTransform2DSample."
            )
        if (
            transform_2d is not None
            and transform_2d.timeline_frame_index != self.anchor_frame
        ):
            raise ValueError(
                "Selected transform must match the presentation anchor."
            )
        transform_2d_expected = bool(self.transform_2d_expected)
        if transform_2d is not None and not transform_2d_expected:
            raise ValueError(
                "Transform sample requires an advertised transform contract."
            )
        if (
            transform_2d_expected
            and transform_2d is None
            and status
            in {
                SequencePresentationStatus.READY,
                SequencePresentationStatus.PARTIAL,
            }
        ):
            raise ValueError(
                "Ready transform-capable presentation needs a transform."
            )
        pose_3d = self.pose_3d
        if (
            pose_3d is not None
            and not isinstance(pose_3d, SequencePose3DSample)
        ):
            raise TypeError("pose_3d must be a SequencePose3DSample.")
        if (
            pose_3d is not None
            and pose_3d.timeline_frame_index != self.anchor_frame
        ):
            raise ValueError(
                "Selected pose must match the presentation anchor."
            )
        pose_3d_expected = bool(self.pose_3d_expected)
        if pose_3d is not None and not pose_3d_expected:
            raise ValueError(
                "Pose sample requires an advertised pose contract."
            )
        if (
            pose_3d_expected
            and pose_3d is None
            and status
            in {
                SequencePresentationStatus.READY,
                SequencePresentationStatus.PARTIAL,
            }
        ):
            raise ValueError(
                "Ready pose-capable presentation needs a pose."
            )
        payload_bindings = tuple(self.payload_bindings)
        if any(
            not isinstance(item, SequencePayloadBinding)
            for item in payload_bindings
        ):
            raise TypeError(
                "payload_bindings must contain SequencePayloadBinding values."
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "view_kind", view_kind)
        object.__setattr__(self, "columns", columns)
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "event_intervals", event_intervals)
        object.__setattr__(self, "series", series)
        object.__setattr__(self, "boolean_lanes", boolean_lanes)
        object.__setattr__(
            self,
            "trajectory_points",
            trajectory_points,
        )
        object.__setattr__(
            self,
            "trajectory_gap_frames",
            trajectory_gap_frames,
        )
        object.__setattr__(self, "trajectory_kind", trajectory_kind)
        object.__setattr__(
            self,
            "calibration_required",
            bool(self.calibration_required),
        )
        object.__setattr__(self, "calibration_ref", calibration_ref)
        object.__setattr__(
            self,
            "transform_2d_expected",
            transform_2d_expected,
        )
        object.__setattr__(self, "transform_2d", transform_2d)
        object.__setattr__(
            self,
            "pose_3d_expected",
            pose_3d_expected,
        )
        object.__setattr__(self, "pose_3d", pose_3d)
        object.__setattr__(self, "payload_bindings", payload_bindings)
        object.__setattr__(
            self,
            "issue_codes",
            tuple(
                dict.fromkeys(
                    str(item).strip()
                    for item in self.issue_codes
                    if str(item).strip()
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class SequenceResultPresentation:
    """Project-bound bounded view model consumed by reusable result viewers."""

    context_digest: str
    run_id: str
    status: SequencePresentationStatus
    viewport_start: int
    viewport_end: int
    anchor_frame: int
    active_samples: tuple[SequenceSampleProjection, ...] = ()
    timeline_points: tuple[SequenceTimelinePoint, ...] = ()
    output_presentation: SequenceOutputPresentation | None = None
    message: str = ""
    run_status: str = ""
    downsampled: bool = False
    viewport_clipped: bool = False
    schema_version: str = SEQUENCE_PRESENTATION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not str(self.context_digest or "").strip():
            raise ValueError("context_digest must not be empty.")
        if self.viewport_start < 0:
            raise ValueError("viewport_start must be non-negative.")
        if self.viewport_end < self.viewport_start:
            raise ValueError("viewport_end must not precede viewport_start.")
        # A user may pan away from the selected playhead.  The anchor remains
        # the linked-selection identity even when it is temporarily outside
        # the bounded visible viewport.
        try:
            normalized_status = (
                self.status
                if isinstance(self.status, SequencePresentationStatus)
                else SequencePresentationStatus(str(self.status))
            )
        except ValueError as exc:
            raise ValueError(
                f"Unsupported Sequence presentation status: {self.status!r}."
            ) from exc
        object.__setattr__(self, "status", normalized_status)
        object.__setattr__(self, "active_samples", tuple(self.active_samples))
        object.__setattr__(self, "timeline_points", tuple(self.timeline_points))
        if (
            self.output_presentation is not None
            and not isinstance(
                self.output_presentation,
                SequenceOutputPresentation,
            )
        ):
            raise TypeError(
                "output_presentation must be a SequenceOutputPresentation."
            )

    @property
    def active_observations(self) -> tuple[SequenceObservationProjection, ...]:
        """Return only outputs aligned to the exact selected input anchor."""

        return tuple(
            observation
            for sample in self.active_samples
            if sample.timeline_frame_index == self.anchor_frame
            for observation in sample.observations
        )

@dataclass(frozen=True, slots=True)
class SequenceTrackStateSpan:
    state: str
    first_sequence: int
    last_sequence: int
    start_frame: int
    end_frame: int
    observation_count: int

    def __post_init__(self) -> None:
        if not str(self.state or "").strip():
            raise ValueError("state must not be empty.")
        if self.first_sequence < 0:
            raise ValueError("first_sequence must be non-negative.")
        if self.last_sequence < self.first_sequence:
            raise ValueError("last_sequence must not precede first_sequence.")
        if self.start_frame < 0:
            raise ValueError("start_frame must be non-negative.")
        if self.end_frame < self.start_frame:
            raise ValueError("end_frame must not precede start_frame.")
        if self.observation_count <= 0:
            raise ValueError("observation_count must be positive.")


@dataclass(frozen=True, slots=True)
class SequenceTrackRow:
    track_id: str
    output_kind: str
    first_sequence: int
    last_sequence: int
    observation_count: int
    lost_count: int
    keyframe_count: int
    last_state: str
    tracked_count: int = 0
    empty_count: int = 0
    confidence_count: int = 0
    mean_confidence: float | None = None
    minimum_confidence: float | None = None
    maximum_confidence: float | None = None
    state_spans: tuple[SequenceTrackStateSpan, ...] = ()
    lifecycle_truncated: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "state_spans", tuple(self.state_spans))

    @property
    def coverage_text(self) -> str:
        return (
            f"{self.observation_count} · "
            f"{self.first_sequence}–{self.last_sequence}"
        )


@dataclass(frozen=True, slots=True)
class SequenceOutputChannelRow:
    output_kind: str
    first_sequence: int
    last_sequence: int
    observation_count: int
    empty_count: int
    entity_count: int
    confidence_count: int = 0
    mean_confidence: float | None = None
    minimum_confidence: float | None = None
    maximum_confidence: float | None = None


@dataclass(frozen=True, slots=True)
class SequenceOutputComparisonRow:
    """Schema-aware aggregate diff for one bounded result-catalog channel."""

    output_kind: str
    status: SequencePresentationStatus
    schema_compatible: bool
    baseline: SequenceOutputChannelRow | None
    candidate: SequenceOutputChannelRow | None
    baseline_schema_version: str = ""
    candidate_schema_version: str = ""
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.output_kind or "").strip():
            raise ValueError("output_kind must not be empty.")
        if not isinstance(self.status, SequencePresentationStatus):
            raise TypeError("status must be a SequencePresentationStatus.")
        if self.baseline is None and self.candidate is None:
            raise ValueError(
                "An output comparison requires a baseline or candidate row."
            )
        for row in (self.baseline, self.candidate):
            if row is not None and row.output_kind != self.output_kind:
                raise ValueError(
                    "Output comparison row kind does not match its catalog row."
                )
        object.__setattr__(
            self,
            "issue_codes",
            tuple(
                dict.fromkeys(
                    str(item).strip()
                    for item in self.issue_codes
                    if str(item).strip()
                )
            ),
        )

    @property
    def observation_delta(self) -> int | None:
        if self.baseline is None or self.candidate is None:
            return None
        return (
            self.candidate.observation_count
            - self.baseline.observation_count
        )

    @property
    def empty_delta(self) -> int | None:
        if self.baseline is None or self.candidate is None:
            return None
        return self.candidate.empty_count - self.baseline.empty_count

    @property
    def entity_delta(self) -> int | None:
        if self.baseline is None or self.candidate is None:
            return None
        return self.candidate.entity_count - self.baseline.entity_count

    @property
    def mean_confidence_delta(self) -> float | None:
        if (
            self.baseline is None
            or self.candidate is None
            or self.baseline.mean_confidence is None
            or self.candidate.mean_confidence is None
        ):
            return None
        return (
            self.candidate.mean_confidence
            - self.baseline.mean_confidence
        )


@dataclass(frozen=True, slots=True)
class SequenceSampleComparisonValue:
    """One schema field compared at the exact selected input anchor."""

    column: SequenceOutputColumn
    baseline_value: Any
    candidate_value: Any

    def __post_init__(self) -> None:
        if not isinstance(self.column, SequenceOutputColumn):
            raise TypeError("column must be a SequenceOutputColumn.")
        for name, value in (
            ("baseline_value", self.baseline_value),
            ("candidate_value", self.candidate_value),
        ):
            if value is None or isinstance(value, (bool, int, str)):
                continue
            if isinstance(value, float) and math.isfinite(value):
                continue
            raise TypeError(
                f"{name} must be a finite scalar value or None."
            )

    @property
    def changed(self) -> bool:
        return self.baseline_value != self.candidate_value

    @property
    def delta(self) -> int | float | None:
        baseline = self.baseline_value
        candidate = self.candidate_value
        if (
            baseline is None
            or candidate is None
            or isinstance(baseline, bool)
            or isinstance(candidate, bool)
            or not isinstance(baseline, (int, float))
            or not isinstance(candidate, (int, float))
        ):
            return None
        value = candidate - baseline
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value


@dataclass(frozen=True, slots=True)
class SequenceSampleComparison:
    """Bounded schema-aware A/B diff over the shared selected input."""

    baseline_ref: SequenceBaselineRef
    candidate_run_id: str
    status: SequencePresentationStatus
    output_kind: str
    view_kind: SequenceOutputViewKind
    input_kind: str
    input_start_frame: int
    input_end_frame: int
    anchor_frame: int
    values: tuple[SequenceSampleComparisonValue, ...] = ()
    delta_series: tuple[SequencePlotSeries, ...] = ()
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    classification: str = "exploratory"
    schema_version: str = SEQUENCE_SAMPLE_COMPARISON_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.baseline_ref, SequenceBaselineRef):
            raise TypeError("baseline_ref must be a SequenceBaselineRef.")
        if not str(self.candidate_run_id or "").strip():
            raise ValueError("candidate_run_id must not be empty.")
        if not isinstance(self.status, SequencePresentationStatus):
            raise TypeError("status must be a SequencePresentationStatus.")
        if not str(self.output_kind or "").strip():
            raise ValueError("output_kind must not be empty.")
        if not isinstance(self.view_kind, SequenceOutputViewKind):
            raise TypeError("view_kind must be a SequenceOutputViewKind.")
        if self.input_start_frame < 0:
            raise ValueError("input_start_frame must be non-negative.")
        if self.input_end_frame < self.input_start_frame:
            raise ValueError("input_end_frame precedes input_start_frame.")
        if not self.input_start_frame <= self.anchor_frame <= self.input_end_frame:
            raise ValueError("anchor_frame must be inside the compared input.")
        if self.classification != "exploratory":
            raise ValueError(
                "Sequence sample comparison is exploratory, not qualification."
            )
        values = tuple(self.values)
        delta_series = tuple(self.delta_series)
        if any(
            not isinstance(item, SequenceSampleComparisonValue)
            for item in values
        ):
            raise TypeError(
                "values must contain SequenceSampleComparisonValue values."
            )
        if any(
            not isinstance(item, SequencePlotSeries)
            for item in delta_series
        ):
            raise TypeError(
                "delta_series must contain SequencePlotSeries values."
            )
        if (
            self.view_kind is SequenceOutputViewKind.TABLE
            and self.status
            in {
                SequencePresentationStatus.READY,
                SequencePresentationStatus.PARTIAL,
            }
            and not values
        ):
            raise ValueError(
                "Ready table sample comparison requires typed values."
            )
        if (
            self.view_kind is SequenceOutputViewKind.PLOT
            and self.status
            in {
                SequencePresentationStatus.READY,
                SequencePresentationStatus.PARTIAL,
            }
            and not delta_series
        ):
            raise ValueError(
                "Ready plot sample comparison requires delta series."
            )
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "delta_series", delta_series)
        object.__setattr__(
            self,
            "issue_codes",
            tuple(
                dict.fromkeys(
                    str(item).strip()
                    for item in self.issue_codes
                    if str(item).strip()
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class SequenceRunComparison:
    """Exploratory, immutable-run comparison; never a qualification record."""

    baseline_ref: SequenceBaselineRef
    candidate_run_id: str
    status: SequencePresentationStatus
    input_compatible: bool
    baseline_status: str
    candidate_status: str
    baseline_recipe_hash: str
    candidate_recipe_hash: str
    baseline_implementation_id: str
    candidate_implementation_id: str
    output_rows: tuple[SequenceOutputComparisonRow, ...] = ()
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    classification: str = "exploratory"
    schema_version: str = SEQUENCE_COMPARISON_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.baseline_ref, SequenceBaselineRef):
            raise TypeError("baseline_ref must be a SequenceBaselineRef.")
        if not str(self.candidate_run_id or "").strip():
            raise ValueError("candidate_run_id must not be empty.")
        if not isinstance(self.status, SequencePresentationStatus):
            raise TypeError("status must be a SequencePresentationStatus.")
        if self.classification != "exploratory":
            raise ValueError(
                "Sequence run comparison is exploratory, not qualification."
            )
        object.__setattr__(self, "output_rows", tuple(self.output_rows))
        object.__setattr__(
            self,
            "issue_codes",
            tuple(
                dict.fromkeys(
                    str(item).strip()
                    for item in self.issue_codes
                    if str(item).strip()
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class SequenceEntityRow:
    entity_id: str
    output_kind: str
    first_sequence: int
    last_sequence: int
    observation_count: int
    tracked_count: int
    lost_count: int
    empty_count: int
    keyframe_count: int
    last_state: str
    entity_type: str = ""
    start_frame: int | None = None
    end_frame: int | None = None
    confidence_count: int = 0
    mean_confidence: float | None = None
    minimum_confidence: float | None = None
    maximum_confidence: float | None = None
    lifecycle_truncated: bool = False

    def __post_init__(self) -> None:
        if (self.start_frame is None) != (self.end_frame is None):
            raise ValueError(
                "Sequence entity Timeline bounds must be both set or absent."
            )
        if (
            self.start_frame is not None
            and (
                self.start_frame < 0
                or self.end_frame < self.start_frame
            )
        ):
            raise ValueError("Sequence entity Timeline bounds are invalid.")

    @property
    def is_event(self) -> bool:
        return self.output_kind == "temporal_event"


@dataclass(frozen=True, slots=True)
class SequenceIssueRow:
    code: str
    severity: str
    occurrence_count: int
    first_sequence: int | None
    last_sequence: int | None
    unscoped_count: int
    message_preview: str
    message_truncated: bool = False
    evidence_ref: str = ""

    @property
    def sequence_text(self) -> str:
        if self.first_sequence is None:
            return "run"
        if self.first_sequence == self.last_sequence:
            return str(self.first_sequence)
        return f"{self.first_sequence}–{self.last_sequence}"


@dataclass(frozen=True, slots=True)
class SequenceOutputChannelPage:
    items: tuple[SequenceOutputChannelRow, ...]
    next_cursor: str
    total_count: int


@dataclass(frozen=True, slots=True)
class SequenceEntityPage:
    items: tuple[SequenceEntityRow, ...]
    next_cursor: str
    total_count: int


@dataclass(frozen=True, slots=True)
class SequenceIssuePage:
    items: tuple[SequenceIssueRow, ...]
    next_cursor: str
    total_count: int


@dataclass(frozen=True, slots=True)
class SequenceResultInventory:
    run_id: str
    output_channels: tuple[SequenceOutputChannelRow, ...] = ()
    entities: tuple[SequenceEntityRow, ...] = ()
    issues: tuple[SequenceIssueRow, ...] = ()
    output_next_cursor: str = ""
    entity_next_cursor: str = ""
    issue_next_cursor: str = ""
    output_total_count: int = 0
    entity_total_count: int = 0
    issue_total_count: int = 0
    issue_severity: str = ""
    message: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "output_channels",
            tuple(self.output_channels),
        )
        object.__setattr__(self, "entities", tuple(self.entities))
        object.__setattr__(self, "issues", tuple(self.issues))


@dataclass(frozen=True, slots=True)
class SequenceQualificationMetricObservation:
    """Bounded metric evidence supplied by the Plan 40 owner."""

    metric_ref: str
    dataset_slice_ref: str
    threshold_ref: str
    value: float
    unit: str
    sample_count: int
    decision: str
    confidence_lower: float | None = None
    confidence_upper: float | None = None

    def __post_init__(self) -> None:
        values = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "metric_ref",
                "dataset_slice_ref",
                "threshold_ref",
                "unit",
                "decision",
            )
        }
        if any(not value for value in values.values()):
            raise ValueError(
                "Qualification metric observation identity is incomplete."
            )
        try:
            metric_value = float(self.value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise TypeError(
                "Qualification metric value must be numeric."
            ) from exc
        if not math.isfinite(metric_value):
            raise ValueError("Qualification metric value must be finite.")
        if (
            isinstance(self.sample_count, bool)
            or not isinstance(self.sample_count, int)
            or self.sample_count <= 0
        ):
            raise ValueError(
                "Qualification metric sample_count must be positive."
            )
        bounds = (self.confidence_lower, self.confidence_upper)
        if (bounds[0] is None) != (bounds[1] is None):
            raise ValueError(
                "Qualification metric confidence bounds must be paired."
            )
        normalized_bounds: tuple[float | None, float | None] = (None, None)
        if bounds[0] is not None:
            try:
                lower = float(bounds[0])
                upper = float(bounds[1])
            except (TypeError, ValueError, OverflowError) as exc:
                raise TypeError(
                    "Qualification metric confidence bounds must be numeric."
                ) from exc
            if (
                not math.isfinite(lower)
                or not math.isfinite(upper)
                or lower > metric_value
                or metric_value > upper
            ):
                raise ValueError(
                    "Qualification metric confidence bounds are invalid."
                )
            normalized_bounds = (lower, upper)
        for name, value in values.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, "value", metric_value)
        object.__setattr__(self, "confidence_lower", normalized_bounds[0])
        object.__setattr__(self, "confidence_upper", normalized_bounds[1])


@dataclass(frozen=True, slots=True)
class SequenceQualificationRecordProjection:
    """Typed, owner-supplied qualification state for one experiment."""

    experiment_id: str
    record_ref: str
    status: SequencePresentationStatus
    capability_key: str = ""
    environment_profile_ref: str = ""
    environment_qualification_ref: str = ""
    threshold_profile_ref: str = ""
    evaluation_state: str = ""
    decision: str = ""
    validity_state: str = ""
    metric_observations: tuple[
        SequenceQualificationMetricObservation, ...
    ] = ()
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        experiment_id = str(self.experiment_id or "").strip()
        record_ref = str(self.record_ref or "").strip()
        if not experiment_id:
            raise ValueError("experiment_id is required.")
        if not record_ref:
            raise ValueError("record_ref is required.")
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        values = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "capability_key",
                "environment_profile_ref",
                "environment_qualification_ref",
                "threshold_profile_ref",
                "evaluation_state",
                "decision",
                "validity_state",
                "message",
            )
        }
        issue_codes = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        metric_observations = tuple(self.metric_observations or ())
        if len(metric_observations) > 64 or any(
            not isinstance(item, SequenceQualificationMetricObservation)
            for item in metric_observations
        ):
            raise TypeError(
                "Qualification metric observations are invalid."
            )
        if len(issue_codes) > 32:
            raise ValueError("issue_codes exceed their bounded contract.")
        if status is SequencePresentationStatus.FAILED and not issue_codes:
            raise ValueError("Failed qualification projection needs issue_codes.")
        if status is SequencePresentationStatus.READY and (
            values["evaluation_state"] != "complete"
            or values["validity_state"] != "current"
            or values["decision"] not in {"pass", "warn", "fail"}
        ):
            raise ValueError(
                "Ready qualification projection needs complete/current evidence."
            )
        if status is SequencePresentationStatus.PARTIAL and (
            values["evaluation_state"] != "partial"
        ):
            raise ValueError(
                "Partial qualification projection needs partial evaluation."
            )
        if len(values["message"]) > 512:
            raise ValueError("message exceeds its bounded contract.")
        object.__setattr__(self, "experiment_id", experiment_id)
        object.__setattr__(self, "record_ref", record_ref)
        object.__setattr__(self, "status", status)
        for name, value in values.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, "metric_observations", metric_observations)
        object.__setattr__(self, "issue_codes", issue_codes)


@dataclass(frozen=True, slots=True)
class SequenceExperimentParameterComparison:
    """One parameter read from each validated saved run config."""

    name: str
    baseline_value: object
    candidate_value: object

    def __post_init__(self) -> None:
        name = str(self.name or "").strip()
        if not name or len(name) > 128:
            raise ValueError("Saved parameter name must contain 1–128 characters.")
        for field_name in ("baseline_value", "candidate_value"):
            value = getattr(self, field_name)
            # Validate JSON semantics and freeze nested containers. Rendering
            # keeps its own text bound without replacing the persisted value.
            try:
                json.dumps(_plain_json_value(value), allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise TypeError("Saved parameter values must be finite JSON values.") from exc
            object.__setattr__(self, field_name, _freeze_json_value(value))
        object.__setattr__(self, "name", name)


@dataclass(frozen=True, slots=True)
class SequenceExperimentReadPresentation:
    """Saved evidence and ephemeral opening identity, separate from live selection.

    The view-model assigns request_id at begin and retains it through terminal
    states. File projections leave it empty; it is not durable evidence authority.
    """

    experiment_id: str
    status: SequencePresentationStatus
    origin_context: SequenceContext | None = None
    baseline_presentation: SequenceResultPresentation | None = None
    candidate_presentation: SequenceResultPresentation | None = None
    comparison: SequenceRunComparison | None = None
    sample_comparison: SequenceSampleComparison | None = None
    message: str = ""
    navigation_available: bool = False
    parameters: tuple[SequenceExperimentParameterComparison, ...] = ()
    request_id: str = ""

    def __post_init__(self) -> None:
        experiment_id = str(self.experiment_id or "").strip()
        if not experiment_id:
            raise ValueError("Saved experiment read requires experiment_id.")
        status = (
            self.status if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        for name, expected in (
            ("origin_context", SequenceContext),
            ("baseline_presentation", SequenceResultPresentation),
            ("candidate_presentation", SequenceResultPresentation),
            ("comparison", SequenceRunComparison),
            ("sample_comparison", SequenceSampleComparison),
        ):
            value = getattr(self, name)
            if value is not None and not isinstance(value, expected):
                raise TypeError(f"{name} has an invalid experiment read type.")
        if not isinstance(self.navigation_available, bool):
            raise TypeError("navigation_available must be a boolean.")
        if not isinstance(self.request_id, str):
            raise TypeError("Saved experiment request_id must be a string.")
        parameters = tuple(self.parameters)
        if len(parameters) > 128 or any(
            not isinstance(row, SequenceExperimentParameterComparison) for row in parameters
        ):
            raise TypeError("Saved experiment parameters require at most 128 typed rows.")
        if len({row.name for row in parameters}) != len(parameters):
            raise ValueError("Saved experiment parameter names must be unique.")
        object.__setattr__(self, "experiment_id", experiment_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "message", str(self.message or "").strip())
        object.__setattr__(self, "parameters", parameters)


@dataclass(frozen=True, slots=True)
class SequenceWorkspaceSnapshot:
    context: SequenceContext
    profiles: tuple[SequenceTaskProfileSnapshot, ...]
    methods: tuple[SequenceMethodCardSnapshot, ...]
    runs: tuple[SequenceRunRow, ...]
    selected_profile_id: str
    selected_run_detail: SequenceRunDetail | None = None
    tracks: tuple[SequenceTrackRow, ...] = ()
    tracking_candidates: TrackingCandidateProjection | None = None
    tracking_quality: TrackingQualityProjection | None = None
    result_inventory: SequenceResultInventory | None = None
    selected_provider_id: str = ""
    selected_run_id: str = ""
    messages: tuple[str, ...] = ()
    selection: SequenceSelection | None = None
    active_input: SequenceActiveInput | None = None
    presentation: SequenceResultPresentation | None = None
    baseline_ref: SequenceBaselineRef | None = None
    comparison: SequenceRunComparison | None = None
    sample_comparison: SequenceSampleComparison | None = None
    experiment_library: "SequenceExperimentLibrarySnapshot | None" = None
    experiment_read: SequenceExperimentReadPresentation | None = None
    evidence_handoff: SequenceEvidenceHandoffState | None = None
    qualification_records: tuple[SequenceQualificationRecordProjection, ...] = ()


@dataclass(frozen=True, slots=True)
class SequenceAgentContextSnapshot:
    """Bounded, JSON-safe Sequence state for the existing CV agent."""

    active: bool
    available: bool
    status: str
    context_revision: str
    context_digest: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    schema_version: str = SEQUENCE_AGENT_CONTEXT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (
            str(self.schema_version or "").strip()
            != SEQUENCE_AGENT_CONTEXT_SCHEMA_VERSION
        ):
            raise ValueError(
                "Unsupported Sequence agent context schema version."
            )
        status = str(self.status or "").strip().lower()
        if status not in {
            "inactive",
            "ready",
            "partial",
            "unavailable",
            "failed",
        }:
            raise ValueError(
                f"Unsupported Sequence agent context status: {status!r}."
            )
        if not isinstance(self.active, bool):
            raise TypeError("active must be a boolean.")
        if not isinstance(self.available, bool):
            raise TypeError("available must be a boolean.")
        if not self.active and status != "inactive":
            raise ValueError("Inactive agent context must use inactive status.")
        if self.active and not self.available and status not in {
            "unavailable",
            "failed",
        }:
            raise ValueError(
                "Unavailable active agent context must be unavailable/failed."
            )
        if self.available and (
            not self.active or status not in {"ready", "partial"}
        ):
            raise ValueError(
                "Available agent context must be active ready/partial."
            )
        context_digest = str(self.context_digest or "").strip()
        if self.available and not context_digest:
            raise ValueError(
                "Available agent context requires context_digest."
            )
        context_revision = str(self.context_revision or "").strip()
        if (
            len(context_revision) != 71
            or not context_revision.startswith("sha256:")
        ):
            raise ValueError(
                "Sequence agent context revision must be sha256-bound."
            )
        try:
            int(context_revision[7:], 16)
        except ValueError as exc:
            raise ValueError(
                "Sequence agent context revision must be sha256-bound."
            ) from exc
        payload = _freeze_json_value(self.payload)
        if not isinstance(payload, Mapping):
            raise TypeError("payload must be a mapping.")
        reserved = {
            "schema_version",
            "active",
            "available",
            "status",
            "context_revision",
            "context_digest",
            "issue_codes",
            "message",
        }
        collision = reserved.intersection(str(key) for key in payload)
        if collision:
            raise ValueError(
                "Sequence agent payload uses reserved keys: "
                + ", ".join(sorted(collision))
                + "."
            )
        issue_codes = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if len(issue_codes) > 32:
            raise ValueError(
                "Sequence agent issue_codes exceed the bounded contract."
            )
        message = str(self.message or "").strip()
        if len(message) > 512:
            raise ValueError(
                "Sequence agent message exceeds the bounded contract."
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "context_digest", context_digest)
        object.__setattr__(self, "context_revision", context_revision)
        object.__setattr__(self, "payload", payload)
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(self, "message", message)
        encoded = json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        if len(encoded) > SEQUENCE_AGENT_CONTEXT_MAX_BYTES:
            raise ValueError(
                "Sequence agent context exceeds its byte budget."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "active": self.active,
            "available": self.available,
            "status": self.status,
            "context_revision": self.context_revision,
            "context_digest": self.context_digest,
            "issue_codes": list(self.issue_codes),
            "message": self.message,
            **dict(_plain_json_value(self.payload)),
        }


@dataclass(frozen=True, slots=True)
class SequenceAuthoringRequest:
    """Typed handoff from the workspace to the existing CV authoring surface."""

    request_revision: int
    context_digest: str
    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    source_snapshot_ref: str
    scope: SequenceScope
    representative_frame: int
    provider_id: str
    method_id: str
    input_pattern: SequenceInputPattern
    summary: Mapping[str, Any]
    authored_artifact_ref: str = ""

    def __post_init__(self) -> None:
        if self.request_revision < 0:
            raise ValueError("request_revision must be non-negative.")
        if not self.context_digest:
            raise ValueError("context_digest must not be empty.")
        if self.project_revision < 0:
            raise ValueError("project_revision must be non-negative.")
        if not self.source_snapshot_ref:
            raise ValueError("source_snapshot_ref must not be empty.")
        if not self.provider_id or not self.method_id:
            raise ValueError("provider_id and method_id must not be empty.")
        if (
            self.authored_artifact_ref
            and self.provider_id != self.authored_artifact_ref
        ):
            raise ValueError(
                "Named artifact provider identity must equal its exact ref."
            )


@dataclass(frozen=True, slots=True)
class SequenceAuthoringStateSnapshot:
    """Exact immutable state published by the existing CV authoring host."""

    request_revision: int
    authoring_revision: int
    context_digest: str
    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    source_snapshot_ref: str
    input_snapshot_digest: str
    provider_id: str
    method_id: str
    input_pattern: SequenceInputPattern
    parameter_revision: int
    recipe_json: str
    recipe_digest: str
    capability_plan: Mapping[str, Any] = field(default_factory=dict)
    compiled_plan_digest: str = ""
    execution_definition: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.request_revision < 0:
            raise ValueError("request_revision must be non-negative.")
        if self.authoring_revision <= 0:
            raise ValueError("authoring_revision must be positive.")
        if self.parameter_revision < 0:
            raise ValueError("parameter_revision must be non-negative.")
        if self.project_revision < 0 or self.timeline_revision < 0:
            raise ValueError("Project/timeline revisions must be non-negative.")
        for name, value in (
            ("context_digest", self.context_digest),
            ("project_ref", self.project_ref),
            ("timeline_id", self.timeline_id),
            ("source_snapshot_ref", self.source_snapshot_ref),
            ("input_snapshot_digest", self.input_snapshot_digest),
            ("provider_id", self.provider_id),
            ("method_id", self.method_id),
            ("recipe_json", self.recipe_json),
            ("recipe_digest", self.recipe_digest),
        ):
            if not str(value or "").strip():
                raise ValueError(f"{name} must not be empty.")
        if not isinstance(self.input_pattern, SequenceInputPattern):
            raise TypeError("input_pattern must be a SequenceInputPattern.")
        try:
            payload = json.loads(self.recipe_json)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("recipe_json must contain valid JSON.") from exc
        if not isinstance(payload, Mapping):
            raise ValueError("Sequence authoring recipe must be an object.")
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if canonical != self.recipe_json:
            raise ValueError("recipe_json must use canonical JSON encoding.")
        expected_digest = hashlib.sha256(
            canonical.encode("utf-8")
        ).hexdigest()
        if self.recipe_digest != expected_digest:
            raise ValueError("Sequence authoring recipe digest mismatch.")
        if (
            payload.get("schema_version")
            != SEQUENCE_AUTHORING_RECIPE_SCHEMA_VERSION
        ):
            raise ValueError("Unsupported sequence authoring recipe schema.")
        binding = payload.get("binding")
        method = payload.get("method")
        authoring = payload.get("authoring")
        source = payload.get("source")
        if not all(
            isinstance(item, Mapping)
            for item in (binding, method, authoring, source)
        ):
            raise ValueError(
                "Sequence authoring recipe identity sections are missing."
            )
        if (
            int(binding.get("request_revision", -1))
            != self.request_revision
            or str(binding.get("context_digest") or "")
            != self.context_digest
            or str(binding.get("project_ref") or "") != self.project_ref
            or int(binding.get("project_revision", -1))
            != self.project_revision
            or str(binding.get("timeline_id") or "") != self.timeline_id
            or int(binding.get("timeline_revision", -1))
            != self.timeline_revision
            or str(source.get("snapshot_id") or "")
            != self.source_snapshot_ref
            or str(source.get("snapshot_digest") or "")
            != self.input_snapshot_digest
            or str(method.get("provider_id") or "") != self.provider_id
            or str(method.get("method_id") or "") != self.method_id
            or str(method.get("input_pattern") or "")
            != self.input_pattern.value
            or int(authoring.get("revision", -1))
            != self.authoring_revision
            or int(authoring.get("parameter_revision", -1))
            != self.parameter_revision
        ):
            raise ValueError(
                "Sequence authoring recipe identity does not match its snapshot."
            )
        if (
            _plain_json_value(self.capability_plan)
            != payload.get("capability_plan")
            or _plain_json_value(self.execution_definition)
            != payload.get("execution_definition")
            or self.compiled_plan_digest
            != str(payload.get("compiled_plan_digest") or "")
        ):
            raise ValueError(
                "Sequence authoring recipe content does not match its snapshot."
            )
        object.__setattr__(
            self,
            "capability_plan",
            _freeze_json_value(dict(self.capability_plan)),
        )
        object.__setattr__(
            self,
            "execution_definition",
            _freeze_json_value(dict(self.execution_definition)),
        )

    @property
    def recipe(self) -> dict[str, Any]:
        """Return a detached JSON object; the canonical string stays immutable."""

        return json.loads(self.recipe_json)

    @property
    def ready(self) -> bool:
        return self.capability_plan.get("ready") is not False

    @property
    def issue_codes(self) -> tuple[str, ...]:
        raw_codes = self.capability_plan.get("issue_codes")
        codes = (
            tuple(str(item) for item in raw_codes)
            if isinstance(raw_codes, (tuple, list))
            else ()
        )
        reason = str(self.capability_plan.get("reason_code") or "").strip()
        return tuple(dict.fromkeys((*codes, *((reason,) if reason else ()))))


@dataclass(frozen=True, slots=True)
class SequenceExecutionRequest:
    """Immutable handoff from sequence orchestration to one execution path.

    The request contains frozen source identity and authored execution
    metadata. It does not own a processor, reader, Qt widget or durable run.
    """

    request_id: str
    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    source_snapshot_ref: str
    scope: SequenceScope
    provider_id: str
    method_id: str
    input_pattern: SequenceInputPattern
    input_snapshot: TemporalInputSnapshot
    # Runtime Capture freshness, deliberately absent from durable input hashes.
    # None is an unbound draft; the controller requires a generation at dispatch.
    source_generation: int | None = None
    execution_target: SequenceExecutionTarget = SequenceExecutionTarget.RUN
    execution_scope: str = "offline_range"
    params: Mapping[str, Any] = field(default_factory=dict)
    parameter_revision: int = 0
    recipe_digest: str = ""
    compiled_plan_digest: str = ""
    capability_plan: Mapping[str, Any] = field(default_factory=dict)
    execution_definition: Mapping[str, Any] = field(default_factory=dict)
    owner_id: str = "sequence_workspace"
    cancellation_group: str = ""
    gap_policy: str = "reset"
    direction: str = "forward"
    stride: int = 1
    processing_scale: float = 1.0
    pre_roll_frames: int = 0
    post_roll_frames: int = 0
    live_drop_policy: str = "reject"
    schema_version: str = SEQUENCE_EXECUTION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name, value in (
            ("request_id", self.request_id),
            ("project_ref", self.project_ref),
            ("provider_id", self.provider_id),
            ("method_id", self.method_id),
            ("source_snapshot_ref", self.source_snapshot_ref),
            ("owner_id", self.owner_id),
        ):
            if not str(value or "").strip():
                raise ValueError(f"{name} must not be empty.")
        if self.project_revision < 0:
            raise ValueError("project_revision must be non-negative.")
        if self.timeline_revision < 0:
            raise ValueError("timeline_revision must be non-negative.")
        if self.source_generation is not None and (
            type(self.source_generation) is not int or self.source_generation < 0
        ):
            raise ValueError("source_generation must be a non-negative integer.")
        if not isinstance(self.scope, SequenceScope):
            raise TypeError("scope must be a SequenceScope.")
        if not isinstance(self.input_pattern, SequenceInputPattern):
            raise TypeError("input_pattern must be a SequenceInputPattern.")
        if not isinstance(self.input_snapshot, TemporalInputSnapshot):
            raise TypeError(
                "input_snapshot must be a TemporalInputSnapshot."
            )
        if self.source_snapshot_ref != self.input_snapshot.snapshot_id:
            raise ValueError(
                "source_snapshot_ref must match input_snapshot.snapshot_id."
            )
        if (
            self.input_snapshot.timeline_id
            and self.timeline_id
            and self.input_snapshot.timeline_id != self.timeline_id
        ):
            raise ValueError(
                "input_snapshot timeline_id does not match the request."
            )
        if (
            self.input_snapshot.timeline_revision is not None
            and self.input_snapshot.timeline_revision != self.timeline_revision
        ):
            raise ValueError(
                "input_snapshot timeline_revision does not match the request."
            )
        try:
            normalized_target = (
                self.execution_target
                if isinstance(self.execution_target, SequenceExecutionTarget)
                else SequenceExecutionTarget(str(self.execution_target))
            )
        except ValueError as exc:
            raise ValueError(
                f"Unsupported sequence execution target: "
                f"{self.execution_target!r}."
            ) from exc
        if self.execution_scope not in {
            "offline_range",
            "offline_clip",
            "offline_timeline",
            "window_preview",
            "live",
        }:
            raise ValueError(
                f"Unsupported sequence execution scope: "
                f"{self.execution_scope!r}."
            )
        if self.execution_scope != "live" and not self.input_snapshot.entries:
            raise ValueError(
                "Non-live sequence execution requires a non-empty snapshot."
            )
        if self.parameter_revision < 0:
            raise ValueError("parameter_revision must be non-negative.")
        if self.gap_policy not in {"explicit_gap", "reset", "fail"}:
            raise ValueError(f"Unsupported gap policy: {self.gap_policy!r}.")
        if self.direction not in {"forward", "backward"}:
            raise ValueError(f"Unsupported direction: {self.direction!r}.")
        if self.stride <= 0:
            raise ValueError("stride must be positive.")
        if not 0 < self.processing_scale <= 1:
            raise ValueError("processing_scale must be in (0, 1].")
        if self.pre_roll_frames < 0 or self.post_roll_frames < 0:
            raise ValueError("pre/post-roll must be non-negative.")
        object.__setattr__(self, "project_ref", str(self.project_ref).strip())
        object.__setattr__(self, "execution_target", normalized_target)
        object.__setattr__(
            self,
            "cancellation_group",
            str(self.cancellation_group or "").strip()
            or f"{self.owner_id}:{self.request_id}",
        )
        object.__setattr__(
            self,
            "params",
            MappingProxyType(dict(self.params)),
        )
        object.__setattr__(
            self,
            "capability_plan",
            MappingProxyType(dict(self.capability_plan)),
        )
        object.__setattr__(
            self,
            "execution_definition",
            MappingProxyType(dict(self.execution_definition)),
        )
