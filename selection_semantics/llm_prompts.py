"""Prompts for semantic selection LLM decisions."""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from .llm_schema import (
    ALLOWED_ACTIONS,
    ALLOWED_EDGE_TYPES,
    ALLOWED_ELEMENT_STATES,
    ALLOWED_FEATURE_KINDS,
    ALLOWED_TARGET_KINDS,
    ALLOWED_TOOL_PURPOSES,
    ALLOWED_TOOL_SHAPES,
    SEMANTIC_INTENT_JSON_ROLE,
    SEMANTIC_INTENT_SCHEMA_VERSION,
)


SYSTEM_PROMPT = """You are a Screph selector semantic-command classifier.

Choose only values from the allowlists in the user prompt. Do not invent enum
values. Do not execute actions. Return one JSON object only. If the phrase is a
description of the selected object, classify the object role/state. If it is an
instruction to switch tools, return a tool-mode request. If the command asks to
make the current or selected element a child of the previous ROI/element, return
action='create_hierarchy_to_previous' and let Screph resolve the previous element
from context.metadata.selector_context. If confidence is low, return
action='no_action' or requires_review=true."""


def get_semantic_selection_system_prompt() -> str:
    return SYSTEM_PROMPT


def build_semantic_selection_user_prompt(
    *,
    text: str,
    normalized_text: str,
    context: Mapping[str, Any],
    deterministic_candidates: Iterable[Mapping[str, Any]] = (),
    mode_catalog: Iterable[Mapping[str, Any]] = (),
) -> str:
    context_payload = dict(context or {})
    candidate_payload = [
        dict(item) for item in deterministic_candidates if isinstance(item, Mapping)
    ]
    payload = {
        "json_role": SEMANTIC_INTENT_JSON_ROLE,
        "schema_version": SEMANTIC_INTENT_SCHEMA_VERSION,
        "source_text": str(text or ""),
        "normalized_text": str(normalized_text or ""),
        "context": context_payload,
        "decision_context": _decision_context_summary(
            context_payload,
            candidate_payload,
        ),
        "deterministic_candidates": candidate_payload,
        "allowlists": {
            "actions": list(ALLOWED_ACTIONS),
            "target_kinds": list(ALLOWED_TARGET_KINDS),
            "element_states": list(ALLOWED_ELEMENT_STATES),
            "feature_kinds": list(ALLOWED_FEATURE_KINDS),
            "edge_types": list(ALLOWED_EDGE_TYPES),
            "tool_purposes": list(ALLOWED_TOOL_PURPOSES),
            "tool_shapes": list(ALLOWED_TOOL_SHAPES),
            "mode_catalog": [
                dict(item) for item in mode_catalog if isinstance(item, Mapping)
            ],
        },
        "instruction": (
            "Return JSON with json_role, schema_version, decision, diagnostics. "
            "Use only allowlisted values. Prefer no_action when unsure."
        ),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def build_semantic_selection_visual_context_user_prompt(
    *,
    visual_ref: str,
    summary: Mapping[str, Any],
    normalized_text: str,
    context: Mapping[str, Any],
    deterministic_candidates: Iterable[Mapping[str, Any]] = (),
    mode_catalog: Iterable[Mapping[str, Any]] = (),
) -> str:
    context_payload = dict(context or {})
    candidate_payload = [
        dict(item) for item in deterministic_candidates if isinstance(item, Mapping)
    ]
    payload = {
        "json_role": SEMANTIC_INTENT_JSON_ROLE,
        "schema_version": SEMANTIC_INTENT_SCHEMA_VERSION,
        "input_kind": "visual_context_ref",
        "visual_context_ref": str(visual_ref or ""),
        "visual_summary": dict(summary or {}),
        "normalized_text": str(normalized_text or ""),
        "context": context_payload,
        "decision_context": _decision_context_summary(
            context_payload,
            candidate_payload,
        ),
        "deterministic_candidates": candidate_payload,
        "allowlists": {
            "actions": list(ALLOWED_ACTIONS),
            "target_kinds": list(ALLOWED_TARGET_KINDS),
            "element_states": list(ALLOWED_ELEMENT_STATES),
            "feature_kinds": list(ALLOWED_FEATURE_KINDS),
            "edge_types": list(ALLOWED_EDGE_TYPES),
            "tool_purposes": list(ALLOWED_TOOL_PURPOSES),
            "tool_shapes": list(ALLOWED_TOOL_SHAPES),
            "mode_catalog": [
                dict(item) for item in mode_catalog if isinstance(item, Mapping)
            ],
        },
        "instruction": (
            "Use the visual context reference and summary only. Do not assume raw "
            "pixels were attached. Return JSON with json_role, schema_version, "
            "decision, diagnostics. Use only allowlisted values. Prefer no_action "
            "when the reference/summary is insufficient."
        ),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def _decision_context_summary(
    context: Mapping[str, Any],
    deterministic_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    metadata = context.get("metadata") if isinstance(context, Mapping) else {}
    selector_context = (
        metadata.get("selector_context") if isinstance(metadata, Mapping) else {}
    )
    visual_context = (
        metadata.get("selection_vision_context")
        if isinstance(metadata, Mapping)
        else {}
    )
    if not isinstance(selector_context, Mapping):
        selector_context = {}
    if not isinstance(visual_context, Mapping):
        visual_context = {}
    elements = _mapping_list(selector_context.get("elements"))
    features = _mapping_list(selector_context.get("features"))
    edges = _mapping_list(selector_context.get("edges"))
    current_element_id = str(selector_context.get("current_element_id") or "")
    previous_element_id = str(selector_context.get("previous_element_id") or "")
    recent_ids = [
        str(item or "")
        for item in list(selector_context.get("recent_element_ids") or [])
        if str(item or "")
    ]
    if not recent_ids:
        recent_ids = [str(item.get("id") or "") for item in elements if item.get("id")]
    recent_set = set(recent_ids)
    relevant_edge_ids = {current_element_id, previous_element_id}
    return {
        "target": {
            "kind": str(context.get("target_kind") or ""),
            "id": str(context.get("target_id") or ""),
        },
        "current_subject": {
            "kind": str(context.get("selection_subject_kind") or ""),
            "id": str(context.get("selection_subject_id") or ""),
        },
        "current_mode": str(context.get("current_mode") or ""),
        "current_element": _first_by_id(elements, current_element_id),
        "previous_element": _first_by_id(elements, previous_element_id),
        "recent_elements": [
            item for item in elements if str(item.get("id") or "") in recent_set
        ],
        "related_features": [
            item for item in features if str(item.get("owner_element_id") or "") in recent_set
        ],
        "related_edges": [
            item
            for item in edges
            if (
                _endpoint_id(item.get("source")) in relevant_edge_ids
                or _endpoint_id(item.get("target")) in relevant_edge_ids
            )
        ],
        "context_scope": dict(selector_context.get("context_scope") or {})
        if isinstance(selector_context.get("context_scope"), Mapping)
        else {},
        "visual_context": _visual_context_summary(visual_context),
        "rule_candidates": [
            _candidate_summary(item) for item in deterministic_candidates[:5]
        ],
    }


def _mapping_list(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _first_by_id(items: list[dict[str, Any]], item_id: str) -> dict[str, Any]:
    target = str(item_id or "")
    for item in items:
        if str(item.get("id") or "") == target:
            return dict(item)
    return {}


def _candidate_summary(candidate: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "action": str(candidate.get("action") or ""),
        "target_kind": str(candidate.get("target_kind") or ""),
        "target_state": str(candidate.get("target_state") or ""),
        "feature_kind": str(candidate.get("feature_kind") or ""),
        "edge_type": str(candidate.get("edge_type") or ""),
        "tool_purpose": str(candidate.get("tool_purpose") or ""),
        "tool_shape": str(candidate.get("tool_shape") or ""),
        "confidence": candidate.get("confidence", 0.0),
        "rule_id": str(candidate.get("rule_id") or ""),
    }


def _visual_context_summary(value: Mapping[str, Any]) -> dict[str, Any]:
    summary = value.get("visual_summary")
    summary_payload = dict(summary) if isinstance(summary, Mapping) else {}
    result = {
        "visual_context_ref": str(value.get("visual_context_ref") or ""),
        "source_image_id": str(value.get("source_image_id") or ""),
        "artifact_ref": str(value.get("artifact_ref") or ""),
        "selection_snapshot_id": str(value.get("selection_snapshot_id") or ""),
        "diagnostics": [
            dict(item)
            for item in list(value.get("diagnostics") or [])
            if isinstance(item, Mapping)
        ],
    }
    compact_summary: dict[str, Any] = {}
    for key in (
        "text",
        "description",
        "visual_context_source",
        "selector_context_source",
        "target",
        "current_element_id",
        "previous_element_id",
        "recent_element_ids",
        "detected_labels",
        "context_scope",
    ):
        if key in summary_payload:
            compact_summary[key] = summary_payload[key]
    bbox_descriptions = summary_payload.get("bbox_descriptions")
    if isinstance(bbox_descriptions, (list, tuple)):
        compact_summary["bbox_descriptions"] = [
            dict(item) for item in bbox_descriptions[:10] if isinstance(item, Mapping)
        ]
    elements = summary_payload.get("elements")
    if isinstance(elements, (list, tuple)):
        compact_summary["elements"] = [
            _visual_item_summary(item) for item in elements[:8] if isinstance(item, Mapping)
        ]
    features = summary_payload.get("features")
    if isinstance(features, (list, tuple)):
        compact_summary["features"] = [
            _visual_item_summary(item) for item in features[:8] if isinstance(item, Mapping)
        ]
    edges = summary_payload.get("edges")
    if isinstance(edges, (list, tuple)):
        compact_summary["edges"] = [
            _visual_item_summary(item) for item in edges[:8] if isinstance(item, Mapping)
        ]
    result["visual_summary"] = compact_summary
    return result


def _visual_item_summary(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: item[key]
        for key in (
            "id",
            "name",
            "element_type",
            "kind",
            "edge_type",
            "owner_element_id",
            "source",
            "target",
            "bbox",
            "description_human",
            "description",
        )
        if key in item
    }


def _endpoint_id(value: object) -> str:
    endpoint = value if isinstance(value, Mapping) else {}
    return str(endpoint.get("id") or "")
