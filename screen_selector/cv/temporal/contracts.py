"""Qt-free contracts for deterministic temporal CV execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from project_core.serialization import MAX_CANONICAL_DEPTH, freeze_json_mapping
from screen_selector.capture.application.temporal_reader import TemporalInputSnapshot
from screen_selector.capture.domain.temporal_identity import SourceFrameRef


class TemporalExecutionCapability(str, Enum):
    STATELESS_FRAME = "stateless_frame"
    STATEFUL_SEQUENCE = "stateful_sequence"


class TemporalRunStatus(str, Enum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    CANCELLED = "cancelled"
    FAILED = "failed"


class TemporalBudgetCode(str, Enum):
    FRAME_COUNT = "temporal_frame_count_budget_exceeded"
    DECODED_BYTES = "temporal_decoded_byte_budget_exceeded"
    MASK_BYTES = "temporal_mask_byte_budget_exceeded"
    CANCELLATION_LATENCY = "temporal_cancellation_latency_budget_exceeded"


class TemporalRunBudgetExceeded(ValueError):
    def __init__(self, code: TemporalBudgetCode, message: str) -> None:
        if not isinstance(code, TemporalBudgetCode):
            raise TypeError("Temporal budget failure requires a typed code.")
        super().__init__(str(message or "").strip())
        self.code = code


@dataclass(frozen=True, slots=True)
class TemporalRangeBudget:
    max_frame_count: int = 10_000
    max_decoded_bytes: int = 8 * 1024 * 1024 * 1024
    max_mask_bytes: int = 512 * 1024 * 1024
    cancellation_latency_ms: int = 1_000

    def __post_init__(self) -> None:
        values = (
            self.max_frame_count,
            self.max_decoded_bytes,
            self.max_mask_bytes,
            self.cancellation_latency_ms,
        )
        if any(isinstance(item, bool) or not isinstance(item, int) for item in values):
            raise TypeError("Temporal range budget values must be integers.")
        if any(item <= 0 for item in values):
            raise ValueError("Temporal range budget values must be positive.")

    def to_dict(self) -> dict[str, int]:
        return {
            "max_frame_count": self.max_frame_count,
            "max_decoded_bytes": self.max_decoded_bytes,
            "max_mask_bytes": self.max_mask_bytes,
            "cancellation_latency_ms": self.cancellation_latency_ms,
        }


@dataclass(frozen=True, slots=True)
class TemporalProjectBinding:
    """Immutable Selector project identity captured before worker execution."""

    project_ref: str
    project_generation: int = 0

    def __post_init__(self) -> None:
        normalized_ref = str(self.project_ref or "").strip()
        if not normalized_ref:
            raise ValueError("project_ref must not be empty.")
        if self.project_generation < 0:
            raise ValueError("project_generation must be non-negative.")
        object.__setattr__(self, "project_ref", normalized_ref)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_ref": self.project_ref,
            "project_generation": self.project_generation,
        }


@dataclass(frozen=True, slots=True)
class TemporalExecutionContext:
    run_id: str
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not str(self.run_id or "").strip():
            raise ValueError("run_id must not be empty.")
        object.__setattr__(self, "params", freeze_json_mapping(
            self.params, label="temporal execution parameters",
            max_depth=MAX_CANONICAL_DEPTH, max_nodes=200_000,
        ))


@dataclass(frozen=True, slots=True)
class TemporalRunSpec:
    run_id: str
    processor_id: str
    input_snapshot: TemporalInputSnapshot
    params: Mapping[str, Any] = field(default_factory=dict)
    gap_policy: str = "explicit_gap"
    scope: str = "offline_range"
    parameter_revision: int = 0
    direction: str = "forward"
    source_verification: Mapping[str, Any] = field(default_factory=dict)
    stride: int = 1
    processing_scale: float = 1.0
    pre_roll_frames: int = 0
    post_roll_frames: int = 0
    execution_definition: Mapping[str, Any] = field(default_factory=dict)
    project_binding: TemporalProjectBinding | None = None
    authored_recipe_digest: str = ""
    compiled_plan_digest: str = ""
    capability_plan: Mapping[str, Any] = field(default_factory=dict)
    budget: TemporalRangeBudget = field(default_factory=TemporalRangeBudget)
    source_catalog: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not str(self.run_id or "").strip():
            raise ValueError("run_id must not be empty.")
        if not str(self.processor_id or "").strip():
            raise ValueError("processor_id must not be empty.")
        if self.gap_policy not in {"explicit_gap", "reset", "fail"}:
            raise ValueError(f"Unsupported temporal gap policy: {self.gap_policy!r}.")
        if self.scope not in {
            "offline_range", "offline_clip", "offline_timeline", "window_preview", "live"
        }:
            raise ValueError(f"Unsupported temporal run scope: {self.scope!r}.")
        if self.scope != "live" and not self.input_snapshot.entries:
            raise ValueError("Offline temporal run requires a non-empty input snapshot.")
        if self.parameter_revision < 0:
            raise ValueError("parameter_revision must be non-negative.")
        if self.direction not in {"forward", "backward"}:
            raise ValueError(f"Unsupported temporal run direction: {self.direction!r}.")
        if self.stride <= 0:
            raise ValueError("Temporal run stride must be positive.")
        if not 0 < self.processing_scale <= 1:
            raise ValueError("Temporal processing_scale must be in (0, 1].")
        if self.pre_roll_frames < 0 or self.post_roll_frames < 0:
            raise ValueError("Temporal pre/post-roll must be non-negative.")
        if self.project_binding is not None and not isinstance(
            self.project_binding,
            TemporalProjectBinding,
        ):
            raise TypeError(
                "project_binding must be a TemporalProjectBinding or None."
            )
        if not isinstance(self.budget, TemporalRangeBudget):
            raise TypeError("budget must be a TemporalRangeBudget.")
        catalog = dict(self.source_catalog)
        if catalog:
            from screen_selector.capture.application.frozen_source_catalog import validate_source_catalog
            if self.scope == "live":
                raise ValueError("Live runs cannot have an offline replay source catalog.")
            catalog = validate_source_catalog(catalog, self.input_snapshot)
        object.__setattr__(self, "source_catalog", freeze_json_mapping(
            catalog, label="temporal source catalog", max_depth=12, max_nodes=200_000,
        ))
        if (
            self.scope != "live"
            and len(self.input_snapshot.entries) > self.budget.max_frame_count
        ):
            raise TemporalRunBudgetExceeded(
                TemporalBudgetCode.FRAME_COUNT,
                "Temporal input exceeds the frame-count budget: "
                f"{len(self.input_snapshot.entries)} > "
                f"{self.budget.max_frame_count}.",
            )
        for name in ("params", "source_verification", "execution_definition", "capability_plan"):
            object.__setattr__(self, name, freeze_json_mapping(
                getattr(self, name), label=f"temporal {name}",
                max_depth=MAX_CANONICAL_DEPTH, max_nodes=200_000,
            ))
        object.__setattr__(
            self,
            "authored_recipe_digest",
            str(self.authored_recipe_digest or ""),
        )
        object.__setattr__(
            self,
            "compiled_plan_digest",
            str(self.compiled_plan_digest or ""),
        )


@dataclass(frozen=True, slots=True)
class TemporalRunIssue:
    code: str
    message: str
    sequence_number: int | None = None
    severity: str = "unknown"
    evidence_ref: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "code",
            str(self.code or "").strip() or "unknown_issue",
        )
        object.__setattr__(self, "message", str(self.message or ""))
        normalized_severity = (
            str(self.severity or "unknown").strip().lower() or "unknown"
        )
        object.__setattr__(self, "severity", normalized_severity)
        object.__setattr__(
            self,
            "evidence_ref",
            str(self.evidence_ref or "").strip(),
        )


@dataclass(frozen=True, slots=True)
class TemporalObservation:
    sequence_number: int
    source_frame_ref: SourceFrameRef
    output_kind: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    empty: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))

    @property
    def pending(self) -> bool:
        """An accepted input receipt is not a successful or empty model result."""
        return self.output_kind == "sequence_frame_staged"


@dataclass(frozen=True, slots=True)
class TemporalRunOutcome:
    run_id: str
    status: TemporalRunStatus
    requested_count: int
    visited_count: int
    observations: tuple[TemporalObservation, ...]
    issues: tuple[TemporalRunIssue, ...]
    duration_ms: float = 0.0
    decoded_bytes: int = 0
    mask_bytes: int = 0


__all__ = [
    "TemporalExecutionCapability",
    "TemporalExecutionContext",
    "TemporalObservation",
    "TemporalProjectBinding",
    "TemporalBudgetCode",
    "TemporalRangeBudget",
    "TemporalRunBudgetExceeded",
    "TemporalRunIssue",
    "TemporalRunOutcome",
    "TemporalRunSpec",
    "TemporalRunStatus",
]
