from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.gui_automation_agent_provider import (
    GuiAutomationCvAgentProvider,
)
from screen_selector.cv.mode_markup import (
    ModeMarkupRefPackage,
    make_mode_markup_ref,
)


def _markup_package():
    ref = make_mode_markup_ref(
        source_id="gui_assistant_source",
        catalog_id="gui_automation",
        type_value="REGION",
        evidence_kind="click_target",
        evidence_id="save_button",
        geometry={
            "type": "bbox",
            "space": "frame_px",
            "bbox": {"x": 7, "y": 9, "width": 15, "height": 17},
        },
    )
    return ModeMarkupRefPackage(
        source_id="gui_assistant_source",
        type_catalog_id="gui_automation",
        refs=(ref,),
    )


def test_gui_automation_provider_snapshot_exposes_catalog_and_markup_summary():
    provider = GuiAutomationCvAgentProvider()
    package = _markup_package()

    snapshot = provider.build_snapshot(markup_refs=package)

    assert provider.cv_mode == "gui_automation"
    assert snapshot["cv_mode"] == "gui_automation"
    assert snapshot["markup_type_catalog"]["catalog_id"] == "gui_automation"
    assert snapshot["gui_automation"]["markup"]["candidate_count"] == 1
    assert snapshot["gui_automation"]["markup"]["by_evidence_kind"] == {
        "click_target": 1
    }
    assert "cv.gui_automation.prepare_markup_promotion_patch" in {
        item["kind"] for item in provider.action_catalog
    }
    assert "cv.gui_automation.create_markup_refs" in {
        item["kind"] for item in provider.action_catalog
    }


def test_gui_automation_provider_create_markup_refs_from_candidates():
    provider = GuiAutomationCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.gui_automation.create_markup_refs",
            payload={
                "source_id": "gui_provider_mapping",
                "artifact_ref": "artifacts/gui_candidates.json",
                "candidates": [
                    {
                        "candidate_id": "save_button",
                        "evidence_kind": "click_target",
                        "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                    }
                ],
            },
        )
    )

    package = outcome.payload["markup_refs"]
    assert outcome.status == "preview"
    assert package["type_catalog_id"] == "gui_automation"
    assert package["refs"][0]["type_id"] == "REGION"
    assert package["refs"][0]["source_artifact_ref"] == "artifacts/gui_candidates.json"


def test_gui_automation_provider_create_markup_refs_rejects_unknown_mapping():
    provider = GuiAutomationCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.gui_automation.create_markup_refs",
            payload={
                "source_id": "gui_provider_mapping",
                "candidates": [
                    {
                        "candidate_id": "bad",
                        "evidence_kind": "click_target",
                        "type_id": "VEHICLE",
                        "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                    }
                ],
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.gui_automation.markup_refs_invalid"
    )
    assert "Unknown markup type" in outcome.diagnostics[0]["message"]


def test_gui_automation_provider_prepare_markup_promotion_patch_returns_project_patch():
    provider = GuiAutomationCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_gui_assistant",
        "source_id": "gui_assistant_source",
        "artifact_ref": "artifacts/gui_candidates.json",
        "markup_candidate_id": ref.markup_candidate_id,
        "type_catalog_id": "gui_automation",
        "type_id": "REGION",
        "decision": "accepted",
        "notes": "Promote save button.",
    }
    revision = provider.build_snapshot(
        markup_refs=package,
        review=review,
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.gui_automation.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "markup_refs": package.to_dict(),
                "markup_refs_ref": "sources/gui_assistant_source/artifacts/markup_refs.json",
                "review_decision": review,
                "target_ref": "save_button_001",
            },
        )
    )

    patch = outcome.payload["promotion_patch"]
    assert outcome.status == "applied"
    assert patch["schema_version"] == "cv-mode-markup-promotion.v1"
    assert patch["element_id"] == "save_button_001"
    assert patch["markup_candidate_id"] == ref.markup_candidate_id
    assert (
        patch["markup_refs_ref"]
        == "sources/gui_assistant_source/artifacts/markup_refs.json"
    )
    element = patch["operations"][0]["payload"]
    assert element["type_catalog_id"] == "gui_automation"
    assert element["type_id"] == "REGION"
    assert "element_type" not in element  # a plain region is the generic element kind
    assert element["description_human"] == "Promote save button."
    assert (
        element["properties"]["mode_package_ref"]
        == "sources/gui_assistant_source/artifacts/markup_refs.json"
    )
    assert element["properties"]["review"]["review_target"][
        "target_ref"
    ] == ref.markup_candidate_id


def test_gui_automation_provider_prepare_markup_promotion_patch_rejects_unaccepted_review():
    provider = GuiAutomationCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_gui_rejected",
        "source_id": "gui_assistant_source",
        "markup_candidate_id": ref.markup_candidate_id,
        "type_catalog_id": "gui_automation",
        "decision": "rejected",
    }
    revision = provider.build_snapshot(
        markup_refs=package,
        review=review,
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.gui_automation.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={"markup_refs": package.to_dict(), "review_decision": review},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.gui_automation.markup_promotion_invalid"
    )
    assert "accepted review" in outcome.diagnostics[0]["message"]
