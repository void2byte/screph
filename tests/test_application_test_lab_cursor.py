"""Cursor qualification must observe physical motion, with an explicit backend."""
from types import SimpleNamespace

import pytest

from application_test_lab.authoring_cycle.cursor_runtime import project_match
from application_test_lab.authoring_cycle.cursor_fixture import verify_cursor_receipt
from application_test_lab.plans import RunPlan


def test_cursor_coordinates_project_image_pixels_to_offset_scaled_desktop():
    assert project_match([160, 155, 128, 96], [-1200, 50, 1536, 1024]) == (-752, 456)


@pytest.mark.parametrize("box", [[-1, 0, 20, 20], [760, 0, 30, 20], [0, 0, 0, 20],
                                [0, 0, 20], [float("nan"), 0, 20, 20]])
def test_invalid_matches_do_not_reach_input(box):
    with pytest.raises(ValueError):
        project_match(box, [0, 0, 768, 512])


def test_cursor_check_is_opt_in_and_backend_is_not_inferred():
    scenario = "cv.authoring-to-detection.synthetic"
    assert RunPlan((scenario,)).validated().parameters[scenario]["cursor_backend"] == "disabled"
    for choice in ("selected", "windows_diagnostic"):
        assert RunPlan((scenario,), {scenario: {"cursor_backend": choice}}).validated().parameters[scenario]["cursor_backend"] == choice
    with pytest.raises(ValueError):
        RunPlan((scenario,), {scenario: {"cursor_backend": "automatic_fallback"}}).validated()


@pytest.mark.parametrize("fault", [None, "stale", "wrong_window", "no_motion", "miss", "forged", "nan"])
def test_independent_cursor_oracle_rejects_false_success(fault):
    plan = {"run_id": "request", "backend": "windows_diagnostic", "image_size": [768, 512]}
    rect, roi, actual, before = [10, 20, 768, 512], [100, 100, 40, 40], [130, 140], [15, 25]
    receipt = {"run_id": "request", "backend": "windows_diagnostic", "window_rect": rect, "target": [130, 140]}
    if fault == "stale":
        receipt["run_id"] = "old"
    elif fault == "wrong_window":
        receipt["window_rect"] = [30, 20, 768, 512]
    elif fault == "no_motion":
        before = actual
    elif fault == "miss":
        actual = [200, 300]
    elif fault == "forged":
        receipt["target"] = [200, 300]
    elif fault == "nan":
        receipt["target"] = [float("nan"), 140]
    if fault:
        with pytest.raises(AssertionError):
            verify_cursor_receipt(receipt, plan, rect, roi, actual, before)
    else:
        assert verify_cursor_receipt(receipt, plan, rect, roi, actual, before)["movement_pixels"] > 100


def test_runtime_stops_before_cursor_window_is_removed_even_on_cleanup_error():
    from application_test_lab.authoring_cycle.execution import SyntheticObjectWorkflowExecution
    calls = []
    def runtime_close():
        calls.append("runtime")
        raise RuntimeError("close failed")
    owner = SimpleNamespace(runtime_session=SimpleNamespace(close=runtime_close),
        scene=SimpleNamespace(close=lambda: calls.append("scene")),
        cursor_fixture=SimpleNamespace(close=lambda: calls.append("cursor")),
        native_agent=SimpleNamespace(close=lambda: calls.append("native")))
    with pytest.raises(RuntimeError, match="close failed"):
        SyntheticObjectWorkflowExecution._cleanup(owner)
    assert calls == ["native", "runtime", "cursor", "scene"]
