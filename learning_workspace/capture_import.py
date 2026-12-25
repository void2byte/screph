"""One-way Capture/Timeline frame import into Learning-owned media."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import cv2

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    ImageSampleImport,
    MediaSourceKind,
    encode_source_evidence_link,
    inspect_dataset_draft,
)
from project_core import ArtifactRecord, ArtifactStore
from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.application.temporal_source_service import (
    CaptureTemporalSourceService,
)

from .folder_import import MAX_IMAGE_FILE_BYTES, MAX_IMAGE_PIXELS

CAPTURE_DATASET_IMPORT_FORMAT = "screph.capture-dataset-import.v1"


class CaptureDatasetImportError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CaptureImportIssue:
    timeline_frame_index: int | None
    reason: str
    message: str


@dataclass(frozen=True, slots=True)
class PlannedCaptureFrame:
    entry_id: str
    staged_path: str
    content_sha256: str
    size_bytes: int
    width: int
    height: int
    original_name: str
    split_group_id: str
    source_frame_ref: Mapping[str, object]
    timeline_placement: Mapping[str, object] | None
    timestamp_ns: int | None
    duration_ns: int | None
    timestamp_quality: str


@dataclass(slots=True)
class CaptureImportPlan:
    import_id: str
    dataset_id: str
    source_kind: MediaSourceKind
    ranges: tuple[tuple[int, int], ...]
    stride: int
    snapshot_id: str
    timeline_id: str
    timeline_revision: int | None
    verification: Mapping[str, object]
    frames: tuple[PlannedCaptureFrame, ...]
    issues: tuple[CaptureImportIssue, ...]
    duplicate_count: int
    selected_frame_count: int
    _staging: TemporaryDirectory[str] = field(repr=False)

    @property
    def staging_directory(self) -> str:
        return self._staging.name

    def close(self) -> None:
        self._staging.cleanup()


@dataclass(frozen=True, slots=True)
class MaterializedCaptureImport:
    samples: tuple[ImageSampleImport, ...]
    reused_artifact_count: int
    evidence_ref: str
    evidence_digest: str
    issue_count: int
    duplicate_count: int


def prepare_capture_import(
    source_service: CaptureTemporalSourceService,
    ranges: Sequence[tuple[int, int]],
    *,
    stride: int,
    draft_database_path: str | Path,
    expected_draft_id: str,
    checkpoint: Callable[[], None] | None = None,
) -> CaptureImportPlan:
    """Freeze, decode, and stage a verified preview without changing the project."""

    if not isinstance(source_service, CaptureTemporalSourceService):
        raise TypeError("source_service must be CaptureTemporalSourceService")
    normalized_ranges = _normalize_ranges(ranges)
    if isinstance(stride, bool) or not isinstance(stride, int) or stride < 1:
        raise ValueError("stride must be a positive integer")
    checkpoint = checkpoint or (lambda: None)
    identity = inspect_dataset_draft(draft_database_path)
    if identity.draft_id != expected_draft_id:
        raise CaptureDatasetImportError(
            "Learning draft identity changed before Capture import"
        )

    staging = TemporaryDirectory(prefix="screph-capture-import-")
    try:
        snapshot = _freeze_sampled_snapshot(
            source_service,
            normalized_ranges,
            stride,
        )
        verification = source_service.verification_snapshot(snapshot)
        planned, issues, duplicate_count = _decode_snapshot(
            source_service,
            snapshot,
            Path(staging.name),
            checkpoint,
        )
        existing = _existing_media_digests(
            draft_database_path,
            identity.task_ref,
            tuple(item.content_sha256 for item in planned),
        )
        retained = tuple(
            item for item in planned if item.content_sha256 not in existing
        )
        duplicate_count += len(planned) - len(retained)
        current = _freeze_sampled_snapshot(
            source_service,
            normalized_ranges,
            stride,
        )
        if current.entries != snapshot.entries or (
            current.timeline_id,
            current.timeline_revision,
        ) != (snapshot.timeline_id, snapshot.timeline_revision):
            raise CaptureDatasetImportError(
                "Capture/Timeline changed while frames were being prepared"
            )
        if source_service.verification_snapshot(current) != verification:
            raise CaptureDatasetImportError(
                "Capture source verification changed while frames were being prepared"
            )
        checkpoint()
        return CaptureImportPlan(
            import_id=f"capture-import:{uuid4().hex}",
            dataset_id=identity.draft_id,
            source_kind=MediaSourceKind.TIMELINE,
            ranges=normalized_ranges,
            stride=stride,
            snapshot_id=snapshot.snapshot_id,
            timeline_id=snapshot.timeline_id,
            timeline_revision=snapshot.timeline_revision,
            verification=dict(verification),
            frames=retained,
            issues=issues,
            duplicate_count=duplicate_count,
            selected_frame_count=len(snapshot.entries),
            _staging=staging,
        )
    except BaseException:
        staging.cleanup()
        raise


def materialize_capture_import(
    plan: CaptureImportPlan,
    *,
    artifact_root: str | Path,
    dataset_token: str,
    checkpoint: Callable[[], None] | None = None,
) -> MaterializedCaptureImport:
    """Copy staged PNGs and publish one immutable structured provenance manifest."""

    if not isinstance(plan, CaptureImportPlan):
        raise TypeError("plan must be CaptureImportPlan")
    if not dataset_token or any(
        character
        not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
        for character in dataset_token
    ):
        raise ValueError("dataset_token must be a portable artifact segment")
    checkpoint = checkpoint or (lambda: None)
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    records: dict[str, ArtifactRecord] = {}
    reused = 0
    try:
        for frame in plan.frames:
            checkpoint()
            digest_hex = frame.content_sha256.removeprefix("sha256:")
            artifact_ref = f"datasets/{dataset_token}/media/{digest_hex}.png"
            current_digest = artifacts.current_digest(artifact_ref)
            if current_digest is None:
                record = artifacts.write_file(
                    artifact_ref,
                    Path(frame.staged_path).resolve(strict=True),
                    expected_source_digest=frame.content_sha256,
                    max_bytes=MAX_IMAGE_FILE_BYTES,
                    media_type="image/png",
                    file_ext="png",
                    producer="learning.capture_import",
                    metadata={"original_name": frame.original_name},
                )
            elif current_digest == frame.content_sha256:
                reused += 1
                record = ArtifactRecord(
                    artifact_ref=artifact_ref,
                    content_sha256=frame.content_sha256,
                    size_bytes=frame.size_bytes,
                    media_type="image/png",
                    file_ext="png",
                    created_at=_utc_now(),
                    producer="learning.capture_import",
                    metadata={"original_name": frame.original_name},
                )
            else:
                raise CaptureDatasetImportError(
                    f"Managed Capture artifact conflicts with {artifact_ref}"
                )
            records[frame.entry_id] = record

        checkpoint()
        import_token = plan.import_id.split(":", 1)[-1]
        evidence = artifacts.write_json(
            f"datasets/{dataset_token}/imports/capture/{import_token}/manifest.json",
            {
                "format": CAPTURE_DATASET_IMPORT_FORMAT,
                "import_id": plan.import_id,
                "dataset_id": plan.dataset_id,
                "source_kind": plan.source_kind.value,
                "timeline_id": plan.timeline_id,
                "timeline_revision": plan.timeline_revision,
                "snapshot_id": plan.snapshot_id,
                "sampling": {
                    "ranges": [list(item) for item in plan.ranges],
                    "stride": plan.stride,
                    "selected_frame_count": plan.selected_frame_count,
                    "materialized_frame_count": len(plan.frames),
                    "duplicate_count": plan.duplicate_count,
                    "issue_count": len(plan.issues),
                },
                "source_verification": dict(plan.verification),
                "frames": [
                    {
                        "entry_id": frame.entry_id,
                        "split_group_id": frame.split_group_id,
                        "source_frame_ref": dict(frame.source_frame_ref),
                        "timeline_placement": (
                            dict(frame.timeline_placement)
                            if frame.timeline_placement is not None
                            else None
                        ),
                        "timestamp_ns": frame.timestamp_ns,
                        "duration_ns": frame.duration_ns,
                        "timestamp_quality": frame.timestamp_quality,
                        "media_ref": records[frame.entry_id].artifact_ref,
                        "media_digest": records[frame.entry_id].content_sha256,
                        "width": frame.width,
                        "height": frame.height,
                    }
                    for frame in plan.frames
                ],
                "issues": [
                    {
                        "timeline_frame_index": issue.timeline_frame_index,
                        "reason": issue.reason,
                        "message": issue.message,
                    }
                    for issue in plan.issues
                ],
                "created_at": _utc_now(),
            },
            producer="learning.capture_import",
        )
        samples = tuple(
            ImageSampleImport(
                sample_id=(f"sample:{frame.content_sha256.removeprefix('sha256:')}"),
                artifact=records[frame.entry_id],
                width=frame.width,
                height=frame.height,
                original_name=frame.original_name,
                source_kind=plan.source_kind,
                source_ref=encode_source_evidence_link(
                    evidence.artifact_ref,
                    evidence.content_sha256,
                    frame.entry_id,
                    frame.split_group_id,
                ),
            )
            for frame in plan.frames
        )
        return MaterializedCaptureImport(
            samples=samples,
            reused_artifact_count=reused,
            evidence_ref=evidence.artifact_ref,
            evidence_digest=evidence.content_sha256,
            issue_count=len(plan.issues),
            duplicate_count=plan.duplicate_count,
        )
    finally:
        plan.close()


def _freeze_sampled_snapshot(
    source_service: CaptureTemporalSourceService,
    ranges: tuple[tuple[int, int], ...],
    stride: int,
) -> TemporalInputSnapshot:
    frozen = tuple(
        source_service.freeze_range(start_frame, end_frame)
        for start_frame, end_frame in ranges
    )
    timeline_identities = {
        (item.timeline_id, item.timeline_revision) for item in frozen
    }
    if len(timeline_identities) != 1:
        raise CaptureDatasetImportError(
            "Selected Capture intervals do not belong to one timeline revision"
        )
    entries_by_frame: dict[int, TemporalInputEntry] = {}
    for snapshot in frozen:
        for entry in snapshot.entries[::stride]:
            placement = entry.timeline_placement
            frame_index = (
                placement.timeline_frame_index
                if placement is not None
                else entry.sequence_number
            )
            entries_by_frame.setdefault(frame_index, entry)
    entries = tuple(
        TemporalInputEntry(
            sequence_number=sequence,
            source_frame_ref=entry.source_frame_ref,
            timeline_placement=entry.timeline_placement,
        )
        for sequence, (_frame_index, entry) in enumerate(
            sorted(entries_by_frame.items())
        )
    )
    timeline_id, timeline_revision = next(iter(timeline_identities))
    return TemporalInputSnapshot(
        snapshot_id=f"dataset_import_{uuid4().hex}",
        entries=entries,
        timeline_id=timeline_id,
        timeline_revision=timeline_revision,
    )


def _decode_snapshot(
    source_service: CaptureTemporalSourceService,
    snapshot: TemporalInputSnapshot,
    staging_root: Path,
    checkpoint: Callable[[], None],
) -> tuple[
    tuple[PlannedCaptureFrame, ...],
    tuple[CaptureImportIssue, ...],
    int,
]:
    planned: list[PlannedCaptureFrame] = []
    issues: list[CaptureImportIssue] = []
    seen_digests: set[str] = set()
    duplicate_count = 0
    global_sequence = 0
    for entries in _entry_batches(snapshot.entries):
        local_snapshot = TemporalInputSnapshot(
            snapshot_id=f"{snapshot.snapshot_id}_batch_{global_sequence}",
            entries=tuple(
                TemporalInputEntry(
                    sequence_number=index,
                    source_frame_ref=entry.source_frame_ref,
                    timeline_placement=entry.timeline_placement,
                )
                for index, entry in enumerate(entries)
            ),
            timeline_id=snapshot.timeline_id,
            timeline_revision=snapshot.timeline_revision,
        )
        reader = source_service.create_reader(local_snapshot)
        implementation_id = str(getattr(reader, "implementation_id", ""))
        if not implementation_id:
            raise CaptureDatasetImportError(
                "Capture reader has no implementation identity"
            )
        reader.open(
            TemporalReadSpec(
                input_snapshot=local_snapshot,
                decode_implementation_id=implementation_id,
                color_space="BGR",
            )
        )
        try:
            while True:
                checkpoint()
                packet = reader.read_next()
                if packet is None:
                    break
                original_entry = entries[packet.sequence_number]
                timeline_index = (
                    original_entry.timeline_placement.timeline_frame_index
                    if original_entry.timeline_placement is not None
                    else None
                )
                if not packet.has_image:
                    issues.append(
                        CaptureImportIssue(
                            timeline_frame_index=timeline_index,
                            reason=(
                                packet.gap.reason.value
                                if packet.gap is not None
                                else "decode_failed"
                            ),
                            message=(
                                packet.gap.message
                                if packet.gap is not None
                                else "Capture reader returned no image"
                            ),
                        )
                    )
                    global_sequence += 1
                    continue
                image = packet.image
                if image is None or len(image.shape) < 2:
                    raise CaptureDatasetImportError(
                        "Capture reader returned an invalid image array"
                    )
                height, width = int(image.shape[0]), int(image.shape[1])
                if width < 1 or height < 1 or width * height > MAX_IMAGE_PIXELS:
                    issues.append(
                        CaptureImportIssue(
                            timeline_frame_index=timeline_index,
                            reason="unsupported_decoded_size",
                            message=f"Unsupported decoded size {width}×{height}",
                        )
                    )
                    global_sequence += 1
                    continue
                ok, encoded = cv2.imencode(".png", image)
                if not ok:
                    issues.append(
                        CaptureImportIssue(
                            timeline_frame_index=timeline_index,
                            reason="png_encode_failed",
                            message="Capture frame could not be encoded as PNG",
                        )
                    )
                    global_sequence += 1
                    continue
                payload = encoded.tobytes()
                if len(payload) > MAX_IMAGE_FILE_BYTES:
                    issues.append(
                        CaptureImportIssue(
                            timeline_frame_index=timeline_index,
                            reason="encoded_size_limit",
                            message="Encoded Capture frame exceeds 512 MiB",
                        )
                    )
                    global_sequence += 1
                    continue
                content_sha256 = f"sha256:{hashlib.sha256(payload).hexdigest()}"
                if content_sha256 in seen_digests:
                    duplicate_count += 1
                    global_sequence += 1
                    continue
                seen_digests.add(content_sha256)
                digest_hex = content_sha256.removeprefix("sha256:")
                staged_path = staging_root / f"{digest_hex}.png"
                staged_path.write_bytes(payload)
                entry_id = f"capture-frame:{uuid4().hex}"
                planned.append(
                    PlannedCaptureFrame(
                        entry_id=entry_id,
                        staged_path=str(staged_path.resolve(strict=True)),
                        content_sha256=content_sha256,
                        size_bytes=len(payload),
                        width=width,
                        height=height,
                        original_name=(
                            f"timeline-frame-{timeline_index + 1:08d}.png"
                            if timeline_index is not None
                            else f"capture-frame-{global_sequence + 1:08d}.png"
                        ),
                        split_group_id=_source_split_group_id(
                            original_entry.source_frame_ref.asset_revision_id
                        ),
                        source_frame_ref=original_entry.source_frame_ref.to_dict(),
                        timeline_placement=(
                            original_entry.timeline_placement.to_dict()
                            if original_entry.timeline_placement is not None
                            else None
                        ),
                        timestamp_ns=packet.timestamp_ns,
                        duration_ns=packet.duration_ns,
                        timestamp_quality=packet.timestamp_quality.value,
                    )
                )
                global_sequence += 1
        finally:
            reader.close("dataset_import_finished")
    return tuple(planned), tuple(issues), duplicate_count


def _entry_batches(
    entries: tuple[TemporalInputEntry, ...],
) -> tuple[tuple[TemporalInputEntry, ...], ...]:
    batches: list[list[TemporalInputEntry]] = []
    for entry in entries:
        if not batches or (
            batches[-1][-1].source_frame_ref.asset_id != entry.source_frame_ref.asset_id
        ):
            batches.append([entry])
        else:
            batches[-1].append(entry)
    return tuple(tuple(batch) for batch in batches)


def _source_split_group_id(asset_revision_id: str) -> str:
    digest = hashlib.sha256(
        f"capture-asset-revision\0{asset_revision_id}".encode("utf-8")
    ).hexdigest()
    return f"source-group:{digest}"


def _existing_media_digests(
    database_path: str | Path,
    task_ref: str,
    digests: tuple[str, ...],
) -> frozenset[str]:
    if task_ref == CLASSIFICATION_TASK_REF:
        store_type = ClassificationDraftStore
    elif task_ref == DETECTION_TASK_REF:
        store_type = DetectionDraftStore
    elif task_ref == INSTANCE_SEGMENTATION_TASK_REF:
        store_type = SegmentationDraftStore
    else:
        raise CaptureDatasetImportError(f"Unsupported Learning task: {task_ref}")
    with store_type.open(database_path) as store:
        return store.existing_media_digests(digests)


def _normalize_ranges(
    ranges: Sequence[tuple[int, int]],
) -> tuple[tuple[int, int], ...]:
    normalized = []
    for value in ranges:
        if not isinstance(value, tuple) or len(value) != 2:
            raise TypeError("Capture ranges must contain (start, end) tuples")
        start, end = value
        if (
            isinstance(start, bool)
            or not isinstance(start, int)
            or isinstance(end, bool)
            or not isinstance(end, int)
            or start < 0
            or end < start
        ):
            raise ValueError("Capture ranges must satisfy 0 <= start <= end")
        normalized.append((start, end))
    if not normalized:
        raise ValueError("At least one Capture range is required")
    merged: list[tuple[int, int]] = []
    for start, end in sorted(normalized):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return tuple(merged)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "CAPTURE_DATASET_IMPORT_FORMAT",
    "CaptureDatasetImportError",
    "CaptureImportIssue",
    "CaptureImportPlan",
    "MaterializedCaptureImport",
    "PlannedCaptureFrame",
    "materialize_capture_import",
    "prepare_capture_import",
]
