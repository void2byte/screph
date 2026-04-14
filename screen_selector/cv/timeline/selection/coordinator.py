from __future__ import annotations

from typing import TYPE_CHECKING, Mapping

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

    @property
    def _controller(self):
        return self._host._selection_controller

    @property
    def _canvas(self) -> "TimelineCanvas":
        return self._host.timeline_canvas

    def _persist_selection_snapshot(self) -> None:
        save_timeline_selection_snapshot(self._controller.snapshot())

    def selection_snapshot(self):
        return self._controller.snapshot()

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
            self._host.set_status_message(result.status_message)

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
            setter = getattr(widget, "set_snapshot", None)
            if callable(setter):
                setter(snapshot)

    def _apply_snapshot_to_host(
        self,
        snapshot: "TimelineSelectionSnapshot",
        *,
        persist: bool = False,
        cleared: bool = False,
    ) -> None:
        self._host._selection_state = self._controller.state
        self.sync_selection_presentation()
        if cleared:
            self._host.interval_selection_cleared.emit()
        if persist:
            self._persist_selection_snapshot()
        self._host._refresh_ui()

    def restore_persisted_selection_snapshot(self) -> None:
        snapshot = load_timeline_selection_snapshot()
        restored = self._controller.restore_snapshot(snapshot)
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
        self._host.interval_selection_changed.emit(snapshot)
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
        snapshot = self._controller.preview_interval(
            anchor_frame,
            current_frame,
            additive,
        )
        self._apply_snapshot_to_host(snapshot)
        self._host.interval_selection_changed.emit(snapshot)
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
    ) -> None:
        snapshot = self._controller.commit_interval(
            anchor_frame,
            current_frame,
            additive,
        )
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        self._host.interval_selection_changed.emit(snapshot)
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
        snapshot = self._controller.preview_active_interval(
            start_frame,
            end_frame,
        )
        self._apply_snapshot_to_host(snapshot)
        self._host.interval_selection_changed.emit(snapshot)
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
        snapshot = self._controller.commit_active_interval(
            start_frame,
            end_frame,
        )
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(snapshot, persist=True)
        self._host.interval_selection_changed.emit(snapshot)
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
        snapshot = self._controller.remove(selection_id)
        self._host._set_selection_interaction_mode(self._canvas.INTERACTION_IDLE)
        self._apply_snapshot_to_host(
            snapshot,
            persist=True,
            cleared=not snapshot.selections and snapshot.active is None,
        )
        self._host._dispatch_plugin_event(
            "interval_selection_removed",
            selection_id=selection_id,
            interval_count=len(snapshot.selections),
        )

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

    def export_interval_selection_manifest(self) -> None:
        snapshot = self.selection_snapshot()
        if not snapshot.selections and snapshot.active is None:
            self._apply_transfer_result(
                self._transfer_service.build_empty_export_result(),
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
                self._transfer_service.build_empty_export_result(),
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
        if result is None or result.snapshot is None:
            return
        self._apply_transfer_result(result, apply_snapshot=True)

    def import_interval_selection_otio_like(self) -> None:
        result = self._transfer_service.import_otio_like(self._host)
        if result is None or result.snapshot is None:
            return
        self._apply_transfer_result(result, apply_snapshot=True)
