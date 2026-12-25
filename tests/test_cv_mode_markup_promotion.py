import pytest

from screen_selector.cv.mode_markup import (
    MODE_MARKUP_PROMOTION_SCHEMA,
    ModeMarkupRef,
    ModeMarkupRefPackage,
    ModeMarkupReviewDecision,
    make_mode_markup_ref,
    map_general_image_candidates_to_markup_refs,
    map_gui_automation_candidates_to_markup_refs,
    promote_mode_markup_ref_to_canonical_target,
)
from screen_selector.selector.domain.models import ElementType


def test_general_image_mode_markup_promotion_creates_project_patch():
    ref = make_mode_markup_ref(
        source_id="general_canvas",
        catalog_id="general_image",
        type_value="object",
        evidence_kind="object_detection",
        evidence_id="object_1",
        geometry={
            "type": "bbox",
            "space": "image_px",
            "bbox": {"x": 10, "y": 12, "width": 30, "height": 32},
        },
        properties={"label": "part"},
    )
    package = ModeMarkupRefPackage(
        source_id="general_canvas",
        type_catalog_id="general_image",
        refs=(ref,),
    )
    loaded = ModeMarkupRefPackage.from_dict(package.to_dict())
    decision = ModeMarkupReviewDecision(
        decision_id="review_general_object",
        source_id="general_canvas",
        artifact_ref="artifacts/general_candidates.json",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="general_image",
        type_id="OBJECT",
        decision="accepted",
        notes="General object accepted.",
    )

    promotion = promote_mode_markup_ref_to_canonical_target(
        loaded.refs[0],
        decision,
        target_ref="general_object_element",
        name="Reviewed object name",
    )
    patch = promotion.to_project_patch()

    assert patch["schema_version"] == MODE_MARKUP_PROMOTION_SCHEMA
    assert patch["apply_contract_schema_version"] == (
        "screph-canonical-markup-apply-plan.v2"
    )
    assert patch["target_kind"] == "element"
    assert patch["operation"] == "create"
    assert "gui_elements" not in patch
    assert patch["type_catalog_id"] == "general_image"
    assert patch["element_id"] == "general_object_element"
    element = patch["operations"][0]["payload"]
    assert element["name"] == promotion.element.name == "Reviewed object name"
    assert element["type_catalog_id"] == "general_image"
    assert element["type_id"] == "OBJECT"
    assert element["properties"]["cv_mode"] == "general"
    assert element["properties"]["type_catalog_id"] == (
        "general_image"
    )
    assert promotion.element.element_type is ElementType.GENERIC
    assert promotion.element.description_human == "General object accepted."
    assert promotion.element.x1 == 10
    assert promotion.element.y1 == 12
    assert promotion.element.width == 30
    assert promotion.element.height == 32
    assert decision.metadata["review_target"]["target_kind"] == (
        "markup_candidate_ref"
    )
    assert decision.metadata["review_target"]["target_ref"] == ref.markup_candidate_id
    assert promotion.element.properties["review"]["review_target"]["target_ref"] == (
        ref.markup_candidate_id
    )


def test_general_image_mapping_service_builds_markup_package():
    package = map_general_image_candidates_to_markup_refs(
        [
            {
                "candidate_id": "object_1",
                "evidence_kind": "object_detection",
                "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                "properties": {"label": "part"},
            },
            {
                "candidate_id": "text_1",
                "evidence_kind": "ocr_text",
                "geometry": {
                    "type": "bbox",
                    "space": "image_px",
                    "bbox": {"x": 10, "y": 20, "width": 30, "height": 40},
                },
            },
        ],
        source_id="general_mapping",
        artifact_ref="artifacts/general_candidates.json",
    )

    assert package.type_catalog_id == "general_image"
    assert [item.type_id for item in package.refs] == ["OBJECT", "TEXT"]
    assert package.refs[0].markup_candidate_id == (
        "general_image:general_mapping:object_detection:object_1"
    )
    assert package.refs[0].source_artifact_ref == "artifacts/general_candidates.json"
    assert package.refs[0].geometry["bbox"]["width"] == 3


