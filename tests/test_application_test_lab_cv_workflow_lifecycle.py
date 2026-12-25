from types import SimpleNamespace
import json
import pytest

from application_test_lab.cv_workflow_base import LiveCVWorkflowExecution


def test_cv_workflow_defers_cleanup_until_nested_cancellation_unwinds(qapp, qtbot, tmp_path):
    events = []

    class Execution(LiveCVWorkflowExecution):
        def _workflow(self):
            self.cancel()
            assert not self.done
            events.append("unwound")
            yield self._wait(lambda: False, "unused")

        def _cleanup(self):
            events.append("cleanup")

    execution = Execution(SimpleNamespace(workspace_root=tmp_path), image_id="test")
    with qtbot.waitSignal(execution.failed, timeout=2000):
        execution.start()
    assert events == ["unwound", "cleanup"]
    assert execution.done and not execution.timer.isActive()
    execution.deleteLater()


def test_failure_evidence_is_captured_before_restoring_the_scene(qapp, qtbot, tmp_path):
    events = []

    class Execution(LiveCVWorkflowExecution):
        def _workflow(self):
            self.selector = object()
            yield self._settle(0)
            raise RuntimeError("Interaction failed")

        def _screenshot(self, name):
            events.append(name)
            return "failure-evidence.png"

        def _cleanup(self):
            events.append("cleanup")

    execution = Execution(SimpleNamespace(workspace_root=tmp_path), image_id="test")
    with qtbot.waitSignal(execution.failed, timeout=2000):
        execution.start()
    assert events == ["failure", "cleanup"]
    execution.deleteLater()


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_cv_prerequisite_is_blocked_only_after_successful_cleanup(qapp, qtbot, tmp_path, cleanup_fails):
    from application_test_lab.journeys.base import PrerequisiteUnavailable

    class Execution(LiveCVWorkflowExecution):
        def _workflow(self):
            yield self._settle(0)
            raise PrerequisiteUnavailable("Sandbox cannot open the fixture")

        def _cleanup(self):
            self.final_evidence["native_session"] = {"turn_id": "", "usage": None}
            if cleanup_fails:
                raise RuntimeError("Worker remains active")

    context = SimpleNamespace(workspace_root=tmp_path)
    execution = Execution(context, image_id="test")
    with qtbot.waitSignal(execution.failed if cleanup_fails else execution.blocked, timeout=2000):
        execution.start()
    report = json.loads((execution.output / "workflow-report.json").read_text(encoding="utf-8"))
    assert report["status"] == ("failed" if cleanup_fails else "blocked")
    assert report["native_session"]["turn_id"] == ""
    assert bool(getattr(context, "session_tainted", False)) == cleanup_fails
    execution.deleteLater()


def test_native_authoring_stops_before_scene_restoration():
    from application_test_lab.authoring_cycle.execution import SyntheticObjectWorkflowExecution
    state = {"stopped": False, "restored": False}
    def stop():
        state["stopped"] = True
    def restore():
        assert state["stopped"], "A worker must not use settings after scene restoration"
        state["restored"] = True
    owner = SimpleNamespace(native_agent=SimpleNamespace(close=stop),
                            scene=SimpleNamespace(close=restore), runtime_session=None, cursor_fixture=None)
    SyntheticObjectWorkflowExecution._cleanup(owner)
    assert state["restored"]
