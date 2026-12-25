"""Measurement correctness and isolation protect optimization decisions."""

from types import SimpleNamespace

import pytest

from application_test_lab.performance import PerformanceRecorder
from application_test_lab.performance_monitor import PerformanceMonitor
from application_test_lab.execution import ScenarioExecution
from application_test_lab.runner import ScenarioPlanRunner
from application_test_lab.plans import RunPlan


def test_percentiles_use_nearest_rank_and_overflow_is_not_a_passing_gate():
    recorder = PerformanceRecorder()
    for value in range(1, 40):
        recorder.observe("selection", value, budget=37)
    metric = recorder.report()["metrics"][0]
    assert (metric["count"], metric["p50"], metric["p95"]) == (39, 20, 38)
    assert metric["within_budget"] is False
    recorder.MAX_SAMPLES = 39
    recorder.observe("selection", 9000, budget=37)
    metric = recorder.report()["metrics"][0]
    assert metric["max"] == 9000 and metric["retained"] == 39
    assert metric["p95"] is None and metric["within_budget"] is None


def test_failed_operation_still_has_measurements(monkeypatch):
    wall = iter((1.0, 1.25))
    cpu = iter((2.0, 2.1))
    monkeypatch.setattr("application_test_lab.performance.perf_counter", lambda: next(wall))
    monkeypatch.setattr("application_test_lab.performance.process_time", lambda: next(cpu))
    recorder = PerformanceRecorder()
    with pytest.raises(RuntimeError, match="original failure"):
        with recorder.measure("dispatch"):
            raise RuntimeError("original failure")
    wall, cpu = recorder.report()["metrics"]
    assert wall["failed"] == cpu["failed"] == 1
    assert wall["max"] == 250 and cpu["max"] == pytest.approx(100)


def test_monitor_captures_final_gui_stall_and_resets_between_scenarios(qtbot, monkeypatch):
    now = [10.0]
    monkeypatch.setattr("application_test_lab.performance_monitor.perf_counter", lambda: now[0])
    monitor = PerformanceMonitor()
    monitor.start(PerformanceRecorder())
    now[0] += 1.1  # No Qt tick before synchronous completion.
    result = monitor.finish()
    assert result["metrics"][0]["max"] == pytest.approx(1000)
    assert not monitor.timer.isActive()
    monitor.start(PerformanceRecorder())
    now[0] += .02
    result = monitor.finish()
    assert result["metrics"][0]["max"] == 0
    assert monitor.finish() is None


def test_monitor_reports_diagnostics_safe_platform_description(monkeypatch):
    monkeypatch.setattr(
        "application_test_lab.performance_monitor.platform_description",
        lambda: "Windows-10.0.26200-SP0",
    )
    monitor = PerformanceMonitor()
    monitor.start(PerformanceRecorder())

    result = monitor.finish()

    assert result["environment"]["platform"] == "Windows-10.0.26200-SP0"


@pytest.mark.parametrize("status", ["passed", "failed", "blocked"])
def test_runner_preserves_metrics_on_every_outcome_and_repetition(qtbot, monkeypatch, status):
    class Measured(ScenarioExecution):
        def start(self):
            self.performance.observe("dispatch", 12)
            if status == "passed":
                self.completed.emit({})
            else:
                getattr(self, "blocked" if status == "blocked" else "failed").emit("reason", "")
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: Measured(kw["parent"]))
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False), RunPlan(("canvas.stress",), repetitions=2))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: bool(reports))
    assert len(reports[0]["results"]) == 2
    for result in reports[0]["results"]:
        assert result["status"] == status
        metrics = result["evidence"]["performance_metrics"]["metrics"]
        assert next(m for m in metrics if m["name"] == "dispatch")["count"] == 1
    assert not runner._performance_monitor.timer.isActive()


def test_results_panel_shows_metrics_and_clears_previous_selection(qtbot):
    from application_test_lab.ui.results_panel import ResultsPanel
    panel = ResultsPanel()
    qtbot.addWidget(panel)
    recorder = PerformanceRecorder()
    recorder.observe("selection", 500, budget=350)
    panel.add_result({"scenario_id": "canvas.stress", "status": "failed",
                      "evidence": {"performance_metrics": recorder.report()}})
    assert panel.performance.table.topLevelItem(0).text(6) == "350.00 !"
    panel.add_result({"scenario_id": "blocked", "status": "blocked"})
    assert panel.performance.table.topLevelItemCount() == 0


def test_cv_worker_metrics_use_shared_scheduler_and_filter_other_panel_owners(qtbot):
    from PySide6.QtCore import QObject, Signal
    from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
    from application_test_lab.journeys.cv import observe_worker
    class Scheduler(QObject):
        job_finished = Signal(object, object)
    scheduler = Scheduler()
    cleanups = []
    ex = SimpleNamespace(panel=SimpleNamespace(context_ports=SimpleNamespace(
        jobs=SimpleNamespace(scheduler=scheduler, owner_id="panel"))),
        performance=PerformanceRecorder(), defer=lambda *args: cleanups.append(args))
    observe_worker(ex)
    result = SimpleNamespace(value=CVApplyWorkerResult(SimpleNamespace(mode="single_method"), None, duration_ms=4),
                             status=SimpleNamespace(value="succeeded"))
    scheduler.job_finished.emit(SimpleNamespace(owner_id="other"), result)
    assert ex.performance.report()["metrics"] == []
    scheduler.job_finished.emit(SimpleNamespace(owner_id="panel"), result)
    assert ex.performance.report()["metrics"][0]["max"] == 4
    for callback, *args in cleanups:
        callback(*args)
    scheduler.job_finished.emit(SimpleNamespace(owner_id="panel"), result)
    assert ex.performance.report()["metrics"][0]["count"] == 1


@pytest.mark.parametrize("terminal", ["cancel", "timeout"])
def test_runner_keeps_partial_metrics_when_stopped(qtbot, monkeypatch, terminal):
    class Waiting(ScenarioExecution):
        def start(self):
            self.performance.observe("partial", 14)
        def cancel(self):
            self.completed.emit({})
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: Waiting(kw["parent"]))
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False), RunPlan(("canvas.stress",)))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: runner._active is not None)
    (runner.cancel if terminal == "cancel" else runner._on_scenario_timeout)()
    qtbot.waitUntil(lambda: bool(reports))
    result = reports[0]["results"][0]
    assert result["status"] == ("cancelled" if terminal == "cancel" else "failed")
    assert next(m for m in result["evidence"]["performance_metrics"]["metrics"] if m["name"] == "partial")["max"] == 14
    assert not runner._performance_monitor.timer.isActive()
