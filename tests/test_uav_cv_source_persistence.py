import json

import numpy as np
import pytest

from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.sources import (
    UavFrameInput,
    UavInputBundle,
    UavSourceBundle,
)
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


def _jsonl_rows(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _plan() -> UavCvPlan:
    return UavCvPlan(
        plan_id="uav_source_persistence_plan",
        mission_id="mission_source_persistence",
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
                action_type="detect_track",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10},
                    ),
                    UavActionStep(id="track", step_type="track_objects"),
                    UavActionStep(id="project", step_type="project_to_ground"),
                    UavActionStep(
                        id="export",
                        step_type="export_geojson",
                        params={"artifact_key": "geojson_observations"},
                    ),
                ),
            ),
        ),
    )


def _run(*, run_id: str):
    inputs = UavInputBundle(
        {
            "frame_1": UavFrameInput(
                source_ref="frame_1",
                image=_image_with_blob(),
                frame_id="frame_1",
                frame_index=0,
                timestamp_ms=1200.0,
                telemetry={
                    "timestamp_ms": 1200.0,
                    "position": {"lat": 50.0, "lon": 10.0, "alt_m": 120.0},
                    "attitude": {"roll_deg": 0.0, "pitch_deg": -3.0, "yaw_deg": 45.0},
                },
                calibration={
                    "calibration_id": "camera_1",
                    "camera_model": "opencv_pinhole",
                    "image_size": {"width": 96, "height": 64},
                    "intrinsics": {"fx": 80.0, "fy": 80.0, "cx": 48.0, "cy": 32.0},
                },
                geo_transform={
                    "origin_lon": 10.0,
                    "origin_lat": 50.0,
                    "lon_per_px": 0.001,
                    "lat_per_px": -0.001,
                },
            ),
        }
    )
    return UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _plan(),
        inputs,
        run_id=run_id,
    )


def test_uav_cv_run_store_persists_source_bundle_and_source_inputs_artifacts(tmp_path):
    result = _run(run_id="run_source_persistence")
    store = UavCvRunStore.at(tmp_path / "uav_cv", session_id="session_source_persistence")

    stored = store.persist(result)

    run_payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    manifest_payload = json.loads(store.layout.manifest_path.read_text(encoding="utf-8"))
    artifact_refs = run_payload["artifact_refs"]
    report_payload = json.loads((run_root / artifact_refs["report"]).read_text(encoding="utf-8"))
    source_bundle_payload = json.loads(
        (run_root / artifact_refs["source_bundle"]).read_text(encoding="utf-8")
    )
    source_inputs_rows = _jsonl_rows(run_root / artifact_refs["source_inputs"])
    telemetry_payload = json.loads(
        (run_root / artifact_refs["telemetry"]).read_text(encoding="utf-8")
    )
    calibration_payload = json.loads(
        (run_root / artifact_refs["calibration"]).read_text(encoding="utf-8")
    )

    assert artifact_refs["source_bundle"] == "../../sources/uav_source.json"
    assert artifact_refs["source_inputs"] == "../../inputs/run_source_persistence_source_inputs.jsonl"
    assert artifact_refs["telemetry"] == "../../telemetry/run_source_persistence_telemetry.json"
    assert artifact_refs["calibration"] == "../../calibration/run_source_persistence_calibration.json"
    assert manifest_payload["source"]["telemetry_ref"] == "telemetry/mission.json"
    assert manifest_payload["source"]["calibration_ref"] == "calibration/camera.json"
    assert (run_root / artifact_refs["source_bundle"]).exists()
    assert (run_root / artifact_refs["source_inputs"]).exists()
    assert (run_root / artifact_refs["telemetry"]).exists()
    assert (run_root / artifact_refs["calibration"]).exists()
    assert source_bundle_payload == result.plan.source_bundle.to_dict()
    assert source_inputs_rows == run_payload["inputs"]
    run_uav_payload = run_payload["outputs"]["action_uav"]["data"]["uav"]
    assert run_uav_payload["telemetry"]["attitude"]["yaw_deg"] == 45.0
    assert run_uav_payload["calibration"]["intrinsics"]["fx"] == 80.0
    assert telemetry_payload["source_bundle_telemetry_ref"] == "telemetry/mission.json"
    assert telemetry_payload["frames"][0]["source_ref"] == "frame_1"
    assert telemetry_payload["frames"][0]["telemetry"]["position"]["lat"] == 50.0
    assert calibration_payload["source_bundle_calibration_ref"] == "calibration/camera.json"
    assert calibration_payload["frames"][0]["calibration"]["calibration_id"] == "camera_1"
    assert report_payload["source_bundle_ref"] == artifact_refs["source_bundle"]
    assert report_payload["source_inputs_ref"] == artifact_refs["source_inputs"]
    assert report_payload["telemetry_ref"] == artifact_refs["telemetry"]
    assert report_payload["calibration_ref"] == artifact_refs["calibration"]
