from __future__ import annotations

from dataclasses import dataclass, replace
from copy import deepcopy
from typing import Any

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


@dataclass(frozen=True, slots=True)
class TimelineMetricsRecord:
    record_id: str
    frame_index: int
    timestamp_ms: int
    metrics: dict[str, Any]
    timeline_id: str = ""
    timeline_revision: int | None = None
    clip_id: str = ""
    source_frame_ref: dict[str, Any] | None = None


class TimelineMetricsHistory:
    def __init__(self, max_entries: int = 2048) -> None:
        self._max_entries = max(1, int(max_entries))
        self._records_by_frame: dict[int, TimelineMetricsRecord] = {}
        self._frame_order: list[int] = []
        self._detached_records: list[TimelineMetricsRecord] = []
        self._invalid_records: list[TimelineMetricsRecord] = []
        self._frame_count = 0
        self._current_frame = 0
        self._current_timestamp_ms = 0
        self._next_record_sequence = 1

    def clear(self) -> None:
        self._records_by_frame.clear()
        self._frame_order.clear()
        self._detached_records.clear()
        self._invalid_records.clear()

    def capture_edit_state(self) -> dict:
        return deepcopy({"records": self.records(), "detached": self.detached_records(),
                         "invalid": self.invalid_records(), "sequence": self._next_record_sequence})

    def restore_edit_state(self, state: dict) -> None:
        copied = deepcopy(state)
        self._records_by_frame = {r.frame_index: r for r in copied["records"]}
        self._frame_order = sorted(self._records_by_frame)
        self._detached_records = list(copied["detached"])
        self._invalid_records = list(copied["invalid"])
        self._next_record_sequence = copied["sequence"]

    def remap_reordered_frames(self, segments) -> None:
        from screen_selector.capture.domain.timeline_session_state import remap_reordered_frame
        self._records_by_frame = {
            remap_reordered_frame(frame, segments): replace(
                record, frame_index=remap_reordered_frame(frame, segments))
            for frame, record in self._records_by_frame.items()
        }
        self._frame_order = sorted(self._records_by_frame)

    def has_records(self) -> bool:
        return bool(
            self._records_by_frame
            or self._detached_records
            or self._invalid_records
        )

    def set_frame_count(self, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        if self._frame_count <= 0:
            self.clear()
            self._current_frame = 0
            self._current_timestamp_ms = 0
            return

        self._current_frame = min(self._current_frame, self._frame_count - 1)

    def set_current_position(self, frame_index: int, timestamp_ms: int) -> None:
        self._current_frame = max(0, int(frame_index))
        self._current_timestamp_ms = max(0, int(timestamp_ms))

    def record_payload(
        self,
        payload: object,
        *,
        frame_index: int | None = None,
        timestamp_ms: int | None = None,
        timeline_id: str = "",
        timeline_revision: int | None = None,
        clip_id: str = "",
        source_frame_ref: dict[str, Any] | None = None,
    ) -> bool:
        metrics = self._normalize_payload(payload)
        if not metrics:
            return False

        resolved_frame = self._resolve_frame_index(payload, frame_index)
        resolved_timestamp = self._resolve_timestamp_ms(payload, timestamp_ms)
        if self._frame_count > 0:
            resolved_frame = min(resolved_frame, self._frame_count - 1)

        record = TimelineMetricsRecord(
            record_id=self._new_record_id(),
            frame_index=resolved_frame,
            timestamp_ms=resolved_timestamp,
            metrics=metrics,
            timeline_id=str(timeline_id or "").strip(),
            timeline_revision=(
                int(timeline_revision) if timeline_revision is not None else None
            ),
            clip_id=str(clip_id or "").strip(),
            source_frame_ref=(
                dict(source_frame_ref) if isinstance(source_frame_ref, dict) else None
            ),
        )
        if resolved_frame not in self._records_by_frame:
            self._frame_order.append(resolved_frame)
            self._frame_order.sort()
        self._records_by_frame[resolved_frame] = record
        self._trim_to_max_entries()
        return True

    def get_records_in_range(
        self,
        start_frame: int,
        end_frame: int,
    ) -> tuple[TimelineMetricsRecord, ...]:
        if not self._records_by_frame:
            return ()
        normalized_start = max(0, int(start_frame))
        normalized_end = max(normalized_start, int(end_frame))
        return tuple(
            self._records_by_frame[frame_index]
            for frame_index in self._frame_order
            if normalized_start <= frame_index <= normalized_end
        )

    def get_latest_record(self) -> TimelineMetricsRecord | None:
        if not self._frame_order:
            return None
        return self._records_by_frame.get(self._frame_order[-1])

    def records(self) -> tuple[TimelineMetricsRecord, ...]:
        return tuple(
            self._records_by_frame[frame_index]
            for frame_index in self._frame_order
        )

    def detached_records(self) -> tuple[TimelineMetricsRecord, ...]:
        return tuple(self._detached_records)

    def invalid_records(self) -> tuple[TimelineMetricsRecord, ...]:
        return tuple(self._invalid_records)

    def discard_records_for_missing_source_revisions(
        self,
        valid_source_revisions: set[tuple[str, str]],
    ) -> int:
        """Drop only records bound to media assets no longer on this timeline."""

        if not valid_source_revisions:
            return 0
        missing_frames = [
            record.frame_index
            for record in self.records()
            if isinstance(record.source_frame_ref, dict)
            and (
                str(record.source_frame_ref.get("asset_id") or ""),
                str(record.source_frame_ref.get("asset_revision_id") or ""),
            )
            not in valid_source_revisions
        ]
        for frame_index in missing_frames:
            self._remove_frame(frame_index)
        return len(missing_frames)

    def discard_record_ids(self, record_ids: set[str]) -> int:
        frames = [
            record.frame_index
            for record in self.records()
            if record.record_id in record_ids
        ]
        for frame_index in frames:
            self._remove_frame(frame_index)
        return len(frames)

    def count_records_in_frame_ranges(self, ranges) -> int:
        normalized_ranges = normalize_frame_delete_ranges(ranges)
        if not normalized_ranges or not self._records_by_frame:
            return 0
        return sum(
            1
            for record in self._records_by_frame.values()
            if remap_frame_index_after_delete(record.frame_index, normalized_ranges)
            is None
        )

    def remap_deleted_frame_ranges(
        self,
        ranges,
        *,
        bound_data_policy: str = FRAME_BOUND_DELETE_POLICY_DELETE,
    ) -> int:
        normalized_ranges = normalize_frame_delete_ranges(ranges)
        if not normalized_ranges or not self._records_by_frame:
            return 0
        policy = normalize_frame_bound_delete_policy(bound_data_policy)
        if policy == "ask":
            policy = FRAME_BOUND_DELETE_POLICY_DELETE
        remapped_records: dict[int, TimelineMetricsRecord] = {}
        affected = 0
        for record in self._records_by_frame.values():
            remapped_frame = remap_frame_index_after_delete(
                record.frame_index,
                normalized_ranges,
            )
            if remapped_frame is None:
                affected += 1
                if policy == FRAME_BOUND_DELETE_POLICY_DETACH:
                    self._detached_records.append(
                        TimelineMetricsRecord(
                            record_id=record.record_id,
                            frame_index=-1,
                            timestamp_ms=record.timestamp_ms,
                            metrics=dict(record.metrics),
                            timeline_id=record.timeline_id,
                            timeline_revision=record.timeline_revision,
                            clip_id=record.clip_id,
                            source_frame_ref=(
                                dict(record.source_frame_ref)
                                if record.source_frame_ref is not None
                                else None
                            ),
                        )
                    )
                elif policy == FRAME_BOUND_DELETE_POLICY_KEEP_INVALID:
                    self._invalid_records.append(
                        TimelineMetricsRecord(
                            record_id=record.record_id,
                            frame_index=record.frame_index,
                            timestamp_ms=record.timestamp_ms,
                            metrics=dict(record.metrics),
                            timeline_id=record.timeline_id,
                            timeline_revision=record.timeline_revision,
                            clip_id=record.clip_id,
                            source_frame_ref=(
                                dict(record.source_frame_ref)
                                if record.source_frame_ref is not None
                                else None
                            ),
                        )
                    )
                continue
            remapped_records[remapped_frame] = TimelineMetricsRecord(
                record_id=record.record_id,
                frame_index=remapped_frame,
                timestamp_ms=record.timestamp_ms,
                metrics=dict(record.metrics),
                timeline_id=record.timeline_id,
                timeline_revision=record.timeline_revision,
                clip_id=record.clip_id,
                source_frame_ref=(
                    dict(record.source_frame_ref)
                    if record.source_frame_ref is not None
                    else None
                ),
            )
        self._records_by_frame = remapped_records
        self._frame_order = sorted(remapped_records)
        if self._frame_order:
            self._current_frame = min(
                max(0, self._current_frame),
                self._frame_order[-1],
            )
        else:
            self._current_frame = 0
        return affected

    def _trim_to_max_entries(self) -> None:
        while len(self._frame_order) > self._max_entries:
            self._remove_frame(self._frame_order[0])

    def _remove_frame(self, frame_index: int) -> None:
        self._records_by_frame.pop(frame_index, None)
        try:
            self._frame_order.remove(frame_index)
        except ValueError:
            pass

    def _new_record_id(self) -> str:
        record_id = f"timeline-result-{self._next_record_sequence}"
        self._next_record_sequence += 1
        return record_id

    def _resolve_frame_index(self, payload: object, explicit_frame: int | None) -> int:
        if explicit_frame is not None:
            return max(0, int(explicit_frame))

        if isinstance(payload, dict):
            if payload.get("frame_index") is not None:
                return max(0, int(payload.get("frame_index")))
            frame = payload.get("frame")
            frame_index = getattr(frame, "frame_index", None)
            if frame_index is not None:
                return max(0, int(frame_index))
            metrics = payload.get("metrics")
            if isinstance(metrics, dict) and metrics.get("frame_index") is not None:
                return max(0, int(metrics.get("frame_index")))

        frame_index = getattr(payload, "frame_index", None)
        if frame_index is not None:
            return max(0, int(frame_index))
        metrics = getattr(payload, "metrics", None)
        if isinstance(metrics, dict) and metrics.get("frame_index") is not None:
            return max(0, int(metrics.get("frame_index")))
        return self._current_frame

    def _resolve_timestamp_ms(self, payload: object, explicit_timestamp: int | None) -> int:
        if explicit_timestamp is not None:
            return max(0, int(explicit_timestamp))

        if isinstance(payload, dict):
            if payload.get("timestamp_ms") is not None:
                return max(0, int(payload.get("timestamp_ms")))
            metrics = payload.get("metrics")
            if isinstance(metrics, dict) and metrics.get("timestamp_ms") is not None:
                return max(0, int(metrics.get("timestamp_ms")))

        metrics = getattr(payload, "metrics", None)
        if isinstance(metrics, dict) and metrics.get("timestamp_ms") is not None:
            return max(0, int(metrics.get("timestamp_ms")))
        return self._current_timestamp_ms

    def _normalize_payload(self, payload: object) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        if isinstance(payload, dict):
            metrics = payload.get("metrics")
            if isinstance(metrics, dict):
                normalized.update(dict(metrics))
            frame = payload.get("frame")
            self._merge_structured_values(normalized, frame)
            self._merge_structured_values(normalized, payload)
            return normalized

        metrics = getattr(payload, "metrics", None)
        if isinstance(metrics, dict):
            normalized.update(dict(metrics))
        self._merge_structured_values(normalized, payload)
        return normalized

    def _merge_structured_values(
        self,
        normalized: dict[str, Any],
        source: object | None,
    ) -> None:
        if source is None:
            return

        if isinstance(source, dict):
            getter = source.get
        else:
            def getter(key, default=None):
                return getattr(source, key, default)

        for key in ("detections", "elements", "text"):
            value = getter(key, None)
            if value is not None:
                normalized[key] = value
