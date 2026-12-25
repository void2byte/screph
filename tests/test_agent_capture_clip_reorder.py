"""Reordering whole timeline clips and arranging them by clip groups, for agents and MCP."""

from dataclasses import replace
from unittest.mock import Mock

import pytest

from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.controller import ScreenCaptureController
from tests.test_agent_capture_timeline_commands import _agent, _source, timeline  # noqa: F401
from tests.test_capture_source_settings import isolated_capture_settings_runtime  # noqa: F401


@pytest.fixture
def reorder(timeline):  # noqa: F811
    controller, paths = timeline
    manager = controller.model.frame_manager
    controller.model.reorder_media_clip = manager.reorder_media_clip
    controller.view.remapped = []
    controller.view.remap_timeline_reordered_frames = controller.view.remapped.append
    controller.view.show_warning_message = Mock()
    controller.append_image_files(paths[2:], expected_source=_source(controller))
    controller.reorder_clips = ScreenCaptureController.reorder_clips.__get__(controller)
    return controller, paths


def _clip_ids(manager):
    return [row["clip_id"] for row in manager.get_timeline_media_clips()]


def _paths(manager):
    return [spec.path for spec in manager.get_timeline_media_source_specs()]


def _group(group_id, clips, branch="branch-sensors"):
    return {"group_id": group_id, "label": group_id, "branch_element_id": branch,
            "member_clip_ids": list(clips), "entry_clip_id": clips[0], "entry_frame_offset": 0}


def _arrange(controller, value):
    controller.model.capture_settings.update_action_timeline_settings(reorder_on_grouping=value)


def test_reorder_clips_applies_permutation_in_one_undo_step(reorder):
    controller, paths = reorder
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    order = [clips[2], clips[0], clips[3], clips[1]]
    history = controller.project_service.stack.count()

    preview = controller.reorder_clips(order, expected_source=_source(controller), apply=False)
    assert preview["clips_moved"] == 4 and preview["frame_count"] == 4
    assert _clip_ids(manager) == clips and controller.project_service.stack.count() == history

    result = controller.reorder_clips(order, expected_source=_source(controller))
    assert result["state"] == "completed"
    assert _clip_ids(manager) == order
    assert _paths(manager) == [paths[2], paths[0], paths[3], paths[1]]
    assert result["clip_start_frames"] == {order[i]: i for i in range(4)}
    assert result["source"] == _source(controller)
    assert controller.view.remapped  # the view remapped its frame-bound state
    assert controller.project_service.stack.count() == history + 1

    assert controller.project_service.undo().ok
    assert _clip_ids(manager) == clips and _paths(manager) == paths
    assert controller.project_service.redo().ok
    assert _clip_ids(manager) == order


def test_reorder_clips_keeps_groups_and_same_order_is_noop(reorder):
    controller, _ = reorder
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    _arrange(controller, False)
    controller.set_clip_groups([_group("sensors", clips[1:3])], expected_source=_source(controller))
    history = controller.project_service.stack.count()
    assert controller.reorder_clips(clips, expected_source=_source(controller))["clips_moved"] == 0
    assert controller.project_service.stack.count() == history
    controller.reorder_clips(clips[::-1], expected_source=_source(controller))
    assert manager.get_clip_groups()[0]["member_clip_ids"] == clips[1:3]


@pytest.mark.parametrize("case", ["stale", "missing", "omitted", "duplicate", "empty", "not_list"])
def test_reorder_clips_refuses_without_mutation(reorder, case):
    controller, _ = reorder
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    expected, ids = _source(controller), clips[::-1]
    if case == "stale":
        expected["timeline_revision"] += 1
        message = "stale_capture_source"
    elif case == "missing":
        ids, message = [*clips[1:], "not-a-clip"], "capture_clip_missing"
    elif case == "omitted":
        ids, message = clips[1:], "capture_clip_order_incomplete"
    elif case == "duplicate":
        ids, message = [clips[0], *clips[:3]], "capture_clip_ids_invalid"
    elif case == "empty":
        ids, message = [], "capture_clip_ids_invalid"
    else:
        ids, message = clips[0], "capture_clip_ids_invalid"
    history = controller.project_service.stack.count()
    with pytest.raises(ValueError, match=message):
        controller.reorder_clips(ids, expected_source=expected)
    assert _clip_ids(manager) == clips
    assert controller.project_service.stack.count() == history


