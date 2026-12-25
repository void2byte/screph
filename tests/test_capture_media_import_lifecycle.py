from __future__ import annotations

from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from shiboken6 import isValid

from screen_selector.capture.application import live_capture, media_import_jobs
from screen_selector.capture.application.media_import import MediaImportResult, VideoFrameDecodeResult
from screen_selector.capture.application.source_controller import SourceController
from screen_selector.capture.domain.frame_manager import FrameManager


class _Settings(QObject):
    fps_changed = Signal(int)
    source_settings_changed = Signal(object)
    fps = 10

    def __init__(self):
        super().__init__()
        self.source_settings = SimpleNamespace(
            source_type="screen", camera_index=0, backend="auto", stream_url="",
            source_last_directory="", source_path="", source_paths=[],
        )
        self.buffer_settings = SimpleNamespace(size_mb=10, auto_flush=False, flush_threshold=0.8)

    def update_source_settings(self, **changes):
        for key, value in changes.items():
            setattr(self.source_settings, key, value)
        self.source_settings_changed.emit(self.source_settings)


@pytest.fixture
def imports(qtbot, tmp_path, monkeypatch):
    entered, release = Event(), Event()
    old = tmp_path / "old.png"
    new = tmp_path / "new.png"
    for path, color in [(old, QColor("red")), (new, QColor("blue"))]:
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(color)
        assert image.save(str(path))

    def prepare(*, job_id, operation, specs, success_message, status_callback, **_kwargs):
        if specs[0].path == str(old):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test did not release the simulated decoder")
        status_callback("Подготовка первого кадра...")
        return MediaImportResult(
            job_id, operation, True, specs, success_message,
            first_frame=QImage(specs[0].path),
        )

    monkeypatch.setattr(media_import_jobs, "import_media_sources", prepare)
    frames = FrameManager()
    previous = QPixmap(8, 8)
    previous.fill(QColor("green"))
    frames.add_frame(previous)
    settings = _Settings()
    controller = SourceController(frames, settings)
    # Exercise the real thread/commit path with deterministic image inputs.
    monkeypatch.setattr(controller, "_requires_async_media_import", lambda specs: specs[0].path == str(old))
    states, signal_threads = [], []
    controller.media_import_state_changed.connect(states.append)
    controller.source_loaded.connect(lambda *_: signal_threads.append(QThread.currentThread()))
    state = SimpleNamespace(
        controller=controller, frames=frames, settings=settings,
        old=old, new=new, entered=entered, release=release,
        states=states, signal_threads=signal_threads,
    )
    yield state
    release.set()
    if isValid(controller):
        host = controller._live
        controller.cleanup()
        qtbot.waitUntil(lambda: host.snapshot()["process_count"] == 0, timeout=5000)
        controller.deleteLater()
    qtbot.waitUntil(lambda: not media_import_jobs._RUNNING_IMPORTS, timeout=3000)
    frames.deleteLater()
    settings.deleteLater()


def _start_blocked_import(state, qtbot):
    assert state.controller.replace_media_sources([str(state.old)])
    qtbot.waitUntil(state.entered.is_set)
    assert state.controller.has_active_media_import()
    assert state.controller.is_media_update_pending


