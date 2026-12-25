import json
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.markup import UavMarkupRef, map_uav_run_to_markup_refs
from screen_selector.cv.uav.domain.promotion import (
    promote_uav_markup_ref_to_canonical_markup,
)
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.review import UavReviewDecision
from screen_selector.cv.uav.domain.sources import UavInputBundle, UavSourceBundle
from screen_selector.cv.uav.domain.task_card import UavTaskCard
from screen_selector.cv.uav.execution.runner import (
    UavCvPlanRunner,
    UavCvPlanRunnerConfig,
)
from screen_selector.cv.panel.uav_workspace import (
    _lookup_uav_canvas_target,
    apply_uav_cv_markup_promotion_patch,
    prepare_uav_cv_markup_promotion_patch,
    uav_workspace_snapshot,
)
from screen_selector.cv.uav.store import UavCvRunStore
from screen_selector.cv.uav.planning.presets import build_uav_preset
from screen_selector.cv.uav.temporal_track_projection import (
    UavTemporalTrackProjectionContract,
    UavTemporalTrackProjectionError,
    project_accepted_temporal_track_to_uav,
)
from screen_selector.cv.candidate_to_markup import canonical_markup_target_revision
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.geometry import GeometryV1
from visual_authoring.geometry import GeometryBounds
from screen_selector.selector.domain.temporal_markup import (
    TemporalTrack,
    TemporalTrackObservation,
)


class _CanonicalApplyCanvas:
    @contextmanager
    def canonical_markup_apply_transaction(self):
        yield

    def remove_element(self, target_ref):
        self.elements_cache.pop(target_ref)

    def remove_feature(self, target_ref):
        self.features_cache.pop(target_ref)

    def remove_group(self, target_ref):
        self.markup_groups_cache.pop(target_ref)


def _image_with_blob() -> np.ndarray:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[18:34, 22:46] = 255
    return image


def test_uav_group_lookup_uses_group_canvas_map() -> None:
    group = object()

    class _Canvas:
        def __init__(self):
            self.markup_groups_cache = {"group-1": group}

    canvas = _Canvas()
    panel = SimpleNamespace(canvas_controller=canvas)

    assert (
        _lookup_uav_canvas_target(
            panel,
            target_kind="group",
            target_ref="group-1",
        )
        is group
    )


def _plan() -> UavCvPlan:
    return UavCvPlan(
        plan_id="uav_markup_plan",
        mission_id="mission_markup",
        source_bundle=UavSourceBundle(
            source_id="uav_source",
            source_kind="image_file",
            media_refs=("frame_1",),
            frame_index_ref="inputs/frame_index.json",
            telemetry_ref="telemetry/mission.json",
            calibration_ref="calibration/camera.json",
            geo_transform_ref="calibration/pixel_to_wgs84.json",
        ),
        actions=(
            UavMissionAction(
                action_id="action_markup",
                action_type="detect_track_geo_quality",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10, "classes": "vehicle"},
                    ),
                    UavActionStep(id="track", step_type="track_objects"),
                    UavActionStep(id="geo", step_type="project_to_ground"),
                    UavActionStep(
                        id="quality",
                        step_type="quality_check",
                        params={"blur_min": 0.0, "mean_min": 0.0, "mean_max": 255.0},
                    ),
                    UavActionStep(id="markup", step_type="map_to_markup"),
                ),
            ),
        ),
    )


def _run(*, run_id: str):
    inputs = UavInputBundle.from_frames(
        {"frame_1": _image_with_blob()},
        timestamps_ms={"frame_1": 1200.0},
        geo_transforms={
            "frame_1": {
                "origin_lon": 10.0,
                "origin_lat": 50.0,
                "lon_per_px": 0.001,
                "lat_per_px": -0.001,
            },
        },
    )
    return UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _plan(),
        inputs,
        run_id=run_id,
    )


