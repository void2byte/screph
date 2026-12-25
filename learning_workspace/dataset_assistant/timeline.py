"""Capture-owned snapshots become pending Learning inputs, never draft mutations."""

from dataclasses import dataclass, replace

from learning_data.assistant_annotation.plan import MAX_QUEUE, PlannedAnnotationImage
from ..capture_import import prepare_capture_import, materialize_capture_import


@dataclass(frozen=True)
class TimelineAnnotationInput:
    ranges: tuple[tuple[int, int], ...]
    stride: int
    revision: tuple[str, int, int]
    frame_count: int


def capture_revision(capture):
    snapshot = capture.temporal_source_service.revision_snapshot()
    return (
        snapshot["timeline_id"],
        snapshot["timeline_revision"],
        snapshot["source_generation"],
    )


def freeze_timeline_input(capture, ranges, stride=1):
    if capture is None or capture.is_recording() or capture.has_pending_media_import():
        raise ValueError("Capture must be available, stopped, and finished importing")
    if type(stride) is not int or stride < 1 or stride > MAX_QUEUE:
        raise ValueError("Invalid timeline sampling stride")
    count = capture.get_frame_count()
    normalized = tuple(tuple(row) for row in ranges)
    if not 1 <= len(normalized) <= 32:
        raise ValueError("Choose 1..32 timeline ranges")
    previous_end, total = -1, 0
    for row in normalized:
        if len(row) != 2 or any(type(value) is not int for value in row):
            raise ValueError("Timeline range endpoints must be integers")
        start, end = row
        if not 0 <= start <= end < count or start <= previous_end:
            raise ValueError(
                "Timeline ranges must be ordered, distinct, and inside the source"
            )
        total += (end - start) // stride + 1
        previous_end = end
    if total > MAX_QUEUE:
        raise ValueError("Timeline annotation exceeds the 10000-image queue limit")
    return TimelineAnnotationInput(normalized, stride, capture_revision(capture), total)


def prepare_timeline_annotation(
    source_service, selection, *, database, plan, artifacts_root, checkpoint
):
    """Worker work uses the existing verified Capture import implementation."""
    checkpoint()
    current = source_service.revision_snapshot()
    if (
        current["timeline_id"],
        current["timeline_revision"],
        current["source_generation"],
    ) != selection.revision:
        raise ValueError("Capture changed before its annotation inputs were frozen")
    imported = prepare_capture_import(
        source_service,
        selection.ranges,
        stride=selection.stride,
        draft_database_path=database,
        expected_draft_id=plan.draft_id,
        checkpoint=checkpoint,
    )
    try:
        checkpoint()
        materialized = materialize_capture_import(
            imported,
            artifact_root=artifacts_root,
            dataset_token=plan.draft_id.split(":", 1)[-1],
            checkpoint=checkpoint,
        )
        checkpoint()
        images = tuple(
            PlannedAnnotationImage.from_import(image) for image in materialized.samples
        )
        return replace(plan, samples=images, incoming_samples=materialized.samples), {
            "selected": imported.selected_frame_count,
            "ready": len(images),
            "duplicates": imported.duplicate_count,
            "errors": len(imported.issues),
            "issue_reasons": tuple(sorted({issue.reason for issue in imported.issues})),
        }
    finally:
        imported.close()
