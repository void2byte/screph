"""Capture-owned timeline mutation guards and frame deletion workflow."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from ..domain.external_sources import SOURCE_KIND_IMAGE_FOLDER
from .recording_clip import is_action_recording


def timeline_revision(owner) -> tuple[str, int, int]:
    frames = owner.model.frame_manager
    return frames.timeline_id, frames.timeline_revision, frames.get_frame_count()


def allow_timeline_edit(owner, *, expected_revision=None) -> bool:
    """Reject mutations while a producer or a nested dialog changes the source."""
    if owner._cleanup_started:
        return False
    if owner.is_recording() or owner.is_paused() or owner.source_controller.is_stream_active:
        message = QCoreApplication.translate('ScreenCaptureController', "Остановите запись и live-источник перед редактированием таймлайна.")
    elif owner.has_pending_media_import() or owner._has_active_video_cut_worker():
        message = QCoreApplication.translate('ScreenCaptureController', "Дождитесь завершения изменения источников перед редактированием таймлайна.")
    elif expected_revision is not None and timeline_revision(owner) != expected_revision:
        message = QCoreApplication.translate('ScreenCaptureController', "Таймлайн изменился. Выберите нужные кадры и повторите команду.")
    else:
        return True
    owner.view.show_warning_message(message)
    return False


def delete_selected_frames(owner, *, confirm: bool = True) -> int:
    if not allow_timeline_edit(owner):
        return 0
    revision = timeline_revision(owner)
    frame_count = revision[2]
    if frame_count <= 0:
        owner.view.show_warning_message(QCoreApplication.translate('ScreenCaptureController', "Нет кадров для удаления"))
        return 0
    ranges = [(max(0, start), min(end, frame_count - 1))
              for start, end in owner._selected_timeline_frame_ranges()
              if end >= 0 and start < frame_count]
    if not ranges:
        owner.view.show_warning_message(QCoreApplication.translate('ScreenCaptureController', "Нет выбранных интервалов кадров для удаления"))
        return 0
    if confirm:
        answer = QMessageBox.question(
            owner.parent_widget, QCoreApplication.translate('ScreenCaptureController', "Удалить выбранные кадры"),
            QCoreApplication.translate('ScreenCaptureController', "Удалить выбранные кадры с таймлайна: {count}? "
                "Исходные видео и изображения останутся неизменными. "
                "Монтаж будет применён только при явном экспорте.").format(
                    count=sum(end - start + 1 for start, end in ranges)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return 0
        if not allow_timeline_edit(owner, expected_revision=revision):
            return 0
    bound_data_policy = owner._resolve_frame_bound_delete_policy(ranges)
    if bound_data_policy is None or not allow_timeline_edit(owner, expected_revision=revision):
        return 0

    owner.playback_controller.stop_playback()
    with owner.timeline_edit_history.edit(QCoreApplication.translate(
        'ScreenCaptureController', "Удалить кадры таймлайна")):
        return _apply_frame_delete(owner, ranges, bound_data_policy)


def delete_media_clip(owner, clip_id: str) -> int:
    """Delete an admitted clip through the same montage/data transaction."""
    if not allow_timeline_edit(owner):
        return 0
    revision = timeline_revision(owner)
    clip = next((item for item in owner.model.frame_manager.get_timeline_media_clips()
                 if str(item.get("clip_id") or "") == clip_id), None)
    if clip is None:
        owner.view.show_warning_message(QCoreApplication.translate(
            'ScreenCaptureController', "Клип таймлайна не найден"))
        return 0
    ranges = [(int(clip["start_frame"]), int(clip["end_frame"]))]
    bound_data_policy = owner._resolve_frame_bound_delete_policy(ranges)
    if bound_data_policy is None or not allow_timeline_edit(owner, expected_revision=revision):
        return 0
    owner.playback_controller.stop_playback()
    with owner.timeline_edit_history.edit(QCoreApplication.translate(
        'ScreenCaptureController', "Удалить клип таймлайна")):
        return _apply_frame_delete(owner, ranges, bound_data_policy)


def _undivided_recordings(owner, ranges) -> list[str]:
    """Recordings of actions that stay one clip when frames are taken out of them.

    A clip whose frames carry markup or records is cut instead: its frame references must hold.
    """
    markup_on = getattr(owner, "_timeline_markup_references", None)
    if markup_on is None:
        return []
    found = []
    for clip in owner.model.frame_manager.get_timeline_media_clips():
        frames = int(clip["start_frame"]), int(clip["end_frame"])
        touched = [row for row in ranges if row[0] <= frames[1] and row[1] >= frames[0]]
        if (not touched or clip["source_kind"] != SOURCE_KIND_IMAGE_FOLDER
                or not is_action_recording(clip["source_path"])):
            continue
        if not any(markup_on([frames]).values()) and not owner._frame_bound_delete_summary([frames]):
            found.append(clip["clip_id"])
    return found


def _apply_frame_delete(owner, ranges, bound_data_policy) -> int:
    had_external_source = owner.model.frame_manager.has_external_source()
    whole = _undivided_recordings(owner, ranges) if had_external_source else []
    deleted = owner.model.delete_frame_ranges(
        ranges, bound_data_policy=bound_data_policy, **({"whole_clips": whole} if whole else {}))
    if deleted <= 0:
        owner.view.show_warning_message(QCoreApplication.translate('ScreenCaptureController', "Выбранные кадры не были удалены"))
        return 0
    if had_external_source and not owner.source_controller.commit_virtual_timeline_edit():
        owner.view.show_warning_message(QCoreApplication.translate('ScreenCaptureController',
            "Кадры удалены в текущей сессии, но виртуальный монтаж "
            "не удалось сохранить в настройках"))
    owner._remap_timeline_view_frame_bound_data_after_delete(ranges, bound_data_policy=bound_data_policy)
    owner._selected_timeline_track_item = {}
    owner.view.apply_timeline_selection_snapshot(None)
    remaining = owner.model.get_frame_count()
    current_frame = owner._bounded_current_frame(remaining) if remaining > 0 else 0
    owner.view.update_timeline(current_frame, remaining)
    if remaining > 0:
        owner.model.set_current_frame(current_frame)
        owner._sync_preview_to_current_frame()
    else:
        owner.view.clear_preview()
    owner._update_action_cv_input_availability()
    owner.view.update_info_message(QCoreApplication.translate('ScreenCaptureController',
        "Виртуально удалено кадров: {count}. Исходные файлы не изменены."
    ).format(count=deleted))
    return deleted
