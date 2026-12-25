from __future__ import annotations

import json
import numpy as np
import pytest

from screen_selector.cv.uav.domain.task_card import UavTaskCard
from screen_selector.cv.uav.dry_run import run_uav_plan_dry_run
from screen_selector.cv.uav.domain.sources import UavInputBundle
from screen_selector.cv.uav.planning.preset_selection import recommend_uav_preset
from screen_selector.cv.uav.planning.presets import (
    build_uav_preset,
    list_uav_presets,
)
from screen_selector.cv.uav.execution.runner import UavCvPlanRunner
from screen_selector.cv.uav.store import UavCvRunStore


def _task_card(
    *,
    target_type: str = "OBJECT_CANDIDATE",
    goal: str = "Find objects in the selected frame.",
) -> UavTaskCard:
    return UavTaskCard.from_dict(
        {
            "task_id": "uav_detect",
            "source_ref": "frame",
            "goal": goal,
            "target_type": target_type,
            "roi": {
                "space": "frame_px",
                "x": 20,
                "y": 15,
                "width": 32,
                "height": 24,
            },
        }
    )


def _inputs() -> UavInputBundle:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[18:34, 22:46] = 255
    return UavInputBundle.from_frames({"frame": image})


def _change_task_card() -> UavTaskCard:
    return UavTaskCard.from_dict(
        {
            "task_id": "uav_change",
            "source_ref": "current",
            "goal": "Find the changed region between two frames.",
            "target_type": "CHANGE_REGION",
            "source_bundle": {
                "source_id": "pair",
                "source_kind": "frame_sequence",
                "media_refs": ["reference", "current"],
            },
            "temporal_frame_pair": {
                "reference_frame_ref": "reference",
                "current_frame_ref": "current",
                "reference_timestamp_ms": 1000.0,
                "current_timestamp_ms": 1250.0,
            },
            "roi": {
                "space": "frame_px",
                "x": 20,
                "y": 15,
                "width": 32,
                "height": 24,
            },
        }
    )


def _change_inputs(*, current_timestamp_ms: float = 1250.0) -> UavInputBundle:
    reference = np.zeros((64, 96, 3), dtype=np.uint8)
    current = reference.copy()
    current[18:34, 22:46] = 255
    return UavInputBundle.from_frames(
        {"current": current, "reference": reference},
        timestamps_ms={
            "reference": 1000.0,
            "current": current_timestamp_ms,
        },
    )


def test_uav_task_card_normalizes_mode_catalog_source_and_roi() -> None:
    card = _task_card(target_type="VEHICLE")

    assert card.cv_mode.value == "uav"
    assert card.type_catalog_id == "uav"
    assert card.target_type == "VEHICLE"
    assert card.source_bundle.source_id == "frame"
    assert card.source_bundle.media_refs == ("frame",)
    assert card.roi["space"] == "frame_px"


def test_uav_preset_recommendation_is_explainable_and_does_not_retain_text() -> None:
    raw_query = "Найти объекты на кадре"

    selection = recommend_uav_preset(
        _task_card(goal="Inspect frame."),
        query=raw_query,
        query_source="natural_language_task",
    ).to_dict()

    assert selection["selected_preset_id"] == "detect_objects_in_frame"
    assert selection["confidence"] == "high"
    assert selection["query_source"] == "natural_language_task"
    assert selection["query_hash"].startswith("sha256:")
    assert raw_query not in repr(selection)


def test_uav_track_tasks_require_accepted_temporal_track_projection() -> None:
    with pytest.raises(ValueError, match="accepted TemporalTrack"):
        _task_card(
            target_type="TRACK_GROUP",
            goal="Track objects across frames.",
        )
    assert "track_objects_in_series" not in {
        item.preset_id for item in list_uav_presets()
    }


def test_uav_temporal_frame_series_payload_is_rejected() -> None:
    payload = _task_card().to_dict()
    payload["temporal_frame_series"] = {
        "frame_refs": ["frame_1", "frame_2"],
        "timestamps_ms": [1000.0, 1100.0],
    }

    with pytest.raises(ValueError, match="use Video CV"):
        UavTaskCard.from_dict(payload)


def test_uav_change_task_requires_explicit_temporal_pair() -> None:
    with pytest.raises(ValueError, match="requires temporal_frame_pair"):
        _task_card(
            target_type="CHANGE_REGION",
            goal="Find changed regions.",
        )


def test_uav_change_preset_dry_run_uses_explicit_pair_and_maps_region() -> None:
    card = _change_task_card()
    selection = recommend_uav_preset(card)
    plan = build_uav_preset(
        card,
        preset_id=selection.selected_preset_id,
        options={
            "params": {
                "detect_changes": {"histogram_correlation_max": 1.0},
            }
        },
    )

    inputs = _change_inputs()
    dry_run = run_uav_plan_dry_run(
        plan,
        inputs,
        task_card=card.to_dict(),
        preset={"preset_id": selection.selected_preset_id},
    ).to_dict()

    assert selection.selected_preset_id == "detect_change_region_pair"
    assert dry_run["state"] == "ready"
    assert dry_run["candidate_count"] == 1
    candidate = dry_run["candidates"][0]
    assert candidate["type_id"] == "CHANGE_REGION"
    assert candidate["evidence_kind"] == "change"
    assert candidate["geometry"] == {
        "schema_version": "screph.geometry.v1",
        "type": "rect",
        "space": "frame_px",
        "units": "px",
        "origin": "top_left",
        "bbox": {"x": 22, "y": 18, "w": 24, "h": 16},
        "closed": True,
        "geometry_revision": 0,
        "source": {
            "revision": inputs.get("current").content_hash,
            "size_px": {"w": 96, "h": 64},
        },
    }
    assert dry_run["temporal_preview"] == {
        "available": True,
        "kind": "frame_pair",
        "state": "change_detected",
        "reference_frame_ref": "reference",
        "current_frame_ref": "current",
        "reference_timestamp_ms": 1000.0,
        "current_timestamp_ms": 1250.0,
        "delta_ms": 250.0,
        "change_candidate_count": 1,
        "change_candidate_geometry": candidate["geometry"],
    }


