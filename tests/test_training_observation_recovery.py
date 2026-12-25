from types import SimpleNamespace

import pytest

from learning_workspace.training_controller import ImageTrainingController
from runtime.qt_jobs import JobStatus
from tests.test_learning_training_supervisor import (
    _publication_request, _create_supervisor_spec, _mark_fake_training,
)
from training_experiments.run_control import ProcessIdentity, WindowsProcessBirth


def _attached_observer(tmp_path):
    request, work = _publication_request(tmp_path)
    spec, _, store = _create_supervisor_spec(request, work)
    store.activate_supervisor(
        ProcessIdentity(
            birth=WindowsProcessBirth(pid=4321, process_create_time=1787479200.125),
            launch_nonce=spec.launch_nonce, attempt_id=spec.attempt_id,
        ), lease_nonce=spec.lease_nonce, owner_id="supervisor:test",
    )
    _mark_fake_training(store, spec)
    controller = ImageTrainingController(workspace_root=tmp_path)
    controller._run_control, controller._supervisor_spec = store, spec
    stops = []
    lane = SimpleNamespace(cleanup_complete=False, request_stop=lambda: stops.append(True))
    controller._supervisor_lane = lane
    controller._run_poll_timer.start(60000)
    request = SimpleNamespace(context_revision=repr((str(store.path), spec.attempt_id, spec.launch_nonce)))
    return controller, store, spec, lane, stops, request


def _finish(controller):
    controller._supervisor_lane = None
    controller._run_control = controller._supervisor_spec = None
    controller.shutdown()


@pytest.mark.parametrize("failure_kind", ["job", "handler"])
def test_observation_error_retains_attached_owner_and_empty_success_recovers(
    tmp_path, qtbot, monkeypatch, failure_kind,
):
    controller, store, spec, lane, stops, request = _attached_observer(tmp_path)
    phases, failed = [], []
    controller.phase_changed.connect(lambda phase, _: phases.append(phase))
    controller.failed.connect(failed.append)
    controller._last_run_event_sequence = 7
    reconciliation = SimpleNamespace(snapshot=store.snapshot(), status="active")
    try:
        if failure_kind == "job":
            controller._on_durable_poll_finished(SimpleNamespace(request=request, status=JobStatus.FAILED))
        else:
            def bad_handler(_):
                raise RuntimeError("temporary event projection failure")
            monkeypatch.setattr(controller, "_handle_run_control_event", bad_handler)
            controller._on_durable_poll_finished(SimpleNamespace(
                request=request, status=JobStatus.SUCCEEDED,
                value=(reconciliation, [{"attempt_id": spec.attempt_id, "sequence": 8}]),
            ))
        assert phases[-1] == "unreachable"
        assert controller._last_run_event_sequence == 7
        assert controller._supervisor_lane is lane and controller._run_control is store
        assert controller._run_poll_timer.isActive()
        assert not stops and not failed

        controller._on_durable_poll_finished(SimpleNamespace(
            request=request, status=JobStatus.SUCCEEDED, value=(reconciliation, []),
        ))
        assert phases[-1] == "training"
        assert not controller._durable_observation_failed
        assert controller._last_run_event_sequence == 7
        assert not stops and not failed and controller._supervisor_lane is lane
    finally:
        _finish(controller)


def test_failed_event_is_retried_and_context_reset_does_not_consume_it(tmp_path, qtbot, monkeypatch):
    controller, store, spec, _, stops, request = _attached_observer(tmp_path)
    original = controller._handle_run_control_event
    attempts = []
    event = {"attempt_id": spec.attempt_id, "sequence": 11, "event_type": "phase_changed",
             "payload": {"current_phase": "evaluating"}}

    def handler(value):
        attempts.append(value)
        if len(attempts) == 1:
            raise RuntimeError("not handled")
        original(value)

    monkeypatch.setattr(controller, "_handle_run_control_event", handler)
    result = SimpleNamespace(request=request, status=JobStatus.SUCCEEDED,
                             value=(SimpleNamespace(snapshot=store.snapshot(), status="active"), [event]))
    try:
        controller._on_durable_poll_finished(result)
        assert controller._last_run_event_sequence < 11
        controller._on_durable_poll_finished(result)
        assert controller._last_run_event_sequence == 11 and len(attempts) == 2

        def reset_context(_phase, _message):
            controller._run_control = None
            controller._last_run_event_sequence = 0

        controller.phase_changed.connect(reset_context)
        event["sequence"] = 12
        controller._on_durable_poll_finished(result)
        assert controller._last_run_event_sequence == 0
        assert not stops
    finally:
        _finish(controller)


def test_empty_observation_recovery_preserves_cleanup_pending_projection(tmp_path, qtbot):
    controller, store, spec, lane, stops, request = _attached_observer(tmp_path)
    phases = []
    controller.phase_changed.connect(lambda phase, _: phases.append(phase))
    result = SimpleNamespace(request=request, status=JobStatus.SUCCEEDED,
                             value=(SimpleNamespace(snapshot=store.snapshot(), status="active"), [
                                 {"attempt_id": spec.attempt_id, "sequence": 21,
                                  "event_type": "execution_cleanup_pending",
                                  "payload": {"kind": "execution_cleanup_pending", "reasons": ["reader_pending"]}},
                             ]))
    try:
        controller._on_durable_poll_finished(result)
        assert phases[-1] == "cleanup_pending"
        controller._on_durable_poll_finished(SimpleNamespace(request=request, status=JobStatus.FAILED))
        assert phases[-1] == "unreachable"
        result.value = (result.value[0], [])
        controller._on_durable_poll_finished(result)
        assert phases[-1] == "cleanup_pending"
        assert controller._last_run_event_sequence == 21
        assert controller._supervisor_lane is lane and not stops
    finally:
        _finish(controller)
