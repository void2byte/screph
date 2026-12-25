from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QWidget

from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus, ActionSpec
from ai_agent.ui.task_job_wait import AgentTaskJobWait
from ai_agent.ui.delegated_execution import DelegatedTaskExecution


def make_wait(qtbot, kind, outputs):
    window = QWidget()
    qtbot.addWidget(window)
    window.context = None
    owner = SimpleNamespace(apply=lambda *_: ActionResult(
        status=ActionStatus.APPLIED, kind=kind, competence="cv", output_payload=outputs.pop(0)))
    spec = ActionSpec(kind=kind, competence="cv", title="test", adapter_key="owner")
    adapters = {"owner": owner}
    window.runtime = SimpleNamespace(
        action_router=SimpleNamespace(registry=SimpleNamespace(get=lambda _: spec), adapters=adapters),
        settings_access=SimpleNamespace(load=lambda: SimpleNamespace(enabled=True),
                                        competence_enabled=lambda _: True),
    )
    window._delegated_execution = SimpleNamespace(require_current=lambda: None)
    waiter = AgentTaskJobWait(window)
    completed, failed = [], []
    waiter.completed.connect(completed.append)
    waiter.failed.connect(failed.append)
    return window, waiter, completed, failed


@pytest.mark.parametrize("kind, cancel_port", [
    ("cv.run_status", "cancel_owned_run"),
    ("cv.roi.status", "cancel_owned_job"),
    ("cv.sequence.source_verification_status", "cancel_owned_sequence_source_verification"),
    ("capture.export_status", "cancel_owned_export"),
    ("capture.snip_status", "cancel_owned_snip"),
    ("capture.recording_status", "cancel_owned_recording_job"),
    ("runtime_dependency.job_status", "cancel_owned_job"),
])
def test_job_wait_does_not_resume_before_published_completion_and_cancel_stops_polling(qtbot, kind, cancel_port):
    window, waiter, completed, failed = make_wait(qtbot, kind, [
        {"state": "running"}, {"state": "completed", "job_id": "job", "recipe_hash": "sha"}])
    waiter.start(kind, {"job_id": "job"})
    waiter._poll()
    assert waiter.active and not completed
    waiter._poll()
    assert not waiter.active and not failed and completed[0]["output"]["job_id"] == "job"
    waiter.start(kind, {"job_id": "job"})
    cancelled = []
    setattr(waiter._adapter, cancel_port, cancelled.append)
    waiter.cancel(cancel_owner=True)
    waiter._poll()  # No owner call is permitted after cancellation (outputs empty).
    assert len(completed) == 1
    assert cancelled == ["job"]


@pytest.mark.parametrize("failure", ["source", "owner"])
def test_job_wait_rejects_changed_source_or_replaced_owner(qtbot, failure):
    window, waiter, completed, failed = make_wait(qtbot, "cv.run_status", [])
    waiter.start("cv.run_status", {"job_id": "job"})
    if failure == "source":
        def stale():
            raise ValueError("source_changed")
        window._delegated_execution.require_current = stale
    else:
        window.runtime.action_router.adapters["owner"] = object()
    waiter._poll()
    assert not waiter.active and failed and not completed


def test_dispatch_token_is_replaced_by_exact_delivery_before_code_completion(qtbot):
    window, waiter, completed, failed = make_wait(qtbot, "project.handoff_status", [
        {"observed_state": "dispatching"},
        {"observed_state": "pending", "delivery_id": "delivery", "adapter_profile_id": "codex_cli_managed"},
        {"observed_state": "terminal", "delivery_id": "delivery", "adapter_profile_id": "codex_cli_managed"},
    ])
    waiter.start("project.handoff_status", {"dispatch_token": "dispatch", "saved_receipt": {"sha": "saved"}})
    waiter._poll()
    assert waiter.active and not completed
    waiter._poll()
    assert waiter._request.input_payload == {"delivery_id": "delivery", "saved_receipt": {"sha": "saved"}}
    waiter._poll()
    assert not waiter.active and not failed and completed[0]["output"]["delivery_id"] == "delivery"
    assert completed[0]["correlation"] == {"dispatch_token": "dispatch", "saved_receipt": {"sha": "saved"}}