def test_general_image_mapping_service_rejects_unknown_evidence_kind():
    with pytest.raises(ValueError, match="known evidence_kind"):
        map_general_image_candidates_to_markup_refs(
            [
                {
                    "candidate_id": "mystery",
                    "evidence_kind": "mystery_detector",
                    "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                }
            ],
            source_id="general_mapping",
        )


def test_gui_automation_mode_markup_promotion_uses_legacy_element_type():
    ref = make_mode_markup_ref(
        source_id="gui_capture",
        catalog_id="gui_automation",
        type_value="container",
        evidence_kind="window",
        evidence_id="settings_window",
        geometry={
            "type": "bbox",
            "space": "frame_px",
            "bbox": {"x": 40, "y": 50, "w": 80, "h": 24},
        },
    )
    decision = ModeMarkupReviewDecision(
        decision_id="review_gui_window",
        source_id="gui_capture",
        artifact_ref="artifacts/gui_candidates.json",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="gui_automation",
        type_id="CONTAINER",
        decision="accepted",
        notes="Settings window accepted.",
    )

    promotion = promote_mode_markup_ref_to_canonical_target(ref, decision)
    element = promotion.element
    patch = promotion.to_project_patch()

    assert element.type_catalog_id == "gui_automation"
    assert element.type_namespace == "screph.gui_automation"
    assert element.type_id == "CONTAINER"
    assert element.element_type is ElementType.CONTAINER
    assert element.properties["cv_mode"] == "gui_automation"
    assert element.properties["type_catalog_id"] == "gui_automation"
    assert element.properties["evidence_kind"] == "window"
    assert patch["apply_contract_schema_version"] == (
        "screph-canonical-markup-apply-plan.v2"
    )
    assert "gui_elements" not in patch
    element = patch["operations"][0]["payload"]
    assert element["element_type"] == "container"
    assert element["properties"]["review"]["review_target"][
        "target_kind"
    ] == "markup_candidate_ref"


def test_gui_automation_mapping_service_builds_markup_package():
    package = map_gui_automation_candidates_to_markup_refs(
        [
            {
                "candidate_id": "save_button",
                "evidence_kind": "click_target",
                "bbox": {"x": 5, "y": 6, "width": 7, "height": 8},
            },
            {
                "candidate_id": "name_input",
                "evidence_kind": "text_entry",
                "bbox": {"x": 11, "y": 12, "width": 13, "height": 14},
            },
        ],
        source_id="gui_mapping",
        artifact_ref="artifacts/gui_candidates.json",
    )

    assert package.type_catalog_id == "gui_automation"
    # GUI controls are plain regions; their purpose belongs to the description.
    assert [item.type_id for item in package.refs] == ["REGION", "REGION"]
    assert package.refs[0].markup_candidate_id == (
        "gui_automation:gui_mapping:click_target:save_button"
    )
    assert package.refs[1].source_artifact_ref == "artifacts/gui_candidates.json"


def test_mode_markup_review_target_prefers_existing_element_id():
    decision = ModeMarkupReviewDecision(
        decision_id="review_existing_element",
        source_id="general_canvas",
        artifact_ref="artifacts/general_candidates.json",
        markup_candidate_id="general_image:source:object:item",
        type_catalog_id="general_image",
        type_id="OBJECT",
        element_id="existing_element",
        decision="accepted",
    )

    payload = decision.to_dict()

    assert payload["metadata"]["review_target"]["target_kind"] == "markup_ref"
    assert payload["metadata"]["review_target"]["target_ref"] == "existing_element"
    assert payload["metadata"]["review_target"]["markup_ref_kind"] == "element_id"
    assert payload["metadata"]["review_target"]["artifact_ref"] == (
        "artifacts/general_candidates.json"
    )


def test_mode_markup_promotion_rejects_unaccepted_review():
    ref = make_mode_markup_ref(
        source_id="general_canvas",
        catalog_id="general_image",
        type_value="REGION",
        geometry={
            "type": "bbox",
            "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
        },
    )
    decision = ModeMarkupReviewDecision(
        decision_id="review_reject",
        source_id="general_canvas",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="general_image",
        decision="rejected",
    )

    with pytest.raises(ValueError, match="accepted review"):
        promote_mode_markup_ref_to_canonical_target(ref, decision)


def test_mode_markup_promotion_rejects_catalog_mismatch():
    ref = ModeMarkupRef(
        markup_candidate_id="gui_automation:source:region:save",
        source_id="source",
        type_catalog_id="gui_automation",
        type_id="REGION",
        geometry={
            "type": "bbox",
            "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
        },
    )
    decision = ModeMarkupReviewDecision(
        decision_id="review_catalog_mismatch",
        source_id="source",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="general_image",
        type_id="OBJECT",
        decision="accepted",
    )

    with pytest.raises(ValueError, match="type_catalog_id does not match"):
        promote_mode_markup_ref_to_canonical_target(ref, decision)
