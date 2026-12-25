from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Mapping

from PySide6.QtCore import QCoreApplication

from .export_service import TimelineSelectionTransferService
from .persistence import (
    load_timeline_selection_snapshot,
    save_timeline_selection_snapshot,
    snapshot_from_mapping,
)

if TYPE_CHECKING:
    from ..timeline_canvas import TimelineCanvas
    from .models import TimelineSelectionSnapshot


class TimelineSelectionCoordinator:
    def __init__(self, host: object) -> None:
        self._host = host
        self._transfer_service = TimelineSelectionTransferService()
        self._last_persisted_snapshot = deepcopy(self._controller.snapshot())
        self._project_history_replaying = False

    @property
    def _controller(self):
        return self._host._selection_controller

    @property
    def _canvas(self) -> "TimelineCanvas":
        return self._host.timeline_canvas

    def _main_window(self):
        getter = getattr(self._host, "window", None)
        return getter() if callable(getter) else None

    def _history_service(self):
        service = getattr(self._host, "timeline_history_service", None)
        if service is not None:
            return service
        return getattr(self._main_window(), "project_undo_service", None)

    def _persist_selection_snapshot(
        self,
        *,
        record_project_history: bool = True,
    ) -> None:
        snapshot = deepcopy(self._controller.snapshot())
        previous = deepcopy(self._last_persisted_snapshot)
        self._last_persisted_snapshot = deepcopy(snapshot)
        save_timeline_selection_snapshot(snapshot)
        if (
            not record_project_history or self._project_history_replaying
            or getattr(self._host, "_timeline_edit_replaying", False)
        ):
            return
        service = self._history_service()
        if service is None:
            return
        from screen_selector.selector.application.undo.snapshot_project_commands import (
            SnapshotProjectMutationGateway,
        )

        SnapshotProjectMutationGateway(
            service,
            restore_callback=self._restore_project_history_snapshot,
        ).record_applied(
            previous,
            snapshot,
            label=QCoreApplication.translate(
                "TimelineSelectionCoordinator",
                "Изменить интервалы timeline",
            ),
        )

    def _restore_project_history_snapshot(self, snapshot) -> None:
        self._project_history_replaying = True
        try:
            restored = self._controller.restore_snapshot(snapshot)
            self._apply_snapshot_to_host(
                restored,
                persist=True,
                record_project_history=False,
            )
        finally:
            self._project_history_replaying = False

    def selection_snapshot(self):
        return self._controller.snapshot()

    def cancel_pointer_gesture(self) -> None:
        if not self._controller.state.selecting:
            return
        snapshot = self._controller.cancel_gesture()
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot)

    @property
    def can_undo(self) -> bool:
        service = self._history_service()
        return bool(service.can_undo if service is not None else self._controller.can_undo)

    @property
    def can_redo(self) -> bool:
        service = self._history_service()
        return bool(service.can_redo if service is not None else self._controller.can_redo)

    def _selection_export_context(self) -> dict[str, object]:
        return {
            "implementation": self._host._state.implementation,
            "frame_count": self._host._state.frame_count,
            "frame_rate": self._host._state.frame_rate,
            "current_frame": self._host._state.current_frame,
            "source_type": self._host._state.source_type,
        }

    def _apply_transfer_result(
        self,
        result,
        *,
        snapshot=None,
        apply_snapshot: bool = False,
    ) -> None:
        if result is None:
            return
        resolved_snapshot = result.snapshot if snapshot is None else snapshot
        if apply_snapshot and resolved_snapshot is not None:
            self.apply_interval_selection_snapshot(resolved_snapshot)
        if result.event_name:
            payload = dict(result.event_payload or {})
            if resolved_snapshot is not None:
                payload.setdefault("interval_count", len(resolved_snapshot.selections))
            self._host._dispatch_plugin_event(result.event_name, **payload)
        if result.status_message:
            self._set_status_message(result.status_message)
        self._emit_feedback_signal(result)

    def _set_status_message(self, message: str) -> None:
        setter = getattr(self._host, "set_status_message", None)
        if callable(setter):
            setter(message)

    def _emit_feedback_signal(self, result) -> None:
        level = str(getattr(result, "feedback_level", "info") or "info").lower()
        message = str(getattr(result, "status_message", "") or "").strip()
        if not message:
            return
        signal_name = None
        if level == "error":
            signal_name = "error_occurred"
        elif level == "warning":
            signal_name = "warning_emitted"
        signal = getattr(self._host, signal_name, None) if signal_name else None
        if signal is not None and hasattr(signal, "emit"):
            signal.emit(message)

    def sync_selection_presentation(self) -> None:
        snapshot = self.selection_snapshot()
        self._host._selection_state = self._controller.state
        self._canvas.set_interval_selection(snapshot)
        for widget_name in (
            "selection_toolbar",
            "selection_summary",
            "selection_list_editor",
        ):
            widget = getattr(self._host, widget_name, None)
            count_setter = getattr(widget, "set_frame_count", None)
            if callable(count_setter):
                count_setter(int(getattr(self._host._state, "frame_count", 0)))
            setter = getattr(widget, "set_snapshot", None)
            if callable(setter):
                setter(snapshot)
        list_editor = getattr(self._host, "selection_list_editor", None)
        history_setter = getattr(list_editor, "set_history_state", None)
        if callable(history_setter):
            history_setter(self.can_undo, self.can_redo)

    def _apply_snapshot_to_host(
        self,
        snapshot: "TimelineSelectionSnapshot",
        *,
        persist: bool = False,
        cleared: bool = False,
        record_project_history: bool = True,
    ) -> None:
        self._host._selection_state = self._controller.state
        self.sync_selection_presentation()
        if cleared:
            self._host.interval_selection_cleared.emit()
        if persist:
            self._persist_selection_snapshot(
                record_project_history=record_project_history,
            )
        self._host._refresh_ui()
        self._host.interval_selection_changed.emit(snapshot)

    def restore_persisted_selection_snapshot(self) -> None:
        snapshot = load_timeline_selection_snapshot()
        restored = self._controller.restore_snapshot(snapshot)
        self._last_persisted_snapshot = deepcopy(restored)
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(restored)

    def handle_interval_selection_started(
        self,
        anchor_frame: int,
        additive: bool,
    ) -> None:
        self._host._set_selection_interaction_mode(
            self._canvas.INTERACTION_CREATE_SELECTION
        )
        snapshot = self._controller.begin_interval(anchor_frame, additive)
        self._apply_snapshot_to_host(snapshot)
        active = snapshot.active
        self._host._dispatch_plugin_event(
            "interval_selection_changed",
            start_frame=active.interval.normalized_start_frame
            if active and active.interval
            else anchor_frame,
            end_frame=active.interval.normalized_end_frame
            if active and active.interval
            else anchor_frame,
            is_draft=True,
            additive=additive,
            interval_count=len(snapshot.selections),
        )

    def handle_interval_selection_preview_changed(
        self,
        anchor_frame: int,
        current_frame: int,
        additive: bool,
    ) -> None:
        self._host._set_selection_interaction_mode(
            self._canvas.INTERACTION_CREATE_SELECTION
        )
        projection = self._host.frame_projection
        snapshot = (self._controller.preview_interval_ranges(projection.intersect_ranges(anchor_frame, current_frame), additive)
                    if projection.is_filtered else self._controller.preview_interval(anchor_frame, current_frame, additive))
        self._apply_snapshot_to_host(snapshot)
        active = snapshot.active
        self._host._dispatch_plugin_event(
            "interval_selection_changed",
            start_frame=active.interval.normalized_start_frame
            if active and active.interval
            else anchor_frame,
            end_frame=active.interval.normalized_end_frame
            if active and active.interval
            else current_frame,
            is_draft=True,
            additive=additive,
            interval_count=len(snapshot.selections),
        )

    def handle_interval_selection_finished(
        self,
        anchor_frame: int,
        current_frame: int,
        additive: bool,
        *,
        as_range: bool = True,
    ) -> None:
        """``as_range`` hands the interval to the sequences panel, which moves the current frame into it."""
        projection = self._host.frame_projection
        snapshot = (self._controller.commit_interval_ranges(projection.intersect_ranges(anchor_frame, current_frame), additive)
                    if projection.is_filtered else self._controller.commit_interval(anchor_frame, current_frame, additive))
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        if as_range:
            self._host.interval_selection_committed.emit(snapshot)
        active = snapshot.active
        self._host._dispatch_plugin_event(
            "interval_selection_committed",
            start_frame=active.interval.normalized_start_frame
            if active and active.interval
            else anchor_frame,
            end_frame=active.interval.normalized_end_frame
            if active and active.interval
            else current_frame,
            is_draft=False,
            additive=additive,
            interval_count=len(snapshot.selections),
        )

    def handle_interval_selection_cleared(self) -> None:
        snapshot = self._controller.clear()
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True, cleared=True)
        self._host._dispatch_plugin_event("interval_selection_cleared")

    def handle_active_interval_region_preview_changed(
        self,
        start_frame: int,
        end_frame: int,
    ) -> None:
        self._host._set_selection_interaction_mode(
            self._canvas.INTERACTION_EDIT_ACTIVE_SELECTION
        )
        projection = self._host.frame_projection
        snapshot = (self._controller.preview_active_interval_ranges(projection.intersect_ranges(start_frame, end_frame))
                    if projection.is_filtered else self._controller.preview_active_interval(start_frame, end_frame))
        self._apply_snapshot_to_host(snapshot)
        active = snapshot.active
        self._host._dispatch_plugin_event(
            "interval_selection_changed",
            start_frame=active.interval.normalized_start_frame
            if active and active.interval
            else start_frame,
            end_frame=active.interval.normalized_end_frame
            if active and active.interval
            else end_frame,
            is_draft=True,
            additive=False,
            interval_count=len(snapshot.selections),
        )

    def handle_active_interval_region_finished(
        self,
        start_frame: int,
        end_frame: int,
    ) -> None:
        projection = self._host.frame_projection
        snapshot = (self._controller.commit_active_interval_ranges(projection.intersect_ranges(start_frame, end_frame))
                    if projection.is_filtered else self._controller.commit_active_interval(start_frame, end_frame))
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        self._host.interval_selection_committed.emit(snapshot)
        active = snapshot.active
        self._host._dispatch_plugin_event(
            "interval_selection_region_committed",
            selection_id="" if active is None else active.selection_id,
            start_frame=active.interval.normalized_start_frame
            if active and active.interval
            else start_frame,
            end_frame=active.interval.normalized_end_frame
            if active and active.interval
            else end_frame,
            interval_count=len(snapshot.selections),
        )

    def update_interval_selection_bounds(
        self, selection_id: str, start_frame: int, end_frame: int
    ) -> None:
        """Commit exact zero-based inclusive bounds through the selection owner."""
        count = int(getattr(self._host._state, "frame_count", 0))
        if not 0 <= start_frame <= end_frame < count:
            self._set_status_message(QCoreApplication.translate(
                "TimelineSelectionCoordinator", "Границы интервала выходят за пределы таймлайна."
            ))
            return
        previous = self.selection_snapshot()
        projection = self._host.frame_projection
        if projection.is_filtered:
            if previous.active is None or previous.active.selection_id != selection_id:
                return
            snapshot = self._controller.commit_active_interval_ranges(projection.intersect_ranges(start_frame, end_frame))
        else:
            snapshot = self._controller.update_interval_bounds(selection_id, start_frame, end_frame)
        if snapshot == previous:
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        self._host.interval_selection_committed.emit(snapshot)
        self._host._dispatch_plugin_event(
            "interval_selection_region_committed", selection_id=selection_id,
            start_frame=start_frame, end_frame=end_frame,
            interval_count=len(snapshot.selections),
        )

    def clear_interval_selection(self) -> None:
        snapshot = self._controller.clear()
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True, cleared=True)
        self._host._dispatch_plugin_event("interval_selection_cleared")

    def focus_active_interval_selection(self) -> None:
        snapshot = self.selection_snapshot()
        active = snapshot.active
        if active is None or active.interval is None:
            return
        self._host.set_current_frame(active.interval.normalized_start_frame)
        self._host.set_visible_range(
            active.interval.normalized_start_frame,
            active.interval.normalized_end_frame,
        )

    def get_interval_selection_snapshot(self):
        return self.selection_snapshot()

    def get_active_interval_selection(self):
        return self.selection_snapshot().active

    def apply_interval_selection_snapshot(self, snapshot: object) -> None:
        if snapshot is None:
            restored = self._controller.restore_snapshot(None)
        elif hasattr(snapshot, "selections") and hasattr(snapshot, "active"):
            restored = self._controller.restore_snapshot(snapshot)
        elif isinstance(snapshot, Mapping):
            restored = self._controller.restore_snapshot(
                snapshot_from_mapping(snapshot)
            )
        else:
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(restored, persist=True)

    def set_active_interval_selection(self, selection_id: str) -> None:
        snapshot = self._controller.set_active(selection_id)
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        active = snapshot.active
        if active is not None and active.interval is not None:
            self._host._dispatch_plugin_event(
                "interval_selection_activated",
                selection_id=selection_id,
                start_frame=active.interval.normalized_start_frame,
                end_frame=active.interval.normalized_end_frame,
                interval_count=len(snapshot.selections),
            )

    def remove_interval_selection(self, selection_id: str) -> None:
        snapshot_before = self.selection_snapshot()
        snapshot = self._controller.remove(selection_id)
        if snapshot == snapshot_before:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Не удалось удалить интервал.",
                )
            )
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(
            snapshot,
            persist=True,
            cleared=not snapshot.selections and snapshot.active is None,
        )
        self._set_status_message(
            QCoreApplication.translate(
                "TimelineSelectionCoordinator",
                "Интервал удалён.",
            )
        )
        self._host._dispatch_plugin_event(
            "interval_selection_removed",
            selection_id=selection_id,
            interval_count=len(snapshot.selections),
        )

    def exclude_frames(self, start_frame: int, end_frame: int) -> None:
        snapshot = self._controller.exclude_frames(start_frame, end_frame)
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True, cleared=not snapshot.selections)
        self._host._dispatch_plugin_event(
            "interval_selection_removed", selection_id="", interval_count=len(snapshot.selections))

    def update_interval_selection_metadata(
        self,
        selection_id: str,
        label: str,
        tags: object,
        note: str,
    ) -> None:
        normalized_tags = tuple(tags) if isinstance(tags, tuple) else tuple(tags or [])
        snapshot = self._controller.update_metadata(
            selection_id,
            label,
            normalized_tags,
            note,
        )
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        self._host._dispatch_plugin_event(
            "interval_selection_metadata_changed",
            selection_id=selection_id,
            label=str(label or "").strip(),
            tags=list(normalized_tags),
            note=str(note or "").strip(),
            interval_count=len(snapshot.selections),
        )

    def apply_interval_selection_dataset_split(
        self,
        selection_id: str,
        split: str,
    ) -> None:
        snapshot = self._controller.apply_dataset_split(
            selection_id,
            split,
        )
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        self._host._dispatch_plugin_event(
            "interval_selection_dataset_split_changed",
            selection_id=selection_id,
            split=str(split or "unspecified"),
            interval_count=len(snapshot.selections),
        )

    def duplicate_interval_selection(self, selection_id: str) -> None:
        snapshot_before = self.selection_snapshot()
        snapshot = self._controller.duplicate(selection_id)
        if snapshot == snapshot_before:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Не удалось дублировать интервал.",
                )
            )
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        active = snapshot.active
        if active is not None and active.interval is not None:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Интервал дублирован: {start}-{end}",
                ).format(
                    start=active.interval.normalized_start_frame + 1,
                    end=active.interval.normalized_end_frame + 1,
                )
            )
            self._host._dispatch_plugin_event(
                "interval_selection_duplicated",
                selection_id=selection_id,
                duplicated_selection_id=active.selection_id,
                start_frame=active.interval.normalized_start_frame,
                end_frame=active.interval.normalized_end_frame,
                interval_count=len(snapshot.selections),
            )

    def split_interval_selection_at_current_frame(self, selection_id: str) -> None:
        current_frame = int(getattr(self._host._state, "current_frame", 0) or 0)
        snapshot_before = self.selection_snapshot()
        snapshot = self._controller.split(selection_id, current_frame)
        if snapshot == snapshot_before:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Не удалось разделить интервал по текущему кадру.",
                )
            )
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        active = snapshot.active
        if active is not None and active.interval is not None:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Интервал разделён по кадру {frame}.",
                ).format(frame=current_frame + 1)
            )
            self._host._dispatch_plugin_event(
                "interval_selection_split",
                selection_id=selection_id,
                split_frame=current_frame,
                active_selection_id=active.selection_id,
                interval_count=len(snapshot.selections),
            )

    def merge_interval_selection_with_neighbors(self, selection_id: str) -> None:
        snapshot_before = self.selection_snapshot()
        snapshot = self._controller.merge_with_neighbors(selection_id)
        if snapshot == snapshot_before:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Нет соседних интервалов для объединения.",
                )
            )
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        active = snapshot.active
        if active is not None and active.interval is not None:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Интервалы объединены: {start}-{end}.",
                ).format(
                    start=active.interval.normalized_start_frame + 1,
                    end=active.interval.normalized_end_frame + 1,
                )
            )
            self._host._dispatch_plugin_event(
                "interval_selection_merged",
                selection_id=selection_id,
                start_frame=active.interval.normalized_start_frame,
                end_frame=active.interval.normalized_end_frame,
                interval_count=len(snapshot.selections),
            )

    def undo_interval_selection_change(self) -> None:
        adapter = getattr(self._host, "_unified_history_adapter", None)
        router = getattr(self._main_window(), "undo_router", None)
        if adapter is not None and router is not None:
            router.move_previous(key=adapter.key)
            return
        service = self._history_service()
        if service is not None:
            service.undo()
            return
        snapshot_before = self.selection_snapshot()
        snapshot = self._controller.undo()
        if snapshot == snapshot_before:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Нечего отменять.",
                )
            )
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(
            snapshot,
            persist=True,
            cleared=not snapshot.selections and snapshot.active is None,
            record_project_history=False,
        )
        self._set_status_message(
            QCoreApplication.translate(
                "TimelineSelectionCoordinator",
                "Последнее изменение интервалов отменено.",
            )
        )
        self._host._dispatch_plugin_event(
            "interval_selection_undo",
            interval_count=len(snapshot.selections),
        )

    def redo_interval_selection_change(self) -> None:
        adapter = getattr(self._host, "_unified_history_adapter", None)
        router = getattr(self._main_window(), "undo_router", None)
        if adapter is not None and router is not None:
            router.move_next(key=adapter.key)
            return
        service = self._history_service()
        if service is not None:
            service.redo()
            return
        snapshot_before = self.selection_snapshot()
        snapshot = self._controller.redo()
        if snapshot == snapshot_before:
            self._set_status_message(
                QCoreApplication.translate(
                    "TimelineSelectionCoordinator",
                    "Нечего повторять.",
                )
            )
            return
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(
            snapshot,
            persist=True,
            cleared=not snapshot.selections and snapshot.active is None,
            record_project_history=False,
        )
        self._set_status_message(
            QCoreApplication.translate(
                "TimelineSelectionCoordinator",
                "Последнее изменение интервалов повторено.",
            )
        )
        self._host._dispatch_plugin_event(
            "interval_selection_redo",
            interval_count=len(snapshot.selections),
        )

    def apply_history_navigation_snapshot(self, snapshot) -> None:
        """Apply one final snapshot after routed previous/next/jump."""

        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(
            snapshot,
            persist=True,
            cleared=not snapshot.selections and snapshot.active is None,
            record_project_history=False,
        )
        self._set_status_message(
            QCoreApplication.translate(
                "TimelineSelectionCoordinator",
                "Состояние интервалов восстановлено.",
            )
        )
        self._host._dispatch_plugin_event(
            "interval_selection_history_restored",
            interval_count=len(snapshot.selections),
        )

    def export_interval_selection_manifest(self) -> None:
        snapshot = self.selection_snapshot()
        if not snapshot.selections and snapshot.active is None:
            self._apply_transfer_result(
                self._transfer_service.build_empty_export_result(
                    QCoreApplication.translate(
                        "TimelineSelectionCoordinator",
                        "экспорта в manifest",
                    )
                ),
                snapshot=snapshot,
                apply_snapshot=False,
            )
            return
        result = self._transfer_service.export_manifest(
            self._host,
            snapshot,
            context=self._selection_export_context(),
        )
        self._apply_transfer_result(result, snapshot=snapshot, apply_snapshot=False)

    def export_interval_selection_otio_like(self) -> None:
        snapshot = self.selection_snapshot()
        if not snapshot.selections and snapshot.active is None:
            self._apply_transfer_result(
                self._transfer_service.build_empty_export_result(
                    QCoreApplication.translate(
                        "TimelineSelectionCoordinator",
                        "экспорта в OTIO-like",
                    )
                ),
                snapshot=snapshot,
                apply_snapshot=False,
            )
            return
        result = self._transfer_service.export_otio_like(
            self._host,
            snapshot,
            context=self._selection_export_context(),
        )
        self._apply_transfer_result(result, snapshot=snapshot, apply_snapshot=False)

    def import_interval_selection_manifest(self) -> None:
        result = self._transfer_service.import_manifest(self._host)
        if result is None:
            return
        self._apply_transfer_result(
            result,
            apply_snapshot=result.snapshot is not None,
        )

    def import_interval_selection_otio_like(self) -> None:
        result = self._transfer_service.import_otio_like(self._host)
        if result is None:
            return
        self._apply_transfer_result(
            result,
            apply_snapshot=result.snapshot is not None,
        )