def test_set_clip_groups_arranges_clips_by_default_in_one_step(reorder):
    controller, _ = reorder
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    assert controller.model.capture_settings.action_timeline_settings.reorder_on_grouping
    controller._resolve_clip_group_branch = {"branch-a": "branch-a", "key-b": "branch-b"}.get
    groups = [_group("b", [clips[3], clips[1]], "key-b"), _group("a", [clips[2]], "branch-a")]
    history = controller.project_service.stack.count()

    preview = controller.set_clip_groups(groups, expected_source=_source(controller), apply=False)
    assert preview["arrange"] and preview["clip_ids"] == [clips[3], clips[1], clips[2], clips[0]]
    assert _clip_ids(manager) == clips and manager.get_clip_groups() == []

    result = controller.set_clip_groups(groups, expected_source=_source(controller))
    assert _clip_ids(manager) == [clips[3], clips[1], clips[2], clips[0]]
    assert [(row["group_id"], row["branch_element_id"]) for row in result["clip_groups"]] == [
        ("b", "branch-b"), ("a", "branch-a")]
    assert controller.project_service.stack.count() == history + 1

    assert controller.project_service.undo().ok
    assert _clip_ids(manager) == clips and manager.get_clip_groups() == []
    assert controller.project_service.redo().ok
    assert _clip_ids(manager) == [clips[3], clips[1], clips[2], clips[0]]
    assert len(manager.get_clip_groups()) == 2


@pytest.mark.parametrize("setting, flag", [(False, None), (True, False)])
def test_set_clip_groups_keeps_order_when_arrange_is_off(reorder, setting, flag):
    controller, _ = reorder
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    _arrange(controller, setting)
    result = controller.set_clip_groups([_group("sensors", [clips[3], clips[0]])],
                                        expected_source=_source(controller), arrange=flag)
    assert result["arrange"] is False and _clip_ids(manager) == clips
    assert manager.get_clip_groups()[0]["member_clip_ids"] == [clips[3], clips[0]]


def test_set_clip_groups_flag_overrides_disabled_setting(reorder):
    controller, _ = reorder
    manager = controller.model.frame_manager
    clips = _clip_ids(manager)
    _arrange(controller, False)
    controller.set_clip_groups([_group("sensors", [clips[2]])], expected_source=_source(controller),
                               arrange=True)
    assert _clip_ids(manager) == [clips[2], clips[0], clips[1], clips[3]]


def test_agent_reorder_clips_and_arrange_through_review(reorder, tmp_path):
    controller, _ = reorder
    manager = controller.model.frame_manager
    runtime = _agent(controller, tmp_path)
    clips = _clip_ids(manager)

    def revision():
        return runtime.preview_action(ActionRequest(kind="capture.inspect_timeline")).output_payload["revision"]

    request = ActionRequest(kind="capture.reorder_clips",
                            input_payload={"clip_ids": clips[::-1], "expected_revision": revision()})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert _clip_ids(manager) == clips
    assert runtime.apply_action(replace(request, confirmed=True)).status is ActionStatus.BLOCKED
    applied = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.APPLIED, applied
    assert _clip_ids(manager) == clips[::-1]

    refused = runtime.preview_action(ActionRequest(kind="capture.reorder_clips",
        input_payload={"clip_ids": clips[1:], "expected_revision": revision()}))
    assert refused.status is ActionStatus.BLOCKED
    assert "capture_clip_order_incomplete" in refused.output_payload["reason"]

    group = ActionRequest(kind="capture.set_clip_groups", input_payload={
        "clip_groups": [_group("sensors", [clips[1], clips[2]])], "arrange": True,
        "expected_revision": revision()})
    preview = runtime.preview_action(group)
    assert preview.status is ActionStatus.PREVIEW, preview
    applied = runtime.apply_action(replace(group, confirmed=True, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.APPLIED, applied
    assert _clip_ids(manager) == [clips[1], clips[2], clips[3], clips[0]]


def test_timeline_settings_page_exposes_reorder_on_grouping(qtbot):
    from screen_selector.capture.domain.capture_settings import CaptureSettings
    from screen_selector.capture.settings.capture_settings_editor import CaptureSettingsEditorWidget
    from tests.test_capture_windows_ui_settings import _MemorySettingsManager
    settings = CaptureSettings(settings_manager=_MemorySettingsManager())
    editor = CaptureSettingsEditorWidget(capture_settings=settings)
    qtbot.addWidget(editor)
    checkbox = editor.action_timeline_settings.reorder_on_grouping_checkbox
    assert checkbox.isChecked() and checkbox.text() and checkbox.toolTip()
    checkbox.setChecked(False)
    editor._apply_action_timeline_settings()
    assert settings.action_timeline_settings.reorder_on_grouping is False
    editor.settings_tabs.setCurrentIndex(1)
    assert editor.select_settings_page("timeline")
    assert editor.settings_tabs.currentWidget() is editor.scroll_area
    editor.show()
    qtbot.waitUntil(lambda: checkbox.hasFocus() or not editor.isActiveWindow(), timeout=2000)
