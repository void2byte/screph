from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.general_agent_provider import GeneralImageCvAgentProvider
from screen_selector.cv.mode_markup import (
    ModeMarkupRefPackage,
    make_mode_markup_ref,
)
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from copy import deepcopy


def _markup_package():
    ref = make_mode_markup_ref(
        source_id="general_assistant_source",
        catalog_id="general_image",
        type_value="OBJECT",
        evidence_kind="object_detection",
        evidence_id="object_assistant",
        geometry={
            "type": "bbox",
            "space": "image_px",
            "bbox": {"x": 7, "y": 9, "width": 15, "height": 17},
        },
    )
    return ModeMarkupRefPackage(
        source_id="general_assistant_source",
        type_catalog_id="general_image",
        refs=(ref,),
    )


def test_general_image_provider_snapshot_exposes_catalog_and_markup_summary():
    provider = GeneralImageCvAgentProvider()
    package = _markup_package()

    snapshot = provider.build_snapshot(markup_refs=package)

    assert provider.cv_mode == "general"
    assert snapshot["cv_mode"] == "general"
    assert snapshot["markup_type_catalog"]["catalog_id"] == "general_image"
    assert snapshot["general_image"]["markup"]["candidate_count"] == 1
    assert snapshot["general_image"]["markup"]["by_evidence_kind"] == {
        "object_detection": 1
    }
    assert "cv.general.prepare_markup_promotion_patch" in {
        item["kind"] for item in provider.action_catalog
    }


def test_general_image_context_revision_covers_exact_candidate_content():
    provider = GeneralImageCvAgentProvider()
    package = _markup_package().to_dict()
    before = provider.build_snapshot(markup_refs=package)
    for field, value in (("geometry", {"type": "bbox", "space": "image_px", "bbox": {"x": 80, "y": 9, "width": 15, "height": 17}}),
                         ("properties", {"label": "different"})):
        changed = deepcopy(package)
        changed["refs"][0][field] = value
        after = provider.build_snapshot(markup_refs=changed)
        assert before["context_revision"] != after["context_revision"]
        assert "geometry" not in after["general_image"]["markup"]["candidates"][0]


def test_general_image_context_revision_covers_candidates_beyond_display_limit():
    provider = GeneralImageCvAgentProvider()
    package = _markup_package().to_dict()
    package["refs"] = [dict(deepcopy(package["refs"][0]), markup_candidate_id=f"candidate_{i}") for i in range(51)]
    before = provider.build_snapshot(markup_refs=package)
    package["refs"][50]["geometry"]["bbox"]["x"] = 80
    after = provider.build_snapshot(markup_refs=package)
    assert len(after["general_image"]["markup"]["candidates"]) == 50
    assert before["context_revision"] != after["context_revision"]


def test_general_image_provider_rejects_review_from_another_source():
    provider = GeneralImageCvAgentProvider()
    package = _markup_package()
    review = {"schema_version": "cv-mode-markup-review-decision.v2",
              "decision_id": "review_wrong_source", "source_id": "other_source",
              "markup_candidate_id": package.refs[0].markup_candidate_id,
              "type_catalog_id": "general_image", "type_id": "OBJECT", "decision": "accepted"}
    outcome = provider.preview(CVModeAgentCommand(
        kind="cv.general.prepare_markup_promotion_patch",
        payload={"markup_refs": package.to_dict(), "review_decision": review},
    ))
    assert outcome.status == "failed"
    assert "source_id" in outcome.diagnostics[0]["message"]
    assert "cv.general.create_markup_refs" in {
        item["kind"] for item in provider.action_catalog
    }


def test_general_image_provider_create_markup_refs_from_candidates():
    provider = GeneralImageCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.general.create_markup_refs",
            payload={
                "source_id": "general_provider_mapping",
                "artifact_ref": "artifacts/general_candidates.json",
                "candidates": [
                    {
                        "candidate_id": "object_provider",
                        "evidence_kind": "object_detection",
                        "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                    }
                ],
            },
        )
    )

    package = outcome.payload["markup_refs"]
    assert outcome.status == "preview"
    assert package["type_catalog_id"] == "general_image"
    assert package["refs"][0]["type_id"] == "OBJECT"
    assert package["refs"][0]["source_artifact_ref"] == (
        "artifacts/general_candidates.json"
    )


