"""An image becomes a frame at a boundary, or the new content of a frame."""

from unittest.mock import Mock

import pytest
from PySide6.QtGui import QImage

from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.controller import ScreenCaptureController
from tests.test_agent_capture_timeline_commands import timeline  # noqa: F401 - real owner fixture
from tests.test_capture_source_settings import isolated_capture_settings_runtime  # noqa: F401


def _source(controller):
    return CaptureTemporalSourceService(controller.model.frame_manager).revision_snapshot()


def _refs(manager):
    return [f"{clip['asset_id']}@{clip['asset_revision_id']}:{clip['source_start_frame']}"
            for clip in manager.get_timeline_media_clips()]


@pytest.fixture
def montage(timeline):  # noqa: F811
    controller, paths = timeline
    manager = controller.model.frame_manager
    # The fixture's model is a namespace over the real FrameManager.
    controller.model.insert_media_clip = manager.insert_media_clip
    controller.model.replace_media_clip_source = manager.replace_media_clip_source
    controller.view.remap_timeline_reordered_frames = Mock()
    controller.view.update_frame_count_display = Mock()
    controller.view.show_warning_message = Mock()
    controller._selected_timeline_track_item = {}
    for name in ("insert_image_file", "replace_frame_image"):
        setattr(controller, name, getattr(ScreenCaptureController, name).__get__(controller))
    return controller, paths, manager


def test_image_is_inserted_at_a_boundary_with_identities_kept_and_one_undo(montage):
    controller, paths, manager = montage
    before_refs, before_ids = _refs(manager), [clip["clip_id"] for clip in manager.get_timeline_media_clips()]
    manager.set_clip_groups([{"group_id": "g", "label": "G", "branch_element_id": "branch-sensors",
                              "member_clip_ids": before_ids, "entry_clip_id": before_ids[1],
                              "entry_frame_offset": 0}])
    history = controller.project_service.stack.count()

    preview = controller.insert_image_file(paths[2], frame_gap=1, expected_source=_source(controller), apply=False)
    assert preview == {"frame_index": 1, "clip_slot": 1, "frame_count_before": 2}
    assert manager.get_frame_count() == 2 and controller.project_service.stack.count() == history

    result = controller.insert_image_file(paths[2], frame_gap=1, expected_source=_source(controller))
    assert result["state"] == "completed" and result["frame_index"] == 1 and result["frame_count"] == 3
    clips = manager.get_timeline_media_clips()
    assert [clip["clip_id"] for clip in clips] == [before_ids[0], result["clip_id"], before_ids[1]]
    assert [(clip["start_frame"], clip["end_frame"], clip["source_index"]) for clip in clips] == [
        (0, 0, 0), (1, 1, 1), (2, 2, 2)]
    # The frames that were there keep their references; only positions shift.
    assert [_refs(manager)[0], _refs(manager)[2]] == before_refs
    assert result["frame_ref"] == _refs(manager)[1]
    assert manager.get_current_frame_number() == 1
    assert manager.get_clip_groups()[0]["member_clip_ids"] == before_ids
    controller.view.remap_timeline_reordered_frames.assert_called_once_with(((0, 0, 0), (1, 1, 2)))
    assert controller.project_service.stack.count() == history + 1

    assert controller.project_service.undo().ok
    assert [clip["clip_id"] for clip in manager.get_timeline_media_clips()] == before_ids
    assert _refs(manager) == before_refs
    assert controller.project_service.redo().ok
    assert manager.get_frame_count() == 3 and _refs(manager)[1] == result["frame_ref"]


def test_boundaries_before_the_first_and_after_the_last_frame(montage):
    controller, paths, manager = montage
    first = controller.insert_image_file(paths[2], frame_gap=0, expected_source=_source(controller))
    assert first["frame_index"] == 0 and manager.get_timeline_media_clips()[0]["clip_id"] == first["clip_id"]
    last = controller.insert_image_file(paths[3], frame_gap=3, expected_source=_source(controller))
    assert last["frame_index"] == 3 and manager.get_timeline_media_clips()[-1]["clip_id"] == last["clip_id"]
    assert manager.get_frame_count() == 4 and manager.get_current_frame_number() == 3


