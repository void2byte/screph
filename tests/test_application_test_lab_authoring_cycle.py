"""The live cycle's oracle rejects memorized positions and false detections."""

from copy import deepcopy
import hashlib
import json

import pytest

from application_test_lab.authoring_cycle.fixture import make_cases, verify_detections
from application_test_lab.authoring_cycle.agent_exchange import AgentCodeSubmission
from application_test_lab.plans import RunPlan


def detection_report():
    cases = make_cases()
    return cases, {"results":[{"case":case.name,"matches":
        [{"bbox":list(case.expected_roi),"score":1.0}] if case.expected_roi else []} for case in cases]}


def test_oracle_accepts_complete_correct_detections():
    cases, report = detection_report()
    evidence = verify_detections(report,cases)
    assert evidence[0]["bbox"] != evidence[1]["bbox"]
    assert evidence[2]["detections"] == 0


@pytest.mark.parametrize("fault",["remembered_position","false_positive","missing_case","wrong_size", "nan", "missing_matches"])
def test_oracle_rejects_incomplete_or_incorrect_final_programs(fault):
    cases, report = detection_report()
    report = deepcopy(report)
    if fault == "remembered_position":
        report["results"][1]["matches"] = report["results"][0]["matches"]
    elif fault == "false_positive":
        report["results"][2]["matches"] = report["results"][0]["matches"]
    elif fault == "missing_case":
        report["results"].pop()
    elif fault == "wrong_size":
        report["results"][0]["matches"][0]["bbox"][2] += 10
    elif fault == "nan":
        report["results"][0]["matches"][0]["bbox"][0] = float("nan")
    else:
        del report["results"][2]["matches"]
    with pytest.raises(AssertionError):
        verify_detections(report,cases)


def test_full_cycle_accepts_typed_canny_parameters_without_changing_canvas_profile():
    plan = RunPlan(("cv.authoring-to-detection.synthetic",),
                   {"cv.authoring-to-detection.synthetic":{"threshold1":30,"threshold2":100}}).validated()
    assert plan.parameters[plan.scenario_ids[0]]["threshold1"] == 30
    with pytest.raises(ValueError):
        RunPlan(plan.scenario_ids,{plan.scenario_ids[0]:{"threshold1":-1}}).validated()


def submit(gate, **overrides):
    receipt = {"format":"screph.test-lab-agent-submission.v1", "request_id":gate.request_id,
               "script":"find_object.py", "sha256":"sha256:"+hashlib.sha256(gate.script.read_bytes()).hexdigest()}
    gate.receipt.write_text(json.dumps(receipt | overrides), encoding="utf-8")


def test_agent_gate_waits_for_explicit_completion_and_checks_exact_revision(tmp_path):
    gate = AgentCodeSubmission(tmp_path)
    gate.prepare()
    assert not gate.ready()
    gate.script.write_text("print('image-based program')\n", encoding="utf-8")
    assert not gate.ready()
    submit(gate)
    assert gate.ready()
    gate.script.write_text("print('changed')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed after submission"):
        gate.ready()


@pytest.mark.parametrize("overrides", [{"request_id":"old"}, {"script":"../other.py"}])
def test_agent_gate_rejects_another_request_or_entry(tmp_path, overrides):
    gate = AgentCodeSubmission(tmp_path)
    gate.script.write_text("pass\n", encoding="utf-8")
    submit(gate, **overrides)
    with pytest.raises(ValueError, match="does not belong"):
        gate.ready()
