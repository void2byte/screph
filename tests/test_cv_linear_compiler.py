import numpy as np
import pytest

import screen_selector.cv.pipeline.compiler as linear_compiler
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.base import BaseCVMethod
from screen_selector.cv.methods.core.types import CVFrame, CVResult
from screen_selector.cv.methods.core import registry as method_registry
from screen_selector.cv.pipeline.compiler import (
    compile_pipeline_spec,
    compiled_linear_plan_digest,
)
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.result_binding import (
    build_compiled_result_outcome,
)


def _payloads_by_key(plan):
    return {
        payload.key: payload
        for payload in plan.result_binding.payloads
    }


def _install_method(monkeypatch, method: BaseCVMethod) -> None:
    registry = method_registry.active_method_registry()
    monkeypatch.setitem(
        registry._by_name[AppMode.GENERAL],
        method.name,
        method,
    )
    monkeypatch.setitem(
        registry._by_step_type[AppMode.GENERAL],
        method.step_type,
        method,
    )


def test_linear_compiler_freezes_enabled_operations(monkeypatch):
    class _NestedParamsMethod(BaseCVMethod):
        name = "_LinearCompileNestedParams"
        display_name = "Linear Compile Nested Params"
        step_type = "_test_linear_compile_nested_params"

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult(image=roi_img)

    _install_method(monkeypatch, _NestedParamsMethod())
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="enabled",
                type="_test_linear_compile_nested_params",
                params={
                    "thresholds": [1, 2],
                    "nested": {"values": [3, 4]},
                },
            ),
            StepSpec(
                id="disabled",
                type="missing_disabled_step",
                enabled=False,
                params={"ignored": True},
            ),
        ]
    )

    plan = compile_pipeline_spec(spec)
    original_digest = plan.plan_digest
    spec.steps[0].params["thresholds"].append(99)
    spec.steps[0].params["nested"]["values"][0] = 88
    spec.steps[1].enabled = True

    assert plan.compatible is True
    assert tuple(operation.id for operation in plan.operations) == ("enabled",)
    assert plan.output_operation_id == "enabled"
    assert plan.operations[0].canonical_params["thresholds"] == (1, 2)
    assert plan.operations[0].canonical_params["nested"]["values"] == (3, 4)
    assert plan.plan_digest == original_digest
    assert compiled_linear_plan_digest(plan) == original_digest
    assert plan.plan_id == f"linear:{original_digest}"


def test_linear_compiler_binds_final_payload_producers():
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="gamma",
                type="preprocess_gamma",
                params={"gamma": 0.5},
            ),
            StepSpec(
                id="edges",
                type="canny",
                params={"threshold1": 10, "threshold2": 20},
            ),
        ]
    )

    plan = compile_pipeline_spec(spec)
    payloads = _payloads_by_key(plan)

    assert plan.plan_schema_version == "0.2.0"
    assert plan.result_binding.result_sink_id == "linear_result"
    assert plan.result_binding.terminal_operation_id == "edges"
    assert payloads["result:mask"].producer_id == "edges"
    assert payloads["result:mask"].optional is False
    assert payloads["result:mask"].empty_allowed is True
    assert payloads["result:image"].producer_id == "edges"
    assert payloads["result:image"].optional is True
    assert payloads["preview:preview"].producer_id == "edges"
    assert payloads["result:mask"].coordinate_space == "base_roi"


def test_linear_runtime_publishes_compiled_result_outcome():
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="gamma",
                type="preprocess_gamma",
                params={"gamma": 0.5},
            )
        ]
    )
    plan = compile_pipeline_spec(spec)

    frame, _trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(
            np.full((8, 8, 3), 100, dtype=np.uint8)
        ),
        spec,
        compiled_plan=plan,
    )

    assert frame.metrics["compiled_result_binding"] == (
        plan.result_binding.to_dict()
    )
    outcome = frame.metrics["compiled_result_outcome"]
    assert outcome["state"] == "present"
    payloads = {
        payload["key"]: payload
        for payload in outcome["payloads"]
    }
    assert payloads["result:image"]["state"] == "present"
    assert payloads["preview:preview"]["state"] in {
        "absent",
        "present",
    }


