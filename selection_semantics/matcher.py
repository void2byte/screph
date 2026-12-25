"""Rule-based semantic command matcher."""

from __future__ import annotations

from dataclasses import replace
import re
from typing import Iterable

from .diagnostics import diagnostic
from .intents import SemanticAction, SemanticContext, SemanticIntent, SemanticMatchResult
from .normalization import contains_phrase, normalize_text
from .rules import SemanticRule, default_rules, rule_sort_key, score_rule


_NEGATION_CUES = (
    "не", "нет", "нельзя", "никогда", "not", "no", "never",
    "don't", "doesn't", "didn't", "isn't", "aren't", "wasn't", "weren't",
    "can't", "cannot", "won't", "wouldn't", "shouldn't", "couldn't",
)
_UNCERTAINTY_CUES = ("возможно", "может быть", "похоже", "наверное", "maybe", "perhaps", "probably")
_QUOTATION = re.compile(r'["«»“”]|(?<!\w)\'.+?\'(?!\w)')
_REVIEW_ACTIONS = {
    SemanticAction.CONFIRM_PENDING_REVIEW.value,
    SemanticAction.REJECT_PENDING_REVIEW.value,
}


def match_text(
    text: str,
    context: SemanticContext | dict | object | None = None,
    *,
    rules: Iterable[SemanticRule] | None = None,
) -> SemanticMatchResult:
    source_text = str(text or "")
    normalized_text = normalize_text(source_text)
    semantic_context = SemanticContext.from_object(context)
    diagnostics: list[dict] = []
    if not normalized_text:
        diagnostics.append(
            diagnostic(
                "selection_semantics.empty_text",
                "Semantic command text is empty.",
                severity="warning",
            )
        )
        return SemanticMatchResult(
            source_text=source_text,
            normalized_text=normalized_text,
            context=semantic_context,
            diagnostics=tuple(diagnostics),
        )

    clarification_reason = ""
    if any(contains_phrase(normalized_text, cue) for cue in _NEGATION_CUES):
        clarification_reason = "Negation needs an explicit affirmative command; no action was selected."
    elif _QUOTATION.search(source_text):
        clarification_reason = "Quoted text is not treated as an instruction; enter the command directly."

    candidates: list[SemanticIntent] = []
    for rule in tuple(default_rules() if rules is None else rules):
        matched_phrase = rule.match_phrase(normalized_text)
        if not matched_phrase:
            continue
        if not rule.matches_terms(normalized_text):
            continue
        confidence = score_rule(
            rule,
            normalized_text=normalized_text,
            matched_phrase=matched_phrase,
            context=semantic_context,
        )
        if confidence <= 0.0:
            continue
        candidates.append(
            rule.to_intent(
                source_text=source_text,
                normalized_text=normalized_text,
                matched_phrase=matched_phrase,
                context=semantic_context,
                confidence=confidence,
            )
        )

    candidates.sort(key=rule_sort_key)
    if not candidates:
        if clarification_reason:
            diagnostics.append(diagnostic(
                "selection_semantics.input_requires_clarification", clarification_reason,
                severity="warning",
            ))
        diagnostics.append(
            diagnostic(
                "selection_semantics.no_rule_match",
                "No semantic command rule matched the text.",
                severity="info",
                source_text=source_text,
            )
        )
        return SemanticMatchResult(
            source_text=source_text,
            normalized_text=normalized_text,
            context=semantic_context,
            diagnostics=tuple(diagnostics),
            requires_clarification=bool(clarification_reason),
        )

    top = candidates[0]
    ambiguous = _is_ambiguous(top, candidates[1:])
    best_intent = None if ambiguous else top
    if not clarification_reason and _has_separate_decisions(normalized_text, candidates):
        clarification_reason = "The text names separate actions or alternatives; enter one command at a time."
    if best_intent is not None and top.target_kind in {"element", "feature", "edge"}:
        current_kind = semantic_context.target_kind or semantic_context.selection_subject_kind
        if not top.target_id or (current_kind and current_kind != top.target_kind):
            clarification_reason = "Select an object of the required kind before issuing this command."
    uncertain = "?" in source_text or any(
        contains_phrase(normalized_text, cue) for cue in _UNCERTAINTY_CUES
    )
    if uncertain and top.action in _REVIEW_ACTIONS:
        clarification_reason = "Confirmation or rejection must be explicit, not a question or suggestion."
    if clarification_reason:
        best_intent = None
        diagnostics.append(diagnostic(
            "selection_semantics.input_requires_clarification", clarification_reason,
            severity="warning",
        ))
    elif uncertain and best_intent is not None:
        alternatives = [
            candidate.to_dict() for candidate in candidates[1:]
            if _decision_signature(candidate) != _decision_signature(top)
        ][:3]
        explanation = diagnostic(
            "selection_semantics.rule_input_requires_review",
            "The text is uncertain or a question; review the proposed change before applying it.",
            severity="info", matched_phrase=top.matched_phrase,
            score_kind="rule_heuristic", alternatives=alternatives,
        )
        best_intent = replace(top, requires_review=True, diagnostics=(*top.diagnostics, explanation))
        candidates[0] = best_intent
    if ambiguous:
        diagnostics.append(
            diagnostic(
                "selection_semantics.ambiguous_rules",
                "Several semantic command rules matched with similar confidence.",
                severity="warning",
                source_text=source_text,
                candidates=[candidate.to_dict() for candidate in candidates[:5]],
            )
        )
    return SemanticMatchResult(
        source_text=source_text,
        normalized_text=normalized_text,
        context=semantic_context,
        candidates=tuple(candidates),
        best_intent=best_intent,
        diagnostics=tuple(diagnostics),
        ambiguous=ambiguous,
        requires_clarification=bool(clarification_reason),
    )


