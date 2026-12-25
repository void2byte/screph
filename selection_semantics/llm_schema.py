"""Structured LLM contract for semantic selection decisions."""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

from screen_selector.selector.domain.features import FeatureKind
from screen_selector.selector.domain.models import EdgeType, ElementType

from .diagnostics import diagnostic
from .intents import SemanticAction, SemanticContext, SemanticDecisionSource, SemanticIntent
from .normalization import normalize_text


SEMANTIC_INTENT_JSON_ROLE = "selection_semantics.intent_decision"
SEMANTIC_INTENT_RESPONSE_FORMAT_NAME = "selection_semantics_intent_decision"
SEMANTIC_INTENT_SCHEMA_VERSION = 1

ALLOWED_ACTIONS = (
    SemanticAction.SET_ELEMENT_TYPE.value,
    SemanticAction.SET_FEATURE_KIND.value,
    SemanticAction.SET_EDGE_TYPE.value,
    SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value,
    SemanticAction.REQUEST_TOOL_MODE.value,
    SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS.value,
    SemanticAction.CONFIRM_PENDING_REVIEW.value,
    SemanticAction.REJECT_PENDING_REVIEW.value,
    SemanticAction.NO_ACTION.value,
)
ALLOWED_TARGET_KINDS = (
    "element",
    "feature",
    "feature_match",
    "edge",
    "canvas",
    "unknown",
)
ALLOWED_ELEMENT_STATES = tuple(item.value for item in ElementType)
ALLOWED_FEATURE_KINDS = tuple(item.value for item in FeatureKind)
ALLOWED_EDGE_TYPES = tuple(item.value for item in EdgeType)
ALLOWED_TOOL_PURPOSES = (
    "element",
    "selection_area",
    "feature",
    "feature_target",
    "element_relation",
    "edit",
    "selection",
)
ALLOWED_TOOL_SHAPES = ("rect", "ellipse", "polygon", "path", "point", "")


class SemanticLlmParseError(ValueError):
    """Raised when LLM semantic command output cannot be trusted."""


def semantic_intent_json_schema(
    mode_catalog: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
) -> dict[str, Any]:
    tool_modes = sorted(
        str(item.get("mode") or "")
        for item in (mode_catalog or ())
        if isinstance(item, Mapping) and str(item.get("mode") or "").strip()
    )
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["json_role", "schema_version", "decision", "diagnostics"],
        "properties": {
            "json_role": {"type": "string", "const": SEMANTIC_INTENT_JSON_ROLE},
            "schema_version": {"type": "integer", "const": SEMANTIC_INTENT_SCHEMA_VERSION},
            "decision": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "action",
                    "target_kind",
                    "target_state",
                    "tool_purpose",
                    "tool_shape",
                    "tool_mode",
                    "feature_kind",
                    "edge_type",
                    "confidence",
                    "rationale",
                    "matched_phrases",
                    "requires_review",
                ],
                "properties": {
                    "action": {"type": "string", "enum": list(ALLOWED_ACTIONS)},
                    "target_kind": {"type": "string", "enum": list(ALLOWED_TARGET_KINDS)},
                    "target_state": {"type": "string", "enum": ["", *ALLOWED_ELEMENT_STATES]},
                    "tool_purpose": {"type": "string", "enum": ["", *ALLOWED_TOOL_PURPOSES]},
                    "tool_shape": {"type": "string", "enum": list(ALLOWED_TOOL_SHAPES)},
                    "tool_mode": (
                        {"type": "string", "enum": ["", *tool_modes]}
                        if tool_modes
                        else {"type": "string"}
                    ),
                    "feature_kind": {"type": "string", "enum": ["", *ALLOWED_FEATURE_KINDS, "target"]},
                    "edge_type": {"type": "string", "enum": ["", *ALLOWED_EDGE_TYPES]},
                    "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "rationale": {"type": "string", "maxLength": 800},
                    "matched_phrases": {
                        "type": "array",
                        "maxItems": 8,
                        "items": {"type": "string", "maxLength": 120},
                    },
                    "requires_review": {"type": "boolean"},
                },
            },
            "diagnostics": {
                "type": "array",
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["code", "severity", "message"],
                    "properties": {
                        "code": {"type": "string"},
                        "severity": {"type": "string", "enum": ["info", "warning", "error"]},
                        "message": {"type": "string"},
                    },
                },
            },
        },
    }


def semantic_intent_response_format(
    mode_catalog: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": SEMANTIC_INTENT_RESPONSE_FORMAT_NAME,
            "strict": True,
            "schema": semantic_intent_json_schema(mode_catalog),
        },
    }