def test_uav_run_maps_evidence_to_markup_candidates():
    result = _run(run_id="run_markup")

    package = map_uav_run_to_markup_refs(
        result.run,
        artifact_refs={
            "detections": "artifacts/detections.jsonl",
            "tracks": "artifacts/tracks.jsonl",
            "geo_observations": "artifacts/geo_observations.jsonl",
        },
    )
    payload = package.to_dict()

    assert payload["schema_version"] == "uav-markup-refs.v2"
    assert payload["cv_mode"] == "uav"
    assert payload["type_catalog_id"] == "uav"
    assert payload["summary"]["by_evidence_kind"] == {
        "detection": 1,
        "geo_observation": 1,
    }
    detection = next(
        item for item in payload["refs"] if item["evidence_kind"] == "detection"
    )
    assert detection["type_namespace"] == "screph.uav"
    assert detection["type_id"] == "VEHICLE"
    assert detection["source_artifact_ref"] == "artifacts/detections.jsonl"
    assert detection["geometry"]["bbox"]["width"] == 24.0


def test_uav_map_to_markup_step_adds_pipeline_artifact():
    result = _run(run_id="run_markup_step")

    action_output = result.run.outputs["action_markup"]
    markup_payload = action_output["data"]["markup_refs"]

    assert markup_payload["schema_version"] == "uav-markup-refs.v2"
    assert markup_payload["type_catalog_id"] == "uav"
    assert markup_payload["summary"]["candidate_count"] == 2
    assert action_output["data"]["uav"]["markup_refs"] == markup_payload
    assert action_output["artifacts"]["markup_refs"] == markup_payload
    assert action_output["metrics"]["map_to_markup.uav.map_to_markup.candidate_count"] == 2


