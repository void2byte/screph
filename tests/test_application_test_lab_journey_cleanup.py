"""Cleanup outcomes through the real runner, without bootstrapping Screph UI.

The fixture supplies only the journey's owned state. Production generator,
ExitStack, restoration audit, terminal signals and plan admission stay real.
"""

import json
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from application_test_lab.plans import RunPlan
from application_test_lab.runner import ScenarioPlanRunner


class ScopedJourney(LiveJourneyExecution):
    def start(self):
        # Exercise lifecycle independently of Selector startup and external IO.
        self.output.mkdir(parents=True)
        self.flow = self.journey(self)
        self.timer.start()


def run_scoped_journey(tmp_path, journey):
    context = SimpleNamespace(workspace_root=tmp_path, session_tainted=False)
    executions, reports, events = [], [], []

    def factory(scenario_id, context, *, parameters, parent):
        def next_journey(ex):
            yield None

        execution = ScopedJourney(
            context, scenario_id=scenario_id, parameters=parameters,
            journey=journey if not executions else next_journey,
            parent=parent, read_only=True, manage_canvas=False,
        )
        executions.append(execution)
        return execution

    runner = ScenarioPlanRunner(
        context, RunPlan(("canvas.resize", "canvas.move-undo")),
        execution_factory=factory,
    )
    runner.completed.connect(reports.append)
    runner.event_emitted.connect(events.append)
    runner.start()
    return runner, context, executions, reports, events


