"""Guarded, synchronous commands over the existing Capture timeline owner."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from .temporal_source_service import CaptureTemporalSourceService
from ..domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    media_source_spec_from_path,
)
from ..domain.temporal_identity import new_media_asset_revision_id


def _admit(controller, expected_source):
    manager = controller.model.frame_manager
    if CaptureTemporalSourceService(manager).revision_snapshot() != expected_source:
        raise ValueError("stale_capture_source")
    if (controller._cleanup_started
            or controller.recording_state() in {"starting", "recording", "paused", "stopping"}
            or controller.is_recording() or controller.is_paused()
            or controller.source_controller.is_stream_active
            or controller.has_pending_media_import()
            or controller._has_active_video_cut_worker()
            or controller.playback_controller.playback_state != "stopped"):
        raise ValueError("capture_timeline_busy")
    return manager


def append_image_files(controller, paths, *, expected_source, apply=True):
    """Append to actual committed clips, never to mutable source settings.

    Folder/video imports need their own asynchronous operation receipt and are
    deliberately outside this synchronous image-file command.
    """
    manager = _admit(controller, expected_source)
    existing = manager.get_timeline_media_source_specs()
    if manager.get_frame_count() and not existing:
        raise ValueError("capture_append_requires_image_file_timeline")
    if not isinstance(paths, list) or not paths or any(not isinstance(p, str) or not p for p in paths):
        raise ValueError("capture_image_paths_invalid")
    added = [media_source_spec_from_path(path) for path in paths]
    if any(spec.kind != SOURCE_KIND_IMAGE_FILE for spec in (*existing, *added)):
        raise ValueError("capture_append_requires_image_file_timeline")
    if any(not Path(spec.path).is_file() for spec in added):
        raise ValueError("capture_image_file_missing")
    before_count = manager.get_frame_count()
    result = {"frame_count_before": before_count, "image_count": len(added),
              "first_added_frame": before_count}
    if not apply:
        return result
    # Admission is checked again immediately before mutation. IDs in existing
    # MediaSourceSpec objects are retained by the normal source loader.
    _admit(controller, expected_source)
    committed = []
    accepted = controller.source_controller.replace_timeline_media_sources(
        [*existing, *added], success_message=QCoreApplication.translate(
            "CaptureTimelineCommands", "Изображения добавлены в таймлайн"),
        expected_timeline_id=expected_source["timeline_id"],
        expected_timeline_revision=expected_source["timeline_revision"],
        on_committed=lambda: committed.append(True), focus_frame_index=before_count)
    if not accepted or not committed:
        raise RuntimeError("capture_image_append_not_committed")
    actual = manager.get_timeline_media_source_specs()
    if (tuple(actual[:len(existing)]) != tuple(existing)
            or manager.get_frame_count() != before_count + len(added)):
        raise RuntimeError("capture_image_append_verification_failed")
    return {**result, "state": "completed", "frame_count": manager.get_frame_count(),
            "current_frame": manager.get_current_frame_number(),
            "added_clip_ids": [spec.clip_id for spec in actual[len(existing):]],
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}


def _refuse_bound_data(controller, ranges):
    """Frames that something still stands on are not removed without a question."""
    bound = controller._frame_bound_delete_summary(ranges)
    if bound:
        raise ValueError(f"capture_clip_frames_have_bound_data: {bound}")
    reader = controller._timeline_markup_references
    if reader is None:
        raise ValueError("capture_markup_reference_reader_unavailable")
    markup = reader(ranges)
    if markup.get("element_ids") or markup.get("feature_ids"):
        raise ValueError("capture_clip_frames_have_markup: elements={} features={}".format(
            list(markup.get("element_ids") or ())[:20], list(markup.get("feature_ids") or ())[:20]))


def remove_clips(controller, clip_ids, *, expected_source, apply=True):
    """Remove whole clips of a media timeline through the owner's frame-delete path.

    Never asks: frames that still carry Capture records (actions, CV metrics,
    timeline data) or Selector markup (elements and features placed on them by
    their authored source frame) make the command refuse. The caller removes or
    moves that data first. Clip groups lose the removed members.
    """
    manager = _admit(controller, expected_source)
    if (not isinstance(clip_ids, list) or not clip_ids
            or any(not isinstance(clip_id, str) or not clip_id for clip_id in clip_ids)
            or len(set(clip_ids)) != len(clip_ids)):
        raise ValueError("capture_clip_ids_invalid")
    if not manager.get_timeline_media_source_specs():
        raise ValueError("capture_remove_requires_media_timeline")
    clips = {str(clip.get("clip_id") or ""): clip for clip in manager.get_timeline_media_clips()}
    missing = [clip_id for clip_id in clip_ids if clip_id not in clips]
    if missing:
        raise ValueError(f"capture_clip_missing: {missing[:10]}")
    if len(clip_ids) == len(clips):
        raise ValueError("capture_remove_would_empty_timeline")
    ranges = sorted((int(clips[clip_id]["start_frame"]), int(clips[clip_id]["end_frame"]))
                    for clip_id in clip_ids)

    _refuse_bound_data(controller, ranges)
    removed = set(clip_ids)
    before_count = manager.get_frame_count()
    frames = sum(end - start + 1 for start, end in ranges)
    groups = [row["group_id"] for row in manager.get_clip_groups() if removed & set(row["member_clip_ids"])]
    result = {"clip_ids": list(clip_ids), "frame_ranges": [list(item) for item in ranges],
              "frame_count_before": before_count, "frames_to_remove": frames,
              "clip_groups_affected": groups}
    if not apply:
        return result
    from screen_selector.shared.frame_bound_delete_policy import FRAME_BOUND_DELETE_POLICY_DELETE
    from .timeline_editing import _apply_frame_delete
    _admit(controller, expected_source)
    _refuse_bound_data(controller, ranges)
    remaining_clips = [clip_id for clip_id in clips if clip_id not in removed]
    # Untouched clips keep their IDs; the frame manager drops removed group
    # members and moves a group's entry to its next clip (retain_clip_groups).
    with controller.timeline_edit_history.edit(QCoreApplication.translate(
            "CaptureTimelineCommands", "Удалить клипы таймлайна")):
        _admit(controller, expected_source)
        deleted = _apply_frame_delete(controller, ranges, FRAME_BOUND_DELETE_POLICY_DELETE)
        if deleted != frames:
            raise RuntimeError("capture_clip_removal_not_applied")
    actual = [str(clip.get("clip_id") or "") for clip in manager.get_timeline_media_clips()]
    if actual != remaining_clips or manager.get_frame_count() != before_count - frames:
        raise RuntimeError("capture_clip_removal_verification_failed")
    return {**result, "state": "completed", "frame_count": manager.get_frame_count(),
            "current_frame": manager.get_current_frame_number(), "clip_groups": manager.get_clip_groups(),
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}


def remove_frames(controller, frame_indices, *, expected_source, apply=True):
    """Remove single frames of a media timeline; the files of their sources stay.

    Refuses like ``remove_clips``. A recording of actions without markup stays one clip, any other
    clip falls into pieces around the removed frames.
    """
    manager = _admit(controller, expected_source)
    count = manager.get_frame_count()
    if (not isinstance(frame_indices, list) or not frame_indices
            or any(type(index) is not int or not 0 <= index < count for index in frame_indices)
            or len(set(frame_indices)) != len(frame_indices)):
        raise ValueError("capture_frame_indices_invalid")
    if not manager.get_timeline_media_source_specs():
        raise ValueError("capture_remove_requires_media_timeline")
    if len(frame_indices) == count:
        raise ValueError("capture_remove_would_empty_timeline")
    ranges: list[tuple[int, int]] = []
    for index in sorted(frame_indices):
        if ranges and ranges[-1][1] == index - 1:
            ranges[-1] = (ranges[-1][0], index)
        else:
            ranges.append((index, index))
    _refuse_bound_data(controller, ranges)
    result = {"frame_ranges": [list(item) for item in ranges], "frame_count_before": count,
              "frames_to_remove": len(frame_indices)}
    if not apply:
        return result
    from screen_selector.shared.frame_bound_delete_policy import FRAME_BOUND_DELETE_POLICY_DELETE
    from .timeline_editing import _apply_frame_delete
    controller.playback_controller.stop_playback()
    with controller.timeline_edit_history.edit(QCoreApplication.translate(
            "CaptureTimelineCommands", "Удалить кадры таймлайна")):
        _admit(controller, expected_source)
        deleted = _apply_frame_delete(controller, ranges, FRAME_BOUND_DELETE_POLICY_DELETE)
        if deleted != len(frame_indices):
            raise RuntimeError("capture_frame_removal_not_applied")
    if manager.get_frame_count() != count - len(frame_indices):
        raise RuntimeError("capture_frame_removal_verification_failed")
    return {**result, "state": "completed", "frame_count": manager.get_frame_count(),
            "current_frame": manager.get_current_frame_number(),
            "clips": [{name: clip[name] for name in ("clip_id", "label", "start_frame", "end_frame")}
                      for clip in manager.get_timeline_media_clips()],
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}


def describe_clip(controller, clip_id, *, label=None, description=None, expected_source, apply=True):
    """Name a clip and say what has to be done with it. An empty name brings the file name back."""
    manager = _admit(controller, expected_source)
    if any(text is not None and not isinstance(text, str) for text in (label, description)):
        raise ValueError("capture_clip_text_invalid")
    if label is None and description is None:
        raise ValueError("capture_clip_text_required")

    def current():
        clip = next((row for row in manager.get_timeline_media_clips() if row["clip_id"] == clip_id), None)
        if clip is None:
            raise ValueError(f"capture_clip_missing: {[clip_id]}")
        return {name: clip[name] for name in ("clip_id", "label", "description")}

    before = current()
    if not apply:
        return {"previous": before}
    with controller.timeline_edit_history.edit(QCoreApplication.translate(
            "CaptureTimelineCommands", "Изменить описание клипа")):
        if (manager.describe_media_clip(clip_id, label=label, description=description)
                and not controller.source_controller.commit_virtual_timeline_edit()):
            controller.view.show_warning_message(QCoreApplication.translate(
                "CaptureTimelineCommands",
                "Описание клипа изменено в текущей сессии, но не сохранено в настройках."))
    return {"previous": before, **current(), "state": "completed",
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}


def apply_clip_order(controller, order) -> bool:
    """Reorder clips inside an already open timeline history step.

    Uses the GUI drag path per clip (model remaps action records and external
    states, the view remaps its frame-bound state); moving ``order[t]`` to slot
    ``t`` for each ``t`` yields the permutation. Persists the virtual montage
    once at the end. Returns whether anything moved.
    """
    moved = False
    for slot, clip_id in enumerate(order):
        segments = controller.model.reorder_media_clip(clip_id, slot)
        if segments:
            controller.view.remap_timeline_reordered_frames(segments)
            moved = True
    if moved and not controller.source_controller.commit_virtual_timeline_edit():
        controller.view.show_warning_message(QCoreApplication.translate(
            "CaptureTimelineCommands",
            "Порядок клипов изменён в сессии, но не сохранён в настройках."))
    return moved


def _clip_start_frames(manager):
    return {str(clip.get("clip_id") or ""): int(clip["start_frame"])
            for clip in manager.get_timeline_media_clips()}


def reorder_clips(controller, clip_ids, *, expected_source, apply=True):
    """Put whole clips of a media timeline into a complete new order.

    ``clip_ids`` must be a permutation of every current clip ID. Clip IDs,
    asset bindings (so Selector markup) and clip groups follow the clips;
    the change is one Capture history step.
    """
    manager = _admit(controller, expected_source)
    if (not isinstance(clip_ids, list) or not clip_ids
            or any(not isinstance(clip_id, str) or not clip_id for clip_id in clip_ids)
            or len(set(clip_ids)) != len(clip_ids)):
        raise ValueError("capture_clip_ids_invalid")
    if not manager.get_timeline_media_source_specs():
        raise ValueError("capture_reorder_requires_media_timeline")
    current = [str(clip.get("clip_id") or "") for clip in manager.get_timeline_media_clips()]
    missing = [clip_id for clip_id in clip_ids if clip_id not in set(current)]
    if missing:
        raise ValueError(f"capture_clip_missing: {missing[:10]}")
    if len(clip_ids) != len(current):
        omitted = [clip_id for clip_id in current if clip_id not in set(clip_ids)]
        raise ValueError(f"capture_clip_order_incomplete: {omitted[:10]}")
    before_count = manager.get_frame_count()
    result = {"clip_ids": list(clip_ids), "frame_count": before_count,
              "clips_moved": sum(1 for a, b in zip(current, clip_ids) if a != b)}
    if not apply:
        return result
    if current != list(clip_ids):
        controller.playback_controller.stop_playback()
        with controller.timeline_edit_history.edit(QCoreApplication.translate(
                "CaptureTimelineCommands", "Переставить клипы таймлайна")):
            _admit(controller, expected_source)
            apply_clip_order(controller, clip_ids)
    actual = [str(clip.get("clip_id") or "") for clip in manager.get_timeline_media_clips()]
    if actual != list(clip_ids) or manager.get_frame_count() != before_count:
        raise RuntimeError("capture_clip_reorder_verification_failed")
    return {**result, "state": "completed", "current_frame": manager.get_current_frame_number(),
            "clip_start_frames": _clip_start_frames(manager),
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}


def seek_frame(controller, frame_index, *, expected_source, apply=True):
    manager = _admit(controller, expected_source)
    if type(frame_index) is not int or not 0 <= frame_index < manager.get_frame_count():
        raise ValueError("capture_frame_out_of_range")
    result = {"frame_index": frame_index, "source": dict(expected_source)}
    if not apply:
        return result
    controller.go_to_frame(frame_index)
    _admit(controller, expected_source)
    if manager.get_current_frame_number() != frame_index:
        raise RuntimeError("capture_seek_not_applied")
    # This confirms navigation; asynchronous Canvas rendering has its own owner.
    return {**result, "state": "completed", "current_frame": frame_index}


def _image_file_spec(path):
    if not isinstance(path, str) or not path:
        raise ValueError("capture_image_paths_invalid")
    spec = media_source_spec_from_path(path)
    if spec.kind != SOURCE_KIND_IMAGE_FILE:
        raise ValueError("capture_image_file_required")
    if not Path(spec.path).is_file():
        raise ValueError("capture_image_file_missing")
    return spec


def _frame_ref(clip, frame_index):
    ordinal = int(clip["source_start_frame"]) + int(frame_index) - int(clip["start_frame"])
    return "{}@{}:{}".format(clip["asset_id"], clip["asset_revision_id"], ordinal)


def _clip_slot_for_gap(manager, frame_gap):
    """Clip slot of a boundary between frames; a boundary inside a clip has none."""
    total = manager.get_frame_count()
    if type(frame_gap) is not int or not 0 <= frame_gap <= total:
        raise ValueError("capture_frame_gap_out_of_range")
    clips = manager.get_timeline_media_clips()
    if frame_gap == total:
        return len(clips)
    for index, clip in enumerate(clips):
        if int(clip["start_frame"]) == frame_gap:
            return index
    raise ValueError("capture_frame_gap_inside_clip")


def _publish_edit(controller, frame_index):
    """Show the edited timeline at one frame, like the other montage edits do."""
    manager = controller.model.frame_manager
    controller._selected_timeline_track_item = {}
    controller.view.update_frame_count_display(manager.get_frame_count())
    controller._update_action_cv_input_availability()
    controller.go_to_frame(frame_index)
    if manager.get_frame_count() > 0:
        controller._sync_preview_to_current_frame()


def insert_image_file(controller, path, *, frame_gap, expected_source, apply=True):
    """Insert one image file as a new frame at a boundary between frames.

    ``frame_gap`` is the index the new frame gets: 0 puts it before the first
    frame, the frame count after the last one. Existing clips keep their IDs
    and frame references; the edit is one montage step with Undo. An empty
    timeline starts an image-file timeline. A recorded timeline has no clips
    to insert between, and a boundary inside a video or folder clip is refused.
    With ``apply=False`` and no ``path`` only the boundary is checked: an image
    that does not exist yet (a screen snip) can ask before it is written.
    """
    manager = _admit(controller, expected_source)
    existing = manager.get_timeline_media_source_specs()
    if manager.get_frame_count() and not existing:
        raise ValueError("capture_insert_requires_media_timeline")
    spec = None if path is None and not apply else _image_file_spec(path)
    slot = _clip_slot_for_gap(manager, frame_gap)
    before_count = manager.get_frame_count()
    result = {"frame_index": frame_gap, "clip_slot": slot, "frame_count_before": before_count}
    if not apply:
        return result
    _admit(controller, expected_source)
    if not existing:
        committed = []
        accepted = controller.source_controller.replace_timeline_media_sources(
            [spec], success_message=QCoreApplication.translate(
                "CaptureTimelineCommands", "Изображение добавлено в таймлайн"),
            expected_timeline_id=expected_source["timeline_id"],
            expected_timeline_revision=expected_source["timeline_revision"],
            on_committed=lambda: committed.append(True), focus_frame_index=0)
        if not accepted or not committed:
            raise RuntimeError("capture_image_insert_not_committed")
    else:
        _insert_clip(controller, spec, slot, expected_source, QCoreApplication.translate(
            "CaptureTimelineCommands", "Вставить кадр в таймлайн"))
        _publish_edit(controller, frame_gap)
    return {**result, **_inserted_clip(manager, spec, frame_gap, before_count + 1)}


def _insert_clip(controller, spec, slot, expected_source, title):
    controller.playback_controller.stop_playback()
    with controller.timeline_edit_history.edit(title):
        _admit(controller, expected_source)
        segments = controller.model.insert_media_clip(spec, slot)
        controller.view.remap_timeline_reordered_frames(segments)
        if not controller.source_controller.commit_virtual_timeline_edit():
            controller.view.show_warning_message(QCoreApplication.translate(
                "CaptureTimelineCommands",
                "Кадр вставлен в текущей сессии, но монтаж не сохранён в настройках."))


def _inserted_clip(manager, spec, frame_gap, frame_count):
    clip = next((row for row in manager.get_timeline_media_clips()
                 if row["clip_id"] == spec.clip_id), None)
    if clip is None or int(clip["start_frame"]) != frame_gap or manager.get_frame_count() != frame_count:
        raise RuntimeError("capture_image_insert_verification_failed")
    return {"state": "completed", "clip_id": spec.clip_id,
            "frame_ref": _frame_ref(clip, frame_gap), "frame_count": manager.get_frame_count(),
            "current_frame": manager.get_current_frame_number(),
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}


def insert_folder_clip(controller, spec, *, frame_gap=None, expected_source, apply=True, on_added=None):
    """Insert a folder whose frames are already listed as one clip, by default at the end.

    Returns the receipt. An empty timeline opens the folder in the background: the answer has the
    state ``opening``, and ``on_added`` gets the receipt once the clip stands there. A failure of
    that import is reported by the capture owner like any other import.
    """
    manager = _admit(controller, expected_source)
    existing, before_count = manager.get_timeline_media_source_specs(), manager.get_frame_count()
    if before_count and not existing:
        raise ValueError("capture_insert_requires_media_timeline")
    frame_gap = before_count if frame_gap is None else frame_gap
    slot = _clip_slot_for_gap(manager, frame_gap)
    result = {"frame_index": frame_gap, "clip_slot": slot, "frame_count_before": before_count}
    if spec is not None and (spec.kind != SOURCE_KIND_IMAGE_FOLDER or not spec.resolved_frame_paths):
        raise ValueError("capture_folder_frames_required")
    if not apply:
        return result
    title = QCoreApplication.translate("CaptureTimelineCommands", "Добавить запись действий на таймлайн")
    added_frames = len(spec.resolved_frame_paths)
    if existing:
        _insert_clip(controller, spec, slot, expected_source, title)
        _publish_edit(controller, frame_gap)
        receipt = {**result, **_inserted_clip(manager, spec, frame_gap, before_count + added_frames)}
        if on_added is not None:
            on_added(receipt)
        return receipt
    accepted = controller.source_controller.replace_timeline_media_sources(
        [spec], success_message=QCoreApplication.translate(
            "CaptureTimelineCommands", "Запись действий добавлена на таймлайн"),
        expected_timeline_id=expected_source["timeline_id"],
        expected_timeline_revision=expected_source["timeline_revision"],
        on_committed=lambda: on_added is not None and on_added(
            {**result, **_inserted_clip(manager, spec, 0, added_frames)}),
        focus_frame_index=0)
    if not accepted:
        raise RuntimeError("capture_folder_insert_not_committed")
    return {**result, "state": "opening", "clip_id": spec.clip_id}


def replace_frame_image(controller, frame_index, path, *, expected_source, apply=True):
    """Put another image file under one single-image frame of the timeline.

    The clip keeps its ID, asset, position and clip groups and gets a new
    asset revision, so the frame reference changes and names the new content.
    Markup bound to the previous reference is re-bound by its owner; Capture
    records bound to the frame index stay with the frame. One montage step.
    With ``apply=False`` and no ``path`` only the frame is checked.
    """
    manager = _admit(controller, expected_source)
    if type(frame_index) is not int or not 0 <= frame_index < manager.get_frame_count():
        raise ValueError("capture_frame_out_of_range")
    clip = next((row for row in manager.get_timeline_media_clips()
                 if int(row["start_frame"]) <= frame_index <= int(row["end_frame"])), None)
    if clip is None or clip["source_kind"] != SOURCE_KIND_IMAGE_FILE or int(clip["frame_count"]) != 1:
        raise ValueError("capture_replace_requires_image_file_frame")
    result = {"frame_index": frame_index, "clip_id": clip["clip_id"],
              "previous_frame_ref": _frame_ref(clip, frame_index),
              "source_path": str(clip["source_path"])}
    if path is None and not apply:
        return result
    _image_file_spec(path)
    previous = next(spec for spec in manager.get_timeline_media_source_specs()
                    if spec.clip_id == clip["clip_id"])
    spec = replace(
        previous, path=str(path), asset_revision_id=new_media_asset_revision_id(),
        fingerprint_algorithm="", fingerprint_digest="", fingerprint_size_bytes=0,
        fingerprint_modified_ns=0, fingerprint_verification_level="", width=0, height=0,
        resolved_frame_paths=())
    if not apply:
        return result
    _admit(controller, expected_source)
    controller.playback_controller.stop_playback()
    with controller.timeline_edit_history.edit(QCoreApplication.translate(
            "CaptureTimelineCommands", "Заменить изображение кадра")):
        _admit(controller, expected_source)
        controller.model.replace_media_clip_source(clip["clip_id"], spec)
        if not controller.source_controller.commit_virtual_timeline_edit():
            controller.view.show_warning_message(QCoreApplication.translate(
                "CaptureTimelineCommands",
                "Изображение кадра заменено в текущей сессии, но монтаж не сохранён в настройках."))
    _publish_edit(controller, frame_index)
    replaced = next((row for row in manager.get_timeline_media_clips()
                     if row["clip_id"] == clip["clip_id"]), None)
    if (replaced is None or replaced["asset_revision_id"] != spec.asset_revision_id
            or int(replaced["start_frame"]) != int(clip["start_frame"])):
        raise RuntimeError("capture_frame_replace_verification_failed")
    return {**result, "state": "completed", "frame_ref": _frame_ref(replaced, frame_index),
            "frame_count": manager.get_frame_count(),
            "current_frame": manager.get_current_frame_number(),
            "source": CaptureTemporalSourceService(manager).revision_snapshot()}
