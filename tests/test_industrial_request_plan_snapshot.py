"""A queued request must not execute later edits to its caller-owned plan."""

from __future__ import annotations

from copy import deepcopy
import json
from types import MappingProxyType

import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial import run_service


def _plan(kind):
    plan = IndustrialCvPlan(
        plan_id="queued-plan",
        actions=(IndustrialAction(
            action_id="measure", action_type="measure_distance", source_ref="frame",
            steps=(
                IndustrialActionStep("distance", "measure_distance", {
                    "x1": 0.0, "y1": 0.0, "x2": 1.0, "y2": 0.0, "units": "px",
                }),
                IndustrialActionStep("emit", "emit_result"),
            ),
        ),),
        metadata={"task": {"labels": ["selected"]}},
    )
    if kind == "typed":
        return plan
    payload = plan.to_dict()
    return MappingProxyType(payload) if kind == "mapping-view" else payload


def _payload(plan):
    return plan.to_dict() if isinstance(plan, IndustrialCvPlan) else dict(plan)


def _edit(plan, distance, label):
    if isinstance(plan, IndustrialCvPlan):
        plan.actions[0].steps[0].params["x2"] = distance
        metadata = plan.metadata
    else:
        plan["actions"][0]["steps"][0]["params"]["x2"] = distance
        metadata = plan["metadata"]
    metadata["task"]["labels"].append(label)


def _inputs():
    return IndustrialInputBundle.from_frames({
        "frame": np.arange(16, dtype=np.uint8).reshape(4, 4),
    })


class _ReachedRunner(RuntimeError):
    """Observe the real service dispatch without fabricating a CV result."""


@pytest.mark.parametrize("kind", ["typed", "mapping", "mapping-view"])
def test_queued_request_dispatches_the_plan_captured_at_creation(kind, monkeypatch):
    plan = _plan(kind)
    expected = deepcopy(_payload(plan))
    inputs = _inputs()
    request = run_service.IndustrialRunRequest(plan, inputs, "queued-run")
    # Match the workspace's capture-then-execute ordering, without Qt scheduling.
    def execute_later():
        return run_service.execute_industrial_run_request(request)

    _edit(plan, 3.0, "edited-after-submit")
    current = deepcopy(_payload(plan))
    received = []

    def observe_runner(self, actual_plan, actual_inputs, *, run_id):
        received.append((actual_plan.to_dict(), actual_inputs, run_id, self.config))
        raise _ReachedRunner

    monkeypatch.setattr(run_service.IndustrialCvPlanRunner, "run_plan", observe_runner)
    with pytest.raises(_ReachedRunner):
        execute_later()

    assert len(received) == 1
    dispatched, actual_inputs, run_id, config = received[0]
    assert dispatched == expected
    assert actual_inputs is inputs
    assert run_id == "queued-run"
    assert config.allow_side_effect_steps is False
    assert _payload(plan) == current


@pytest.mark.parametrize("kind", ["typed", "mapping", "mapping-view"])
def test_each_request_owns_its_plan_without_recopying_input_pixels(kind):
    plan = _plan(kind)
    expected = deepcopy(_payload(plan))
    inputs = _inputs()
    first = run_service.IndustrialRunRequest(plan, inputs, "first")
    second = run_service.IndustrialRunRequest(plan, inputs, "second")

    # Public request data is not recursively immutable; it must be independent.
    _edit(first.plan, 2.0, "changed-first-request")

    assert _payload(plan) == expected
    assert _payload(second.plan) == expected
    assert first.inputs is inputs and second.inputs is inputs
    assert first.inputs.frames[0].image is inputs.frames[0].image
    assert not inputs.frames[0].image.flags.writeable


@pytest.mark.parametrize("kind", ["typed", "mapping"])
def test_real_runner_and_persist_use_the_submitted_plan(tmp_path, kind):
    # Project integration case: no replacement of runner, compiler or persistence.
    plan = _plan(kind)
    expected = deepcopy(_payload(plan))
    request = run_service.IndustrialRunRequest(
        plan, _inputs(), "saved-request",
        store_config=run_service.IndustrialStoreConfig.create(tmp_path, "session"),
    )
    _edit(plan, 3.0, "edited-before-worker")

    execution = run_service.execute_industrial_run_request(request)

    assert execution.result.run.status == "completed", execution.result.run.diagnostics
    assert execution.result.plan.to_dict() == expected
    assert execution.stored_run is not None
    output = execution.run_payload["outputs"]["measure"]
    assert output["metrics"]["measure_distance.industrial.measure_distance.value"] == 1.0
    assert output["artifacts"]["industrial_result"]["measurements"][0]["value"] == 1.0
    saved_plan = json.loads((tmp_path / execution.stored_run["plan_ref"]).read_text(encoding="utf-8"))
    assert saved_plan == expected
    assert _payload(plan)["metadata"]["task"]["labels"] == ["selected", "edited-before-worker"]