@pytest.mark.parametrize("terminal", ["completed", "blocked"])
@pytest.mark.parametrize("cleanup_fault", [None, "exception", "restoration"])
def test_cleanup_failure_overrides_success_or_block_and_prevents_session_reuse(
    qtbot, tmp_path, terminal, cleanup_fault,
):
    """A missing prerequisite cannot hide cleanup failure (Test Lab/SYS-P02)."""
    state = {"value": "original"}
    calls = []

    def journey(ex):
        ex.audit.watch("owned_state", lambda: state["value"])

        def restore():
            calls.append("restore")
            if cleanup_fault != "restoration":
                state["value"] = "original"
            if cleanup_fault == "exception":
                raise RuntimeError("owned cleanup failed")

        ex.defer(calls.append, "first resource released")
        ex.defer(restore)
        ex.defer(calls.append, "last resource released")
        state["value"] = "temporary"
        try:
            ex.check("change owned state", "temporary", state["value"])
            yield None
            if terminal == "blocked":
                raise PrerequisiteUnavailable("required fixture absent")
        finally:
            calls.append("generator closed")

    runner, context, executions, reports, events = run_scoped_journey(tmp_path, journey)
    try:
        qtbot.waitUntil(lambda: bool(reports), timeout=30_000)
        report, = reports
        result = report["results"][0]
        failed_cleanup = cleanup_fault is not None
        expected_status = "failed" if failed_cleanup else terminal.replace("completed", "passed")
        assert report["status"] == result["status"] == expected_status
        assert report["failed"] == int(failed_cleanup)
        assert report["blocked"] == int(terminal == "blocked" and not failed_cleanup)
        assert report["passed"] == (0 if failed_cleanup else 1 + int(terminal == "completed"))
        assert report["skipped"] == int(failed_cleanup)
        assert len(executions) == (1 if failed_cleanup else 2)
        assert context.session_tainted is failed_cleanup
        assert report["requires_restart"] is failed_cleanup
        assert calls == ["generator closed", "last resource released", "restore", "first resource released"]
        assert state["value"] == ("temporary" if cleanup_fault == "restoration" else "original")
        if terminal == "blocked":
            assert "required fixture absent" in result["error"]
        if cleanup_fault == "exception":
            assert "owned cleanup failed" in result["error"]
            assert "RuntimeError: owned cleanup failed" in result["details"]
        if cleanup_fault == "restoration":
            assert "State was not restored: owned_state" in result["error"]
            assert result["evidence"]["restoration"] == [
                {"name": "owned_state", "expected": "original", "actual": "temporary", "passed": False},
            ]
        journal = json.loads((executions[0].output / "steps.json").read_text(encoding="utf-8"))
        assert journal["steps"] == result["evidence"]["steps"]
        assert journal["steps"][0]["actual"] == "temporary"
        assert "performance_metrics" in result["evidence"]
        assert len([event for event in events if event["event"] == "run_completed"]) == 1
        assert not runner.is_running and not runner._scenario_timeout.isActive()
        assert all(ex.done and not ex.timer.isActive() for ex in executions)
    finally:
        runner.cancel()
        runner.deleteLater()


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_cancel_closes_suspended_generator_and_all_owned_callbacks_once(
    qtbot, tmp_path, cleanup_fails,
):
    calls = []
    state = {"value": "original"}

    def journey(ex):
        ex.audit.watch("owned_state", lambda: state["value"])

        def restore():
            calls.append("restore")
            state["value"] = "original"
            if cleanup_fails:
                raise RuntimeError("cancel cleanup failed")

        ex.defer(calls.append, "first resource released")
        ex.defer(restore)
        ex.defer(calls.append, "last resource released")
        try:
            state["value"] = "temporary"
            yield ex.wait(lambda: False, "wait until cancelled", seconds=60)
            calls.append("unauthorized continuation")
        finally:
            calls.append("generator closed")

    runner, context, executions, reports, events = run_scoped_journey(tmp_path, journey)
    try:
        qtbot.waitUntil(lambda: bool(executions) and executions[0].waiting is not None, timeout=30_000)
        runner.cancel()
        qtbot.waitUntil(lambda: bool(reports), timeout=30_000)
        report, = reports
        result, = report["results"]
        assert report["status"] == result["status"] == "cancelled"
        assert report["passed"] == report["blocked"] == 0
        assert report["cancelled"] == report["skipped"] == 1
        assert report["requires_restart"] is cleanup_fails
        assert context.session_tainted is cleanup_fails
        assert len(executions) == 1 and state["value"] == "original"
        assert calls == ["generator closed", "last resource released", "restore", "first resource released"]
        assert "Live journey cancelled" in result["error"]
        if cleanup_fails:
            assert "cancel cleanup failed" in result["error"]
            assert "RuntimeError: cancel cleanup failed" in result["details"]
        else:
            assert all(check["passed"] for check in result["evidence"]["restoration"])
        # A duplicate cancel and queued late signals cannot resume or rewrite it.
        before = json.dumps(report, sort_keys=True)
        executions[0].cancel()
        executions[0].completed.emit({"late_success": True})
        executions[0].blocked.emit("late block", "")
        runner.cancel()
        qtbot.wait(100)
        assert len(reports) == 1 and json.dumps(report, sort_keys=True) == before
        assert calls == ["generator closed", "last resource released", "restore", "first resource released"]
        assert len([event for event in events if event["event"] == "scenario_completed"]) == 1
        assert len([event for event in events if event["event"] == "run_completed"]) == 1
        assert not runner.is_running and not runner._scenario_timeout.isActive()
        assert executions[0].done and not executions[0].timer.isActive()
    finally:
        runner.cancel()
        runner.deleteLater()


def test_start_refused_by_unsaved_parameters_restores_what_was_changed_before_it(qapp, tmp_path):
    calls = []
    panel = SimpleNamespace(_params_dirty=True, last_roi=object())
    selector = SimpleNamespace(canvas_controller=object(), cv_panel_widget=panel)
    execution = LiveJourneyExecution(
        SimpleNamespace(workspace_root=tmp_path, ensure_selector=lambda: selector),
        scenario_id="canvas.resize", parameters={}, journey=None,
        before_selector=lambda ex: ex.defer(calls.append, "restored"),
    )
    with pytest.raises(PrerequisiteUnavailable):
        execution.start()
    assert calls == ["restored"]
    assert panel._params_dirty is True