def test_ui_observations_copy_correlation_and_settle_only_their_generation(qtbot):
    window, waiter, _completed, _failed = make_wait(qtbot, "project.handoff_status", [
        {"observed_state": "pending", "delivery_id": "delivery", "adapter_profile_id": "codex_cli_managed"},
        {"observed_state": "terminal", "delivery_id": "delivery", "adapter_profile_id": "codex_cli_managed"},
    ])
    window._task_state = SimpleNamespace(task_id="task-one")
    started, settled = [], []
    waiter.started.connect(started.append)
    waiter.settled.connect(settled.append)
    origin = {"dispatch_token": "dispatch", "saved_receipt": {"sha": "saved"}}
    waiter.start("project.handoff_status", origin)
    observation = waiter.observation
    observation["correlation"]["saved_receipt"]["sha"] = "UI copy"
    assert waiter.observation["correlation"] == origin and started[0]["task_id"] == "task-one"
    waiter._poll()
    assert waiter.observation["generation"] == started[0]["generation"]
    assert waiter.observation["arguments"]["delivery_id"] == "delivery"
    waiter._poll()
    assert not waiter.observation and len(settled) == 1
    assert settled[0]["generation"] == started[0]["generation"] and settled[0]["correlation"] == origin
    window._task_state.task_id = "task-two"
    waiter.start("project.handoff_status", {"delivery_id": "next", "saved_receipt": {}})
    assert started[1]["generation"] != started[0]["generation"] and started[1]["task_id"] == "task-two"
    waiter.cancel()
    waiter.cancel()
    assert len(settled) == 2 and settled[1]["generation"] == started[1]["generation"]


@pytest.mark.parametrize("correlation", ["dispatch_token", "delivery_id"])
def test_stop_revokes_exact_owned_code_job(qtbot, correlation):
    window, waiter, completed, failed = make_wait(qtbot, "project.handoff_status", [])
    arguments = {correlation: "owned", "saved_receipt": {"generation_id": "generation"}}
    waiter.start("project.handoff_status", arguments)
    cancelled = []
    waiter._adapter.cancel_owned_handoff = cancelled.append
    waiter.cancel(cancel_owner=True)
    waiter._poll()
    assert cancelled == [arguments]
    assert not waiter.active and not completed and not failed


def test_desktop_dispatch_is_not_cancelled_before_external_acceptance(qtbot):
    window, waiter, completed, failed = make_wait(qtbot, "project.handoff_status", [
        {"observed_state": "dispatching", "adapter_profile_id": "codex_desktop"},
        {"observed_state": "adapter_accepted", "delivery_id": "delivery", "adapter_profile_id": "codex_desktop"},
    ])
    waiter.start("project.handoff_status", {"dispatch_token": "dispatch", "saved_receipt": {"sha": "saved"}})
    cancelled = []
    waiter._adapter.cancel_owned_handoff = cancelled.append
    waiter._poll()
    assert waiter.active and not completed and not failed and not cancelled
    waiter._poll()
    assert not waiter.active and not completed
    assert failed == ["agent.code_result_unobserved"]
    assert cancelled == [{"delivery_id": "delivery", "saved_receipt": {"sha": "saved"}}]


@pytest.mark.parametrize("kind, cancel_port", [
    ("cv.sequence.run_status", "cancel_owned_sequence_run"),
    ("cv.sequence.replay_status", "cancel_owned_sequence_replay"),
    ("cv.sequence.source_verification_status", "cancel_owned_sequence_source_verification"),
])
def test_sequence_stop_cancels_exact_owner_and_ignores_late_poll(qtbot, kind, cancel_port):
    _window, waiter, completed, failed = make_wait(qtbot, kind, [{"state": "running"}])
    waiter.start(kind, {"job_id": "owned-sequence"})
    waiter._poll()
    assert waiter.active and not completed
    cancelled = []
    setattr(waiter._adapter, cancel_port, cancelled.append)
    waiter.cancel(cancel_owner=True)
    waiter._poll()  # No read/callback after Stop, even though the store can finish later.
    assert cancelled == ["owned-sequence"] and not waiter.active and not completed and not failed


def test_sequence_published_partial_is_terminal_but_stale_is_failure(qtbot):
    _window, waiter, completed, failed = make_wait(qtbot, "cv.sequence.run_status", [
        {"state": "partial", "job_id": "sequence", "visited_count": 2, "requested_count": 8},
        {"state": "stale"},
    ])
    waiter.start("cv.sequence.run_status", {"job_id": "sequence"})
    waiter._poll()
    assert not waiter.active and completed[0]["output"]["visited_count"] == 2 and not failed
    waiter.start("cv.sequence.run_status", {"job_id": "sequence"})
    waiter._poll()
    assert not waiter.active and failed and len(completed) == 1