def test_folder_import_freezes_members_for_agent_samples_on_existing_service(tmp_path, qtbot):
    from concurrent.futures import ThreadPoolExecutor

    from ai_agent.adapters.cv_sequence_images import (
        decode_sequence_images, prepare_sequence_images, require_current_sequence_image,
    )
    from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
    from screen_selector.cv.sequences.contracts import SequenceScope

    paths = []
    for index in range(170, 180):
        path = tmp_path / f"frame_{index}.bmp"
        image = QImage(12, 8, QImage.Format.Format_RGB32)
        image.fill(QColor(index, 20, 40))
        assert image.save(str(path))
        paths.append(str(path))
    # The worker excludes unreadable members before the timeline is installed.
    (tmp_path / "frame_169.bmp").write_bytes(b"invalid image")
    frames = FrameManager()
    service = CaptureTemporalSourceService(frames)  # Created before importing.
    settings = _Settings()
    controller = SourceController(frames, settings)
    try:
        assert controller.replace_media_sources([str(tmp_path)])
        qtbot.waitUntil(lambda: not controller.is_media_update_pending, timeout=5000)
        assert frames.get_frame_count() == 10
        assert frames.get_timeline_media_source_specs()[0].resolved_frame_paths == tuple(paths)
        context = SimpleNamespace(
            source_ready=True, scope=SequenceScope(0, 2, 0), source_frame_count=10,
            project_ref="fixture", project_revision=1,
            timeline_id=frames.timeline_id, timeline_revision=frames.timeline_revision,
        )
        prepared = prepare_sequence_images(context, service)
        with ThreadPoolExecutor(max_workers=1) as worker:
            images = worker.submit(decode_sequence_images, prepared).result(timeout=5)
        assert [image.source["frame_index"] for image in images] == [0, 1, 2]
        for index, image in enumerate(images):
            require_current_sequence_image(image, context, service)
            assert image.rgba[:4] == bytes((170 + index, 20, 40, 255))
            assert image.source["source_frame_ref"] == prepared.snapshot.entries[index].source_frame_ref.to_dict()
    finally:
        controller.cleanup()
        qtbot.waitUntil(lambda: not media_import_jobs._RUNNING_IMPORTS, timeout=3000)
        frames.deleteLater()
        settings.deleteLater()


def test_panel_cancel_keeps_current_frames_and_rejects_late_import(imports, qtbot, monkeypatch, tmp_path):
    from screen_selector.capture.controller import ScreenCaptureController
    from screen_selector.capture.domain.media_source_history import MediaSourceHistoryStore
    from screen_selector.capture.ui import capture_source_panel

    monkeypatch.setattr(capture_source_panel, "MediaSourceHistoryStore", lambda: MediaSourceHistoryStore(tmp_path / "history.json"))
    panel = capture_source_panel.CaptureSourcePanel()
    qtbot.addWidget(panel)
    panel.set_source_type("media_files")
    preview_sync = []
    published_states = []
    owner = SimpleNamespace(
        source_controller=imports.controller, view=panel,
        _sync_preview_to_current_frame=lambda: preview_sync.append(True),
        media_import_state_changed=SimpleNamespace(emit=published_states.append),
    )
    panel.cancel_import_requested.connect(lambda: ScreenCaptureController._on_cancel_import_requested(owner))
    imports.controller.media_import_state_changed.connect(
        lambda payload: ScreenCaptureController._on_media_import_state_changed(owner, payload)
    )
    imports.controller.source_status_changed.connect(panel.set_source_status)
    _start_blocked_import(imports, qtbot)
    assert panel.cancel_import_btn.isHidden() is False
    panel.cancel_import_btn.click()
    assert not imports.release.is_set()
    assert not imports.controller.is_media_update_pending
    assert imports.states[-1]["state"] == "cancelled"
    assert published_states[-1]["state"] == "cancelled"
    assert panel.cancel_import_btn.isHidden()
    assert preview_sync == [True]
    imports.release.set()
    assert imports.controller.wait_for_active_media_import(timeout_ms=2000)
    assert imports.frames.get_frame_count() == 1
    assert imports.frames.get_frame(0).toImage().pixelColor(0, 0) == QColor("green")
    assert imports.signal_threads == []


@pytest.mark.parametrize("recording", ["idle", "recording", "paused", "stop_failed"])
def test_project_clear_stops_recording_and_discards_pending_import(imports, qtbot, recording):
    from screen_selector.capture.controller import ScreenCaptureController

    state = imports
    _start_blocked_import(state, qtbot)
    active = recording in {"recording", "stop_failed"}
    paused = recording == "paused"
    preview_cleared = []

    def stop_recording():
        nonlocal active, paused
        if recording == "stop_failed":
            return False
        active = paused = False
        return True

    def clear_frames():
        assert not active and not paused
        assert not state.controller.is_media_update_pending
        state.frames.clear_frames()

    owner = SimpleNamespace(
        playback_controller=SimpleNamespace(stop_playback=lambda: None),
        is_recording=lambda: active,
        is_paused=lambda: paused,
        stop_recording=stop_recording,
        source_controller=state.controller,
        model=SimpleNamespace(clear_frames=clear_frames, capture_settings=state.settings),
        view=SimpleNamespace(clear_preview=lambda: preview_cleared.append(True)),
    )
    if recording == "stop_failed":
        with pytest.raises(RuntimeError, match="capture_recording_stop_failed"):
            ScreenCaptureController.clear_project_timeline(owner)
        assert state.frames.get_frame_count() == 1
        assert state.controller.is_media_update_pending
        assert not preview_cleared
        return

    ScreenCaptureController.clear_project_timeline(owner)
    assert not state.release.is_set()  # Reset did not wait for the blocked decoder.
    assert not active and not paused
    assert state.frames.get_frame_count() == 0
    assert state.controller._last_preview is None
    assert preview_cleared == [True]
    state.release.set()
    assert state.controller.wait_for_active_media_import(timeout_ms=2000)
    assert state.frames.get_frame_count() == 0
    assert state.signal_threads == []
    assert state.settings.source_settings.source_type == "screen"


