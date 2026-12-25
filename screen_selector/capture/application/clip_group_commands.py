"""Capture clip-group authoring and navigation over the existing project history."""

from PySide6.QtCore import QCoreApplication

from .temporal_source_service import CaptureTemporalSourceService
from .timeline_commands import _admit, _clip_start_frames, apply_clip_order
from ..domain.clip_groups import normalize_clip_groups


def grouped_clip_order(groups, clip_ids):
    """Group members contiguous in group-list and member order; ungrouped clips after."""
    order, seen = [], set()
    for row in groups:
        for clip_id in row["member_clip_ids"]:
            if clip_id not in seen:
                seen.add(clip_id)
                order.append(clip_id)
    return order + [clip_id for clip_id in clip_ids if clip_id not in seen]


def group_branch(controller, group):
    """Number of the group's Canvas branch; ``ValueError`` names the group and why there is none."""
    if controller._resolve_clip_group_branch is None:
        raise ValueError("clip_group_branch_unavailable: Selector is not connected")
    try:
        return controller._resolve_clip_group_branch(group["branch_element_id"])
    except ValueError as exc:
        raise ValueError(f"clip_group_branch_unavailable: group {group['group_id']}: {exc}") from exc


def set_clip_groups(controller, groups, *, expected_source, apply=True, arrange=None):
    """Replace the group list; with ``arrange`` also make each group contiguous.

    ``arrange=None`` follows the timeline setting
    ``capture.timeline.reorder_on_grouping``. Groups and order change in one
    history step.
    """
    manager = _admit(controller, expected_source)
    rows = normalize_clip_groups(groups, manager.get_timeline_media_clips())
    for row in rows:
        row["branch_element_id"] = group_branch(controller, row)
    if arrange is None:
        arrange = bool(controller.model.capture_settings.action_timeline_settings.reorder_on_grouping)
    elif not isinstance(arrange, bool):
        raise ValueError("clip_group_arrange_invalid")
    current = [str(clip.get("clip_id") or "") for clip in manager.get_timeline_media_clips()]
    order = grouped_clip_order(rows, current) if arrange else current
    result = {"clip_groups": rows, "arrange": arrange, "clip_ids": order,
              "clips_moved": sum(1 for a, b in zip(current, order) if a != b)}
    if not apply:
        return result
    if order != current:
        controller.playback_controller.stop_playback()
    with controller.timeline_edit_history.edit(QCoreApplication.translate(
            "CaptureTimelineCommands", "Изменить клипы разделов")):
        _admit(controller, expected_source)
        manager.set_clip_groups(rows)
        if order != current:
            apply_clip_order(controller, order)
    actual = [str(clip.get("clip_id") or "") for clip in manager.get_timeline_media_clips()]
    if actual != order:
        raise RuntimeError("clip_group_arrange_verification_failed")
    return {**result, "state": "completed", "clip_groups": controller.get_clip_groups(),
            "clip_start_frames": _clip_start_frames(manager),
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}


def active_group_for_frame(controller, frame_index):
    manager = controller.model.frame_manager
    if not 0 <= frame_index < manager.get_frame_count():
        return ""
    placement = manager.timeline_mapping_service().resolve_placement(frame_index)
    return next((row["group_id"] for row in manager.get_clip_groups()
                 if placement.clip_id in row["member_clip_ids"]), "")