def test_general_image_provider_create_markup_refs_rejects_unknown_mapping():
    provider = GeneralImageCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.general.create_markup_refs",
            payload={
                "source_id": "general_provider_mapping",
                "candidates": [
                    {
                        "candidate_id": "bad",
                        "evidence_kind": "unknown_general_kind",
                        "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                    }
                ],
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.general.markup_refs_invalid"
    assert "known evidence_kind" in outcome.diagnostics[0]["message"]


def test_general_image_provider_prepare_markup_promotion_patch_returns_project_patch():
    provider = GeneralImageCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_general_assistant",
        "source_id": "general_assistant_source",
        "artifact_ref": "artifacts/general_candidates.json",
        "markup_candidate_id": ref.markup_candidate_id,
        "type_catalog_id": "general_image",
        "type_id": "OBJECT",
        "decision": "accepted",
        "notes": "Promote general object.",
    }
    revision = provider.build_snapshot(
        markup_refs=package,
        review=review,
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.general.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "markup_refs": package.to_dict(),
                "markup_refs_ref": "sources/general_assistant_source/artifacts/markup_refs.json",
                "review_decision": review,
                "target_ref": "general_object_001",
            },
        )
    )

    patch = outcome.payload["promotion_patch"]
    assert outcome.status == "applied"
    assert patch["schema_version"] == "cv-mode-markup-promotion.v1"
    assert patch["element_id"] == "general_object_001"
    assert patch["markup_candidate_id"] == ref.markup_candidate_id
    assert (
        patch["markup_refs_ref"]
        == "sources/general_assistant_source/artifacts/markup_refs.json"
    )
    element = patch["operations"][0]["payload"]
    assert element["type_catalog_id"] == "general_image"
    assert element["type_id"] == "OBJECT"
    assert element["description_human"] == "Promote general object."
    assert (
        element["properties"]["mode_package_ref"]
        == "sources/general_assistant_source/artifacts/markup_refs.json"
    )
    assert element["properties"]["review"]["review_target"][
        "target_ref"
    ] == ref.markup_candidate_id


def test_general_image_provider_attaches_package_ref_to_region_feature_patch():
    provider = GeneralImageCvAgentProvider()
    ref = make_mode_markup_ref(
        source_id="general_region_source",
        catalog_id="general_image",
        type_value="REGION",
        evidence_kind="region",
        evidence_id="component_1",
        geometry=GeometryV1(
            kind=GeometryKind.POLYGON,
            points=((2, 3), (2, 12), (14, 12), (14, 3)),
            coordinate_space="screenshot_raw_px",
            source_size=(40, 30),
            source_revision="source-r1",
        ).to_payload(),
    )
    package = ModeMarkupRefPackage(
        source_id="general_region_source",
        type_catalog_id="general_image",
        refs=(ref,),
    )
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_general_region",
        "source_id": "general_region_source",
        "artifact_ref": "",
        "markup_candidate_id": ref.markup_candidate_id,
        "type_catalog_id": "general_image",
        "type_id": "REGION",
        "decision": "accepted",
    }
    revision = provider.build_snapshot(
        markup_refs=package,
        review=review,
    )["context_revision"]
    markup_refs_ref = "sources/general_region_source/artifacts/markup_refs.json"

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.general.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "markup_refs": package.to_dict(),
                "markup_refs_ref": markup_refs_ref,
                "review_decision": review,
                "target_ref": "general_region_component_1",
            },
        )
    )

    patch = outcome.payload["promotion_patch"]
    assert outcome.status == "applied"
    assert patch["target_kind"] == "feature"
    feature = patch["operations"][0]["payload"]
    assert feature["properties"]["mode_package_ref"] == markup_refs_ref


def test_general_image_provider_prepare_markup_promotion_patch_rejects_unaccepted_review():
    provider = GeneralImageCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_general_rejected",
        "source_id": "general_assistant_source",
        "markup_candidate_id": ref.markup_candidate_id,
        "type_catalog_id": "general_image",
        "decision": "rejected",
    }
    revision = provider.build_snapshot(
        markup_refs=package,
        review=review,
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.general.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={"markup_refs": package.to_dict(), "review_decision": review},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.general.markup_promotion_invalid"
    )
    assert "accepted review" in outcome.diagnostics[0]["message"]
