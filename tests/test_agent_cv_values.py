"""Typed CV readings reach Agent evidence without pixel/binary serialization."""
from types import SimpleNamespace
import base64
import json

import numpy as np
import pytest

from screen_selector.cv.programmable.values_projection import project_cv_values
from ai_agent.adapters.cv_workflow import _frame_evidence
from screen_selector.cv.programmable.values import CVValuePayload


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


@pytest.mark.parametrize("payload,present,value", [
    (None, False, None), (CVValuePayload(None), True, None),
    (CVValuePayload(False), True, False), (CVValuePayload(0), True, 0),
    (CVValuePayload(0.0), True, 0.0), (CVValuePayload([]), True, []),
])
def test_explicit_owner_presence_is_not_truthiness(payload, present, value):
    output = project_cv_values(payload)
    assert output["values_present"] is present
    assert output["values"] == value and type(output["values"]) is type(value)
    assert not output["values_projection"]["truncated"]


def test_numeric_hud_values_are_exact_and_independent_of_text():
    readings = {"shield": {"current": 2140, "maximum": 3200, "ratio": 0.66875},
                "armor": {"current": 0, "maximum": 1800},
                "cap": {"current": 74.5, "stable": False, "missing": None},
                "samples": [0, False, None, 7.25]}
    frame = SimpleNamespace(values=CVValuePayload(readings), text="shield=WRONG " * 100,
                            normalized_status=lambda: "ok", metrics={})
    request = SimpleNamespace(roi_rect=(4, 8, 40, 80), execution_recipe_hash="saved-recipe",
        execution_recipe=lambda: SimpleNamespace(lineage=SimpleNamespace(source_revision=17)))
    evidence = _frame_evidence(frame, request)
    assert evidence["values"] == readings and evidence["values_present"]
    assert len(evidence["text"]) == 500
    assert evidence["source_revision"] == 17 and evidence["recipe_hash"] == "saved-recipe"
    assert evidence["roi_rect_source"] == [4.0, 8.0, 40.0, 80.0]
    assert evidence["values_summary"]["classification"] == "mapping"


def test_arrays_and_encoded_image_content_are_explicitly_omitted():
    payload = CVValuePayload({"reading": 7, "matrix": np.ones((20, 30)),
        "image": "never deliver this", "image_base64": "c2VjcmV0",
        "encoded": base64.b64encode(b"hello" * 100).decode("ascii"), "data_url": "data:image/png;base64,c2VjcmV0",
        "uri": " data:application/octet-stream;base64,c2VjcmV0",
        "sequence": [42, np.zeros(4), None]})
    output = project_cv_values(payload)
    assert output["values"] == {"reading": 7, "sequence": [42, None, None]}
    metadata = output["values_projection"]
    assert metadata["truncated"] and metadata["omitted_reasons"]["array_payload"] == 2
    assert "never deliver" not in encoded(output).decode()
    assert "c2VjcmV0" not in encoded(output).decode()
    assert any(row["path"] == "/sequence/1" for row in metadata["omitted_paths"])


def test_root_array_remains_present_without_array_elements():
    output = project_cv_values(CVValuePayload(np.arange(12)))
    assert output["values_present"] and output["values"] is None
    assert output["values_projection"]["omitted_reasons"] == {"array_payload": 1}


def test_complete_readings_exceed_former_projection_limits_without_data_loss():
    nested = {"value": 42}
    for _ in range(12):
        nested = {"nested": nested}
    readings = {f"reading-{index}": "Показание: " * 500 for index in range(100)}
    readings.update({"key-" + "длинный" * 40: nested, "samples": list(range(1000)),
        "provenance": {"source": "Press panel", "revision": 260}})
    payload = CVValuePayload(readings)
    output = project_cv_values(payload)
    assert output["values"] == readings
    assert len(encoded(output["values"])) > 16384
    assert output["values_projection"] == {"truncated": False, "omitted_count": 0,
        "omitted_reasons": {}, "omitted_paths": [], "sequence_omissions_use_null": True}
    payload.value["samples"].append(9999)
    assert output["values"]["samples"] == list(range(1000))


def test_long_plain_text_with_base64_like_prefix_is_preserved_in_full():
    text = "A" * 4096 + ": plain text."
    output = project_cv_values(CVValuePayload(text))
    assert output["values"] == text
    assert not output["values_projection"]["truncated"]


def test_every_omission_has_a_complete_escaped_path():
    key = "long/path~" * 20
    output = project_cv_values(CVValuePayload({key: [np.zeros(1) for _ in range(80)]}))
    metadata = output["values_projection"]
    assert output["values"] == {key: [None] * 80}
    assert metadata["omitted_count"] == 80
    assert metadata["omitted_reasons"] == {"array_payload": 80}
    prefix = "/" + key.replace("~", "~0").replace("/", "~1")
    assert metadata["omitted_paths"] == [
        {"path": prefix + "/" + str(index), "reason": "array_payload", "count": 1}
        for index in range(80)]


