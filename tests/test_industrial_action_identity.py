"""An action ID cannot silently overwrite another action's run evidence."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution import runner as runner_module
from screen_selector.cv.industrial.planning.validator import (
    IndustrialPlanValidationError,
    validate_industrial_plan,
)


def _plan(action_ids: tuple[str, ...]) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="action-identity",
        actions=tuple(
            IndustrialAction(
                action_id=action_id,
                action_type="measure_distance",
                source_ref=f"frame-{index}",
                # emit_result consumes metrics; a bare terminal step is invalid.
                # All fixture points stay inside the 4x4 inputs (x2 is 1..3).
                steps=(
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_distance",
                        params={
                            "x1": 0.0,
                            "y1": 0.0,
                            "x2": float(index + 1),
                            "y2": 0.0,
                            "units": "px",
                        },
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ),
            )
            for index, action_id in enumerate(action_ids)
        ),
    )


@pytest.mark.parametrize(
    "action_ids, duplicate_ids",
    [
        (("inspect", "inspect"), ["inspect"]),
        (("first", "second", "first"), ["first"]),
        (("inspect", "inspect", "inspect"), ["inspect", "inspect"]),
    ],
)
def test_duplicate_action_ids_have_structured_diagnostics_without_mutation(
    action_ids: tuple[str, ...], duplicate_ids: list[str],
) -> None:
    plan = _plan(action_ids)
    before = deepcopy(plan.to_dict())

    diagnostics = validate_industrial_plan(plan, raise_on_error=False)

    assert [item.code for item in diagnostics] == [
        "duplicate_action_id" for _ in duplicate_ids
    ]
    assert [item.action_id for item in diagnostics] == duplicate_ids
    for item in diagnostics:
        assert item.severity == "error"
        assert item.plan_id == plan.plan_id
        assert item.required == {"action_id": "unique within plan"}
        assert item.found == {"action_id": item.action_id}
        assert item.safe_action
    assert plan.to_dict() == before


def test_duplicate_action_ids_raise_in_default_validation() -> None:
    # Decoded plans must use the same execution preflight as in-memory plans.
    plan = IndustrialCvPlan.from_dict(_plan(("inspect", "inspect")).to_dict())

    with pytest.raises(IndustrialPlanValidationError) as error:
        validate_industrial_plan(plan)

    assert error.value.diagnostics[0].code == "duplicate_action_id"


def test_duplicate_action_ids_block_runner_before_any_action_executes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan(("inspect", "inspect"))
    inputs = IndustrialInputBundle.from_frames({
        action.source_ref: np.zeros((4, 4), dtype=np.uint8)
        for action in plan.actions
    })

    def unexpected_compile(*args, **kwargs):
        pytest.fail("Runner started compiling an action from a duplicate-ID plan.")

    monkeypatch.setattr(runner_module, "compile_industrial_action", unexpected_compile)

    with pytest.raises(IndustrialPlanValidationError) as error:
        runner_module.IndustrialCvPlanRunner().run_plan(plan, inputs)

    assert error.value.diagnostics[0].code == "duplicate_action_id"


def test_distinct_actions_preserve_both_outputs_and_may_reuse_step_ids() -> None:
    plan = _plan(("first", "second"))
    inputs = IndustrialInputBundle.from_frames({
        action.source_ref: np.full((4, 4), index, dtype=np.uint8)
        for index, action in enumerate(plan.actions)
    })
    assert validate_industrial_plan(plan) == ()

    result = runner_module.IndustrialCvPlanRunner().run_plan(plan, inputs)

    assert result.run.status == "completed", result.run.diagnostics
    assert result.run.diagnostics == ()
    assert tuple(result.run.outputs) == ("first", "second")
    assert [row["action_id"] for row in result.run.traces] == ["first", "second"]
    assert result.run.outputs["first"]["source"]["source_ref"] == "frame-0"
    assert result.run.outputs["second"]["source"]["source_ref"] == "frame-1"

    # Reusing local step/result keys must not mix the two action outputs.
    assert [tuple(step.id for step in action.steps) for action in plan.actions] == [
        ("measure", "emit"), ("measure", "emit"),
    ]
    for action_id, source_ref, expected_distance in (
        ("first", "frame-0", 1.0),
        ("second", "frame-1", 2.0),
    ):
        output = result.run.outputs[action_id]
        # The shared pipeline prefixes method metrics with step_type, not step ID.
        metric_key = "measure_distance.industrial.measure_distance.value"
        assert output["metrics"][metric_key] == expected_distance
        emitted = output["artifacts"]["industrial_result"]
        assert emitted["action_id"] == action_id
        assert emitted["source"]["source_ref"] == source_ref
        assert len(emitted["measurements"]) == 1
        assert emitted["measurements"][0]["value"] == expected_distance
        assert emitted["measurements"][0]["unit"] == "px"


def test_action_id_uniqueness_is_plan_local() -> None:
    first = _plan(("inspect",))
    second = replace(first, plan_id="another-plan")
    assert validate_industrial_plan(first) == ()
    assert validate_industrial_plan(second) == ()
