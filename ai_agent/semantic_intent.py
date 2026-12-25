"""Shared semantic intent DTO for deterministic and LLM-assisted routing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


DEFAULT_LLM_ACTION_CONFIDENCE_THRESHOLD = 0.65


@dataclass(frozen=True)
class SemanticIntent:
    raw_text: str
    normalized_text: str
    confidence: float
    target_feature: str = ""
    candidate_action_kind: str = ""
    extracted_slots: Mapping[str, Any] = field(default_factory=dict)
    requires_confirmation: bool = False
    source: str = ""
    diagnostics: Mapping[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "confidence": max(0.0, min(1.0, float(self.confidence))),
            "target_feature": self.target_feature,
            "candidate_action_kind": self.candidate_action_kind,
            "extracted_slots": dict(self.extracted_slots or {}),
            "requires_confirmation": bool(self.requires_confirmation),
            "source": self.source,
            "diagnostics": dict(self.diagnostics or {}),
        }


def build_semantic_intent(
    *,
    raw_text: str,
    normalized_text: str = "",
    confidence: float,
    target_feature: str = "",
    candidate_action_kind: str = "",
    extracted_slots: Mapping[str, Any] | None = None,
    requires_confirmation: bool = False,
    source: str = "",
    diagnostics: Mapping[str, Any] | None = None,
) -> SemanticIntent:
    raw = str(raw_text or "")
    normalized = str(normalized_text or "").strip().lower() or raw.strip().lower()
    return SemanticIntent(
        raw_text=raw,
        normalized_text=normalized,
        confidence=max(0.0, min(1.0, float(confidence))),
        target_feature=str(target_feature or "").strip(),
        candidate_action_kind=str(candidate_action_kind or "").strip(),
        extracted_slots=dict(extracted_slots or {}),
        requires_confirmation=bool(requires_confirmation),
        source=str(source or "").strip(),
        diagnostics=dict(diagnostics or {}),
    )


def semantic_intent_from_action(
    *,
    raw_text: str,
    source: str,
    target_feature: str,
    action_kind: str,
    slots: Mapping[str, Any] | None = None,
    confidence: float = 1.0,
    requires_confirmation: bool = False,
) -> SemanticIntent:
    return build_semantic_intent(
        raw_text=raw_text,
        confidence=confidence,
        target_feature=target_feature,
        candidate_action_kind=action_kind,
        extracted_slots=slots or {},
        requires_confirmation=requires_confirmation,
        source=source,
    )


def semantic_intent_from_payload(payload: Mapping[str, Any]) -> SemanticIntent:
    """Validate an untrusted semantic-intent payload returned by an LLM."""
    if not isinstance(payload, Mapping):
        raise TypeError("Semantic intent payload must be a mapping")
    return build_semantic_intent(
        raw_text=str(payload.get("raw_text") or ""),
        normalized_text=str(payload.get("normalized_text") or ""),
        confidence=float(payload.get("confidence", 0.0)),
        target_feature=str(payload.get("target_feature") or ""),
        candidate_action_kind=str(payload.get("candidate_action_kind") or ""),
        extracted_slots=payload.get("extracted_slots")
        if isinstance(payload.get("extracted_slots"), Mapping)
        else {},
        requires_confirmation=bool(payload.get("requires_confirmation", False)),
        source=str(payload.get("source") or "llm"),
        diagnostics=payload.get("diagnostics")
        if isinstance(payload.get("diagnostics"), Mapping)
        else {},
    )


def llm_intent_allows_actions(
    intent: SemanticIntent,
    *,
    threshold: float = DEFAULT_LLM_ACTION_CONFIDENCE_THRESHOLD,
) -> bool:
    """Return whether an LLM-routed intent may produce proposed actions."""
    normalized_threshold = max(0.0, min(1.0, float(threshold)))
    return bool(
        intent.candidate_action_kind
        and intent.confidence >= normalized_threshold
    )
