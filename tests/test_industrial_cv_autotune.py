from __future__ import annotations

import json

import cv2
import numpy as np

from screen_selector.cv.industrial.planning.autotune import (
    IndustrialAutotuneRequest,
    run_industrial_autotune,
)


def _two_part_scene() -> np.ndarray:
    image = np.zeros((96, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (10, 16), (30, 40), (255, 255, 255), -1)
    cv2.rectangle(image, (56, 42), (78, 72), (255, 255, 255), -1)
    return image


def test_threshold_autotune_finds_candidate_and_writes_trials(tmp_path) -> None:
    request = IndustrialAutotuneRequest(
        target_step_type="threshold_mask",
        base_params={"invert": False},
        search_space={
            "method": ["fixed"],
            "threshold": [1, 127, 254],
        },
        objective={"kind": "contour_count_range", "min": 2, "max": 2},
        max_trials=10,
    )

    result = run_industrial_autotune(request, _two_part_scene(), output_dir=tmp_path)
    trials_path = tmp_path / result.trials_ref
    trial_rows = [
        json.loads(line)
        for line in trials_path.read_text(encoding="utf-8").splitlines()
    ]

    assert result.status == "candidate_found"
    assert result.params["method"] == "fixed"
    assert result.params["threshold"] in {1, 127}
    assert result.requires_review is True
    assert result.score > 0.0
    assert len(result.trials) == 3
    assert trials_path.exists()
    assert trial_rows[0]["trial"] == 1
    assert trial_rows[0]["metrics"]["contour_count"] == 2


def test_threshold_autotune_honors_trial_bound_and_auto_accept() -> None:
    request = IndustrialAutotuneRequest(
        target_step_type="threshold_mask",
        search_space={
            "method": ["fixed"],
            "threshold": [1, 64, 127, 192],
            "invert": [False, True],
        },
        objective={"kind": "contour_count_range", "min": 2, "max": 2},
        max_trials=3,
        accept_policy="auto_accept",
    )

    result = run_industrial_autotune(request, _two_part_scene())

    assert result.status == "candidate_found"
    assert len(result.trials) == 3
    assert result.requires_review is False


def test_threshold_autotune_no_candidate_leaves_base_params_unchanged() -> None:
    base_params = {"method": "fixed", "threshold": 127}
    request = IndustrialAutotuneRequest(
        target_step_type="threshold_mask",
        base_params=base_params,
        search_space={"threshold": [1, 127]},
        objective={"kind": "contour_count_range", "min": 9, "max": 10},
    )

    result = run_industrial_autotune(request, _two_part_scene())

    assert result.status == "no_candidate"
    assert result.params == {}
    assert result.diagnostics[0].code == "autotune_objective_not_met"
    assert base_params == {"method": "fixed", "threshold": 127}


def test_threshold_autotune_reports_invalid_search_space() -> None:
    request = IndustrialAutotuneRequest(
        target_step_type="threshold_mask",
        search_space={"unsupported": [1]},
        objective={"kind": "contour_count_range", "min": 1, "max": 2},
    )

    result = run_industrial_autotune(request, _two_part_scene())

    assert result.status == "invalid_request"
    assert result.trials == ()
    assert result.diagnostics[0].code == "invalid_search_space"
