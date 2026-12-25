import base64
import io
import json
from pathlib import Path

import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry
from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.sources import UavFrameInput, UavInputBundle, UavSourceBundle
from screen_selector.cv.uav.domain.telemetry import UavTelemetryBundle, UavTelemetrySample
from screen_selector.cv.uav.execution.runner import (
    UavCvPlanRunner,
    UavCvPlanRunnerConfig,
)
from screen_selector.cv.uav.planning.validator import (
    UAV_GEO_STEP_TYPES,
    UAV_SIDE_EFFECT_STEP_TYPES,
    UAV_TRACKING_STEP_TYPES,
    UavPlanValidationError,
    validate_uav_plan,
)
from screen_selector.cv.uav.steps import (
    UAV_GEO_REQUIRED_STEP_TYPES,
    UAV_STEP_GROUPS,
    UAV_TERMINAL_EXPORT_STEP_TYPES,
    UAV_TRACKING_REQUIRED_STEP_TYPES,
)
from screen_selector.cv.uav.steps.exports import (
    UavExportCogRasterStep,
    UavExportGeotiffRasterStep,
    UavExportMlAoiCatalogStep,
    UavExportStacLabelCatalogStep,
    UavExportStacStaticCatalogStep,
)
from screen_selector.cv.uav.steps.geospatial import UavProjectToGroundStep
from screen_selector.cv.uav.steps.preprocessing import UavStabilizeFramesStep


_REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _enable_uav_dev_export_steps(monkeypatch):
    monkeypatch.setenv("SCREPH_UAV_ENABLE_DEV_EXPORT_STEPS", "1")


def _step_types_from_module(module_name: str) -> set[str]:
    module = __import__(module_name, fromlist=["__all__"])
    step_types: set[str] = set()
    for name in getattr(module, "__all__", ()):
        value = getattr(module, name)
        step_type = str(getattr(value, "step_type", "") or "")
        if step_type:
            step_types.add(step_type)
    return step_types


def _python_files(*roots: str) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        files.extend((_REPO_ROOT / root).rglob("*.py"))
    return files


def _image_with_blob() -> np.ndarray:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[18:34, 22:46] = 255
    return image


def _source_bundle() -> UavSourceBundle:
    return UavSourceBundle(
        source_id="uav_source",
        source_kind="image_file",
        media_refs=("frame_1",),
        frame_index_ref="inputs/frame_index.json",
        telemetry_ref="telemetry/mission.json",
        calibration_ref="calibration/camera.json",
        geo_transform_ref="calibration/pixel_to_wgs84.json",
    )


def _sequence_source_bundle() -> UavSourceBundle:
    return UavSourceBundle(
        source_id="uav_sequence",
        source_kind="frame_sequence",
        media_refs=("frame_1", "frame_2"),
        frame_index_ref="inline:frame_index",
    )


def _geo_transform() -> dict[str, float]:
    return {
        "origin_lon": 10.0,
        "origin_lat": 50.0,
        "lon_per_px": 0.001,
        "lat_per_px": -0.001,
    }


def _geojson_plan() -> UavCvPlan:
    return UavCvPlan(
        plan_id="uav_plan",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_geojson",
                action_type="detect_and_project",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="sample", step_type="sample_video_frames"),
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10, "classes": "vehicle"},
                    ),
                    UavActionStep(id="track", step_type="track_objects"),
                    UavActionStep(id="geo", step_type="georeference_frame"),
                    UavActionStep(id="project", step_type="project_to_ground"),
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


def _terminal_export_plan(step_type: str, params: dict | None = None) -> UavCvPlan:
    return UavCvPlan(
        plan_id=f"uav_plan_{step_type}",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id=f"action_{step_type}",
                action_type="detect_project_export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="sample", step_type="sample_video_frames"),
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10, "classes": "vehicle"},
                    ),
                    UavActionStep(id="track", step_type="track_objects"),
                    UavActionStep(id="geo", step_type="georeference_frame"),
                    UavActionStep(id="project", step_type="project_to_ground"),
                    UavActionStep(
                        id="quality",
                        step_type="quality_check",
                        params={"blur_min": 0.0, "mean_min": 0.0, "mean_max": 255.0},
                    ),
                    UavActionStep(id="export", step_type=step_type, params=dict(params or {})),
                ),
            ),
        ),
    )


def _inputs() -> UavInputBundle:
    return UavInputBundle.from_frames(
        {"frame_1": _image_with_blob()},
        timestamps_ms={"frame_1": 1200.0},
        geo_transforms={"frame_1": _geo_transform()},
    )


def _inputs_with_frame_index() -> UavInputBundle:
    return UavInputBundle(
        {
            "frame_1": UavFrameInput(
                source_ref="frame_1",
                image=_image_with_blob(),
                frame_id="frame_1",
                frame_index=0,
                timestamp_ms=1200.0,
                geo_transform=_geo_transform(),
            )
        }
    )


