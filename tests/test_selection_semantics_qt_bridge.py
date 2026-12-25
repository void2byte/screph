import json

import pytest
from PySide6.QtWidgets import QApplication

from selection_semantics.diagnostics import diagnostic
from selection_semantics.intents import SemanticIntent
from selection_semantics.llm_analyzer import SemanticLlmAnalysisResult
from selection_semantics.qt_bridge import SemanticSelectionCommandBridge


_APP = QApplication.instance() or QApplication([])


class _NoLlmIntentAnalyzer:
    def analyze_text(self, *_args, **_kwargs):
        return SemanticLlmAnalysisResult(
            diagnostics=(
                diagnostic(
                    "selection_semantics.llm_not_configured",
                    "missing test profile",
                    severity="error",
                ),
            )
        )


class _ImageIntentAnalyzer:
    def __init__(self):
        self.calls = []

    def analyze_visual_context(self, visual_ref, summary, context, candidates, **kwargs):
        self.calls.append((visual_ref, summary, context, candidates, kwargs))
        return SemanticLlmAnalysisResult(
            intent=SemanticIntent(
                intent_id="test.image",
                action="set_element_type",
                target_kind="element",
                target_id="12",
                target_state="button",
                confidence=0.9,
                decision_source="llm",
            )
        )


class _ConflictAnalyzer:
    def analyze_text(self, *_args, **_kwargs):
        return SemanticLlmAnalysisResult(
            intent=SemanticIntent(
                intent_id="test.conflict",
                action="set_element_type",
                target_kind="element",
                target_id="12",
                target_state="button",
                confidence=0.95,
                decision_source="llm",
                requires_review=True,
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_rule_conflict",
                        "conflict",
                        severity="warning",
                    ),
                ),
            )
        )


class _CapturingNoIntentAnalyzer:
    def __init__(self):
        self.calls = []

    def analyze_text(self, text, context, candidates, **kwargs):
        self.calls.append(
            {
                "text": text,
                "context": context,
                "candidates": tuple(candidates),
                "kwargs": dict(kwargs),
            }
        )
        return SemanticLlmAnalysisResult()


class _PolicyAnalyzer:
    def __init__(self):
        self.calls = []

    def _answer(self, kind):
        self.calls.append(kind)
        return SemanticLlmAnalysisResult(intent=SemanticIntent(
            action="set_element_type", target_kind="element", target_id="12",
            target_state="button", confidence=.99, decision_source="llm",
            requires_review=False,
        ))

    def analyze_text(self, *args, **kwargs):
        return self._answer("text")

    def analyze_visual_context(self, *args, **kwargs):
        return self._answer("visual")


