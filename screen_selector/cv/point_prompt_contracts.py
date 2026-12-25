"""Qt-free contracts for the transient point-prompt candidate workflow.

The CV panel owns the workflow lifetime. Requests and candidates are immutable
evidence until the existing mode-review owner publishes a correction or the
Canvas project gateway applies reviewed Geometry V1 components.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import json
from types import MappingProxyType
from typing import Any, Mapping, Protocol
import uuid

import numpy as np

from screen_selector.cv.methods.core.types import CVDataKind
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.point_prompt_settings import PointPromptScope
from screen_selector.cv.region_correction import encode_binary_mask_png
from screen_selector.selector.application.selector_mode import (
    SelectorCapability,
    SelectorModeProfile,
)


POINT_PROMPT_REQUEST_SCHEMA = "cv-point-prompt-candidate-request.v1"
POINT_PROMPT_CANDIDATE_SCHEMA = "cv-point-prompt-candidate.v1"
POINT_PROMPT_AUTO_HEURISTIC_VERSION = "point-prompt-provider-auto.v1"


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise TypeError(
        f"Point-prompt metadata is not JSON-safe: {type(value).__name__}."
    )


def _freeze(value: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(_plain(value))


def canonical_point_prompt_json(value: Any) -> str:
    return json.dumps(
        _plain(value),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )


class PointPromptIssueCode(StrEnum):
    CAPABILITY_BLOCKED = "point_prompt_capability_blocked"
    GESTURE_LEASE_UNAVAILABLE = "point_prompt_gesture_lease_unavailable"
    INPUT_UNAVAILABLE = "point_prompt_input_unavailable"
    POINT_OUTSIDE_INPUT = "point_prompt_point_outside_input"
    INPUT_DIMENSION_BUDGET_EXCEEDED = "point_prompt_dimension_budget_exceeded"
    INPUT_BYTE_BUDGET_EXCEEDED = "point_prompt_decoded_byte_budget_exceeded"
    CANCELLATION_LATENCY_BUDGET_EXCEEDED = (
        "point_prompt_cancellation_latency_budget_exceeded"
    )
    PROVIDER_UNAVAILABLE = "point_prompt_provider_unavailable"
    PROVIDER_NOT_READY = "point_prompt_provider_not_ready"
    PROVIDER_OUTPUT_UNSUPPORTED = "point_prompt_provider_output_unsupported"
    JOB_BUSY = "point_prompt_job_busy"
    JOB_CANCELLED = "point_prompt_job_cancelled"
    STALE_RESULT = "point_prompt_stale_result"
    EXECUTION_FAILED = "point_prompt_execution_failed"
    EMPTY_RESULT = "point_prompt_empty_result"


@dataclass(frozen=True, slots=True)
class PointPromptIssue:
    code: PointPromptIssueCode
    message: str
    repair_action: str = ""


class PointPromptPolicyAction(StrEnum):
    CANDIDATE = "candidate"
    CORRECTION = "correction"
    VECTOR_APPLY = "vector_apply"


@dataclass(frozen=True, slots=True)
class PointPromptPolicyDecision:
    allowed: bool
    issue: PointPromptIssue | None = None


@dataclass(frozen=True, slots=True)
class PointPromptProviderReadiness:
    ready: bool
    issue_code: str = ""
    message: str = ""
    repair_action: str = ""


def evaluate_point_prompt_policy(
    *,
    profile: SelectorModeProfile,
    action: PointPromptPolicyAction | str,
    provider_available: bool,
    provider_ready: bool,
    provider_supports_point: bool,
    provider_outputs: tuple[str, ...],
    exact_source: bool,
    feature_kind: str = "region",
) -> PointPromptPolicyDecision:
    """Evaluate one UI/application availability policy without Qt state."""

    resolved_action = PointPromptPolicyAction(action)
    if not profile.allows(SelectorCapability.CV_WORKSPACE):
        return PointPromptPolicyDecision(
            False,
            PointPromptIssue(
                PointPromptIssueCode.CAPABILITY_BLOCKED,
                "The active Selector mode does not allow the CV workspace.",
            ),
        )
    if not exact_source:
        return PointPromptPolicyDecision(
            False,
            PointPromptIssue(
                PointPromptIssueCode.INPUT_UNAVAILABLE,
                "Point prompt requires an exact image source and identity mapping.",
            ),
        )
    if not provider_available:
        return PointPromptPolicyDecision(
            False,
            PointPromptIssue(
                PointPromptIssueCode.PROVIDER_UNAVAILABLE,
                "The selected point-prompt provider is unavailable in this CV mode.",
            ),
        )
    if not provider_ready:
        return PointPromptPolicyDecision(
            False,
            PointPromptIssue(
                PointPromptIssueCode.PROVIDER_NOT_READY,
                "The selected point-prompt provider is not ready.",
                "Open CV runtime dependencies and make the provider ready.",
            ),
        )
    if not provider_supports_point:
        return PointPromptPolicyDecision(
            False,
            PointPromptIssue(
                PointPromptIssueCode.PROVIDER_UNAVAILABLE,
                "The selected provider does not accept a point prompt.",
            ),
        )
    outputs = {str(item or "") for item in provider_outputs}
    if CVDataKind.MASK.value not in outputs:
        return PointPromptPolicyDecision(
            False,
            PointPromptIssue(
                PointPromptIssueCode.PROVIDER_OUTPUT_UNSUPPORTED,
                "Point-prompt correction requires a binary mask output.",
            ),
        )
    if resolved_action is PointPromptPolicyAction.VECTOR_APPLY:
        if not profile.allows(SelectorCapability.FEATURE_APPLY):
            return PointPromptPolicyDecision(
                False,
                PointPromptIssue(
                    PointPromptIssueCode.CAPABILITY_BLOCKED,
                    "The active Selector mode does not allow feature apply.",
                ),
            )
        if not profile.allows_applied_feature_kind(feature_kind):
            return PointPromptPolicyDecision(
                False,
                PointPromptIssue(
                    PointPromptIssueCode.CAPABILITY_BLOCKED,
                    f"The active Selector mode does not allow {feature_kind!r} apply.",
                ),
            )
    return PointPromptPolicyDecision(True)


def is_exact_point_prompt_snapshot(snapshot: CVPanelInputSnapshot) -> bool:
    """Require the shared Canvas ROI token; raw-pixmap input is not exact."""

    token = dict(snapshot.roi_input_token or {})
    return bool(
        snapshot.data_kind == "image"
        and snapshot.canonical_source_ref
        and token
        and str(token.get("mapping_ref") or "") == "identity"
    )


@dataclass(frozen=True, slots=True)
class PointPromptInputBudget:
    max_width: int = 8192
    max_height: int = 8192
    max_decoded_bytes: int = 64 * 1024 * 1024
    max_cancellation_latency_ms: int = 1_000

    def __post_init__(self) -> None:
        if min(
            self.max_width,
            self.max_height,
            self.max_decoded_bytes,
            self.max_cancellation_latency_ms,
        ) <= 0:
            raise ValueError("Point-prompt input budgets must be positive.")


@dataclass(frozen=True, slots=True)
class PointPromptCandidateRequest:
    scope: PointPromptScope
    canvas_point: tuple[float, float]
    local_point: tuple[float, float]
    method_id: str
    params_revision: str
    input_token: Mapping[str, Any]
    input_rect: tuple[float, float, float, float]
    auto_decision: Mapping[str, Any] = field(default_factory=dict)
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    schema_version: str = POINT_PROMPT_REQUEST_SCHEMA

    def __post_init__(self) -> None:
        if self.schema_version != POINT_PROMPT_REQUEST_SCHEMA:
            raise ValueError("Unsupported point-prompt request schema.")
        object.__setattr__(self, "scope", PointPromptScope(self.scope))
        for name, value, count in (
            ("canvas_point", self.canvas_point, 2),
            ("local_point", self.local_point, 2),
            ("input_rect", self.input_rect, 4),
        ):
            if len(tuple(value)) != count:
                raise ValueError(f"Point-prompt {name} has invalid dimensions.")
            object.__setattr__(self, name, tuple(float(item) for item in value))
        for name, value in (
            ("method_id", self.method_id),
            ("params_revision", self.params_revision),
            ("request_id", self.request_id),
        ):
            if not str(value or "").strip():
                raise ValueError(f"Point-prompt {name} is required.")
            object.__setattr__(self, name, str(value).strip())
        if len(self.params_revision) != 64:
            raise ValueError("Point-prompt params_revision must be SHA-256.")
        token = _freeze(self.input_token)
        if not token:
            raise ValueError("Point-prompt input_token is required.")
        object.__setattr__(self, "input_token", token)
        object.__setattr__(self, "auto_decision", _freeze(self.auto_decision))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "scope": self.scope.value,
            "canvas_point": list(self.canvas_point),
            "local_point": list(self.local_point),
            "method_id": self.method_id,
            "params_revision": self.params_revision,
            "input_token": _plain(self.input_token),
            "input_rect": list(self.input_rect),
            "auto_decision": _plain(self.auto_decision),
        }


@dataclass(frozen=True, slots=True)
class PointPromptCandidate:
    request: PointPromptCandidateRequest
    mask_png: bytes
    mask_sha256: str
    width: int
    height: int
    metrics: Mapping[str, Any]
    candidate_digest: str
    schema_version: str = POINT_PROMPT_CANDIDATE_SCHEMA

    @classmethod
    def create(
        cls,
        request: PointPromptCandidateRequest,
        mask: Any,
        metrics: Mapping[str, Any] | None = None,
    ) -> "PointPromptCandidate":
        normalized = np.where(np.asarray(mask) > 0, 255, 0).astype(np.uint8)
        if normalized.ndim != 2 or not np.any(normalized):
            raise ValueError(
                "Point-prompt candidate requires a non-empty binary mask."
            )
        encoded = encode_binary_mask_png(normalized)
        mask_digest = hashlib.sha256(encoded).hexdigest()
        payload_digest = hashlib.sha256(
            canonical_point_prompt_json(request.to_dict()).encode("utf-8")
            + encoded
        ).hexdigest()
        height, width = normalized.shape
        return cls(
            request=request,
            mask_png=encoded,
            mask_sha256=mask_digest,
            width=width,
            height=height,
            metrics=_freeze(metrics or {}),
            candidate_digest=payload_digest,
        )


class PointPromptUIAdapterPort(Protocol):
    """Panel-side rendering/status callbacks consumed by the controller."""

    def set_status(self, message: str) -> None: ...

    def render_rgb_preview(self, rgb: Any) -> None: ...

    def render_image_preview(self, image: Any) -> None: ...

    def refresh_correction_ui(self) -> None: ...


class PointPromptApplyRequestPort(Protocol):
    """Public CV apply-request factory injected by the panel composition root."""

    def __call__(
        self,
        panel: Any,
        *,
        input_snapshot: CVPanelInputSnapshot,
        mode: str,
        ui_mode: str,
        pipeline_runtime: str,
        force_save: bool,
        is_full_image: bool,
        show_warning_dialogs: bool,
        execution_mode: str,
        point_prompt: tuple[float, float],
        point_prompt_request: Mapping[str, Any],
        params_override: Mapping[str, Any],
    ) -> Any: ...


class PointPromptControllerError(RuntimeError):
    def __init__(self, issue: PointPromptIssue) -> None:
        self.issue = issue
        super().__init__(issue.message)


__all__ = [
    "POINT_PROMPT_AUTO_HEURISTIC_VERSION",
    "POINT_PROMPT_CANDIDATE_SCHEMA",
    "POINT_PROMPT_REQUEST_SCHEMA",
    "PointPromptApplyRequestPort",
    "PointPromptCandidate",
    "PointPromptCandidateRequest",
    "PointPromptControllerError",
    "PointPromptInputBudget",
    "PointPromptIssue",
    "PointPromptIssueCode",
    "PointPromptPolicyAction",
    "PointPromptPolicyDecision",
    "PointPromptProviderReadiness",
    "PointPromptUIAdapterPort",
    "canonical_point_prompt_json",
    "evaluate_point_prompt_policy",
    "is_exact_point_prompt_snapshot",
]
