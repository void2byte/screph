"""Runtime sidecar index for action-triggered capture frames."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, Mapping

from PySide6.QtCore import QObject, Signal

from screen_selector.shared.frame_bound_delete_policy import (
    FRAME_BOUND_DELETE_POLICY_DELETE,
    FRAME_BOUND_DELETE_POLICY_DETACH,
    FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
    normalize_frame_bound_delete_policy,
)
from screen_selector.shared.frame_range_remap import (
    normalize_frame_delete_ranges,
    remap_frame_index_after_delete,
)


@dataclass(frozen=True)
class ActionFrameRecord:
    """Metadata explaining why an action-sequence frame exists."""

    frame_index: int
    frame_id: str
    action_id: str
    event_id: str
    phase: str
    event_type: str
    time_ms: int
    capture_elapsed_ms: int
    capture_latency_ms: int
    source: str = "screen"
    storage_mode: str = ""
    path: str = ""
    disk_save_status: str = ""
    disk_save_error: str = ""
    region: dict[str, int] | None = None
    physical_capture: bool = True
    ring_buffer_age_ms: int | None = None
    ring_buffer_captured_elapsed_ms: int | None = None
    before_fallback_reason: str = ""
    derived_from_frame_index: int | None = None
    derived_from_frame_id: str = ""
    derived_from_action_id: str = ""
    derived_from_event_id: str = ""
    derived_from_phase: str = ""
    derived_from_binding_status: str = "bound"
    derived_from_former_frame_index: int | None = None
    text_input_phase: str = ""
    text_input_event_count: int | None = None
    text_input_commit_reason: str = ""
    frame_binding_status: str = "bound"
    former_frame_index: int | None = None
    uia: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionFrameRecord":
        return cls(
            frame_index=int(payload.get("frame_index", -1)),
            frame_id=str(payload.get("frame_id", "")),
            action_id=str(payload.get("action_id", "")),
            event_id=str(payload.get("event_id", "")),
            phase=str(payload.get("phase", "")),
            event_type=str(payload.get("event_type", "")),
            time_ms=int(payload.get("time_ms", 0)),
            capture_elapsed_ms=int(payload.get("capture_elapsed_ms", 0)),
            capture_latency_ms=int(payload.get("capture_latency_ms", 0)),
            source=str(payload.get("source", "screen") or "screen"),
            storage_mode=str(payload.get("storage_mode", "")),
            path=str(payload.get("path", "")),
            disk_save_status=str(payload.get("disk_save_status", "")),
            disk_save_error=str(payload.get("disk_save_error", "")),
            region=(
                dict(payload["region"])
                if isinstance(payload.get("region"), dict)
                else None
            ),
            physical_capture=bool(payload.get("physical_capture", True)),
            ring_buffer_age_ms=(
                int(payload["ring_buffer_age_ms"])
                if payload.get("ring_buffer_age_ms") is not None
                else None
            ),
            ring_buffer_captured_elapsed_ms=(
                int(payload["ring_buffer_captured_elapsed_ms"])
                if payload.get("ring_buffer_captured_elapsed_ms") is not None
                else None
            ),
            before_fallback_reason=str(payload.get("before_fallback_reason", "")),
            derived_from_frame_index=(
                int(payload["derived_from_frame_index"])
                if payload.get("derived_from_frame_index") is not None
                else None
            ),
            derived_from_frame_id=str(payload.get("derived_from_frame_id", "")),
            derived_from_action_id=str(payload.get("derived_from_action_id", "")),
            derived_from_event_id=str(payload.get("derived_from_event_id", "")),
            derived_from_phase=str(payload.get("derived_from_phase", "")),
            derived_from_binding_status=str(
                payload.get("derived_from_binding_status", "bound") or "bound"
            ),
            derived_from_former_frame_index=(
                int(payload["derived_from_former_frame_index"])
                if payload.get("derived_from_former_frame_index") is not None
                else None
            ),
            text_input_phase=str(payload.get("text_input_phase", "")),
            text_input_event_count=(
                int(payload["text_input_event_count"])
                if payload.get("text_input_event_count") is not None
                else None
            ),
            text_input_commit_reason=str(
                payload.get("text_input_commit_reason", "")
            ),
            frame_binding_status=str(
                payload.get("frame_binding_status", "bound") or "bound"
            ),
            former_frame_index=(
                int(payload["former_frame_index"])
                if payload.get("former_frame_index") is not None
                else None
            ),
            uia=(
                deepcopy(payload["uia"])
                if isinstance(payload.get("uia"), dict)
                else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "frame_index": self.frame_index,
            "frame_id": self.frame_id,
            "action_id": self.action_id,
            "event_id": self.event_id,
            "phase": self.phase,
            "event_type": self.event_type,
            "time_ms": self.time_ms,
            "capture_elapsed_ms": self.capture_elapsed_ms,
            "capture_latency_ms": self.capture_latency_ms,
            "source": self.source,
            "storage_mode": self.storage_mode,
        }
        if self.path:
            payload["path"] = self.path
        if self.disk_save_status:
            payload["disk_save_status"] = self.disk_save_status
        if self.disk_save_error:
            payload["disk_save_error"] = self.disk_save_error
        if self.region is not None:
            payload["region"] = dict(self.region)
        if not self.physical_capture:
            payload["physical_capture"] = False
        if self.ring_buffer_age_ms is not None:
            payload["ring_buffer_age_ms"] = self.ring_buffer_age_ms
        if self.ring_buffer_captured_elapsed_ms is not None:
            payload["ring_buffer_captured_elapsed_ms"] = (
                self.ring_buffer_captured_elapsed_ms
            )
        if self.before_fallback_reason:
            payload["before_fallback_reason"] = self.before_fallback_reason
        if self.derived_from_frame_index is not None:
            payload["derived_from_frame_index"] = self.derived_from_frame_index
        if self.derived_from_frame_id:
            payload["derived_from_frame_id"] = self.derived_from_frame_id
        if self.derived_from_action_id:
            payload["derived_from_action_id"] = self.derived_from_action_id
        if self.derived_from_event_id:
            payload["derived_from_event_id"] = self.derived_from_event_id
        if self.derived_from_phase:
            payload["derived_from_phase"] = self.derived_from_phase
        if self.derived_from_binding_status != "bound":
            payload["derived_from_binding_status"] = self.derived_from_binding_status
        if self.derived_from_former_frame_index is not None:
            payload["derived_from_former_frame_index"] = (
                self.derived_from_former_frame_index
            )
        if self.text_input_phase:
            payload["text_input_phase"] = self.text_input_phase
        if self.text_input_event_count is not None:
            payload["text_input_event_count"] = self.text_input_event_count
        if self.text_input_commit_reason:
            payload["text_input_commit_reason"] = self.text_input_commit_reason
        if self.frame_binding_status != "bound":
            payload["frame_binding_status"] = self.frame_binding_status
        if self.former_frame_index is not None:
            payload["former_frame_index"] = self.former_frame_index
        if self.uia is not None:
            payload["uia"] = deepcopy(self.uia)
        return payload


class ActionFrameIndex(QObject):
    """In-memory index keyed by frame index for action-sequence metadata."""

    records_changed = Signal()
    record_added = Signal(object)
    records_cleared = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._records: list[ActionFrameRecord] = []
        self._by_frame_index: dict[int, list[ActionFrameRecord]] = {}

    def clear(self) -> None:
        if not self._records:
            return
        self._records.clear()
        self._by_frame_index.clear()
        self.records_cleared.emit()
        self.records_changed.emit()

    def append(self, record: ActionFrameRecord | dict[str, Any]) -> ActionFrameRecord:
        normalized = (
            record if isinstance(record, ActionFrameRecord) else ActionFrameRecord.from_dict(record)
        )
        self._records.append(normalized)
        if normalized.frame_binding_status == "bound" and normalized.frame_index >= 0:
            self._by_frame_index.setdefault(normalized.frame_index, []).append(normalized)
        self.record_added.emit(normalized)
        self.records_changed.emit()
        return normalized

    def records(self) -> tuple[ActionFrameRecord, ...]:
        return tuple(self._records)

    def restore_records(self, records) -> None:
        self._records = [ActionFrameRecord.from_dict(record.to_dict()) for record in records]
        self._rebuild_by_frame_index()
        self.records_changed.emit()

    def remap_reordered_frames(self, segments) -> None:
        from .timeline_session_state import remap_reordered_frame
        self._records = [replace(
            record,
            frame_index=(remap_reordered_frame(record.frame_index, segments)
                         if record.frame_binding_status == "bound" else record.frame_index),
            derived_from_frame_index=(
                remap_reordered_frame(record.derived_from_frame_index, segments)
                if record.derived_from_frame_index is not None
                and record.derived_from_binding_status == "bound"
                else record.derived_from_frame_index),
        ) for record in self._records]
        self._rebuild_by_frame_index()
        self.records_changed.emit()

    def records_for_frame(self, frame_index: int) -> tuple[ActionFrameRecord, ...]:
        return tuple(self._by_frame_index.get(int(frame_index), ()))

    def first_for_frame(self, frame_index: int) -> ActionFrameRecord | None:
        records = self.records_for_frame(frame_index)
        return records[0] if records else None

    def to_dicts(self) -> list[dict[str, Any]]:
        return [record.to_dict() for record in self._records]

    def update_windows_ui(self, event_id: str, evidence: dict[str, Any]) -> int:
        """Attach an asynchronous Windows UI observation to matching frames.

        The observation is event-scoped and does not alter frame identity or
        capture timing.  Several phase records may share one event id, so all
        matching records receive the same copied evidence.
        """
        normalized_event_id = str(event_id or "")
        if not normalized_event_id or not isinstance(evidence, dict):
            return 0
        updated_records: list[ActionFrameRecord] = []
        matched = 0
        copied_evidence = deepcopy(evidence)
        for record in self._records:
            if record.event_id == normalized_event_id:
                record = replace(record, uia=deepcopy(copied_evidence))
                matched += 1
            updated_records.append(record)
        if not matched:
            return 0
        self._records = updated_records
        self._rebuild_by_frame_index()
        self.records_changed.emit()
        return matched

    def reconcile_disk_save_outcomes(
        self,
        outcomes_by_path: Mapping[str, tuple[str, str]],
    ) -> int:
        """Apply completed disk-write outcomes in one index pass.

        A capture may produce thousands of write jobs.  Deferring the index
        rebuild and notification until every path has been reconciled keeps
        the timeline from refreshing once for each finished file.
        """
        normalized_outcomes = {
            str(path): (str(status or ""), str(error or ""))
            for path, (status, error) in outcomes_by_path.items()
            if str(path or "") and str(status or "")
        }
        if not normalized_outcomes:
            return 0

        updated_records: list[ActionFrameRecord] = []
        changed = 0
        for record in self._records:
            outcome = normalized_outcomes.get(record.path)
            if outcome is not None:
                status, error = outcome
                if (
                    record.disk_save_status != status
                    or record.disk_save_error != error
                ):
                    record = replace(
                        record,
                        disk_save_status=status,
                        disk_save_error=error,
                    )
                    changed += 1
            updated_records.append(record)
        if not changed:
            return 0
        self._records = updated_records
        self._rebuild_by_frame_index()
        self.records_changed.emit()
        return changed

    def count_records_in_frame_ranges(self, ranges) -> int:
        normalized_ranges = normalize_frame_delete_ranges(ranges)
        if not normalized_ranges or not self._records:
            return 0
        return sum(
            1
            for record in self._records
            if (
                record.frame_binding_status == "bound"
                and remap_frame_index_after_delete(record.frame_index, normalized_ranges)
            )
            is None
        )

    def remap_deleted_frame_ranges(
        self,
        ranges,
        *,
        bound_data_policy: str = FRAME_BOUND_DELETE_POLICY_DELETE,
    ) -> int:
        normalized_ranges = normalize_frame_delete_ranges(ranges)
        if not normalized_ranges or not self._records:
            return 0
        policy = normalize_frame_bound_delete_policy(bound_data_policy)
        if policy == "ask":
            policy = FRAME_BOUND_DELETE_POLICY_DELETE

        remapped_records: list[ActionFrameRecord] = []
        affected = 0
        changed = False
        for record in self._records:
            has_live_binding = (
                record.frame_binding_status == "bound" and record.frame_index >= 0
            )
            remapped_frame = (
                remap_frame_index_after_delete(record.frame_index, normalized_ranges)
                if has_live_binding
                else record.frame_index
            )
            primary_deleted = has_live_binding and remapped_frame is None
            if primary_deleted:
                affected += 1
                changed = True
                if policy == FRAME_BOUND_DELETE_POLICY_DELETE:
                    continue
                record = replace(
                    record,
                    frame_index=-1,
                    frame_binding_status=(
                        "detached"
                        if policy == FRAME_BOUND_DELETE_POLICY_DETACH
                        else "invalid"
                    ),
                    former_frame_index=record.frame_index,
                )

            derived_source_index = record.derived_from_frame_index
            remapped_derived_frame = (
                remap_frame_index_after_delete(
                    derived_source_index,
                    normalized_ranges,
                )
                if (
                    derived_source_index is not None
                    and record.derived_from_binding_status == "bound"
                )
                else None
            )
            derived_deleted = (
                derived_source_index is not None
                and record.derived_from_binding_status == "bound"
                and remapped_derived_frame is None
            )
            derived_changed = (
                record.derived_from_binding_status == "bound"
                and remapped_derived_frame != derived_source_index
            )
            if not primary_deleted and remapped_frame != record.frame_index:
                changed = True
                record = replace(record, frame_index=remapped_frame)
            if derived_changed:
                changed = True
                replace_kwargs = {"derived_from_frame_index": remapped_derived_frame}
                if derived_deleted:
                    # Retain the source event/action/frame identity as historical
                    # evidence while making it impossible to treat the old ordinal
                    # as a live frame after timeline compaction.
                    replace_kwargs.update(
                        {
                            "derived_from_binding_status": "invalid",
                            "derived_from_former_frame_index": derived_source_index,
                        }
                    )
                record = replace(record, **replace_kwargs)
            remapped_records.append(record)

        if not changed:
            return 0
        self._records = remapped_records
        self._rebuild_by_frame_index()
        self.records_changed.emit()
        return affected

    def _rebuild_by_frame_index(self) -> None:
        self._by_frame_index.clear()
        for record in self._records:
            if record.frame_binding_status == "bound" and record.frame_index >= 0:
                self._by_frame_index.setdefault(record.frame_index, []).append(record)