def _telemetry_bundle() -> UavTelemetryBundle:
    return UavTelemetryBundle(
        telemetry_id="telemetry_1",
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


def _sequence_inputs() -> UavInputBundle:
    first = _image_with_blob()
    second = first.copy()
    second[36:48, 50:70] = 180
    return UavInputBundle(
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


def test_uav_registry_contains_deterministic_steps_and_excludes_general_mode():
    uav_defs = get_step_definitions_from_registry(cv_mode=AppMode.UAV)

    for group_name, step_types in UAV_STEP_GROUPS.items():
        missing = sorted(step_types.difference(uav_defs))
        assert missing == [], f"Missing UAV {group_name} steps: {missing}"
    for step_type in sorted(set().union(*UAV_STEP_GROUPS.values())):
        assert step_type in uav_defs
        assert get_method_by_step_type(step_type, cv_mode=AppMode.UAV) is not None
        assert get_method_by_step_type(step_type, cv_mode=AppMode.GENERAL) is None


def test_uav_step_group_modules_match_declared_step_groups():
    module_by_group = {
        "preprocessing": "screen_selector.cv.uav.steps.preprocessing",
        "quality_motion": "screen_selector.cv.uav.steps.quality_motion",
        "detection_tracking": "screen_selector.cv.uav.steps.detection_tracking",
        "geospatial": "screen_selector.cv.uav.steps.geospatial",
        "markup": "screen_selector.cv.uav.steps.markup",
        "terminal_exports": "screen_selector.cv.uav.steps.exports",
    }

    for group_name, module_name in module_by_group.items():
        actual = _step_types_from_module(module_name)
        expected = set(UAV_STEP_GROUPS[group_name])
        if group_name == "terminal_exports":
            actual.discard("emit_result")
        assert actual == expected


def test_uav_runtime_contract_sets_share_step_group_sources():
    assert UAV_SIDE_EFFECT_STEP_TYPES == set(UAV_TERMINAL_EXPORT_STEP_TYPES)
    assert UAV_TRACKING_STEP_TYPES == set(UAV_TRACKING_REQUIRED_STEP_TYPES)
    assert UAV_GEO_STEP_TYPES == set(UAV_GEO_REQUIRED_STEP_TYPES) - {"georeference_frame"}
    assert UAV_GEO_REQUIRED_STEP_TYPES.issuperset(UAV_STEP_GROUPS["geospatial"])
    assert {
        "export_geojson",
        "export_kml",
        "export_geotiff_raster",
        "export_cog_raster",
        "export_stac_static_catalog",
        "export_stac_label_catalog",
        "export_ml_aoi_catalog",
    }.issubset(UAV_GEO_REQUIRED_STEP_TYPES)


def test_uav_step_consumers_use_group_entrypoints_instead_of_methods_monolith():
    dotted_needle = "uav.steps." + "methods"
    path_needle = "uav/steps/" + "methods.py"
    allowed = {
        Path("screen_selector/cv/uav/steps/preprocessing.py"),
        Path("screen_selector/cv/uav/steps/quality_motion.py"),
        Path("screen_selector/cv/uav/steps/detection_tracking.py"),
        Path("screen_selector/cv/uav/steps/geospatial.py"),
        Path("screen_selector/cv/uav/steps/markup.py"),
        Path("screen_selector/cv/uav/steps/exports.py"),
    }
    offenders: list[str] = []
    for path in _python_files("screen_selector", "tests"):
        relative = path.relative_to(_REPO_ROOT)
        if relative in allowed or relative == Path(
            "screen_selector", "cv", "uav", "steps", "methods.py"
        ):
            continue
        text = path.read_text(encoding="utf-8")
        if dotted_needle in text or path_needle in text:
            offenders.append(relative.as_posix())

    assert offenders == []


def test_uav_validator_rejects_general_mode_plan():
    plan = UavCvPlan(
        plan_id="wrong_mode",
        cv_mode=AppMode.GENERAL,
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="detect",
                source_ref="frame_1",
                steps=(UavActionStep(id="detect", step_type="detect_objects"),),
            ),
        ),
    )

    with pytest.raises(UavPlanValidationError) as exc_info:
        validate_uav_plan(plan)

    assert exc_info.value.diagnostics[0].code == "uav_mode_mismatch"


def test_uav_validator_requires_explicit_geo_transform_for_geo_export():
    plan = UavCvPlan(
        plan_id="missing_geo",
        source_bundle=UavSourceBundle(source_id="source", telemetry_ref="t", calibration_ref="c"),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(UavActionStep(id="export", step_type="export_geojson"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    assert {item.code for item in diagnostics} == {
        "geo_transform_missing",
        "uav_step_dependency_missing",
    }


def test_uav_validator_accepts_pixel_to_geo_action_contract_for_geo_export():
    plan = UavCvPlan(
        plan_id="pixel_to_geo_contract",
        source_bundle=UavSourceBundle(source_id="source", telemetry_ref="t", calibration_ref="c"),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                params={"pixel_to_geo": {"origin_lon": 10.0, "origin_lat": 50.0}},
                steps=(UavActionStep(id="export", step_type="export_geojson"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    assert "geo_transform_missing" not in {item.code for item in diagnostics}


def test_uav_validator_allows_image_only_detection_and_blocks_geo_output_without_contract():
    image_only_source = UavSourceBundle(
        source_id="image_only_source",
        source_kind="image_file",
        media_refs=("frame_1",),
    )
    detect_plan = UavCvPlan(
        plan_id="image_only_detect",
        source_bundle=image_only_source,
        actions=(
            UavMissionAction(
                action_id="action_detect",
                action_type="detect",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10},
                    ),
                ),
            ),
        ),
    )
    geo_plan = UavCvPlan(
        plan_id="image_only_geo",
        source_bundle=image_only_source,
        actions=(
            UavMissionAction(
                action_id="action_geo",
                action_type="geo",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10},
                    ),
                    UavActionStep(id="project", step_type="project_to_ground"),
                ),
            ),
        ),
    )

    detect_diagnostics = validate_uav_plan(detect_plan, raise_on_error=False)
    geo_diagnostics = validate_uav_plan(geo_plan, raise_on_error=False)
    result = UavCvPlanRunner().run_plan(
        detect_plan,
        UavInputBundle.from_frames({"frame_1": _image_with_blob()}),
        run_id="run_image_only_detect",
    )

    assert detect_diagnostics == ()
    assert result.run.status == "completed"
    assert result.run.outputs["action_detect"]["data"]["uav"]["detections"]
    assert {
        "telemetry_missing",
        "camera_calibration_missing",
        "geo_transform_missing",
    }.issubset({item.code for item in geo_diagnostics})


