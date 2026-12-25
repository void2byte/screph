"""Read-only attachment boundary for the model-training agent.

This module intentionally does not implement ``AgentAdapter``: AC-1 has no
action routes.  It only captures a sanitized domain projection and adapts it to
the common agent workspace contracts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from project_core import canonical_json_digest
from training_experiments.autotuning import (
    MODEL_TRAINING_AGENT_COMPETENCE,
    MODEL_TRAINING_AGENT_CONTEXT_FORMAT,
    TrainingAgentContext,
)

from ai_agent.chat.contracts import AgentInvocationContext
from ai_agent.contracts import AgentContextSnapshot

MODEL_TRAINING_AGENT_SOURCE = "learning.model_training"
MODEL_TRAINING_CONTEXT_METADATA_KEY = "model_training_context"

TrainingAgentContextProvider = Callable[[], TrainingAgentContext]


class ModelTrainingAgentPortError(RuntimeError):
    """Raised when the attached Learning owner returns an invalid snapshot."""


@dataclass(frozen=True, slots=True)
class ModelTrainingAgentPort:
    """Attached callback that captures current Learning state on every refresh."""

    context_provider: TrainingAgentContextProvider

    def __post_init__(self) -> None:
        if not callable(self.context_provider):
            raise TypeError("context_provider must be callable")

    def capture_context(self) -> TrainingAgentContext:
        context = self.context_provider()
        if not isinstance(context, TrainingAgentContext):
            raise ModelTrainingAgentPortError(
                "Training agent provider returned another context type"
            )
        return context

    def capture_snapshot(self, *, session_id: str = "") -> AgentContextSnapshot:
        context = self.capture_context()
        document = context.to_document()
        digest = context.canonical_digest
        if canonical_json_digest(document) != digest:
            raise ModelTrainingAgentPortError(
                "Training agent context changed during capture"
            )
        return AgentContextSnapshot(
            source=MODEL_TRAINING_AGENT_SOURCE,
            competence=MODEL_TRAINING_AGENT_COMPETENCE,
            subject_type=context.subject_kind,
            subject_id=context.subject_ref,
            project_path="",
            session_id=str(session_id or ""),
            metadata={
                MODEL_TRAINING_CONTEXT_METADATA_KEY: document,
                "model_training_context_digest": digest,
                "project_ref": context.project_ref,
                "project_bound": True,
                "privacy_mode": "sanitized_text_metadata",
                "allowed_actions": [],
            },
        )


def build_model_training_invocation_context(
    context_payload: Mapping[str, Any],
) -> AgentInvocationContext:
    """Create the strict no-action invocation used by the focused workspace."""

    payload = _mapping(context_payload)
    if str(payload.get("competence") or "") != MODEL_TRAINING_AGENT_COMPETENCE:
        raise ModelTrainingAgentPortError(
            "Model-training invocation requires model_training competence"
        )
    metadata = _mapping(payload.get("metadata"))
    document = _mapping(metadata.get(MODEL_TRAINING_CONTEXT_METADATA_KEY))
    if document.get("format") != MODEL_TRAINING_AGENT_CONTEXT_FORMAT:
        raise ModelTrainingAgentPortError(
            "Model-training invocation has no supported sanitized context"
        )
    if document.get("competence") != MODEL_TRAINING_AGENT_COMPETENCE:
        raise ModelTrainingAgentPortError(
            "Model-training context competence differs from the invocation"
        )
    context_digest = str(metadata.get("model_training_context_digest") or "")
    if not context_digest or canonical_json_digest(document) != context_digest:
        raise ModelTrainingAgentPortError(
            "Model-training context digest does not match its payload"
        )
    policy = _mapping(document.get("policy"))
    if list(policy.get("allowed_actions") or []) != []:
        raise ModelTrainingAgentPortError(
            "AC-1 model-training context must not expose actions"
        )
    return AgentInvocationContext(
        surface=str(payload.get("source") or MODEL_TRAINING_AGENT_SOURCE),
        action="chat",
        project_bound=True,
        safety_scope="model_training_read_only",
        competence=MODEL_TRAINING_AGENT_COMPETENCE,
        role_hint=MODEL_TRAINING_AGENT_COMPETENCE,
        allowed_actions=(),
        policy_gates={
            "enforce_allowed_actions": True,
            "model_training_read_only": True,
            "model_training_context_digest": context_digest,
        },
    )


def model_training_context_document(
    context_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Return a verified context document for the focused read-only tab."""

    build_model_training_invocation_context(context_payload)
    metadata = _mapping(_mapping(context_payload).get("metadata"))
    return _mapping(metadata.get(MODEL_TRAINING_CONTEXT_METADATA_KEY))


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


__all__ = [
    "MODEL_TRAINING_AGENT_SOURCE",
    "MODEL_TRAINING_CONTEXT_METADATA_KEY",
    "ModelTrainingAgentPort",
    "ModelTrainingAgentPortError",
    "TrainingAgentContextProvider",
    "build_model_training_invocation_context",
    "model_training_context_document",
]