def match_best_intent(
    text: str,
    context: SemanticContext | dict | object | None = None,
    *,
    rules: Iterable[SemanticRule] | None = None,
) -> SemanticIntent | None:
    return match_text(text, context, rules=rules).best_intent


def explain_matches(
    text: str,
    context: SemanticContext | dict | object | None = None,
    *,
    rules: Iterable[SemanticRule] | None = None,
) -> list[dict]:
    return [
        candidate.to_dict()
        for candidate in match_text(text, context, rules=rules).candidates
    ]


def _is_ambiguous(top: SemanticIntent, rest: list[SemanticIntent]) -> bool:
    for candidate in rest:
        if abs(float(top.confidence) - float(candidate.confidence)) > 0.03:
            return False
        if _decision_signature(top) != _decision_signature(candidate):
            if _specificity_dominates(top, candidate):
                continue
            return True
    return False


def _has_separate_decisions(text: str, candidates: list[SemanticIntent]) -> bool:
    """Overlapping aliases may describe one action; disjoint decisions need clarification."""
    spans = []
    for candidate in candidates:
        phrase = normalize_text(candidate.matched_phrase)
        start = f" {text} ".find(f" {phrase} ")
        if start >= 0:
            spans.append((candidate, start, start + len(phrase)))
    for index, (left, start, end) in enumerate(spans):
        for right, other_start, other_end in spans[index + 1:]:
            if _decision_signature(left) == _decision_signature(right):
                continue
            if end <= other_start or other_end <= start:
                return True
    return False


def _decision_signature(intent: SemanticIntent) -> tuple[str, ...]:
    return (
        intent.action,
        intent.target_kind,
        intent.target_state,
        intent.tool_purpose,
        intent.tool_shape,
        intent.feature_kind,
        intent.edge_type,
    )


def _specificity_dominates(top: SemanticIntent, candidate: SemanticIntent) -> bool:
    top_priority = _slot_int(top, "priority")
    candidate_priority = _slot_int(candidate, "priority")
    top_specificity = _slot_int(top, "specificity")
    candidate_specificity = _slot_int(candidate, "specificity")
    return (
        top_priority > candidate_priority and top_specificity > candidate_specificity
    ) or (
        top_priority >= candidate_priority + 25
        and top_specificity >= candidate_specificity
    )


def _slot_int(intent: SemanticIntent, key: str) -> int:
    try:
        return int((intent.slots or {}).get(key, 0) or 0)
    except Exception:
        return 0
