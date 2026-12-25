"""A saved OCR-anchor operation must relocalize on each differently sized source."""

import numpy as np
from jsonschema import Draft202012Validator

from ai_agent.adapters.cv_parameter_schema import _parameter_schema
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.methods.text_anchor_region import method as anchor_module
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame
from screen_selector.cv.pipeline.models import (
    PipelineSpec, deserialize_pipeline_spec_strict, new_step, serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry


def _words(width):
    right = width - 66
    return [
        {"text": "First", "box": [20, 20, 30, 14], "conf": 92.0},
        {"text": "label", "box": [53, 20, 29, 14], "conf": 91.0},
        {"text": "Last", "box": [right, 20, 26, 14], "conf": 90.0},
        {"text": "label", "box": [right + 29, 20, 37, 14], "conf": 89.0},
    ]


def test_text_anchor_region_relocalizes_same_recipe_on_two_widths(monkeypatch):
    observed_target_widths = []

    def fake_ocr(image, _params, panel=None):
        height, width = image.shape[:2]
        if height == 100:
            return None, [], {"ocr_data": _words(width)}, None
        observed_target_widths.append(width)
        return None, [], {"ocr_text": f"text at width {width}"}, None

    monkeypatch.setattr(anchor_module, "run_text_ocr", fake_ocr)
    method = get_method_by_step_type("text_anchor_region", cv_mode=AppMode.GUI_AUTOMATION)
    assert method is not None
    assert "text_anchor_region" in get_step_definitions_from_registry(
        cv_mode=AppMode.GUI_AUTOMATION)
    params = method.get_default_params(None)
    params.update({"left_anchor": "First label", "left_anchor_edge": "end",
                   "right_anchor": "Last label", "right_anchor_edge": "start",
                   "top_offset_fraction": 0.4, "bottom_offset_fraction": -0.1})

    first = method.run(None, np.zeros((100, 320, 3), dtype=np.uint8), params)
    second = method.run(None, np.zeros((100, 480, 3), dtype=np.uint8), params)

    assert first.normalized_status().value == "ok"
    assert second.normalized_status().value == "ok"
    assert first.data["target_bbox"] == [82, 40, 254, 90]
    assert second.data["target_bbox"] == [82, 40, 414, 90]
    assert observed_target_widths == [172, 332]
    assert first.text == "text at width 172"
    assert second.text == "text at width 332"
    assert first.detections[0]["bbox"] != second.detections[0]["bbox"]

    saved = serialize_pipeline_spec(PipelineSpec(
        cv_mode=AppMode.GUI_AUTOMATION, steps=[new_step("text_anchor_region", params)]))
    restored = deserialize_pipeline_spec_strict(saved)
    assert restored.steps[0].params == params
    first_frame = run_pipeline_on_frame(
        CVFrame.from_roi_image(np.zeros((100, 320, 3), dtype=np.uint8)), restored)
    second_frame = run_pipeline_on_frame(
        CVFrame.from_roi_image(np.zeros((100, 480, 3), dtype=np.uint8)), restored)
    assert first_frame.detections[0]["bbox"] == [82, 40, 254, 90]
    assert second_frame.detections[0]["bbox"] == [82, 40, 414, 90]


def test_text_anchor_region_rejects_ambiguous_or_missing_anchor(monkeypatch):
    def fake_ocr(image, _params, panel=None):
        return None, [], {"ocr_data": _words(image.shape[1]) + _words(image.shape[1])}, None

    monkeypatch.setattr(anchor_module, "run_text_ocr", fake_ocr)
    method = anchor_module.TextAnchorRegionCVMethod()
    ambiguous = method.run(None, np.zeros((100, 320, 3), dtype=np.uint8),
                           {"left_anchor": "First label", "read_region_text": False})
    assert ambiguous.issue_data()[0]["code"] == "anchor_ambiguous"
    assert not ambiguous.detections
    missing = method.run(None, np.zeros((100, 320, 3), dtype=np.uint8),
                         {"left_anchor": "Other label", "read_region_text": False})
    assert missing.issue_data()[0]["code"] == "anchor_not_found"
    assert not missing.detections


def test_text_anchor_params_are_model_editable_only_for_finite_safe_fields():
    params = {param.name: param for param in anchor_module.TextAnchorRegionCVMethod().get_params_schema(None)}
    anchor_schema = _parameter_schema(params["left_anchor"], step_type="text_anchor_region")
    language_schema = _parameter_schema(params["language"], step_type="text_anchor_region")
    assert Draft202012Validator(anchor_schema).is_valid("a visible label")
    assert not Draft202012Validator(anchor_schema).is_valid("x" * 121)
    assert Draft202012Validator(language_schema).is_valid("eng+rus")
    assert not Draft202012Validator(language_schema).is_valid("C:/path/to/engine")
    assert _parameter_schema(params["left_anchor"], step_type="text_ocr") is None