def test_mutated_cycles_are_omitted_without_rejecting_shared_acyclic_values():
    shared = {"reading": [0, False, None]}
    sequence = [shared]
    value = {"first": shared, "second": shared, "sequence": sequence}
    value["cycle"] = value
    sequence.append(sequence)
    payload = CVValuePayload(None)
    object.__setattr__(payload, "value", value)
    output = project_cv_values(payload)
    assert output["values"] == {"first": shared, "second": shared, "sequence": [shared, None]}
    assert output["values_projection"]["omitted_reasons"] == {"cyclic_payload": 2}
    assert [row["path"] for row in output["values_projection"]["omitted_paths"]] == [
        "/sequence/1", "/cycle"]
    output["values"]["first"]["reading"].append(7)
    assert output["values"]["second"] == shared
    assert shared["reading"] == [0, False, None]
    encoded(output)


def test_mutated_deep_payload_has_no_projection_depth_cap():
    value = 42
    for _ in range(1500):
        value = [value]
    payload = CVValuePayload(None)
    object.__setattr__(payload, "value", value)
    output = project_cv_values(payload)
    projected = output["values"]
    for _ in range(1500):
        projected = projected[0]
    assert projected == 42
    assert not output["values_projection"]["truncated"]


def test_untyped_or_mutated_non_finite_payload_is_not_exported():
    assert not project_cv_values({"raw": "untyped"})["values_present"]
    payload = CVValuePayload(0)
    object.__setattr__(payload, "value", {"number": float("inf"), "raw": b"hidden",
        "too_large": 2**63, "other": object(), 1: "invalid key"})
    output = project_cv_values(payload)
    assert output["values"] == {}
    assert output["values_projection"]["truncated"]
    assert output["values_projection"]["omitted_reasons"] == {"non_finite_number": 1,
        "binary_payload": 1, "integer_range": 1, "unsupported_payload": 1, "mapping_key": 1}
    encoded(output)


def test_read_run_result_keeps_current_source_guard_and_delivers_numeric_values():
    from ai_agent.adapters.cv import CVAgentAdapter
    from ai_agent.contracts import ActionRequest, ActionStatus
    from tests.test_ai_agent_cv_workflow import _panel, _spec, _start

    panel, jobs, source = _panel()
    adapter = CVAgentAdapter(panel)
    job_id = _start(adapter)
    frame = SimpleNamespace(values=CVValuePayload({"shield": 31, "armor": 0, "cap": False}),
        normalized_status=lambda: "ok", text="short", metrics={})
    panel._last_execution_recipe_hash = "recipe-A"
    jobs.completed.emit(jobs.active_request, SimpleNamespace(request=SimpleNamespace(job_id="runtime-id"),
        value=SimpleNamespace(frame=frame)), SimpleNamespace(accepted=True, reason="published"))
    result = adapter.apply(ActionRequest("cv.read_run_result", {"job_id": job_id}), _spec("cv.read_run_result"))
    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["values"] == {"shield": 31, "armor": 0, "cap": False}
    source["source_revision"] = 99
    assert adapter.apply(ActionRequest("cv.read_run_result", {"job_id": job_id}),
        _spec("cv.read_run_result")).error_code == "agent.cv.result_stale"


def test_current_publication_reuses_values_projection_and_rechecks_publication_guard():
    from ai_agent.adapters.cv_current_publication import CVCurrentPublicationActions

    request = SimpleNamespace(owner_id="owner", mode="numeric", ui_mode="single_method", roi_rect=(),
        execution_recipe_hash="recipe", execution_recipe=lambda: SimpleNamespace(
            lineage=SimpleNamespace(source_revision=9, canonical_source_ref="exact-source")))
    handle = SimpleNamespace(publication_id="published", worker=SimpleNamespace(request=request,
        frame=SimpleNamespace(values=CVValuePayload(0), normalized_status=lambda: "ok")),
        publication=SimpleNamespace(run_id="run", run_kind="explicit", runtime="cv", project_id="project",
            project_generation=2, recipe_digest="recipe", context_digest="context"),
        observation=SimpleNamespace(parameter_revision="params"))
    calls = []
    actions = CVCurrentPublicationActions(None, None)
    actions._port = SimpleNamespace(require_current=lambda identity: calls.append(identity))
    output = actions._describe(handle)
    assert output["result"]["values"] == 0 and output["result"]["values_present"]
    assert output["source_revision"] == 9 and calls == ["published"]
    def stale(_identity):
        raise ValueError("owner source changed")
    actions._port.require_current = stale
    with pytest.raises(ValueError, match="owner source changed"):
        actions._describe(handle)