def test_frame_image_is_replaced_under_the_same_clip_with_a_new_revision(montage, tmp_path):
    controller, paths, manager = montage
    wide = tmp_path / "wide.png"
    image = QImage(20, 6, QImage.Format.Format_RGB32)
    image.fill(0xff336699)
    assert image.save(str(wide))
    clips = manager.get_timeline_media_clips()
    manager.set_clip_groups([{"group_id": "g", "label": "G", "branch_element_id": "branch-sensors",
                              "member_clip_ids": [clips[1]["clip_id"]], "entry_clip_id": clips[1]["clip_id"],
                              "entry_frame_offset": 0}])
    before = _refs(manager)
    history = controller.project_service.stack.count()

    result = controller.replace_frame_image(1, str(wide), expected_source=_source(controller))
    assert result["state"] == "completed" and result["previous_frame_ref"] == before[1]
    after = manager.get_timeline_media_clips()
    assert [clip["clip_id"] for clip in after] == [clip["clip_id"] for clip in clips]
    assert after[1]["asset_id"] == clips[1]["asset_id"]
    assert after[1]["asset_revision_id"] != clips[1]["asset_revision_id"]
    assert after[1]["source_path"] == str(wide)
    assert _refs(manager)[0] == before[0] and result["frame_ref"] == _refs(manager)[1] != before[1]
    assert manager.get_clip_groups()[0]["member_clip_ids"] == [clips[1]["clip_id"]]
    assert manager.get_frame_count() == 2
    assert controller.project_service.stack.count() == history + 1

    assert controller.project_service.undo().ok
    assert _refs(manager) == before
    assert manager.get_timeline_media_clips()[1]["source_path"] == paths[1]


def test_unsafe_requests_are_refused_without_a_change(montage, tmp_path):
    controller, paths, manager = montage
    revision = manager.timeline_revision
    stale = dict(_source(controller), timeline_revision=_source(controller)["timeline_revision"] + 1)
    with pytest.raises(ValueError, match="stale_capture_source"):
        controller.insert_image_file(paths[2], frame_gap=1, expected_source=stale)
    with pytest.raises(ValueError, match="capture_frame_gap_out_of_range"):
        controller.insert_image_file(paths[2], frame_gap=5, expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_image_file_missing"):
        controller.insert_image_file(str(tmp_path / "absent.png"), frame_gap=1, expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_image_file_required"):
        controller.insert_image_file(str(tmp_path), frame_gap=1, expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_frame_out_of_range"):
        controller.replace_frame_image(9, paths[2], expected_source=_source(controller))
    controller.recording_state = lambda: "recording"
    with pytest.raises(ValueError, match="capture_timeline_busy"):
        controller.insert_image_file(paths[2], frame_gap=1, expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_timeline_busy"):
        controller.replace_frame_image(1, paths[2], expected_source=_source(controller))
    controller.recording_state = lambda: "unavailable"
    assert manager.timeline_revision == revision and manager.get_frame_count() == 2


def test_empty_timeline_starts_an_image_timeline_and_a_recorded_one_is_refused(montage):
    controller, paths, manager = montage
    manager.clear_external_source()
    assert manager.get_frame_count() == 0
    result = controller.insert_image_file(paths[0], frame_gap=0, expected_source=_source(controller))
    assert result["state"] == "completed" and manager.get_frame_count() == 1
    assert manager.get_timeline_media_clips()[0]["clip_id"] == result["clip_id"]

    manager.clear_external_source()
    image = QImage(8, 6, QImage.Format.Format_RGB32)
    image.fill(0xff101010)
    from PySide6.QtGui import QPixmap
    manager.add_frame(QPixmap.fromImage(image))
    assert manager.get_frame_count() == 1 and not manager.has_external_source()
    with pytest.raises(ValueError, match="capture_insert_requires_media_timeline"):
        controller.insert_image_file(paths[0], frame_gap=0, expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_replace_requires_image_file_frame"):
        controller.replace_frame_image(0, paths[0], expected_source=_source(controller))


def test_place_can_be_asked_before_the_image_exists(montage):
    controller, paths, manager = montage
    refs, revision = _refs(manager), manager.timeline_revision
    # A screen snip asks first and writes its file only for an accepted place.
    assert controller.insert_image_file(None, frame_gap=1, expected_source=_source(controller), apply=False) == {
        "frame_index": 1, "clip_slot": 1, "frame_count_before": 2}
    frame = controller.replace_frame_image(1, None, expected_source=_source(controller), apply=False)
    clip = manager.get_timeline_media_clips()[1]
    assert frame == {"frame_index": 1, "clip_id": clip["clip_id"], "previous_frame_ref": refs[1],
                     "source_path": str(clip["source_path"])}
    with pytest.raises(ValueError, match="capture_frame_gap_out_of_range"):
        controller.insert_image_file(None, frame_gap=3, expected_source=_source(controller), apply=False)
    with pytest.raises(ValueError, match="capture_frame_out_of_range"):
        controller.replace_frame_image(2, None, expected_source=_source(controller), apply=False)
    # Applying still needs the file.
    with pytest.raises(ValueError, match="capture_image_paths_invalid"):
        controller.insert_image_file(None, frame_gap=1, expected_source=_source(controller))
    with pytest.raises(ValueError, match="capture_image_paths_invalid"):
        controller.replace_frame_image(1, None, expected_source=_source(controller))
    assert _refs(manager) == refs and manager.timeline_revision == revision
