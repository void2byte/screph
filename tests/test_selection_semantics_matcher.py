import json
from pathlib import Path

import pytest

from selection_semantics.intents import SemanticAction
from selection_semantics.matcher import match_text
from selection_semantics.rules import (
    default_rule_catalog,
    load_rule_catalog_file,
    load_rule_catalog,
    rules_from_catalog,
    semantic_rule_from_mapping,
)


def test_matcher_classifies_selected_element_as_selection_area():
    result = match_text(
        "Это область выделения элементов",
        {"target_kind": "element", "target_id": "12"},
    )

    assert result.best_intent is not None
    assert result.best_intent.action == SemanticAction.SET_ELEMENT_TYPE.value
    assert result.best_intent.target_kind == "element"
    assert result.best_intent.target_id == "12"
    assert result.best_intent.target_state == "selection_area"
    assert result.best_intent.confidence >= 0.72


def test_matcher_classifies_container_as_container_not_selection_area():
    result = match_text("Это контейнер", {"target_kind": "element", "target_id": "12"})

    assert result.best_intent is not None
    assert result.best_intent.rule_id == "element.container"
    assert result.best_intent.target_state == "container"


def test_matcher_distinguishes_command_like_selection_area_phrase():
    result = match_text("Создай область выделения")

    assert result.best_intent is not None
    assert result.best_intent.action == SemanticAction.REQUEST_TOOL_MODE.value
    assert result.best_intent.tool_purpose == "selection_area"
    assert result.best_intent.tool_shape == "rect"


def test_matcher_routes_selection_area_around_subjects_to_action():
    result = match_text(
        "Создай область вокруг выбранных элементов",
        {"selection_subject_kind": "element", "selection_subject_id": "12"},
    )

    assert result.best_intent is not None
    assert (
        result.best_intent.action
        == SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS.value
    )
    assert result.best_intent.tool_purpose == "selection_area"


def test_matcher_routes_relation_tool_phrases_to_hierarchy_mode():
    phrases = [
        "Создай связь между элементами",
        "Инструмент связи",
        "Режим иерархии",
        "Connect elements",
        "Relationship tool",
        "Hierarchy mode",
    ]

    for phrase in phrases:
        result = match_text(phrase)

        assert result.best_intent is not None, phrase
        assert result.best_intent.action == SemanticAction.REQUEST_TOOL_MODE.value, phrase
        assert result.best_intent.target_kind == "canvas", phrase
        assert result.best_intent.tool_purpose == "element_relation", phrase


def test_matcher_routes_edge_state_rule_to_edge_type():
    result = match_text("Это поток", {"target_kind": "edge", "target_id": "edge_1"})

    assert result.best_intent is not None
    assert result.best_intent.action == SemanticAction.SET_EDGE_TYPE.value
    assert result.best_intent.edge_type == "flow"
    assert result.best_intent.target_id == "edge_1"


def test_matcher_routes_current_element_child_of_previous_command():
    result = match_text(
        "Сделай текущий выбранный элемент дочерним предыдущему",
        {
            "selection_subject_kind": "element",
            "selection_subject_id": "2",
            "metadata": {
                "selector_context": {
                    "element_order": ["1", "2"],
                    "previous_element_id": "1",
                }
            },
        },
    )

    assert result.best_intent is not None
    assert (
        result.best_intent.action
        == SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value
    )
    assert result.best_intent.target_id == "2"
    assert result.best_intent.edge_type == "hierarchy"


def test_matcher_routes_relation_aliases_to_previous_hierarchy_command():
    context = {
        "selection_subject_kind": "element",
        "selection_subject_id": "2",
        "metadata": {
            "selector_context": {
                "element_order": ["1", "2"],
                "previous_element_id": "1",
            }
        },
    }
    phrases = [
        "Свяжи с предыдущим",
        "Это часть предыдущего",
        "Предыдущий родитель",
        "Привяжи к последнему",
        "Connect to previous",
        "This is part of previous",
        "Set previous as parent",
    ]

    for phrase in phrases:
        result = match_text(phrase, context)

        assert result.best_intent is not None, phrase
        assert (
            result.best_intent.action
            == SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value
        ), phrase
        assert result.best_intent.target_id == "2", phrase
        assert result.best_intent.edge_type == "hierarchy", phrase