def test_sync_replacement_rejects_late_result_and_progress(imports, qtbot):
    state = imports
    _start_blocked_import(state, qtbot)
    assert state.controller.replace_media_sources([str(state.new)])
    status_count = len(state.states)
    state.release.set()
    assert state.controller.wait_for_active_media_import(timeout_ms=2000)
    assert len(state.states) == status_count
    assert state.frames.get_frame(0).toImage().pixelColor(0, 0) == QColor("blue")
    assert state.settings.source_settings.source_paths[0]["path"] == str(state.new)
    assert not state.controller.is_media_update_pending
    assert state.signal_threads == [state.controller.thread()]


def test_new_async_import_owns_identity_and_late_old_job_cannot_replace_it(imports, qtbot, monkeypatch):
    state = imports
    _start_blocked_import(state, qtbot)
    monkeypatch.setattr(state.controller, "_requires_async_media_import", lambda specs: True)
    identity = "639c1d2a-bfb6-4962-8866-0c7f2bccfaca"
    assert state.controller.replace_media_sources([str(state.new)], timeline_id=identity, timeline_revision=8)
    qtbot.waitUntil(lambda: not state.controller.is_media_update_pending)
    assert state.frames.timeline_id == identity
    assert state.frames.timeline_revision == 8
    status_count = len(state.states)
    state.release.set()
    assert state.controller.wait_for_active_media_import(timeout_ms=2000)
    assert len(state.states) == status_count
    assert state.states[-1]["state"] == "ready"
    assert state.frames.get_frame(0).toImage().pixelColor(0, 0) == QColor("blue")
    assert state.frames.timeline_id == identity
    assert state.frames.timeline_revision == 8
    assert state.signal_threads == [state.controller.thread()]


def test_live_start_cancels_pending_import(imports, qtbot, monkeypatch):
    state = imports
    _start_blocked_import(state, qtbot)
    from test_capture_live_source_lifecycle import synthetic_command
    state.controller._live._command_factory = synthetic_command
    state.settings.update_source_settings(source_type="camera")
    assert state.controller.start_recording()
    state.release.set()
    assert state.controller.wait_for_active_media_import(timeout_ms=2000)
    qtbot.waitUntil(lambda: state.controller.is_recording, timeout=15000)
    assert state.controller.is_recording
    assert state.controller.is_stream_active
    assert state.settings.source_settings.source_type == "camera"
    assert not state.frames.has_external_source()
    assert not state.signal_threads


def test_cancel_timeout_keeps_native_job_owned_and_discards_its_output(imports, qtbot):
    state = imports
    _start_blocked_import(state, qtbot)
    assert not state.controller.cancel_active_media_import(timeout_ms=1)
    assert state.controller.has_active_media_import()
    assert not state.controller.is_media_update_pending
    assert not state.controller.wait_for_active_media_import(timeout_ms=1)
    status_count = len(state.states)
    state.release.set()
    assert state.controller.wait_for_active_media_import(timeout_ms=2000)
    assert len(state.states) == status_count
    assert state.states[-1]["state"] == "cancelled"
    assert not state.frames.has_external_source()
    assert not state.signal_threads


def test_destroyed_owner_leaves_blocked_decoder_owned_until_exit(imports, qtbot):
    state = imports
    _start_blocked_import(state, qtbot)
    state.controller.deleteLater()
    qtbot.waitUntil(lambda: not isValid(state.controller))
    assert media_import_jobs._RUNNING_IMPORTS
    state.release.set()
    qtbot.waitUntil(lambda: not media_import_jobs._RUNNING_IMPORTS)
    assert not state.frames.has_external_source()
    assert not state.signal_threads


