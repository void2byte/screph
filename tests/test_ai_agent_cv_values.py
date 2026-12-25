"""Non-raster CV outputs remain available without copying them into model context."""

from types import SimpleNamespace

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from ai_agent.adapters.cv_workflow import _frame_evidence
from ai_agent.adapters.cv_workflow_schemas import cv_workflow_input_schemas
from screen_selector.cv.programmable.contracts import OperationContract, OperationPort
from screen_selector.cv.programmable.values import CVValuePayload


def test_agent_can_author_a_values_output_using_the_owner_contract():
    contract = OperationContract(
        (OperationPort("image", "image"),),
        (OperationPort("statistics", "values"),),
    ).to_dict()
    payload = {"operations": [{
        "op": "publish_code", "step_id": "statistics", "contract": contract,
        "source": "def process(inputs):\n    return {'statistics': None}\n",
        "expected_source_revision": 0,
    }]}
    validator = Draft202012Validator(cv_workflow_input_schemas()["cv.patch_pipeline_spec"])
    validator.validate(payload)
    contract["outputs"][0]["kind"] = "arbitrary_python_object"
    assert list(validator.iter_errors(payload))


@pytest.mark.parametrize(("value", "classification"), [
    (None, "null"), (False, "boolean"), (0, "number"), ([], "sequence"),
    ({"reading": 7, "label": "Press panel"}, "mapping"),
])
def test_nonvisual_values_have_explicit_presence_in_agent_evidence(value, classification):
    frame = SimpleNamespace(values=CVValuePayload(value), detections=[{"bbox": [1, 2, 5, 7]}])
    evidence = _frame_evidence(frame, SimpleNamespace())
    assert evidence["values_summary"]["classification"] == classification
    assert "value" not in evidence["values_summary"]
    assert "Press panel" not in str(evidence["values_summary"])
    assert evidence["values_present"] is True
    assert evidence["values"] == value and type(evidence["values"]) is type(value)
    assert evidence["detections"] == frame.detections
    frame.values = None
    absent = _frame_evidence(frame, SimpleNamespace())
    assert absent["values_summary"] is None
    assert absent["values_present"] is False and absent["values"] is None


def test_image_content_inside_values_does_not_reach_agent_evidence():
    frame = SimpleNamespace(values=CVValuePayload({"reading": 7, "image_base64": "c2VjcmV0"}))
    evidence = _frame_evidence(frame, SimpleNamespace())
    assert evidence["values"] == {"reading": 7}
    assert evidence["values_projection"]["omitted_count"] == 1
    assert "c2VjcmV0" not in str(evidence)


def test_matrix_output_has_shape_and_dtype_without_becoming_an_image_or_large_tool_output():
    descriptors = np.full((1024, 64), 321, dtype=np.float32)
    evidence = _frame_evidence(SimpleNamespace(values=CVValuePayload(descriptors)), SimpleNamespace())
    assert evidence["values_summary"] == {
        "classification": "ndarray", "dtype": "float32", "shape": [1024, 64], "size": 65536,
    }
    assert "image" not in evidence and "321" not in str(evidence)
    assert len(str(evidence)) < 1500


def test_only_the_owner_value_type_can_produce_a_summary():
    class ForeignValue:
        def summary(self):
            raise AssertionError("The agent must not execute an arbitrary result object")

    evidence = _frame_evidence(SimpleNamespace(values=ForeignValue()), SimpleNamespace())
    assert evidence["values_summary"] is None
