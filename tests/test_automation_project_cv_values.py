"""Public saved-project replay exposes the owner's detached typed readings."""
from dataclasses import FrozenInstanceError
import hashlib
import json

import numpy as np
import pytest

from automation_runtime import evaluate_project_cv
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.programmable.values import CVValuePayload
from tests.test_automation_project_cv import _project


def _replay(tmp_path, monkeypatch, payload, *, full_image=True):
    project = _project(tmp_path, full_image=full_image)
    pixels = np.zeros((160, 200, 3), dtype=np.uint8)
    pixels[15:35, 20:50] = 111
    calls, frames = [], []

    def owner_result(**arguments):
        calls.append(arguments)
        frame = CVFrame.from_roi_image(arguments["roi_img"], source_identity=arguments["input_identity"])
        frame.values = payload
        frame.text = "shield=999 (text is not numeric authority)"
        frame.status = "ok"
        frame.detections = [{"bbox": [1, 2, 5, 6], "score": 0.9, "label": "observed"}]
        frames.append(frame)
        return frame

    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame", owner_result)
    before_project = project.read_bytes()
    before_pixels = pixels.copy()
    observation = evaluate_project_cv(project, "stable-area-uuid", pixels)
    assert project.read_bytes() == before_project
    assert np.array_equal(pixels, before_pixels)
    assert len(calls) == 1
    return project, pixels, observation, frames[0], calls[0]


@pytest.mark.parametrize("payload,present,value", [
    (None, False, None), (CVValuePayload(None), True, None),
    (CVValuePayload(False), True, False), (CVValuePayload(0), True, 0),
    (CVValuePayload(0.0), True, 0.0), (CVValuePayload([]), True, []),
])
def test_public_observation_and_dict_preserve_explicit_presence(tmp_path, monkeypatch, payload, present, value):
    _project_path, _pixels, observation, _frame, _call = _replay(tmp_path, monkeypatch, payload)
    assert observation.values_present is present
    assert observation.values == value and type(observation.values) is type(value)
    output = observation.to_dict()
    assert output["values_present"] is present
    assert output["values"] == value and type(output["values"]) is type(value)
    assert not output["values_projection"]["truncated"]
    json.dumps(output, allow_nan=False)


def test_nested_numeric_owner_observation_and_export_have_independent_snapshots(tmp_path, monkeypatch):
    readings = CVValuePayload({"shield": {"current": 31, "maximum": 100},
        "armor": {"current": 0, "online": False}, "cap": [74.5, None]})
    _project_path, _pixels, observation, _frame, _call = _replay(tmp_path, monkeypatch, readings)
    assert observation.values["shield"]["current"] == 31
    assert observation.values["armor"] == {"current": 0, "online": False}
    readings.value["shield"]["current"] = 900
    readings.value["cap"].append(999)
    assert observation.values["shield"]["current"] == 31
    assert observation.values["cap"] == [74.5, None]
    output = observation.to_dict()
    output["values"]["shield"]["current"] = -1
    output["values"]["cap"].append(888)
    output["values_projection"]["omitted_reasons"]["consumer edit"] = 1
    output["values_projection"]["omitted_paths"].append({"path": "/consumer edit"})
    assert observation.values["shield"]["current"] == 31
    assert observation.values["cap"] == [74.5, None]
    assert observation.values_projection["omitted_reasons"] == {}
    assert observation.values_projection["omitted_paths"] == []
    assert observation.to_dict()["values"]["shield"]["current"] == 31
    # A consumer can edit its own JSON-friendly observation snapshot without
    # acquiring authority to mutate the CV owner's source payload.
    observation.values["armor"]["current"] = 17
    assert readings.value["armor"]["current"] == 0


def test_typed_values_do_not_change_frozen_source_project_or_binding_identity(tmp_path, monkeypatch):
    project, pixels, observation, _frame, call = _replay(tmp_path, monkeypatch,
        CVValuePayload({"shield": 10}), full_image=False)
    saved = json.loads(project.read_bytes())
    binding = saved["gui_elements"][0]["properties"]["cv_compute_binding"]
    digest = hashlib.sha256(pixels.tobytes()).hexdigest()
    assert observation.project_sha256 == hashlib.sha256(project.read_bytes()).hexdigest()
    assert observation.binding_sha256 == hashlib.sha256(json.dumps(binding, sort_keys=True,
        separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
    assert observation.frame_sha256 == digest
    assert observation.input_roi_xyxy == (20, 20, 80, 60)
    assert call["input_identity"] == {"runtime_frame_sha256": digest,
        "project_id": saved["project_info"]["project_id"], "subject_id": "area-1"}
    provenance = observation.source_regions[0]["provenance"]
    assert provenance["runtime_frame_sha256"] == digest
    assert provenance["input_roi_xyxy"] == [20, 20, 80, 60]
    assert observation.source_regions[0]["bbox_xyxy"] == [21, 22, 25, 26]
    with pytest.raises(FrozenInstanceError):
        observation.frame_sha256 = "forged"
    with pytest.raises(FrozenInstanceError):
        observation.coordinate_mapping = "forged"
    pixels.fill(255)
    assert observation.frame_sha256 == digest


def test_runtime_omits_array_image_and_base64_with_explicit_metadata(tmp_path, monkeypatch):
    payload = CVValuePayload({"shield": 31, "matrix": np.ones((10, 20)),
        "image": "hidden pixel content", "encoded": "A" * 256,
        "samples": [0, np.zeros(3), None]})
    _project_path, _pixels, observation, _frame, _call = _replay(tmp_path, monkeypatch, payload)
    output = observation.to_dict()
    assert output["values_present"]
    assert output["values"] == {"shield": 31, "samples": [0, None, None]}
    assert output["values_projection"]["truncated"]
    assert output["values_projection"]["omitted_reasons"]["array_payload"] == 2
    rendered = json.dumps(output, allow_nan=False)
    assert "hidden pixel content" not in rendered and "A" * 128 not in rendered
    output["values_projection"]["omitted_paths"][0]["reason"] = "consumer edit"
    assert observation.values_projection["omitted_paths"][0]["reason"] != "consumer edit"


def test_runtime_preserves_complete_readings_above_former_projection_limits(tmp_path, monkeypatch):
    readings = {f"reading-{index}": "Числовое показание: " * 100 for index in range(100)}
    readings["samples"] = list(range(1000))
    readings["provenance"] = {"source": "Press panel", "revision": 260}
    payload = CVValuePayload(readings)
    _project_path, _pixels, observation, _frame, _call = _replay(tmp_path, monkeypatch, payload)
    output = observation.to_dict()
    assert observation.values == readings and output["values"] == readings
    assert not output["values_projection"]["truncated"]
    assert output["values_projection"]["omitted_count"] == 0
    assert "limits" not in output["values_projection"]
    assert len(json.dumps(output["values"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 16384
