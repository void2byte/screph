"""Exact delayed Capture publication advances a task, never its image receipts."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_ai_agent_task_lifecycle import window_for

commands = commands_fixture


class CaptureManager:
    timeline_id = "timeline-owned"
    timeline_revision = 2
    current_frame = 2
    external_source_generation = 1

    def timeline_mapping_service(self):
        return self

    def resolve_placement(self, index):
        return SimpleNamespace(source_frame_ref=SourceFrameRef("asset", "revision", source_frame_ordinal=index))


def install_capture(commands):
    manager = CaptureManager()
    commands.canvas.main_window_logic.screen_capture_widget = SimpleNamespace(
        model=SimpleNamespace(frame_manager=manager))
    return manager


def publish(commands, manager, *, frame=2, asset="asset", color="blue"):
    image = QImage(32, 24, QImage.Format.Format_RGBA8888)
    image.fill(color)
    source_ref = f"{asset}@revision"
    preview = {"timeline_id": manager.timeline_id, "timeline_revision": manager.timeline_revision,
               "frame_index": frame, "source_ref": source_ref, "frame_ref": f"{source_ref}:{frame}"}
    context = replace(CanvasImageContext.from_image_size(width=32, height=24),
                      source_image_sha256=f"pixel-{color}", metadata={"preview_timeline_context": preview})
    commands.canvas.set_image_source(CanvasImageSource.from_qimage(
        image, context=context, source_ref=source_ref, frame_ref=preview["frame_ref"]))


def prepare(commands, manager):
    revision = commands.service.capture_turn_revision()
    token = commands.service.prepare_source_frame_transition(
        revision, frame_index=2, timeline_id=manager.timeline_id, timeline_revision=manager.timeline_revision)
    return revision, token


def test_delayed_preview_rebases_once_and_retains_strict_old_revision(commands):
    manager = install_capture(commands)
    previous, token = prepare(commands, manager)
    assert commands.service.consume_source_frame_transition(token) is None
    publish(commands, manager)
    with pytest.raises(ElementCommandError, match="project changed"):
        commands.service.require_turn_revision(previous)
    current = commands.service.consume_source_frame_transition(token)
    commands.service.require_turn_revision(current)
    assert current.markup_digest == previous.markup_digest
    assert current.source_revision == previous.source_revision + 1
    with pytest.raises(ElementCommandError, match="already consumed"):
        commands.service.consume_source_frame_transition(token)


@pytest.mark.parametrize("change", ["markup", "history", "project", "capture_owner", "timeline", "generation", "playhead", "foreign_source", "two_publications"])
def test_owned_navigation_rejects_intervening_changes(commands, change):
    manager = install_capture(commands)
    _previous, token = prepare(commands, manager)
    publish(commands, manager, asset="foreign" if change == "foreign_source" else "asset")
    if change == "markup":
        next(iter(commands.canvas.elements_cache.values())).name = "Foreign edit"
    elif change == "history":
        commands.history.reset_for_document(commands.history.project_generation + 1, initially_clean=True)
    elif change == "project":
        commands.canvas.current_project_file_path = "foreign-project.json"
    elif change == "capture_owner":
        commands.canvas.main_window_logic.screen_capture_widget.model.frame_manager = CaptureManager()
    elif change == "timeline":
        manager.timeline_revision += 1
    elif change == "generation":
        manager.external_source_generation += 1
    elif change == "playhead":
        manager.current_frame = 1
    elif change == "two_publications":
        publish(commands, manager, color="red")
    with pytest.raises(ElementCommandError) as rejected:
        commands.service.consume_source_frame_transition(token)
    assert rejected.value.code == "turn_stale"
    with pytest.raises(ElementCommandError, match="expired"):
        commands.service.consume_source_frame_transition(token)


def setup_task(commands, tmp_path, qtbot, *, kind="cv.sequence.select_frame"):
    manager = install_capture(commands)
    window = window_for(commands, tmp_path, qtbot)
    execution = window._delegated_execution
    request = execution.begin(AgentChatRequest("task", window.store.session_id, "Inspect sequence"), mode="delegated")
    window._task_state.begin(request, {})
    window._task_state.phase = "ready_to_resume"
    arguments = ({"frame_index": 2} if kind == "cv.sequence.select_frame" else
                 {"start_frame": 0, "end_frame": 7, "anchor_frame": 2})
    action = ActionRequest(kind=kind, request_id="owned-frame-action",
                           input_payload={**arguments, "expected_revision": "before"}, context=window.context)
    window._task_state.decisions.append({"action_id": action.request_id, "status": "applied"})
    receipt = {"source_identity": {"project_ref": "owned", "project_revision": 1,
                                   "timeline_id": manager.timeline_id, "timeline_revision": manager.timeline_revision},
               "scope": {"start_frame": 0, "end_frame": 2 if kind == "cv.sequence.select_frame" else 7, "anchor_frame": 2},
               "provider_id": "method", "recipe_digest": "recipe", "selected_run_id": "run",
               "baseline": None, "experiment_library_digest": "", "revision": "after"}
    sequence = SimpleNamespace(snapshot=lambda: (None, dict(receipt)))
    commands.runtime.action_router.adapters["cv"] = SimpleNamespace(sequence=sequence)
    execution.observe_applied(action, ActionResult(kind=action.kind, competence="cv", status=ActionStatus.APPLIED,
                                                  output_payload=receipt))
    return window, manager, receipt


@pytest.mark.parametrize("kind", ["cv.sequence.select_frame", "cv.sequence.select_range"])
def test_continuation_waits_for_exact_preview_and_rechecks_original_images(commands, tmp_path, qtbot, monkeypatch, kind):
    window, manager, _receipt = setup_task(commands, tmp_path, qtbot, kind=kind)
    checked, resumed = [], []
    image = SimpleNamespace(source={"kind": "sequence_frame"}, image_id="original-approved-frame")
    window._task_state.request = replace(window._task_state.request, transient_images=(image,))
    monkeypatch.setattr(window.runtime, "require_current_canvas_frame", lambda item: checked.append(item))

    def continue_task():
        if window._delegated_execution.defer_for_presentation(continue_task):
            return
        window._delegated_execution.require_current()
        resumed.append(True)

    try:
        continue_task()
        assert not resumed and window._delegated_execution._transition_timer.isActive()
        publish(commands, manager)
        qtbot.waitUntil(lambda: bool(resumed))
        assert resumed == [True] and checked == [image]
        assert window._task_state.request.transient_images == (image,)
        assert window._delegated_execution._source_transition is None
    finally:
        window.close()


@pytest.mark.parametrize("kind", ["cv.sequence.select_frame", "cv.sequence.select_range"])
def test_sequence_receipt_change_blocks_and_cancels_transition(commands, tmp_path, qtbot, kind):
    window, manager, receipt = setup_task(commands, tmp_path, qtbot, kind=kind)
    try:
        receipt["recipe_digest"] = "foreign"
        resumed = []
        assert window._delegated_execution.defer_for_presentation(lambda: resumed.append(True))
        assert not resumed
        assert window._task_state.phase == "blocked"
        assert window._delegated_execution.grant.revoked_reason == "agent.sequence.frame_transition_context_changed"
        assert not commands.service._source_transitions
        assert not window._delegated_execution._transition_timer.isActive()
    finally:
        window.close()


@pytest.mark.parametrize("images_allowed", [True, False])
def test_source_transition_never_revives_the_old_canvas_attachment(
        commands, tmp_path, qtbot, monkeypatch, images_allowed):
    from ai_agent.adapters.canvas_frames import CanvasFrameAttachmentPort
    from ai_agent.chat.transient_images import AgentImageError
    from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import CanvasPixelSourceResolver

    initial_manager = install_capture(commands)
    publish(commands, initial_manager, frame=0)
    commands.canvas.canvas_pixel_source_resolver = CanvasPixelSourceResolver(
        source_provider=lambda: commands.canvas.image_source,
        revision_provider=lambda: (commands.canvas.source_revision, commands.canvas._context_revision))
    attachment = CanvasFrameAttachmentPort(commands.canvas)
    image = attachment.capture()
    original = image.reference()
    window, manager, _receipt = setup_task(commands, tmp_path, qtbot)
    window._task_state.request = replace(window._task_state.request, transient_images=(image,))
    monkeypatch.setattr(window.runtime, "require_current_canvas_frame", attachment.require_current)
    monkeypatch.setattr(window.runtime, "canvas_frame_attachment", attachment)
    if images_allowed:
        monkeypatch.setattr(window.runtime, "_require_canvas_image_policy", lambda: None)
    try:
        publish(commands, manager)
        window._delegated_execution.require_current()
        with pytest.raises(AgentImageError, match="canvas.frame_changed"):
            attachment.require_current(image)
        assert image.reference() == original
        images = window._task_state.request.transient_images
        references = window._task_state.request.attachment_context["image_refs"]
        assert [item["id"] for item in references] == [item.image_id for item in images]
        if images_allowed:
            fresh, = images
            assert fresh.image_id != image.image_id
            attachment.require_current(fresh)
        else:
            assert images == ()
    finally:
        window.close()


def test_stop_cancels_pending_preview_continuation(commands, tmp_path, qtbot):
    window, _manager, _receipt = setup_task(commands, tmp_path, qtbot)
    resumed = []
    try:
        assert window._delegated_execution.defer_for_presentation(lambda: resumed.append(True))
        window.stop_task()
        assert not resumed and not window._delegated_execution._transition_timer.isActive()
        assert window._delegated_execution._source_transition is None
        assert not commands.service._source_transitions
    finally:
        window.close()


def test_expected_stale_continuation_blocks_without_unhandled_log_or_dialog(commands, tmp_path, qtbot, monkeypatch, caplog):
    window = window_for(commands, tmp_path, qtbot)
    request = window._delegated_execution.begin(AgentChatRequest("task", window.store.session_id, "Continue"), mode="delegated")
    window._task_state.begin(request, {})
    window._task_state.phase = "ready_to_resume"
    next(iter(commands.canvas.elements_cache.values())).name = "Outside edit"
    monkeypatch.setattr(window, "_submit_task", lambda *_args, **_kwargs: window._delegated_execution.require_current())
    monkeypatch.setattr("ai_agent.ui.workspace.notifications.critical", lambda *_args, **_kwargs: pytest.fail("stale is expected"))
    try:
        window.submit_task_text("Continue", input_channel="continuation")
        assert window._task_state.phase == "blocked"
        assert window._delegated_execution.grant.revoked_reason == "turn_stale"
        assert "проект изменился" in window.views.status_label.text()
        assert not any(record.exc_info or record.message == "agent.workspace.submit_failed" for record in caplog.records)
    finally:
        window.close()
