"""Execute the shipped, original offline example; never capture or send input."""
from dataclasses import replace
from pathlib import Path
import runpy
from types import SimpleNamespace

import numpy as np
import pytest

from screph_input.actuation import ActuationMode, RecordingGuiActuator
from automation_runtime.manager_gui.gui_automation.verification import ActionStatus, run_verified_action


@pytest.fixture(scope="module")
def recipe():
    path = (Path(__file__).resolve().parents[1] / "runtime/agent_skills/builtin"
            / "gui-runtime-state-machine/references/observation_gate.py.txt")
    return SimpleNamespace(**runpy.run_path(str(path)))


def gate(recipe, **overrides):
    args = dict(source_id="window-A", clock_id="capture-clock", target_key="record-7",
                roi_xywh=(20, 30, 2, 2), after=0, deadline=10,
                hold_seconds=1, max_gap=1, max_age=0.5)
    return recipe.ObservationGate(**(args | overrides))


def observation(recipe, sequence, captured_at, **overrides):
    args = dict(source_id="window-A", clock_id="capture-clock", sequence=sequence,
                captured_at=captured_at, roi_xywh=(20, 30, 2, 2), target_key="record-7",
                semantic_match=True, pixels=np.full((2, 2, 3), 80, np.uint8))
    return recipe.Observation(**(args | overrides))


def test_distinct_acquisitions_with_identical_pixels_confirm_at_decision_time(recipe):
    check = gate(recipe, min_frames=3)
    for seq, stamp in [(1, 1), (2, 1.5)]:
        assert not check.feed(observation(recipe, seq, stamp), observed_at=stamp + 0.25)
    result = check.feed(observation(recipe, 3, 2), observed_at=2.25)
    assert result.confirmed and result.samples == 3
    assert (result.first_capture, result.last_capture, result.decided_at) == (1, 2, 2.25)
    assert check.finish() == result


@pytest.mark.parametrize("changes,now,reason", [
    ({"sequence": 1, "captured_at": 2}, 2, "repeated_or_reordered_frame"),
    ({"captured_at": 1}, 2, "stale_or_future_frame"),
    ({"captured_at": 1.5}, 1.5, "repeated_or_reordered_frame"),
    ({"captured_at": 0}, 2, "before_action"),
    ({"captured_at": 3}, 2, "stale_or_future_frame"),
    ({"captured_at": float("nan")}, 2, "invalid_frame"),
    ({"sequence": True}, 2, "invalid_frame"),
    ({"source_id": "other"}, 2, "scope_mismatch"),
    ({"clock_id": "unix"}, 2, "scope_mismatch"),
    ({"roi_xywh": (21, 30, 2, 2)}, 2, "scope_mismatch"),
    ({"target_key": None}, 2, "scope_mismatch"),
    ({"target_key": "record-8"}, 2, "scope_mismatch"),
    ({"semantic_match": None}, 2, "postcondition_unknown"),
    ({"semantic_match": False}, 2, "postcondition_false"),
    ({"pixels": np.zeros((2, 2), np.float32)}, 2, "invalid_pixels"),
    ({"pixels": np.zeros((1, 2, 3), np.uint8)}, 2, "invalid_pixels"),
    ({"pixels": np.zeros((2, 2), np.uint8)}, 2, "pixel_layout_changed"),
    ({}, 1.25, "clock_regression"),
    ({}, float("inf"), "invalid_time"),
    ({}, 10, "deadline"),
])
def test_invalid_evidence_cannot_extend_a_previous_window(recipe, changes, now, reason):
    check = gate(recipe)
    check.feed(observation(recipe, 1, 1.5), observed_at=1.5)
    result = check.feed(replace(observation(recipe, 2, 2), **changes), observed_at=now)
    assert result.status == reason and not result.confirmed
    assert result.samples == 0 and result.first_capture is None
    assert not check.finish()