def test_compiled_result_outcome_distinguishes_payload_states():
    plan = compile_pipeline_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="edges",
                    type="canny",
                    params={"threshold1": 10, "threshold2": 20},
                )
            ]
        )
    )
    binding = plan.result_binding

    empty = build_compiled_result_outcome(
        binding,
        values_by_sink_port={
            "result:mask": np.zeros((4, 4), dtype=np.uint8),
        },
        producer_statuses={"edges": "ok_empty"},
    )
    absent = build_compiled_result_outcome(
        binding,
        producer_statuses={"edges": "ok"},
    )
    error = build_compiled_result_outcome(
        binding,
        producer_statuses={"edges": "runtime_error"},
    )
    present = build_compiled_result_outcome(
        binding,
        values_by_sink_port={
            "result:mask": np.full((4, 4), 255, dtype=np.uint8),
        },
        producer_statuses={"edges": "ok"},
    )
    states = lambda payload: {
        item["key"]: item["state"]
        for item in payload["payloads"]
    }

    assert states(empty)["result:mask"] == "empty"
    assert states(absent)["result:mask"] == "absent"
    assert states(error)["result:mask"] == "error"
    assert states(present)["result:mask"] == "present"


def test_linear_compile_gate_does_not_normalize_invalid_plan(monkeypatch):
    class _TerminalMethod(BaseCVMethod):
        name = "_LinearCompileTerminal"
        display_name = "Linear Compile Terminal"
        step_type = "_test_linear_compile_terminal"
        terminal_in_pipeline = True

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult(text="done")

    class _DownstreamMethod(BaseCVMethod):
        name = "_LinearCompileAfterTerminal"
        display_name = "Linear Compile After Terminal"
        step_type = "_test_linear_compile_after_terminal"

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult(image=roi_img)

    terminal = _TerminalMethod()
    downstream = _DownstreamMethod()
    _install_method(monkeypatch, terminal)
    _install_method(monkeypatch, downstream)

    def _unexpected_normalization(*args, **kwargs):
        raise AssertionError("invalid plan must stop before default normalization")

    monkeypatch.setattr(
        linear_compiler,
        "merge_params_with_defaults",
        _unexpected_normalization,
    )
    plan = compile_pipeline_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="terminal", type=terminal.step_type, params={}),
                StepSpec(
                    id="downstream",
                    type=downstream.step_type,
                    params={},
                ),
            ]
        )
    )

    assert plan.compatible is False
    assert plan.issue_code == "terminal_sequence_invalid"
    assert plan.operations == ()


def test_linear_runtime_uses_compile_time_params_and_implementation(
    monkeypatch,
):
    calls = []
    spec = PipelineSpec()
    registry = method_registry.active_method_registry()

    class _ReplacementMethod(BaseCVMethod):
        name = "_LinearCompileReplacement"
        display_name = "Linear Compile Replacement"
        step_type = "_test_linear_compile_second"

        def run(self, panel, roi_img, params, *, force_save=False):
            calls.append(("replacement", params.get("value")))
            return CVResult(image=roi_img)

    replacement = _ReplacementMethod()

    class _FirstMethod(BaseCVMethod):
        name = "_LinearCompileFirst"
        display_name = "Linear Compile First"
        step_type = "_test_linear_compile_first"

        def run(self, panel, roi_img, params, *, force_save=False):
            calls.append(("first", None))
            spec.steps[1].params["value"] = 99
            registry._by_step_type[AppMode.GENERAL][
                "_test_linear_compile_second"
            ] = replacement
            return CVResult(image=roi_img)

    class _OriginalSecondMethod(BaseCVMethod):
        name = "_LinearCompileOriginalSecond"
        display_name = "Linear Compile Original Second"
        step_type = "_test_linear_compile_second"

        def run(self, panel, roi_img, params, *, force_save=False):
            calls.append(("original", params.get("value")))
            return CVResult(image=roi_img)

    first = _FirstMethod()
    original_second = _OriginalSecondMethod()
    _install_method(monkeypatch, first)
    _install_method(monkeypatch, original_second)
    spec.steps = [
        StepSpec(id="first", type=first.step_type, params={}),
        StepSpec(
            id="second",
            type=original_second.step_type,
            params={"value": 3},
        ),
    ]

    expected_plan = compile_pipeline_spec(spec)
    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((8, 8, 3), dtype=np.uint8)),
        spec,
    )

    assert calls == [("first", None), ("original", 3)]
    assert [item["id"] for item in trace] == ["first", "second"]
    assert frame.metrics["compiled_plan_schema_version"] == (
        expected_plan.plan_schema_version
    )
    assert frame.metrics["compiled_plan_digest"] == expected_plan.plan_digest


def test_linear_engine_rejects_plan_for_changed_authored_spec():
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="contrast",
                type="preprocess_brightness_contrast",
                params={"alpha": 1.0, "beta": 2},
            )
        ]
    )
    plan = compile_pipeline_spec(spec)
    spec.steps[0].params["beta"] = 9

    with pytest.raises(ValueError, match="does not match"):
        run_pipeline_on_frame_traced(
            CVFrame.from_roi_image(
                np.zeros((8, 8, 3), dtype=np.uint8)
            ),
            spec,
            compiled_plan=plan,
        )
