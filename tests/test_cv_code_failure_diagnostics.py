"""Authored-code failures expose locations, never exception data or paths."""
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.programmable.code_process import CodeExecutionError, execute_code
from screen_selector.cv.programmable.code_worker import _exception_diagnostics
from screen_selector.cv.programmable.wire import (
    RemoteExecutionError, WireError, encode_memory_message, decode_memory_message,
    validate_failure_diagnostics,
)


def test_real_worker_exception_has_only_authored_locations_and_class():
    source = ("def helper():\n"
              "    raise ValueError('PRIVATE C:/secret/input.png image-pixels')\n"
              "def process(inputs):\n"
              "    print('PRIVATE STDOUT')\n"
              "    helper()\n")
    with pytest.raises(CodeExecutionError) as caught:
        execute_code(source, {}, python_executable=sys.executable)
    assert caught.value.code == "execution_error"
    assert caught.value.diagnostics == {
        "exception_type": "builtins.ValueError",
        "locations": [{"source": "<cv-code>", "function": "process", "line": 5},
                      {"source": "<cv-code>", "function": "helper", "line": 2}],
    }
    public = str(caught.value) + json.dumps(caught.value.diagnostics)
    assert all(secret not in public for secret in ("PRIVATE", "C:/", "input.png", "image-pixels", "STDOUT"))


def test_real_opencv_worker_failure_has_numeric_code():
    source = "import cv2\nimport numpy as np\ndef process(inputs):\n    cv2.cvtColor(np.zeros((0,0,3), np.uint8), cv2.COLOR_BGR2GRAY)\n"
    with pytest.raises(CodeExecutionError) as caught:
        execute_code(source, {}, python_executable=sys.executable)
    assert caught.value.diagnostics == {
        "exception_type": "cv2.error",
        "locations": [{"source": "<cv-code>", "function": "process", "line": 4}],
        "opencv_error_code": -215,
    }
    assert caught.value.message == "error"


def test_exception_trace_is_bounded_and_omits_external_frames():
    namespace = {}
    exec(compile("def recurse(n):\n    if n: return recurse(n-1)\n    raise RuntimeError('private')\n", "<cv-code>", "exec"), namespace)
    try:
        namespace["recurse"](30)
    except RuntimeError as exc:
        diagnostics = _exception_diagnostics(exc)
    assert len(diagnostics["locations"]) == 4
    assert diagnostics["locations"][-1]["line"] == 3
    assert all(row["function"] == "recurse" for row in diagnostics["locations"])
    assert validate_failure_diagnostics(diagnostics) == diagnostics


@pytest.mark.parametrize("edit", [
    {"exception_type": "C:/private/failure"},
    {"locations": [{"source": "private.py", "function": "process", "line": 1}]},
    {"locations": [{"source": "<cv-code>", "function": "C:/private", "line": 1}]},
    {"locations": [{"source": "<cv-code>", "function": "process", "line": True}]},
    {"locations": [{"source": "<cv-code>", "function": "process", "line": 1}] * 5},
    {"opencv_error_code": True},
    {"opencv_error_code": 2**31},
    {"message": "private"},
])
def test_failure_wire_rejects_unbounded_or_private_diagnostics(tmp_path, edit):
    diagnostics = {"exception_type": "cv2.error", "locations": [], **edit}
    with pytest.raises(WireError):
        encode_memory_message({}, identity={}, error=dict(code="execution_error", message="error", diagnostics=diagnostics))
    # Independently enforce the same contract against a forged worker document.
    raw = json.loads(encode_memory_message({}, identity={}))
    raw["error"] = dict(code="execution_error", message="error", diagnostics=diagnostics)
    with pytest.raises(WireError) as caught:
        decode_memory_message(json.dumps(raw).encode(), expected_identity={})
    assert not isinstance(caught.value, RemoteExecutionError)


