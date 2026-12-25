from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from screen_selector.cv.candidate_to_markup import (
    CandidateToMarkupApplyPlan,
    CandidateToMarkupRollbackError,
    CandidateToMarkupConfig,
    apply_candidate_to_markup_batch,
    build_candidate_to_markup_patch,
    canonical_markup_apply_transaction,
    canonical_markup_target_revision,
    prepare_candidate_to_markup_apply,
    preview_candidate_to_markup_apply,
    raise_for_candidate_to_markup_rollback_failure,
    rollback_candidate_to_markup_apply,
    summarize_candidate_to_markup_apply_preview,
)
from screen_selector.selector.domain.geometry import (
    GeometryBounds,
    GeometryKind,
    GeometryV1,
)
from screen_selector.selector.persistence import serializers as selector_serializers


def test_candidate_to_markup_shared_transaction_and_rollback_contract() -> None:
    events = []

    @contextmanager
    def transaction():
        events.append("begin")
        try:
            yield
        except Exception:
            events.append("discard")
            raise
        else:
            events.append("commit")

    canvas = SimpleNamespace(
        canonical_markup_apply_transaction=transaction,
        remove_element=lambda target_ref: events.append(f"remove:{target_ref}"),
        remove_feature=lambda target_ref: events.append(
            f"remove-feature:{target_ref}"
        ),
        remove_group=lambda target_ref: events.append(f"remove-group:{target_ref}"),
        update_feature=lambda target, *, touch: events.append(
            f"restore:{target.id}:touch={touch}"
        ),
    )
    create_plan = CandidateToMarkupApplyPlan(
        patch={},
        operation="create",
        target_kind="element",
        target=SimpleNamespace(id="element_1"),
        preview={},
    )
    previous_feature = SimpleNamespace(id="feature_1")
    create_feature_plan = CandidateToMarkupApplyPlan(
        patch={},
        operation="create",
        target_kind="feature",
        target=SimpleNamespace(id="feature_2"),
        preview={},
    )
    create_group_plan = CandidateToMarkupApplyPlan(
        patch={},
        operation="create",
        target_kind="group",
        target=SimpleNamespace(id="group_1"),
        preview={},
    )
    update_plan = CandidateToMarkupApplyPlan(
        patch={},
        operation="update",
        target_kind="feature",
        target=SimpleNamespace(id="feature_1"),
        preview={},
        previous_target=previous_feature,
    )

    with canonical_markup_apply_transaction(canvas):
        assert rollback_candidate_to_markup_apply(
            create_plan,
            canvas=canvas,
        )["success"] is True
        assert rollback_candidate_to_markup_apply(
            update_plan,
            canvas=canvas,
        )["success"] is True
        assert rollback_candidate_to_markup_apply(
            create_feature_plan,
            canvas=canvas,
        )["success"] is True
        assert rollback_candidate_to_markup_apply(
            create_group_plan,
            canvas=canvas,
        )["success"] is True

    assert events == [
        "begin",
        "remove:element_1",
        "restore:feature_1:touch=False",
        "remove-feature:feature_2",
        "remove-group:group_1",
        "commit",
    ]

    with pytest.raises(RuntimeError, match="required"):
        canonical_markup_apply_transaction(SimpleNamespace())

    rollback_error = RuntimeError("remove failed")
    failed_rollback = rollback_candidate_to_markup_apply(
        create_plan,
        canvas=SimpleNamespace(
            remove_element=lambda _target_ref: (_ for _ in ()).throw(rollback_error)
        ),
    )
    original_error = RuntimeError("refresh failed")
    with pytest.raises(
        CandidateToMarkupRollbackError,
        match="Selector state may require recovery",
    ) as captured:
        raise_for_candidate_to_markup_rollback_failure(
            failed_rollback,
            original_error=original_error,
        )
    assert captured.value.__cause__ is original_error
    assert captured.value.rollback["success"] is False


