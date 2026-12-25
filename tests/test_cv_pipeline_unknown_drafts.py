from __future__ import annotations

import math
import json

import pytest

from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    PipelineSpecValidationError,
    StepSpec,
    deserialize_pipeline_spec_strict,
    serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.mutation_service import clone_pipeline_spec


def test_disabled_unknown_step_round_trips_as_opaque_authoring_data() -> None:
    params = {
        "future_option": {"thresholds": [1, 2], "enabled": True},
        "opaque_value": "preserve-me",
        " unknown key ": "preserve-spaces-too",
    }
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="future-step",
                type="future_method_v9",
                enabled=False,
                params=params,
            )
        ]
    )

    payload = serialize_pipeline_spec(spec)
    restored = deserialize_pipeline_spec_strict(json.loads(json.dumps(payload)))
    cloned = clone_pipeline_spec(spec)

    assert payload["steps"][0]["type"] == "future_method_v9"
    assert payload["steps"][0]["enabled"] is False
    assert payload["steps"][0]["params"] == params
    assert restored.steps[0].params == params
    assert not restored.metadata.get("legacy_fields_removed")
    assert serialize_pipeline_spec(restored)["steps"][0]["params"] == params
    cloned.steps[0].params["future_option"]["thresholds"].append(3)
    assert spec.steps[0].params["future_option"]["thresholds"] == [1, 2]


def test_enabling_unknown_step_still_fails_closed() -> None:
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="future-step",
                type="future_method_v9",
                enabled=True,
                params={"future_option": 1},
            )
        ]
    )

    with pytest.raises(PipelineSpecValidationError, match="future_method_v9"):
        serialize_pipeline_spec(spec)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_disabled_unknown_step_rejects_non_finite_opaque_values(value) -> None:
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="future-step",
                type="future_method_v9",
                enabled=False,
                params={"future_option": value},
            )
        ]
    )

    with pytest.raises(PipelineSpecValidationError, match="non-finite"):
        serialize_pipeline_spec(spec)


@pytest.mark.parametrize(
    "params",
    [
        {1: "non-string key"},
        {"unsupported": object()},
    ],
)
def test_disabled_unknown_step_rejects_non_portable_values(params) -> None:
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="future-step",
                type="future_method_v9",
                enabled=False,
                params=params,
            )
        ]
    )

    with pytest.raises(PipelineSpecValidationError, match="Opaque step params"):
        serialize_pipeline_spec(spec)


def test_disabled_unknown_step_rejects_excessive_nesting() -> None:
    nested = value = {}
    for _ in range(13):
        value["nested"] = {}
        value = value["nested"]
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="future-step",
                type="future_method_v9",
                enabled=False,
                params=nested,
            )
        ]
    )

    with pytest.raises(PipelineSpecValidationError, match="nesting limit"):
        serialize_pipeline_spec(spec)