def test_wait_unwinds_when_its_owner_is_destroyed(imports, qtbot):
    state = imports
    _start_blocked_import(state, qtbot)
    QTimer.singleShot(0, state.controller.deleteLater)
    assert not state.controller.wait_for_active_media_import(timeout_ms=2000)
    assert not isValid(state.controller)
    assert media_import_jobs._RUNNING_IMPORTS
    state.release.set()
    qtbot.waitUntil(lambda: not media_import_jobs._RUNNING_IMPORTS)
    assert not state.frames.has_external_source()


def test_cancellation_from_committing_signal_prevents_timeline_mutation(imports, qtbot):
    state = imports
    loading = []
    state.controller.preview_loading.connect(loading.append)

    def cancel(payload):
        if payload["state"] == "committing":
            loading.clear()
            state.controller.cancel_active_media_import(timeout_ms=0)

    state.controller.media_import_state_changed.connect(cancel)
    _start_blocked_import(state, qtbot)
    state.release.set()
    assert state.controller.wait_for_active_media_import(timeout_ms=2000)
    assert not state.frames.has_external_source()
    assert not state.signal_threads
    assert state.states[-1]["state"] == "cancelled"
    assert not loading


def test_closed_controller_cannot_start_an_import(imports):
    state = imports
    state.controller.cleanup()
    assert not state.controller.replace_media_sources([str(state.old)])
    assert not state.controller.has_active_media_import()


@pytest.mark.parametrize("notification", ["ready", "source_loaded", "preview_updated"])
@pytest.mark.parametrize("asynchronous", [True, False])
def test_completion_notification_can_replace_source_without_old_followup(
    imports, qtbot, monkeypatch, notification, asynchronous,
):
    state = imports
    _start_blocked_import(state, qtbot)
    old_job_id = state.states[-1]["job_id"]
    monkeypatch.setattr(
        state.controller, "_requires_async_media_import", lambda _specs: asynchronous,
    )
    replacements, status_messages, previews = [], [], []
    state.controller.source_status_changed.connect(status_messages.append)
    state.controller.preview_updated.connect(
        lambda pixmap: previews.append(pixmap.toImage().pixelColor(0, 0))
    )

    def replace_source(*_args):
        if replacements:
            return
        replacements.append((len(state.states), len(previews)))
        assert state.controller.replace_media_sources([str(state.new)])
        if not asynchronous:
            replacements.append(status_messages[-1])

    if notification == "ready":
        state.controller.media_import_state_changed.connect(
            lambda payload: replace_source() if payload["state"] == "ready" else None,
        )
    else:
        getattr(state.controller, notification).connect(replace_source)
    state.release.set()
    assert state.controller.wait_for_active_media_import(timeout_ms=2000)
    assert replacements
    state_start, preview_start = replacements[0]
    if asynchronous:
        assert all(payload["job_id"] != old_job_id for payload in state.states[state_start:])
    else:
        assert status_messages[-1] == replacements[1]
    assert state.controller.get_media_import_state()["state"] == "ready"
    assert all(color == QColor("blue") for color in previews[preview_start:])
    assert state.frames.get_frame(0).toImage().pixelColor(0, 0) == QColor("blue")
    assert not state.controller.is_media_update_pending


