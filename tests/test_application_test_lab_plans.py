"""Shared plans and runner lifecycle independent of expensive application startup."""

from types import SimpleNamespace

import pytest

from application_test_lab.cli_plans import plan_from_arguments
from application_test_lab.batch import BatchPlanController, parse_arguments
from application_test_lab.controller import LaunchSettings
from application_test_lab.execution import ScenarioExecution
from application_test_lab.plans import RunPlan, profile_scenarios
from application_test_lab.runner import ScenarioPlanRunner


def test_demonstration_catalog_uses_learning_order_without_reordering_saved_plans():
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demonstrations import DEMONSTRATIONS

    demos = tuple(item for item in scenario_catalog() if item.group == "Демонстрации")
    assert tuple(item.scenario_id for item in demos) == tuple(item.scenario_id for item in DEMONSTRATIONS)
    assert demos[0].scenario_id == 'demo.program-overview'
    order = [item.scenario_id for item in demos]
    assert order.index('demo.video-import') < order.index('demo.cv-methods')
    assert order.index('demo.cv-methods') < order.index('demo.cv-pipeline')
    assert order.index('demo.cv-pipeline') < order.index('demo.cv-code-method')
    assert order.index('demo.datasets') < order.index('agent.annotation-demo.external')
    assert order.index('demo.canvas-project') < order.index('demo.project-code')
    previous_order = ('demo.video-import', 'demo.canvas-project')
    saved = RunPlan(previous_order).to_document()
    assert RunPlan.from_document(saved).scenario_ids == previous_order


@pytest.mark.parametrize("plan", [
    RunPlan(()), RunPlan(("canvas.unknown",)),
    RunPlan(("canvas.resize", "canvas.resize")),
    RunPlan(("canvas.resize",), repetitions=True),
    RunPlan(("canvas.resize",), {"canvas.resize": {"frame_kind": "unknown"}}),
    RunPlan(("canvas.resize",), {"canvas.resize": {"screenshots": "true"}}),
    RunPlan(("canvas.resize",), {"canvas.resize": {"step_delay_ms": 0}}),
    RunPlan(("canvas.resize",), {"canvas.move-undo": {}}),
    RunPlan(("canvas.resize",), {"canvas.resize": {"eval": "anything"}}),
])
def test_invalid_plans_are_rejected_before_launch(plan):
    with pytest.raises(ValueError):
        plan.validated()


def test_canvas_profile_and_cli_saved_plan_share_parameters(tmp_path):
    plan = RunPlan(profile_scenarios("canvas"), repetitions=2).validated()
    assert len(plan.scenario_ids) == 8
    assert all(key.startswith("canvas.") for key in plan.scenario_ids)
    path = tmp_path / "plan.json"
    plan.save(path)
    args = parse_arguments(["--config-root", str(tmp_path / "config"), "--workspace-root", str(tmp_path / "workspace"),
                            "--report", str(tmp_path / "report.json"), "--plan", str(path),
                            "--parameter", "canvas.resize:frame_kind=dataset", "--parameter", "screenshots=false"])
    actual = plan_from_arguments(args)
    assert actual.repetitions == 2
    assert actual.parameters["canvas.resize"]["frame_kind"] == "dataset"
    assert all(not values["screenshots"] for values in actual.parameters.values())
    assert RunPlan.load(path) == plan


def test_batch_does_not_cancel_a_multi_scenario_plan_after_a_fixed_default(tmp_path, qtbot, monkeypatch):
    paths = ["--config-root", str(tmp_path / "config"),
             "--workspace-root", str(tmp_path / "workspace"),
             "--report", str(tmp_path / "report.json")]
    assert parse_arguments(paths).timeout is None
    settings = LaunchSettings(tmp_path, tmp_path / "config", tmp_path / "workspace")
    plan = RunPlan(("demo.canvas-project", "demo.cv-methods")).validated()
    batch = BatchPlanController(settings=settings, session_root=tmp_path,
                                report_path=tmp_path / "report.json", plan=plan, timeout_ms=None)
    monkeypatch.setattr(batch.lab, "run", lambda *args, **kwargs: None)
    batch.start()
    assert not batch.deadline.isActive()

    explicit = BatchPlanController(settings=settings, session_root=tmp_path,
                                   report_path=tmp_path / "explicit.json", plan=plan, timeout_ms=1_000)
    monkeypatch.setattr(explicit.lab, "run", lambda *args, **kwargs: None)
    explicit.start()
    assert explicit.deadline.isActive()
    explicit.deadline.stop()


