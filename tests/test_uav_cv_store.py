import hashlib
import json

import numpy as np
import pytest

from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.review import UavReviewDecision
from screen_selector.cv.uav.domain.sources import UavFrameInput, UavInputBundle, UavSourceBundle
from screen_selector.cv.uav.execution.runner import (
    UavCvPlanRunner,
    UavCvPlanRunnerConfig,
)
from screen_selector.cv.uav.store import UavCvRunStore


@pytest.fixture(autouse=True)
def _enable_uav_dev_export_steps(monkeypatch):
    monkeypatch.setenv("SCREPH_UAV_ENABLE_DEV_EXPORT_STEPS", "1")


def _image_with_blob() -> np.ndarray:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[18:34, 22:46] = 255
    return image


def _plan() -> UavCvPlan:
    return UavCvPlan(
        plan_id="uav_store_plan",
        mission_id="mission_store",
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
                action_id="action_geojson",
                action_type="detect_and_project",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10},
                    ),
                    UavActionStep(id="track", step_type="track_objects"),
                    UavActionStep(id="geo", step_type="georeference_frame"),
                    UavActionStep(id="project", step_type="project_to_ground"),
                    UavActionStep(id="export", step_type="export_geojson"),
                ),
            ),
        ),
    )


def _terminal_export_plan(step_type: str, params: dict) -> UavCvPlan:
    return UavCvPlan(
        plan_id=f"uav_store_{step_type}_plan",
        mission_id="mission_store",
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
                action_id=f"action_{step_type}",
                action_type="detect_project_export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10},
                    ),
                    UavActionStep(id="track", step_type="track_objects"),
                    UavActionStep(id="geo", step_type="georeference_frame"),
                    UavActionStep(id="project", step_type="project_to_ground"),
                    UavActionStep(
                        id="quality",
                        step_type="quality_check",
                        params={"blur_min": 0.0, "mean_min": 0.0, "mean_max": 255.0},
                    ),
                    UavActionStep(id="export", step_type=step_type, params=params),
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


def _run_terminal_export(*, run_id: str, step_type: str, params: dict):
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
        _terminal_export_plan(step_type, params),
        inputs,
        run_id=run_id,
    )


def _segment_run(*, run_id: str):
    inputs = UavInputBundle.from_frames(
        {"frame_1": _image_with_blob()},
        timestamps_ms={"frame_1": 1200.0},
    )
    plan = UavCvPlan(
        plan_id="uav_store_segment_plan",
        mission_id="mission_store",
        source_bundle=UavSourceBundle(
            source_id="uav_source",
            source_kind="image_file",
            media_refs=("frame_1",),
        ),
        actions=(
            UavMissionAction(
                action_id="action_segments",
                action_type="segment",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="segments",
                        step_type="segment_regions",
                        params={"threshold": 100, "min_area": 10},
                    ),
                ),
            ),
        ),
    )
    return UavCvPlanRunner().run_plan(plan, inputs, run_id=run_id)


def _sequence_run(*, run_id: str):
    first = _image_with_blob()
    second = first.copy()
    second[36:48, 50:70] = 180
    inputs = UavInputBundle(
        {
            "frame_1": UavFrameInput(
                source_ref="frame_1",
                image=first,
                frame_id="frame_1",
                frame_index=0,
                timestamp_ms=1000.0,
            ),
            "frame_2": UavFrameInput(
                source_ref="frame_2",
                image=second,
                frame_id="frame_2",
                frame_index=1,
                timestamp_ms=1250.0,
            ),
        }
    )
    plan = UavCvPlan(
        plan_id="uav_sequence_store_plan",
        mission_id="mission_store",
        source_bundle=UavSourceBundle(
            source_id="uav_sequence",
            source_kind="frame_sequence",
            media_refs=("frame_1", "frame_2"),
            frame_index_ref="inline:frame_index",
        ),
        actions=(
            UavMissionAction(
                action_id="action_similarity",
                action_type="quality_similarity",
                source_ref="frame_2",
                steps=(
                    UavActionStep(id="sample", step_type="sample_video_frames"),
                    UavActionStep(
                        id="similarity",
                        step_type="compute_frame_similarity",
                        params={"neighbor": "previous"},
                    ),
                ),
            ),
        ),
    )
    return UavCvPlanRunner().run_plan(plan, inputs, run_id=run_id)


