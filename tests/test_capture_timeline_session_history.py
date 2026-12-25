"""Real frame ownership and project-stack regressions for session montage."""
from copy import deepcopy
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.capture.application.timeline_edit_history import CaptureTimelineEditHistory
from screen_selector.capture.domain.action_frame_index import ActionFrameIndex
from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.media_timing import MediaTimeMap
from screen_selector.capture.domain.timeline_session_state import remap_reordered_frame
from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectOperationResult, ProjectOperationStatus, ProjectUndoService,
)


def _image(red):
    image = QImage(8, 6, QImage.Format.Format_RGB32)
    image.fill(QColor(red, 10, 20))
    return image


def _external_sources(model, tmp_path):
    specs = []
    for group in range(2):
        directory = tmp_path / f"clip-{group}"
        directory.mkdir(exist_ok=True)
        paths = []
        for index in range(3):
            path = directory / f"{index}.png"
            assert _image((group * 3 + index) * 30).save(str(path))
            paths.append(str(path))
        specs.append(MediaSourceSpec(kind="image_folder", path=str(directory),
                                    frame_count=3, resolved_frame_paths=tuple(paths)))
    assert model.frame_manager.set_external_media_sources(specs, 32, True, .8)
    return specs


def _pixels(manager):
    return [manager.get_frame(index).toImage().pixelColor(0, 0).red()
            for index in range(manager.get_frame_count())]


class _View:
    def __init__(self):
        self.state = {"ranges": [(1, 2)], "annotations": {4: {"text": "original"}}}
        self.replaying = False
        self.fail_restore_once = False

    def capture_timeline_edit_state(self):
        return deepcopy(self.state)

    def restore_timeline_edit_state(self, state):
        if self.fail_restore_once:
            self.fail_restore_once = False
            raise RuntimeError("injected view restore failure")
        self.state = deepcopy(state)

    def set_timeline_edit_replaying(self, value):
        self.replaying = value

    def update_timeline(self, *_):
        pass

    def clear_preview(self):
        pass


class _Owner(QObject):
    def __init__(self):
        super().__init__()
        self.model = ScreenCaptureModel(self)
        self.view = _View()
        self.project_service = ProjectUndoService(undo_limit=2, parent=self)
        self.parent_widget = SimpleNamespace(window=lambda: SimpleNamespace(
            project_undo_service=self.project_service))
        self.playback_controller = SimpleNamespace(stop_playback=Mock())
        self.source_controller = SimpleNamespace(is_stream_active=False,
                                                commit_virtual_timeline_edit=Mock(return_value=True))
        self._cleanup_started = False
        self.recording = self.paused = self.pending_import = self.cut_active = False
        self._selected_timeline_track_item = {"stale": True}
        self._sync_preview_to_current_frame = Mock()
        self._update_action_cv_input_availability = Mock()
        self.timeline_edit_history = CaptureTimelineEditHistory(self)

    def is_recording(self):
        return self.recording

    def is_paused(self):
        return self.paused

    def has_pending_media_import(self):
        return self.pending_import

    def _has_active_video_cut_worker(self):
        return self.cut_active


@pytest.fixture
def owner(qapp):
    instance = _Owner()
    yield instance
    instance.project_service.stack.clear()
    instance.model.cleanup()


