from selection_semantics.visual_context_inputs import (
    normalize_semantic_visual_context_input,
)
from selection_semantics.vision_context import (
    SelectionVisionContext,
    build_selection_vision_context,
    build_selection_vision_context_from_selector_context,
)


def test_selection_vision_context_builds_semantic_visual_payload():
    context = build_selection_vision_context(
        {
            "artifact_ref": "artifact://capture/primary",
            "source_image_id": "source-1",
            "image_hash": "sha256:abc",
            "ocr_text": "кнопка сохранить",
            "detected_labels": ["button", "toolbar"],
            "bbox_descriptions": [
                {"label": "button", "bbox": {"x": 10, "y": 20, "w": 40, "h": 12}}
            ],
            "visual_summary": {"description": "верхняя панель"},
        }
    )

    payload = context.to_semantic_visual_context()

    assert context.primary_ref == "artifact://capture/primary"
    assert payload["visual_context_ref"] == "artifact://capture/primary"
    assert payload["source_image_id"] == "source-1"
    assert payload["visual_summary"]["text"] == "кнопка сохранить"
    assert payload["visual_summary"]["description"] == "верхняя панель"
    assert payload["visual_summary"]["detected_labels"] == ["button", "toolbar"]
    assert payload["visual_summary"]["bbox_descriptions"][0]["label"] == "button"
    assert payload["visual_summary"]["image_hash"] == "sha256:abc"


def test_selection_semantics_accepts_selection_vision_context_contract():
    context = SelectionVisionContext(
        artifact_ref="artifact://capture/primary",
        ocr_text="кнопка сохранить",
        detected_labels=("button",),
    )

    normalized = normalize_semantic_visual_context_input(context)

    assert normalized.visual_ref == "artifact://capture/primary"
    assert normalized.supplemental_text == "кнопка сохранить"
    assert normalized.summary["detected_labels"] == ["button"]
    assert normalized.diagnostics == ()


def test_selection_vision_context_rejects_embedded_bitmap_without_semantic_fallback():
    context = build_selection_vision_context({"image": object()})

    normalized = normalize_semantic_visual_context_input(context)

    assert context.primary_ref == ""
    assert normalized.visual_ref == ""
    assert normalized.diagnostics
    assert (
        normalized.diagnostics[0]["code"]
        == "selection_vision_context.embedded_bitmap_rejected"
    )


def test_selection_vision_context_builds_from_selector_context_map_without_pixels():
    context = build_selection_vision_context_from_selector_context(
        {
            "source": "data_manager_project_payload",
            "element_order": ["root", "button"],
            "current_element_id": "button",
            "previous_element_id": "root",
            "elements": [
                {
                    "id": "root",
                    "element_type": "container",
                    "bbox": {"x1": 0, "y1": 0, "x2": 120, "y2": 80},
                    "description_human": "панель формы",
                },
                {
                    "id": "button",
                    "element_type": "button",
                    "bbox": {"x1": 10, "y1": 20, "x2": 60, "y2": 40},
                    "description_human": "кнопка сохранить",
                    "ocr_text": "Сохранить",
                    "cv_annotations": [
                        {
                            "cv_run_id": "ocr-run-1",
                            "text": "Сохранить файл",
                            "labels": ["save-button"],
                            "bboxes": [
                                {
                                    "source": "ocr_data",
                                    "label": "Сохранить",
                                    "bbox": {"x": 11, "y": 21, "w": 34, "h": 8},
                                    "confidence": 88.0,
                                }
                            ],
                        }
                    ],
                },
            ],
            "features": [
                {
                    "id": "feature-1",
                    "kind": "region",
                    "owner_element_id": "button",
                    "bbox": {"x": 12, "y": 22, "w": 20, "h": 8},
                }
            ],
            "edges": [
                {
                    "id": "edge-1",
                    "source": {"kind": "element", "id": "root"},
                    "target": {"kind": "element", "id": "button"},
                    "edge_type": "hierarchy",
                    "description": "button belongs to panel",
                }
            ],
            "context_scope": {"include_full_map": False},
        },
        target_kind="element",
        target_id="button",
    )

    payload = context.to_semantic_visual_context()
    normalized = normalize_semantic_visual_context_input(context)

    assert context.primary_ref == "selector-context://element/button"
    assert payload["visual_context_ref"] == "selector-context://element/button"
    assert payload["visual_summary"]["selector_context_source"] == (
        "data_manager_project_payload"
    )
    assert payload["visual_summary"]["target"] == {
        "kind": "element",
        "id": "button",
    }
    assert payload["visual_summary"]["elements"][-1]["id"] == "button"
    assert payload["visual_summary"]["elements"][-1]["ocr_text"] == "Сохранить"
    assert payload["visual_summary"]["features"][0]["id"] == "feature-1"
    assert payload["visual_summary"]["edges"][0]["edge_type"] == "hierarchy"
    assert "button" in payload["visual_summary"]["detected_labels"]
    assert "save-button" in payload["visual_summary"]["detected_labels"]
    assert "region" in payload["visual_summary"]["detected_labels"]
    assert payload["visual_summary"]["bbox_descriptions"][0]["kind"] == "element"
    assert any(
        item.get("kind") == "cv_detection"
        and item.get("label") == "Сохранить"
        for item in payload["visual_summary"]["bbox_descriptions"]
    )
    assert normalized.visual_ref == "selector-context://element/button"
    assert "кнопка сохранить" in normalized.supplemental_text
    assert "Сохранить файл" in normalized.supplemental_text


def test_selection_vision_context_carries_selector_context_diagnostics():
    context = build_selection_vision_context_from_selector_context(
        {
            "current_element_id": "button",
            "element_order": ["button"],
            "elements": [
                {
                    "id": "button",
                    "element_type": "button",
                    "bbox": {"x": 1, "y": 2, "w": 3, "h": 4},
                }
            ],
            "visual_context_diagnostics": [
                {
                    "code": "selection_semantics.cv_manifest_context_missing",
                    "severity": "error",
                    "message": "manifest missing",
                }
            ],
        },
        target_kind="element",
        target_id="button",
    )

    payload = context.to_semantic_visual_context()

    assert context.diagnostics[0]["code"] == (
        "selection_semantics.cv_manifest_context_missing"
    )
    assert payload["diagnostics"][0]["message"] == "manifest missing"