def test_uav_store_persists_markup_refs_as_mode_package_artifact(tmp_path):
    result = _run(run_id="run_markup_store")
    pipeline_refs = result.run.outputs["action_markup"]["artifacts"]["markup_refs"]
    pipeline_refs["refs"][0].setdefault("properties", {})["pipeline_marker"] = "kept"
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_markup")

    stored = store.persist(result)

    run_payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    report = json.loads((store.layout.root / stored.report_ref).read_text(encoding="utf-8"))
    markup_payload = json.loads((store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8"))

    assert stored.markup_refs_ref == "runs/run_markup_store/artifacts/markup_refs.json"
    assert run_payload["artifact_refs"]["markup_refs"] == "artifacts/markup_refs.json"
    assert report["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert (run_root / run_payload["artifact_refs"]["markup_refs"]).exists()
    assert markup_payload["summary"]["candidate_count"] == 2
    assert markup_payload["refs"][0]["properties"]["pipeline_marker"] == "kept"
    assert markup_payload["refs"][0]["markup_candidate_id"].startswith(
        "uav:run_markup_store:action_markup:"
    )
    assert store.read_manifest().metadata["markup_refs_by_run"] == {
        "runs/run_markup_store/run.json": stored.markup_refs_ref,
    }


def test_uav_store_rejects_stale_pipeline_markup_refs(tmp_path):
    result = _run(run_id="run_markup_store_stale")
    pipeline_refs = result.run.outputs["action_markup"]["artifacts"]["markup_refs"]
    pipeline_refs["refs"] = pipeline_refs["refs"][:1]
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_markup_stale")

    with pytest.raises(ValueError, match="pipeline markup_refs do not match"):
        store.persist(result)


def test_uav_review_accepts_markup_candidate_without_target_ref(tmp_path):
    result = _run(run_id="run_markup_review")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_markup_review")
    stored = store.persist(result)
    markup_payload = json.loads((store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8"))
    markup_ref = markup_payload["refs"][0]
    candidate_id = markup_ref["markup_candidate_id"]

    decision = store.append_review_decision(
        UavReviewDecision(
            decision_id="review_markup_candidate",
            run_id="run_markup_review",
            artifact_ref="artifacts/markup_refs.json",
            markup_candidate_id=candidate_id,
            decision="accepted",
        )
    )

    assert decision.target_ref == ""
    assert decision.markup_candidate_id == candidate_id
    assert decision.type_namespace == "screph.uav"
    assert decision.type_catalog_id == "uav"
    assert decision.type_id == markup_ref["type_id"]
    stored_decision = store.list_review_decisions()[0]
    assert stored_decision.markup_candidate_id == candidate_id
    assert stored_decision.type_namespace == "screph.uav"
    assert stored_decision.type_catalog_id == "uav"
    assert stored_decision.type_id == markup_ref["type_id"]
    assert stored_decision.metadata["review_target"]["target_kind"] == (
        "markup_candidate_ref"
    )
    assert stored_decision.metadata["review_target"]["target_ref"] == candidate_id
    assert stored_decision.metadata["review_target"]["artifact_ref"] == (
        "artifacts/markup_refs.json"
    )


def test_uav_store_rejects_review_markup_type_mismatch(tmp_path):
    result = _run(run_id="run_markup_review_type_mismatch")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_markup_review_type")
    stored = store.persist(result)
    markup_payload = json.loads((store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8"))
    candidate_id = markup_payload["refs"][0]["markup_candidate_id"]

    with pytest.raises(ValueError, match="type_id does not match"):
        store.append_review_decision(
            UavReviewDecision(
                decision_id="review_markup_type_mismatch",
                run_id="run_markup_review_type_mismatch",
                artifact_ref="artifacts/markup_refs.json",
                markup_candidate_id=candidate_id,
                type_catalog_id="uav",
                type_id="BUILDING",
                decision="accepted",
            )
        )


def test_uav_store_export_accepts_markup_candidate_review_for_markup_refs(tmp_path):
    result = _run(run_id="run_markup_review_export")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_markup_review_export")
    stored = store.persist(result)
    markup_payload = json.loads((store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8"))
    markup_ref = markup_payload["refs"][0]

    with pytest.raises(ValueError, match="requires review"):
        store.write_export_manifest(
            run_id="run_markup_review_export",
            artifact_keys=("markup_refs",),
            require_review=True,
        )

    store.append_review_decision(
        UavReviewDecision(
            decision_id="review_markup_export",
            run_id="run_markup_review_export",
            artifact_ref=markup_ref["source_artifact_ref"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
        )
    )

    export_ref = store.write_export_manifest(
        run_id="run_markup_review_export",
        artifact_keys=("markup_refs",),
        require_review=True,
    )
    export = store.read_export_manifest()

    assert export_ref == "exports/export_manifest.json"
    assert export.review_decision_refs == ("review/decisions.jsonl#review_markup_export",)
    assert export.artifacts[0]["artifact_key"] == "markup_refs"


def test_uav_store_collection_accepts_markup_candidate_review_for_markup_refs(tmp_path):
    result = _run(run_id="run_markup_review_collection")
    store = UavCvRunStore.at(
        tmp_path / "uav_cv",
        session_id="session_markup_review_collection",
    )
    stored = store.persist(result)
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    markup_ref = markup_payload["refs"][0]

    with pytest.raises(ValueError, match="review_required"):
        store.write_collection_manifest(
            run_id="run_markup_review_collection",
            label_trust="reviewed",
            artifact_keys=("markup_refs",),
        )

    store.append_review_decision(
        UavReviewDecision(
            decision_id="review_markup_collection",
            run_id="run_markup_review_collection",
            artifact_ref=markup_ref["source_artifact_ref"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
        )
    )

    collection_ref = store.write_collection_manifest(
        run_id="run_markup_review_collection",
        label_trust="reviewed",
        artifact_keys=("markup_refs",),
    )
    collection = store.read_collection_manifest()
    sample = collection.samples[0]

    assert collection_ref == "collection/collection_manifest.json"
    assert sample["label_trust"] == "reviewed"
    assert sample["usable_for_ml"] is True
    assert sample["type_catalog_id"] == "uav"
    assert sample["markup_refs_ref"] == stored.markup_refs_ref
    assert sample["review_decision_refs"] == [
        "review/decisions.jsonl#review_markup_collection"
    ]
    assert sample["artifacts"][0]["artifact_key"] == "markup_refs"


def test_uav_markup_promotion_creates_screen_element_from_accepted_candidate():
    result = _run(run_id="run_markup_promote")
    package = map_uav_run_to_markup_refs(
        result.run,
        artifact_refs={"detections": "artifacts/detections.jsonl"},
    )
    ref = next(item for item in package.refs if item.evidence_kind == "detection")
    decision = UavReviewDecision(
        decision_id="review_promote",
        run_id="run_markup_promote",
        artifact_ref=ref.source_artifact_ref,
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id=ref.type_catalog_id,
        type_id=ref.type_id,
        decision="accepted",
        notes="Confirmed vehicle.",
    )

    promotion = promote_uav_markup_ref_to_canonical_markup(ref, decision)
    element = promotion.element
    patch = promotion.to_project_patch()

    assert element.id.startswith("uav_uav_run_markup_promote_action_markup")
    assert element.x1 == 22
    assert element.y1 == 18
    assert element.width == 24
    assert element.height == 16
    assert element.description_human == "Confirmed vehicle."
    assert element.type_namespace == "screph.uav"
    assert element.type_catalog_id == "uav"
    assert element.type_id == "VEHICLE"
    assert element.properties["markup_candidate_id"] == ref.markup_candidate_id
    assert element.properties["review"]["decision_id"] == "review_promote"
    assert patch["schema_version"] == "uav-markup-promotion.v2"
    assert patch["apply_contract_schema_version"] == (
        "screph-canonical-markup-apply-plan.v2"
    )
    assert patch["target_kind"] == "element"
    assert patch["operations"][0]["payload"]["type_catalog_id"] == "uav"
    assert patch["operations"][0]["payload"]["type_id"] == "VEHICLE"


def test_uav_markup_promotion_rejects_review_type_mismatch():
    result = _run(run_id="run_markup_promote_type_mismatch")
    ref = next(
        item
        for item in map_uav_run_to_markup_refs(result.run).refs
        if item.evidence_kind == "detection"
    )
    decision = UavReviewDecision(
        decision_id="review_promote_type_mismatch",
        run_id="run_markup_promote_type_mismatch",
        artifact_ref=ref.source_artifact_ref or "artifacts/detections.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="uav",
        type_id="BUILDING",
        decision="accepted",
    )

    with pytest.raises(ValueError, match="type_id does not match"):
        promote_uav_markup_ref_to_canonical_markup(ref, decision)


def test_uav_markup_promotion_rejects_geo_only_geometry():
    result = _run(run_id="run_markup_promote_geo")
    ref = next(
        item
        for item in map_uav_run_to_markup_refs(result.run).refs
        if item.evidence_kind == "geo_observation"
    )
    decision = UavReviewDecision(
        decision_id="review_promote_geo",
        run_id="run_markup_promote_geo",
        artifact_ref=ref.source_artifact_ref or "artifacts/geo_observations.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id=ref.type_catalog_id,
        type_id=ref.type_id,
        decision="accepted",
    )

    with pytest.raises(ValueError, match="requires image-space geometry"):
        promote_uav_markup_ref_to_canonical_markup(ref, decision)


def test_uav_aoi_promotion_creates_canonical_region_feature():
    ref = UavMarkupRef(
        markup_candidate_id="uav:aoi:001",
        evidence_kind="aoi",
        evidence_id="aoi-001",
        run_id="run-aoi",
        action_id="action-aoi",
        type_id="AOI",
        geometry=GeometryV1.rect(
            GeometryBounds.from_xywh(10, 20, 30, 40),
            coordinate_space="frame_px",
        ).to_payload(),
    )
    decision = UavReviewDecision(
        decision_id="review-aoi",
        run_id="run-aoi",
        artifact_ref="artifacts/aoi.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="uav",
        type_id="AOI",
        decision="accepted",
    )

    patch = promote_uav_markup_ref_to_canonical_markup(
        ref,
        decision,
        target_ref="uav_aoi_feature",
    ).to_project_patch()

    assert patch["target_kind"] == "feature"
    assert patch["feature_id"] == "uav_aoi_feature"
    assert patch["operations"][0]["payload"]["kind"] == "region"
    assert "gui_elements" not in patch


def test_uav_segment_result_promotes_polygon_with_frame_offset_and_revision():
    plan = replace(
        _plan(),
        actions=(
            UavMissionAction(
                action_id="action_segment",
                action_type="segment",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="roi", step_type="uav_roi_extract",
                        params={"x": 10, "y": 10, "width": 60, "height": 40},
                    ),
                    UavActionStep(
                        id="segment", step_type="segment_regions",
                        params={"threshold": 100, "min_area": 10},
                    ),
                ),
            ),
        ),
    )
    result = UavCvPlanRunner(UavCvPlanRunnerConfig()).run_plan(
        plan,
        UavInputBundle.from_frames({"frame_1": _image_with_blob()}),
        run_id="run-segment",
    )
    assert result.run.status == "completed"
    ref = next(
        item for item in map_uav_run_to_markup_refs(result.run).refs
        if item.evidence_kind == "segment"
    )
    geometry = GeometryV1.from_payload(ref.geometry)
    assert geometry.kind.value == "polygon"
    assert geometry.coordinate_space == "frame_px"
    assert geometry.source_size == (96, 64)
    assert geometry.source_revision == result.run.inputs[0]["content_hash"]
    assert geometry.bounds.left >= 22
    assert geometry.bounds.top >= 18
    decision = UavReviewDecision(
        decision_id="review-segment",
        run_id=ref.run_id,
        artifact_ref="artifacts/segments.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="uav",
        type_id=ref.type_id,
        decision="accepted",
    )
    feature = promote_uav_markup_ref_to_canonical_markup(ref, decision).feature
    assert feature.geometry.geometry_v1.to_payload() == geometry.to_payload()


def test_uav_workspace_applies_aoi_as_canonical_region_feature(monkeypatch):
    ref = UavMarkupRef(
        markup_candidate_id="uav:aoi:workspace",
        evidence_kind="aoi",
        evidence_id="aoi-workspace",
        run_id="run-aoi-workspace",
        action_id="action-aoi-workspace",
        type_id="AOI",
        geometry=GeometryV1.rect(
            GeometryBounds.from_xywh(3, 4, 20, 12),
            coordinate_space="frame_px",
        ).to_payload(),
    )
    decision = UavReviewDecision(
        decision_id="review-aoi-workspace",
        run_id=ref.run_id,
        artifact_ref="artifacts/aoi.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="uav",
        type_id="AOI",
        decision="accepted",
    )
    patch = promote_uav_markup_ref_to_canonical_markup(
        ref,
        decision,
        target_ref="uav_aoi_workspace_feature",
    ).to_project_patch()

    class _Canvas(_CanonicalApplyCanvas):
        def __init__(self):
            self.features_cache = {}

        def add_feature(self, feature):
            self.features_cache[feature.id] = feature

    panel = SimpleNamespace(
        canvas_controller=_Canvas(),
        uav_cv_markup_promotion_patch=patch,
        uav_cv_review_decision=decision.to_dict(),
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace._validate_uav_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )

    applied = apply_uav_cv_markup_promotion_patch(panel)

    assert applied["target_kind"] == "feature"
    assert applied["feature_id"] == "uav_aoi_workspace_feature"
    assert applied["element_id"] == ""
    assert applied["feature_id"] in panel.canvas_controller.features_cache


def _accepted_temporal_track() -> TemporalTrack:
    return TemporalTrack(
        "vehicle-1",
        "Vehicle",
        (
            TemporalTrackObservation(
                SourceFrameRef(
                    "asset-a",
                    "revision-a",
                    source_frame_ordinal=2,
                ),
                (1.0, 2.0, 3.0, 4.0),
                "tracked",
                0.9,
                True,
            ),
        ),
        "temporal-run-1",
        {
            "coordinate_space": "source_image_px",
            "clock_domain": "timeline_frame",
            "source_digest": "sha256:" + "a" * 64,
            "run_digest": "sha256:" + "b" * 64,
        },
    )


def test_uav_track_group_is_read_only_projection_of_accepted_temporal_track():
    projection = project_accepted_temporal_track_to_uav(
        _accepted_temporal_track(),
        UavTemporalTrackProjectionContract(
            {"asset-a": "revision-a"}
        ),
    )

    assert projection.type_id == "TRACK_GROUP"
    assert projection.track_group_id == "temporal-track:vehicle-1"
    assert projection.read_only is True
    assert projection.observations[0].bbox == (1.0, 2.0, 3.0, 4.0)


def test_uav_temporal_track_projection_rejects_source_revision_mismatch():
    with pytest.raises(UavTemporalTrackProjectionError) as error:
        project_accepted_temporal_track_to_uav(
            _accepted_temporal_track(),
            UavTemporalTrackProjectionContract(
                {"asset-a": "another-revision"}
            ),
        )

    assert error.value.issue_code == (
        "uav_temporal_track_source_revision_mismatch"
    )


def test_uav_owned_track_group_promotion_is_removed():
    ref = UavMarkupRef(
        markup_candidate_id="uav:track-group:001",
        evidence_kind="track",
        evidence_id="track-001",
        run_id="run-track",
        action_id="action-track",
        type_id="TRACK_GROUP",
        geometry={
            "space": "frame_px",
            "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
        },
    )
    decision = UavReviewDecision(
        decision_id="review-track",
        run_id="run-track",
        artifact_ref="artifacts/tracks.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="uav",
        type_id="TRACK_GROUP",
        decision="accepted",
    )

    with pytest.raises(ValueError, match="accepted TemporalTrack"):
        promote_uav_markup_ref_to_canonical_markup(ref, decision)


def test_uav_workspace_updates_canonical_element_with_revision(monkeypatch):
    result = _run(run_id="run_markup_update")
    ref = next(
        item
        for item in map_uav_run_to_markup_refs(result.run).refs
        if item.evidence_kind == "detection"
    )
    decision = UavReviewDecision(
        decision_id="review-update",
        run_id=ref.run_id,
        artifact_ref="artifacts/detections.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="uav",
        type_id=ref.type_id,
        decision="accepted",
        notes="Updated UAV object.",
    )
    existing = promote_uav_markup_ref_to_canonical_markup(
        ref,
        decision,
        target_ref="existing_uav_object",
    ).element
    existing.description_human = "Original description"
    patch = promote_uav_markup_ref_to_canonical_markup(
        ref,
        decision,
        target_ref=existing.id,
        operation="update",
        expected_target_revision=canonical_markup_target_revision(existing),
    ).to_project_patch()

    class _Canvas(_CanonicalApplyCanvas):
        def __init__(self):
            self.elements_cache = {existing.id: existing}

        def update_element(self, element):
            self.elements_cache[element.id] = element

    panel = SimpleNamespace(
        canvas_controller=_Canvas(),
        uav_cv_markup_promotion_patch=patch,
        uav_cv_review_decision=decision.to_dict(),
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace._validate_uav_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )

    applied = apply_uav_cv_markup_promotion_patch(panel)

    assert applied["operation"] == "update"
    assert applied["target_ref"] == existing.id
    assert panel.canvas_controller.elements_cache[existing.id].description_human == (
        "Updated UAV object."
    )


def test_uav_workspace_rolls_back_created_target_when_refresh_fails(monkeypatch):
    result = _run(run_id="run_markup_rollback")
    ref = next(
        item
        for item in map_uav_run_to_markup_refs(result.run).refs
        if item.evidence_kind == "detection"
    )
    decision = UavReviewDecision(
        decision_id="review-rollback",
        run_id=ref.run_id,
        artifact_ref="artifacts/detections.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id="uav",
        type_id=ref.type_id,
        decision="accepted",
    )
    patch = promote_uav_markup_ref_to_canonical_markup(
        ref,
        decision,
        target_ref="uav_rollback_target",
    ).to_project_patch()

    class _Canvas(_CanonicalApplyCanvas):
        def __init__(self):
            self.elements_cache = {}

        def add_element(self, element):
            self.elements_cache[element.id] = element

        def refresh_elements_from_graph_manager(self):
            raise RuntimeError("refresh failed")

    panel = SimpleNamespace(
        canvas_controller=_Canvas(),
        uav_cv_markup_promotion_patch=patch,
        uav_cv_review_decision=decision.to_dict(),
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace._validate_uav_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )

    with pytest.raises(RuntimeError, match="refresh failed"):
        apply_uav_cv_markup_promotion_patch(panel)

    assert panel.canvas_controller.elements_cache == {}
    assert panel.uav_cv_markup_promotion_patch == patch


def test_uav_store_builds_markup_promotion_patch_after_accepted_review(tmp_path):
    result = _run(run_id="run_markup_store_promote")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_markup_promote")
    stored = store.persist(result)
    markup_payload = json.loads((store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8"))
    markup_ref = next(
        item for item in markup_payload["refs"] if item["evidence_kind"] == "detection"
    )

    with pytest.raises(ValueError, match="requires an accepted review decision"):
        store.build_markup_promotion_patch(
            run_id="run_markup_store_promote",
            markup_candidate_id=markup_ref["markup_candidate_id"],
        )

    store.append_review_decision(
        UavReviewDecision(
            decision_id="review_store_promote",
            run_id="run_markup_store_promote",
            artifact_ref=markup_ref["source_artifact_ref"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
            notes="Promote this region.",
        )
    )

    patch = store.build_markup_promotion_patch(
        run_id="run_markup_store_promote",
        markup_candidate_id=markup_ref["markup_candidate_id"],
        target_ref="vehicle_promoted",
    )

    assert patch["schema_version"] == "uav-markup-promotion.v2"
    assert patch["markup_refs_ref"] == "runs/run_markup_store_promote/artifacts/markup_refs.json"
    assert patch["element_id"] == "vehicle_promoted"
    assert patch["markup_candidate_id"] == markup_ref["markup_candidate_id"]
    assert patch["decision_id"] == "review_store_promote"
    target = patch["operations"][0]["payload"]
    assert target["id"] == "vehicle_promoted"
    assert target["description_human"] == "Promote this region."
    assert target["type_catalog_id"] == "uav"
    assert target["properties"]["markup_refs_ref"] == patch["markup_refs_ref"]
    assert target["properties"]["mode_package_ref"] == patch["markup_refs_ref"]


def test_uav_workspace_prepares_promotion_from_persisted_store(monkeypatch, tmp_path):
    class _Canvas(_CanonicalApplyCanvas):
        def __init__(self):
            self.elements_cache = {}

        def add_element(self, element):
            self.elements_cache[element.id] = element

    result = _run(run_id="run_markup_workspace_persisted_promote")
    store = UavCvRunStore.at(
        tmp_path / "uav_cv",
        session_id="session_workspace_persisted",
    )
    stored = store.persist(result)
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    markup_ref = next(
        item for item in markup_payload["refs"] if item["evidence_kind"] == "detection"
    )
    store.append_review_decision(
        UavReviewDecision(
            decision_id="review_workspace_persisted",
            run_id="run_markup_workspace_persisted_promote",
            run_ref=stored.run_ref,
            artifact_ref=markup_ref["source_artifact_ref"],
            target_ref=markup_ref["markup_candidate_id"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
            notes="Promote persisted UAV region.",
        )
    )
    panel = SimpleNamespace(
        uav_cv_store_root=tmp_path / "uav_cv",
        uav_cv_session_id="session_workspace_persisted",
        canvas_controller=_Canvas(),
    )

    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace._validate_uav_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )

    patch = prepare_uav_cv_markup_promotion_patch(panel)

    assert patch["markup_refs_ref"] == stored.markup_refs_ref
    assert patch["markup_candidate_id"] == markup_ref["markup_candidate_id"]
    assert patch["decision_id"] == "review_workspace_persisted"
    target = patch["operations"][0]["payload"]
    assert target["description_human"] == "Promote persisted UAV region."
    assert target["properties"]["mode_package_ref"] == stored.markup_refs_ref
    assert panel.uav_cv_markup_refs_ref == stored.markup_refs_ref
    assert panel.uav_cv_review_decision["decision"] == "accepted"

    result = apply_uav_cv_markup_promotion_patch(panel)

    assert result["applied"] is True
    assert result["element_id"] == patch["element_id"]
    assert result["apply_preview"]["state"] == "ready"
    assert result["apply_preview"]["diff"]["create_elements"][0]["id"] == (
        patch["element_id"]
    )
    assert panel.uav_cv_markup_promotion_patch is None
    snapshot = uav_workspace_snapshot(panel)
    assert snapshot["promotion_patch"]["apply_preview"]["source"] == "embedded"
    assert snapshot["promotion_patch"]["apply_preview"]["create_elements"] == 1
    element = panel.canvas_controller.elements_cache[patch["element_id"]]
    assert element.type_catalog_id == "uav"
    assert element.type_id == target["type_id"]
    assert element.description_human == "Promote persisted UAV region."
    assert element.properties["markup_candidate_id"] == markup_ref["markup_candidate_id"]
    assert element.properties["markup_refs_ref"] == stored.markup_refs_ref
    assert element.properties["mode_package_ref"] == stored.markup_refs_ref
    assert element.properties["review"]["decision_id"] == "review_workspace_persisted"
    assert element.properties["review"]["decision"] == "accepted"
