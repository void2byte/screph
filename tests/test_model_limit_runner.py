"""A budget decision pauses live execution without being an unexpected dialog."""

from dataclasses import replace
from threading import Thread
from types import SimpleNamespace

from application_test_lab.dialog_guard import LiveDialogGuard
from application_test_lab.execution import ScenarioExecution
from application_test_lab.model_budget import ModelBudget, ModelLimits
from application_test_lab.plans import RunPlan
from application_test_lab.runner import ScenarioPlanRunner


class WaitingExecution(ScenarioExecution):
    pauses = 0
    resumes = 0

    def start(self):
        pass

    def suspend_for_model_review(self):
        self.pauses += 1

    def resume_from_model_review(self):
        self.resumes += 1

    def cancel(self):
        self.failed.emit("stopped", "")


def test_runner_preserves_wait_then_resumes_and_records_permanent_disable(qtbot, tmp_path, monkeypatch):
    budget = ModelBudget()
    guard = LiveDialogGuard(tmp_path / "dialogs", grace_ms=1)
    guard.start()
    execution = WaitingExecution()
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: execution)
    context = SimpleNamespace(model_budget=budget, session_tainted=False,
                              dialog_guard=guard, interactive_model_limits=True)
    runner = ScenarioPlanRunner(context, RunPlan(("canvas.resize",),
                               model_limits=ModelLimits(total_tokens=10_000)))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: runner._active is execution)
    ticket = budget.admit_coding(model="model", prompt="x", startup_bytes=0)
    ticket.usage(dict(inputTokens=11_000, outputTokens=0, totalTokens=11_000))
    runner._poll_model_budget()
    assert execution.pauses == 1 and not runner._scenario_timeout.isActive()
    assert runner._model_review_dialog is None  # Native turn has not stopped yet.
    ticket.suspend_for_review()
    result = []
    worker = Thread(target=lambda: result.append(ticket.wait_for_review()), daemon=True)
    worker.start()
    runner._poll_model_budget()
    dialog = runner._model_review_dialog
    assert dialog is not None and dialog.isVisible()
    guard.inspect(force=True)
    assert dialog.isVisible() and not guard.records
    runner._resolve_model_review(budget.pending_review["review_id"], {
        "continue": True, "limits": replace(budget.limits, enabled=False)})
    worker.join(timeout=2)
    assert result == [True]
    assert execution.resumes == 1 and runner._scenario_timeout.isActive()
    assert runner.plan.model_limits.enabled is False
    assert not budget.ceilings_removed  # Persisted off, not the temporary bypass.
    ticket.finish({"status": "completed"})
    execution.completed.emit({})
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["status"] == "passed"
    assert reports[0]["model_usage"]["reviews"][0]["action"] == "continue"
    guard.close()


def test_dialog_close_stops_budget_and_unblocks_worker(qtbot, monkeypatch):
    budget = ModelBudget()
    execution = WaitingExecution()
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: execution)
    runner = ScenarioPlanRunner(SimpleNamespace(model_budget=budget, session_tainted=False,
                               interactive_model_limits=True), RunPlan(("canvas.resize",)))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: runner._active is execution)
    with budget.lock:
        budget._limit_hit("fixture limit", "window_tokens")
    runner._poll_model_budget()
    runner._model_review_dialog.reject()
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["status"] == "failed"
    assert budget.review_history[-1]["action"] == "stop"
    assert runner._model_review_dialog is None


def test_failed_execution_cannot_leave_a_review_for_the_next_scenario(qtbot, monkeypatch):
    budget = ModelBudget()
    execution = WaitingExecution()
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: execution)
    runner = ScenarioPlanRunner(SimpleNamespace(model_budget=budget, session_tainted=False,
                               interactive_model_limits=True),
                               RunPlan(("canvas.resize", "canvas.move-undo")))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: runner._active is execution)
    with budget.lock:
        budget._limit_hit("fixture limit", "window_tokens")
    execution.failed.emit("Native tools did not stop", "")
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["skipped"] == 1
    assert budget.pending_review is None
    assert budget.review_history[-1]["origin"] == "execution_ended"
