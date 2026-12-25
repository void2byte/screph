from __future__ import annotations

from ...metrics_history import TimelineMetricsHistory, TimelineMetricsRecord


def resolve_timeline_metrics_source(source: object | None) -> object | None:
    nested = getattr(source, "timeline_metrics_source", None)
    return nested if nested is not None else source


def resolve_timeline_metrics_history(
    source: object | None,
) -> TimelineMetricsHistory | None:
    history = getattr(source, "timeline_metrics_history", None)
    if isinstance(history, TimelineMetricsHistory):
        return history
    return None


def build_bucket_ranges(
    start_frame: int,
    end_frame: int,
    *,
    max_buckets: int,
) -> list[tuple[int, int]]:
    visible_span = max(1, end_frame - start_frame + 1)
    bucket_count = min(visible_span, max_buckets)
    bucket_size = max(1, visible_span // bucket_count)
    ranges: list[tuple[int, int]] = []
    for index in range(bucket_count):
        item_start = min(end_frame, start_frame + index * bucket_size)
        item_end = min(end_frame, item_start + bucket_size - 1)
        if index == bucket_count - 1:
            item_end = end_frame
        ranges.append((item_start, item_end))
    return ranges


def select_bucket_records(
    records: tuple[TimelineMetricsRecord, ...],
    start_frame: int,
    end_frame: int,
) -> tuple[TimelineMetricsRecord, ...]:
    return tuple(
        record
        for record in records
        if start_frame <= record.frame_index <= end_frame
    )


def build_result_item_binding(
    records: tuple[TimelineMetricsRecord, ...],
    *,
    result_kind: str,
    start_frame: int,
    end_frame: int,
) -> tuple[int, str, dict[str, object]]:
    primary = records[-1]
    record_ids = tuple(record.record_id for record in records)
    metadata: dict[str, object] = {
        "kind": "cv_timeline_result",
        "result_kind": str(result_kind),
        "record_id": primary.record_id,
        "record_ids": record_ids,
        "timeline_frame_index": primary.frame_index,
        "start_frame": int(start_frame),
        "end_frame": int(end_frame),
    }
    if primary.timeline_id:
        metadata["timeline_id"] = primary.timeline_id
    if primary.timeline_revision is not None:
        metadata["timeline_revision"] = primary.timeline_revision
    if primary.source_frame_ref is not None:
        metadata["source_frame_ref"] = dict(primary.source_frame_ref)
    return primary.frame_index, primary.record_id, metadata
