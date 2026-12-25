"""A task follows the frame its own timeline edit left under the playhead.

Appending, removing or reordering clips commits the timeline at once, while
Capture publishes the frame under the playhead on Canvas later. A turn that
starts in between binds its tools to a revision which this publication makes
stale: every later call answers ``agent.canvas.turn_stale``.
"""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.selector.application.element_commands import ElementCommandService
from tests.test_ai_agent_capture_seek_transition import _PlayheadFramePort, publish
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_agent_capture_timeline_commands import (
    timeline as timeline_fixture, isolated_capture_settings_runtime, _agent,
)
from tests.test_ai_agent_task_lifecycle import window_for
from tests.test_image_edit_agent import _window

commands = commands_fixture
timeline = timeline_fixture


def apply_edit(commands, timeline, tmp_path, qtbot, *, publication_pending, attach_frame=False):
    """A delegated task whose own ``capture.append_image_files`` has just been applied."""
    controller, paths = timeline
    manager = controller.model.frame_manager
    capture = _agent(controller, tmp_path / "capture").action_router.adapters["capture"].capture_widget
    capture.get_current_frame_number = manager.get_current_frame_number
    commands.runtime.attach("capture", capture)
    pending = [None]
    logic = commands.canvas.main_window_logic
    logic.screen_capture_widget = capture
    logic.capture_bridge = SimpleNamespace(pending_frame_publication=lambda: pending[0])
    publish(commands, manager, 0)
    window = window_for(commands, tmp_path, qtbot)
    execution = window._delegated_execution
    request = AgentChatRequest("task", window.store.session_id, "Add the new screenshots")
    if attach_frame:
        frame = commands.runtime.capture_canvas_frame()
        attachment = request.as_dict()["attachment_context"]
        attachment["image_refs"] = [frame.reference()]
        request = replace(request, transient_images=(frame,), attachment_context=attachment)
    request = execution.begin(request, mode="delegated")
    window._task_state.begin(request, {})
    window._task_state.phase = "ready_to_resume"
    revision = commands.runtime.preview_action(ActionRequest(kind="capture.inspect_timeline")).output_payload["revision"]
    action = ActionRequest(kind="capture.append_image_files", request_id="owned-append",
                           input_payload={"paths": paths[2:], "expected_revision": revision}, context=window.context)
    preview = commands.runtime.preview_action(action)
    assert preview.status is ActionStatus.PREVIEW, preview
    result = commands.runtime.apply_action(replace(action, confirmed=True, preview_token=preview.preview_token))
    assert result.status is ActionStatus.APPLIED, result
    assert manager.current_frame == 2  # the first added image
    if publication_pending:
        pending[0] = manager.current_frame  # Capture is preparing its pixels for Canvas
    window._task_state.decisions.append({"action_id": action.request_id, "status": "applied"})
    execution.observe_applied(action, result)
    return window, manager, pending


def test_the_next_turn_waits_for_the_frame_the_edit_is_still_publishing(
    commands, timeline, tmp_path, qtbot, monkeypatch,
):
    window, manager, pending = apply_edit(commands, timeline, tmp_path, qtbot, publication_pending=True)
    execution = window._delegated_execution
    assert execution._source_transition is not None
    # A turn started now would be bound to the state before the publication.
    early = commands.runtime.create_tool_session(
        AgentChatRequest("early-turn", window.store.session_id, "Inspect"), commands.context)
    resumed = []

    def continue_submission(_text, *, input_channel):
        assert input_channel == "continuation"
        execution.require_current()
        fresh = commands.runtime.create_tool_session(
            AgentChatRequest("next-turn", window.store.session_id, "Inspect"), commands.context)
        resumed.append(fresh.invoke("canvas.inspect_objects", {}).payload["status"])

    monkeypatch.setattr(window, "_submit_task", continue_submission)
    try:
        window._resume_after_confirmation()
        assert not resumed and execution._transition_timer.isActive()
        publish(commands, manager, manager.current_frame)
        pending[0] = None
        qtbot.waitUntil(lambda: bool(resumed))
        assert resumed == ["applied"]
        assert execution._source_transition is None and not execution.grant.revoked_reason
        assert early.invoke("canvas.inspect_objects", {}).payload["error_code"] == "agent.canvas.turn_stale"
    finally:
        window.close()


def test_an_edit_with_no_pending_publication_continues_at_once(commands, timeline, tmp_path, qtbot, monkeypatch):
    window, _manager, _pending = apply_edit(commands, timeline, tmp_path, qtbot, publication_pending=False)
    execution = window._delegated_execution
    resumed = []

    def continue_submission(_text, *, input_channel):
        execution.require_current()
        resumed.append(True)

    monkeypatch.setattr(window, "_submit_task", continue_submission)
    try:
        assert execution._source_transition is None
        window._resume_after_confirmation()
        assert resumed == [True] and not execution.grant.revoked_reason
    finally:
        window.close()


