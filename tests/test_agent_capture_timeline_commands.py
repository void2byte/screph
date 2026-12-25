"""Real image timeline append/seek, with shared Agent review and source guards."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtGui import QImage
from PySide6.QtCore import QObject, Signal

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.external.session import ExternalAgentSession, external_catalog
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import write_connection
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
from tests.test_agent_capture_export_operations import _rpc
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from screen_selector.capture.application.playback_controller import PlaybackController
from screen_selector.capture.application.source_controller import SourceController
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.application.timeline_edit_history import CaptureTimelineEditHistory
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.capture.domain.project_timeline_state import (
    build_project_timeline_state, write_project_timeline_state, read_project_timeline_state,
)
from tests.test_capture_timeline_session_history import _View
from tests.test_ai_agent_capture_core_mutations import _FakeCaptureWidget, _FakeSettingsManager
from tests.test_capture_source_settings import isolated_capture_settings_runtime


class _Controller(QObject):
    frame_selected = Signal(int)
    clip_groups_changed = Signal()
    active_clip_group_changed = Signal(str)
    clip_group_branch_requested = Signal(str)


def _branch(reference):
    if reference != "branch-sensors":
        raise ValueError(f"no element {reference}")
    return reference


@pytest.fixture
def timeline(qapp, tmp_path, isolated_capture_settings_runtime):
    paths = []
    for index in range(4):
        path = tmp_path / f"image-{index}.png"
        image = QImage(8, 6, QImage.Format.Format_RGB32)
        image.fill(0xff000000 + index)
        assert image.save(str(path))
        paths.append(str(path))
    manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    source = SourceController(manager, settings)
    playback = PlaybackController(manager, settings)
    playback.frame_changed.connect(manager.set_current_frame)
    assert source.open_media_sources(paths[:2])
    controller = _Controller()
    controller.model = SimpleNamespace(frame_manager=manager, capture_settings=settings,
        capture_edit_state=lambda: {"frames": manager.capture_session_state()},
        restore_edit_state=lambda state: manager.restore_session_state(state["frames"]),
        get_frame_count=manager.get_frame_count, get_current_frame_number=manager.get_current_frame_number)
    controller.source_controller, controller.playback_controller = source, playback
    controller.is_recording = controller.is_paused = controller._has_active_video_cut_worker = lambda: False
    controller.recording_state = lambda: "unavailable"
    controller.has_pending_media_import = lambda: source.is_media_update_pending
    controller.go_to_frame = playback.go_to_frame
    controller._cleanup_started = False
    controller._pending_project_clip_groups = None
    controller.active_clip_group_id = ""
    controller._resolve_clip_group_branch = _branch
    controller.view = _View()
    controller._sync_preview_to_current_frame = controller._update_action_cv_input_availability = Mock()
    controller.project_service = ProjectUndoService(parent=controller)
    controller.parent_widget = SimpleNamespace(window=lambda: SimpleNamespace(project_undo_service=controller.project_service))
    controller.timeline_edit_history = CaptureTimelineEditHistory(controller)
    for name in ("append_image_files", "seek_frame", "get_clip_groups", "set_clip_groups",
                 "inspect_clip_groups", "activate_clip_group", "_sync_active_clip_group", "_refresh_clip_groups",
                 "import_media_sources", "restore_project_timeline_state", "_restore_pending_clip_groups",
                 "report_project_timeline_restore_failure"):
        setattr(controller, name, getattr(ScreenCaptureController, name).__get__(controller))
    manager.timeline_revision_changed.connect(controller._refresh_clip_groups)
    manager.current_frame_changed.connect(controller._sync_active_clip_group)
    yield controller, paths
    controller.project_service.stack.clear()
    source.cleanup()
    playback.cleanup()
    manager.clear_external_source()


def _source(controller):
    return CaptureTemporalSourceService(controller.model.frame_manager).revision_snapshot()


def test_append_uses_committed_clips_preserves_identity_and_seeks_without_playback(timeline):
    controller, paths = timeline
    manager = controller.model.frame_manager
    before = manager.get_timeline_media_source_specs()
    # Reproduce the failed draft's important side effect: settings are ahead of
    # the actual timeline. They must not be used as the append authority.
    controller.model.capture_settings.update_source_settings(source_paths=paths)
    result = controller.append_image_files(paths[2:], expected_source=_source(controller))
    assert result["state"] == "completed"
    assert result["frame_count"] == 4
    assert result["current_frame"] == 2
    assert manager.get_timeline_media_source_specs()[:2] == before
    assert [spec.clip_id for spec in manager.get_timeline_media_source_specs()[:2]] == [spec.clip_id for spec in before]
    assert controller.seek_frame(3, expected_source=_source(controller))["current_frame"] == 3
    assert not controller.playback_controller.is_playing
    assert not controller.playback_controller._playback_timer.isActive()


@pytest.mark.parametrize("mutation", ["revision", "generation", "timeline"])
def test_owner_rejects_stale_source_without_mutation(timeline, mutation):
    controller, paths = timeline
    expected = _source(controller)
    key = {"revision": "timeline_revision", "generation": "source_generation", "timeline": "timeline_id"}[mutation]
    expected[key] = "other" if mutation == "timeline" else expected[key] + 1
    with pytest.raises(ValueError, match="stale_capture_source"):
        controller.append_image_files(paths[2:], expected_source=expected)
    with pytest.raises(ValueError, match="stale_capture_source"):
        controller.seek_frame(1, expected_source=expected)
    assert controller.model.frame_manager.get_frame_count() == 2


def test_owner_rejects_missing_files_invalid_frame_and_active_playback(timeline, tmp_path):
    controller, paths = timeline
    for index in (-1, 2, True):
        with pytest.raises(ValueError, match="capture_frame_out_of_range"):
            controller.seek_frame(index, expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_image_file_missing"):
        controller.append_image_files([str(tmp_path / "missing.png")], expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_append_requires_image_file_timeline"):
        controller.append_image_files([str(tmp_path)], expected_source=_source(controller))
    controller.playback_controller._playback_state = "playing"
    with pytest.raises(ValueError, match="capture_timeline_busy"):
        controller.seek_frame(1, expected_source=_source(controller))
    controller.playback_controller._playback_state = "stopped"
    controller.recording_state = lambda: "stopping"
    with pytest.raises(ValueError, match="capture_timeline_busy"):
        controller.append_image_files(paths[2:], expected_source=_source(controller))
    assert controller.model.frame_manager.get_frame_count() == 2


def test_import_reissues_selected_frame_after_final_timeline_identity(timeline):
    controller, paths = timeline
    manager = controller.model.frame_manager
    publications = []
    controller.frame_selected.connect(lambda frame: publications.append((frame, _source(controller))))
    # Production source_loaded emits selection before SourceController restores
    # the persisted identity. Index zero itself does not emit a frame change.
    controller.source_controller.source_loaded.connect(
        lambda *_: controller.frame_selected.emit(manager.current_frame))
    assert controller.import_media_sources(paths[:2], append=False, focus_frame_index=0,
        timeline_id="saved-project-timeline", timeline_revision=51)
    assert len(publications) >= 2
    assert publications[0][1]["timeline_id"] != "saved-project-timeline"
    assert publications[-1] == (0, _source(controller))
    assert publications[-1][1]["timeline_id"] == "saved-project-timeline"
    assert publications[-1][1]["timeline_revision"] == 51


def _agent(controller, tmp_path):
    manager = controller.model.frame_manager
    widget = _FakeCaptureWidget(frame_count=2)
    widget.controller = controller
    widget.temporal_source_service = CaptureTemporalSourceService(manager)
    widget.get_frame_count = manager.get_frame_count
    controller.model.get_current_frame_number = manager.get_current_frame_number
    controller.model.get_statistics = lambda: {}
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl",
            mirror_project_history=False, auto_save_turn_docs=False))
    runtime.attach("capture", widget)
    return runtime


def test_shared_agent_preview_review_apply_and_stale_rejection(timeline, tmp_path):
    controller, paths = timeline
    manager = controller.model.frame_manager
    runtime = _agent(controller, tmp_path)
    def revision():
        return runtime.preview_action(ActionRequest(kind="capture.inspect_timeline")).output_payload["revision"]
    request = ActionRequest(kind="capture.append_image_files",
        input_payload={"paths": paths[2:], "expected_revision": revision()})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert manager.get_frame_count() == 2

    rejected = runtime.apply_action(replace(request, confirmed=True))
    assert rejected.status is ActionStatus.BLOCKED
    applied = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.APPLIED, applied
    assert applied.output_payload["frame_count"] == 4
    inspect = runtime.preview_action(ActionRequest(kind="capture.inspect_clip_groups"))
    assert inspect.status is ActionStatus.PREVIEW, inspect
    group_request = ActionRequest(kind="capture.set_clip_groups", input_payload={
        "clip_groups": [_group(manager)], "expected_revision": inspect.output_payload["revision"]})
    group_preview = runtime.preview_action(group_request)
    assert group_preview.status is ActionStatus.PREVIEW, group_preview
    group_applied = runtime.apply_action(replace(group_request, confirmed=True, preview_token=group_preview.preview_token))
    assert group_applied.status is ActionStatus.APPLIED, group_applied
    assert manager.get_clip_groups()[0]["group_id"] == "sensors"
    seek = ActionRequest(kind="capture.seek_frame",
        input_payload={"frame_index": 3, "expected_revision": revision()})
    preview = runtime.preview_action(seek)
    assert preview.status is ActionStatus.PREVIEW, preview
    applied = runtime.apply_action(replace(seek, confirmed=True, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.APPLIED, applied
    assert manager.get_current_frame_number() == 3
    seek = replace(seek, input_payload={"frame_index": 0, "expected_revision": revision()})
    preview = runtime.preview_action(seek)
    controller.go_to_frame(1)
    stale = runtime.apply_action(replace(seek, confirmed=True, preview_token=preview.preview_token))
    assert stale.status is ActionStatus.BLOCKED
    assert manager.get_current_frame_number() == 1


def test_external_http_append_requires_review_and_returns_committed_owner_state(timeline, qtbot, tmp_path):
    controller, paths = timeline
    manager = controller.model.frame_manager
    runtime = _agent(controller, tmp_path)
    context = AgentContextSnapshot("capture", competence="capture", session_id="timeline-fixture")
    request = AgentChatRequest("append-turn", context.session_id, "Append images", invocation_context={"competence": "capture"})
    external = ExternalAgentSession(runtime, status_provider=lambda: {})
    external.begin_turn(request, context)
    results = []
    external.result.connect(results.append)
    server = AuthenticatedLoopbackMcpServer(server_name="timeline-fixture", catalog=external_catalog, call_tool=external.call)
    try:
        with server:
            connection = tmp_path / "private" / "connection.json"
            write_connection(connection, server.config)
            client = ScrephClient(connection)
            observed = _rpc(qtbot, client, "screph_call", {"name": "capture.inspect_clip_groups", "arguments": {}})
            assert observed["status"] == "applied", observed
            proposal = _rpc(qtbot, client, "screph_call", {"name": "capture.append_image_files", "arguments": {
                "paths": paths[2:], "expected_revision": observed["output"]["revision"]}})
            assert proposal["status"] == "preview", proposal
            assert manager.get_frame_count() == 2
            qtbot.waitUntil(lambda: bool(results))
            action = results[-1].proposed_actions[0]
            applied = runtime.apply_action(ActionRequest(action["kind"], action["input_payload"],
                context=context, confirmed=True, request_id=action["action_id"], preview_token=action["preview_token"]))
            assert applied.status is ActionStatus.APPLIED, applied
            assert applied.output_payload["state"] == "completed"
            assert len(applied.output_payload["added_clip_ids"]) == 2
            assert manager.get_frame_count() == 4
    finally:
        external.cancel()
        qtbot.waitUntil(lambda: not external._cleanup_thread.is_alive())


def _group(manager):
    clips = manager.get_timeline_media_clips()
    return {"group_id": "sensors", "label": "Датчики конвейера в цехе",
        "branch_element_id": "branch-sensors", "member_clip_ids": [row["clip_id"] for row in clips],
        "entry_clip_id": clips[0]["clip_id"], "entry_frame_offset": 0}


def test_clip_groups_persist_undo_redo_and_follow_exact_frame(timeline, tmp_path):
    controller, paths = timeline
    manager = controller.model.frame_manager
    original = manager.get_timeline_media_source_specs()
    group = _group(manager)
    result = controller.set_clip_groups([group], expected_source=_source(controller))
    assert result["state"] == "completed"
    assert controller.active_clip_group_id == "sensors"
    assert controller.project_service.undo().ok
    assert manager.get_clip_groups() == []
    assert controller.project_service.redo().ok
    assert manager.get_clip_groups() == [group]
    state = build_project_timeline_state(sources=original, clips=manager.get_timeline_media_clips(),
        frame_count=2, current_frame=1, timeline_id=manager.timeline_id,
        timeline_revision=manager.timeline_revision, clip_groups=manager.get_clip_groups())
    project = tmp_path / "project.json"
    write_project_timeline_state(project, state)
    restored = read_project_timeline_state(project)
    assert list(restored.clip_groups) == [group]
    assert restored.sources == original
    manager.set_clip_groups([])
    assert controller.restore_project_timeline_state(restored)
    assert manager.get_clip_groups() == [group]
    assert manager.current_frame == 1
    # Adding an ungrouped image preserves existing roles and selects no group.
    controller.append_image_files(paths[2:], expected_source=_source(controller))
    assert manager.get_clip_groups() == [group]
    assert controller.active_clip_group_id == ""
    controller.seek_frame(1, expected_source=_source(controller))
    assert controller.active_clip_group_id == "sensors"
    selected_frame = manager.current_frame
    branches = []
    controller.clip_group_branch_requested.connect(branches.append)
    assert controller.activate_clip_group("sensors")
    assert branches == ["branch-sensors"]
    assert manager.current_frame == selected_frame


@pytest.mark.parametrize("invalid", ["missing_clip", "duplicate_membership", "missing_branch", "bad_entry"])
def test_clip_groups_reject_invalid_binding_without_mutation(timeline, invalid):
    controller, _ = timeline
    manager = controller.model.frame_manager
    groups = [_group(manager)]
    if invalid == "missing_clip":
        groups[0]["member_clip_ids"] = ["not-a-clip"]
    elif invalid == "duplicate_membership":
        groups.append(dict(groups[0], group_id="other"))
    elif invalid == "missing_branch":
        groups[0]["branch_element_id"] = "deleted-branch"
    else:
        groups[0]["entry_frame_offset"] = 2
    with pytest.raises(ValueError) as refused:
        controller.set_clip_groups(groups, expected_source=_source(controller))
    if invalid == "missing_branch":
        assert "sensors" in str(refused.value) and "deleted-branch" in str(refused.value)
    assert manager.get_clip_groups() == []
    assert manager.get_frame_count() == 2
