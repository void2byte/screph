from selection_semantics.visual_context_inputs import (
    normalize_semantic_visual_context_input,
)


def test_visual_context_accepts_ref_and_summary():
    result = normalize_semantic_visual_context_input(
        {
            "visual_context_ref": "artifact://source/primary",
            "visual_summary": {"text": "видна кнопка"},
        }
    )

    assert result.visual_ref == "artifact://source/primary"
    assert result.supplemental_text == "видна кнопка"
    assert result.diagnostics == ()


def test_visual_context_does_not_accept_image_path_as_ref():
    result = normalize_semantic_visual_context_input(
        {"image_path": "C:/tmp/not-read-here.png", "text": "готовый ref"}
    )

    assert result.visual_ref == ""
    assert result.supplemental_text == "готовый ref"
    assert result.diagnostics == ()


def test_visual_context_accepts_summary_only():
    result = normalize_semantic_visual_context_input(
        {"visual_summary": {"description": "выделение похоже на картинку"}}
    )

    assert result.visual_ref == ""
    assert result.supplemental_text == "выделение похоже на картинку"
    assert result.diagnostics == ()


def test_visual_context_rejects_embedded_bitmap_payload():
    result = normalize_semantic_visual_context_input({"image": object()})

    assert result.visual_ref == ""
    assert result.diagnostics
    assert result.diagnostics[0]["code"] == "selection_semantics.image_input_deprecated"


def test_visual_context_requires_ref_or_summary():
    result = normalize_semantic_visual_context_input(object())

    assert result.visual_ref == ""
    assert result.diagnostics
    assert (
        result.diagnostics[0]["code"]
        == "selection_semantics.visual_context_ref_required"
    )
