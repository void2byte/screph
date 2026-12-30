"""A delayed Qt timeout must not turn an over-budget scenario green."""

from types import SimpleNamespace

from application_test_lab.execution import ScenarioExecution
from application_test_lab.plans import RunPlan
from application_test_lab.runner import ScenarioPlanRunner


class ControlledExecution(ScenarioExecution):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.started = False
        self.cancelled = False
        self.suspended = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True
        self.completed.emit({"cancelled_late": True})

    def suspend_for_model_review(self):
        self.suspended = True

    def resume_from_model_review(self):
        self.suspended = False


def _runner(qtbot, monkeypatch, clock, factory):
    monkeypatch.setattr("application_test_lab.runner.monotonic", lambda: clock[0])
    runner = ScenarioPlanRunner(
        SimpleNamespace(session_tainted=False),
        RunPlan(("app.window-lifecycle",)),
        execution_factory=factory,
    )
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: runner._active is not None or bool(reports))
    return runner, reports


def test_late_completion_fails_before_delayed_qt_timeout(qtbot, monkeypatch):
    clock = [100.0]
    execution = ControlledExecution()
    runner, reports = _runner(qtbot, monkeypatch, clock, lambda *a, **kw: execution)
    assert execution.started

    clock[0] = runner._scenario_deadline_clock + 1.484
    execution.completed.emit({"looks_successful": True})
    qtbot.waitUntil(lambda: bool(reports))

    assert reports[0]["status"] == "failed"
    assert reports[0]["failed"] == 1
    assert reports[0]["passed"] == 0
    assert reports[0]["requires_restart"]
    assert execution.cancelled
    assert "Scenario timed out after" in reports[0]["results"][0]["summary"]
    assert reports[0]["results"][0]["duration_ms"] > 11_000
    execution.completed.emit({"even_later": True})
    assert len(reports) == 1
    assert len(runner._results) == 1


def test_factory_time_counts_against_scenario_wall_budget(qtbot, monkeypatch):
    clock = [100.0]
    execution = ControlledExecution()

    def slow_factory(*args, **kwargs):
        clock[0] += 10.1
        return execution

    runner, reports = _runner(qtbot, monkeypatch, clock, slow_factory)
    qtbot.waitUntil(lambda: bool(reports))
    assert not execution.started
    assert execution.cancelled
    assert reports[0]["failed"] == 1
    assert reports[0]["results"][0]["duration_ms"] > 10_000
    assert runner._scenario_deadline_clock is None


def test_timer_uses_remaining_budget_and_ignores_early_wakeup(qtbot, monkeypatch):
    clock = [100.0]
    execution = ControlledExecution()

    def slow_factory(*args, **kwargs):
        clock[0] += 4
        return execution

    runner, reports = _runner(qtbot, monkeypatch, clock, slow_factory)
    assert execution.started
    assert 0 < runner._scenario_timeout.remainingTime() <= 6_000
    runner._check_scenario_timeout()
    assert runner._active is execution
    assert runner._scenario_timeout.isActive()

    clock[0] = runner._scenario_deadline_clock - 0.1
    execution.completed.emit({})
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["passed"] == 1


def test_user_cancel_remains_cancelled_even_after_deadline(qtbot, monkeypatch):
    clock = [100.0]
    execution = ControlledExecution()
    runner, reports = _runner(qtbot, monkeypatch, clock, lambda *a, **kw: execution)
    clock[0] = runner._scenario_deadline_clock + 1

    runner.cancel()
    qtbot.waitUntil(lambda: bool(reports))

    assert reports[0]["status"] == "cancelled"
    assert reports[0]["cancelled"] == 1
    assert not runner._scenario_timeout.isActive()


def test_model_review_wait_does_not_consume_scenario_deadline(qtbot, monkeypatch):
    clock = [100.0]
    execution = ControlledExecution()
    runner, reports = _runner(qtbot, monkeypatch, clock, lambda *a, **kw: execution)
    original_deadline = runner._scenario_deadline_clock
    clock[0] += 4
    review_budget = SimpleNamespace(snapshot=lambda: {
        "review_pending": {"ready": False}, "active": True, "stopped": None,
    })
    runner._model_budget = review_budget
    runner._poll_model_budget()
    assert runner._model_review_paused and execution.suspended
    assert not runner._scenario_timeout.isActive()

    clock[0] += 20
    runner._resume_model_review()
    assert not execution.suspended
    assert runner._scenario_deadline_clock == original_deadline + 20
    assert runner._scenario_timeout.isActive()

    runner._model_budget = None
    clock[0] = runner._scenario_deadline_clock - 1
    execution.completed.emit({})
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["passed"] == 1
    assert not reports[0]["requires_restart"]