def test_project_history_undo_two_redo_two_restores_pixels_bindings_and_view(owner, tmp_path):
    specs = _external_sources(owner.model, tmp_path)
    frames = owner.model.frame_manager
    frames.set_current_frame(4)
    owner.model.action_frame_index.append({"frame_index": 4, "frame_id": "action-frame",
                                          "uia": {"name": "original"}})
    owner.model._external_frame_states = {4: {"frame_index": 4, "status": "ready"}}
    original = owner.timeline_edit_history.capture()
    revisions = [frames.timeline_revision]
    generations = [frames.external_source_generation]
    with owner.timeline_edit_history.edit("Move clip"):
        segments = owner.model.reorder_media_clip(specs[1].clip_id, 0)
        assert remap_reordered_frame(4, segments) == 1
        owner.view.state = {"ranges": [(0, 1)], "annotations": {1: {"text": "moved"}}}
    moved = owner.timeline_edit_history.capture()
    assert _pixels(frames) == [90, 120, 150, 0, 30, 60]
    with owner.timeline_edit_history.edit("Delete frame"):
        assert owner.model.delete_frame_ranges([(1, 1)], bound_data_policy="keep_invalid") == 1
        owner.view.state = {"ranges": [], "annotations": {}}
    final = owner.timeline_edit_history.capture()
    assert _pixels(frames) == [90, 150, 0, 30, 60]
    assert owner.model.action_frame_index.records()[0].frame_binding_status == "invalid"
    revisions.append(frames.timeline_revision)
    generations.append(frames.external_source_generation)
    for operation, expected, expected_pixels in (
        (owner.project_service.undo, moved, [90, 120, 150, 0, 30, 60]),
        (owner.project_service.undo, original, [0, 30, 60, 90, 120, 150]),
        (owner.project_service.redo, moved, [90, 120, 150, 0, 30, 60]),
        (owner.project_service.redo, final, [90, 150, 0, 30, 60]),
    ):
        result = operation()
        assert result.ok, result.message
        assert _pixels(frames) == expected_pixels
        assert frames.current_frame == expected["model"]["frames"].current_frame
        assert owner.view.state == expected["view"]
        assert owner.model.action_frame_index.records() == expected["model"]["actions"]
        assert owner.model._external_frame_states == expected["model"]["external_states"]
        assert not owner.view.replaying
        revisions.append(frames.timeline_revision)
        generations.append(frames.external_source_generation)
    assert all(right > left for left, right in zip(revisions, revisions[1:]))
    assert all(right > left for left, right in zip(generations, generations[1:]))
    assert owner._selected_timeline_track_item == {}
    assert owner.project_service.stack.count() == 2


@pytest.mark.parametrize("change", ["clear_external", "clear_frames", "replace", "identity"])
def test_source_session_change_rejects_retained_checkpoint(owner, tmp_path, change):
    specs = _external_sources(owner.model, tmp_path)
    frames = owner.model.frame_manager
    checkpoint = frames.capture_session_state()
    if change == "clear_external":
        frames.clear_external_source()
    elif change == "clear_frames":
        frames.clear_frames()
    elif change == "replace":
        assert frames.set_external_media_sources(specs[::-1], 32, True, .8)
    else:
        frames.restore_timeline_identity(frames.timeline_id, frames.timeline_revision)
    count = frames.get_frame_count()
    with pytest.raises(RuntimeError, match="replaced source session"):
        frames.restore_session_state(checkpoint)
    assert frames.get_frame_count() == count


def test_pending_captured_entries_survive_delete_restore_and_writer_completion(owner, tmp_path, monkeypatch):
    frames = owner.model.frame_manager
    frames.configure_storage(output_dir=tmp_path / "captured")
    store = frames._frame_store
    store._budget = SimpleNamespace(bytes=lambda *_args, **_kw: 8 * 1024 * 1024)
    started, release = threading.Event(), threading.Event()
    original_write = store._write

    def delayed_write(entry):
        started.set()
        if not release.wait(5):
            raise RuntimeError("test did not release writer")
        return original_write(entry)

    monkeypatch.setattr(store, "_write", delayed_write)
    try:
        for index in range(3):
            frames.add_frame(QPixmap.fromImage(_image(index * 30)), {"nested": {"id": index}})
        assert started.wait(2)
        before = frames.capture_session_state()
        timestamps = tuple(frames.frame_timestamps)
        identity = frames.timeline_mapping_service().resolve_placement(1).source_frame_ref
        assert frames.delete_frame_ranges([(1, 1)]) == 1
        after = frames.capture_session_state()
        frames.restore_session_state(before)
        assert _pixels(frames) == [0, 30, 60]
        assert tuple(frames.frame_timestamps) == timestamps
        assert frames.timeline_mapping_service().resolve_placement(1).source_frame_ref == identity
        frames.restore_session_state(after)
        assert _pixels(frames) == [0, 60]
        release.set()
        frames.flush_storage(timeout=5)
        frames.restore_session_state(before)
        assert _pixels(frames) == [0, 30, 60]
        assert all(Path(frames.get_frame_path(index)).is_file() for index in range(3))
        assert frames.storage_diagnostics()["pending_bytes"] == 0
        frames.restore_session_state(after)
        frames.restore_session_state(before)
        assert _pixels(frames) == [0, 30, 60]
    finally:
        release.set()
        frames.flush_storage(timeout=5)