def test_empty_one_frame_and_long_gap_cannot_fake_duration(recipe):
    check = gate(recipe)
    assert check.finish().status == "insufficient_observations"
    check.feed(observation(recipe, 1, 1), observed_at=1)
    assert not check.finish()
    check = gate(recipe)
    check.feed(observation(recipe, 1, 1), observed_at=1)
    result = check.feed(observation(recipe, 2, 5), observed_at=5)
    assert result.status == "observation_gap" and result.samples == 1
    assert result.first_capture == 5
    assert check.feed(observation(recipe, 3, 6), observed_at=6).confirmed


def test_stable_wrong_surface_does_not_confirm_and_breaks_previous_success(recipe):
    check = gate(recipe)
    for seq, stamp in enumerate([1, 2, 3], 1):
        assert not check.feed(observation(recipe, seq, stamp, semantic_match=False), observed_at=stamp)
    assert not check.feed(observation(recipe, 4, 4), observed_at=4)
    assert check.feed(observation(recipe, 5, 5), observed_at=5)
    assert not check.feed(observation(recipe, 6, 6, semantic_match=None), observed_at=6)


def test_fixed_reference_detects_gradual_drift_and_owns_pixel_copy(recipe):
    check = gate(recipe, pixel_threshold=4)
    first = observation(recipe, 1, 1, pixels=np.zeros((2, 2, 3), np.uint8))
    check.feed(first, observed_at=1)
    first.pixels[:] = 255  # Capture buffer reuse must not rewrite the saved anchor.
    check.feed(observation(recipe, 2, 1.5, pixels=np.full((2, 2, 3), 3, np.uint8)), observed_at=1.5)
    result = check.feed(observation(recipe, 3, 2, pixels=np.full((2, 2, 3), 6, np.uint8)), observed_at=2)
    assert result.status == "unstable" and result.first_capture == 2


def test_pixel_threshold_fraction_and_signed_difference(recipe):
    check = gate(recipe, pixel_threshold=10, max_changed_fraction=0.25)
    check.feed(observation(recipe, 1, 1), observed_at=1)
    changed = observation(recipe, 2, 2)
    changed.pixels[0, 0, 0] = 255  # One pixel out of four, not one channel out of twelve.
    assert check.feed(changed, observed_at=2).confirmed
    check = gate(recipe, pixel_threshold=10)
    check.feed(observation(recipe, 1, 1, pixels=np.full((2, 2), 255, np.uint8)), observed_at=1)
    result = check.feed(observation(recipe, 2, 2, pixels=np.zeros((2, 2), np.uint8)), observed_at=2)
    assert result.status == "unstable"


@pytest.mark.parametrize("options", [
    {"hold_seconds": 0}, {"min_frames": 1}, {"max_gap": 0}, {"max_age": -1},
    {"deadline": 0}, {"after": float("nan")}, {"max_changed_fraction": 1},
    {"pixel_threshold": 256}, {"roi_xywh": (0, 0, 0, 2)}, {"clock_id": ""},
])
def test_invalid_policy_is_rejected_before_any_observation(recipe, options):
    with pytest.raises(ValueError):
        gate(recipe, **options)


def test_predicate_composes_with_real_helper_and_dispatches_once(recipe):
    check = gate(recipe)
    first = observation(recipe, 1, 1)
    samples = iter([(first, 1), (first, 1.25),
                    (observation(recipe, 2, 2), 2), (observation(recipe, 3, 3), 3)])
    seen, dispatched = [], []
    bot = SimpleNamespace(actuation_mode=ActuationMode.LIVE, _actuator=RecordingGuiActuator(),
                          session=SimpleNamespace(raise_if_cancelled=lambda: None), wait=lambda _: None)

    def predicate():
        frame, now = next(samples)
        decision = check.feed(frame, observed_at=now)
        seen.append(decision.status)
        return decision.confirmed

    result = run_verified_action(bot, lambda: dispatched.append("one"), predicate)
    assert result.status is ActionStatus.CONFIRMED
    assert dispatched == ["one"] and result.observations == 4
    assert seen == ["insufficient_observations", "repeated_or_reordered_frame",
                    "insufficient_observations", "confirmed"]
