"""Fault attribution, deterministic replay and failure-safe evidence lifecycle."""

import logging
import sys
import threading
from types import SimpleNamespace

import pytest

from application_test_lab.diagnostics import RuntimeDiagnostics
from application_test_lab.expectations import Expectations
from application_test_lab.execution import ScenarioExecution
from application_test_lab.journal import StepJournal
from application_test_lab.plans import RunPlan
from application_test_lab.replay import replay_plan
from application_test_lab.runner import ScenarioPlanRunner
from application_test_lab.contracts import RUN_REPORT_FORMAT


def test_expected_fault_scope_does_not_swallow_another_error_or_duplicate():
    expected = Expectations()
    with expected.expect("thread", "intentional"):
        assert not expected.consume("thread", "unrelated real error")
        assert expected.consume("thread", "intentional error")
        assert not expected.consume("thread", "intentional duplicate")
    with pytest.raises(AssertionError):
        with expected.expect("thread", "never happened"):
            pass
    assert not expected.consume("thread", "never happened")


def test_diagnostics_observe_forward_and_restore_hooks_without_duplicate_logging(qtbot, monkeypatch):
    forwarded = []
    def old_hook(kind, value, tb):
        forwarded.append(str(value))
        logging.getLogger("old-hook").error("Forwarded", exc_info=(kind, value, tb))
    monkeypatch.setattr(sys, "excepthook", old_hook)
    old_thread = threading.excepthook
    diagnostics = RuntimeDiagnostics()
    diagnostics.start()
    try:
        with diagnostics.expectations.expect("python.exception", "slot marker"):
            sys.excepthook(RuntimeError, RuntimeError("slot marker"), None)
        assert forwarded == ["slot marker"]
        assert len(diagnostics.records) == 1
        assert diagnostics.failures_since(0) == []
        try:
            raise ValueError("real background failure")
        except ValueError:
            logging.getLogger("worker").exception("background failure")
        assert diagnostics.failures_since(0)[0]["kind"] == "logging.exception"
    finally:
        diagnostics.close()
    assert sys.excepthook is old_hook and threading.excepthook is old_thread
    assert not diagnostics.heartbeat.isActive()


def test_diagnostics_keeps_original_record_when_fault_receiver_raises(monkeypatch):
    forwarded = []

    def old_hook(kind, value, tb):
        forwarded.append((kind, str(value)))

    monkeypatch.setattr(sys, "excepthook", old_hook)
    diagnostics = RuntimeDiagnostics()
    diagnostics.start()
    try:
        def emit_failure(_record):
            sys.excepthook(RuntimeError, RuntimeError("receiver has been deleted"), None)

        monkeypatch.setattr(diagnostics, "_emit_fault", emit_failure)
        diagnostics.record("python.exception", "ValueError: original evidence", (ValueError, ValueError("original evidence"), None))

        assert [item["message"] for item in diagnostics.records] == ["ValueError: original evidence"]
        assert "ValueError: original evidence" in diagnostics.records[0]["traceback"]
        assert forwarded == [(RuntimeError, "receiver has been deleted")]
    finally:
        diagnostics.close()


def test_diagnostics_does_not_mask_direct_fault_emission_failure(monkeypatch):
    diagnostics = RuntimeDiagnostics()

    def emit_failure(_record):
        raise AssertionError("test receiver failure")

    monkeypatch.setattr(diagnostics, "_emit_fault", emit_failure)

    with pytest.raises(AssertionError, match="test receiver failure"):
        diagnostics.record("test", "original evidence")

    assert diagnostics.records[0]["message"] == "original evidence"


def test_failed_step_keeps_original_error_when_screenshot_fails(tmp_path):
    journal = StepJournal(tmp_path, scenario_id="canvas.command-sequence", parameters={"seed": 42})
    def failed_capture(_name):
        raise OSError("disk full")
    with pytest.raises(AssertionError, match="frame changed"):
        with journal.step("Undo", "restored frame", screenshot=failed_capture):
            raise AssertionError("frame changed")
    step = journal.steps[0]
    assert step["error"] == "frame changed"
    assert step["screenshot_error"] == "disk full"
    assert step["status"] == "failed" and step["duration_ms"] >= 0
    assert journal.save().endswith("steps.json")


def test_replay_preserves_seed_and_parameters_and_does_not_execute_report_steps():
    plan = RunPlan(("canvas.command-sequence", "canvas.stress"),
                   {"canvas.command-sequence": {"seed": 914, "operations": 13}}, repetitions=3).validated()
    report = {"format": RUN_REPORT_FORMAT, "plan": plan.to_document(),
              "results": [{"steps": ["eval('untrusted report')"]}]}
    assert replay_plan(report) == plan
    one = replay_plan(report, scenario_id="canvas.command-sequence")
    assert one.repetitions == 1 and one.parameters["canvas.command-sequence"]["seed"] == 914
    with pytest.raises(ValueError):
        replay_plan(report, scenario_id="not-in-report")
    report["plan"]["parameters"]["canvas.command-sequence"]["eval"] = "anything"
    with pytest.raises(ValueError):
        replay_plan(report)


@pytest.mark.parametrize("fault", [False, True])
def test_missing_prerequisite_is_blocked_but_cannot_hide_background_failure(qtbot, monkeypatch, fault):
    diagnostics = RuntimeDiagnostics()
    class MissingInput(ScenarioExecution):
        def start(self):
            if fault:
                diagnostics.record("thread.exception", "real fault")
            self.blocked.emit("Model is absent", "No download requested")
        def cancel(self):
            pass
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **k: MissingInput(k["parent"]))
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False, diagnostics=diagnostics),
                                RunPlan(("voice.recognition.external",)))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["status"] == ("failed" if fault else "blocked")
    assert reports[0]["passed"] == 0
    assert reports[0]["blocked"] == (0 if fault else 1)


def test_fault_between_cases_is_not_lost_when_starting_the_next_case(qtbot, monkeypatch):
    diagnostics = RuntimeDiagnostics()
    class Pass(ScenarioExecution):
        def start(self):
            self.completed.emit({})
        def cancel(self):
            self.failed.emit("cancelled", "")
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: Pass(kw["parent"]))
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False, diagnostics=diagnostics),
                                RunPlan(("canvas.coordinates", "canvas.keyboard-focus")))
    reports = []
    def after_result(event):
        if event["event"] == "scenario_completed" and event["result"]["scenario_id"] == "canvas.coordinates":
            diagnostics.record("thread.exception", "late callback from first case")
    runner.event_emitted.connect(after_result)
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: bool(reports))
    assert [r["status"] for r in reports[0]["results"]] == ["passed", "failed"]
    assert "late callback" in reports[0]["results"][1]["error"]