def test_reorder_remaps_derived_bound_reference_and_keeps_historical_reference():
    index = ActionFrameIndex()
    index.append({"frame_index": 4, "frame_id": "derived", "derived_from_frame_index": 0})
    index.append({"frame_index": -1, "frame_binding_status": "detached", "former_frame_index": 4,
                  "derived_from_frame_index": None, "derived_from_binding_status": "invalid",
                  "derived_from_former_frame_index": 0})
    index.remap_reordered_frames(((3, 5, 0), (0, 2, 3)))
    bound, detached = index.records()
    assert bound.frame_index == 1
    assert bound.derived_from_frame_index == 3
    assert index.records_for_frame(1) == (bound,)
    assert detached.former_frame_index == 4
    assert detached.derived_from_former_frame_index == 0
    assert detached.frame_index == -1


@pytest.mark.parametrize("failure", ["body", "history_rejected"])
def test_failed_montage_rolls_back_all_owners_without_history_entry(owner, tmp_path, monkeypatch, failure):
    _external_sources(owner.model, tmp_path)
    frames = owner.model.frame_manager
    owner.model.action_frame_index.append({"frame_index": 1, "uia": {"name": "original"}})
    before = owner.timeline_edit_history.capture()
    if failure == "history_rejected":
        monkeypatch.setattr(owner.project_service, "execute", lambda _command:
                            ProjectOperationResult(ProjectOperationStatus.REJECTED, "injected reject"))
    with pytest.raises(RuntimeError, match="injected"):
        with owner.timeline_edit_history.edit("Failed delete"):
            owner.model.delete_frame_ranges([(1, 1)], bound_data_policy="delete")
            owner.view.state["annotations"].clear()
            if failure == "body":
                raise RuntimeError("injected body failure")
    assert _pixels(frames) == [0, 30, 60, 90, 120, 150]
    assert owner.model.action_frame_index.records() == before["model"]["actions"]
    assert owner.view.state == before["view"]
    assert owner.project_service.stack.count() == 0
    assert not owner.view.replaying
    assert not owner.timeline_edit_history._editing


def test_busy_undo_preflight_preserves_stack_and_can_retry(owner, tmp_path):
    _external_sources(owner.model, tmp_path)
    with owner.timeline_edit_history.edit("Delete"):
        owner.model.delete_frame_ranges([(0, 0)])
    owner.source_controller.is_stream_active = True
    result = owner.project_service.undo()
    assert not result.ok
    assert owner.project_service.stack.index() == 1
    assert owner.model.get_frame_count() == 5
    owner.source_controller.is_stream_active = False
    assert owner.project_service.undo().ok
    assert owner.model.get_frame_count() == 6


def test_undo_limit_retains_two_edits_and_discards_older_steps(owner, tmp_path):
    _external_sources(owner.model, tmp_path)
    for _ in range(3):
        with owner.timeline_edit_history.edit("Delete first frame"):
            owner.model.delete_frame_ranges([(0, 0)])
    assert owner.project_service.stack.count() == 2
    assert owner.project_service.undo().ok
    assert owner.project_service.undo().ok
    assert _pixels(owner.model.frame_manager) == [30, 60, 90, 120, 150]
    assert not owner.project_service.can_undo


def test_restore_failure_rolls_back_data_and_quarantines_project_history(owner, tmp_path):
    _external_sources(owner.model, tmp_path)
    with owner.timeline_edit_history.edit("Delete first frame"):
        owner.model.delete_frame_ranges([(0, 0)])
        owner.view.state = {"ranges": [], "annotations": {}}
    owner.view.fail_restore_once = True
    result = owner.project_service.undo()
    assert not result.ok
    assert owner.project_service.is_quarantined
    assert _pixels(owner.model.frame_manager) == [30, 60, 90, 120, 150]
    assert owner.view.state == {"ranges": [], "annotations": {}}
    assert not owner.project_service.can_undo
    assert not owner.project_service.can_redo


