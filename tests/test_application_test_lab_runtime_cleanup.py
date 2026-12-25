"""Lab completion waits for the production Workbench close owner's proof."""
from types import SimpleNamespace

import pytest

from application_test_lab.authoring_cycle.runtime import RuntimeSearchSession
from application_test_lab.runtime_cleanup import RuntimeWindowCleanup, register_runtime_cleanup
from runtime.workbench import WorkbenchLifecycle
from ui_common import notifications
from test_runtime_workbench_lifecycle import create_window, finish_window, shutdown_barrier


class Settings:
    def __init__(self):
        self.values = {"runtime_dependencies.components": {}}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def search_session(window, tmp_path):
    settings = Settings()
    selector = SimpleNamespace(settings_manager=settings,
                               action_handler=SimpleNamespace(last_exported_script_path="original.py"))
    session = RuntimeSearchSession(selector, "python.exe", tmp_path / "test.py", expected_digest="sha256:unused")
    session.window = window
    selector.action_handler.last_exported_script_path = "test.py"
    settings.set_setting("runtime_dependencies.components", session.test_components)
    return session


def test_runtime_search_cleanup_waits_for_worker_and_restores_settings(qtbot, tmp_path, shutdown_barrier):
    window, controller, gate = create_window(qtbot)
    session = search_session(window, tmp_path)
    try:
        assert not session.cleanup_ready()  # First ignored close is a pending request.
        qtbot.waitUntil(gate.entered.is_set)
        assert not session.closed and controller.state.lifecycle is not WorkbenchLifecycle.CLOSED
        assert session.settings.values["runtime_dependencies.components"] == session.test_components
        gate.release.set()
        qtbot.waitUntil(session.cleanup_ready)
        assert not session._cleanup.owner.status.busy
        session.close()
        session.close()
        assert session.closed and not window.isVisible()
        assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED
        assert session.cleanup_evidence() == {"cleanup_complete": True, "worker_busy": False, "error": ""}
        assert session.settings.values["runtime_dependencies.components"] == {}
        assert session.selector.action_handler.last_exported_script_path == "original.py"
        assert gate.calls == 1
    finally:
        finish_window(window, gate, qtbot)


def test_runtime_search_preserves_close_owner_error(qtbot, tmp_path, shutdown_barrier, monkeypatch):
    errors = []
    monkeypatch.setattr(notifications, "warning", lambda *_args: errors.append(True))
    window, controller, gate = create_window(qtbot)
    session = search_session(window, tmp_path)
    gate.failure = True
    try:
        qtbot.waitUntil(session.cleanup_ready)
        with pytest.raises(RuntimeError, match="exact owner release failed"):
            session.close()
        assert not session.closed and controller.state.lifecycle is not WorkbenchLifecycle.CLOSED
        assert session.cleanup_evidence()["cleanup_complete"] is False
        assert "exact owner release failed" in session.cleanup_evidence()["error"]
        assert session.settings.values["runtime_dependencies.components"] == {}
    finally:
        finish_window(window, gate, qtbot)


def test_runtime_cleanup_timeout_does_not_claim_worker_completion(qtbot, shutdown_barrier, monkeypatch):
    from application_test_lab import runtime_cleanup
    window, _controller, gate = create_window(qtbot)
    now = [10.0]
    monkeypatch.setattr(runtime_cleanup, "monotonic", lambda: now[0])
    cleanup = RuntimeWindowCleanup(window, timeout_seconds=35)
    try:
        assert not cleanup.settled()
        qtbot.waitUntil(gate.entered.is_set)
        now[0] += 35
        assert cleanup.settled()
        with pytest.raises(TimeoutError, match="35 seconds"):
            cleanup.require_complete()
        assert cleanup.evidence()["cleanup_complete"] is False
        assert cleanup.evidence()["worker_busy"] is True
        assert cleanup.owner.cleanup_complete is False
    finally:
        finish_window(window, gate, qtbot)


@pytest.mark.parametrize("kind", ["cv_workflow", "journey"])
@pytest.mark.parametrize("outcome", ["completed", "failed", "cancelled", "owner_failure"])
def test_lab_finish_waits_then_emits_one_result(
    qtbot, tmp_path, shutdown_barrier, kind, outcome, monkeypatch,
):
    from application_test_lab.cv_workflow_base import LiveCVWorkflowExecution
    from application_test_lab.journeys.base import LiveJourneyExecution

    window, controller, gate = create_window(qtbot)
    session = search_session(window, tmp_path)
    if outcome == "owner_failure":
        monkeypatch.setattr(notifications, "warning", lambda *_args: None)
        gate.failure_after_wait = True
    context = SimpleNamespace(workspace_root=tmp_path, session_tainted=False)
    cleanup_calls = []
    if kind == "cv_workflow":
        class Execution(LiveCVWorkflowExecution):
            def _cleanup(self):
                cleanup_calls.append(True)
                session.close()
        execution = Execution(context, image_id="test")
    else:
        class Execution(LiveJourneyExecution):
            def _cleanup_session(self):
                cleanup_calls.append(True)
                session.close()
        execution = Execution(context, scenario_id="test", parameters={"screenshots": False},
                              journey=None, manage_canvas=False)
        execution.defer(execution._cleanup_session)
    execution.output.mkdir(parents=True)
    register_runtime_cleanup(execution, session)
    results = []
    execution.completed.connect(lambda _: results.append(("completed", "")))
    execution.failed.connect(lambda error, _: results.append(("failed", error)))
    try:
        execution.cancel_requested = outcome == "cancelled"
        error = "authored action failed" if outcome == "failed" else ""
        execution._finish(error)
        execution._finish()  # A second terminal request must preserve the first error.
        qtbot.waitUntil(gate.entered.is_set)
        assert not execution.done and not cleanup_calls and not results
        gate.release.set()
        qtbot.waitUntil(lambda: execution.done)
        assert cleanup_calls == [True]
        assert len(results) == 1
        assert results[0][0] == ("completed" if outcome == "completed" else "failed")
        if outcome == "failed":
            assert results[0][1] == "authored action failed"
        elif outcome == "cancelled":
            assert "cancelled" in results[0][1].lower()
        if outcome == "owner_failure":
            assert "exact owner release failed" in results[0][1]
            assert not session.closed and context.session_tainted
            assert execution.final_evidence["runtime_cleanup"][0]["cleanup_complete"] is False
        else:
            assert session.closed and controller.state.lifecycle is WorkbenchLifecycle.CLOSED
            assert execution.final_evidence["runtime_cleanup"] == [
                {"cleanup_complete": True, "worker_busy": False, "error": ""}]
        qtbot.wait(60)  # Deliver the already scheduled followup, which must not publish again.
        assert len(results) == 1
    finally:
        gate.failure_after_wait = False
        finish_window(window, gate, qtbot)
        execution.deleteLater()
