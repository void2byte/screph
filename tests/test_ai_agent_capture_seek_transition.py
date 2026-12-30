"""Capture seek receipts advance a task only after their exact Canvas publication."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PySide6.QtGui import QImage

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.transient_images import AgentImageError, AgentTransientImage
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_agent_capture_timeline_commands import (
    timeline as timeline_fixture, isolated_capture_settings_runtime, _agent,
)
from tests.test_ai_agent_task_lifecycle import window_for

commands = commands_fixture
timeline = timeline_fixture


def publish(commands, manager, frame, *, foreign=False):
    ref = manager.timeline_mapping_service().resolve_placement(frame).source_frame_ref
    source_ref = "foreign@revision" if foreign else f"{ref.asset_id}@{ref.asset_revision_id}"
    frame_ref = f"{source_ref}:{ref.source_frame_ordinal}"
    image = QImage(32, 24, QImage.Format.Format_RGBA8888)
    image.fill("blue" if frame else "red")
    context = replace(CanvasImageContext.from_image_size(width=32, height=24),
                      source_image_sha256=f"pixels-{frame}", metadata={"preview_timeline_context": {
                          "timeline_id": manager.timeline_id, "timeline_revision": manager.timeline_revision,
                          "frame_index": frame, "source_ref": source_ref, "frame_ref": frame_ref}})
    commands.canvas.set_image_source(CanvasImageSource.from_qimage(
        image, context=context, source_ref=source_ref, frame_ref=frame_ref))


def setup_task(commands, timeline, tmp_path, qtbot, *, publish_before_receipt=False, attach_frame=False):
    controller, _paths = timeline
    manager = controller.model.frame_manager
    capture = _agent(controller, tmp_path / "capture").action_router.adapters["capture"].capture_widget
    capture.get_current_frame_number = manager.get_current_frame_number
    commands.runtime.attach("capture", capture)
    commands.canvas.main_window_logic.screen_capture_widget = capture
    publish(commands, manager, 0)
    window = window_for(commands, tmp_path, qtbot)
    execution = window._delegated_execution
    request = AgentChatRequest("task", window.store.session_id, "Inspect another frame")
    if attach_frame:
        # An MCP task opened with artifact consent carries the Canvas frame it started on.
        frame = commands.runtime.capture_canvas_frame()
        attachment = request.as_dict()["attachment_context"]
        attachment["image_refs"] = [frame.reference()]
        request = replace(request, transient_images=(frame,), attachment_context=attachment)
    request = execution.begin(request, mode="delegated")
    window._task_state.begin(request, {})
    window._task_state.phase = "ready_to_resume"
    previous = execution._revision
    revision = commands.runtime.preview_action(ActionRequest(kind="capture.inspect_timeline")).output_payload["revision"]
    action = ActionRequest(kind="capture.seek_frame", request_id="owned-seek",
                           input_payload={"frame_index": 1, "expected_revision": revision}, context=window.context)
    preview = commands.runtime.preview_action(action)
    assert preview.status is ActionStatus.PREVIEW, preview
    result = commands.runtime.apply_action(replace(action, confirmed=True, preview_token=preview.preview_token))
    assert result.status is ActionStatus.APPLIED, result
    assert manager.current_frame == 1
    if publish_before_receipt:
        publish(commands, manager, 1)
    window._task_state.decisions.append({"action_id": action.request_id, "status": "applied"})
    execution.observe_applied(action, result)
    assert execution._source_transition is not None
    return window, manager, capture, previous


@pytest.mark.parametrize("publish_before_receipt", [False, True])
def test_owned_seek_continues_after_exact_pixels_with_fresh_tool_revision(
    commands, timeline, tmp_path, qtbot, monkeypatch, publish_before_receipt,
):
    window, manager, _capture, previous = setup_task(
        commands, timeline, tmp_path, qtbot, publish_before_receipt=publish_before_receipt)
    resumed = []
    def continue_submission(_text, *, input_channel):
        assert input_channel == "continuation"
        window._delegated_execution.require_current()
        fresh = commands.runtime.create_tool_session(
            AgentChatRequest("next-turn", window.store.session_id, "Inspect"), commands.context)
        output = fresh.invoke("canvas.inspect_objects", {})
        assert output.payload["status"] == "applied", output.payload
        resumed.append(True)
    monkeypatch.setattr(window, "_submit_task", continue_submission)
    try:
        window._resume_after_confirmation()
        if not publish_before_receipt:
            assert not resumed and window._delegated_execution._transition_timer.isActive()
            publish(commands, manager, 1)
        qtbot.waitUntil(lambda: bool(resumed))
        assert resumed == [True]
        assert not window._delegated_execution.grant.revoked_reason
        assert window._delegated_execution._source_transition is None
        commands.service.require_turn_revision(previous)  # the same project
        with pytest.raises(ElementCommandError, match="Another frame"):
            commands.service.require_turn_frame(previous)  # but not the same pixels
        commands.service.require_turn_revision(window._delegated_execution._revision)
    finally:
        window.close()


class _PlayheadFramePort:
    """Canvas frame port bound to the playhead; pixel resolution has its own tests."""

    def __init__(self, manager):
        self.manager = manager

    def capture(self):
        return AgentTransientImage(f"canvas-frame-{uuid4().hex}", 2, 2, bytes(16), label="Canvas source frame",
                                   source={"kind": "canvas", "frame": self.manager.current_frame})

    def require_current(self, image):
        if image.source.get("frame") != self.manager.current_frame:
            raise AgentImageError("canvas.frame_changed")


def test_owned_seek_replaces_the_task_canvas_frame_instead_of_failing(
    commands, timeline, tmp_path, qtbot, monkeypatch,
):
    monkeypatch.setattr(commands.runtime, "_require_canvas_image_policy", lambda: None)
    monkeypatch.setattr(commands.runtime, "canvas_frame_attachment",
                        _PlayheadFramePort(timeline[0].model.frame_manager))
    window, manager, _capture, _previous = setup_task(commands, timeline, tmp_path, qtbot, attach_frame=True)
    original = window._task_state.request.transient_images[0]
    with pytest.raises(AgentImageError):
        commands.runtime.require_current_canvas_frame(original)
    resumed = []

    def continue_submission(_text, *, input_channel):
        window._delegated_execution.require_current()
        resumed.append(window._task_state.request)

    monkeypatch.setattr(window, "_submit_task", continue_submission)
    try:
        window._resume_after_confirmation()
        publish(commands, manager, 1)
        qtbot.waitUntil(lambda: bool(resumed))
        request = resumed[0]
        assert len(request.transient_images) == 1
        fresh = request.transient_images[0]
        assert fresh.image_id != original.image_id
        assert fresh.source["kind"] == "canvas"
        assert [ref["id"] for ref in request.attachment_context["image_refs"]] == [fresh.image_id]
        assert not window._delegated_execution.grant.revoked_reason
    finally:
        window.close()


@pytest.mark.parametrize("change", ["markup", "project", "playhead", "timeline", "generation",
                                    "adapter", "binding", "foreign_pixels", "task", "timeout"])
def test_owned_seek_does_not_accept_intervening_user_or_owner_changes(commands, timeline, tmp_path, qtbot, change):
    window, manager, capture, _previous = setup_task(commands, timeline, tmp_path, qtbot)
    execution = window._delegated_execution
    try:
        if change == "markup":
            next(iter(commands.canvas.elements_cache.values())).name = "User edit"
        elif change == "project":
            commands.canvas.current_project_file_path = "other.json"
        elif change == "playhead":
            manager.set_current_frame(0)
        elif change == "timeline":
            manager._timeline_revision += 1
        elif change == "generation":
            manager._external_source_generation += 1
        elif change == "adapter":
            commands.runtime.attach("capture", capture)
        elif change == "binding":
            commands.runtime.action_router.adapters["capture"].capture_widget = SimpleNamespace()
        elif change == "foreign_pixels":
            publish(commands, manager, 1, foreign=True)
        elif change == "task":
            window._task_state.decisions.append({"action_id": "other-action"})
        else:
            execution._source_transition["deadline"] = 0
        resumed = []
        assert execution.defer_for_presentation(lambda: resumed.append(True))
        assert not resumed
        assert window._task_state.phase == "blocked"
        assert execution.grant.revoked_reason
        assert execution._source_transition is None
        assert not commands.service._source_transitions
    finally:
        window.close()


def test_stop_discards_owned_seek_wait_without_replaying_navigation(commands, timeline, tmp_path, qtbot):
    window, manager, _capture, _previous = setup_task(commands, timeline, tmp_path, qtbot)
    resumed = []
    try:
        assert window._delegated_execution.defer_for_presentation(lambda: resumed.append(True))
        window.stop_task()
        publish(commands, manager, 1)
        assert not resumed
        assert manager.current_frame == 1
        assert not commands.service._source_transitions
        assert not window._delegated_execution._transition_timer.isActive()
    finally:
        window.close()