def test_stale_history_rejects_undo_without_replacing_new_source(owner, tmp_path):
    specs = _external_sources(owner.model, tmp_path)
    with owner.timeline_edit_history.edit("Delete first frame"):
        owner.model.delete_frame_ranges([(0, 0)])
    assert owner.model.frame_manager.set_external_media_sources(specs[::-1], 32, True, .8)
    result = owner.project_service.undo()
    assert result.status is ProjectOperationStatus.REJECTED
    assert owner.project_service.stack.index() == 1
    assert _pixels(owner.model.frame_manager) == [90, 120, 150, 0, 30, 60]
    assert not owner.project_service.is_quarantined


def test_original_pts_duration_and_ordinals_survive_trim_reorder_and_undo(owner, tmp_path):
    image_path = tmp_path / "image.png"
    assert _image(20).save(str(image_path))
    video_path = tmp_path / "admitted-video.mkv"
    video_path.write_bytes(b"already validated worker-owned source metadata")
    timing = MediaTimeMap((5_000_000, 15_000_000, 45_000_000, 65_000_000),
                          (10_000_000, 10_000_000, 20_000_000, 25_000_000))
    image = MediaSourceSpec(kind="image_file", path=str(image_path), frame_count=1)
    video = MediaSourceSpec(kind="video_file", path=str(video_path), frame_count=4,
                           fps=25, frame_timing=timing)
    frames = owner.model.frame_manager
    assert frames.set_external_media_sources([image, video], 32, True, .8)
    source_ref = frames.timeline_mapping_service().resolve_placement(2).source_frame_ref
    assert source_ref.pts_ns == 15_000_000
    assert source_ref.duration_ns == 10_000_000
    assert frames.get_timeline_time_map().frame_timing(2).timeline_timestamp_ns is None
    with owner.timeline_edit_history.edit("Trim VFR"):
        owner.model.delete_frame_ranges([(2, 2)])
    later_clip = frames.get_timeline_media_clips()[2]
    with owner.timeline_edit_history.edit("Reorder trimmed VFR"):
        owner.model.reorder_media_clip(later_clip["clip_id"], 0)
    mapping = frames.timeline_mapping_service()
    refs = [mapping.resolve_placement(index).source_frame_ref for index in (0, 1, 3)]
    assert [ref.source_frame_ordinal for ref in refs] == [2, 3, 0]
    assert [ref.pts_ns for ref in refs] == [45_000_000, 65_000_000, 5_000_000]
    assert [ref.duration_ns for ref in refs] == [20_000_000, 25_000_000, 10_000_000]
    assert frames.get_timeline_time_map().frame_timing(0).timeline_timestamp_ns == 0
    assert owner.project_service.undo().ok
    assert owner.project_service.undo().ok
    assert frames.timeline_mapping_service().resolve_placement(2).source_frame_ref == source_ref


def test_failed_deleted_pending_frame_is_rejected_in_preflight_without_quarantine(owner, tmp_path, monkeypatch):
    frames = owner.model.frame_manager
    frames.configure_storage(output_dir=tmp_path / "captured")
    store = frames._frame_store
    store._budget = SimpleNamespace(bytes=lambda *_args, **_kw: 8 * 1024 * 1024)
    release = threading.Event()
    original_write = store._write

    def controlled_write(entry):
        if not release.wait(5):
            raise RuntimeError("test did not release writer")
        if entry.image.pixelColor(0, 0).red() == 30:
            raise OSError("injected disk failure for deleted frame")
        return original_write(entry)

    monkeypatch.setattr(store, "_write", controlled_write)
    try:
        for index in range(3):
            frames.add_frame(QPixmap.fromImage(_image(index * 30)))
        with owner.timeline_edit_history.edit("Delete pending frame"):
            owner.model.delete_frame_ranges([(1, 1)])
        release.set()
        with pytest.raises(OSError, match="injected disk failure"):
            frames.flush_storage(timeout=5)
        result = owner.project_service.undo()
        assert result.status is ProjectOperationStatus.REJECTED
        assert not owner.project_service.is_quarantined
        assert owner.project_service.stack.index() == 1
        assert _pixels(frames) == [0, 60]
    finally:
        release.set()
        try:
            frames.flush_storage(timeout=5)
        except OSError:
            pass  # The deliberately failed entry remains an explicit store error.