def test_candidate_to_markup_batch_uses_one_transaction_for_region_components():
    events = []

    @contextmanager
    def transaction():
        events.append("begin")
        yield
        events.append("commit")

    canvas = SimpleNamespace(
        canonical_markup_apply_transaction=transaction,
        features_map={},
        add_feature=lambda feature: events.append(f"add:{feature.id}"),
        remove_feature=lambda feature_id: events.append(f"remove:{feature_id}"),
    )
    config = CandidateToMarkupConfig(
        cv_mode="general",
        schema_version="region-vector-apply.v1",
        source_property="region_correction",
        element_id_prefix="region",
        default_name_prefix="Region",
        allowed_geometry_spaces=("screenshot_raw_px",),
        region_feature_type_ids=("REGION",),
    )

    def patch(index):
        candidate_id = f"region_candidate_{index}"
        ref = SimpleNamespace(
            markup_candidate_id=candidate_id,
            type_catalog_id="general_image",
            type_namespace="screph.general_image",
            type_id="REGION",
            evidence_kind="region",
            evidence_id=candidate_id,
            source_artifact_ref="",
            geometry=GeometryV1(
                kind=GeometryKind.POLYGON,
                points=(
                    (index * 20, 0),
                    (index * 20 + 10, 0),
                    (index * 20 + 10, 10),
                    (index * 20, 10),
                ),
                coordinate_space="screenshot_raw_px",
                source_size=(100, 100),
                source_revision="source-r1",
            ).to_payload(),
            properties={"candidate_group_id": "group_1"},
        )
        decision = SimpleNamespace(
            decision_id=f"decision_{index}",
            decision="accepted",
            markup_candidate_id=candidate_id,
            type_catalog_id="general_image",
            type_id="REGION",
            type_namespace="screph.general_image",
            notes="",
            reviewer="",
            created_at="",
            artifact_ref="",
            metadata={},
        )
        return build_candidate_to_markup_patch(
            ref,
            decision,
            config=config,
        ).to_project_patch()

    plans = apply_candidate_to_markup_batch(
        (patch(1), patch(2)),
        canvas=canvas,
        operation_label="Corrected region batch",
    )

    assert [plan.target_kind for plan in plans] == ["feature", "feature"]
    assert events == [
        "begin",
        "add:region_region_candidate_1",
        "add:region_region_candidate_2",
        "commit",
    ]


def _industrial_config() -> CandidateToMarkupConfig:
    return CandidateToMarkupConfig(
        cv_mode="industrial",
        schema_version="industrial-markup-promotion.v1",
        source_property="industrial_markup_promotion",
        element_id_prefix="industrial",
        default_name_prefix="Industrial",
        allowed_geometry_spaces=("current_px", "image_px", "frame_px", "roi_px"),
        required_match_fields=("run_id", "markup_candidate_id"),
        optional_match_fields=(),
        ref_property_keys=("run_id", "action_id"),
        label_property_keys=("label",),
        region_feature_type_ids=("DEFECT", "MEASUREMENT_ZONE"),
        error_prefix="Industrial markup promotion",
    )


