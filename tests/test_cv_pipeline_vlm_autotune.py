import json

import numpy as np

from llm.core.prompts.pipeline_selector import (
    PipelineSelectorParseError,
    parse_pipeline_selector_response,
    pipeline_draft_response_format,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.vlm_autotune import (
    PIPELINE_DRAFT_VALIDATOR_VERSION,
    build_pipeline_catalog,
    build_pipeline_draft_from_suggestion,
    image_hash,
    pipeline_draft_stale_reasons,
    validate_params_for_step,
)
from vision.auto_tune import PipelineStepSuggestion, PipelineSuggestion


def test_pipeline_selector_parser_accepts_markdown_json_and_normalizes_aliases():
    payload = {
        "json_role": "cv_linear_pipeline_draft",
        "schema_version": 1,
        "edit_mode": "replace",
        "confidence": 0.82,
        "goal_summary": "find edges",
        "reasoning": "Use contrast first, then edges.",
        "steps": [
            {
                "type": "preprocess_clahe",
                "enabled": True,
                "params": {"clip_limit": 2.5},
                "reason": "Improve local contrast.",
            },
            {
                "type": "canny",
                "enabled": True,
                "params": {"threshold1": 40, "threshold2": 120},
                "explanation": "Extract edges.",
            },
        ],
        "warnings": [],
        "alternatives": [],
    }

    parsed = parse_pipeline_selector_response(
        "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
    )

    assert parsed["confidence"] == 0.82
    assert parsed["explanation"] == "Use contrast first, then edges."
    assert parsed["steps"][0]["explanation"] == "Improve local contrast."


def test_pipeline_selector_parser_rejects_unexpected_fields():
    payload = {
        "json_role": "cv_linear_pipeline_draft",
        "schema_version": 1,
        "edit_mode": "replace",
        "confidence": 0.8,
        "goal_summary": "",
        "explanation": "",
        "steps": [
            {
                "type": "canny",
                "enabled": True,
                "params": {},
                "explanation": "",
                "model_id": "hallucinated",
            }
        ],
        "warnings": [],
        "alternatives": [],
    }

    try:
        parse_pipeline_selector_response(json.dumps(payload))
    except PipelineSelectorParseError as exc:
        assert "Unexpected fields in step" in str(exc)
    else:
        raise AssertionError("unexpected step fields must be rejected")


def test_pipeline_response_format_is_catalog_allowlisted():
    catalog = build_pipeline_catalog()
    response_format = pipeline_draft_response_format(catalog)
    enum_values = response_format["json_schema"]["schema"]["properties"]["steps"]["items"]["properties"]["type"]["enum"]

    assert "preprocess_resize" in enum_values
    assert "canny" in enum_values
    assert "not_a_method" not in enum_values


def test_pipeline_catalog_is_mode_scoped_for_industrial_steps():
    catalog = build_pipeline_catalog(cv_mode=AppMode.INDUSTRIAL)

    assert "threshold_mask" in catalog
    assert "emit_result" in catalog
    assert "text_ocr" not in catalog
    assert "yolo_seg" not in catalog


def test_vlm_pipeline_draft_accepts_preprocess_chain_and_normalizes_params():
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    suggestion = PipelineSuggestion(
        steps=[
            PipelineStepSuggestion(
                type="preprocess_clahe",
                params={"clip_limit": 99, "tile_grid": "6", "unknown": 1},
                explanation="Improve text contrast.",
            ),
            PipelineStepSuggestion(
                type="canny",
                params={
                    "threshold1": -5,
                    "threshold2": 300,
                    "l2gradient": "yes",
                    "output_mode": ["binary", "cutout"],
                },
                explanation="Extract strong boundaries.",
            ),
        ],
        confidence=0.91,
        explanation="Contrast then edges.",
        raw_response={"json_role": "cv_linear_pipeline_draft", "steps": []},
    )

    draft = build_pipeline_draft_from_suggestion(
        suggestion,
        before_spec=PipelineSpec(),
        image=image,
        mode_snapshot={"ui_mode": "pipeline_linear", "algo_mode": "Pipeline"},
    )

    assert draft.can_apply is True
    assert draft.validator_version == PIPELINE_DRAFT_VALIDATOR_VERSION
    assert draft.raw_response_hash
    assert draft.draft_spec_hash
    assert draft.image_hash == image_hash(image)
    assert draft.ui_mode_key == "pipeline_linear"
    assert draft.algo_mode_key == "Pipeline"
    assert [step.type for step in draft.spec.steps] == ["preprocess_clahe", "canny"]
    clahe_params = draft.spec.steps[0].params
    canny_params = draft.spec.steps[1].params
    assert clahe_params["clip_limit"] == 6.0
    assert clahe_params["tile_grid"] == 6
    assert "unknown" not in clahe_params
    assert canny_params["threshold1"] == 0
    assert canny_params["threshold2"] == 255
    assert canny_params["l2gradient"] is True
    assert canny_params["output_mode"] == ["binary", "cutout"]
    assert any("unknown" in warning for warning in draft.step_reports[0].warnings)
    assert any("clip_limit" in warning for warning in draft.step_reports[0].warnings)


def test_vlm_pipeline_draft_rejects_unknown_step_and_invalid_param_choice():
    suggestion = PipelineSuggestion(
        steps=[
            PipelineStepSuggestion(type="not_a_method", params={}),
            PipelineStepSuggestion(
                type="preprocess_resize",
                params={"mode": "invented", "scale": 2.0},
            ),
        ],
        confidence=0.4,
    )

    draft = build_pipeline_draft_from_suggestion(suggestion, before_spec=PipelineSpec())

    assert draft.can_apply is False
    assert [step.type for step in draft.spec.steps] == ["preprocess_resize"]
    assert any("Неизвестный step_type" in item for item in draft.validation_errors)
    assert any("mode" in item for item in draft.validation_errors)


def test_vlm_pipeline_draft_reports_terminal_step_order_conflict():
    suggestion = PipelineSuggestion(
        steps=[
            PipelineStepSuggestion(type="text_ocr", params={}),
            PipelineStepSuggestion(type="canny", params={}),
        ],
        confidence=0.7,
    )

    draft = build_pipeline_draft_from_suggestion(suggestion, before_spec=PipelineSpec())

    assert draft.can_apply is False
    assert any("Terminal step must be last" in item for item in draft.validation_errors)
    assert any("Placed after a terminal step" in item for item in draft.validation_errors)


def test_vlm_pipeline_draft_inherits_before_spec_cv_mode():
    suggestion = PipelineSuggestion(
        steps=[
            PipelineStepSuggestion(
                type="threshold_mask",
                params={"method": "otsu"},
            ),
            PipelineStepSuggestion(type="text_ocr", params={}),
        ],
        confidence=0.7,
    )

    draft = build_pipeline_draft_from_suggestion(
        suggestion,
        before_spec=PipelineSpec(cv_mode=AppMode.INDUSTRIAL),
    )

    assert draft.spec.cv_mode is AppMode.INDUSTRIAL
    assert [step.type for step in draft.spec.steps] == ["threshold_mask"]
    assert any("text_ocr" in item for item in draft.validation_errors)


def test_validate_params_for_step_reports_unknown_and_clamped_values():
    params, warnings, errors = validate_params_for_step(
        "canny",
        {"threshold1": -10, "threshold2": 500, "surprise": 1},
    )

    assert errors == []
    assert params["threshold1"] == 0
    assert params["threshold2"] == 255
    assert "surprise" not in params
    assert any("threshold1" in item for item in warnings)
    assert any("threshold2" in item for item in warnings)
    assert any("surprise" in item for item in warnings)


def test_validate_params_for_step_uses_requested_cv_mode():
    params, warnings, errors = validate_params_for_step(
        "threshold_mask",
        {"method": "otsu", "unknown": 1},
        cv_mode=AppMode.INDUSTRIAL,
    )
    missing_params, _missing_warnings, missing_errors = validate_params_for_step(
        "threshold_mask",
        {"method": "otsu"},
        cv_mode=AppMode.GENERAL,
    )

    assert errors == []
    assert params["method"] == "otsu"
    assert any("unknown" in item for item in warnings)
    assert missing_params == {}
    assert missing_errors == ["Неизвестный step_type: threshold_mask"]


def test_pipeline_draft_stale_reasons_include_spec_catalog_image_and_mode(monkeypatch):
    class _Editor:
        def __init__(self, spec):
            self._spec = spec

        def get_spec(self):
            return self._spec

    class _ModeBox:
        def __init__(self, value):
            self._value = value

        def currentData(self, _role):
            return self._value

        def currentText(self):
            return ""

    class _Panel:
        pass

    image_a = np.zeros((6, 6, 3), dtype=np.uint8)
    image_b = np.ones((6, 6, 3), dtype=np.uint8)
    before = PipelineSpec(steps=[StepSpec(id="a", type="canny", params={})])
    panel = _Panel()
    panel.pipeline_linear_editor = _Editor(
        PipelineSpec(steps=[StepSpec(id="b", type="preprocess_clahe", params={})])
    )
    panel.mode_box = _ModeBox("pipeline_graph")

    suggestion = PipelineSuggestion(
        steps=[PipelineStepSuggestion(type="canny", params={})],
        confidence=0.7,
        raw_response={"ok": True},
    )
    draft = build_pipeline_draft_from_suggestion(
        suggestion,
        before_spec=before,
        image=image_a,
        mode_snapshot={"ui_mode": "pipeline_linear", "algo_mode": "Pipeline"},
    )

    import screen_selector.cv.pipeline.vlm_autotune as vlm_autotune

    monkeypatch.setattr(
        vlm_autotune,
        "prepare_tuning_images",
        lambda _panel: (image_b, image_b, None),
    )
    monkeypatch.setattr(
        vlm_autotune,
        "catalog_hash",
        lambda _catalog=None: "changed-catalog",
    )

    reasons = pipeline_draft_stale_reasons(panel, draft)

    assert any("Текущая цепочка изменилась" in item for item in reasons)
    assert any("Каталог операций изменился" in item for item in reasons)
    assert any("Изображение или область обработки изменились" in item for item in reasons)
    assert any("Выбранный способ построения схемы изменился" in item for item in reasons)
