import json

import pytest

from screen_selector.cv.mode_markup import (
    ModeMarkupRefPackage,
    ModeMarkupReviewDecision,
    make_mode_markup_ref,
)
from screen_selector.cv.mode_markup_store import (
    ModeMarkupStore,
    mode_markup_store_for_panel,
)
from screen_selector.selector.persistence.mode_package_refs import (
    collect_mode_package_refs_from_elements,
)


def _package(catalog_id: str = "general_image") -> ModeMarkupRefPackage:
    type_value = "OBJECT" if catalog_id == "general_image" else "REGION"
    evidence_kind = "object_detection" if catalog_id == "general_image" else "click_target"
    evidence_id = "object_1" if catalog_id == "general_image" else "save_button"
    return ModeMarkupRefPackage(
        source_id="mode_source",
        type_catalog_id=catalog_id,
        refs=(
            make_mode_markup_ref(
                source_id="mode_source",
                catalog_id=catalog_id,
                type_value=type_value,
                evidence_kind=evidence_kind,
                evidence_id=evidence_id,
                source_artifact_ref="artifacts/candidates.json",
                geometry={
                    "type": "bbox",
                    "space": "image_px",
                    "bbox": {"x": 10, "y": 12, "width": 30, "height": 32},
                },
            ),
        ),
    )


def test_mode_markup_store_persists_refs_and_manifest(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "general",
        session_id="session_general",
        type_catalog_id="general_image",
    )
    package = _package("general_image")

    stored = store.persist_markup_refs(package)
    loaded = store.read_markup_refs(source_id="mode_source")
    manifest = store.read_manifest()

    assert stored.to_dict() == {
        "source_id": "mode_source",
        "type_catalog_id": "general_image",
        "markup_refs_ref": "sources/mode_source/artifacts/markup_refs.json",
    }
    assert loaded.to_dict() == package.to_dict()
    assert manifest["schema_version"] == "cv-mode-markup-session.v1"
    assert manifest["cv_mode"] == "general"
    assert manifest["type_catalog_id"] == "general_image"
    assert manifest["markup_refs_by_source"] == {
        "mode_source": stored.markup_refs_ref
    }


def test_mode_markup_store_resolves_live_panel_session_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.mode_markup_store.get_cv_session_dir",
        lambda session_id: tmp_path / session_id,
    )
    panel = type(
        "_Panel",
        (),
        {
            "session_id_edit": type(
                "_SessionEdit",
                (),
                {"text": lambda self: "Review Session"},
            )()
        },
    )()

    store = mode_markup_store_for_panel(
        panel,
        type_catalog_id="general_image",
    )

    assert store.session_id == "Review_Session"
    assert store.root == (
        tmp_path / "Review_Session" / "mode_review" / "general_image"
    )


def test_mode_markup_store_persists_candidates_through_mapping_service(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "general_candidates",
        session_id="session_general_candidates",
        type_catalog_id="general_image",
    )

    stored = store.persist_candidates(
        [
            {
                "candidate_id": "object_from_candidates",
                "evidence_kind": "object_detection",
                "bbox": {"x": 2, "y": 4, "width": 6, "height": 8},
            }
        ],
        source_id="candidate_source",
        artifact_ref="artifacts/general_candidates.json",
    )
    package = store.read_markup_refs(source_id="candidate_source")

    assert stored.markup_refs_ref == (
        "sources/candidate_source/artifacts/markup_refs.json"
    )
    assert package.type_catalog_id == "general_image"
    assert package.refs[0].type_id == "OBJECT"
    assert package.refs[0].source_artifact_ref == "artifacts/general_candidates.json"
    assert package.refs[0].markup_candidate_id == (
        "general_image:candidate_source:object_detection:object_from_candidates"
    )


def test_mode_markup_store_gui_candidate_without_structural_kind_is_a_region(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "gui_candidates",
        session_id="session_gui_candidates",
        type_catalog_id="gui_automation",
    )

    store.persist_candidates(
        [
            {
                "candidate_id": "any",
                "evidence_kind": "unknown_gui_kind",
                "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
            }
        ],
        source_id="gui_source",
    )

    package = store.read_markup_refs(source_id="gui_source")
    assert [ref.type_id for ref in package.refs] == ["REGION"]


