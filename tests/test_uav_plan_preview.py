from __future__ import annotations

import numpy as np

from screen_selector.cv.uav.plan_preview import (
    build_uav_plan_dry_run_diff,
    build_uav_plan_dry_run_source_preview,
    build_uav_plan_dry_run_temporal_preview,
)


def _resolver(ref: str):
    return np.zeros((10, 20, 3), dtype=np.uint8) if ref in {"a", "b"} else None


def _dry_run() -> dict:
    return {
        "plan": {
            "plan_id": "preview-plan",
            "cv_mode": "uav",
            "actions": [{"action_id": "detect", "source_ref": "b"}],
        },
        "candidates": [
            {
                "markup_candidate_id": "candidate-1",
                "action_id": "detect",
                "frame_id": "b",
                "type_id": "VEHICLE",
                "geometry": {"bbox": {"x": 1, "y": 2, "width": 3, "height": 4}},
            }
        ],
    }


def test_source_preview_uses_injected_resolver() -> None:
    preview = build_uav_plan_dry_run_source_preview(
        _resolver,
        _dry_run(),
        selected_candidate_id="candidate-1",
    )

    assert preview["available"] is True
    assert preview["source_ref"] == "b"
    assert preview["source_shape"] == [10, 20, 3]
    assert preview["candidate_bounds"]["width"] == 3.0


def test_source_preview_reports_missing_frame() -> None:
    dry_run = _dry_run()
    dry_run["candidates"][0]["frame_id"] = "missing"

    preview = build_uav_plan_dry_run_source_preview(
        _resolver,
        dry_run,
        selected_candidate_id="candidate-1",
    )

    assert preview["state"] == "blocked"
    assert "source_frame_missing" in preview["blockers"]


def test_frame_pair_preview_keeps_reference_and_current_identity() -> None:
    dry_run = _dry_run()
    dry_run["temporal_preview"] = {
        "available": True,
        "kind": "frame_pair",
        "reference_frame_ref": "a",
        "current_frame_ref": "b",
        "reference_timestamp_ms": 1.0,
        "current_timestamp_ms": 2.0,
        "delta_ms": 1.0,
    }

    preview = build_uav_plan_dry_run_temporal_preview(
        _resolver,
        dry_run,
        selected_candidate_id="candidate-1",
    )

    assert preview["state"] == "ready"
    assert preview["reference_preview"]["source_ref"] == "a"
    assert preview["current_preview"]["source_ref"] == "b"
    assert preview["apply_authority"] is False


def test_plan_diff_is_bounded_and_excludes_arbitrary_metadata() -> None:
    dry_run = _dry_run()
    dry_run["plan"]["metadata"] = {"raw_task": "secret", "preset_id": "detect"}

    diff = build_uav_plan_dry_run_diff({}, dry_run)

    paths = {row["path"] for row in diff["rows"]}
    assert "metadata.preset_id" in paths
    assert "metadata.raw_task" not in paths
