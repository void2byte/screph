"""An action recording as one clip of the timeline: order, description and removal of extra frames."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from screen_selector.capture.application.recording_clip import (
    RecordingClipError,
    read_recording,
    recorded_steps,
    recording_clip_spec,
    take_into_project,
)
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.capture.domain.external_sources import normalize_media_source_specs
from screph_action_recording.folder import RecordingFolder
from tests.test_agent_capture_timeline_commands import _source, timeline  # noqa: F401
from tests.test_capture_source_settings import isolated_capture_settings_runtime  # noqa: F401


def _picture(value):
    return SimpleNamespace(width=8, height=6, stride=24, pixel_format="bgr8", pixels=bytes([value * 20]) * 144)


@pytest.fixture
def recording(tmp_path):
    """A click between the start and the end, and a snapshot whose row was written late."""
    folder = RecordingFolder(tmp_path / "recorded" / "actions_1")
    rows = [(0, 100, "session_start", ""), (1, 900, "before", "evt_1"), (2, 1000, "action", "evt_1"),
            (4, 1200, "after", "evt_1"), (3, 600, "snapshot", "snp_1"), (4, 1300, "session_stop", "")]
    for index, elapsed, phase, event in rows:
        if index not in folder._saved:
            folder.add_frame(index, _picture(index))
        folder.add_record({"frame_index": index, "capture_elapsed_ms": elapsed, "phase": phase,
                           "event_id": event, "event_type": phase})
    folder.add_event({"event_id": "evt_1", "action_id": "act_1", "type": "mouse_click", "time_ms": 1000, "x": 1, "y": 2})
    folder.add_event({"event_id": "snp_1", "action_id": "snp_1", "type": "snapshot", "time_ms": 600})
    folder.close()
    folder.write_manifest({"state": "finished", "description": "Mark the button", "source": {"kind": "ssh", "name": "pc"},
                           "window": {"title": "Program"}})
    return folder.path


@pytest.fixture
def capture(timeline):  # noqa: F811
    """The real frame manager and commands; markup and records are answers of the test."""
    controller, paths = timeline
    manager = controller.model.frame_manager
    controller.marked = set()
    controller.model.insert_media_clip = manager.insert_media_clip
    controller.model.delete_frame_ranges = (
        lambda ranges, bound_data_policy, whole_clips=(): manager.delete_frame_ranges(ranges, whole_clips=whole_clips))
    controller.model.count_frame_bound_data_in_ranges = lambda ranges: {}
    controller.model.set_current_frame = manager.set_current_frame
    for name in ("apply_timeline_selection_snapshot", "update_info_message", "remap_timeline_reordered_frames",
                 "update_frame_count_display", "show_warning_message"):
        setattr(controller.view, name, lambda *_: None)
    controller._selected_timeline_track_item = {}
    for name in ("remove_frames", "describe_clip", "insert_folder_clip", "_frame_bound_delete_summary",
                 "set_timeline_markup_reference_reader", "_remap_timeline_view_frame_bound_data_after_delete",
                 "_bounded_current_frame"):
        setattr(controller, name, getattr(ScreenCaptureController, name).__get__(controller))
    controller.set_timeline_markup_reference_reader(lambda ranges: {
        "element_ids": [frame for frame in controller.marked for start, end in ranges if start <= frame <= end],
        "feature_ids": []})
    return controller, paths


def _names(manager):
    return [manager._frame_source.get_frame_path(index).name for index in range(manager.get_frame_count())]


def test_a_recording_is_read_in_the_order_of_time(recording):
    found = read_recording(recording)
    assert [path.name for path in found.frames] == [
        "frame_000000.png", "frame_000003.png", "frame_000001.png", "frame_000002.png", "frame_000004.png"]
    assert (found.window, found.machine, found.description, found.actions) == ("Program", "pc", "Mark the button", 1)
    steps = recorded_steps(recording, {path.name: index for index, path in enumerate(found.frames[:4])})
    assert [step["type"] for step in steps] == ["session_start", "snapshot", "mouse_click", "session_stop"]
    assert [(frame["phase"], frame["frame_index"]) for frame in steps[2]["frames"]] == [
        ("before", 2), ("action", 3), ("after", None)]


def test_a_recording_is_copied_into_the_project_once(recording, tmp_path):
    project = tmp_path / "project"
    taken = take_into_project(read_recording(recording), project)
    assert taken.folder == project / "timeline-sources" / "recordings" / "actions_1"
    assert [path.name for path in taken.frames] == [path.name for path in read_recording(recording).frames]
    assert recording.is_dir() and take_into_project(read_recording(recording), project) == taken
    assert take_into_project(taken, project) is taken
    with pytest.raises(RecordingClipError, match="отменено"):
        take_into_project(read_recording(recording), tmp_path / "other", cancelled=lambda: True)
    assert not list((tmp_path / "other").rglob("*.png"))
    with pytest.raises(RecordingClipError, match="нет записи"):
        read_recording(project)


def test_a_recording_becomes_one_described_clip_and_stays_one(capture, recording):
    controller, paths = capture
    manager = controller.model.frame_manager
    spec = recording_clip_spec(read_recording(recording), description="Leave the steps, drop the rest")
    receipts = []
    receipt = controller.insert_folder_clip(spec, frame_gap=1, expected_source=_source(controller),
                                            on_added=receipts.append)
    assert receipts == [receipt] and receipt["frame_index"] == 1 and manager.get_frame_count() == 7
    clip = manager.get_timeline_media_clips()[1]
    assert clip["label"] == "Запись действий: Program"
    assert clip["description"] == "Leave the steps, drop the rest"

    controller.describe_clip(spec.clip_id, label="Login", description="Only the button", expected_source=_source(controller))
    controller.remove_frames([1, 3], expected_source=_source(controller))
    clips = manager.get_timeline_media_clips()
    assert [(row["clip_id"], row["frame_count"]) for row in clips][1] == (spec.clip_id, 3) and len(clips) == 3
    assert (clips[1]["label"], clips[1]["description"]) == ("Login", "Only the button")
    assert _names(manager)[1:4] == ["frame_000003.png", "frame_000002.png", "frame_000004.png"]
    # Another content of the clip has another revision: an old frame reference never shows a wrong frame.
    assert clips[1]["asset_revision_id"] != clip["asset_revision_id"]
    stored = json.loads(json.dumps([row.to_dict() for row in manager.get_timeline_media_source_specs()]))
    assert tuple(normalize_media_source_specs(stored)) == tuple(manager.get_timeline_media_source_specs())

    assert controller.project_service.undo().ok and manager.get_frame_count() == 7
    assert manager.get_timeline_media_clips()[1]["asset_revision_id"] == clip["asset_revision_id"]
    assert controller.project_service.undo().ok
    assert manager.get_timeline_media_clips()[1]["label"] == "Запись действий: Program"
    assert all(Path(path).is_file() for path in (*paths[:2], *spec.resolved_frame_paths))


def test_frames_with_markup_stay_and_keep_their_references(capture, recording):
    controller, _ = capture
    manager = controller.model.frame_manager
    controller.insert_folder_clip(recording_clip_spec(read_recording(recording)), expected_source=_source(controller))
    before = manager.get_timeline_media_clips()[2]
    controller.marked = {5}
    with pytest.raises(ValueError, match="have_markup"):
        controller.remove_frames([4, 5], expected_source=_source(controller))
    for wrong, code in (([], "indices"), ([1, 1], "indices"), ([7], "indices"), (list(range(7)), "empty")):
        with pytest.raises(ValueError, match=code):
            controller.remove_frames(wrong, expected_source=_source(controller))
    controller.remove_frames([4], expected_source=_source(controller))
    pieces = manager.get_timeline_media_clips()[2:]
    assert [row["frame_count"] for row in pieces] == [2, 2]
    assert {row["asset_revision_id"] for row in pieces} == {before["asset_revision_id"]}
    controller.describe_clip(pieces[1]["clip_id"], description="For both pieces", expected_source=_source(controller))
    assert [row["description"] for row in manager.get_timeline_media_clips()[2:]] == ["For both pieces"] * 2


def test_an_empty_timeline_opens_the_recording_in_the_background(capture, recording, qtbot):
    controller, _ = capture
    manager = controller.model.frame_manager
    manager.clear_external_source()
    assert manager.get_frame_count() == 0
    receipts = []
    spec = recording_clip_spec(read_recording(recording))
    answer = controller.insert_folder_clip(spec, expected_source=_source(controller), on_added=receipts.append)
    assert answer["state"] == "opening"
    qtbot.waitUntil(lambda: bool(receipts), timeout=20_000)
    assert receipts[0]["clip_id"] == spec.clip_id and manager.get_frame_count() == 5
    clip, = manager.get_timeline_media_clips()
    assert clip["label"] == "Запись действий: Program" and clip["description"] == "Mark the button"