def test_matcher_supports_first_class_english_builtin_phrases():
    cases = [
        (
            "This is an image",
            {"target_kind": "element", "target_id": "12"},
            SemanticAction.SET_ELEMENT_TYPE.value,
            "target_state",
            "image",
        ),
        (
            "This is a region feature",
            {"target_kind": "feature", "target_id": "f1"},
            SemanticAction.SET_FEATURE_KIND.value,
            "feature_kind",
            "region",
        ),
        (
            "Draw selection area",
            {},
            SemanticAction.REQUEST_TOOL_MODE.value,
            "tool_purpose",
            "selection_area",
        ),
        (
            "Create selection area from selected elements",
            {"selection_subject_kind": "element", "selection_subject_id": "12"},
            SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS.value,
            "tool_purpose",
            "selection_area",
        ),
        (
            "Make current element child of previous",
            {
                "selection_subject_kind": "element",
                "selection_subject_id": "2",
                "metadata": {
                    "selector_context": {
                        "element_order": ["1", "2"],
                        "previous_element_id": "1",
                    }
                },
            },
            SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value,
            "edge_type",
            "hierarchy",
        ),
        (
            "Confirm command",
            {},
            SemanticAction.CONFIRM_PENDING_REVIEW.value,
            "target_kind",
            "canvas",
        ),
        (
            "Reject command",
            {},
            SemanticAction.REJECT_PENDING_REVIEW.value,
            "target_kind",
            "canvas",
        ),
    ]

    for text, context, expected_action, slot_name, expected_value in cases:
        result = match_text(text, context)

        assert result.best_intent is not None, text
        assert result.best_intent.action == expected_action, text
        assert getattr(result.best_intent, slot_name) == expected_value, text


def test_matcher_routes_review_meta_commands():
    confirm = match_text("Подтверди команду")
    reject = match_text("Отмени команду")

    assert confirm.best_intent is not None
    assert confirm.best_intent.action == SemanticAction.CONFIRM_PENDING_REVIEW.value
    assert confirm.best_intent.target_kind == "canvas"
    assert reject.best_intent is not None
    assert reject.best_intent.action == SemanticAction.REJECT_PENDING_REVIEW.value
    assert reject.best_intent.target_kind == "canvas"


def test_declarative_rule_catalog_roundtrips_builtin_rules():
    catalog = default_rule_catalog()
    rules = rules_from_catalog(catalog)

    assert catalog
    assert len(rules) == len(catalog)
    assert rules[0].to_mapping()["rule_id"] == catalog[0]["rule_id"]


def test_builtin_rule_catalog_loads_from_package_json():
    catalog = load_rule_catalog()

    assert catalog
    assert any(item["rule_id"] == "element.selection_area" for item in catalog)


def test_rule_catalog_loads_from_explicit_json_file(tmp_path):
    catalog_path = tmp_path / "semantic_rules.json"
    catalog_path.write_text(
        json.dumps(
            [
                {
                    "rule_id": "element.badge_from_file",
                    "phrases": ["это бейдж"],
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_state": "icon",
                    "confidence": 0.91,
                    "priority": 200,
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    rules = rules_from_catalog(load_rule_catalog_file(catalog_path))
    result = match_text(
        "Это бейдж",
        {"target_kind": "element", "target_id": "42"},
        rules=rules,
    )

    assert result.best_intent is not None
    assert result.best_intent.rule_id == "element.badge_from_file"
    assert result.best_intent.target_state == "icon"


def test_matcher_accepts_declarative_rule_mapping():
    rule = semantic_rule_from_mapping(
        {
            "rule_id": "element.custom_badge",
            "phrases": ["это бейдж"],
            "action": "set_element_type",
            "target_kind": "element",
            "target_state": "icon",
            "confidence": 0.9,
            "priority": 200,
        }
    )

    result = match_text(
        "Это бейдж",
        {"target_kind": "element", "target_id": "42"},
        rules=(rule,),
    )

    assert result.best_intent is not None
    assert result.best_intent.rule_id == "element.custom_badge"
    assert result.best_intent.target_id == "42"
    assert result.best_intent.target_state == "icon"


def test_declarative_rule_mapping_requires_id_and_phrases():
    for payload in ({"phrases": ["x"]}, {"rule_id": "missing.phrases"}):
        try:
            semantic_rule_from_mapping(payload)
        except ValueError as exc:
            assert "requires" in str(exc)
        else:
            raise AssertionError("invalid semantic rule mapping was accepted")


def test_rules_only_regression_corpus():
    from scripts.dev.evaluate_selection_semantics import evaluate_cases

    corpus = json.loads(
        (Path(__file__).parent / "selection_semantics_rule_cases.json").read_text(
            encoding="utf-8"
        )
    )
    result = evaluate_cases(corpus["cases"])
    assert not result["failures"], result["failures"]


def test_explicit_empty_catalog_and_phrase_exclusions_do_not_use_defaults():
    assert match_text("Это кнопка", {"target_kind": "element", "target_id": "1"}, rules=()).best_intent is None
    rule = semantic_rule_from_mapping({
        "rule_id": "command", "phrases": ["это кнопка"],
        "required_terms": ["это кнопка"], "excluded_terms": ["чужое окно"],
        "action": "set_element_type", "target_kind": "element", "target_state": "button", "confidence": .9,
    })
    context = {"target_kind": "element", "target_id": "1"}
    assert match_text("Это кнопка", context, rules=(rule,)).best_intent is not None
    assert match_text("Это кнопка, чужое окно", context, rules=(rule,)).best_intent is None


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -1, 1.5, True, None])
def test_rule_catalog_rejects_invalid_score_instead_of_clamping_to_confident(score):
    with pytest.raises(ValueError, match="finite number"):
        semantic_rule_from_mapping({"rule_id": "invalid", "phrases": ["button"], "confidence": score})