def test_the_canvas_frame_attached_to_the_task_follows_the_edit(commands, timeline, tmp_path, qtbot, monkeypatch):
    monkeypatch.setattr(commands.runtime, "_require_canvas_image_policy", lambda: None)
    monkeypatch.setattr(commands.runtime, "canvas_frame_attachment",
                        _PlayheadFramePort(timeline[0].model.frame_manager))
    window, manager, pending = apply_edit(
        commands, timeline, tmp_path, qtbot, publication_pending=True, attach_frame=True)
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
        publish(commands, manager, manager.current_frame)
        pending[0] = None
        qtbot.waitUntil(lambda: bool(resumed))
        fresh = resumed[0].transient_images[0]
        assert fresh.image_id != original.image_id and fresh.source["frame"] == manager.current_frame
        assert [ref["id"] for ref in resumed[0].attachment_context["image_refs"]] == [fresh.image_id]
    finally:
        window.close()


def test_a_playhead_moved_by_someone_else_during_the_wait_stops_the_task(commands, timeline, tmp_path, qtbot):
    window, manager, _pending = apply_edit(commands, timeline, tmp_path, qtbot, publication_pending=True)
    execution = window._delegated_execution
    try:
        manager.set_current_frame(0)
        resumed = []
        assert execution.defer_for_presentation(lambda: resumed.append(True))
        assert not resumed and window._task_state.phase == "blocked"
        assert execution.grant.revoked_reason and execution._source_transition is None
        assert not commands.service._source_transitions
    finally:
        window.close()


def test_the_selector_reports_the_publication_a_timeline_edit_leaves_pending(qtbot, monkeypatch, tmp_path):
    """The real window: which edits leave a frame on its way to Canvas, and when it arrives."""
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        paths = []
        for index in range(4):
            path = tmp_path / f"shot-{index}.png"
            image = QImage(160, 100, QImage.Format.Format_RGB32)
            image.fill(QColor(40 * index + 30, 90, 200 - 40 * index))
            assert image.save(str(path))
            paths.append(str(path))
        canvas = window.canvas_controller
        controller = window.screen_capture_widget.controller
        manager = controller.model.frame_manager
        controller._resolve_clip_group_branch = lambda branch: branch
        service = ElementCommandService(canvas)

        def source():
            return CaptureTemporalSourceService(manager).revision_snapshot()

        def shown(frame):
            preview = dict(getattr(getattr(canvas.image_source, "context", None), "metadata", {}).get(
                "preview_timeline_context", {}))
            return (preview.get("frame_index"), preview.get("timeline_revision")) == (frame, manager.timeline_revision)

        controller.append_image_files(paths[:2], expected_source=source())
        qtbot.waitUntil(lambda: shown(0), timeout=10000)

        def follow(result):
            """The owner port after an edit: the transition, then the revision Canvas settles on."""
            before = service.capture_turn_revision()
            transition = service.prepare_pending_source_frame_transition(
                before, timeline_id=result["source"]["timeline_id"],
                timeline_revision=result["source"]["timeline_revision"])
            assert transition is not None
            assert service.consume_source_frame_transition(transition) is None  # not on Canvas yet
            qtbot.waitUntil(lambda: shown(manager.current_frame), timeout=10000)
            settled = service.consume_source_frame_transition(transition)
            assert settled is not None and not before.matches(settled)
            service.require_turn_revision(settled)
            assert window.capture_bridge.pending_frame_publication() is None

        follow(controller.append_image_files(paths[2:], expected_source=source()))
        assert manager.current_frame == 2
        clips = [clip["clip_id"] for clip in manager.get_timeline_media_clips()]
        follow(controller.reorder_clips(list(reversed(clips)), expected_source=source()))

        # Clip groups without reordering change the timeline revision only: nothing is published.
        clips = [clip["clip_id"] for clip in manager.get_timeline_media_clips()]
        group = {"group_id": "g", "label": "Group", "branch_element_id": "branch",
                 "member_clip_ids": [clips[3], clips[1]], "entry_clip_id": clips[3], "entry_frame_offset": 0}
        result = controller.set_clip_groups([group], expected_source=source(), arrange=False)
        after = service.capture_turn_revision()
        assert service.prepare_pending_source_frame_transition(
            after, timeline_id=result["source"]["timeline_id"],
            timeline_revision=result["source"]["timeline_revision"]) is None
        qtbot.wait(300)
        service.require_turn_revision(after)

        follow(controller.set_clip_groups([group], expected_source=source(), arrange=True))
        clips = [clip["clip_id"] for clip in manager.get_timeline_media_clips()]
        follow(controller.remove_clips([clips[0]], expected_source=source()))
    finally:
        window._closing_for_update = True
        window.close()
