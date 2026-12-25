import json

import pytest

from selection_semantics.intents import SemanticContext
from selection_semantics.llm_schema import (
    SemanticLlmParseError,
    parse_semantic_intent_response,
    semantic_intent_response_format,
)


def test_semantic_schema_satisfies_strict_provider_object_contract():
    import jsonschema
    response_format = semantic_intent_response_format([{"mode": "select"}])
    schema = response_format["json_schema"]["schema"]
    jsonschema.Draft202012Validator.check_schema(schema)
    assert response_format["json_schema"]["strict"]

    def visit(node):
        if not isinstance(node, dict):
            return
        if node.get("type") == "object":
            assert node.get("additionalProperties") is False
            assert set(node["properties"]) == set(node["required"])
        for value in node.values():
            if isinstance(value, dict):
                visit(value)
            elif isinstance(value, list):
                for item in value:
                    visit(item)
    visit(schema)
    jsonschema.validate(_payload(tool_mode=""), schema)


def _payload(**decision_overrides):
    decision = {
        "action": "set_element_type",
        "target_kind": "element",
        "target_state": "selection_area",
        "tool_purpose": "",
        "tool_shape": "",
        "feature_kind": "",
        "edge_type": "",
        "confidence": 0.9,
        "rationale": "The description names a selection area.",
        "matched_phrases": ["область выделения"],
        "requires_review": False,
    }
    decision.update(decision_overrides)
    return {
        "json_role": "selection_semantics.intent_decision",
        "schema_version": 1,
        "decision": decision,
        "diagnostics": [],
    }


def test_parse_semantic_intent_response_accepts_markdown_json():
    response = "```json\n" + json.dumps(_payload(), ensure_ascii=False) + "\n```"

    intent = parse_semantic_intent_response(
        response,
        context=SemanticContext(target_kind="element", target_id="12"),
        source_text="Это область выделения элементов",
    )

    assert intent is not None
    assert intent.target_id == "12"
    assert intent.target_state == "selection_area"
    assert intent.matched_phrase == "область выделения"


def test_parse_semantic_intent_response_returns_none_for_no_action():
    payload = _payload(
        action="no_action",
        target_kind="unknown",
        target_state="",
        confidence=0.2,
    )

    intent = parse_semantic_intent_response(
        json.dumps(payload, ensure_ascii=False),
        context=SemanticContext(),
        source_text="просто заметка",
    )

    assert intent is None


def test_parse_semantic_intent_response_accepts_response_format_name_alias():
    payload = _payload()
    payload["json_role"] = "selection_semantics_intent_decision"

    intent = parse_semantic_intent_response(
        json.dumps(payload, ensure_ascii=False),
        context=SemanticContext(target_kind="element", target_id="12"),
        source_text="Это область выделения элементов",
    )

    assert intent is not None
    assert intent.target_id == "12"
    assert intent.diagnostics[0]["code"] == (
        "selection_semantics.llm_json_role_alias"
    )
    assert intent.diagnostics[0]["returned_json_role"] == (
        "selection_semantics_intent_decision"
    )


def test_parse_semantic_intent_response_reports_actual_invalid_json_role():
    payload = _payload()
    payload["json_role"] = "wrong_role"

    with pytest.raises(SemanticLlmParseError) as exc_info:
        parse_semantic_intent_response(
            json.dumps(payload, ensure_ascii=False),
            context=SemanticContext(),
            source_text="это кнопка",
        )

    message = str(exc_info.value)
    assert "wrong_role" in message
    assert "selection_semantics.intent_decision" in message


def test_parse_semantic_intent_response_rejects_unknown_action():
    payload = _payload(action="delete_everything")

    with pytest.raises(SemanticLlmParseError) as exc_info:
        parse_semantic_intent_response(
            json.dumps(payload, ensure_ascii=False),
            context=SemanticContext(),
            source_text="удали все",
        )

    assert "selection_semantics.llm_value_not_allowed" in str(exc_info.value)


def test_parse_semantic_intent_response_accepts_hierarchy_to_previous_action():
    payload = _payload(
        action="create_hierarchy_to_previous",
        target_state="",
        edge_type="hierarchy",
        matched_phrases=["дочерним предыдущему"],
    )

    intent = parse_semantic_intent_response(
        json.dumps(payload, ensure_ascii=False),
        context=SemanticContext(target_kind="element", target_id="2"),
        source_text="Сделай текущий элемент дочерним предыдущему",
    )

    assert intent is not None
    assert intent.action == "create_hierarchy_to_previous"
    assert intent.target_id == "2"
    assert intent.edge_type == "hierarchy"


def test_parse_semantic_intent_response_accepts_review_meta_action():
    payload = _payload(
        action="confirm_pending_review",
        target_kind="canvas",
        target_state="",
        confidence=0.93,
        rationale="The user approved the pending command.",
        matched_phrases=["подтверди"],
    )

    intent = parse_semantic_intent_response(
        json.dumps(payload, ensure_ascii=False),
        context=SemanticContext(target_kind="canvas"),
        source_text="Подтверди",
    )

    assert intent is not None
    assert intent.action == "confirm_pending_review"
    assert intent.target_kind == "canvas"