def _geojson_artifact_ref(run_payload: dict) -> str:
    return run_payload["outputs"]["action_geojson"]["artifacts"][
        "geojson_observations"
    ]["path"]


def test_uav_store_writes_manifest_trace_report_and_materialized_geojson(tmp_path):
    result = _run(run_id="run_store")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_1")

    stored = store.persist(result)

    manifest = json.loads(store.layout.manifest_path.read_text(encoding="utf-8"))
    report = json.loads((store.layout.root / stored.report_ref).read_text(encoding="utf-8"))
    run_payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    geojson_ref = _geojson_artifact_ref(run_payload)

    assert manifest["schema_version"] == "uav-cv-session.v1"
    assert manifest["cv_mode"] == "uav"
    assert manifest["source"]["refs"] == ["frame_1"]
    assert manifest["plans"] == [stored.plan_ref]
    assert manifest["runs"] == [stored.run_ref]
    assert report["report_role"] == "uav_cv_report"
    assert report["summary"]["detections"] == 1
    assert report["summary"]["geo_observations"] == 1
    assert run_payload["artifact_refs"]["trace"] == "trace.json"
    assert (store.layout.root / stored.trace_ref).exists()
    assert (run_root / geojson_ref).exists()


def test_uav_store_persists_sequence_context_without_image_payloads(tmp_path):
    result = _sequence_run(run_id="run_sequence_context")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_sequence_context")

    stored = store.persist(result)

    run_text = (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    run_payload = json.loads(run_text)
    uav = run_payload["outputs"]["action_similarity"]["data"]["uav"]
    sequence_context = uav["sequence_context"]
    similarity = uav["frame_similarity"][0]

    assert sequence_context["frame_count"] == 2
    assert sequence_context["previous"]["frame"]["frame_id"] == "frame_1"
    assert similarity["metrics"]["mean_absdiff"] > 0.0
    assert "array(" not in run_text
    assert "dtype=" not in run_text


def test_uav_store_persists_segment_regions_evidence(tmp_path):
    result = _segment_run(run_id="run_segments")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_segments")

    stored = store.persist(result)

    run_payload = json.loads((store.layout.root / stored.run_ref).read_text(encoding="utf-8"))
    report = json.loads((store.layout.root / stored.report_ref).read_text(encoding="utf-8"))
    run_root = (store.layout.root / stored.run_ref).parent
    segments_ref = run_payload["artifact_refs"]["segments"]
    rows = [
        json.loads(line)
        for line in (run_root / segments_ref).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert segments_ref == "artifacts/segments.jsonl"
    assert rows[0]["segment_id"] == "seg_000001"
    assert rows[0]["action_id"] == "action_segments"
    assert report["summary"]["segments"] == 1
    assert report["segments_ref"] == "artifacts/segments.jsonl"
    assert report["segments"][0]["segment_id"] == "seg_000001"


def test_uav_store_export_manifest_requires_accepted_review(tmp_path):
    result = _run(run_id="run_reviewed")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_reviewed")
    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    artifact_ref = _geojson_artifact_ref(run_payload)

    with pytest.raises(ValueError, match="review_required"):
        store.write_export_manifest(
            run_id="run_reviewed",
            artifact_keys=("geojson_observations",),
            require_review=True,
        )

    accepted = store.append_review_decision(
        UavReviewDecision(
            decision_id="review_000001",
            run_id="run_reviewed",
            artifact_ref=artifact_ref,
            target_ref="geo_obs_000001",
            decision="accepted",
        )
    )
    export_ref = store.write_export_manifest(
        run_id="run_reviewed",
        artifact_keys=("geojson_observations",),
        require_review=True,
    )
    export = store.read_export_manifest()

    assert export_ref == "exports/export_manifest.json"
    assert accepted.run_ref == "runs/run_reviewed/run.json"
    assert export.review_required is True
    assert export.review_decision_refs == ("review/decisions.jsonl#review_000001",)
    exported_artifact = export.artifacts[0]
    artifact_path = (store.layout.root / stored.run_ref).parent / artifact_ref
    assert exported_artifact["artifact_ref"] == artifact_ref
    assert exported_artifact["sha256"] == hashlib.sha256(
        artifact_path.read_bytes()
    ).hexdigest()
    assert exported_artifact["size_bytes"] == artifact_path.stat().st_size
    assert export.training_performed_by_screph is False


def test_uav_store_export_manifest_cannot_downgrade_artifact_review_policy(tmp_path):
    result = _run(run_id="run_review_policy")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_review_policy")
    store.persist(result)
    run_payload = store.list_runs()[0]
    artifact_ref = _geojson_artifact_ref(run_payload)

    with pytest.raises(ValueError, match="cannot disable review"):
        store.write_export_manifest(
            run_id="run_review_policy",
            artifact_keys=("geojson_observations",),
            require_review=False,
        )

    store.append_review_decision(
        UavReviewDecision(
            decision_id="review_policy_000001",
            run_id="run_review_policy",
            artifact_ref=artifact_ref,
            target_ref="geo_obs_000001",
            decision="accepted",
        )
    )

    store.write_export_manifest(
        run_id="run_review_policy",
        artifact_keys=("geojson_observations",),
        require_review=True,
    )
    export = store.read_export_manifest()

    assert export.review_required is True
    assert export.review_decision_refs == ("review/decisions.jsonl#review_policy_000001",)
    assert export.artifacts[0]["review_required"] is True


def test_uav_store_writes_unreviewed_collection_manifest_with_artifact_integrity(tmp_path):
    result = _run(run_id="run_collection_unreviewed")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_collection_unreviewed")
    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    artifact_ref = _geojson_artifact_ref(run_payload)
    artifact_path = (store.layout.root / stored.run_ref).parent / artifact_ref

    collection_ref = store.write_collection_manifest(
        run_id="run_collection_unreviewed",
        label_trust="unreviewed",
        artifact_keys=("geojson_observations",),
        metadata={"purpose": "future_ml_collection"},
    )
    collection = store.read_collection_manifest()
    sample = collection.samples[0]

    assert collection_ref == "collection/collection_manifest.json"
    assert collection.training_performed_by_screph is False
    assert collection.metadata["purpose"] == "future_ml_collection"
    assert sample["label_trust"] == "unreviewed"
    assert sample["usable_for_ml"] is False
    assert sample["training_performed_by_screph"] is False
    assert sample["report_ref"] == "runs/run_collection_unreviewed/artifacts/report.json"
    assert sample["review_decision_refs"] == []
    assert sample["artifacts"][0]["artifact_key"] == "geojson_observations"
    assert sample["artifacts"][0]["artifact_ref"] == artifact_ref
    assert sample["artifacts"][0]["sha256"] == hashlib.sha256(
        artifact_path.read_bytes()
    ).hexdigest()
    assert sample["artifacts"][0]["size_bytes"] == artifact_path.stat().st_size


def test_uav_store_collection_manifest_requires_review_for_reviewed_labels(tmp_path):
    result = _run(run_id="run_collection_reviewed")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_collection_reviewed")
    store.persist(result)
    run_payload = store.list_runs()[0]
    artifact_ref = _geojson_artifact_ref(run_payload)

    with pytest.raises(ValueError, match="review_required"):
        store.write_collection_manifest(
            run_id="run_collection_reviewed",
            label_trust="reviewed",
            artifact_keys=("geojson_observations",),
        )

    store.append_review_decision(
        UavReviewDecision(
            decision_id="review_collection_000001",
            run_id="run_collection_reviewed",
            artifact_ref=artifact_ref,
            target_ref="geo_obs_000001",
            decision="accepted",
        )
    )

    store.write_collection_manifest(
        run_id="run_collection_reviewed",
        label_trust="reviewed",
        artifact_keys=("geojson_observations",),
    )
    collection = store.read_collection_manifest()
    sample = collection.samples[0]

    assert sample["label_trust"] == "reviewed"
    assert sample["usable_for_ml"] is True
    assert sample["review_decision_refs"] == ["review/decisions.jsonl#review_collection_000001"]


@pytest.mark.parametrize(
    ("step_type", "params", "artifact_key", "suffix", "marker"),
    (
        (
            "export_kml",
            {"artifact_key": "kml_observations", "review_required": False},
            "kml_observations",
            ".kml",
            "<kml",
        ),
        (
            "export_csv_tables",
            {"artifact_prefix": "store", "review_required": False},
            "store_detections_csv",
            ".csv",
            "det_000001",
        ),
        (
            "export_run_manifest",
            {"artifact_key": "run_manifest", "review_required": False},
            "run_manifest",
            ".json",
            "uav-terminal-run-manifest.v1",
        ),
        (
            "export_quality_report",
            {"artifact_key": "quality_report", "review_required": False},
            "quality_report",
            ".json",
            "uav-quality-report.v1",
        ),
        (
            "export_coco_dataset",
            {
                "artifact_key": "coco_dataset",
                "label_trust": "unreviewed",
                "review_required": False,
            },
            "coco_dataset",
            ".json",
            "uav-coco-dataset-export.v1",
        ),
        (
            "export_motchallenge_tracks",
            {
                "artifact_key": "motchallenge_tracks",
                "label_trust": "unreviewed",
                "review_required": False,
            },
            "motchallenge_tracks",
            ".txt",
            "1,1,22.0,18.0,24.0,16.0,1.0,-1,-1,-1",
        ),
        (
            "export_visdrone_det",
            {
                "artifact_key": "visdrone_det",
                "label_trust": "unreviewed",
                "review_required": False,
            },
            "visdrone_det",
            ".txt",
            "22.0,18.0,24.0,16.0,1.0,11,-1,-1",
        ),
        (
            "export_visdrone_mot",
            {
                "artifact_key": "visdrone_mot",
                "label_trust": "unreviewed",
                "review_required": False,
            },
            "visdrone_mot",
            ".txt",
            "1,1,22.0,18.0,24.0,16.0,1.0,11,-1,-1",
        ),
        (
            "export_terminal_report",
            {"artifact_key": "terminal_report", "review_required": False},
            "terminal_report",
            ".json",
            "uav-terminal-report.v1",
        ),
    ),
)
def test_uav_store_materializes_terminal_export_artifacts_and_manifest(
    tmp_path,
    step_type,
    params,
    artifact_key,
    suffix,
    marker,
):
    result = _run_terminal_export(
        run_id=f"run_store_{step_type}",
        step_type=step_type,
        params=params,
    )
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id=f"session_{step_type}")
    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    artifact = run_payload["outputs"][f"action_{step_type}"]["artifacts"][artifact_key]
    artifact_ref = artifact["path"]
    artifact_path = (store.layout.root / stored.run_ref).parent / artifact_ref

    export_ref = store.write_export_manifest(
        run_id=f"run_store_{step_type}",
        artifact_keys=(artifact_key,),
        require_review=False,
    )
    export = store.read_export_manifest()

    assert artifact_ref.endswith(suffix)
    assert marker in artifact_path.read_text(encoding="utf-8")
    assert export_ref == "exports/export_manifest.json"
    assert export.artifacts[0]["artifact_key"] == artifact_key
    assert export.artifacts[0]["sha256"] == hashlib.sha256(
        artifact_path.read_bytes()
    ).hexdigest()
    assert export.artifacts[0]["size_bytes"] == artifact_path.stat().st_size


def test_uav_store_rejects_review_when_run_ref_does_not_match_run_id(tmp_path):
    first_result = _run(run_id="run_review_first")
    second_result = _run(run_id="run_review_second")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_mismatch")
    first_stored = store.persist(first_result)
    second_stored = store.persist(second_result)
    first_payload = json.loads((store.layout.root / first_stored.run_ref).read_text(encoding="utf-8"))
    artifact_ref = _geojson_artifact_ref(first_payload)

    with pytest.raises(ValueError, match="run_ref does not match"):
        store.append_review_decision(
            UavReviewDecision(
                decision_id="review_mismatch",
                run_id="run_review_first",
                run_ref=second_stored.run_ref,
                artifact_ref=artifact_ref,
                target_ref="geo_obs_000001",
                decision="accepted",
            )
        )


def test_uav_store_rejects_review_for_unknown_artifact(tmp_path):
    result = _run(run_id="run_unknown_artifact")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_unknown")
    store.persist(result)

    with pytest.raises(ValueError, match="artifact_ref"):
        store.append_review_decision(
            UavReviewDecision(
                decision_id="review_bad",
                run_id="run_unknown_artifact",
                artifact_ref="artifacts/not_from_this_run.geojson",
                target_ref="geo_obs_000001",
                decision="accepted",
            )
        )