def test_cli_disabled_limits_are_saved_and_can_be_reenabled(tmp_path):
    paths = ["--config-root", str(tmp_path / "config"), "--workspace-root", str(tmp_path / "workspace"),
             "--report", str(tmp_path / "report.json")]
    plan = plan_from_arguments(parse_arguments(paths + ["--disable-model-limits", "--model-window-tokens", "1234"]))
    assert plan.model_limits.enabled is False
    assert plan.model_limits.window_tokens == 1234
    saved = tmp_path / "plan.json"
    plan.save(saved)
    restored = plan_from_arguments(parse_arguments(paths + ["--plan", str(saved), "--enable-model-limits"]))
    assert restored.model_limits.enabled is True and restored.model_limits.window_tokens == 1234


class ControlledExecution(ScenarioExecution):
    def start(self):
        pass


def test_explorer_recording_budget_does_not_change_prepared_or_resume_timeout(qtbot):
    from application_test_lab.journeys.explorer_demo_content import AUTHORING_LIMIT_SECONDS

    scenario_id = "demo.explorer-agent"

    def timeout(parameters):
        runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False),
                                    RunPlan((scenario_id,), {scenario_id: parameters},
                                            timeout_multiplier=1))
        definition = runner._definitions[scenario_id]
        return runner._timeout_ms(definition), definition.estimated_seconds * 1000

    prepared, base = timeout({"code_response_mode": "prepared"})
    recording, _ = timeout({"code_response_mode": "record"})
    resumed, _ = timeout({"code_response_mode": "record", "resume_report": "previous.json"})
    assert prepared == resumed == base
    assert recording == base + AUTHORING_LIMIT_SECONDS * 1000


def test_runner_records_start_failure_from_a_qt_timer_without_waiting_for_timeout(qtbot, monkeypatch):
    class BrokenStart(ScenarioExecution):
        def start(self):
            raise RuntimeError("start failed")
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: BrokenStart(kw["parent"]))
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False), RunPlan(("canvas.resize",)))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["failed"] == 1
    assert reports[0]["results"][0]["error"] == "start failed"
    assert not runner._scenario_timeout.isActive()


def test_runner_repeats_selected_cases_and_ignores_late_completion(qtbot, monkeypatch):
    executions = []
    def factory(*args, parent=None, **kwargs):
        execution = ControlledExecution(parent)
        executions.append(execution)
        return execution
    monkeypatch.setattr("application_test_lab.runner.create_execution", factory)
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False),
                                RunPlan(("canvas.resize",), repetitions=2))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: len(executions) == 1)
    executions[0].completed.emit({"gesture": "first"})
    qtbot.waitUntil(lambda: len(executions) == 2)
    executions[0].failed.emit("late", "must not poison second iteration")
    executions[1].completed.emit({"gesture": "second"})
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["passed"] == 2
    assert [r["iteration"] for r in reports[0]["results"]] == [1, 2]
    assert reports[0]["skipped"] == 0


@pytest.mark.parametrize("cancel", [False, True])
def test_runner_fail_fast_and_cancel_skip_remaining_cases(qtbot, monkeypatch, cancel):
    execution = ControlledExecution()
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: execution)
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False),
                                RunPlan(("canvas.resize", "canvas.move-undo"), stop_on_failure=True))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: runner._active is execution)
    if cancel:
        runner.cancel()
    else:
        execution.failed.emit("gesture failed", "detail")
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["status"] == ("cancelled" if cancel else "failed")
    assert reports[0]["skipped"] == 1
    assert len(reports[0]["results"]) == 1


def test_cancellation_error_is_reported_and_prevents_session_reuse(qtbot, monkeypatch):
    class BrokenCancellation(ControlledExecution):
        def cancel(self):
            raise RuntimeError("cleanup failed")

    execution = BrokenCancellation()
    monkeypatch.setattr("application_test_lab.runner.create_execution", lambda *a, **kw: execution)
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False),
                                RunPlan(("canvas.resize", "canvas.move-undo")))
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: runner._active is execution)
    runner.cancel()
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["status"] == "cancelled"
    assert reports[0]["requires_restart"] is True
    assert reports[0]["skipped"] == 1
    assert reports[0]["results"][0]["error"] == "cleanup failed"
    execution.completed.emit({"late": True})
    assert len(reports) == 1
