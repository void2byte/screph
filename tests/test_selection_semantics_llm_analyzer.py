import json

from llm.core.contracts import LLMInvokeResponse, LLMRoleSelection
from selection_semantics.llm_analyzer import SemanticLlmAnalyzer


class _FakeProfileService:
    def get_role_selection(self, role):
        assert role == "semantic_selection"
        return LLMRoleSelection(
            role="semantic_selection",
            profile_id="semantic-profile",
            model_id="openai/gpt-5-mini",
        )


class _MissingProfileService:
    def get_role_selection(self, role):
        return LLMRoleSelection(role=role, profile_id="", model_id="")


class _FakeRuntime:
    def __init__(self, text):
        self.text = text
        self.requests = []

    def invoke(self, request):
        self.requests.append(request)
        return LLMInvokeResponse(
            text=self.text,
            profile_id=request.profile_id,
            model=request.model_id,
            request_id="req_1",
        )


def _response(**decision_overrides):
    decision = {
        "action": "set_element_type",
        "target_kind": "element",
        "target_state": "selection_area",
        "tool_purpose": "",
        "tool_shape": "",
        "feature_kind": "",
        "edge_type": "",
        "confidence": 0.91,
        "rationale": "The phrase states the object role.",
        "matched_phrases": ["область выделения"],
        "requires_review": False,
    }
    decision.update(decision_overrides)
    return json.dumps(
        {
            "json_role": "selection_semantics.intent_decision",
            "schema_version": 1,
            "decision": decision,
            "diagnostics": [],
        },
        ensure_ascii=False,
    )


def test_llm_analyzer_builds_structured_semantic_selection_request():
    runtime = _FakeRuntime(_response())
    analyzer = SemanticLlmAnalyzer(
        runtime=runtime,
        profile_service=_FakeProfileService(),
    )

    result = analyzer.analyze_text(
        "Это область выделения элементов",
        {"target_kind": "element", "target_id": "12"},
        [],
    )

    assert result.intent is not None
    assert result.intent.target_state == "selection_area"
    assert result.intent.llm_request_id == "req_1"
    assert runtime.requests[0].feature == "semantic_selection"
    assert runtime.requests[0].temperature is None
    assert runtime.requests[0].max_tokens is None
    assert runtime.requests[0].retry_count is None
    assert runtime.requests[0].timeout_seconds is None
    assert runtime.requests[0].response_format["type"] == "json_schema"


def test_llm_analyzer_prompt_includes_selector_context_for_command_decisions():
    runtime = _FakeRuntime(
        _response(
            action="create_hierarchy_to_previous",
            target_state="",
            edge_type="hierarchy",
        )
    )
    analyzer = SemanticLlmAnalyzer(
        runtime=runtime,
        profile_service=_FakeProfileService(),
    )

    result = analyzer.analyze_text(
        "Сделай текущий выбранный элемент дочерним предыдущему",
        {
            "target_kind": "element",
            "target_id": "2",
            "metadata": {
                "selector_context": {
                    "element_order": ["1", "2"],
                    "previous_element_id": "1",
                    "current_element_id": "2",
                    "recent_element_ids": ["1", "2"],
                    "elements": [
                        {"id": "1", "element_type": "container"},
                        {"id": "2", "element_type": "button"},
                    ],
                },
                "selection_vision_context": {
                    "visual_context_ref": "selector-context://element/2",
                    "visual_summary": {
                        "target": {"kind": "element", "id": "2"},
                        "text": "кнопка сохранить",
                        "detected_labels": ["container", "button"],
                        "bbox_descriptions": [
                            {
                                "kind": "element",
                                "id": "2",
                                "label": "button",
                                "bbox": {"x": 10, "y": 20, "w": 40, "h": 12},
                            }
                        ],
                    },
                },
            },
        },
        [],
    )

    assert result.intent is not None
    assert result.intent.action == "create_hierarchy_to_previous"
    prompt_payload = json.loads(runtime.requests[0].user_prompt)
    assert prompt_payload["context"]["metadata"]["selector_context"][
        "previous_element_id"
    ] == "1"
    assert prompt_payload["decision_context"]["previous_element"]["id"] == "1"
    assert prompt_payload["decision_context"]["current_element"]["id"] == "2"
    assert prompt_payload["decision_context"]["recent_elements"][-1]["id"] == "2"
    assert prompt_payload["decision_context"]["visual_context"]["visual_context_ref"] == (
        "selector-context://element/2"
    )
    assert prompt_payload["decision_context"]["visual_context"]["visual_summary"][
        "text"
    ] == "кнопка сохранить"
    assert prompt_payload["decision_context"]["visual_context"]["visual_summary"][
        "detected_labels"
    ] == ["container", "button"]
    assert prompt_payload["decision_context"]["visual_context"]["visual_summary"][
        "bbox_descriptions"
    ][0]["label"] == "button"


def test_llm_analyzer_builds_visual_context_request_without_image_transfer():
    runtime = _FakeRuntime(_response(target_state="image"))
    analyzer = SemanticLlmAnalyzer(
        runtime=runtime,
        profile_service=_FakeProfileService(),
    )

    result = analyzer.analyze_visual_context(
        "artifact://source/primary",
        {"text": "видна кнопка"},
        {"target_kind": "element", "target_id": "12"},
    )

    assert result.intent is not None
    assert result.intent.target_state == "image"
    assert runtime.requests[0].feature == "semantic_selection"
    assert runtime.requests[0].temperature is None
    assert runtime.requests[0].image_path in ("", None)
    assert '"input_kind": "visual_context_ref"' in runtime.requests[0].user_prompt
    assert '"visual_context_ref": "artifact://source/primary"' in runtime.requests[0].user_prompt


def test_llm_analyzer_rejects_unknown_enum_value():
    runtime = _FakeRuntime(_response(target_state="made_up_state"))
    analyzer = SemanticLlmAnalyzer(
        runtime=runtime,
        profile_service=_FakeProfileService(),
    )

    result = analyzer.analyze_text(
        "Это странная область",
        {"target_kind": "element", "target_id": "12"},
        [],
    )

    assert result.intent is None
    assert result.diagnostics[0]["code"] == (
        "selection_semantics.llm_value_not_allowed"
    )
    assert result.diagnostics[0]["llm_request_id"] == "req_1"
    assert "made_up_state" in result.diagnostics[0]["response_preview"]


def test_llm_analyzer_reports_missing_semantic_selection_role():
    analyzer = SemanticLlmAnalyzer(
        runtime=_FakeRuntime(_response()),
        profile_service=_MissingProfileService(),
    )

    result = analyzer.analyze_text("hello", {}, [])

    assert result.intent is None
    assert result.diagnostics[0]["code"] == "selection_semantics.llm_not_configured"