@pytest.mark.parametrize("notification", ["source_loaded", "preview_updated"])
@pytest.mark.parametrize("asynchronous", [True, False])
def test_sync_import_notification_cannot_commit_over_replacement(
    imports, qtbot, monkeypatch, notification, asynchronous,
):
    state = imports
    controller = state.controller
    monkeypatch.setattr(controller, "_requires_async_media_import", lambda _specs: False)
    replacements, loaded, previews, statuses = [], [], [], []
    controller.source_loaded.connect(lambda path, _count: loaded.append(path))
    controller.preview_updated.connect(
        lambda pixmap: previews.append(pixmap.toImage().pixelColor(0, 0)),
    )
    controller.source_status_changed.connect(statuses.append)

    def replace_source(*_args):
        if replacements:
            return
        replacements.append((len(loaded), len(previews), len(statuses)))
        monkeypatch.setattr(
            controller, "_requires_async_media_import", lambda _specs: asynchronous,
        )
        assert controller.replace_media_sources(
            [str(state.new)], timeline_id="replacement-timeline", timeline_revision=17,
        )

    getattr(controller, notification).connect(replace_source)
    assert controller.replace_media_sources(
        [str(state.old)], timeline_id="superseded-timeline", timeline_revision=11,
    )
    qtbot.waitUntil(lambda: not controller.is_media_update_pending, timeout=3000)
    assert replacements
    assert state.settings.source_settings.source_path == str(state.new)
    assert state.frames.get_timeline_media_source_specs()[0].path == str(state.new)
    assert (state.frames.timeline_id, state.frames.timeline_revision) == (
        "replacement-timeline", 17,
    )
    assert state.frames.get_frame(0).toImage().pixelColor(0, 0) == QColor("blue")
    loaded_start, preview_start, status_start = replacements[0]
    assert loaded[loaded_start:] == [str(state.new)]
    assert all(color == QColor("blue") for color in previews[preview_start:])
    assert all(str(state.old) not in message for message in statuses[status_start:])


def test_sync_timeline_edit_does_not_commit_bound_data_after_source_replacement(
    imports, monkeypatch,
):
    state = imports
    controller = state.controller
    monkeypatch.setattr(controller, "_requires_async_media_import", lambda _specs: False)
    replacements, commits = [], []

    def replace_source(*_args):
        if not replacements:
            replacements.append(True)
            assert controller.replace_media_sources([str(state.new)])

    controller.preview_updated.connect(replace_source)
    assert controller.replace_timeline_media_sources(
        [str(state.old)], success_message="edited",
        expected_timeline_id=state.frames.timeline_id,
        expected_timeline_revision=state.frames.timeline_revision,
        on_committed=lambda: commits.append("bound_data"),
    )
    assert replacements
    assert not commits
    assert state.settings.source_settings.source_path == str(state.new)


@pytest.mark.parametrize("delivery", ["cached", "decoded_state", "decoded_ready", "decode_error", "import_mark"])
def test_video_notification_cannot_deliver_old_pixels_after_source_replacement(
    imports, monkeypatch, delivery,
):
    state = imports
    controller = state.controller
    scheduler = controller.video_scheduler
    monkeypatch.setattr(controller, "_requires_async_media_import", lambda _specs: False)
    assert controller.replace_media_sources([str(state.old)])
    request = scheduler._prepare_video_request(
        {"source_path": str(state.old), "global_frame_index": 0, "local_frame_index": 0},
        update_preview=True, force_new_request_id=True,
    )
    previews, ready_frames, errors, replacements = [], [], [], []
    controller.preview_updated.connect(
        lambda pixmap: previews.append(pixmap.toImage().pixelColor(0, 0))
    )
    controller.external_frame_ready.connect(ready_frames.append)
    controller.error_occurred.connect(errors.append)

    def replace_source(*_args):
        if replacements:
            return
        replacements.append(True)
        assert controller.replace_media_sources([str(state.new)])

    signal = (
        controller.external_frame_ready if delivery == "decoded_ready"
        else controller.external_frame_state_changed
    )
    signal.connect(replace_source)
    if delivery == "cached":
        monkeypatch.setattr(state.frames, "video_frame_request_for_index", lambda _index: request)
        assert state.frames.cache_external_frame(0, QPixmap(str(state.old)))
        assert controller.request_external_frame(0)
    elif delivery == "import_mark":
        scheduler.mark_frame_ready(0)
    else:
        scheduler._video_decode_active_job_id = 7
        scheduler._video_decode_active_frame_index = 0
        scheduler._video_decode_active_request = request
        scheduler._video_decode_active_update_preview = True
        scheduler._latest_preview_request_id = request["request_id"]
        scheduler._on_video_frame_decode_finished(VideoFrameDecodeResult(
            job_id=7, success=delivery != "decode_error", source_path=str(state.old),
            global_frame_index=0, local_frame_index=0, image=QImage(str(state.old)),
            error_message="old decoder failure", request_id=request["request_id"],
            source_generation=request["source_generation"], purpose="preview",
        ))

    assert replacements
    assert previews and all(color == QColor("blue") for color in previews)
    assert ready_frames == ([0] if delivery == "decoded_ready" else [])
    assert not errors