@pytest.mark.parametrize("session_kind", ["external", "captured"])
def test_delete_all_undo_redo_preserves_source_session_kind(owner, tmp_path, session_kind):
    frames = owner.model.frame_manager
    if session_kind == "external":
        _external_sources(owner.model, tmp_path)
    else:
        frames.configure_storage(output_dir=tmp_path / "captured")
        for index in range(3):
            frames.add_frame(QPixmap.fromImage(_image(index * 30)))
        frames.flush_storage(timeout=5)
    original_count = frames.get_frame_count()
    commit = owner.source_controller.commit_virtual_timeline_edit
    with owner.timeline_edit_history.edit("Delete all frames"):
        assert owner.model.delete_frame_ranges([(0, original_count - 1)]) == original_count
        if session_kind == "external":
            assert commit()  # Capture's delete workflow persists an explicit empty montage.
    assert frames.get_frame_count() == 0
    assert owner.project_service.undo().ok
    assert frames.get_frame_count() == original_count
    assert owner.project_service.redo().ok
    assert frames.get_frame_count() == 0
    assert commit.call_count == (3 if session_kind == "external" else 0)


@pytest.mark.parametrize("operation", ["replace_same_count", "reorder", "delete", "restore"])
def test_source_callbacks_see_fresh_projection_after_prewarmed_cache(owner, tmp_path, monkeypatch, operation):
    specs = []
    for name, origin, interval in (("first", 1_000_000_000, 100_000_000),
                                   ("second", 4_000_000_000, 40_000_000)):
        path = tmp_path / f"{name}.mkv"
        path.write_bytes(b"already validated worker metadata")
        specs.append(MediaSourceSpec(kind="video_file", path=str(path), frame_count=3,
            frame_timing=MediaTimeMap(tuple(origin + index * interval for index in range(3)),
                                     (interval,) * 3)))
    frames = owner.model.frame_manager
    assert frames.set_external_media_sources(specs, 32, True, .8)
    original = frames.capture_session_state()
    first_pts, second_pts = specs[0].frame_timing.pts_ns, specs[1].frame_timing.pts_ns
    if operation == "restore":
        frames.reorder_media_clip(specs[1].clip_id, 0)
    prewarmed = frames.get_timeline_time_map()
    observed = []

    def observe(kind):
        mapping = frames.get_timeline_time_map()
        observed.append((kind, mapping, tuple(mapping.frame_timing(index).source_pts_ns
                                             for index in range(mapping.frame_count))))

    original_bump = frames._bump_external_source_generation

    def generation_bump(reason):
        original_bump(reason)
        # The earliest owner-generation observation, before revision publication.
        observe("generation")

    monkeypatch.setattr(frames, "_bump_external_source_generation", generation_bump)
    clear_observer = lambda: observe("cleared")
    count_observer = lambda _count: observe("count")
    frames.frames_cleared.connect(clear_observer)
    frames.frame_count_changed.connect(count_observer)
    try:
        if operation == "replace_same_count":
            assert frames.set_external_media_sources(specs[::-1], 32, True, .8)
            expected = second_pts + first_pts
        elif operation == "reorder":
            frames.reorder_media_clip(specs[1].clip_id, 0)
            expected = second_pts + first_pts
        elif operation == "delete":
            assert frames.delete_frame_ranges([(1, 1)]) == 1
            expected = (first_pts[0], first_pts[2]) + second_pts
        else:
            frames.restore_session_state(original)
            expected = first_pts + second_pts
        assert {kind for kind, _, _ in observed} >= {"generation", "count"}
        assert all(mapping is not prewarmed and values == expected for _, mapping, values in observed)
    finally:
        frames.frames_cleared.disconnect(clear_observer)
        frames.frame_count_changed.disconnect(count_observer)
