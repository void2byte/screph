import json

import numpy as np
import pytest

from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.sources import UavInputBundle, UavSourceBundle
from screen_selector.cv.uav.domain.telemetry import UavTelemetryBundle, UavTelemetrySample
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
        plan_id="uav_run_manifest_plan",
        mission_id="mission_manifest",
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
                action_id="action_uav",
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
                    UavActionStep(
                        id="export",
                        step_type="export_geojson",
                        params={
                            "artifact_key": "geojson_observations",
                            "review_required": False,
                        },
                    ),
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


def _telemetry_bundle() -> UavTelemetryBundle:
    return UavTelemetryBundle(
        telemetry_id="telemetry_manifest",
        samples=(
            UavTelemetrySample(
                timestamp_ms=1000.0,
                lat=50.0,
                lon=10.0,
                altitude_m=120.0,
                roll_deg=0.0,
                pitch_deg=0.0,
                yaw_deg=0.0,
            ),
            UavTelemetrySample(
                timestamp_ms=2500.0,
                lat=50.001,
                lon=10.001,
                altitude_m=121.0,
                roll_deg=0.0,
                pitch_deg=0.0,
                yaw_deg=1.0,
            ),
        ),
    )


def _run_with_bad_telemetry_sync(*, run_id: str):
    inputs = UavInputBundle.from_frames(
        {"frame_1": _image_with_blob()},
        timestamps_ms={"frame_1": 5000.0},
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
        telemetry=_telemetry_bundle(),
    )


def _jsonl_rows(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_uav_store_persists_run_manifest_artifacts(tmp_path):
    result = _run(run_id="run_manifest_artifacts")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_manifest")

    stored = store.persist(result)

    run_payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    artifact_refs = run_payload["artifact_refs"]

    frame_index_rows = _jsonl_rows(run_root / artifact_refs["frame_index"])
    source_inputs_rows = _jsonl_rows(run_root / artifact_refs["source_inputs"])
    source_bundle_payload = json.loads(
        (run_root / artifact_refs["source_bundle"]).read_text(encoding="utf-8")
    )
    detections_rows = _jsonl_rows(run_root / artifact_refs["detections"])
    segments_rows = _jsonl_rows(run_root / artifact_refs["segments"])
    tracks_rows = _jsonl_rows(run_root / artifact_refs["tracks"])
    changes_rows = _jsonl_rows(run_root / artifact_refs["changes"])
    geo_rows = _jsonl_rows(run_root / artifact_refs["geo_observations"])
    quality_rows = _jsonl_rows(run_root / artifact_refs["quality_metrics"])
    trace_payload = json.loads((run_root / artifact_refs["trace"]).read_text(encoding="utf-8"))
    report_payload = json.loads((run_root / artifact_refs["report"]).read_text(encoding="utf-8"))

    assert artifact_refs == {
        "trace": "trace.json",
        "diagnostics": "diagnostics.jsonl",
        "source_bundle": "../../sources/uav_source.json",
        "source_inputs": "../../inputs/run_manifest_artifacts_source_inputs.jsonl",
        "telemetry": "../../telemetry/run_manifest_artifacts_telemetry.json",
        "calibration": "../../calibration/run_manifest_artifacts_calibration.json",
        "report": "artifacts/report.json",
        "frame_index": "frame_index.jsonl",
        "detections": "artifacts/detections.jsonl",
        "segments": "artifacts/segments.jsonl",
        "tracks": "artifacts/tracks.jsonl",
        "changes": "artifacts/changes.jsonl",
        "geo_observations": "artifacts/geo_observations.jsonl",
        "quality_metrics": "artifacts/quality_metrics.jsonl",
        "markup_refs": "artifacts/markup_refs.json",
    }
    assert frame_index_rows == run_payload["inputs"]
    assert source_inputs_rows == run_payload["inputs"]
    assert source_bundle_payload == result.plan.source_bundle.to_dict()
    assert report_payload["source_bundle_ref"] == artifact_refs["source_bundle"]
    assert report_payload["source_inputs_ref"] == artifact_refs["source_inputs"]
    assert run_payload["started_at"]
    assert run_payload["finished_at"]
    assert trace_payload["run_id"] == "run_manifest_artifacts"
    assert trace_payload["plan_id"] == "uav_run_manifest_plan"
    assert trace_payload["plan_ref"] == run_payload["plan_ref"]
    assert trace_payload["status"] == run_payload["status"]
    assert trace_payload["started_at"] == run_payload["started_at"]
    assert trace_payload["finished_at"] == run_payload["finished_at"]
    assert len(detections_rows) == 1
    assert detections_rows[0]["detection_id"] == "det_000001"
    assert segments_rows == []
    assert report_payload["summary"] == {
        "detections": 1,
        "segments": 0,
        "tracks": 1,
        "geo_observations": 1,
        "quality_rows": 1,
        "quality_failed": 0,
        "quality_codes": ["quality_check"],
    }
    assert report_payload["segments_ref"] == artifact_refs["segments"]
    assert report_payload["changes_ref"] == artifact_refs["changes"]
    assert report_payload["markup_refs_ref"] == artifact_refs["markup_refs"]
    assert len(tracks_rows) == 1
    assert tracks_rows[0]["track_id"] == "track_000001"
    assert changes_rows == []
    assert len(geo_rows) == 1
    assert geo_rows[0]["observation_id"] == "geo_obs_000001"
    assert len(quality_rows) == 1
    assert quality_rows[0]["passed"] is True
    assert (run_root / artifact_refs["trace"]).exists()
    assert (run_root / artifact_refs["diagnostics"]).exists()
    assert (run_root / artifact_refs["report"]).exists()


def test_uav_store_persists_preflight_contract_diagnostics_in_report(tmp_path):
    result = _run_with_bad_telemetry_sync(run_id="run_manifest_bad_sync")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_bad_sync")

    stored = store.persist(result)

    run_payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    artifact_refs = run_payload["artifact_refs"]
    diagnostics_rows = _jsonl_rows(run_root / artifact_refs["diagnostics"])
    report_payload = json.loads((run_root / artifact_refs["report"]).read_text(encoding="utf-8"))

    assert result.run.status == "failed"
    assert run_payload["status"] == "failed"
    assert diagnostics_rows[0]["code"] == "telemetry_sync_invalid"
    assert diagnostics_rows[0]["run_id"] == "run_manifest_bad_sync"
    assert report_payload["diagnostics"][0]["code"] == "telemetry_sync_invalid"
    assert report_payload["summary"] == {
        "detections": 0,
        "segments": 0,
        "tracks": 0,
        "geo_observations": 0,
        "quality_rows": 0,
        "quality_failed": 0,
        "quality_codes": [],
    }