def test_qt_bridge_emits_intent_for_high_confidence_rule():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    intents = []
    bridge.intent_detected.connect(intents.append)

    bridge.accept_text(
        "Это область выделения элементов",
        {"target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert intents
    assert intents[0]["action"] == "set_element_type"
    assert intents[0]["target_state"] == "selection_area"
    assert intents[0]["target_id"] == "12"
    assert bridge.last_decision["target_state"] == "selection_area"


def test_qt_bridge_separates_command_input_from_decision_context():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    accepted = []
    bridge.text_accepted.connect(accepted.append)

    bridge.accept_text(
        "Это область выделения элементов",
        {
            "source": "voice_command",
            "target_kind": "element",
            "target_id": "12",
            "selection_subject_kind": "element",
            "selection_subject_id": "12",
            "current_mode": "select",
            "metadata": {
                "selector_context": {"current_element_id": "12"},
                "mode_catalog": [
                    {
                        "mode": "create_selection_area",
                        "purpose": "selection_area",
                    }
                ],
                "trace_id": "trace-1",
            },
        },
    )
    _APP.processEvents()

    assert accepted
    command_input = accepted[0]["input"]
    decision_context = accepted[0]["decision_context"]
    assert command_input["input_kind"] == "text"
    assert command_input["text"] == "Это область выделения элементов"
    assert command_input["source"] == "voice_command"
    assert command_input["target_ref"] == "element:12"
    assert command_input["refs"]["selection_subject_id"] == "12"
    assert "selector_context" not in command_input["metadata"]
    assert decision_context["selector_context"]["current_element_id"] == "12"
    assert decision_context["mode_catalog"][0]["mode"] == "create_selection_area"
    assert decision_context["metadata"]["trace_id"] == "trace-1"


def test_qt_bridge_emits_review_meta_intent_for_confirm_phrase():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    intents = []
    bridge.intent_detected.connect(intents.append)

    bridge.accept_text(
        "Подтверди команду",
        {
            "source": "voice_command", "target_kind": "canvas",
            "metadata": {"pending_review_id": "semantic_review_selected_at_input"},
        },
    )
    _APP.processEvents()

    assert intents
    assert intents[0]["action"] == "confirm_pending_review"
    assert intents[0]["target_kind"] == "canvas"
    assert intents[0]["target_id"] == "semantic_review_selected_at_input"
    assert intents[0]["slots"]["review_id"] == "semantic_review_selected_at_input"


def test_qt_bridge_does_not_emit_confirmation_without_review_at_input():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    intents, diagnostics = [], []
    bridge.intent_detected.connect(intents.append)
    bridge.diagnostic.connect(diagnostics.append)

    bridge.accept_text("Подтверди команду", {"target_kind": "canvas"})
    _APP.processEvents()

    assert not intents
    assert diagnostics[-1]["code"] == "selection_semantics.review_target_missing"


def test_qt_bridge_uses_custom_rules_catalog_path(tmp_path):
    catalog_path = tmp_path / "semantic_rules.json"
    catalog_path.write_text(
        json.dumps(
            [
                {
                    "rule_id": "element.badge_custom",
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
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    bridge.apply_settings(
        {
            "decision_mode": "rules_only",
            "rules": {"catalog_path": str(catalog_path)},
        }
    )
    intents = []
    bridge.intent_detected.connect(intents.append)

    bridge.accept_text(
        "Это бейдж",
        {"target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert intents
    assert intents[0]["rule_id"] == "element.badge_custom"
    assert intents[0]["target_state"] == "icon"


def test_qt_bridge_blocks_commands_when_custom_rules_catalog_is_invalid(tmp_path):
    missing_path = tmp_path / "missing_rules.json"
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    bridge.apply_settings(
        {
            "decision_mode": "rules_only",
            "rules": {"catalog_path": str(missing_path)},
        }
    )
    intents = []
    diagnostics = []
    no_intents = []
    bridge.intent_detected.connect(intents.append)
    bridge.diagnostic.connect(diagnostics.append)
    bridge.no_intent_detected.connect(no_intents.append)

    bridge.accept_text(
        "Это область выделения элементов",
        {"target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert intents == []
    assert {item["code"] for item in diagnostics} >= {
        "selection_semantics.rule_catalog_load_failed",
        "selection_semantics.rule_catalog_unavailable",
    }
    assert no_intents[-1]["code"] == "selection_semantics.rule_catalog_unavailable"


def test_qt_bridge_respects_manual_text_disabled():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    bridge.apply_settings({"process_manual_text": False})
    intents = []
    no_intents = []
    bridge.intent_detected.connect(intents.append)
    bridge.no_intent_detected.connect(no_intents.append)

    bridge.accept_text(
        "Это область выделения элементов",
        {"source": "manual_text", "target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert intents == []
    assert no_intents
    assert no_intents[0]["code"] == "selection_semantics.manual_text_disabled"


def test_qt_bridge_fast_skips_plain_voice_annotation_without_llm():
    analyzer = _CapturingNoIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    no_intents = []
    diagnostics = []
    bridge.no_intent_detected.connect(no_intents.append)
    bridge.diagnostic.connect(diagnostics.append)

    bridge.accept_text(
        "Раз, два, три.",
        {"source": "voice_annotation", "target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert analyzer.calls == []
    assert no_intents
    assert no_intents[-1]["diagnostics"][0]["code"] == "selection_semantics.no_rule_match"
    assert any(
        item["code"] == "selection_semantics.voice_annotation_fast_skip"
        for item in diagnostics
    )


def test_qt_bridge_voice_annotation_decision_mode_can_use_llm():
    analyzer = _CapturingNoIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings({"voice_annotation_semantic_policy": "decision_mode"})

    bridge.accept_text(
        "Раз, два, три.",
        {"source": "voice_annotation", "target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert analyzer.calls
    assert analyzer.calls[0]["text"] == "Раз, два, три."


def test_qt_bridge_voice_annotation_rules_only_skips_llm():
    analyzer = _CapturingNoIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings({"voice_annotation_semantic_policy": "rules_only"})
    no_intents = []
    bridge.no_intent_detected.connect(no_intents.append)

    bridge.accept_text(
        "создай неизвестную штуку",
        {"source": "voice_annotation", "target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert analyzer.calls == []
    assert no_intents


def test_qt_bridge_llm_required_does_not_fallback_to_rules_when_llm_missing():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    bridge.apply_settings({"decision_mode": "llm_required"})
    intents = []
    diagnostics = []
    bridge.intent_detected.connect(intents.append)
    bridge.diagnostic.connect(diagnostics.append)

    bridge.accept_text(
        "Это область выделения элементов",
        {"target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert intents == []
    assert diagnostics
    assert diagnostics[0]["code"] == "selection_semantics.llm_not_configured"


def test_qt_bridge_blocks_llm_rule_conflict_when_conflict_confirmation_is_required():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_ConflictAnalyzer())
    bridge.apply_settings(
        {
            "decision_mode": "llm_required",
            "require_confirmation_for_llm": False,
            "require_confirmation_on_conflict": True,
        }
    )
    intents = []
    no_intents = []
    reviews = []
    bridge.intent_detected.connect(intents.append)
    bridge.no_intent_detected.connect(no_intents.append)
    bridge.intent_review_requested.connect(reviews.append)

    bridge.accept_text(
        "Это область выделения элементов",
        {"target_kind": "element", "target_id": "12"},
    )
    _APP.processEvents()

    assert intents == []
    assert no_intents
    assert reviews
    assert reviews[0]["intent"]["intent_id"] == "test.conflict"
    assert reviews[0]["diagnostic"]["code"] == "selection_semantics.review_required"
    assert bridge.last_decision is None


def test_qt_bridge_omits_mode_catalog_for_non_tool_llm_confirmation():
    analyzer = _CapturingNoIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings({"decision_mode": "llm_required"})

    bridge.accept_text(
        "Это область выделения элементов",
        {
            "target_kind": "element",
            "target_id": "12",
            "metadata": {
                "mode_catalog": [
                    {
                        "mode": "draw_element_rect",
                        "purpose": "element",
                        "shape": "rect",
                    }
                ]
            },
        },
    )
    _APP.processEvents()

    assert analyzer.calls
    assert analyzer.calls[0]["candidates"][0]["action"] == "set_element_type"
    assert analyzer.calls[0]["kwargs"]["mode_catalog"] == []


def test_qt_bridge_keeps_mode_catalog_for_tool_mode_llm_decision():
    analyzer = _CapturingNoIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings({"decision_mode": "llm_required"})
    mode_catalog = [
        {
            "mode": "draw_element_rect",
            "purpose": "element",
            "shape": "rect",
        }
    ]

    bridge.accept_text(
        "Создай элемент",
        {
            "source": "voice_command",
            "target_kind": "canvas",
            "metadata": {"mode_catalog": mode_catalog},
        },
    )
    _APP.processEvents()

    assert analyzer.calls
    assert analyzer.calls[0]["candidates"][0]["action"] == "request_tool_mode"
    assert analyzer.calls[0]["kwargs"]["mode_catalog"] == mode_catalog


def test_qt_bridge_visual_context_ref_disabled_reports_diagnostic():
    bridge = SemanticSelectionCommandBridge(llm_analyzer=_NoLlmIntentAnalyzer())
    diagnostics = []
    bridge.diagnostic.connect(diagnostics.append)

    bridge.accept_visual_context_ref(
        "artifact://source/button",
        {"target_kind": "element", "target_id": "12"},
        {"text": "видна кнопка"},
    )
    _APP.processEvents()

    assert diagnostics
    assert diagnostics[0]["code"] == "selection_semantics.visual_context_input_disabled"


def test_qt_bridge_can_route_visual_ref_to_llm_analyzer():
    analyzer = _ImageIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings(
        {
            "decision_mode": "llm_required",
            "visual_context_input_mode": "llm_visual_context_analysis",
            "require_confirmation_for_llm": False,
        }
    )
    intents = []
    bridge.intent_detected.connect(intents.append)

    bridge.accept_visual_context_ref(
        "artifact://source/button",
        {"target_kind": "element", "target_id": "12"},
        {"text": "видна кнопка"},
    )
    _APP.processEvents()

    assert analyzer.calls
    assert analyzer.calls[0][0] == "artifact://source/button"
    assert analyzer.calls[0][1]["text"] == "видна кнопка"
    assert intents
    assert intents[0]["target_state"] == "button"


def _policy_bridge(analyzer, **settings):
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings({
        "decision_mode": "llm_required",
        "visual_context_input_mode": "llm_visual_context_analysis",
        "voice_annotation_semantic_policy": "async_decision_mode",
        "require_confirmation_for_llm": False,
        "require_confirmation_on_conflict": False,
        **settings,
    })
    return bridge


def _accept_policy_input(bridge, path, text):
    context = {
        "target_kind": "element", "target_id": "12",
        "source": "voice_annotation" if path == "async" else "voice_command",
    }
    if path == "visual":
        bridge.accept_visual_context_ref("artifact://source/button", context, {"text": text})
    else:
        bridge.accept_text(text, context)


@pytest.mark.parametrize("path", ["text", "visual", "async"])
def test_clarification_boundary_prevents_llm_from_reinterpreting_negation(path):
    analyzer = _PolicyAnalyzer()
    bridge = _policy_bridge(analyzer)
    applied, reviews, diagnostics = [], [], []
    bridge.intent_detected.connect(applied.append)
    bridge.intent_review_requested.connect(reviews.append)
    bridge.diagnostic.connect(diagnostics.append)
    try:
        _accept_policy_input(bridge, path, "Do not create selection area")
        assert not analyzer.calls
        assert not applied and not reviews
        assert any(item["code"] == "selection_semantics.input_requires_clarification" for item in diagnostics)
    finally:
        bridge.deleteLater()


@pytest.mark.parametrize("path", ["text", "visual", "async"])
@pytest.mark.parametrize("policy", ["manual_apply", "confirm_llm"])
def test_all_llm_paths_honor_confirmation_policy_even_if_model_did_not_request_it(path, policy, qtbot):
    analyzer = _PolicyAnalyzer()
    bridge = _policy_bridge(
        analyzer, auto_apply_high_confidence=policy != "manual_apply",
        require_confirmation_for_llm=policy == "confirm_llm",
    )
    applied, reviews = [], []
    bridge.intent_detected.connect(applied.append)
    bridge.intent_review_requested.connect(reviews.append)
    try:
        with qtbot.waitSignal(bridge.intent_review_requested, timeout=2000):
            _accept_policy_input(bridge, path, "Это изображение")
        assert len(analyzer.calls) == 1
        assert not applied
        assert len(reviews) == 1
        assert reviews[0]["intent"]["requires_review"] is True
    finally:
        bridge.deleteLater()


@pytest.mark.parametrize("mode", ["rules_only", "llm_required"])
def test_question_requires_review_even_when_optional_confirmation_is_disabled(mode):
    analyzer = _PolicyAnalyzer()
    bridge = _policy_bridge(analyzer, decision_mode=mode)
    applied, reviews = [], []
    bridge.intent_detected.connect(applied.append)
    bridge.intent_review_requested.connect(reviews.append)
    try:
        _accept_policy_input(bridge, "text", "Это изображение?")
        assert not applied
        assert len(reviews) == 1
        assert reviews[0]["intent"]["requires_review"] is True
        assert bool(analyzer.calls) == (mode == "llm_required")
    finally:
        bridge.deleteLater()


def test_explicit_confirm_can_resolve_manual_mode_review_without_llm():
    analyzer = _PolicyAnalyzer()
    bridge = _policy_bridge(analyzer, auto_apply_high_confidence=False)
    applied = []
    bridge.intent_detected.connect(applied.append)
    try:
        bridge.accept_text("Подтверди команду", {
            "target_kind": "canvas", "metadata": {"pending_review_id": "chosen"},
        })
        assert not analyzer.calls
        assert applied[0]["action"] == "confirm_pending_review"
        assert applied[0]["target_id"] == "chosen"
    finally:
        bridge.deleteLater()


def test_qt_bridge_routes_visual_context_ref_without_image_transfer():
    analyzer = _ImageIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings(
        {
            "decision_mode": "llm_required",
            "visual_context_input_mode": "llm_visual_context_analysis",
            "require_confirmation_for_llm": False,
        }
    )
    intents = []
    accepted = []
    bridge.intent_detected.connect(intents.append)
    bridge.visual_context_accepted.connect(accepted.append)

    bridge.accept_visual_context_ref(
        "artifact://source/primary",
        {"target_kind": "element", "target_id": "12"},
        {"text": "синяя кнопка"},
    )
    _APP.processEvents()

    assert analyzer.calls
    assert analyzer.calls[0][0] == "artifact://source/primary"
    assert analyzer.calls[0][1]["text"] == "синяя кнопка"
    assert accepted[0]["visual_context_ref"] == "artifact://source/primary"
    assert accepted[0]["input"]["input_kind"] == "visual_context_ref"
    assert accepted[0]["input"]["visual_summary"]["text"] == "синяя кнопка"
    assert accepted[0]["decision_context"]["target_id"] == "12"
    assert intents


def test_qt_bridge_visual_context_respects_rules_only_with_summary_text():
    analyzer = _ImageIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings(
        {
            "decision_mode": "rules_only",
            "visual_context_input_mode": "llm_visual_context_analysis",
        }
    )
    intents = []
    bridge.intent_detected.connect(intents.append)

    bridge.accept_visual_context_ref(
        "selector-context://element/12",
        {"target_kind": "element", "target_id": "12"},
        {"text": "Это изображение"},
    )
    _APP.processEvents()

    assert analyzer.calls == []
    assert intents
    assert intents[0]["decision_source"] == "rules"
    assert intents[0]["target_state"] == "image"


def test_qt_bridge_visual_context_llm_required_receives_rule_candidates():
    analyzer = _ImageIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings(
        {
            "decision_mode": "llm_required",
            "visual_context_input_mode": "llm_visual_context_analysis",
            "require_confirmation_for_llm": False,
        }
    )
    intents = []
    bridge.intent_detected.connect(intents.append)

    bridge.accept_visual_context_ref(
        "selector-context://element/12",
        {"target_kind": "element", "target_id": "12"},
        {"text": "Это изображение"},
    )
    _APP.processEvents()

    assert analyzer.calls
    assert analyzer.calls[0][3]
    assert analyzer.calls[0][3][0]["target_state"] == "image"
    assert intents


def test_qt_bridge_visual_context_respects_module_disabled():
    analyzer = _ImageIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings(
        {
            "enabled": False,
            "visual_context_input_mode": "llm_visual_context_analysis",
        }
    )
    no_intents = []
    bridge.no_intent_detected.connect(no_intents.append)

    bridge.accept_visual_context_ref(
        "selector-context://element/12",
        {"target_kind": "element", "target_id": "12"},
        {"text": "Это изображение"},
    )
    _APP.processEvents()

    assert analyzer.calls == []
    assert no_intents
    assert no_intents[0]["code"] == "selection_semantics.disabled"


def test_qt_bridge_visual_context_respects_manual_text_disabled():
    analyzer = _ImageIntentAnalyzer()
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings(
        {
            "process_manual_text": False,
            "visual_context_input_mode": "llm_visual_context_analysis",
        }
    )
    no_intents = []
    bridge.no_intent_detected.connect(no_intents.append)

    bridge.accept_visual_context_ref(
        "selector-context://element/12",
        {"source": "manual_text", "target_kind": "element", "target_id": "12"},
        {"text": "Это изображение"},
    )
    _APP.processEvents()

    assert analyzer.calls == []
    assert no_intents
    assert no_intents[0]["code"] == "selection_semantics.manual_text_disabled"
