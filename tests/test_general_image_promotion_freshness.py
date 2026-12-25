from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest

from screen_selector.cv.general_agent_provider import GeneralImageCvAgentProvider
from screen_selector.cv.mode_markup import ModeMarkupRefPackage, make_mode_markup_ref
from screen_selector.cv.panel.general_image_workspace import (
    apply_general_image_cv_markup_promotion_patch,
    prepare_general_image_cv_markup_promotion_patch,
)
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1


def _panel():
    ref = make_mode_markup_ref(
        source_id="source_A", catalog_id="general_image", type_value="OBJECT",
        evidence_kind="object_detection", evidence_id="candidate_A",
        geometry={"type": "bbox", "space": "image_px",
                  "bbox": {"x": 7, "y": 9, "width": 15, "height": 17}},
        properties={"confidence": 0.9},
    )
    elements = {}

    @contextmanager
    def transaction():
        yield

    canvas = SimpleNamespace(
        elements_cache=elements,
        data_manager=SimpleNamespace(current_project_id="project_A"),
        _project_generation=1,
        canonical_markup_apply_transaction=transaction,
        create_element=lambda element: elements.setdefault(element.id, element),
    )
    return SimpleNamespace(
        canvas_controller=canvas,
        mw=SimpleNamespace(canvas_controller=canvas),
        general_image_cv_markup_refs=ModeMarkupRefPackage(
            source_id="source_A", type_catalog_id="general_image", refs=(ref,),
        ).to_dict(),
        general_image_cv_markup_refs_ref="sources/source_A/markup_refs.json",
        general_image_cv_review_decision={
            "schema_version": "cv-mode-markup-review-decision.v2",
            "decision_id": "review_A", "source_id": "source_A",
            "markup_candidate_id": ref.markup_candidate_id,
            "type_catalog_id": "general_image", "type_id": "OBJECT",
            "decision": "accepted", "notes": "Accepted A",
        },
    )


@pytest.mark.parametrize("change", ["geometry", "properties", "source", "review", "store_ref"])
def test_promotion_rejects_changed_candidate_or_review_before_any_mutation(change):
    panel = _panel()
    patch = prepare_general_image_cv_markup_promotion_patch(panel)
    refs = panel.general_image_cv_markup_refs
    ref = refs["refs"][0]
    if change == "geometry":
        ref["geometry"]["bbox"]["x"] = 70
    elif change == "properties":
        ref["properties"]["confidence"] = 0.1
    elif change == "source":
        refs["source_id"] = ref["source_id"] = "source_B"
    elif change == "review":
        panel.general_image_cv_review_decision["notes"] = "Different review"
    else:
        panel.general_image_cv_markup_refs_ref = "sources/other/markup_refs.json"
    with pytest.raises(ValueError):
        apply_general_image_cv_markup_promotion_patch(panel)
    assert panel.canvas_controller.elements_cache == {}
    assert panel.general_image_cv_markup_promotion_patch is patch


@pytest.mark.parametrize("change", ["geometry", "properties", "uuid", "operation"])
def test_prepared_patch_is_detached_and_cannot_be_modified(change):
    panel = _panel()
    patch = prepare_general_image_cv_markup_promotion_patch(panel)
    original = deepcopy(panel.general_image_cv_markup_promotion_patch_outcome)
    payload = patch["operations"][0]["payload"]
    if change == "geometry":
        payload["bounding_box"]["x1"] = 80
    elif change == "properties":
        payload["properties"]["evidence_properties"]["confidence"] = 0.2
    elif change == "uuid":
        payload["uuid_val"] = "replacement_uuid"
    else:
        patch["operation"] = patch["operations"][0]["operation"] = "update"
    assert panel.general_image_cv_markup_promotion_patch_outcome == original
    with pytest.raises(ValueError, match="prepared promotion patch changed"):
        apply_general_image_cv_markup_promotion_patch(panel)
    assert panel.canvas_controller.elements_cache == {}


@pytest.mark.parametrize("change", ["project", "generation", "canvas"])
def test_promotion_cannot_move_to_a_replaced_project_owner(change):
    panel = _panel()
    prepare_general_image_cv_markup_promotion_patch(panel)
    if change == "project":
        panel.canvas_controller.data_manager.current_project_id = "project_B"
    elif change == "generation":
        panel.canvas_controller._project_generation += 1
    else:
        panel.canvas_controller = deepcopy(panel.canvas_controller)
        panel.mw.canvas_controller = panel.canvas_controller
    with pytest.raises(ValueError, match="project changed"):
        apply_general_image_cv_markup_promotion_patch(panel)
    assert panel.canvas_controller.elements_cache == {}


