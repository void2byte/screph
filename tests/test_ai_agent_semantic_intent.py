from __future__ import annotations

import json
from types import SimpleNamespace

from ai_agent.action_registry import AgentActionRegistry, build_default_action_registry
from ai_agent.chat.llm_bridge import _normalize_response_payload
from ai_agent.contracts import ActionSpec

from ai_agent.semantic_intent import (
    SemanticIntent,
    build_semantic_intent,
    semantic_intent_from_action,
    semantic_intent_from_payload,
    llm_intent_allows_actions,
)


def _registry_without_schemas(*kinds):
    registry = AgentActionRegistry()
    for kind in kinds:
        registry.register(ActionSpec(kind=kind, competence="cv", adapter_key="cv", title=kind))
    return registry


def test_build_semantic_intent_normalizes_and_clamps_confidence():
    intent = build_semantic_intent(
        raw_text="  Подбери параметры CV  ",
        confidence=1.7,
        target_feature="cv",
        candidate_action_kind="cv.preview_auto_tune",
        extracted_slots={"mode": "Edges"},
        requires_confirmation=False,
        source="voice",
    )

    assert isinstance(intent, SemanticIntent)
    assert intent.normalized_text == "подбери параметры cv"
    assert intent.confidence == 1.0
    assert intent.to_payload()["extracted_slots"] == {"mode": "Edges"}


def test_semantic_intent_from_action_builds_action_payload():
    intent = semantic_intent_from_action(
        raw_text="split 2x2",
        source="voice",
        target_feature="cv",
        action_kind="cv.create_graph_draft",
        slots={"rows": 2, "columns": 2},
        confidence=0.92,
        requires_confirmation=True,
    )

    payload = intent.to_payload()
    assert payload["candidate_action_kind"] == "cv.create_graph_draft"
    assert payload["target_feature"] == "cv"
    assert payload["requires_confirmation"] is True
    assert payload["confidence"] == 0.92


def test_low_confidence_llm_intent_requires_followup():
    intent = semantic_intent_from_payload(
        {
            "raw_text": "сделай это",
            "confidence": 0.42,
            "target_feature": "cv",
            "candidate_action_kind": "cv.create_pipeline_draft",
        }
    )
    assert llm_intent_allows_actions(intent) is False


def test_high_confidence_llm_intent_allows_proposal():
    intent = semantic_intent_from_payload(
        {
            "raw_text": "создай CV pipeline",
            "confidence": 0.91,
            "target_feature": "cv",
            "candidate_action_kind": "cv.create_pipeline_draft",
        }
    )
    assert llm_intent_allows_actions(intent) is True


def test_llm_bridge_drops_action_without_semantic_intent():
    result = _normalize_response_payload(
        {
            "answer": "Предлагаю создать CV pipeline.",
            "warnings": [],
            "proposed_actions": [
                {
                    "kind": "cv.create_pipeline_draft",
                    "human_title": "CV pipeline",
                    "human_summary": "Create CV pipeline",
                    "input_payload": {"steps": ["edges"]},
                }
            ],
            "semantic_intent": None,
        },
        request=SimpleNamespace(
            request_id="request-1",
            invocation_context={},
        ),
        action_registry=build_default_action_registry(),
    )

    assert result["proposed_actions"] == ()
    assert "agent.semantic_intent_followup_required" in result["warnings"]
    assert "Уточните запрос перед выполнением действия" in result["answer"]


def test_llm_bridge_decodes_strict_schema_json_string_payloads():
    result = _normalize_response_payload(
        {
            "answer": "Готово.",
            "warnings": [],
            "proposed_actions": [
                {
                    "kind": "cv.explain_node_payload",
                    "human_title": "CV node",
                    "human_summary": "Explain CV node",
                    "input_payload": json.dumps({"node_id": "node:edges"}),
                }
            ],
            "semantic_intent": {
                "raw_text": "объясни CV node",
                "normalized_text": "объясни CV node",
                "confidence": 0.95,
                "target_feature": "cv",
                "candidate_action_kind": "cv.explain_node_payload",
                "extracted_slots": json.dumps({"node_id": "node:edges"}),
                "requires_confirmation": True,
            },
        },
        request=SimpleNamespace(
            request_id="request-json-string",
            invocation_context={},
        ),
        action_registry=_registry_without_schemas("cv.explain_node_payload"),
    )

    assert result["semantic_intent"]["extracted_slots"] == {"node_id": "node:edges"}
    assert result["proposed_actions"][0]["input_payload"] == {"node_id": "node:edges"}


def test_llm_bridge_leaves_actions_with_a_schema_to_the_tool_loop():
    kind = "cv.explain_node_payload"
    registry = build_default_action_registry()
    assert registry.get(kind).input_schema

    result = _normalize_response_payload(
        {
            "answer": "Готово.",
            "warnings": [],
            "proposed_actions": [
                {
                    "kind": kind,
                    "human_title": "CV node",
                    "human_summary": "Explain CV node",
                    "input_payload": {"node_id": "node:edges"},
                }
            ],
            "semantic_intent": {
                "raw_text": "объясни CV node",
                "confidence": 0.95,
                "target_feature": "cv",
                "candidate_action_kind": kind,
            },
        },
        request=SimpleNamespace(
            request_id="request-schema",
            invocation_context={},
        ),
        action_registry=registry,
    )

    assert result["proposed_actions"] == ()
    assert result["invalid_proposed_action_count"] == 1


def test_llm_bridge_rejects_action_kind_mismatch():
    result = _normalize_response_payload(
        {
            "answer": "Готово.",
            "warnings": [],
            "proposed_actions": [
                {
                    "kind": "cv.create_pipeline_draft",
                    "human_title": "CV pipeline",
                    "human_summary": "Create CV pipeline",
                    "input_payload": {"steps": ["edges"]},
                }
            ],
            "semantic_intent": {
                "raw_text": "раздели область",
                "confidence": 0.95,
                "target_feature": "cv",
                "candidate_action_kind": "cv.create_graph_draft",
            },
        },
        request=SimpleNamespace(
            request_id="request-2",
            invocation_context={},
        ),
        action_registry=_registry_without_schemas("cv.create_pipeline_draft", "cv.create_graph_draft"),
    )

    assert result["proposed_actions"] == ()
    assert result["invalid_proposed_action_count"] == 1