def test_real_failure_reaches_owner_status_failed_read_and_trace_projector():
    from ai_agent.adapters.cv import CVAgentAdapter
    from ai_agent.contracts import ActionRequest, ActionStatus
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
    from test_cv_custom_methods import _params
    from test_ai_agent_cv_workflow import _panel, _start, _spec

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((3, 4, 3), np.uint8)),
        PipelineSpec(steps=[StepSpec(id="successful_step", type="python_code", params=_params()),
                            StepSpec(id="failed_step", type="python_code", params=_params(
                                source="def process(inputs):\n    raise ValueError('PRIVATE C:/image.png')\n"))]),
        allow_custom_execution=True, python_executable=sys.executable,
    )
    diagnostics = frame.issue_data()[0]["details"]["code_failure"]
    assert diagnostics["locations"] == [{"source": "<cv-code>", "function": "process", "line": 2}]
    expected = [{"step_id": "failed_step", "scope": "step", "diagnostics": diagnostics}]
    assert trace[0]["status"] == "ok" and trace[1]["id"] == "failed_step"
    panel, jobs, source = _panel()
    adapter = CVAgentAdapter(panel)
    job_id = _start(adapter)
    jobs.completed.emit(jobs.active_request,
                        SimpleNamespace(request=SimpleNamespace(job_id="runtime-id"), value=SimpleNamespace(frame=frame)),
                        SimpleNamespace(accepted=True, reason="published"))
    status = adapter.apply(ActionRequest("cv.run_status", {"job_id": job_id}), _spec("cv.run_status"))
    assert status.output_payload["state"] == "failed"
    assert status.output_payload["code_failures"] == expected
    failed = adapter.apply(ActionRequest("cv.read_run_result", {"job_id": job_id}), _spec("cv.read_run_result"))
    assert failed.status is ActionStatus.BLOCKED
    assert failed.error_code == "agent.cv.result_not_published"
    assert failed.output_payload["code_failures"] == expected
    output = adapter.tool_output("cv.summarize_runtime_trace", {
        "runtime_trace_summary": {"last_steps": trace, "runtime_text": "PRIVATE runtime text"},
    })
    assert output["code_failures"] == expected
    assert "PRIVATE" not in json.dumps(output)
    assert "image.png" not in json.dumps(failed.output_payload)
    source["source_revision"] += 1
    stale = adapter.apply(ActionRequest("cv.run_status", {"job_id": job_id}), _spec("cv.run_status"))
    assert stale.output_payload["state"] == "stale" and stale.output_payload["code_failures"] == []
    stale_read = adapter.apply(ActionRequest("cv.read_run_result", {"job_id": job_id}), _spec("cv.read_run_result"))
    assert not stale_read.output_payload.get("code_failures")


def test_trace_projector_revalidates_diagnostics_and_caps_evidence():
    from ai_agent.adapters.cv import CVAgentAdapter
    from test_ai_agent_cv_workflow import _panel

    adapter = CVAgentAdapter(_panel()[0])
    diagnostic = {"exception_type": "builtins.ValueError", "locations": []}
    issue = {"code": "execution_error", "message": "PRIVATE", "details": {"code_failure": diagnostic}}
    forged = {"code": "execution_error", "details": {"code_failure": {**diagnostic, "path": "PRIVATE"}}}
    projected = adapter.tool_output("cv.summarize_runtime_trace", {
        "runtime_trace_summary": {"last_steps": [{"issues": [forged, *([issue] * 30)], "title": "PRIVATE"}] * 8},
    })
    assert projected["code_failures"] == [{"step_id": "", "scope": "step", "diagnostics": diagnostic}] * 16
    assert "PRIVATE" not in json.dumps(projected)


def test_single_method_failure_has_explicit_method_scope_without_inferred_step():
    from ai_agent.adapters.cv_workflow import _frame_evidence
    from screen_selector.cv.programmable.failure_evidence import validate_code_failures

    diagnostics = {"exception_type": "builtins.ValueError", "locations": []}
    issue = {"code": "execution_error", "details": {"code_failure": diagnostics}}
    frame = SimpleNamespace(normalized_status=lambda: "runtime_error", issue_data=lambda: [issue], metrics={})
    evidence = _frame_evidence(frame, SimpleNamespace())
    assert evidence["code_failures"] == [{"step_id": "", "scope": "method", "diagnostics": diagnostics}]
    assert validate_code_failures([
        {"step_id": "C:/private", "scope": "step", "diagnostics": diagnostics},
        {"step_id": "untrusted", "scope": "method", "diagnostics": diagnostics},
        {"step_id": "", "scope": [], "diagnostics": diagnostics},
        {"step_id": "", "scope": "method", "diagnostics": {**diagnostics, "stdout": "PRIVATE"}},
    ]) == []
