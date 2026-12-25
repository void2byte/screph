from __future__ import annotations

import json
import numpy as np

from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.dry_run import run_industrial_plan_dry_run
from screen_selector.cv.industrial.planning.presets import (
    IndustrialPresetRequest,
    build_industrial_preset,
)


def _count_parts_plan(source_ref: str = "frame"):
    return build_industrial_preset(
        IndustrialPresetRequest(
            preset_id="count_parts",
            plan_id="dry-run-plan",
            action_id="dry-run-action",
            source_ref=source_ref,
            roi={"space": "image_px", "x": 4, "y": 4, "width": 52, "height": 40},
        )
    )


def test_industrial_plan_dry_run_returns_candidates_without_mutation_contract() -> None:
    image = np.zeros((64, 80, 3), dtype=np.uint8)
    image[10:28, 12:30] = 255
    image[12:32, 38:54] = 255

    result = run_industrial_plan_dry_run(
        _count_parts_plan(),
        IndustrialInputBundle.from_frames({"frame": image}),
        task_card={"task_id": "count-in-roi"},
        preset={"preset_id": "count_parts"},
    ).to_dict()

    assert result["schema_version"] == "industrial-plan-dry-run.v1"
    assert result["state"] == "ready"
    assert result["can_apply_plan"] is True
    assert result["run_status"] == "completed"
    assert result["candidate_count"] >= 1
    assert result["task_id"] == "count-in-roi"
    assert result["preset_id"] == "count_parts"
    assert result["effects"] == {
        "side_effect_steps_allowed": False,
        "run_persisted": False,
        "plan_applied": False,
        "canonical_markup_mutated": False,
    }
    json.dumps(result, allow_nan=False)


def test_industrial_plan_dry_run_blocks_unresolved_source_explicitly() -> None:
    image = np.zeros((32, 32, 3), dtype=np.uint8)

    result = run_industrial_plan_dry_run(
        _count_parts_plan(source_ref="missing"),
        IndustrialInputBundle.from_frames({"frame": image}),
    ).to_dict()

    assert result["state"] == "blocked"
    assert result["can_apply_plan"] is False
    assert result["run_status"] == "failed"
    assert result["diagnostics"][0]["code"] == "unsupported_source_adapter"
    assert result["candidate_count"] == 0


def test_industrial_plan_dry_run_id_is_stable_for_same_plan_and_inputs() -> None:
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    inputs = IndustrialInputBundle.from_frames({"frame": image})
    plan = _count_parts_plan()

    first = run_industrial_plan_dry_run(plan, inputs).to_dict()
    second = run_industrial_plan_dry_run(plan, inputs).to_dict()

    assert first["run_id"] == second["run_id"]
    assert first["run_id"].startswith("dry_run_")
