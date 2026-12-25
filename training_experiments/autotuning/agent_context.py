"""Sanitized, Qt-free context for the read-only model-training agent.

The projection deliberately contains only bounded metadata that may be handed to
an external LLM.  It is not a training state owner and cannot carry commands,
paths, artifacts, annotations, weights, or locked-test rows.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re

from project_core import CANONICAL_JSON_PROFILE, canonical_json_digest

from .advisor import (
    recipe_advice_rationale_text,
    require_training_recipe_advice_applicable,
)
from .contracts import (
    DRAFT_DATASET_CONTEXT,
    RuntimeCapabilityEvidence,
    TrainingDatasetProfile,
    TrainingRecipeAdvice,
    TrainingRecipeAdviceRequest,
)

MODEL_TRAINING_AGENT_CONTEXT_FORMAT = "screph.agent-model-training-context.v1"
MODEL_TRAINING_AGENT_COMPETENCE = "model_training"
MODEL_TRAINING_READ_ONLY_BLOCKER = "agent.model_training.read_only"

READINESS_STATES = (
    "blocked",
    "completed",
    "failed",
    "preparing",
    "ready",
    "running",
)
RUNTIME_READINESS_STATES = (
    "checking",
    "failed",
    "installing",
    "missing",
    "ready",
    "unknown",
)
TRAINING_ACTIVITY_KINDS = ("candidate", "run", "study")
TRAINING_METRIC_SPLITS = ("train", "validation")

_PRIVACY_OMISSIONS = (
    "absolute_paths",
    "annotations",
    "images",
    "locked_test_rows",
    "secrets",
    "weights",
)
_OPAQUE_REF_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,255}$")
_WINDOWS_DRIVE_REF_PATTERN = re.compile(r"^[A-Za-z]:")
_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")


class TrainingAgentContextError(ValueError):
    """Raised when an assistant projection could expose ambiguous state."""


@dataclass(frozen=True, slots=True)
class TrainingAgentReadiness:
    """Stable, message-free readiness facts owned by the Learning feature."""

    status: str
    next_step_code: str
    blocker_codes: tuple[str, ...] = ()
    runtime_status: str = "unknown"
    runtime_blocker_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in READINESS_STATES:
            raise TrainingAgentContextError(
                f"Unsupported training readiness state: {self.status!r}"
            )
        if self.runtime_status not in RUNTIME_READINESS_STATES:
            raise TrainingAgentContextError(
                f"Unsupported runtime readiness state: {self.runtime_status!r}"
            )
        _require_code(self.next_step_code, "next_step_code")
        _require_sorted_codes(self.blocker_codes, "blocker_codes")
        _require_sorted_codes(
            self.runtime_blocker_codes,
            "runtime_blocker_codes",
        )
        if self.status == "ready" and self.blocker_codes:
            raise TrainingAgentContextError(
                "Ready training context cannot contain readiness blockers"
            )
        if self.status in {"blocked", "failed"} and not self.blocker_codes:
            raise TrainingAgentContextError(
                f"{self.status} training context requires a blocker code"
            )
        if self.runtime_status == "ready" and self.runtime_blocker_codes:
            raise TrainingAgentContextError(
                "Ready runtime context cannot contain runtime blockers"
            )
        if self.runtime_status in {"failed", "missing"} and not (
            self.runtime_blocker_codes
        ):
            raise TrainingAgentContextError(
                f"{self.runtime_status} runtime context requires a blocker code"
            )

    def to_document(self) -> dict[str, object]:
        return {
            "status": self.status,
            "next_step_code": self.next_step_code,
            "blocker_codes": list(self.blocker_codes),
            "runtime_status": self.runtime_status,
            "runtime_blocker_codes": list(self.runtime_blocker_codes),
        }


@dataclass(frozen=True, slots=True)
class TrainingAgentMetric:
    """One already-visible aggregate; locked-test metrics are not accepted."""

    metric_ref: str
    split: str
    value: int | float

    def __post_init__(self) -> None:
        _require_code(self.metric_ref, "metric_ref")
        if self.split not in TRAINING_METRIC_SPLITS:
            raise TrainingAgentContextError(
                "Assistant metrics may use only train or validation aggregates"
            )
        if type(self.value) not in {int, float} or not math.isfinite(self.value):
            raise TrainingAgentContextError(
                "Assistant metric value must be a finite int or float"
            )

    def to_document(self) -> dict[str, object]:
        return {
            "metric_ref": self.metric_ref,
            "split": self.split,
            "value": self.value,
        }


@dataclass(frozen=True, slots=True)
class TrainingAgentActivity:
    """Opaque identity and safe aggregates for one visible Learning activity."""

    kind: str
    ref: str
    state: str
    terminal: bool
    metrics: tuple[TrainingAgentMetric, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in TRAINING_ACTIVITY_KINDS:
            raise TrainingAgentContextError(
                f"Unsupported training activity kind: {self.kind!r}"
            )
        _require_opaque_ref(self.ref, "activity.ref")
        _require_code(self.state, "activity.state")
        if type(self.terminal) is not bool:
            raise TrainingAgentContextError("activity.terminal must be bool")
        if type(self.metrics) is not tuple or any(
            not isinstance(item, TrainingAgentMetric) for item in self.metrics
        ):
            raise TrainingAgentContextError(
                "activity.metrics must contain TrainingAgentMetric values"
            )
        metric_keys = tuple((item.split, item.metric_ref) for item in self.metrics)
        if metric_keys != tuple(sorted(set(metric_keys))):
            raise TrainingAgentContextError(
                "activity.metrics must be sorted and unique"
            )

    def to_document(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "ref": self.ref,
            "state": self.state,
            "terminal": self.terminal,
            "metrics": [item.to_document() for item in self.metrics],
        }


@dataclass(frozen=True, slots=True)
class TrainingAgentContext:
    """Exact read-only handoff projection for the common Agent workspace."""

    project_ref: str
    subject_ref: str
    stale_token: str
    request: TrainingRecipeAdviceRequest
    readiness: TrainingAgentReadiness
    advice: TrainingRecipeAdvice | None = None
    activities: tuple[TrainingAgentActivity, ...] = ()

    def __post_init__(self) -> None:
        _require_opaque_ref(self.project_ref, "project_ref")
        _require_opaque_ref(self.subject_ref, "subject_ref")
        _require_digest(self.stale_token, "stale_token")
        if not isinstance(self.request, TrainingRecipeAdviceRequest):
            raise TypeError("request must be TrainingRecipeAdviceRequest")
        if not isinstance(self.readiness, TrainingAgentReadiness):
            raise TypeError("readiness must be TrainingAgentReadiness")
        if (
            self.request.runtime_capability is not None
            and self.readiness.runtime_status != "ready"
        ):
            raise TrainingAgentContextError(
                "Runtime capability evidence requires ready runtime state"
            )
        if self.readiness.status == "ready" and (
            self.readiness.runtime_status != "ready"
        ):
            raise TrainingAgentContextError(
                "Ready training context requires ready runtime state"
            )
        if self.advice is not None:
            require_training_recipe_advice_applicable(self.advice, self.request)
        if type(self.activities) is not tuple or any(
            not isinstance(item, TrainingAgentActivity) for item in self.activities
        ):
            raise TypeError("activities must contain TrainingAgentActivity values")
        activity_keys = tuple((item.kind, item.ref) for item in self.activities)
        if activity_keys != tuple(sorted(set(activity_keys))):
            raise TrainingAgentContextError(
                "activities must be sorted and unique by kind/ref"
            )

    @property
    def subject_kind(self) -> str:
        return self.request.dataset_profile.identity.context_kind

    @property
    def subject_revision(self) -> str:
        identity = self.request.dataset_profile.identity
        if identity.context_kind == DRAFT_DATASET_CONTEXT:
            return f"draft:{identity.draft_revision}"
        return identity.dataset_version_digest

    def to_document(self) -> dict[str, object]:
        omitted_reference_fields: list[str] = []
        dataset = _dataset_document(
            self.request.dataset_profile,
            omitted_reference_fields=omitted_reference_fields,
        )
        return {
            "format": MODEL_TRAINING_AGENT_CONTEXT_FORMAT,
            "canonical_profile": CANONICAL_JSON_PROFILE,
            "competence": MODEL_TRAINING_AGENT_COMPETENCE,
            "privacy": {
                "payload_mode": "sanitized_text_metadata",
                "raw_content_access": "denied",
                "test_access": "denied",
                "omitted_categories": list(_PRIVACY_OMISSIONS),
                "omitted_reference_fields": sorted(omitted_reference_fields),
            },
            "subject": {
                "project_ref": self.project_ref,
                "kind": self.subject_kind,
                "ref": self.subject_ref,
                "revision": self.subject_revision,
                "stale_token": self.stale_token,
            },
            "policy": {
                "program_mode": self.request.program_mode,
                "mode_policy_digest": self.request.mode_policy_digest,
                "allowed_actions": [],
                "blocker_codes": [MODEL_TRAINING_READ_ONLY_BLOCKER],
            },
            "task": {"task_ref": self.request.task_ref},
            "dataset": dataset,
            "model": {
                "architecture": self.request.architecture,
                "backend_ref": self.request.backend_ref,
                "model_family": self.request.model_family,
            },
            "recipe": {
                "digest": self.request.current_recipe.canonical_digest,
                "values": self.request.current_recipe.to_document(),
            },
            "runtime": _runtime_document(
                self.readiness,
                self.request.runtime_capability,
            ),
            "readiness": self.readiness.to_document(),
            "advice": _advice_document(self.advice, self.request),
            "activities": [item.to_document() for item in self.activities],
        }

    @property
    def canonical_digest(self) -> str:
        return canonical_json_digest(self.to_document())


def build_training_agent_context(
    *,
    project_ref: str,
    subject_ref: str,
    stale_token: str,
    request: TrainingRecipeAdviceRequest,
    readiness: TrainingAgentReadiness,
    advice: TrainingRecipeAdvice | None = None,
    activities: tuple[TrainingAgentActivity, ...] = (),
) -> TrainingAgentContext:
    """Build one fail-closed context without deriving or mutating training state."""

    return TrainingAgentContext(
        project_ref=project_ref,
        subject_ref=subject_ref,
        stale_token=stale_token,
        request=request,
        readiness=readiness,
        advice=advice,
        activities=activities,
    )


def _dataset_document(
    profile: TrainingDatasetProfile,
    *,
    omitted_reference_fields: list[str],
) -> dict[str, object]:
    identity = profile.identity
    identity_document = {
        "context_kind": identity.context_kind,
        "dataset_id": _safe_optional_ref(
            identity.dataset_id,
            field_name="dataset_id",
            omitted_reference_fields=omitted_reference_fields,
        ),
        "draft_revision": identity.draft_revision,
        "dataset_version_ref": _safe_optional_ref(
            identity.dataset_version_ref,
            field_name="dataset_version_ref",
            omitted_reference_fields=omitted_reference_fields,
        ),
        "dataset_version_digest": identity.dataset_version_digest,
        "training_view_ref": _safe_optional_ref(
            identity.training_view_ref,
            field_name="training_view_ref",
            omitted_reference_fields=omitted_reference_fields,
        ),
        "training_view_digest": identity.training_view_digest,
        "split_ref": _safe_optional_ref(
            identity.split_ref,
            field_name="split_ref",
            omitted_reference_fields=omitted_reference_fields,
        ),
        "split_digest": identity.split_digest,
    }
    _require_sorted_codes(profile.approximation_flags, "approximation_flags")
    _require_sorted_codes(profile.warnings, "dataset.warnings")
    return {
        "profile_digest": profile.canonical_digest,
        "identity": identity_document,
        "train_sample_count": profile.train_sample_count,
        "validation_sample_count": profile.validation_sample_count,
        "train_group_count": profile.train_group_count,
        "validation_group_count": profile.validation_group_count,
        "class_count": len(profile.class_counts),
        "class_imbalance_ratio": profile.class_imbalance_ratio,
        "image_width_px": profile.image_width_px.to_document(),
        "image_height_px": profile.image_height_px.to_document(),
        "image_aspect_ratio": profile.image_aspect_ratio.to_document(),
        "object_count": profile.object_count,
        "instance_count": profile.instance_count,
        "empty_sample_count": profile.empty_sample_count,
        "bbox_area_ratio": _optional_summary(profile.bbox_area_ratio),
        "bbox_aspect_ratio": _optional_summary(profile.bbox_aspect_ratio),
        "mask_area_ratio": _optional_summary(profile.mask_area_ratio),
        "approximation_flags": list(profile.approximation_flags),
        "warning_codes": list(profile.warnings),
    }


def _runtime_document(
    readiness: TrainingAgentReadiness,
    capability: RuntimeCapabilityEvidence | None,
) -> dict[str, object]:
    return {
        "status": readiness.runtime_status,
        "blocker_codes": list(readiness.runtime_blocker_codes),
        "capability": (
            None
            if capability is None
            else {
                "capability_digest": capability.capability_digest,
                "resolved_device": capability.resolved_device,
                "max_safe_batch_size": capability.max_safe_batch_size,
                "max_safe_image_size": capability.max_safe_image_size,
            }
        ),
    }


def _advice_document(
    advice: TrainingRecipeAdvice | None,
    request: TrainingRecipeAdviceRequest,
) -> dict[str, object] | None:
    if advice is None:
        return None
    evidence_digests = {
        advice.request_digest,
        advice.dataset_profile_digest,
        advice.current_recipe_digest,
        advice.mode_policy_digest,
        advice.search_policy_digest,
    }
    if request.runtime_capability is not None:
        evidence_digests.add(request.runtime_capability.capability_digest)
    _require_sorted_codes(advice.warnings, "advice.warnings")
    return {
        "digest": advice.canonical_digest,
        "advisor_policy_ref": advice.advisor_policy_ref,
        "advisor_policy_revision": advice.advisor_policy_revision,
        "search_policy_ref": advice.search_policy_ref,
        "search_policy_revision": advice.search_policy_revision,
        "changed_dimensions": list(advice.changed_dimensions),
        "proposed_patch": [
            {
                "field": item.field,
                "before": item.before,
                "after": item.after,
                "rationale_code": item.rationale_code,
                "rationale": recipe_advice_rationale_text(item.rationale_code),
            }
            for item in advice.proposed_patch
        ],
        "unchanged_reasons": [
            {
                "field": item.field,
                "reason_code": item.reason_code,
                "rationale": recipe_advice_rationale_text(item.reason_code),
            }
            for item in advice.unchanged_reasons
        ],
        "warning_codes": list(advice.warnings),
        "evidence_digests": sorted(evidence_digests),
    }


def _optional_summary(value: object) -> dict[str, float] | None:
    to_document = getattr(value, "to_document", None)
    return to_document() if callable(to_document) else None


def _safe_optional_ref(
    value: str,
    *,
    field_name: str,
    omitted_reference_fields: list[str],
) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if _is_opaque_ref(text):
        return text
    omitted_reference_fields.append(field_name)
    return ""


def _require_opaque_ref(value: object, field_name: str) -> str:
    if type(value) is not str or not _is_opaque_ref(value):
        raise TrainingAgentContextError(
            f"{field_name} must be a path-free opaque reference"
        )
    return value


def _is_opaque_ref(value: str) -> bool:
    return bool(
        _OPAQUE_REF_PATTERN.fullmatch(value)
        and _WINDOWS_DRIVE_REF_PATTERN.match(value) is None
    )


def _require_code(value: object, field_name: str) -> str:
    if type(value) is not str or _CODE_PATTERN.fullmatch(value) is None:
        raise TrainingAgentContextError(
            f"{field_name} must be a stable machine-readable code"
        )
    return value


def _require_sorted_codes(values: tuple[str, ...], field_name: str) -> None:
    if type(values) is not tuple:
        raise TrainingAgentContextError(f"{field_name} must be tuple")
    for value in values:
        _require_code(value, f"{field_name}[]")
    if values != tuple(sorted(set(values))):
        raise TrainingAgentContextError(f"{field_name} must be sorted and unique")


def _require_digest(value: object, field_name: str) -> str:
    text = str(value or "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", text):
        raise TrainingAgentContextError(
            f"{field_name} must be a canonical SHA-256 digest"
        )
    return text


__all__ = [
    "MODEL_TRAINING_AGENT_COMPETENCE",
    "MODEL_TRAINING_AGENT_CONTEXT_FORMAT",
    "MODEL_TRAINING_READ_ONLY_BLOCKER",
    "READINESS_STATES",
    "RUNTIME_READINESS_STATES",
    "TRAINING_ACTIVITY_KINDS",
    "TRAINING_METRIC_SPLITS",
    "TrainingAgentActivity",
    "TrainingAgentContext",
    "TrainingAgentContextError",
    "TrainingAgentMetric",
    "TrainingAgentReadiness",
    "build_training_agent_context",
]