def test_candidate_to_markup_builds_project_patch_from_shared_contract():
    ref = SimpleNamespace(
        markup_candidate_id="industrial:run_1:action_1:component:c1",
        type_catalog_id="industrial",
        type_namespace="screph.industrial",
        type_id="PART",
        evidence_kind="component",
        evidence_id="c1",
        run_id="run_1",
        action_id="action_1",
        source_artifact_ref="runs/run_1/artifacts/components.jsonl",
        geometry={
            "type": "bbox",
            "space": "image_px",
            "bbox": {"x": 10, "y": 20, "width": 30, "height": 40},
        },
        properties={"label": "Part"},
    )
    decision = SimpleNamespace(
        decision_id="review_1",
        decision="accepted",
        run_id="run_1",
        markup_candidate_id=ref.markup_candidate_id,
        element_id="part_1",
        notes="Confirmed part.",
        reviewer="operator",
        created_at="2026-07-09T00:00:00Z",
        artifact_ref="runs/run_1/artifacts/markup_refs.json",
        metadata={},
    )

    patch = build_candidate_to_markup_patch(
        ref,
        decision,
        config=_industrial_config(),
    ).to_project_patch()

    element = patch["operations"][0]["payload"]
    assert patch["schema_version"] == "industrial-markup-promotion.v1"
    assert patch["apply_contract_schema_version"] == (
        "screph-canonical-markup-apply-plan.v2"
    )
    assert patch["target_kind"] == "element"
    assert patch["target_ref"] == "part_1"
    assert patch["cv_mode"] == "industrial"
    assert patch["element_id"] == "part_1"
    assert patch["markup_candidate_id"] == ref.markup_candidate_id
    assert element["id"] == "part_1"
    assert element["type_catalog_id"] == "industrial"
    assert element["type_id"] == "PART"
    assert element["description_human"] == "Confirmed part."
    assert element["properties"]["source"] == "industrial_markup_promotion"
    assert element["properties"]["run_id"] == "run_1"
    assert element["properties"]["review"]["decision_id"] == "review_1"

    legacy_patch = {
        "schema_version": patch["schema_version"],
        "element_id": patch["element_id"],
        "markup_candidate_id": patch["markup_candidate_id"],
        "decision_id": patch["decision_id"],
        "gui_elements": [element],
    }
    with pytest.raises(ValueError, match="unsupported apply contract schema"):
        preview_candidate_to_markup_apply(legacy_patch)


def test_candidate_to_markup_rejects_mismatched_required_authority_field():
    ref = SimpleNamespace(
        markup_candidate_id="industrial:run_1:action_1:component:c1",
        type_catalog_id="industrial",
        type_namespace="screph.industrial",
        type_id="PART",
        evidence_kind="component",
        evidence_id="c1",
        run_id="run_1",
        action_id="action_1",
        source_artifact_ref="",
        geometry=GeometryV1.rect(
            GeometryBounds.from_xywh(1, 2, 3, 4),
            coordinate_space="image_px",
            source_size=(100, 80),
            source_revision="run_1:frame_1",
        ).to_payload(),
        properties={},
    )
    decision = SimpleNamespace(
        decision_id="review_1",
        decision="accepted",
        run_id="other_run",
        markup_candidate_id=ref.markup_candidate_id,
        element_id="",
        notes="",
        reviewer="",
        created_at="",
        artifact_ref="",
        metadata={},
    )

    with pytest.raises(ValueError, match="review run_id does not match"):
        build_candidate_to_markup_patch(ref, decision, config=_industrial_config())