def test_uav_validator_requires_detection_step_before_tracking():
    plan = UavCvPlan(
        plan_id="track_without_detections",
        source_bundle=UavSourceBundle(
            source_id="source",
            frame_index_ref="inputs/frame_index.json",
        ),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="track",
                source_ref="frame_1",
                steps=(UavActionStep(id="track", step_type="track_objects"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(plan, raise_on_error=False)

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "track_objects"
    assert dependency.details["required_prior_step_types"] == ["detect_objects"]
    assert dependency.details["accepted_preconditions"] == ["detections_available"]


def test_uav_validator_requires_detection_step_before_projection():
    plan = UavCvPlan(
        plan_id="project_without_detections",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="project",
                source_ref="frame_1",
                steps=(UavActionStep(id="project", step_type="project_to_ground"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(plan, raise_on_error=False)

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "project_to_ground"
    assert dependency.details["required_prior_step_types"] == ["detect_objects"]


def test_uav_validator_requires_projection_step_before_geojson_export():
    plan = UavCvPlan(
        plan_id="export_without_projection",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                    UavActionStep(id="export", step_type="export_geojson"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_geojson"
    assert dependency.details["required_prior_step_types"] == ["project_to_ground"]


def test_uav_validator_requires_projection_step_before_kml_export():
    plan = UavCvPlan(
        plan_id="kml_without_projection",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                    UavActionStep(id="export", step_type="export_kml"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_kml"
    assert dependency.details["required_prior_step_types"] == ["project_to_ground"]


def test_uav_validator_requires_segments_before_geotiff_raster_export():
    plan = UavCvPlan(
        plan_id="geotiff_without_segments",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="geo", step_type="georeference_frame"),
                    UavActionStep(id="export", step_type="export_geotiff_raster"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_geotiff_raster"
    assert dependency.details["required_prior_step_types"] == ["segment_regions"]


def test_uav_validator_requires_segments_before_cog_raster_export():
    plan = UavCvPlan(
        plan_id="cog_without_segments",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="geo", step_type="georeference_frame"),
                    UavActionStep(id="export", step_type="export_cog_raster"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_cog_raster"
    assert dependency.details["required_prior_step_types"] == ["segment_regions"]


def test_uav_validator_requires_projection_step_before_stac_static_catalog_export():
    plan = UavCvPlan(
        plan_id="stac_without_projection",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                    UavActionStep(id="export", step_type="export_stac_static_catalog"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_stac_static_catalog"
    assert dependency.details["required_prior_step_types"] == ["project_to_ground"]


def test_uav_validator_requires_projection_step_before_stac_label_catalog_export():
    plan = UavCvPlan(
        plan_id="stac_label_without_projection",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                    UavActionStep(id="export", step_type="export_stac_label_catalog"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_stac_label_catalog"
    assert dependency.details["required_prior_step_types"] == ["project_to_ground"]


def test_uav_validator_requires_projection_step_before_ml_aoi_catalog_export():
    plan = UavCvPlan(
        plan_id="ml_aoi_without_projection",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                    UavActionStep(id="export", step_type="export_ml_aoi_catalog"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_ml_aoi_catalog"
    assert dependency.details["required_prior_step_types"] == ["project_to_ground"]


def test_uav_validator_requires_detection_step_before_coco_export():
    plan = UavCvPlan(
        plan_id="coco_without_detections",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(UavActionStep(id="export", step_type="export_coco_dataset"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_coco_dataset"
    assert dependency.details["required_prior_step_types"] == ["detect_objects"]


def test_uav_validator_requires_detection_step_before_visdrone_det_export():
    plan = UavCvPlan(
        plan_id="visdrone_det_without_detections",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(UavActionStep(id="export", step_type="export_visdrone_det"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_visdrone_det"
    assert dependency.details["required_prior_step_types"] == ["detect_objects"]


def test_uav_validator_requires_detection_step_before_dota_obb_export():
    plan = UavCvPlan(
        plan_id="dota_obb_without_detections",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(UavActionStep(id="export", step_type="export_dota_obb"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_dota_obb"
    assert dependency.details["required_prior_step_types"] == ["detect_objects"]


def test_uav_validator_requires_track_step_before_motchallenge_export():
    plan = UavCvPlan(
        plan_id="mot_without_tracks",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                    UavActionStep(id="export", step_type="export_motchallenge_tracks"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_motchallenge_tracks"
    assert dependency.details["required_prior_step_types"] == ["track_objects"]


def test_uav_validator_requires_track_step_before_visdrone_mot_export():
    plan = UavCvPlan(
        plan_id="visdrone_mot_without_tracks",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                    UavActionStep(id="export", step_type="export_visdrone_mot"),
                ),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_visdrone_mot"
    assert dependency.details["required_prior_step_types"] == ["track_objects"]


def test_uav_validator_requires_quality_step_before_quality_report_export():
    plan = UavCvPlan(
        plan_id="quality_report_without_quality",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="export",
                source_ref="frame_1",
                steps=(UavActionStep(id="export", step_type="export_quality_report"),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == "export_quality_report"
    assert dependency.details["required_prior_step_types"] == ["quality_check"]


@pytest.mark.parametrize(
    ("step_type", "expected_prior"),
    (
        ("detect_outlier_frames", ["quality_check"]),
        ("compute_frame_similarity", ["sample_video_frames"]),
        ("detect_changes", ["sample_video_frames"]),
        ("filter_bad_frames", ["quality_check", "detect_outlier_frames"]),
        ("select_keyframes", ["quality_check", "filter_bad_frames"]),
    ),
)
def test_uav_validator_requires_quality_step_before_quality_workflow_steps(
    step_type,
    expected_prior,
):
    plan = UavCvPlan(
        plan_id=f"{step_type}_without_quality",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="quality",
                source_ref="frame_1",
                steps=(UavActionStep(id="quality_flow", step_type=step_type),),
            ),
        ),
    )

    diagnostics = validate_uav_plan(plan, raise_on_error=False)

    dependency = next(
        item for item in diagnostics if item.code == "uav_step_dependency_missing"
    )
    assert dependency.step_type == step_type
    assert dependency.details["required_prior_step_types"] == expected_prior


@pytest.mark.parametrize(
    "step_type",
    (
        *sorted(UAV_TERMINAL_EXPORT_STEP_TYPES),
    ),
)
def test_uav_validator_blocks_terminal_exports_without_explicit_side_effect_permission(
    step_type,
):
    plan = UavCvPlan(
        plan_id=f"{step_type}_side_effect_guard",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_export",
                action_type="export",
                source_ref="frame_1",
                preconditions=(
                    "detections_available",
                    "tracks_available",
                    "geo_observations_available",
                    "quality_available",
                ),
                steps=(UavActionStep(id="export", step_type=step_type),),
            ),
        ),
    )

    blocked = validate_uav_plan(plan, raise_on_error=False)
    allowed = validate_uav_plan(
        plan,
        allow_side_effect_steps=True,
        raise_on_error=False,
    )

    assert "side_effect_not_allowed" in {item.code for item in blocked}
    assert "side_effect_not_allowed" not in {item.code for item in allowed}


def test_uav_runner_extracts_roi_before_detection():
    plan = UavCvPlan(
        plan_id="uav_roi_preprocess",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_roi",
                action_type="preprocess_detect",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="roi",
                        step_type="uav_roi_extract",
                        params={"x": 20, "y": 15, "width": 32, "height": 24},
                    ),
                    UavActionStep(
                        id="detect",
                        step_type="detect_objects",
                        params={"threshold": 100, "min_area": 10, "classes": "vehicle"},
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner().run_plan(plan, _inputs(), run_id="run_roi")

    output = result.run.outputs["action_roi"]
    uav = output["data"]["uav"]
    detection = uav["detections"][0]
    assert result.run.status == "completed"
    assert uav["preprocessing"]["roi"]["source_shape"] == [64, 96]
    assert uav["preprocessing"]["roi"]["x"] == 20
    assert uav["preprocessing"]["roi"]["width"] == 32
    assert detection["bbox"] == {"x": 2.0, "y": 3.0, "width": 24.0, "height": 16.0}
    assert output["metrics"]["uav_roi_extract.uav.roi_extract.width"] == 32
    assert result.run.traces[0]["steps"][0]["changes_geometry"] is True


def test_uav_runner_normalizes_image_before_quality_check():
    plan = UavCvPlan(
        plan_id="uav_normalize_preprocess",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_normalize",
                action_type="preprocess_quality",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="normalize",
                        step_type="uav_normalize_image",
                        params={"method": "grayscale"},
                    ),
                    UavActionStep(
                        id="quality",
                        step_type="quality_check",
                        params={"blur_min": 0.0, "mean_min": 0.0, "mean_max": 255.0},
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner().run_plan(plan, _inputs(), run_id="run_normalize")

    output = result.run.outputs["action_normalize"]
    uav = output["data"]["uav"]
    normalization = uav["preprocessing"]["normalization"]
    assert result.run.status == "completed"
    assert normalization["method"] == "grayscale"
    assert normalization["input_shape"] == [64, 96, 3]
    assert normalization["output_shape"] == [64, 96]
    assert output["metrics"]["uav_normalize_image.uav.normalize_image.method"] == "grayscale"
    assert uav["quality"][0]["passed"] is True


def test_uav_validator_allows_segment_regions_without_prior_step():
    plan = UavCvPlan(
        plan_id="uav_segment_regions_no_dependency",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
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

    diagnostics = validate_uav_plan(plan, raise_on_error=False)

    assert "uav_step_dependency_missing" not in {item.code for item in diagnostics}


def test_uav_runner_segments_regions_from_threshold_mask():
    plan = UavCvPlan(
        plan_id="uav_segment_regions",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_segments",
                action_type="segment",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="segments",
                        step_type="segment_regions",
                        params={
                            "method": "threshold",
                            "threshold": 100,
                            "min_area": 10,
                            "max_regions": 10,
                            "approx_epsilon_px": 0.0,
                        },
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner().run_plan(plan, _inputs(), run_id="run_segments")

    output = result.run.outputs["action_segments"]
    uav = output["data"]["uav"]
    segment = uav["segments"][0]
    assert result.run.status == "completed"
    assert output["metrics"]["segment_regions.uav.segment_regions.count"] == 1
    assert segment["segment_id"] == "seg_000001"
    assert segment["bbox"] == {"x": 22.0, "y": 18.0, "width": 24.0, "height": 16.0}
    assert segment["area_px2"] > 0.0
    assert segment["polygon"]
    assert output["data"]["segments"][0]["segment_id"] == "seg_000001"


def test_uav_runner_executes_deterministic_geojson_plan():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _geojson_plan(),
        _inputs(),
        run_id="run_geojson",
    )

    run = result.run
    assert run.status == "completed"
    assert run.diagnostics == ()
    output = run.outputs["action_geojson"]
    uav = output["data"]["uav"]
    assert uav["detections"][0]["class_label"] == "vehicle"
    assert uav["tracks"][0]["detection_refs"] == ["det_000001"]
    coordinates = uav["geo_observations"][0]["geometry"]["coordinates"]
    assert coordinates[0] == pytest.approx(10.0335)
    assert coordinates[1] == pytest.approx(49.9745)
    artifact = output["artifacts"]["geojson_observations"]
    geojson = json.loads(artifact["content"])
    assert artifact["artifact_role"] == "uav_geojson"
    assert geojson["type"] == "FeatureCollection"
    assert geojson["features"][0]["properties"]["class_label"] == "vehicle"
    assert run.traces[0]["steps"][-1]["type"] == "export_geojson"


def test_uav_runner_exports_kml_terminal_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_kml",
            {"artifact_key": "kml_observations", "review_required": False},
        ),
        _inputs(),
        run_id="run_kml",
    )

    output = result.run.outputs["action_export_kml"]
    artifact = output["artifacts"]["kml_observations"]
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_kml"
    assert artifact["format"] == "kml"
    assert "<kml" in artifact["content"]
    assert "geo_obs_000001" in artifact["content"]


def test_uav_runner_exports_geotiff_raster_artifact():
    plan = UavCvPlan(
        plan_id="uav_plan_export_geotiff",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_export_geotiff_raster",
                action_type="segment_export",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="geo", step_type="georeference_frame"),
                    UavActionStep(
                        id="segments",
                        step_type="segment_regions",
                        params={
                            "method": "threshold",
                            "threshold": 100,
                            "min_area": 10,
                            "max_regions": 10,
                            "approx_epsilon_px": 0.0,
                        },
                    ),
                    UavActionStep(
                        id="export",
                        step_type="export_geotiff_raster",
                        params={"artifact_key": "geotiff_raster", "review_required": False},
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(plan, _inputs(), run_id="run_geotiff")

    output = result.run.outputs["action_export_geotiff_raster"]
    artifact = output["artifacts"]["geotiff_raster"]
    raw = base64.b64decode(artifact["content"])
    from PIL import Image

    with Image.open(io.BytesIO(raw)) as tiff:
        pixel_scale = tuple(tiff.tag_v2[33550])
        tiepoint = tuple(tiff.tag_v2[33922])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_geotiff_raster"
    assert artifact["dataset_format"] == "geotiff_raster"
    assert artifact["format"] == "tif"
    assert artifact["media_type"] == "image/tiff"
    assert artifact["encoding"] == "base64"
    assert raw[:4] in (b"II*\x00", b"MM\x00*")
    assert pixel_scale == pytest.approx((0.001, 0.001, 0.0))
    assert tiepoint == pytest.approx((0.0, 0.0, 0.0, 10.0, 50.0, 0.0))
    assert artifact["raster_summary"]["width"] == 96
    assert artifact["raster_summary"]["height"] == 64
    assert artifact["raster_summary"]["segment_count"] == 1
    assert artifact["raster_summary"]["crs"] == "EPSG:4326"
    assert artifact["training_performed_by_screph"] is False


def test_uav_runner_exports_stac_static_catalog_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_stac_static_catalog",
            {
                "artifact_key": "stac_catalog",
                "catalog_id": "mission-stac",
                "review_required": False,
            },
        ),
        _inputs(),
        run_id="run_stac",
    )

    output = result.run.outputs["action_export_stac_static_catalog"]
    artifact = output["artifacts"]["stac_catalog"]
    payload = json.loads(artifact["content"])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_stac_static_catalog"
    assert artifact["dataset_format"] == "stac_static_catalog"
    assert artifact["media_type"] == "application/json"
    assert artifact["item_count"] == 1
    assert payload["schema_version"] == "uav-stac-static-catalog-export.v1"
    assert payload["stac_version"] == "1.0.0"
    assert payload["catalog"]["id"] == "mission-stac"
    assert payload["collection"]["extent"]["spatial"]["bbox"][0] == pytest.approx(
        [10.0335, 49.9745, 10.0335, 49.9745]
    )
    assert payload["items"][0]["properties"]["class_label"] == "vehicle"
    assert payload["items"][0]["properties"]["screph:detection_id"] == "det_000001"
    assert payload["training_performed_by_screph"] is False


def test_uav_runner_exports_stac_label_catalog_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_stac_label_catalog",
            {
                "artifact_key": "stac_label_catalog",
                "catalog_id": "mission-labels",
                "label_trust": "unreviewed",
                "review_required": False,
            },
        ),
        _inputs(),
        run_id="run_stac_labels",
    )

    output = result.run.outputs["action_export_stac_label_catalog"]
    artifact = output["artifacts"]["stac_label_catalog"]
    payload = json.loads(artifact["content"])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_stac_label_catalog"
    assert artifact["dataset_format"] == "stac_label_catalog"
    assert artifact["label_trust"] == "unreviewed"
    assert artifact["item_count"] == 1
    assert artifact["label_asset_count"] == 2
    assert payload["schema_version"] == "uav-stac-label-catalog-export.v1"
    assert payload["catalog"]["id"] == "mission-labels"
    assert payload["items"][0]["assets"]["labels_coco"]["screph:dataset_format"] == "coco"
    assert payload["items"][0]["assets"]["labels_dota_obb"]["screph:dataset_format"] == "dota_obb"
    assert payload["label_assets"]["coco"]["annotations"][0]["screph_detection_id"] == "det_000001"
    assert payload["label_assets"]["dota_obb"]["row_count"] == 1
    assert payload["screph"]["label_asset_count"] == 2
    assert payload["training_performed_by_screph"] is False


def test_uav_runner_exports_ml_aoi_catalog_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_ml_aoi_catalog",
            {
                "artifact_key": "ml_aoi_catalog",
                "catalog_id": "mission-aoi",
                "train_ratio": 0.6,
                "validate_ratio": 0.2,
                "review_required": False,
            },
        ),
        _inputs(),
        run_id="run_ml_aoi",
    )

    output = result.run.outputs["action_export_ml_aoi_catalog"]
    artifact = output["artifacts"]["ml_aoi_catalog"]
    payload = json.loads(artifact["content"])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_ml_aoi_catalog"
    assert artifact["dataset_format"] == "ml_aoi_catalog"
    assert artifact["aoi_count"] == 1
    assert artifact["split_counts"] == {"train": 1, "validate": 0, "test": 0}
    assert payload["schema_version"] == "uav-ml-aoi-catalog-export.v1"
    assert payload["catalog_id"] == "mission-aoi"
    assert payload["split_ratios"] == {"train": 0.6, "validate": 0.2, "test": 0.2}
    assert payload["aois"][0]["detection_id"] == "det_000001"
    assert payload["aois"][0]["split"] == "train"
    assert payload["aois"][0]["class_label"] == "vehicle"
    assert payload["summary"]["class_counts"] == {"vehicle": 1}
    assert payload["training_performed_by_screph"] is False


def test_uav_runner_exports_csv_tables_terminal_artifacts():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_csv_tables",
            {"artifact_prefix": "mission", "review_required": False},
        ),
        _inputs(),
        run_id="run_csv",
    )

    output = result.run.outputs["action_export_csv_tables"]
    artifacts = output["artifacts"]
    assert result.run.status == "completed"
    assert {
        "mission_detections_csv",
        "mission_tracks_csv",
        "mission_geo_observations_csv",
        "mission_quality_metrics_csv",
    }.issubset(artifacts)
    assert artifacts["mission_detections_csv"]["media_type"] == "text/csv"
    assert "detection_id,frame_id" in artifacts["mission_detections_csv"]["content"]
    assert "det_000001" in artifacts["mission_detections_csv"]["content"]


def test_uav_runner_exports_run_manifest_terminal_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_run_manifest",
            {"artifact_key": "run_manifest", "review_required": False},
        ),
        _inputs(),
        run_id="run_manifest",
    )

    output = result.run.outputs["action_export_run_manifest"]
    artifact = output["artifacts"]["run_manifest"]
    manifest = json.loads(artifact["content"])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_run_manifest"
    assert manifest["schema_version"] == "uav-terminal-run-manifest.v1"
    assert manifest["run_id"] == "run_manifest"
    assert manifest["summary"]["detections"] == 1


def test_uav_runner_exports_terminal_report_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_terminal_report",
            {"artifact_key": "terminal_report", "review_required": False},
        ),
        _inputs(),
        run_id="run_report",
    )

    output = result.run.outputs["action_export_terminal_report"]
    artifact = output["artifacts"]["terminal_report"]
    report = json.loads(artifact["content"])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_terminal_report"
    assert report["schema_version"] == "uav-terminal-report.v1"
    assert report["summary"]["geo_observations"] == 1


def test_uav_runner_exports_quality_report_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_quality_report",
            {"artifact_key": "quality_report", "review_required": False},
        ),
        _inputs(),
        run_id="run_quality_report",
    )

    output = result.run.outputs["action_export_quality_report"]
    artifact = output["artifacts"]["quality_report"]
    report = json.loads(artifact["content"])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_quality_report"
    assert report["schema_version"] == "uav-quality-report.v1"
    assert report["summary"]["rows"] == 1
    assert report["summary"]["passed"] == 1
    assert report["quality_rows"][0]["frame_id"] == "frame_1"


def test_uav_runner_marks_quality_outliers_filters_and_keyframes():
    plan = UavCvPlan(
        plan_id="uav_quality_workflow",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_quality_workflow",
                action_type="quality_keyframes",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="quality",
                        step_type="quality_check",
                        params={"blur_min": 1000000.0, "mean_min": 0.0, "mean_max": 255.0},
                    ),
                    UavActionStep(
                        id="outliers",
                        step_type="detect_outlier_frames",
                        params={
                            "blur_min": 1000000.0,
                            "mean_min": 0.0,
                            "mean_max": 255.0,
                        },
                    ),
                    UavActionStep(id="filter", step_type="filter_bad_frames"),
                    UavActionStep(
                        id="keyframes",
                        step_type="select_keyframes",
                        params={"max_keyframes": 1},
                    ),
                    UavActionStep(
                        id="report",
                        step_type="export_quality_report",
                        params={"artifact_key": "quality_report", "review_required": False},
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        _inputs(),
        run_id="run_quality_workflow",
    )

    output = result.run.outputs["action_quality_workflow"]
    uav = output["data"]["uav"]
    report = json.loads(output["artifacts"]["quality_report"]["content"])

    assert result.run.status == "completed"
    assert uav["quality"][0]["passed"] is False
    assert uav["quality_outliers"][0]["frame_id"] == "frame_1"
    assert "blur_below_threshold" in uav["quality_outliers"][0]["reasons"]
    assert "quality_check_failed" in uav["frame_filters"][0]["reasons"]
    assert uav["frame_filters"][0]["usable"] is False
    assert uav["frame_filters"][0]["raw_frame_deleted"] is False
    assert uav["keyframes"] == []
    assert report["summary"]["outliers"] == 1
    assert report["summary"]["frame_filters"] == 1
    assert report["summary"]["keyframes"] == 0


def test_uav_runner_computes_frame_similarity_from_sequence_context():
    plan = UavCvPlan(
        plan_id="uav_frame_similarity",
        mission_id="mission_1",
        source_bundle=_sequence_source_bundle(),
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

    result = UavCvPlanRunner().run_plan(
        plan,
        _sequence_inputs(),
        run_id="run_similarity",
    )

    output = result.run.outputs["action_similarity"]
    uav = output["data"]["uav"]
    similarity = uav["frame_similarity"][0]

    assert result.run.status == "completed"
    assert similarity["frame_id"] == "frame_2"
    assert similarity["neighbor_frame_id"] == "frame_1"
    assert similarity["timestamp_delta_ms"] == pytest.approx(250.0)
    assert similarity["metrics"]["mean_absdiff"] > 0.0
    assert "sequence_context" in uav
    serialized = json.dumps(result.run.to_dict(), allow_nan=False)
    assert "array(" not in serialized
    assert "dtype=" not in serialized


def test_uav_runner_rejects_frame_similarity_without_neighbor():
    plan = UavCvPlan(
        plan_id="uav_frame_similarity_missing",
        mission_id="mission_1",
        source_bundle=_sequence_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_similarity_missing",
                action_type="quality_similarity",
                source_ref="frame_1",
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

    result = UavCvPlanRunner().run_plan(
        plan,
        _sequence_inputs(),
        run_id="run_similarity_missing",
    )

    assert result.run.status == "failed"
    assert result.run.diagnostics[0].code == "frame_sequence_missing"
    assert result.run.diagnostics[0].step_type == "compute_frame_similarity"


def test_uav_runner_detects_changes_from_sequence_context():
    plan = UavCvPlan(
        plan_id="uav_detect_changes",
        mission_id="mission_1",
        source_bundle=_sequence_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_changes",
                action_type="change_detection",
                source_ref="frame_2",
                steps=(
                    UavActionStep(id="sample", step_type="sample_video_frames"),
                    UavActionStep(
                        id="changes",
                        step_type="detect_changes",
                        params={
                            "neighbor": "previous",
                            "mean_absdiff_min": 0.1,
                            "max_absdiff_min": 1.0,
                            "histogram_correlation_max": 1.0,
                        },
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner().run_plan(
        plan,
        _sequence_inputs(),
        run_id="run_changes",
    )

    output = result.run.outputs["action_changes"]
    uav = output["data"]["uav"]
    change = uav["change_results"][0]

    assert result.run.status == "completed"
    assert change["frame_id"] == "frame_2"
    assert change["neighbor_frame_id"] == "frame_1"
    assert change["changed"] is True
    assert change["score"] > 0.0
    assert change["metrics"]["mean_absdiff"] == pytest.approx(
        output["metrics"]["detect_changes.uav.detect_changes.mean_absdiff"]
    )


def test_uav_runner_rejects_detect_changes_without_neighbor():
    plan = UavCvPlan(
        plan_id="uav_detect_changes_missing",
        mission_id="mission_1",
        source_bundle=_sequence_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_changes_missing",
                action_type="change_detection",
                source_ref="frame_1",
                steps=(
                    UavActionStep(id="sample", step_type="sample_video_frames"),
                    UavActionStep(
                        id="changes",
                        step_type="detect_changes",
                        params={"neighbor": "previous"},
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner().run_plan(
        plan,
        _sequence_inputs(),
        run_id="run_changes_missing",
    )

    assert result.run.status == "failed"
    assert result.run.diagnostics[0].code == "frame_sequence_missing"
    assert result.run.diagnostics[0].step_type == "detect_changes"


def test_uav_runner_selects_usable_quality_keyframe():
    plan = UavCvPlan(
        plan_id="uav_quality_keyframe",
        mission_id="mission_1",
        source_bundle=_source_bundle(),
        actions=(
            UavMissionAction(
                action_id="action_quality_keyframe",
                action_type="quality_keyframes",
                source_ref="frame_1",
                steps=(
                    UavActionStep(
                        id="quality",
                        step_type="quality_check",
                        params={"blur_min": 0.0, "mean_min": 0.0, "mean_max": 255.0},
                    ),
                    UavActionStep(id="outliers", step_type="detect_outlier_frames"),
                    UavActionStep(id="filter", step_type="filter_bad_frames"),
                    UavActionStep(
                        id="keyframes",
                        step_type="select_keyframes",
                        params={"max_keyframes": 1},
                    ),
                ),
            ),
        ),
    )

    result = UavCvPlanRunner().run_plan(plan, _inputs(), run_id="run_quality_keyframe")

    uav = result.run.outputs["action_quality_keyframe"]["data"]["uav"]
    assert result.run.status == "completed"
    assert uav["quality_outliers"] == []
    assert uav["frame_filters"][0]["usable"] is True
    assert uav["keyframes"][0]["frame_id"] == "frame_1"
    assert uav["keyframes"][0]["score"] > 0.0


def test_uav_runner_exports_coco_dataset_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_coco_dataset",
            {
                "artifact_key": "coco_dataset",
                "label_trust": "unreviewed",
                "review_required": False,
            },
        ),
        _inputs(),
        run_id="run_coco",
    )

    output = result.run.outputs["action_export_coco_dataset"]
    artifact = output["artifacts"]["coco_dataset"]
    coco = json.loads(artifact["content"])
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_coco_dataset"
    assert artifact["dataset_format"] == "coco"
    assert artifact["label_trust"] == "unreviewed"
    assert coco["schema_version"] == "uav-coco-dataset-export.v1"
    assert coco["training_performed_by_screph"] is False
    assert coco["images"][0]["screph_frame_id"] == "frame_1"
    assert coco["annotations"][0]["screph_detection_id"] == "det_000001"
    assert coco["categories"][0]["name"] == "vehicle"


def test_uav_runner_exports_motchallenge_tracks_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_motchallenge_tracks",
            {
                "artifact_key": "motchallenge_tracks",
                "label_trust": "unreviewed",
                "review_required": False,
            },
        ),
        _inputs_with_frame_index(),
        run_id="run_mot",
    )

    output = result.run.outputs["action_export_motchallenge_tracks"]
    artifact = output["artifacts"]["motchallenge_tracks"]
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_motchallenge_tracks"
    assert artifact["dataset_format"] == "motchallenge"
    assert artifact["media_type"] == "text/plain"
    assert artifact["content"].startswith("1,1,22.0,18.0,24.0,16.0,1.0,-1,-1,-1")


def test_uav_runner_exports_visdrone_det_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_visdrone_det",
            {
                "artifact_key": "visdrone_det",
                "label_trust": "unreviewed",
                "review_required": False,
            },
        ),
        _inputs(),
        run_id="run_visdrone_det",
    )

    output = result.run.outputs["action_export_visdrone_det"]
    artifact = output["artifacts"]["visdrone_det"]
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_visdrone_det"
    assert artifact["dataset_format"] == "visdrone_det"
    assert artifact["format"] == "txt"
    assert artifact["media_type"] == "text/plain"
    assert artifact["category_map"]["vehicle"] == 4
    assert artifact["content"].startswith("22.0,18.0,24.0,16.0,1.0,4,-1,-1")


def test_uav_runner_exports_dota_obb_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_dota_obb",
            {
                "artifact_key": "dota_obb",
                "label_trust": "unreviewed",
                "review_required": False,
            },
        ),
        _inputs(),
        run_id="run_dota_obb",
    )

    output = result.run.outputs["action_export_dota_obb"]
    artifact = output["artifacts"]["dota_obb"]
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_dota_obb"
    assert artifact["dataset_format"] == "dota_obb"
    assert artifact["format"] == "txt"
    assert artifact["media_type"] == "text/plain"
    assert artifact["geometry_source"] == "aabb_bbox_as_obb"
    assert artifact["content"].startswith("22.0 18.0 46.0 18.0 46.0 34.0 22.0 34.0 vehicle 0")


def test_uav_runner_exports_visdrone_mot_artifact():
    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _terminal_export_plan(
            "export_visdrone_mot",
            {
                "artifact_key": "visdrone_mot",
                "label_trust": "unreviewed",
                "review_required": False,
            },
        ),
        _inputs_with_frame_index(),
        run_id="run_visdrone_mot",
    )

    output = result.run.outputs["action_export_visdrone_mot"]
    artifact = output["artifacts"]["visdrone_mot"]
    assert result.run.status == "completed"
    assert artifact["artifact_role"] == "uav_visdrone_mot"
    assert artifact["dataset_format"] == "visdrone_mot"
    assert artifact["format"] == "txt"
    assert artifact["media_type"] == "text/plain"
    assert artifact["category_map"]["vehicle"] == 4
    assert artifact["content"].startswith("1,1,22.0,18.0,24.0,16.0,1.0,4,-1,-1")


def test_uav_project_to_ground_fails_without_detections():
    step = UavProjectToGroundStep()

    result = step.run_as_step(
        _image_with_blob(),
        {},
        {
            "data": {
                "uav": {
                    "frame": {"frame_id": "frame_1", "timestamp_ms": 1200.0},
                    "geo_transform": _geo_transform(),
                },
            },
        },
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "uav_detections_missing"


def test_static_uav_stabilize_frames_identity_contract_is_unchanged():
    result = UavStabilizeFramesStep().run_as_step(
        _image_with_blob(),
        {"method": "identity"},
        {"data": {"uav": {"frame": {"frame_id": "frame_1"}}}},
    )

    assert result.normalized_status().value == "ok"
    assert result.data["uav"]["stabilization"] == {
        "method": "identity",
        "changed_geometry": False,
    }


def test_static_uav_feature_based_stabilization_remains_explicitly_unsupported():
    result = UavStabilizeFramesStep().run_as_step(
        _image_with_blob(), {"method": "feature_based"}, {}
    )

    assert result.normalized_status().value == "user_config_error"
    issue = result.issue_data()[0]
    assert issue["code"] == "unsupported_source_adapter"
    assert issue["details"]["method"] == "feature_based"


def test_uav_stac_static_catalog_fails_without_geo_observations():
    step = UavExportStacStaticCatalogStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "stac_catalog"},
        {"data": {"uav": {"detections": [{"detection_id": "det_1"}]}}},
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "geo_transform_missing"


def test_uav_geotiff_raster_fails_without_geo_transform():
    step = UavExportGeotiffRasterStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "geotiff_raster"},
        {
            "data": {
                "uav": {
                    "frame": {"shape": [64, 96, 3]},
                    "segments": [{"segment_id": "seg_1", "polygon": [[0, 0], [5, 0], [5, 5]]}],
                }
            }
        },
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "geo_transform_missing"


def test_uav_geotiff_raster_fails_without_segments():
    step = UavExportGeotiffRasterStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "geotiff_raster"},
        {
            "data": {
                "uav": {
                    "frame": {"shape": [64, 96, 3]},
                    "geo_transform": _geo_transform(),
                }
            }
        },
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "uav_evidence_missing"


def test_uav_cog_raster_fails_when_cog_writer_is_missing():
    step = UavExportCogRasterStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "cog_raster"},
        {
            "data": {
                "uav": {
                    "frame": {"shape": [64, 96, 3]},
                    "geo_transform": _geo_transform(),
                    "segments": [{"segment_id": "seg_1", "polygon": [[0, 0], [5, 0], [5, 5]]}],
                }
            }
        },
    )

    assert result.normalized_status().value == "user_config_error"
    issue = result.issue_data()[0]
    assert issue["code"] == "uav_export_dependency_missing"
    assert issue["details"]["missing_dependency"] == "cog_writer"
    assert issue["details"]["fallback_step_type"] == "export_geotiff_raster"


def test_uav_stac_label_catalog_fails_without_geo_observations():
    step = UavExportStacLabelCatalogStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "stac_label_catalog"},
        {"data": {"uav": {"detections": [{"detection_id": "det_1"}]}}},
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "geo_transform_missing"


def test_uav_stac_label_catalog_fails_without_detections():
    step = UavExportStacLabelCatalogStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "stac_label_catalog"},
        {
            "data": {
                "uav": {
                    "geo_observations": [
                        {
                            "observation_id": "geo_obs_1",
                            "detection_id": "det_1",
                            "geometry": {"type": "Point", "coordinates": [10.0, 50.0]},
                            "properties": {"class_label": "vehicle"},
                        }
                    ],
                }
            }
        },
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "uav_evidence_missing"


def test_uav_ml_aoi_catalog_fails_without_geo_observations():
    step = UavExportMlAoiCatalogStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "ml_aoi_catalog"},
        {"data": {"uav": {"detections": [{"detection_id": "det_1"}]}}},
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "geo_transform_missing"


def test_uav_ml_aoi_catalog_fails_without_detections():
    step = UavExportMlAoiCatalogStep()

    result = step.run_as_step(
        _image_with_blob(),
        {"artifact_key": "ml_aoi_catalog"},
        {
            "data": {
                "uav": {
                    "geo_observations": [
                        {
                            "observation_id": "geo_obs_1",
                            "detection_id": "det_1",
                            "geometry": {"type": "Point", "coordinates": [10.0, 50.0]},
                            "properties": {"class_label": "vehicle"},
                        }
                    ],
                }
            }
        },
    )

    assert result.normalized_status().value == "user_config_error"
    assert result.issue_data()[0]["code"] == "uav_evidence_missing"


def test_uav_runner_reports_unresolved_source_ref():
    plan = UavCvPlan(
        plan_id="missing_source",
        actions=(
            UavMissionAction(
                action_id="action_1",
                action_type="detect",
                source_ref="missing",
                steps=(UavActionStep(id="detect", step_type="detect_objects"),),
            ),
        ),
    )
    inputs = UavInputBundle.from_frames({"other": _image_with_blob()})

    run = UavCvPlanRunner().run_plan(plan, inputs).run

    assert run.status == "failed"
    assert run.traces[0]["stage"] == "preflight"
    assert run.diagnostics[0].code == "source_media_missing"
    assert run.diagnostics[0].details["source_refs"] == ["missing"]


def test_uav_runner_blocks_on_preflight_telemetry_sync_error():
    inputs = UavInputBundle.from_frames(
        {"frame_1": _image_with_blob()},
        timestamps_ms={"frame_1": 5000.0},
        geo_transforms={"frame_1": _geo_transform()},
    )

    result = UavCvPlanRunner(
        UavCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        _geojson_plan(),
        inputs,
        run_id="run_telemetry_sync_invalid",
        telemetry=_telemetry_bundle(),
    )

    run = result.run
    assert run.status == "failed"
    assert run.outputs == {}
    assert run.traces[0]["stage"] == "preflight"
    assert run.traces[0]["status"] == "blocked"
    assert run.diagnostics[0].code == "telemetry_sync_invalid"
    assert run.diagnostics[0].plan_id == "uav_plan"
    assert run.diagnostics[0].run_id == "run_telemetry_sync_invalid"
    assert run.diagnostics[0].details["out_of_range_frames"][0]["source_ref"] == "frame_1"


def test_uav_input_bundle_snapshots_frame_and_hash():
    image = _image_with_blob()
    inputs = UavInputBundle.from_frames({"frame_1": image})
    frame_input = inputs.get("frame_1")
    assert frame_input is not None
    original_hash = frame_input.content_hash

    image[:] = 0

    assert np.count_nonzero(frame_input.image) > 0
    assert frame_input.content_hash == original_hash
    assert frame_input.image.flags.writeable is False
    zero_hash = UavInputBundle.from_frames({"frame_1": image}).get("frame_1").content_hash
    assert zero_hash != original_hash
