"""Deterministic semantic command rule catalog."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any, Iterable, Mapping

from .intents import (
    SemanticAction,
    SemanticContext,
    SemanticDecisionSource,
    SemanticIntent,
    SemanticTargetKind,
)
from .normalization import contains_phrase, normalize_text, tokenize


STATE_MARKERS = (
    "это",
    "этот",
    "эта",
    "данный",
    "данная",
    "выбранный",
    "выбранная",
    "является",
    "состояние",
    "this is",
    "this",
    "selected",
    "current",
    "is",
    "state",
)
COMMAND_MARKERS = (
    "создай",
    "создать",
    "нарисуй",
    "добавь",
    "сделай",
    "свяжи",
    "связать",
    "помести",
    "привяжи",
    "задай",
    "поставь",
    "переключи",
    "режим",
    "выбери инструмент",
    "включи",
    "create",
    "draw",
    "add",
    "make",
    "connect",
    "attach",
    "put",
    "link",
    "set",
    "switch",
    "mode",
    "select tool",
    "enable",
)

DEFAULT_RULE_CATALOG_RESOURCE = "rules_catalog.json"


@dataclass(frozen=True)
class SemanticRule:
    rule_id: str
    phrases: tuple[str, ...]
    required_terms: tuple[str, ...] = ()
    excluded_terms: tuple[str, ...] = ()
    action: str = ""
    target_kind: str = ""
    target_state: str = ""
    tool_purpose: str = ""
    tool_shape: str = ""
    feature_kind: str = ""
    edge_type: str = ""
    confidence: float = 0.7
    priority: int = 0

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "SemanticRule":
        return semantic_rule_from_mapping(value)

    def match_phrase(self, normalized_text: str) -> str:
        for phrase in sorted(self.phrases, key=lambda item: len(item), reverse=True):
            normalized_phrase = normalize_text(phrase)
            if normalized_phrase and contains_phrase(
                normalized_text,
                normalized_phrase,
            ):
                return phrase
        return ""

    def matches_terms(self, normalized_text: str) -> bool:
        for term in self.required_terms:
            if not contains_phrase(normalized_text, term):
                return False
        for term in self.excluded_terms:
            if contains_phrase(normalized_text, term):
                return False
        return True

    def to_intent(
        self,
        *,
        source_text: str,
        normalized_text: str,
        matched_phrase: str,
        context: SemanticContext,
        confidence: float,
    ) -> SemanticIntent:
        target_kind = self.target_kind or context.target_kind
        target_id = context.target_id
        if not target_kind and context.selection_subject_kind:
            target_kind = context.selection_subject_kind
            target_id = context.selection_subject_id
        return SemanticIntent(
            intent_id=self.rule_id,
            action=self.action,
            target_kind=target_kind or SemanticTargetKind.UNKNOWN.value,
            target_id=target_id or context.selection_subject_id,
            target_state=self.target_state,
            tool_purpose=self.tool_purpose,
            tool_shape=self.tool_shape,
            feature_kind=self.feature_kind,
            edge_type=self.edge_type,
            confidence=confidence,
            source_text=source_text,
            normalized_text=normalized_text,
            matched_phrase=matched_phrase,
            rule_id=self.rule_id,
            decision_source=SemanticDecisionSource.RULES.value,
            slots={
                "priority": self.priority,
                "specificity": self.specificity,
            },
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "phrases": list(self.phrases),
            "required_terms": list(self.required_terms),
            "excluded_terms": list(self.excluded_terms),
            "action": self.action,
            "target_kind": self.target_kind,
            "target_state": self.target_state,
            "tool_purpose": self.tool_purpose,
            "tool_shape": self.tool_shape,
            "feature_kind": self.feature_kind,
            "edge_type": self.edge_type,
            "confidence": float(self.confidence),
            "priority": int(self.priority),
        }

    @property
    def specificity(self) -> int:
        values = (
            self.target_kind,
            self.target_state,
            self.tool_purpose,
            self.tool_shape,
            self.feature_kind,
            self.edge_type,
        )
        return sum(1 for value in values if str(value or "").strip())


def default_rules() -> tuple[SemanticRule, ...]:
    return rules_from_catalog(default_rule_catalog())


def default_rule_catalog() -> tuple[dict[str, Any], ...]:
    """Return the built-in rule catalog in a JSON-compatible shape."""

    return load_rule_catalog(DEFAULT_RULE_CATALOG_RESOURCE)


def load_rule_catalog(resource_name: str = DEFAULT_RULE_CATALOG_RESOURCE) -> tuple[dict[str, Any], ...]:
    """Load a declarative rule catalog from package resources."""

    package_name = __package__ or "selection_semantics"
    resource = files(package_name).joinpath(str(resource_name or ""))
    try:
        raw_payload = json.loads(resource.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"selection_semantics.rule_catalog_load_failed: {resource_name}"
        ) from exc
    return _validate_rule_catalog(raw_payload, source=str(resource_name or ""))


def load_rule_catalog_file(path: str | Path) -> tuple[dict[str, Any], ...]:
    """Load a declarative rule catalog from an explicit local JSON file."""

    catalog_path = Path(path).expanduser()
    if not catalog_path.is_file():
        raise FileNotFoundError(
            f"selection_semantics.rule_catalog_not_found: {catalog_path}"
        )
    try:
        raw_payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"selection_semantics.rule_catalog_load_failed: {catalog_path}"
        ) from exc
    return _validate_rule_catalog(raw_payload, source=str(catalog_path))


def rules_from_catalog(catalog: Iterable[Mapping[str, Any]]) -> tuple[SemanticRule, ...]:
    return tuple(semantic_rule_from_mapping(item) for item in catalog)


def _validate_rule_catalog(
    raw_payload: object,
    *,
    source: str,
) -> tuple[dict[str, Any], ...]:
    if not isinstance(raw_payload, list):
        raise ValueError(
            f"selection_semantics.rule_catalog_invalid: {source} must be a list."
        )
    catalog: list[dict[str, Any]] = []
    for index, item in enumerate(raw_payload):
        if not isinstance(item, Mapping):
            raise ValueError(
                "selection_semantics.rule_catalog_invalid: "
                f"{source} item {index} must be an object."
            )
        catalog.append(dict(item))
    return tuple(catalog)


def semantic_rule_from_mapping(value: Mapping[str, Any]) -> SemanticRule:
    phrases = _string_tuple(value.get("phrases"))
    if not phrases:
        raise ValueError("Semantic rule catalog item requires non-empty 'phrases'.")
    return SemanticRule(
        rule_id=_required_string(value, "rule_id"),
        phrases=phrases,
        required_terms=_string_tuple(value.get("required_terms")),
        excluded_terms=_string_tuple(value.get("excluded_terms")),
        action=str(value.get("action") or ""),
        target_kind=str(value.get("target_kind") or ""),
        target_state=str(value.get("target_state") or ""),
        tool_purpose=str(value.get("tool_purpose") or ""),
        tool_shape=str(value.get("tool_shape") or ""),
        feature_kind=str(value.get("feature_kind") or ""),
        edge_type=str(value.get("edge_type") or ""),
        confidence=_rule_base_score(value.get("confidence", 0.7)),
        priority=int(value.get("priority", 0) or 0),
    )


def score_rule(
    rule: SemanticRule,
    *,
    normalized_text: str,
    matched_phrase: str,
    context: SemanticContext,
) -> float:
    """Ranking heuristic, not an estimate of the probability of correctness."""
    score = _rule_base_score(rule.confidence)
    phrase_len = len(tokenize(matched_phrase))
    score += min(0.12, phrase_len * 0.015)
    score += min(0.08, max(0, int(rule.priority)) / 1000.0)
    score += min(0.06, rule.specificity * 0.01)

    has_state_marker = any(
        contains_phrase(normalized_text, marker) for marker in STATE_MARKERS
    )
    has_command_marker = any(
        contains_phrase(normalized_text, marker) for marker in COMMAND_MARKERS
    )
    if rule.action in {
        SemanticAction.SET_ELEMENT_TYPE.value,
        SemanticAction.SET_FEATURE_KIND.value,
        SemanticAction.SET_EDGE_TYPE.value,
    }:
        if has_state_marker:
            score += 0.12
        if has_command_marker and not has_state_marker:
            score -= 0.24
    if rule.action in {
        SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value,
        SemanticAction.REQUEST_TOOL_MODE.value,
        SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS.value,
    }:
        if has_command_marker:
            score += 0.18
        if has_state_marker and not has_command_marker:
            score -= 0.16

    if context.target_kind and context.target_kind == rule.target_kind:
        score += 0.05
    if context.target_kind and rule.target_kind and context.target_kind != rule.target_kind:
        score -= 0.18
    return max(0.0, min(1.0, score))


def _rule_base_score(value: object) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError("Semantic rule confidence must be a finite number between 0 and 1.")
    return float(value)


def rule_sort_key(intent: SemanticIntent) -> tuple[Any, ...]:
    return (
        -float(intent.confidence),
        -int((intent.slots or {}).get("priority", 0) or 0),
        -len(tokenize(intent.matched_phrase)),
        -int((intent.slots or {}).get("specificity", 0) or 0),
        intent.rule_id,
    )


def _required_string(value: Mapping[str, Any], key: str) -> str:
    result = str(value.get(key) or "").strip()
    if not result:
        raise ValueError(f"Semantic rule catalog item requires {key!r}.")
    return result


def _string_tuple(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if str(item or "").strip())
    return ()