def test_candidate_to_markup_rejects_unsupported_region_review_target():
    ref = SimpleNamespace(
        markup_candidate_id="industrial:run_1:action_1:component:c1",
        type_catalog_id="industrial",
        type_namespace="screph.industrial",
        type_id="PART",
        evidence_kind="component",
        evidence_id="c1",
        run_id="run_1",
        action_id="action_1",
        source_artifact_ref="",
        geometry={"space": "image_px", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
        properties={},
    )
    decision = SimpleNamespace(
        decision_id="review_1",
        decision="accepted",
        run_id="run_1",
        markup_candidate_id=ref.markup_candidate_id,
        element_id="",
        notes="",
        reviewer="",
        created_at="",
        artifact_ref="",
        metadata={
            "review_target": {
                "target_kind": "markup_ref",
                "target_ref": "region_1",
                "target_priority": 0,
                "markup_ref_kind": "region_id",
            }
        },
    )

    with pytest.raises(ValueError, match="canonical target kind mismatch.*region_id"):
        build_candidate_to_markup_patch(ref, decision, config=_industrial_config())


def test_candidate_to_markup_rejects_direct_non_element_review_fields():
    ref = SimpleNamespace(
        markup_candidate_id="industrial:run_1:action_1:component:c1",
        type_catalog_id="industrial",
        type_namespace="screph.industrial",
        type_id="PART",
        evidence_kind="component",
        evidence_id="c1",
        run_id="run_1",
        action_id="action_1",
        source_artifact_ref="",
        geometry={"space": "image_px", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
        properties={},
    )
    decision = SimpleNamespace(
        decision_id="review_1",
        decision="accepted",
        run_id="run_1",
        markup_candidate_id=ref.markup_candidate_id,
        element_id="",
        region_id="region_1",
        notes="",
        reviewer="",
        created_at="",
        artifact_ref="",
        metadata={},
    )

    with pytest.raises(ValueError, match="canonical target kind mismatch.*region_id"):
        build_candidate_to_markup_patch(ref, decision, config=_industrial_config())


def test_candidate_to_markup_builds_real_region_feature_operation():
    candidate_id = "industrial:run_1:action_1:defect:d1"
    patch = build_candidate_to_markup_patch(
        SimpleNamespace(
            markup_candidate_id=candidate_id,
            type_catalog_id="industrial",
            type_namespace="screph.industrial",
            type_id="DEFECT",
            evidence_kind="defect",
            evidence_id="d1",
            run_id="run_1",
            action_id="action_1",
            source_artifact_ref="runs/run_1/artifacts/defects.jsonl",
            geometry=GeometryV1(
                kind=GeometryKind.POLYGON,
                points=((2, 3), (12, 3), (12, 9), (2, 9)),
                coordinate_space="image_px",
                source_size=(100, 80),
                source_revision="run_1:frame_1",
            ).to_payload(),
            properties={"label": "Scratch"},
        ),
        SimpleNamespace(
            decision_id="review_defect_1",
            decision="accepted",
            run_id="run_1",
            markup_candidate_id=candidate_id,
            element_id="",
            region_id="defect_region_1",
            feature_id="",
            notes="Confirmed scratch.",
            reviewer="operator",
            created_at="2026-07-10T00:00:00Z",
            artifact_ref="runs/run_1/artifacts/markup_refs.json",
            metadata={},
        ),
        config=_industrial_config(),
    ).to_project_patch()

    feature = patch["operations"][0]["payload"]
    assert patch["target_kind"] == "feature"
    assert patch["target_ref"] == "defect_region_1"
    assert patch["feature_id"] == "defect_region_1"
    assert "gui_elements" not in patch
    assert feature["kind"] == "region"
    assert feature["geometry"]["type"] == "polygon"
    assert feature["geometry"]["bbox"] == {"x": 2, "y": 3, "w": 10, "h": 6}
    assert feature["properties"]["type_id"] == "DEFECT"

    preview = preview_candidate_to_markup_apply(
        patch,
        canvas=SimpleNamespace(features_map={"defect_region_1": object()}),
        operation_label="Industrial candidate-to-markup",
    )
    assert preview["schema_version"] == "cv-candidate-to-markup-apply-preview.v2"
    assert preview["state"] == "blocked"
    assert preview["blockers"] == ["feature_id_duplicate"]
    assert preview["markup_ref"]["feature_id"] == "defect_region_1"
    assert preview["diff"]["create_features"][0]["kind"] == "region"


def test_candidate_to_markup_supports_point_geometry_and_polygon_metadata():
    config = CandidateToMarkupConfig(
        cv_mode="ground_robotics",
        schema_version="ground-robotics-markup-promotion.v1",
        source_property="ground_robotics_markup_promotion",
        element_id_prefix="ground_robotics",
        default_name_prefix="Ground robotics",
        allowed_geometry_spaces=("map_px",),
        required_match_fields=("source_id", "markup_candidate_id"),
        optional_match_fields=(),
        ref_property_keys=("source_id",),
        allow_point_geometry=True,
        set_polygon_geometry_type=True,
        error_prefix="Ground robotics markup promotion",
    )
    point_ref = SimpleNamespace(
        markup_candidate_id="ground_robotics:source_1:landmark:lm1",
        type_catalog_id="ground_robotics",
        type_namespace="screph.ground_robotics",
        type_id="LANDMARK",
        evidence_kind="landmark",
        evidence_id="lm1",
        source_id="source_1",
        source_artifact_ref="",
        geometry={"type": "point", "space": "map_px", "x": 5, "y": 7},
        properties={},
    )
    decision = SimpleNamespace(
        decision_id="review_ground_1",
        decision="accepted",
        source_id="source_1",
        markup_candidate_id=point_ref.markup_candidate_id,
        element_id="",
        notes="",
        reviewer="",
        created_at="",
        artifact_ref="",
        metadata={},
    )

    point_patch = build_candidate_to_markup_patch(
        point_ref,
        decision,
        config=config,
    ).to_project_patch()

    assert point_patch["operations"][0]["payload"]["bounding_box"] == {
        "x1": 4,
        "y1": 6,
        "width": 2,
        "height": 2,
    }

    polygon_ref = SimpleNamespace(
        **{
            **point_ref.__dict__,
            "markup_candidate_id": "ground_robotics:source_1:area:a1",
            "type_id": "TRAVERSABLE_AREA",
            "geometry": {
                "type": "polygon",
                "space": "map_px",
                "points": [[0, 0], [10, 0], [10, 5]],
            },
        }
    )
    polygon_decision = SimpleNamespace(
        **{**decision.__dict__, "markup_candidate_id": polygon_ref.markup_candidate_id}
    )

    polygon_patch = build_candidate_to_markup_patch(
        polygon_ref,
        polygon_decision,
        config=config,
    ).to_project_patch()

    geometry = polygon_patch["operations"][0]["payload"]["geometry"]
    assert geometry["schema_version"] == "screph.geometry.v1"
    assert geometry["type"] == "polygon"
    assert geometry["space"] == "map_px"
    assert geometry["points"] == [
        [0, 0],
        [10, 0],
        [10, 5],
    ]


def test_candidate_to_markup_preview_writes_canonical_refs_and_diff():
    patch = build_candidate_to_markup_patch(
        SimpleNamespace(
            markup_candidate_id="industrial:run_1:action_1:component:c1",
            type_catalog_id="industrial",
            type_namespace="screph.industrial",
            type_id="PART",
            evidence_kind="component",
            evidence_id="c1",
            run_id="run_1",
            action_id="action_1",
            source_artifact_ref="runs/run_1/artifacts/components.jsonl",
            geometry={"space": "image_px", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
            properties={},
        ),
        SimpleNamespace(
            decision_id="review_1",
            decision="accepted",
            run_id="run_1",
            markup_candidate_id="industrial:run_1:action_1:component:c1",
            element_id="part_1",
            notes="Confirmed.",
            reviewer="",
            created_at="",
            artifact_ref="runs/run_1/artifacts/markup_refs.json",
            metadata={},
        ),
        config=_industrial_config(),
    ).to_project_patch()
    patch["markup_refs_ref"] = "runs/run_1/artifacts/markup_refs.json"
    patch["operations"][0]["payload"]["properties"]["evidence_refs"] = [
        {"kind": "source_frame", "meta": {"frame_index": 3}}
    ]

    preview = preview_candidate_to_markup_apply(
        patch,
        operation_label="Industrial candidate-to-markup",
    )
    element = preview["diff"]["create_elements"][0]

    assert preview["state"] == "ready"
    assert preview["markup_ref"]["target_kind"] == "element"
    assert preview["markup_ref"]["element_id"] == "part_1"
    assert element["properties"]["markup_ref"] == preview["markup_ref"]
    assert element["properties"]["markup_candidate_ref"] == {
        "target_kind": "markup_candidate_ref",
        "target_ref": "industrial:run_1:action_1:component:c1",
    }
    assert element["properties"]["markup_refs_ref"] == (
        "runs/run_1/artifacts/markup_refs.json"
    )
    assert element["properties"]["evidence_refs"][0]["meta"] == {"frame_index": 3}
    assert element["properties"]["evidence_refs"][1]["kind"] == "markup_refs"


def test_candidate_to_markup_apply_preview_summary_exposes_diff_and_errors():
    patch = build_candidate_to_markup_patch(
        SimpleNamespace(
            markup_candidate_id="industrial:run_1:action_1:component:c1",
            type_catalog_id="industrial",
            type_namespace="screph.industrial",
            type_id="PART",
            evidence_kind="component",
            evidence_id="c1",
            run_id="run_1",
            action_id="action_1",
            source_artifact_ref="",
            geometry={"space": "image_px", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
            properties={},
        ),
        SimpleNamespace(
            decision_id="review_1",
            decision="accepted",
            run_id="run_1",
            markup_candidate_id="industrial:run_1:action_1:component:c1",
            element_id="part_1",
            notes="",
            reviewer="",
            created_at="",
            artifact_ref="",
            metadata={},
        ),
        config=_industrial_config(),
    ).to_project_patch()

    summary = summarize_candidate_to_markup_apply_preview(
        patch,
        canvas=SimpleNamespace(elements_cache={"part_1": object()}),
        operation_label="Industrial candidate-to-markup",
    )

    assert summary["available"] is True
    assert summary["state"] == "blocked"
    assert summary["blockers"] == ["element_id_duplicate"]
    assert summary["create_elements"] == 1
    assert summary["diff"]["create_elements"][0]["id"] == "part_1"

    embedded = summarize_candidate_to_markup_apply_preview(
        {"applied": True, "apply_preview": summary},
        operation_label="Industrial candidate-to-markup",
    )

    assert embedded["source"] == "embedded"
    assert embedded["diff"]["create_elements"][0]["id"] == "part_1"

    invalid = summarize_candidate_to_markup_apply_preview(
        {"element_id": "missing_gui_element"},
        operation_label="Industrial candidate-to-markup",
    )

    assert invalid["state"] == "invalid"
    assert invalid["blockers"] == ["apply_preview_invalid"]
    assert "unsupported apply contract schema" in invalid["error"]
    assert "screph-canonical-markup-apply-plan.v2" in invalid["error"]

    unsupported_target_patch = build_candidate_to_markup_patch(
        SimpleNamespace(
            markup_candidate_id="industrial:run_1:action_1:component:c2",
            type_catalog_id="industrial",
            type_namespace="screph.industrial",
            type_id="PART",
            evidence_kind="component",
            evidence_id="c2",
            run_id="run_1",
            action_id="action_1",
            source_artifact_ref="",
            geometry={"space": "image_px", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
            properties={},
        ),
        SimpleNamespace(
            decision_id="review_2",
            decision="accepted",
            run_id="run_1",
            markup_candidate_id="industrial:run_1:action_1:component:c2",
            element_id="part_2",
            notes="",
            reviewer="",
            created_at="",
            artifact_ref="",
            metadata={},
        ),
        config=_industrial_config(),
    ).to_project_patch()
    unsupported_target_patch["operations"][0]["payload"]["properties"]["review"][
        "review_target"
    ] = {
        "target_kind": "markup_ref",
        "target_ref": "feature_1",
        "target_priority": 0,
        "markup_ref_kind": "feature_id",
    }

    unsupported = summarize_candidate_to_markup_apply_preview(
        unsupported_target_patch,
        operation_label="Industrial candidate-to-markup",
    )

    assert unsupported["state"] == "invalid"
    assert unsupported["blockers"] == ["unsupported_canonical_target_kind"]
    assert unsupported["unsupported_canonical_target_kind"] == "feature_id"
    assert "canonical target kind mismatch" in unsupported["error"]
    assert "feature_id" in unsupported["error"]

    unsupported_direct_patch = build_candidate_to_markup_patch(
        SimpleNamespace(
            markup_candidate_id="industrial:run_1:action_1:component:c3",
            type_catalog_id="industrial",
            type_namespace="screph.industrial",
            type_id="PART",
            evidence_kind="component",
            evidence_id="c3",
            run_id="run_1",
            action_id="action_1",
            source_artifact_ref="",
            geometry={"space": "image_px", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
            properties={},
        ),
        SimpleNamespace(
            decision_id="review_3",
            decision="accepted",
            run_id="run_1",
            markup_candidate_id="industrial:run_1:action_1:component:c3",
            element_id="part_3",
            notes="",
            reviewer="",
            created_at="",
            artifact_ref="",
            metadata={},
        ),
        config=_industrial_config(),
    ).to_project_patch()
    unsupported_direct_patch["operations"][0]["payload"]["properties"]["review"][
        "region_id"
    ] = "region_1"

    unsupported_direct = summarize_candidate_to_markup_apply_preview(
        unsupported_direct_patch,
        operation_label="Industrial candidate-to-markup",
    )

    assert unsupported_direct["state"] == "invalid"
    assert unsupported_direct["blockers"] == ["unsupported_canonical_target_kind"]
    assert unsupported_direct["unsupported_canonical_target_kind"] == "region_id"
    assert "canonical target kind mismatch" in unsupported_direct["error"]
    assert "region_id" in unsupported_direct["error"]


def test_candidate_to_markup_apply_plan_rejects_duplicate_target_id():
    patch = build_candidate_to_markup_patch(
        SimpleNamespace(
            markup_candidate_id="industrial:run_1:action_1:component:c1",
            type_catalog_id="industrial",
            type_namespace="screph.industrial",
            type_id="PART",
            evidence_kind="component",
            evidence_id="c1",
            run_id="run_1",
            action_id="action_1",
            source_artifact_ref="",
            geometry={"space": "image_px", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
            properties={},
        ),
        SimpleNamespace(
            decision_id="review_1",
            decision="accepted",
            run_id="run_1",
            markup_candidate_id="industrial:run_1:action_1:component:c1",
            element_id="part_1",
            notes="",
            reviewer="",
            created_at="",
            artifact_ref="",
            metadata={},
        ),
        config=_industrial_config(),
    ).to_project_patch()
    canvas = SimpleNamespace(elements_cache={"part_1": object()})

    preview = preview_candidate_to_markup_apply(
        patch,
        canvas=canvas,
        operation_label="Industrial candidate-to-markup",
    )

    assert preview["state"] == "blocked"
    assert preview["blockers"] == ["element_id_duplicate"]
    assert preview["duplicate_locations"] == ["canvas.elements_cache"]
    with pytest.raises(ValueError, match="element id already exists"):
        prepare_candidate_to_markup_apply(
            patch,
            canvas=canvas,
            operation_label="Industrial candidate-to-markup",
        )


def test_candidate_to_markup_update_merges_selector_owned_element_fields_and_stale_checks():
    candidate_id = "industrial:run_1:action_1:component:c1"
    ref = SimpleNamespace(
        markup_candidate_id=candidate_id,
        type_catalog_id="industrial",
        type_namespace="screph.industrial",
        type_id="PART",
        evidence_kind="component",
        evidence_id="c1",
        run_id="run_1",
        action_id="action_1",
        source_artifact_ref="runs/run_1/components.jsonl",
        geometry={"space": "image_px", "bbox": {"x": 10, "y": 20, "w": 30, "h": 40}},
        properties={"label": "Part"},
    )
    create_decision = SimpleNamespace(
        decision_id="review_1",
        decision="accepted",
        run_id="run_1",
        markup_candidate_id=candidate_id,
        element_id="part_1",
        notes="Initial",
        reviewer="operator",
        created_at="",
        artifact_ref="",
        metadata={},
    )
    create_patch = build_candidate_to_markup_patch(
        ref, create_decision, config=_industrial_config()
    ).to_project_patch()
    existing = selector_serializers.screen_element_from_dict(
        create_patch["operations"][0]["payload"]
    )
    existing.parent_id = "assembly_1"
    existing.properties["operator_tag"] = "keep"
    expected_revision = canonical_markup_target_revision(existing)
    updated_ref = SimpleNamespace(
        **{
            **ref.__dict__,
            "geometry": {
                "space": "image_px",
                "bbox": {"x": 12, "y": 22, "w": 35, "h": 45},
            },
        }
    )
    update_decision = SimpleNamespace(
        **{
            **create_decision.__dict__,
            "decision_id": "review_2",
            "notes": "Refined",
        }
    )
    update_patch = build_candidate_to_markup_patch(
        updated_ref,
        update_decision,
        config=_industrial_config(),
        target_ref="part_1",
        operation="update",
        expected_target_revision=expected_revision,
    ).to_project_patch()
    canvas = SimpleNamespace(elements_cache={"part_1": existing})

    plan = prepare_candidate_to_markup_apply(
        update_patch,
        canvas=canvas,
        operation_label="Industrial candidate-to-markup",
    )

    assert plan.operation == "update"
    assert plan.previous_target is not existing
    assert plan.element.parent_id == "assembly_1"
    assert plan.element.properties["operator_tag"] == "keep"
    assert plan.element.description_human == "Refined"
    assert plan.element.x1 == 12
    assert plan.preview["diff"]["before_elements"][0]["parent_id"] == "assembly_1"
    assert plan.preview["diff"]["update_elements"][0]["properties"]["operator_tag"] == "keep"
    assert "bounding_box" in plan.preview["changed_fields"]

    existing.name = "Concurrent manual edit"
    stale_preview = preview_candidate_to_markup_apply(update_patch, canvas=canvas)
    assert stale_preview["state"] == "blocked"
    assert stale_preview["blockers"] == ["target_revision_mismatch"]


def test_candidate_to_markup_update_preserves_feature_assets_and_ownership():
    candidate_id = "industrial:run_1:action_1:defect:d1"
    ref = SimpleNamespace(
        markup_candidate_id=candidate_id,
        type_catalog_id="industrial",
        type_namespace="screph.industrial",
        type_id="DEFECT",
        evidence_kind="defect",
        evidence_id="d1",
        run_id="run_1",
        action_id="action_1",
        source_artifact_ref="runs/run_1/defects.jsonl",
        geometry=GeometryV1.rect(
            GeometryBounds.from_xywh(1, 2, 3, 4),
            coordinate_space="image_px",
            source_size=(100, 80),
            source_revision="run_1:frame_1",
        ).to_payload(),
        properties={"label": "Scratch"},
    )
    decision = SimpleNamespace(
        decision_id="review_1",
        decision="accepted",
        run_id="run_1",
        markup_candidate_id=candidate_id,
        feature_id="defect_1",
        region_id="",
        element_id="",
        notes="Refined defect",
        reviewer="operator",
        created_at="",
        artifact_ref="",
        metadata={},
    )
    create_patch = build_candidate_to_markup_patch(
        ref, decision, config=_industrial_config()
    ).to_project_patch()
    existing = selector_serializers.image_primitive_feature_from_dict(
        create_patch["operations"][0]["payload"]
    )
    existing.owner_element_id = "part_1"
    existing.tags = ["operator"]
    existing.asset_ref = "features/defect_1/crop.png"
    existing.asset_meta = {"crop": {"ref": existing.asset_ref}}
    existing.properties["operator_tag"] = "keep"
    update_patch = build_candidate_to_markup_patch(
        ref,
        SimpleNamespace(**{**decision.__dict__, "decision_id": "review_2"}),
        config=_industrial_config(),
        target_ref="defect_1",
        operation="update",
        expected_target_revision=canonical_markup_target_revision(existing),
    ).to_project_patch()

    plan = prepare_candidate_to_markup_apply(
        update_patch,
        canvas=SimpleNamespace(features_map={"defect_1": existing}),
    )

    assert plan.feature.owner_element_id == "part_1"
    assert plan.feature.tags == ["operator"]
    assert plan.feature.asset_ref == "features/defect_1/crop.png"
    assert plan.feature.properties["operator_tag"] == "keep"
