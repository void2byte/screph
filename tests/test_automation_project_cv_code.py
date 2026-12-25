"""Saved linear code replay uses actual CV subprocess and explicit admission."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from automation_runtime import ProjectCVError, evaluate_project_cv
from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
from screen_selector.cv.programmable.contracts import default_params, publish_source
from tests.test_automation_project_cv import _project

SOURCE = (
    "def process(inputs):\n"
    "    return {'image': 255 - inputs['image'], "
    "'detections': [{'bbox': [1, 2, 5, 6], 'label': 'unit', 'score': 1.0}]}\n"
)


def test_prepared_snapshot_does_not_cache_custom_execution_authority(tmp_path):
    from automation_runtime.project_cv import prepare_project_cv
    prepared = prepare_project_cv(_saved_code(tmp_path))
    frame = np.zeros((80, 100, 3), dtype=np.uint8)
    admitted = prepared.evaluate("area-1", frame, allow_custom_execution=True, python_executable=sys.executable)
    assert admitted.status == "ok"
    with pytest.raises(ProjectCVError, match="custom_execution_not_authorized"):
        prepared.evaluate("area-1", frame, python_executable=sys.executable)


def _saved_code(tmp_path, *, trusted=True, edit=None, enabled=True):
    path = _project(tmp_path)
    project = json.loads(path.read_text(encoding="utf-8"))
    params = default_params("python_code")
    params["contract"] = {"version": 1, "inputs": [{"key": "image", "kind": "image"}],
                          "outputs": [{"key": "image", "kind": "image"},
                                      {"key": "detections", "kind": "detections"}]}
    params = publish_source(params, SOURCE)
    params["trusted_code"] = trusted
    if edit:
        params.update(edit)
    code = new_step("python_code", params)
    code.enabled = enabled
    binding = project["gui_elements"][0]["properties"]["cv_compute_binding"]
    binding.update(mode="Pipeline", ui_mode="pipeline_linear", params={},
                   pipeline=serialize_pipeline_spec(PipelineSpec(steps=[new_step("canny"), code])))
    path.write_text(json.dumps(project), encoding="utf-8")
    return path


@pytest.mark.parametrize("configuration,arguments,error", [
    ({}, {}, "custom_execution_not_authorized"),
    ({"trusted": False}, {"allow_custom_execution": True, "python_executable": sys.executable}, "saved_code_not_reviewed"),
    ({"edit": {"source": SOURCE + "# tampered\n"}}, {"allow_custom_execution": True, "python_executable": sys.executable}, "saved_code_publication_invalid"),
    ({"edit": {"source_contract_digest": "f" * 64}}, {"allow_custom_execution": True, "python_executable": sys.executable}, "saved_code_publication_invalid"),
    ({}, {"allow_custom_execution": True}, "saved_code_runtime_required"),
    ({}, {"allow_custom_execution": True, "python_executable": "relative-python.exe"}, "saved_code_runtime_invalid"),
    ({}, {"allow_custom_execution": 1, "python_executable": sys.executable}, "custom_execution_not_authorized"),
])
def test_saved_code_preflight_rejects_before_any_step(tmp_path, monkeypatch, configuration, arguments, error):
    path = _saved_code(tmp_path, **configuration)

    def unexpected_run(**_kwargs):
        pytest.fail("The entire saved code pipeline must preflight before any step executes.")

    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame", unexpected_run)
    with pytest.raises(ProjectCVError, match=error):
        evaluate_project_cv(path, "area-1", np.zeros((80, 100, 3), dtype=np.uint8), **arguments)


def test_saved_code_requires_existing_exact_executable(tmp_path, monkeypatch):
    path = _saved_code(tmp_path)
    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame",
                        lambda **_kwargs: pytest.fail("Invalid runtime must fail preflight."))
    with pytest.raises(ProjectCVError, match="saved_code_runtime_unavailable"):
        evaluate_project_cv(path, "area-1", np.zeros((80, 100, 3), dtype=np.uint8),
                            allow_custom_execution=True, python_executable=str(tmp_path / "missing.exe"))


def test_saved_published_code_replays_through_actual_selected_child_process(tmp_path):
    path = _saved_code(tmp_path)
    before = path.read_bytes()
    observation = evaluate_project_cv(path, "area-1", np.zeros((80, 100, 3), dtype=np.uint8),
                                      allow_custom_execution=True, python_executable=sys.executable)
    assert observation.status == "ok", observation.issues
    assert observation.detections[0]["label"] == "unit"
    assert observation.source_regions[0]["bbox_xyxy"] == [1, 2, 5, 6]
    assert observation.coordinate_mapping == "identity"
    assert observation.ui_mode == "pipeline_linear"
    assert observation.input_scope == "full_frame"
    assert observation.code_failures == () and observation.to_dict()["code_failures"] == []
    assert path.read_bytes() == before


def test_disabled_code_does_not_require_custom_execution_or_runtime(tmp_path):
    path = _saved_code(tmp_path, trusted=False, enabled=False)
    observation = evaluate_project_cv(path, "area-1", np.zeros((80, 100, 3), dtype=np.uint8))
    assert observation.status == "ok"
    assert not observation.detections


def test_saved_two_code_steps_expose_exact_failed_step_through_public_runtime(tmp_path):
    path = _saved_code(tmp_path)
    project = json.loads(path.read_text(encoding="utf-8"))
    binding = project["gui_elements"][0]["properties"]["cv_compute_binding"]
    from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict

    first = deserialize_pipeline_spec_strict(binding["pipeline"]).steps[-1]
    first.id = "first_code"
    params = publish_source(first.params, "def process(inputs):\n    raise ValueError('PRIVATE C:/image.png pixels')\n")
    params["trusted_code"] = True
    second = new_step("python_code", params)
    second.id = "second_code"
    binding["pipeline"] = serialize_pipeline_spec(PipelineSpec(steps=[first, second]))
    path.write_text(json.dumps(project), encoding="utf-8")
    before = path.read_bytes()
    observation = evaluate_project_cv(path, "area-1", np.zeros((80, 100, 3), dtype=np.uint8),
                                      allow_custom_execution=True, python_executable=sys.executable)
    expected = {"scope": "step", "step_id": "second_code", "diagnostics": {
        "exception_type": "builtins.ValueError",
        "locations": [{"source": "<cv-code>", "function": "process", "line": 2}],
    }}
    assert observation.status == "runtime_error"
    assert observation.code_failures == (expected,)
    public = observation.to_dict()
    assert public["code_failures"] == [expected]
    assert public["issues"][0]["message"] == "ValueError"
    assert set(public["issues"][0]) == {"status", "code", "message", "source"}
    assert "PRIVATE" not in json.dumps(public) and "image.png" not in json.dumps(public)
    assert path.read_bytes() == before

    # The frozen observation contains mutable JSON containers: public conversion
    # repeats finite owner validation rather than exposing later additions.
    from dataclasses import replace
    bounded = replace(observation, code_failures=(expected,) * 25)
    assert len(bounded.to_dict()["code_failures"]) == 16
    forged = replace(observation, code_failures=({**expected, "stdout": "PRIVATE"},))
    assert forged.to_dict()["code_failures"] == []


def test_public_runtime_omits_unknown_private_issue_details(tmp_path, monkeypatch):
    from screen_selector.cv.methods.core.types import CVFrame, CVIssue

    path = _project(tmp_path)
    frame = CVFrame.from_roi_image(np.zeros((80, 100, 3), dtype=np.uint8))
    frame.issues = (CVIssue("known error", code="unknown_runtime_failure", details={
        "path": "PRIVATE", "stdout": "PRIVATE", "code_failure": {"payload": "PRIVATE"},
    }),)
    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame", lambda **kwargs: frame)
    public = evaluate_project_cv(path, "area-1", np.zeros((80, 100, 3), dtype=np.uint8)).to_dict()
    assert public["code_failures"] == []
    assert public["issues"][0]["code"] == "unknown_runtime_failure"
    assert set(public["issues"][0]) == {"status", "code", "message", "source"}
    assert "PRIVATE" not in json.dumps(public)