@pytest.mark.parametrize("change", ["owner", "draft"])
def test_promotion_rechecks_owner_and_draft_after_provider_callback(monkeypatch, change):
    panel = _panel()
    prepare_general_image_cv_markup_promotion_patch(panel)
    original_apply = GeneralImageCvAgentProvider.apply

    def replace_owner(provider, command):
        outcome = original_apply(provider, command)
        if change == "owner":
            panel.canvas_controller._project_generation += 1
        else:
            panel.general_image_cv_markup_promotion_patch["operations"][0]["payload"]["bounding_box"]["x1"] = 80
        return outcome

    monkeypatch.setattr(GeneralImageCvAgentProvider, "apply", replace_owner)
    with pytest.raises(ValueError, match="context is stale"):
        apply_general_image_cv_markup_promotion_patch(panel)
    assert panel.canvas_controller.elements_cache == {}


def test_promotion_keeps_original_identity_after_unrelated_selection_change():
    panel = _panel()
    patch = prepare_general_image_cv_markup_promotion_patch(panel)
    panel.selected_element_id = "unrelated_B"
    result = apply_general_image_cv_markup_promotion_patch(panel)
    target = panel.canvas_controller.elements_cache[result["target_ref"]]
    assert result["applied"] is True
    assert target.x1 == 7
    assert target.uuid_val == patch["operations"][0]["payload"]["uuid_val"]
    assert target.properties["evidence_properties"]["confidence"] == 0.9


def test_promotion_requires_exact_project_binding():
    panel = _panel()
    del panel.canvas_controller._project_generation
    with pytest.raises(ValueError, match="Exact CV project binding"):
        prepare_general_image_cv_markup_promotion_patch(panel)


def test_current_patch_is_checked_against_authoritative_projection():
    panel = _panel()
    patch = prepare_general_image_cv_markup_promotion_patch(panel)
    patch["operations"][0]["payload"]["properties"]["unreviewed"] = True
    # Even a caller replacing the detached receipt cannot authorize new content.
    panel.general_image_cv_markup_promotion_patch_outcome["payload"]["promotion_patch"] = deepcopy(patch)
    with pytest.raises(ValueError, match="payload is stale"):
        apply_general_image_cv_markup_promotion_patch(panel)
    assert panel.canvas_controller.elements_cache == {}


def test_prepared_receipt_distinguishes_numeric_zero_from_boolean_false():
    panel = _panel()
    panel.general_image_cv_markup_refs["refs"][0]["properties"]["score"] = 0
    patch = prepare_general_image_cv_markup_promotion_patch(panel)
    patch["operations"][0]["payload"]["properties"]["evidence_properties"]["score"] = False
    with pytest.raises(ValueError, match="prepared promotion patch changed"):
        apply_general_image_cv_markup_promotion_patch(panel)
    assert panel.canvas_controller.elements_cache == {}


@pytest.mark.parametrize("tamper", [None, "created_at", "updated_at"])
def test_region_promotion_retains_and_checks_original_generated_timestamps(monkeypatch, tamper):
    from screen_selector.cv import general_agent_provider

    panel = _panel()
    ref = panel.general_image_cv_markup_refs["refs"][0]
    ref["type_id"] = panel.general_image_cv_review_decision["type_id"] = "REGION"
    ref["geometry"] = GeometryV1(
        kind=GeometryKind.POLYGON, points=((2, 3), (12, 3), (12, 13)),
        coordinate_space="screenshot_raw_px", source_size=(40, 30),
        source_revision="source-r1",
    ).to_payload()
    panel.canvas_controller.features_cache = {}
    panel.canvas_controller.add_feature = lambda feature: panel.canvas_controller.features_cache.setdefault(feature.id, feature)
    promote = general_agent_provider.promote_mode_markup_ref_to_canonical_target
    generation = 0

    def project(*args, **kwargs):
        nonlocal generation
        generation += 1
        patch = promote(*args, **kwargs)
        patch.target.created_at = patch.target.updated_at = f"2026-10-22T01:00:0{generation}+00:00"
        return patch

    monkeypatch.setattr(general_agent_provider, "promote_mode_markup_ref_to_canonical_target", project)
    prepared = prepare_general_image_cv_markup_promotion_patch(panel)
    if tamper:
        prepared["operations"][0]["payload"][tamper] = "2020-01-01T00:00:00+00:00"
        with pytest.raises(ValueError, match="prepared promotion patch changed"):
            apply_general_image_cv_markup_promotion_patch(panel)
        assert panel.canvas_controller.features_cache == {}
        return
    result = apply_general_image_cv_markup_promotion_patch(panel)
    target = panel.canvas_controller.features_cache[result["target_ref"]]
    assert generation == 2
    assert target.created_at == prepared["operations"][0]["payload"]["created_at"]
    assert target.updated_at == prepared["operations"][0]["payload"]["updated_at"]