def test_mode_markup_store_review_append_is_append_only(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "gui",
        session_id="session_gui",
        type_catalog_id="gui_automation",
    )
    stored = store.persist_markup_refs(_package("gui_automation"))
    markup_path = store.root / stored.markup_refs_ref
    markup_before = markup_path.read_bytes()
    candidate_id = "gui_automation:mode_source:click_target:save_button"
    decision = ModeMarkupReviewDecision(
        decision_id="review_gui_store",
        source_id="mode_source",
        artifact_ref="artifacts/candidates.json",
        markup_candidate_id=candidate_id,
        type_catalog_id="gui_automation",
        type_id="REGION",
        decision="accepted",
        notes="accepted save button region",
    )

    resolved = store.append_review_decision(decision)
    rows = [
        json.loads(line)
        for line in (store.root / "review" / "decisions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]

    assert resolved.metadata["review_target"]["target_kind"] == "markup_candidate_ref"
    assert resolved.metadata["review_target"]["target_ref"] == candidate_id
    assert resolved.metadata["review_target"]["artifact_ref"] == (
        "artifacts/candidates.json"
    )
    assert resolved.metadata["review_target"]["source_ref"] == "mode_source"
    assert rows[0]["decision_id"] == "review_gui_store"
    assert store.list_review_decisions() == (resolved,)
    assert markup_path.read_bytes() == markup_before


def test_mode_markup_store_rejects_unknown_review_artifact(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "general",
        session_id="session_general_bad_artifact",
        type_catalog_id="general_image",
    )
    package = _package("general_image")
    candidate_id = package.refs[0].markup_candidate_id
    store.persist_markup_refs(package)

    with pytest.raises(ValueError, match="artifact_ref does not belong"):
        store.append_review_decision(
            ModeMarkupReviewDecision(
                decision_id="review_general_bad_artifact",
                source_id="mode_source",
                artifact_ref="artifacts/other.json",
                markup_candidate_id=candidate_id,
                type_catalog_id="general_image",
                type_id="OBJECT",
                decision="accepted",
            )
        )


def test_mode_markup_store_builds_promotion_patch_after_accepted_review(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "general",
        session_id="session_general_promote",
        type_catalog_id="general_image",
    )
    package = _package("general_image")
    candidate_id = package.refs[0].markup_candidate_id
    store.persist_markup_refs(package)

    with pytest.raises(ValueError, match="requires an accepted review decision"):
        store.build_markup_promotion_patch(
            source_id="mode_source",
            markup_candidate_id=candidate_id,
        )

    store.append_review_decision(
        ModeMarkupReviewDecision(
            decision_id="review_general_promote",
            source_id="mode_source",
            artifact_ref="artifacts/candidates.json",
            markup_candidate_id=candidate_id,
            type_catalog_id="general_image",
            type_id="OBJECT",
            decision="accepted",
            notes="promote general object",
        )
    )

    patch = store.build_markup_promotion_patch(
        source_id="mode_source",
        markup_candidate_id=candidate_id,
        target_ref="general_store_object",
    )

    assert patch["schema_version"] == "cv-mode-markup-promotion.v1"
    assert patch["markup_refs_ref"] == "sources/mode_source/artifacts/markup_refs.json"
    assert patch["element_id"] == "general_store_object"
    assert patch["markup_candidate_id"] == candidate_id
    assert patch["decision_id"] == "review_general_promote"
    element = patch["operations"][0]["payload"]
    assert element["id"] == "general_store_object"
    assert element["type_catalog_id"] == "general_image"
    assert element["type_id"] == "OBJECT"
    assert element["description_human"] == "promote general object"
    assert element["properties"]["cv_mode"] == "general"
    assert element["properties"]["markup_refs_ref"] == (
        "sources/mode_source/artifacts/markup_refs.json"
    )
    assert element["properties"]["mode_package_ref"] == (
        "sources/mode_source/artifacts/markup_refs.json"
    )


def test_mode_markup_store_promotion_exports_mode_package_refs(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "general",
        session_id="session_general_export_refs",
        type_catalog_id="general_image",
    )
    package = _package("general_image")
    candidate_id = package.refs[0].markup_candidate_id
    store.persist_markup_refs(package)
    store.append_review_decision(
        ModeMarkupReviewDecision(
            decision_id="review_general_export_refs",
            source_id="mode_source",
            artifact_ref="artifacts/candidates.json",
            markup_candidate_id=candidate_id,
            type_catalog_id="general_image",
            type_id="OBJECT",
            decision="accepted",
        )
    )
    patch = store.build_markup_promotion_patch(
        source_id="mode_source",
        markup_candidate_id=candidate_id,
        target_ref="general_export_ref",
    )

    refs = collect_mode_package_refs_from_elements(
        [patch["operations"][0]["payload"]]
    )

    assert refs == [
        {
            "element_id": "general_export_ref",
            "cv_mode": "general",
            "type_namespace": "screph.general_image",
            "type_catalog_id": "general_image",
            "type_id": "OBJECT",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": "sources/mode_source/artifacts/markup_refs.json",
            "mode_package_ref": "sources/mode_source/artifacts/markup_refs.json",
            "source_artifact_ref": "artifacts/candidates.json",
            "review_ref": {
                "decision_id": "review_general_export_refs",
                "decision": "accepted",
                "artifact_ref": "artifacts/candidates.json",
            },
            "review_target": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
                "target_priority": 1,
                "artifact_ref": "artifacts/candidates.json",
                "source_ref": "mode_source",
            },
        }
    ]
