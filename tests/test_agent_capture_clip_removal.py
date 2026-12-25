"""Removing whole timeline clips through the Capture owner, for agents and MCP."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.selector.application.authoring.frame_scope import markup_subjects_in_frame_ranges
from tests.test_agent_capture_timeline_commands import _agent, _source, timeline  # noqa: F401
from tests.test_capture_source_settings import isolated_capture_settings_runtime  # noqa: F401


@pytest.fixture
def removal(timeline):  # noqa: F811
    controller, paths = timeline
    manager = controller.model.frame_manager
    controller.model.delete_frame_ranges = lambda ranges, bound_data_policy: manager.delete_frame_ranges(ranges)
    controller.model.count_frame_bound_data_in_ranges = lambda ranges: {}
    controller.model.set_current_frame = manager.set_current_frame
    controller.view.apply_timeline_selection_snapshot = lambda *_: None
    controller.view.update_info_message = lambda *_: None
    controller.view.show_warning_message = Mock()
    controller._selected_timeline_track_item = {}
    controller._timeline_markup_references = None
    for name in ("remove_clips", "set_timeline_markup_reference_reader", "_frame_bound_delete_summary",
                 "_remap_timeline_view_frame_bound_data_after_delete", "_bounded_current_frame"):
        setattr(controller, name, getattr(ScreenCaptureController, name).__get__(controller))
    controller.set_timeline_markup_reference_reader(lambda ranges: {"element_ids": [], "feature_ids": []})
    # Grouping here must not move clips: removal checks ranges by clip position.
    controller.model.capture_settings.update_action_timeline_settings(reorder_on_grouping=False)
    controller.append_image_files(paths[2:], expected_source=_source(controller))
    return controller, paths


def _clip_ids(manager):
    return [row["clip_id"] for row in manager.get_timeline_media_clips()]


def _group(clips, members, entry):
    return {"group_id": "sensors", "label": "Датчики", "branch_element_id": "branch-sensors",
            "member_clip_ids": [clips[i] for i in members], "entry_clip_id": clips[entry],
            "entry_frame_offset": 0}


def test_remove_clips_keeps_files_updates_groups_and_undoes(removal):
    controller, paths = removal
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    controller.set_clip_groups([_group(clips, (1, 2), entry=2)], expected_source=_source(controller))

    preview = controller.remove_clips([clips[2]], expected_source=_source(controller), apply=False)
    assert preview["frames_to_remove"] == 1 and preview["clip_groups_affected"] == ["sensors"]
    assert _clip_ids(manager) == clips

    result = controller.remove_clips([clips[2]], expected_source=_source(controller))
    assert result["state"] == "completed" and result["frame_count"] == 3
    assert _clip_ids(manager) == [clips[0], clips[1], clips[3]]
    group, = manager.get_clip_groups()
    assert group["member_clip_ids"] == [clips[1]] and group["entry_clip_id"] == clips[1]
    assert all(Path(path).is_file() for path in paths)  # only the timeline changes

    assert controller.project_service.undo().ok
    assert _clip_ids(manager) == clips
    assert manager.get_clip_groups()[0]["member_clip_ids"] == [clips[1], clips[2]]
    assert controller.project_service.redo().ok
    assert _clip_ids(manager) == [clips[0], clips[1], clips[3]]


def test_remove_clips_drops_a_group_left_without_members(removal):
    controller, _ = removal
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    controller.set_clip_groups([_group(clips, (3,), entry=3)], expected_source=_source(controller))
    controller.remove_clips([clips[3]], expected_source=_source(controller))
    assert manager.get_clip_groups() == []


@pytest.mark.parametrize("case", ["markup", "records", "stale", "missing", "all", "duplicate", "no_reader"])
def test_remove_clips_refuses_without_mutation(removal, case):
    controller, _ = removal
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    expected, ids, message = _source(controller), [clips[1]], ""
    history = controller.project_service.stack.count()
    if case == "markup":
        controller.set_timeline_markup_reference_reader(
            lambda ranges: {"element_ids": ["17"] if ranges == [(1, 1)] else [], "feature_ids": []})
        message = "capture_clip_frames_have_markup"
    elif case == "records":
        controller.model.count_frame_bound_data_in_ranges = lambda ranges: {"action_records": 2}
        message = "capture_clip_frames_have_bound_data"
    elif case == "stale":
        expected["timeline_revision"] += 1
        message = "stale_capture_source"
    elif case == "missing":
        ids, message = ["not-a-clip"], "capture_clip_missing"
    elif case == "all":
        ids, message = clips, "capture_remove_would_empty_timeline"
    elif case == "duplicate":
        ids, message = [clips[1], clips[1]], "capture_clip_ids_invalid"
    else:
        controller.set_timeline_markup_reference_reader(None)
        message = "capture_markup_reference_reader_unavailable"
    with pytest.raises(ValueError, match=message):
        controller.remove_clips(ids, expected_source=expected)
    assert _clip_ids(manager) == clips and manager.get_frame_count() == 4
    assert controller.project_service.stack.count() == history


def test_agent_remove_clips_needs_review_and_applies_through_owner(removal, tmp_path):
    controller, _ = removal
    manager = controller.model.frame_manager
    runtime = _agent(controller, tmp_path)
    clips = _clip_ids(manager)
    revision = runtime.preview_action(ActionRequest(kind="capture.inspect_timeline")).output_payload["revision"]
    request = ActionRequest(kind="capture.remove_clips",
                            input_payload={"clip_ids": [clips[0]], "expected_revision": revision})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert preview.preview_payload["frames_to_remove"] == 1 and _clip_ids(manager) == clips
    assert runtime.apply_action(replace(request, confirmed=True)).status is ActionStatus.BLOCKED
    applied = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.APPLIED, applied
    assert applied.output_payload["state"] == "completed"
    assert _clip_ids(manager) == clips[1:]
    controller.set_timeline_markup_reference_reader(lambda ranges: {"element_ids": ["5"], "feature_ids": []})
    revision = runtime.preview_action(ActionRequest(kind="capture.inspect_timeline")).output_payload["revision"]
    refused = runtime.preview_action(ActionRequest(kind="capture.remove_clips",
                                                   input_payload={"clip_ids": [clips[1]], "expected_revision": revision}))
    assert refused.status is ActionStatus.BLOCKED
    assert refused.error_code == "agent.capture.timeline_command_rejected"
    assert "capture_clip_frames_have_markup" in refused.output_payload["reason"]


def test_markup_subjects_in_frame_ranges_uses_authored_source_frames():
    placements = {("asset_a", "rev_a", 0): [3], ("asset_b", "rev_b", 0): [7]}
    mapping = SimpleNamespace(project_source_ref=lambda ref: [
        SimpleNamespace(timeline_frame_index=index)
        for index in placements.get((ref.asset_id, ref.asset_revision_id, ref.source_frame_ordinal), [])])

    def subject(ref):
        return SimpleNamespace(properties={"geometry_source_frame_ref": ref})
    elements = {"1": subject("asset_a@rev_a:0"), "2": subject("asset_b@rev_b:0"), "3": subject("3")}
    features = {"f": subject("asset_a@rev_a:0")}
    assert markup_subjects_in_frame_ranges(elements, features, [(2, 4)], mapping) == {
        "element_ids": ["1"], "feature_ids": ["f"]}
    assert markup_subjects_in_frame_ranges(elements, features, [(8, 9)], mapping) == {
        "element_ids": [], "feature_ids": []}