def parse_semantic_intent_response(
    response_text: str,
    *,
    context: SemanticContext,
    source_text: str,
    normalized_text: str | None = None,
    llm_profile_id: str = "",
    llm_model_id: str = "",
    llm_request_id: str = "",
    allow_markdown_fallback: bool = True,
) -> SemanticIntent | None:
    data = _load_json_object(
        response_text,
        allow_markdown_fallback=allow_markdown_fallback,
    )
    json_role_diagnostics = _json_role_diagnostics(data.get("json_role"))
    if int(data.get("schema_version", 0) or 0) != SEMANTIC_INTENT_SCHEMA_VERSION:
        raise SemanticLlmParseError("Unsupported semantic intent schema_version")
    decision = data.get("decision")
    if not isinstance(decision, Mapping):
        raise SemanticLlmParseError("Semantic intent decision must be an object")
    action = _allowed(
        decision.get("action"),
        ALLOWED_ACTIONS,
        "decision.action",
    )
    diagnostics = [
        *json_role_diagnostics,
        *_diagnostics(data.get("diagnostics", [])),
    ]
    if action == SemanticAction.NO_ACTION.value:
        return None
    target_kind = _allowed(
        decision.get("target_kind"),
        ALLOWED_TARGET_KINDS,
        "decision.target_kind",
        default="unknown",
    )
    target_state = _allowed(
        decision.get("target_state"),
        ("", *ALLOWED_ELEMENT_STATES),
        "decision.target_state",
    )
    tool_purpose = _allowed(
        decision.get("tool_purpose"),
        ("", *ALLOWED_TOOL_PURPOSES),
        "decision.tool_purpose",
    )
    tool_shape = _allowed(
        decision.get("tool_shape"),
        ALLOWED_TOOL_SHAPES,
        "decision.tool_shape",
    )
    feature_kind = _allowed(
        decision.get("feature_kind"),
        ("", *ALLOWED_FEATURE_KINDS, "target"),
        "decision.feature_kind",
    )
    edge_type = _allowed(
        decision.get("edge_type"),
        ("", *ALLOWED_EDGE_TYPES),
        "decision.edge_type",
    )
    confidence = _bounded_confidence(decision.get("confidence", 0.0))
    matched_phrases = decision.get("matched_phrases", [])
    matched_phrase = ""
    if isinstance(matched_phrases, list) and matched_phrases:
        matched_phrase = str(matched_phrases[0] or "")[:120]
    return SemanticIntent(
        intent_id="llm.semantic_selection",
        action=action,
        target_kind=target_kind,
        target_id=context.target_id or context.selection_subject_id,
        target_state=target_state,
        tool_purpose=tool_purpose,
        tool_shape=tool_shape,
        feature_kind=feature_kind,
        edge_type=edge_type,
        confidence=confidence,
        source_text=source_text,
        normalized_text=normalized_text or normalize_text(source_text),
        matched_phrase=matched_phrase,
        rule_id="",
        decision_source=SemanticDecisionSource.LLM.value,
        llm_profile_id=llm_profile_id,
        llm_model_id=llm_model_id,
        llm_request_id=llm_request_id,
        llm_rationale=str(decision.get("rationale") or "")[:800],
        requires_review=bool(decision.get("requires_review", False)),
        slots={
            "llm_tool_mode": str(decision.get("tool_mode") or ""),
            "matched_phrases": [
                str(item or "")[:120]
                for item in matched_phrases
                if str(item or "").strip()
            ]
            if isinstance(matched_phrases, list)
            else [],
        },
        diagnostics=tuple(diagnostics),
    )


def _load_json_object(text: str, *, allow_markdown_fallback: bool) -> dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        raise SemanticLlmParseError("Empty semantic intent response")
    if raw.startswith("{") and raw.endswith("}"):
        candidate = raw
    elif allow_markdown_fallback:
        candidate = raw
        if candidate.startswith("```json"):
            candidate = candidate[7:]
        elif candidate.startswith("```"):
            candidate = candidate[3:]
        if candidate.endswith("```"):
            candidate = candidate[:-3]
        candidate = candidate.strip()
        if not (candidate.startswith("{") and candidate.endswith("}")):
            matches = re.findall(r"\{[\s\S]*\}", candidate)
            if len(matches) == 1:
                candidate = matches[0]
            else:
                raise SemanticLlmParseError("No single JSON object in response")
    else:
        raise SemanticLlmParseError("Semantic intent response must be JSON")
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise SemanticLlmParseError(f"Invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SemanticLlmParseError("Semantic intent response root must be an object")
    return data


def _json_role_diagnostics(value: object) -> list[dict[str, Any]]:
    json_role = str(value or "").strip()
    if json_role == SEMANTIC_INTENT_JSON_ROLE:
        return []
    if json_role == SEMANTIC_INTENT_RESPONSE_FORMAT_NAME:
        return [
            diagnostic(
                "selection_semantics.llm_json_role_alias",
                (
                    "LLM returned the response_format name as json_role; "
                    "accepted as semantic intent with a warning."
                ),
                severity="warning",
                returned_json_role=json_role,
                expected_json_role=SEMANTIC_INTENT_JSON_ROLE,
            )
        ]
    raise SemanticLlmParseError(
        "Invalid json_role for semantic intent: "
        f"got {json_role!r}, expected {SEMANTIC_INTENT_JSON_ROLE!r}"
    )


def _allowed(value: object, allowed: tuple[str, ...], field_name: str, default: str = "") -> str:
    text = str(value or default or "").strip()
    if text in allowed:
        return text
    raise SemanticLlmParseError(
        f"selection_semantics.llm_value_not_allowed: {field_name}={text!r}"
    )


def _bounded_confidence(value: object) -> float:
    try:
        numeric = float(value)
    except Exception:
        numeric = 0.0
    return max(0.0, min(1.0, numeric))


def _diagnostics(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    items: list[dict[str, Any]] = []
    for item in value[:12]:
        if not isinstance(item, Mapping):
            continue
        items.append(
            diagnostic(
                str(item.get("code") or "selection_semantics.llm_diagnostic"),
                str(item.get("message") or ""),
                severity=str(item.get("severity") or "info"),
            )
        )
    return items