@pytest.mark.parametrize("phase", ["idle", "completed", "ready_to_resume"])
def test_history_job_approval_does_not_borrow_task_stop_authority(qtbot, phase):
    window, _waiter, _completed, _failed = make_wait(qtbot, "cv.sequence.source_verification_status", [])
    execution = DelegatedTaskExecution(window)
    window._task_state = SimpleNamespace(request=None if phase == "idle" else object(),
                                         phase=phase, decisions=[{"action_id": "other-action"}])
    execution.observe_applied(ActionRequest("cv.sequence.verify_source", request_id="history-action"),
                              ActionResult(ActionStatus.APPLIED, "cv.sequence.verify_source", "cv",
                                           output_payload={"job_id": "history-owner-job"}))
    assert not execution.waiter.active
    assert window._task_state.phase == phase


def test_approved_task_verification_waits_for_its_exact_owner_job(qtbot):
    window, _waiter, _completed, _failed = make_wait(qtbot, "cv.sequence.source_verification_status", [])
    execution = DelegatedTaskExecution(window)
    window._task_state = SimpleNamespace(request=object(), phase="ready_to_resume",
                                         decisions=[{"action_id": "task-action"}])
    window.views = SimpleNamespace(set_chat_input_enabled=lambda *a, **kw: None,
                                    status_label=QLabel(window))
    execution.observe_applied(ActionRequest("cv.sequence.verify_source", request_id="task-action"),
                              ActionResult(ActionStatus.APPLIED, "cv.sequence.verify_source", "cv",
                                           output_payload={"job_id": "task-owner-job"}))
    assert execution.waiter.active and window._task_state.phase == "awaiting_job"
    assert execution.waiter._request.kind == "cv.sequence.source_verification_status"
    assert execution.waiter._request.input_payload == {"job_id": "task-owner-job"}
    execution.waiter.cancel()


def test_project_save_rebases_canvas_only_and_keeps_sequence_source_guard(qtbot, tmp_path):
    from dataclasses import replace
    from ai_agent.chat.contracts import AgentChatRequest
    from ai_agent.chat.task_state import AgentTaskState
    from ai_agent.chat.transient_images import AgentTransientImage, AgentImageError
    from ai_agent.contracts import AgentContextSnapshot
    from ai_agent.adapters.cv_sequence_images import require_current_sequence_image

    window, _, _, _ = make_wait(qtbot, "cv.run_status", [])
    canvas = AgentTransientImage(image_id="canvas", width=1, height=1, rgba=bytes(4),
                                  source={"kind": "canvas", "project_ref": "old"})
    sequence = AgentTransientImage(image_id="sequence", width=1, height=1, rgba=bytes(4),
        source={"kind": "sequence_frame", "project_ref": "old", "project_revision": 1,
                "timeline_id": "timeline", "timeline_revision": 1, "frame_index": 0})
    request = AgentChatRequest("task", "session", "Save project", transient_images=(canvas, sequence),
        attachment_context={"image_refs": [canvas.reference(), sequence.reference()]})
    window._task_state = AgentTaskState()
    window._task_state.begin(request, {})
    window._task_state.phase = "ready_to_resume"
    window._task_state.decisions = [{"action_id": "save"}]
    window.context = AgentContextSnapshot(source="selector", metadata={"delegated_output_root": str(tmp_path)})
    remapped = []
    def rebase(image):
        if image.source["kind"] == "sequence_frame":
            raise ValueError("Sequence is not the current Canvas source")
        remapped.append(image.image_id)
        return replace(image, source={**image.source, "project_ref": "new"})
    window.runtime.canvas_frame_after_project_save = rebase
    execution = DelegatedTaskExecution(window)
    failures = []
    execution._job_failed = failures.append
    execution.observe_applied(ActionRequest("project.save_current", request_id="save"),
        ActionResult(ActionStatus.APPLIED, "project.save_current", "project_data",
                     output_payload={"saved_project_path": str(tmp_path / "saved.json")}))
    assert remapped == ["canvas"] and not failures
    updated = window._task_state.request.transient_images
    assert updated[0].source["project_ref"] == "new" and updated[1] is sequence
    assert window._task_state.request.as_dict()["attachment_context"]["image_refs"][1] == sequence.reference()
    context = SimpleNamespace(project_ref="new", project_revision=1, timeline_id="timeline",
                               timeline_revision=1, source_frame_count=1)
    with pytest.raises(AgentImageError, match="source_stale"):
        require_current_sequence_image(sequence, context, object())
