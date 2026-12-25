"""Core payloads for semantic selection command decisions."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class SemanticInputKind(str, Enum):
    TEXT = "text"
    VISUAL_CONTEXT_REF = "visual_context_ref"


class SemanticTargetKind(str, Enum):
    ELEMENT = "element"
    FEATURE = "feature"
    FEATURE_MATCH = "feature_match"
    EDGE = "edge"
    CANVAS = "canvas"
    UNKNOWN = "unknown"


class SemanticAction(str, Enum):
    SET_CURRENT_SUBJECT_STATE = "set_current_subject_state"
    SET_ELEMENT_TYPE = "set_element_type"
    SET_FEATURE_KIND = "set_feature_kind"
    SET_EDGE_TYPE = "set_edge_type"
    CREATE_HIERARCHY_TO_PREVIOUS = "create_hierarchy_to_previous"
    REQUEST_TOOL_MODE = "request_tool_mode"
    REQUEST_SELECTION_AREA_FROM_SUBJECTS = "request_selection_area_from_subjects"
    CONFIRM_PENDING_REVIEW = "confirm_pending_review"
    REJECT_PENDING_REVIEW = "reject_pending_review"
    DIAGNOSTIC = "diagnostic"
    NO_ACTION = "no_action"


class SemanticDecisionSource(str, Enum):
    RULES = "rules"
    LLM = "llm"
    RULES_AND_LLM = "rules_and_llm"


@dataclass(frozen=True)
class SemanticContext:
    target_kind: str = ""
    target_id: str = ""
    selection_subject_kind: str = ""
    selection_subject_id: str = ""
    current_mode: str = ""
    language_hint: str = ""
    source: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_object(cls, value: object | None) -> "SemanticContext":
        if value is None:
            return cls()
        if isinstance(value, SemanticContext):
            return value
        converter = getattr(value, "to_semantic_context", None)
        if callable(converter):
            converted = converter()
            if converted is value:
                raise TypeError("to_semantic_context() returned the same object")
            return cls.from_object(converted)
        if isinstance(value, Mapping):
            return cls(
                target_kind=str(value.get("target_kind") or ""),
                target_id=str(value.get("target_id") or ""),
                selection_subject_kind=str(value.get("selection_subject_kind") or ""),
                selection_subject_id=str(value.get("selection_subject_id") or ""),
                current_mode=str(value.get("current_mode") or ""),
                language_hint=str(value.get("language_hint") or ""),
                source=str(value.get("source") or ""),
                metadata=dict(value.get("metadata") or {}),
            )
        return cls(
            target_kind=str(getattr(value, "target_kind", "") or ""),
            target_id=str(getattr(value, "target_id", "") or ""),
            selection_subject_kind=str(
                getattr(value, "selection_subject_kind", "") or ""
            ),
            selection_subject_id=str(getattr(value, "selection_subject_id", "") or ""),
            current_mode=str(getattr(value, "current_mode", "") or ""),
            language_hint=str(getattr(value, "language_hint", "") or ""),
            source=str(getattr(value, "source", "") or ""),
            metadata=dict(getattr(value, "metadata", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "selection_subject_kind": self.selection_subject_kind,
            "selection_subject_id": self.selection_subject_id,
            "current_mode": self.current_mode,
            "language_hint": self.language_hint,
            "source": self.source,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class SemanticCommandInput:
    input_kind: str = SemanticInputKind.TEXT.value
    text: str = ""
    source: str = ""
    language_hint: str = ""
    target_ref: str = ""
    visual_context_ref: str = ""
    visual_summary: dict[str, Any] = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_text(
        cls,
        text: str,
        context: object | None = None,
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> "SemanticCommandInput":
        semantic_context = SemanticContext.from_object(context)
        return cls(
            input_kind=SemanticInputKind.TEXT.value,
            text=str(text or ""),
            source=semantic_context.source,
            language_hint=semantic_context.language_hint,
            target_ref=_target_ref(semantic_context),
            refs=_minimal_refs(semantic_context),
            metadata=dict(metadata or {}),
        )

    @classmethod
    def from_visual_context(
        cls,
        visual_ref: str,
        summary: Mapping[str, Any] | None,
        context: object | None = None,
        *,
        supplemental_text: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> "SemanticCommandInput":
        semantic_context = SemanticContext.from_object(context)
        return cls(
            input_kind=SemanticInputKind.VISUAL_CONTEXT_REF.value,
            text=str(supplemental_text or ""),
            source=semantic_context.source,
            language_hint=semantic_context.language_hint,
            target_ref=_target_ref(semantic_context),
            visual_context_ref=str(visual_ref or ""),
            visual_summary=dict(summary or {}),
            refs=_minimal_refs(semantic_context),
            metadata=dict(metadata or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_kind": self.input_kind,
            "text": self.text,
            "source": self.source,
            "language_hint": self.language_hint,
            "target_ref": self.target_ref,
            "visual_context_ref": self.visual_context_ref,
            "visual_summary": dict(self.visual_summary or {}),
            "refs": dict(self.refs or {}),
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class SemanticDecisionContext:
    target_kind: str = ""
    target_id: str = ""
    selection_subject_kind: str = ""
    selection_subject_id: str = ""
    current_mode: str = ""
    language_hint: str = ""
    source: str = ""
    selector_context: dict[str, Any] = field(default_factory=dict)
    mode_catalog: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_context(cls, context: object | None) -> "SemanticDecisionContext":
        semantic_context = SemanticContext.from_object(context)
        metadata = dict(semantic_context.metadata or {})
        selector_context = metadata.pop("selector_context", {})
        mode_catalog = metadata.pop("mode_catalog", ())
        return cls(
            target_kind=semantic_context.target_kind,
            target_id=semantic_context.target_id,
            selection_subject_kind=semantic_context.selection_subject_kind,
            selection_subject_id=semantic_context.selection_subject_id,
            current_mode=semantic_context.current_mode,
            language_hint=semantic_context.language_hint,
            source=semantic_context.source,
            selector_context=(
                dict(selector_context) if isinstance(selector_context, Mapping) else {}
            ),
            mode_catalog=tuple(
                dict(item) for item in _mapping_items(mode_catalog)
            ),
            metadata=metadata,
        )

    def to_semantic_context(self) -> SemanticContext:
        metadata = dict(self.metadata or {})
        if self.selector_context:
            metadata["selector_context"] = dict(self.selector_context)
        if self.mode_catalog:
            metadata["mode_catalog"] = [dict(item) for item in self.mode_catalog]
        return SemanticContext(
            target_kind=self.target_kind,
            target_id=self.target_id,
            selection_subject_kind=self.selection_subject_kind,
            selection_subject_id=self.selection_subject_id,
            current_mode=self.current_mode,
            language_hint=self.language_hint,
            source=self.source,
            metadata=metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "selection_subject_kind": self.selection_subject_kind,
            "selection_subject_id": self.selection_subject_id,
            "current_mode": self.current_mode,
            "language_hint": self.language_hint,
            "source": self.source,
            "selector_context": dict(self.selector_context or {}),
            "mode_catalog": [dict(item) for item in self.mode_catalog],
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class SemanticIntent:
    intent_id: str = ""
    action: str = ""
    target_kind: str = ""
    target_id: str = ""
    target_state: str = ""
    tool_purpose: str = ""
    tool_shape: str = ""
    feature_kind: str = ""
    edge_type: str = ""
    confidence: float = 0.0
    source_text: str = ""
    normalized_text: str = ""
    matched_phrase: str = ""
    rule_id: str = ""
    decision_source: str = SemanticDecisionSource.RULES.value
    llm_profile_id: str = ""
    llm_model_id: str = ""
    llm_request_id: str = ""
    llm_rationale: str = ""
    requires_review: bool = False
    slots: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def score_kind(self) -> str:
        return (
            "rule_heuristic" if self.decision_source == SemanticDecisionSource.RULES.value
            else "model_reported"
        )

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "SemanticIntent":
        diagnostics_raw = value.get("diagnostics", ())
        diagnostics = []
        if isinstance(diagnostics_raw, (list, tuple)):
            diagnostics = [
                dict(item) for item in diagnostics_raw if isinstance(item, Mapping)
            ]
        slots = value.get("slots", {})
        return cls(
            intent_id=str(value.get("intent_id") or ""),
            action=str(value.get("action") or ""),
            target_kind=str(value.get("target_kind") or ""),
            target_id=str(value.get("target_id") or ""),
            target_state=str(value.get("target_state") or ""),
            tool_purpose=str(value.get("tool_purpose") or ""),
            tool_shape=str(value.get("tool_shape") or ""),
            feature_kind=str(value.get("feature_kind") or ""),
            edge_type=str(value.get("edge_type") or ""),
            confidence=float(value.get("confidence") or 0.0),
            source_text=str(value.get("source_text") or ""),
            normalized_text=str(value.get("normalized_text") or ""),
            matched_phrase=str(value.get("matched_phrase") or ""),
            rule_id=str(value.get("rule_id") or ""),
            decision_source=str(
                value.get("decision_source") or SemanticDecisionSource.RULES.value
            ),
            llm_profile_id=str(value.get("llm_profile_id") or ""),
            llm_model_id=str(value.get("llm_model_id") or ""),
            llm_request_id=str(value.get("llm_request_id") or ""),
            llm_rationale=str(value.get("llm_rationale") or ""),
            requires_review=bool(value.get("requires_review", False)),
            slots=dict(slots or {}) if isinstance(slots, Mapping) else {},
            diagnostics=tuple(diagnostics),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "action": self.action,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "target_state": self.target_state,
            "tool_purpose": self.tool_purpose,
            "tool_shape": self.tool_shape,
            "feature_kind": self.feature_kind,
            "edge_type": self.edge_type,
            "confidence": float(self.confidence),
            "source_text": self.source_text,
            "normalized_text": self.normalized_text,
            "matched_phrase": self.matched_phrase,
            "rule_id": self.rule_id,
            "decision_source": self.decision_source,
            "llm_profile_id": self.llm_profile_id,
            "llm_model_id": self.llm_model_id,
            "llm_request_id": self.llm_request_id,
            "llm_rationale": self.llm_rationale,
            "requires_review": bool(self.requires_review),
            "slots": dict(self.slots or {}),
            "diagnostics": [dict(item) for item in self.diagnostics],
        }


@dataclass(frozen=True)
class SemanticMatchResult:
    source_text: str
    normalized_text: str
    context: SemanticContext = field(default_factory=SemanticContext)
    candidates: tuple[SemanticIntent, ...] = field(default_factory=tuple)
    best_intent: SemanticIntent | None = None
    diagnostics: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    ambiguous: bool = False
    requires_clarification: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_text": self.source_text,
            "normalized_text": self.normalized_text,
            "context": self.context.to_dict(),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "best_intent": (
                self.best_intent.to_dict() if self.best_intent is not None else None
            ),
            "diagnostics": [dict(item) for item in self.diagnostics],
            "ambiguous": bool(self.ambiguous),
            "requires_clarification": self.requires_clarification,
            "score_kind": "rule_heuristic",
        }


def _target_ref(context: SemanticContext) -> str:
    if context.target_kind and context.target_id:
        return f"{context.target_kind}:{context.target_id}"
    return context.target_id


def _minimal_refs(context: SemanticContext) -> dict[str, str]:
    refs: dict[str, str] = {}
    for key, value in (
        ("target_kind", context.target_kind),
        ("target_id", context.target_id),
        ("selection_subject_kind", context.selection_subject_kind),
        ("selection_subject_id", context.selection_subject_id),
    ):
        text = str(value or "").strip()
        if text:
            refs[key] = text
    return refs


def _mapping_items(value: object) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(item for item in value if isinstance(item, Mapping))