def test_uav_change_preset_blocks_input_timestamp_mismatch() -> None:
    card = _change_task_card()
    plan = build_uav_preset(
        card,
        preset_id="detect_change_region_pair",
        options={
            "params": {
                "detect_changes": {"histogram_correlation_max": 1.0},
            }
        },
    )

    dry_run = run_uav_plan_dry_run(
        plan,
        _change_inputs(current_timestamp_ms=1300.0),
    ).to_dict()

    assert dry_run["state"] == "blocked"
    assert dry_run["can_apply_plan"] is False
    assert dry_run["diagnostics"][0]["code"] == "frame_time_mismatch"
    assert dry_run["temporal_preview"]["state"] == "blocked"


def test_uav_change_preset_blocks_non_finite_runtime_timestamp() -> None:
    card = _change_task_card()
    plan = build_uav_preset(card, preset_id="detect_change_region_pair")

    dry_run = run_uav_plan_dry_run(
        plan,
        _change_inputs(current_timestamp_ms=float("nan")),
    ).to_dict()

    assert dry_run["state"] == "blocked"
    assert dry_run["diagnostics"][0]["code"] == "frame_time_mismatch"


def test_uav_change_geometry_is_computed_inside_action_roi() -> None:
    card = _change_task_card()
    plan = build_uav_preset(
        card,
        preset_id="detect_change_region_pair",
        options={
            "params": {
                "detect_changes": {"histogram_correlation_max": 1.0},
            }
        },
    )
    reference = np.zeros((64, 96, 3), dtype=np.uint8)
    current = reference.copy()
    current[2:8, 2:8] = 255
    current[48:54, 82:88] = 255
    inputs = UavInputBundle.from_frames(
        {"reference": reference, "current": current},
        timestamps_ms={"reference": 1000.0, "current": 1250.0},
    )

    dry_run = run_uav_plan_dry_run(plan, inputs).to_dict()

    assert dry_run["state"] == "ready"
    assert dry_run["candidate_count"] == 0
    assert dry_run["temporal_preview"]["state"] == "no_change_detected"


def test_uav_change_run_persists_change_evidence_and_markup_ref(tmp_path) -> None:
    card = _change_task_card()
    plan = build_uav_preset(
        card,
        preset_id="detect_change_region_pair",
        options={
            "params": {
                "detect_changes": {"histogram_correlation_max": 1.0},
            }
        },
    )
    result = UavCvPlanRunner().run_plan(
        plan,
        _change_inputs(),
        run_id="change_run",
    )
    store = UavCvRunStore.at(tmp_path / "uav", session_id="change_session")

    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    changes_ref = run_payload["artifact_refs"]["changes"]
    changes = [
        json.loads(line)
        for line in (run_root / changes_ref).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    markup_payload = json.loads(
        (run_root / run_payload["artifact_refs"]["markup_refs"]).read_text(
            encoding="utf-8"
        )
    )

    assert len(changes) == 1
    assert changes[0]["change_id"] == "change:reference:current"
    assert changes[0]["bbox"] == {
        "x": 2.0,
        "y": 3.0,
        "width": 24.0,
        "height": 16.0,
    }
    assert markup_payload["refs"][0]["source_artifact_key"] == "changes"
    assert markup_payload["refs"][0]["source_artifact_ref"] == changes_ref


def test_uav_detection_preset_dry_run_returns_frame_space_roi_candidate() -> None:
    card = _task_card(target_type="VEHICLE")
    plan = build_uav_preset(
        card,
        preset_id="detect_objects_in_frame",
        options={
            "params": {
                "detect_objects": {"threshold": 100, "min_area": 10},
            }
        },
    )

    dry_run = run_uav_plan_dry_run(
        plan,
        _inputs(),
        task_card=card.to_dict(),
        preset={"preset_id": "detect_objects_in_frame"},
    ).to_dict()

    assert dry_run["state"] == "ready"
    assert dry_run["can_apply_plan"] is True
    assert dry_run["candidate_count"] == 1
    candidate = dry_run["candidates"][0]
    assert candidate["type_id"] == "VEHICLE"
    assert candidate["geometry"] == {
        "type": "bbox",
        "space": "frame_px",
        "bbox": {"x": 22.0, "y": 18.0, "width": 24.0, "height": 16.0},
    }
    assert dry_run["effects"] == {
        "side_effect_steps_allowed": False,
        "run_persisted": False,
        "plan_applied": False,
        "canonical_markup_mutated": False,
        "flight_control_invoked": False,
    }
