"""Transactional filesystem store and query service for temporal CV runs."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import math
import os
import time
from dataclasses import asdict, dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.result_store.temporal_retention import (
    temporal_active_writers,
    temporal_store_lock,
)
from screen_selector.cv.temporal.contracts import TemporalObservation, TemporalRunIssue
from screen_selector.cv.temporal.output_schema import (
    TemporalEventInterval,
    TemporalOutputSchema,
    project_temporal_event_intervals,
)
from screen_selector.selector.persistence.artifact_refs import (
    compact_artifact_part,
    sanitize_artifact_part,
)


logger = logging.getLogger(__name__)


class StoredRunStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    CANCELLED = "cancelled"
    FAILED = "failed"


class FrameQueryStatus(str, Enum):
    OBSERVED = "observed"
    VALID_EMPTY = "valid_empty"
    NOT_ANALYZED = "not_analyzed"
    UNVISITED = "unvisited"
    GAP = "gap"
    ERROR = "error"


class RunFreshnessStatus(str, Enum):
    CURRENT = "current"
    STALE = "stale"
    ORPHANED = "orphaned"


TERMINAL_STATUSES = {
    StoredRunStatus.COMPLETED,
    StoredRunStatus.PARTIAL,
    StoredRunStatus.CANCELLED,
    StoredRunStatus.FAILED,
}

TRACK_INVENTORY_OUTPUT_KINDS = frozenset(
    {
        "track_observation",
        "track_mask_observation",
    }
)
TRACK_INVENTORY_SCHEMA_VERSION = 2
TRACK_INVENTORY_MAX_STATE_SPANS = 4096
RESULT_CATALOG_SCHEMA_VERSION = 2
RESULT_CATALOG_COMPATIBLE_SCHEMA_VERSIONS = frozenset({1, 2})
RESULT_CATALOG_MAX_PAGE_SIZE = 200


@dataclass(frozen=True, slots=True)
class RunCoverage:
    requested_count: int
    visited_count: int = 0
    succeeded_count: int = 0
    empty_count: int = 0
    gap_count: int = 0
    failed_count: int = 0
    first_sequence: int | None = None
    last_sequence: int | None = None


@dataclass(frozen=True, slots=True)
class TemporalRunRecord:
    run_id: str
    status: StoredRunStatus
    processor_id: str
    input_snapshot_id: str
    input_snapshot_hash: str
    config_hash: str
    coverage: RunCoverage
    next_chunk_sequence: int = 0
    issues: tuple[Mapping[str, Any], ...] = ()
    parameter_revision: int = 0
    stale: bool = False
    stale_reason: str = ""
    duration_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class TemporalTrackStateSpan:
    state: str
    first_sequence: int
    last_sequence: int
    observation_count: int


@dataclass(frozen=True, slots=True)
class TemporalTrackInventoryRecord:
    track_id: str
    output_kind: str
    first_sequence: int
    last_sequence: int
    observation_count: int
    lost_count: int
    keyframe_count: int
    last_state: str
    tracked_count: int = 0
    empty_count: int = 0
    confidence_count: int = 0
    mean_confidence: float | None = None
    minimum_confidence: float | None = None
    maximum_confidence: float | None = None
    state_spans: tuple[TemporalTrackStateSpan, ...] = ()
    lifecycle_truncated: bool = False


@dataclass(frozen=True, slots=True)
class TemporalTrackMaskPreview:
    run_id: str
    track_id: str
    sequence_number: int
    artifact_hash: str
    coverage_ratio: float
    width: int
    height: int
    mask_byte_count: int
    thumbnail_bytes: bytes = b""
    thumbnail_media_type: str = ""
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.run_id or "").strip() or not str(self.track_id or "").strip():
            raise ValueError("Mask preview run/track identity is required.")
        if self.sequence_number < 0:
            raise ValueError("Mask preview sequence_number is invalid.")
        if not _valid_sha256_digest(self.artifact_hash):
            raise ValueError("Mask preview artifact_hash is invalid.")
        if not 0.0 <= float(self.coverage_ratio) <= 1.0:
            raise ValueError("Mask preview coverage_ratio is invalid.")
        if self.width <= 0 or self.height <= 0 or self.mask_byte_count < 0:
            raise ValueError("Mask preview dimensions/byte count are invalid.")
        if len(self.thumbnail_bytes) > 256 * 1024:
            raise ValueError("Mask preview exceeds the fixed cell byte budget.")


@dataclass(frozen=True, slots=True)
class TemporalOutputChannelRecord:
    output_kind: str
    first_sequence: int
    last_sequence: int
    observation_count: int
    empty_count: int
    entity_count: int
    confidence_count: int = 0
    mean_confidence: float | None = None
    minimum_confidence: float | None = None
    maximum_confidence: float | None = None


@dataclass(frozen=True, slots=True)
class TemporalEntityInventoryRecord:
    entity_id: str
    output_kind: str
    first_sequence: int
    last_sequence: int
    observation_count: int
    tracked_count: int
    lost_count: int
    empty_count: int
    keyframe_count: int
    last_state: str
    entity_type: str = ""
    confidence_count: int = 0
    mean_confidence: float | None = None
    minimum_confidence: float | None = None
    maximum_confidence: float | None = None
    lifecycle_truncated: bool = False


@dataclass(frozen=True, slots=True)
class TemporalIssueInventoryRecord:
    code: str
    severity: str
    occurrence_count: int
    first_sequence: int | None
    last_sequence: int | None
    unscoped_count: int
    message_preview: str
    message_truncated: bool = False
    evidence_ref: str = ""


@dataclass(frozen=True, slots=True)
class TemporalOutputChannelPage:
    items: tuple[TemporalOutputChannelRecord, ...]
    next_cursor: str
    total_count: int


@dataclass(frozen=True, slots=True)
class TemporalEntityInventoryPage:
    items: tuple[TemporalEntityInventoryRecord, ...]
    next_cursor: str
    total_count: int


@dataclass(frozen=True, slots=True)
class TemporalIssueInventoryPage:
    items: tuple[TemporalIssueInventoryRecord, ...]
    next_cursor: str
    total_count: int


@dataclass(frozen=True, slots=True)
class FrameQueryResult:
    status: FrameQueryStatus
    observations: tuple[TemporalObservation, ...] = ()
    issue_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TimelineObservationProjection:
    timeline_frame_index: int
    sequence_number: int
    observations: tuple[TemporalObservation, ...]
    issue_codes: tuple[str, ...] = ()


class TemporalRunStoreError(RuntimeError):
    pass


class TemporalRunIndexUnavailableError(TemporalRunStoreError):
    """A committed run has no requested read-optimized index."""


def _optional_finite_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError
    normalized = float(value)
    if not math.isfinite(normalized):
        raise ValueError
    return normalized


def _payload_value(
    payload: Mapping[str, Any],
    path: str,
) -> tuple[object, bool]:
    current: object = payload
    for segment in str(path or "").split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return None, False
        current = current[segment]
    return current, True


def _valid_confidence_summary(record: Any) -> bool:
    values = (
        record.mean_confidence,
        record.minimum_confidence,
        record.maximum_confidence,
    )
    if record.confidence_count == 0:
        return all(value is None for value in values)
    return (
        all(value is not None and math.isfinite(value) for value in values)
        and record.minimum_confidence
        <= record.mean_confidence
        <= record.maximum_confidence
    )


def _mean_confidence(summary: Mapping[str, Any]) -> float | None:
    count = int(summary["confidence_count"])
    if not count:
        return None
    # Floating-point accumulation may put the mean just outside the observed
    # interval (for example, three 0.8 values). Preserve the index invariant.
    return min(
        float(summary["maximum_confidence"]),
        max(
            float(summary["minimum_confidence"]),
            float(summary["confidence_sum"]) / count,
        ),
    )


def _encode_result_catalog_cursor(
    *,
    run_id: str,
    section: str,
    ordinal: int,
    byte_offset: int,
    byte_size: int,
    schema_version: int,
) -> str:
    body = {
        "v": int(schema_version),
        "run_id": run_id,
        "section": section,
        "ordinal": int(ordinal),
        "byte_offset": int(byte_offset),
        "byte_size": int(byte_size),
    }
    canonical = json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    payload = {
        **body,
        "checksum": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }
    return base64.urlsafe_b64encode(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).decode("ascii")


def _decode_result_catalog_cursor(
    cursor: str,
    *,
    run_id: str,
    section: str,
    byte_size: int,
    default_byte_offset: int,
    schema_version: int,
) -> tuple[int, int]:
    normalized = str(cursor or "").strip()
    if not normalized:
        return 0, int(default_byte_offset)
    try:
        payload = json.loads(
            base64.urlsafe_b64decode(normalized.encode("ascii")).decode(
                "utf-8"
            )
        )
        if not isinstance(payload, Mapping):
            raise TypeError
        body = {
            "v": payload["v"],
            "run_id": payload["run_id"],
            "section": payload["section"],
            "ordinal": payload["ordinal"],
            "byte_offset": payload["byte_offset"],
            "byte_size": payload["byte_size"],
        }
        canonical = json.dumps(
            body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if str(payload.get("checksum") or "") != expected:
            raise ValueError
        if (
            int(body["v"]) != int(schema_version)
            or str(body["run_id"]) != run_id
            or str(body["section"]) != section
            or int(body["byte_size"]) != byte_size
            or isinstance(body["ordinal"], bool)
            or isinstance(body["byte_offset"], bool)
        ):
            raise ValueError
        return int(body["ordinal"]), int(body["byte_offset"])
    except (
        UnicodeEncodeError,
        UnicodeDecodeError,
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
        binascii.Error,
    ) as exc:
        raise TemporalRunStoreError(
            f"Invalid result catalog cursor for run {run_id!r}."
        ) from exc


def _new_run_dir_name(run_id: str) -> str:
    return compact_artifact_part(
        sanitize_artifact_part(str(run_id or "run"), fallback="run"),
        max_length=48,
    )


def _within_directory(candidate: Path, directory: Path) -> bool:
    try:
        candidate.resolve().relative_to(directory.resolve())
    except ValueError:
        return False
    return True


def _resolve_run_dir(root: Path, run_id: str) -> Path | None:
    """Resolve a run using the manifest, compact layout, then legacy layout."""
    runs_root = root / "runs"
    manifest_path = root / "temporal_run_manifest.json"
    if manifest_path.is_file():
        try:
            payload = _read_json(manifest_path)
        except (OSError, ValueError, TypeError):
            payload = {}
        refs = payload.get("run_refs") or () if isinstance(payload, Mapping) else ()
        for item in refs:
            if not isinstance(item, Mapping) or str(item.get("run_id") or "") != str(run_id):
                continue
            record_ref = Path(str(item.get("record") or ""))
            if record_ref.is_absolute():
                continue
            candidate = root / record_ref
            if _within_directory(candidate, runs_root) and candidate.name == "run_record.json":
                resolved = candidate.parent
                if candidate.is_file():
                    return resolved

    compact = runs_root / _new_run_dir_name(run_id)
    if _within_directory(compact, runs_root) and (compact / "run_record.json").is_file():
        return compact

    # Read compatibility for stores created before the compact layout. New
    # writes never use this unbounded component.
    legacy = runs_root / str(run_id)
    if _within_directory(legacy, runs_root) and (legacy / "run_record.json").is_file():
        return legacy
    return None


class TemporalRunStoreService:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._lock = temporal_store_lock(self.root)
        self._active_writers = temporal_active_writers(self.root)

    def create_writer(
        self,
        *,
        run_id: str,
        processor_id: str,
        input_snapshot_id: str,
        input_snapshot_hash: str,
        config_hash: str,
        requested_count: int,
        input_snapshot: Mapping[str, Any] | None = None,
        config_snapshot: Mapping[str, Any] | None = None,
        provenance: Mapping[str, Any] | None = None,
        parameter_revision: int = 0,
    ) -> "TemporalRunWriter":
        with self._lock:
            if run_id in self._active_writers:
                raise TemporalRunStoreError(f"Run writer conflict: {run_id}")
            run_dir = self.root / "runs" / _new_run_dir_name(run_id)
            if _resolve_run_dir(self.root, run_id) is not None:
                raise TemporalRunStoreError(f"Run already exists: {run_id}")
            record = TemporalRunRecord(
                run_id=run_id,
                status=StoredRunStatus.CREATED,
                processor_id=processor_id,
                input_snapshot_id=input_snapshot_id,
                input_snapshot_hash=input_snapshot_hash,
                config_hash=config_hash,
                coverage=RunCoverage(requested_count=requested_count),
                parameter_revision=int(parameter_revision),
            )
            run_dir.mkdir(parents=True)
            try:
                _write_json_atomic(run_dir / "run_record.json", _record_to_dict(record))
                provenance_payload = dict(provenance or {})
                snapshots = {
                    "input_snapshot.json": dict(input_snapshot or {}),
                    "config_snapshot.json": dict(config_snapshot or {}),
                    "provenance.json": provenance_payload,
                }
                for name, payload in snapshots.items():
                    path = run_dir / name
                    _write_json_atomic(path, payload)
                    if _read_json(path) != json.loads(
                        json.dumps(payload, ensure_ascii=False, sort_keys=True)
                    ):
                        raise TemporalRunStoreError(
                            f"Temporal snapshot strict read-back mismatch: {name}"
                        )
                self._register_run_ref(record, run_dir)
            except Exception:
                for child in run_dir.glob("*"):
                    child.unlink(missing_ok=True)
                run_dir.rmdir()
                raise
            self._active_writers.add(run_id)
            return TemporalRunWriter(
                self,
                run_dir,
                record,
                provenance=provenance_payload,
            )

    def query_service(self) -> "TemporalRunQueryService":
        return TemporalRunQueryService(self.root)

    def mark_stale(self, run_id: str, reason: str) -> TemporalRunRecord:
        normalized_reason = str(reason or "").strip()
        if not normalized_reason:
            raise ValueError("A stale reason is required.")
        with self._lock:
            run_dir = _resolve_run_dir(self.root, str(run_id))
            if run_dir is None:
                raise LookupError(f"Temporal CV run not found: {run_id}")
            path = run_dir / "run_record.json"
            record = _record_from_dict(_read_json(path))
            updated = replace(record, stale=True, stale_reason=normalized_reason)
            _write_json_atomic(path, _record_to_dict(updated))
            return updated

    def recover_interrupted_runs(self) -> tuple[str, ...]:
        recovered: list[str] = []
        for path in (self.root / "runs").glob("*/run_record.json"):
            record = _record_from_dict(_read_json(path))
            if record.status not in {StoredRunStatus.CREATED, StoredRunStatus.RUNNING}:
                continue
            status = (
                StoredRunStatus.PARTIAL
                if record.coverage.succeeded_count or record.coverage.empty_count
                else StoredRunStatus.FAILED
            )
            issue = {
                "code": "run_recovered_after_crash",
                "message": "Run had no active owner during startup recovery.",
            }
            recovered_record = replace(record, status=status, issues=(*record.issues, issue))
            _write_json_atomic(path, _record_to_dict(recovered_record))
            recovered.append(record.run_id)
        return tuple(recovered)

    def _register_run_ref(self, record: TemporalRunRecord, run_dir: Path) -> None:
        manifest_path = self.root / "temporal_run_manifest.json"
        payload = _read_json(manifest_path) if manifest_path.exists() else {"schema_version": 1, "run_refs": []}
        refs = list(payload.get("run_refs") or [])
        if any(item.get("run_id") == record.run_id for item in refs):
            raise TemporalRunStoreError(f"Duplicate run manifest ref: {record.run_id}")
        record_ref = run_dir.relative_to(self.root).as_posix() + "/run_record.json"
        refs.append({"run_id": record.run_id, "record": record_ref})
        payload["run_refs"] = refs
        _write_json_atomic(manifest_path, payload)

    def _release(self, run_id: str) -> None:
        with self._lock:
            self._active_writers.discard(run_id)


class TemporalRunWriter:
    def __init__(
        self,
        service: TemporalRunStoreService,
        run_dir: Path,
        record: TemporalRunRecord,
        *,
        provenance: Mapping[str, Any] | None = None,
    ) -> None:
        self._service = service
        self._run_dir = run_dir
        self._record = record
        self._closed = False
        self._successful_sequences: set[int] = set()
        self._empty_sequences: set[int] = set()
        self._track_inventory: dict[tuple[str, str], dict[str, Any]] = {}
        self._entity_inventory: dict[tuple[str, str], dict[str, Any]] = {}
        self._output_inventory: dict[str, dict[str, Any]] = {}
        self._frame_index_chunks: list[dict[str, Any]] = []
        self._event_schemas = self._event_output_schemas(
            provenance or {}
        )

    @staticmethod
    def _event_output_schemas(
        provenance: Mapping[str, Any],
    ) -> dict[str, TemporalOutputSchema]:
        schemas: dict[str, TemporalOutputSchema] = {}
        for raw_schema in tuple(provenance.get("output_schemas") or ()):
            if not isinstance(raw_schema, Mapping):
                raise TemporalRunStoreError(
                    "Temporal output schema provenance is invalid."
                )
            try:
                schema = TemporalOutputSchema.from_mapping(raw_schema)
            except (TypeError, ValueError) as exc:
                raise TemporalRunStoreError(
                    "Temporal output schema provenance is invalid."
                ) from exc
            if schema.event is None:
                continue
            if schema.output_kind in schemas:
                raise TemporalRunStoreError(
                    "Temporal event output schema is ambiguous."
                )
            schemas[schema.output_kind] = schema
        return schemas

    @property
    def record(self) -> TemporalRunRecord:
        return self._record

    def start(self) -> None:
        self._transition(StoredRunStatus.RUNNING)

    def write_observation_artifact(self, data: bytes, *, media_type: str, file_ext: str) -> dict:
        """Publish a bounded immutable raster before exposing its observation."""
        if self._closed or self._record.status is not StoredRunStatus.RUNNING:
            raise TemporalRunStoreError("Observation artifacts require a running writer")
        if type(data) is not bytes or not 0 < len(data) <= 64 * 1024 * 1024:
            raise TemporalRunStoreError("Observation artifact byte budget exceeded")
        if (media_type, file_ext) != ("image/png", "png"):
            raise TemporalRunStoreError("Unsupported temporal raster encoding")
        from project_core.storage import ArtifactStore
        digest = hashlib.sha256(data).hexdigest()
        ref = f"artifacts/{digest}.png"
        store = ArtifactStore(self._run_dir)
        if store.has_artifact(ref):
            existing = store.read_bytes(ref, max_bytes=len(data))
            if hashlib.sha256(existing).hexdigest() != digest:
                raise TemporalRunStoreError("Temporal raster artifact integrity mismatch")
        else:
            store.write_bytes(ref, data, media_type=media_type, file_ext=file_ext,
                              producer="cv.temporal.sequence_model")
        return {"artifact_ref": ref, "digest": "sha256:" + digest, "size_bytes": len(data)}

    def write_runtime_receipt(self, receipt: Mapping[str, Any]) -> None:
        """Observed worker identity, separate from the planned replay contract."""
        self._require_running()
        from project_core.storage import ArtifactStore
        encoded = json.dumps(dict(receipt), ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
        if len(encoded) > 1024 * 1024:
            raise TemporalRunStoreError("Runtime receipt exceeds its byte budget")
        ArtifactStore(self._run_dir).write_bytes("runtime_receipt.json", encoded,
            media_type="application/json", producer="cv.temporal.runtime")

    def append_observations(
        self,
        observations: Iterable[TemporalObservation],
        *,
        visited_count: int,
        gap_count: int = 0,
        failed_count: int = 0,
    ) -> None:
        self._require_running()
        batch = tuple(observations)
        sequence = self._record.next_chunk_sequence
        chunk_path = self._run_dir / "chunks" / f"observations_{sequence:06d}.jsonl"
        serialized = tuple(_observation_to_dict(item) for item in batch)
        lines = "".join(
            json.dumps(item, ensure_ascii=False) + "\n"
            for item in serialized
        )
        _write_text_atomic(chunk_path, lines)
        index_name = f"frame_locations_{sequence:06d}.jsonl"
        index_path = self._run_dir / "indexes" / index_name
        index_lines = "".join(
            json.dumps(
                {
                    "sequence_number": item.sequence_number,
                    "source_frame_ref": item.source_frame_ref.to_dict(),
                    "line_index": line_index,
                },
                ensure_ascii=False,
            )
            + "\n"
            for line_index, item in enumerate(batch)
        )
        _write_text_atomic(index_path, index_lines)
        self._frame_index_chunks.append(
            {
                "file": f"indexes/{index_name}",
                "chunk_sequence": sequence,
                "entry_count": len(batch),
                "min_sequence": (
                    min(item.sequence_number for item in batch)
                    if batch
                    else None
                ),
                "max_sequence": (
                    max(item.sequence_number for item in batch)
                    if batch
                    else None
                ),
            }
        )
        sequences = [item.sequence_number for item in batch]
        for item in batch:
            self._index_output_observation(item)
            self._index_entity_observation(item)
            self._index_track_observation(item)
            if item.pending:
                continue
            if item.empty:
                if item.sequence_number not in self._successful_sequences:
                    self._empty_sequences.add(item.sequence_number)
            else:
                self._successful_sequences.add(item.sequence_number)
                self._empty_sequences.discard(item.sequence_number)
        old = self._record.coverage
        coverage = RunCoverage(
            requested_count=old.requested_count,
            visited_count=visited_count,
            succeeded_count=len(self._successful_sequences),
            empty_count=len(self._empty_sequences),
            gap_count=old.gap_count + gap_count,
            failed_count=old.failed_count + failed_count,
            first_sequence=old.first_sequence if old.first_sequence is not None else (min(sequences) if sequences else None),
            last_sequence=max(sequences) if sequences else old.last_sequence,
        )
        self._record = replace(self._record, coverage=coverage, next_chunk_sequence=sequence + 1)
        self._commit_record()

    def finish(
        self,
        status: StoredRunStatus,
        issues: Iterable[TemporalRunIssue] = (),
        *,
        duration_ms: float = 0.0,
    ) -> None:
        if status not in TERMINAL_STATUSES:
            raise TemporalRunStoreError(f"Invalid terminal run status: {status.value}")
        self._require_running()
        issue_payloads = tuple(asdict(issue) for issue in issues)
        self._write_frame_index()
        self._write_track_inventory()
        self._write_result_catalog(issue_payloads)
        self._record = replace(
            self._record, status=status, issues=issue_payloads,
            duration_ms=max(0.0, float(duration_ms)),
        )
        self._commit_record()
        _write_json_atomic(
            self._run_dir / "commit.json",
            {
                "run_id": self._record.run_id,
                "status": status.value,
                "chunk_count": self._record.next_chunk_sequence,
                "indexes": {
                    "frame_locations": 1,
                    "track_inventory": TRACK_INVENTORY_SCHEMA_VERSION,
                    "result_catalog": RESULT_CATALOG_SCHEMA_VERSION,
                },
            },
        )

    def checkpoint_counts(
        self,
        *,
        visited_count: int,
        gap_count: int,
        failed_count: int,
        requested_count: int | None = None,
    ) -> None:
        self._require_running()
        old = self._record.coverage
        self._record = replace(
            self._record,
            coverage=replace(
                old,
                requested_count=(
                    max(old.requested_count, int(requested_count))
                    if requested_count is not None
                    else old.requested_count
                ),
                visited_count=max(old.visited_count, int(visited_count)),
                gap_count=max(old.gap_count, int(gap_count)),
                failed_count=max(old.failed_count, int(failed_count)),
            ),
        )
        self._commit_record()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._service._release(self._record.run_id)

    def _transition(self, target: StoredRunStatus) -> None:
        if self._record.status is not StoredRunStatus.CREATED or target is not StoredRunStatus.RUNNING:
            raise TemporalRunStoreError(
                f"Invalid run transition: {self._record.status.value} -> {target.value}"
            )
        self._record = replace(self._record, status=target)
        self._commit_record()

    def _require_running(self) -> None:
        if self._closed:
            raise TemporalRunStoreError("Run writer is closed.")
        if self._record.status is not StoredRunStatus.RUNNING:
            raise TemporalRunStoreError(f"Run is not writable: {self._record.status.value}")

    def _commit_record(self) -> None:
        _write_json_atomic(self._run_dir / "run_record.json", _record_to_dict(self._record))

    def _index_output_observation(
        self,
        observation: TemporalObservation,
    ) -> None:
        output_kind = str(observation.output_kind or "").strip()
        if not output_kind:
            return
        summary = self._output_inventory.get(output_kind)
        if summary is None:
            summary = {
                "output_kind": output_kind,
                "first_sequence": observation.sequence_number,
                "last_sequence": observation.sequence_number,
                "observation_count": 0,
                "empty_count": 0,
                "confidence_sum": 0.0,
                "confidence_count": 0,
                "minimum_confidence": None,
                "maximum_confidence": None,
            }
            self._output_inventory[output_kind] = summary
        summary["first_sequence"] = min(
            int(summary["first_sequence"]),
            observation.sequence_number,
        )
        summary["last_sequence"] = max(
            int(summary["last_sequence"]),
            observation.sequence_number,
        )
        summary["observation_count"] = (
            int(summary["observation_count"]) + 1
        )
        if observation.empty:
            summary["empty_count"] = int(summary["empty_count"]) + 1
        confidence = observation.payload.get("confidence")
        if (
            not isinstance(confidence, bool)
            and isinstance(confidence, (int, float))
            and math.isfinite(float(confidence))
        ):
            normalized = float(confidence)
            summary["confidence_sum"] = (
                float(summary["confidence_sum"]) + normalized
            )
            summary["confidence_count"] = (
                int(summary["confidence_count"]) + 1
            )
            minimum = summary["minimum_confidence"]
            maximum = summary["maximum_confidence"]
            summary["minimum_confidence"] = (
                normalized
                if minimum is None
                else min(float(minimum), normalized)
            )
            summary["maximum_confidence"] = (
                normalized
                if maximum is None
                else max(float(maximum), normalized)
            )

    def _index_track_observation(self, observation: TemporalObservation) -> None:
        if observation.output_kind not in TRACK_INVENTORY_OUTPUT_KINDS:
            return
        track_id = str(observation.payload.get("track_id") or "").strip()
        if not track_id:
            return
        key = (observation.output_kind, track_id)
        summary = self._track_inventory.get(key)
        if summary is None:
            summary = {
                "track_id": track_id,
                "output_kind": observation.output_kind,
                "first_sequence": observation.sequence_number,
                "last_sequence": observation.sequence_number,
                "observation_count": 0,
                "tracked_count": 0,
                "lost_count": 0,
                "empty_count": 0,
                "keyframe_count": 0,
                "last_state_sequence": -1,
                "last_state": "",
                "confidence_sum": 0.0,
                "confidence_count": 0,
                "minimum_confidence": None,
                "maximum_confidence": None,
                "state_spans": [],
                "lifecycle_truncated": False,
            }
            self._track_inventory[key] = summary
        summary["first_sequence"] = min(
            int(summary["first_sequence"]),
            observation.sequence_number,
        )
        summary["last_sequence"] = max(
            int(summary["last_sequence"]),
            observation.sequence_number,
        )
        summary["observation_count"] = int(summary["observation_count"]) + 1
        state = str(observation.payload.get("state") or "").strip()
        if not state:
            state = "empty" if observation.empty else "unknown"
        self._index_track_state_span(
            summary,
            state=state,
            sequence_number=observation.sequence_number,
        )
        if observation.sequence_number >= int(summary["last_state_sequence"]):
            summary["last_state_sequence"] = observation.sequence_number
            summary["last_state"] = state
        if state == "tracked":
            summary["tracked_count"] = int(summary["tracked_count"]) + 1
        if state == "lost":
            summary["lost_count"] = int(summary["lost_count"]) + 1
        if observation.empty:
            summary["empty_count"] = int(summary["empty_count"]) + 1
        if bool(observation.payload.get("keyframe", False)):
            summary["keyframe_count"] = int(summary["keyframe_count"]) + 1
        confidence = observation.payload.get("confidence")
        if (
            not isinstance(confidence, bool)
            and isinstance(confidence, (int, float))
            and math.isfinite(float(confidence))
        ):
            normalized = float(confidence)
            summary["confidence_sum"] = (
                float(summary["confidence_sum"]) + normalized
            )
            summary["confidence_count"] = (
                int(summary["confidence_count"]) + 1
            )
            current_minimum = summary["minimum_confidence"]
            current_maximum = summary["maximum_confidence"]
            summary["minimum_confidence"] = (
                normalized
                if current_minimum is None
                else min(float(current_minimum), normalized)
            )
            summary["maximum_confidence"] = (
                normalized
                if current_maximum is None
                else max(float(current_maximum), normalized)
            )

    def _index_entity_observation(
        self,
        observation: TemporalObservation,
    ) -> None:
        output_kind = str(observation.output_kind or "").strip()
        if not output_kind:
            return
        event_schema = self._event_schemas.get(output_kind)
        entity_type = ""
        if event_schema is not None and event_schema.event is not None:
            contract = event_schema.event
            raw_id, has_id = _payload_value(
                observation.payload,
                contract.event_id_path,
            )
            raw_type, has_type = _payload_value(
                observation.payload,
                contract.event_type_path,
            )
            raw_state, has_state = _payload_value(
                observation.payload,
                contract.state_path,
            )
            if not (
                has_id
                and has_type
                and has_state
                and isinstance(raw_id, str)
                and isinstance(raw_type, str)
                and isinstance(raw_state, str)
            ):
                return
            state = str(raw_state).strip()
            if state == contract.inactive_state:
                return
            if state not in {
                contract.begin_state,
                contract.active_state,
                contract.end_state,
            }:
                return
            entity_id = str(raw_id).strip()
            entity_type = str(raw_type).strip()
        else:
            entity_id = ""
            for key in (
                "track_id",
                "entity_id",
                "object_id",
                "pose_id",
                "event_id",
            ):
                candidate = str(observation.payload.get(key) or "").strip()
                if candidate:
                    entity_id = candidate
                    break
            raw_entity_type = observation.payload.get("entity_type")
            if isinstance(raw_entity_type, str):
                entity_type = raw_entity_type.strip()
                if len(entity_type) > 256:
                    raise TemporalRunStoreError(
                        "Temporal entity type exceeds its bounded contract."
                    )
        if not entity_id:
            return
        key = (output_kind, entity_id)
        summary = self._entity_inventory.get(key)
        if summary is None:
            summary = {
                "track_id": entity_id,
                "entity_type": "",
                "output_kind": output_kind,
                "first_sequence": observation.sequence_number,
                "last_sequence": observation.sequence_number,
                "observation_count": 0,
                "tracked_count": 0,
                "lost_count": 0,
                "empty_count": 0,
                "keyframe_count": 0,
                "last_state_sequence": -1,
                "last_state": "",
                "confidence_sum": 0.0,
                "confidence_count": 0,
                "minimum_confidence": None,
                "maximum_confidence": None,
                "state_spans": [],
                "lifecycle_truncated": False,
            }
            self._entity_inventory[key] = summary
        current_entity_type = str(summary["entity_type"] or "").strip()
        if (
            entity_type
            and current_entity_type
            and entity_type != current_entity_type
        ):
            raise TemporalRunStoreError(
                "Temporal entity type changed for "
                f"{output_kind!r}/{entity_id!r}."
            )
        if entity_type and not current_entity_type:
            summary["entity_type"] = entity_type
        summary["first_sequence"] = min(
            int(summary["first_sequence"]),
            observation.sequence_number,
        )
        summary["last_sequence"] = max(
            int(summary["last_sequence"]),
            observation.sequence_number,
        )
        summary["observation_count"] = (
            int(summary["observation_count"]) + 1
        )
        state = str(observation.payload.get("state") or "").strip()
        if not state:
            state = "empty" if observation.empty else "unknown"
        self._index_track_state_span(
            summary,
            state=state,
            sequence_number=observation.sequence_number,
        )
        if observation.sequence_number >= int(summary["last_state_sequence"]):
            summary["last_state_sequence"] = observation.sequence_number
            summary["last_state"] = state
        if state == "tracked":
            summary["tracked_count"] = int(summary["tracked_count"]) + 1
        if state == "lost":
            summary["lost_count"] = int(summary["lost_count"]) + 1
        if observation.empty:
            summary["empty_count"] = int(summary["empty_count"]) + 1
        if bool(observation.payload.get("keyframe", False)):
            summary["keyframe_count"] = int(summary["keyframe_count"]) + 1
        confidence = observation.payload.get("confidence")
        if (
            not isinstance(confidence, bool)
            and isinstance(confidence, (int, float))
            and math.isfinite(float(confidence))
        ):
            normalized = float(confidence)
            summary["confidence_sum"] = (
                float(summary["confidence_sum"]) + normalized
            )
            summary["confidence_count"] = (
                int(summary["confidence_count"]) + 1
            )
            minimum = summary["minimum_confidence"]
            maximum = summary["maximum_confidence"]
            summary["minimum_confidence"] = (
                normalized
                if minimum is None
                else min(float(minimum), normalized)
            )
            summary["maximum_confidence"] = (
                normalized
                if maximum is None
                else max(float(maximum), normalized)
            )

    @staticmethod
    def _index_track_state_span(
        summary: dict[str, Any],
        *,
        state: str,
        sequence_number: int,
    ) -> None:
        """Insert one state sample into a bounded chronological span list."""

        spans = summary["state_spans"]
        sequence = int(sequence_number)
        for index, span in enumerate(spans):
            first = int(span["first_sequence"])
            last = int(span["last_sequence"])
            if first <= sequence <= last:
                if str(span["state"]) == state:
                    span["observation_count"] = (
                        int(span["observation_count"]) + 1
                    )
                else:
                    summary["lifecycle_truncated"] = True
                return
            if sequence < first:
                insert_at = index
                break
        else:
            insert_at = len(spans)

        previous = spans[insert_at - 1] if insert_at > 0 else None
        following = spans[insert_at] if insert_at < len(spans) else None
        joins_previous = bool(
            previous is not None
            and str(previous["state"]) == state
            and int(previous["last_sequence"]) + 1 == sequence
        )
        joins_following = bool(
            following is not None
            and str(following["state"]) == state
            and sequence + 1 == int(following["first_sequence"])
        )
        if joins_previous and joins_following:
            previous["last_sequence"] = int(following["last_sequence"])
            previous["observation_count"] = (
                int(previous["observation_count"])
                + 1
                + int(following["observation_count"])
            )
            del spans[insert_at]
            return
        if joins_previous:
            previous["last_sequence"] = sequence
            previous["observation_count"] = (
                int(previous["observation_count"]) + 1
            )
            return
        if joins_following:
            following["first_sequence"] = sequence
            following["observation_count"] = (
                int(following["observation_count"]) + 1
            )
            return
        if len(spans) >= TRACK_INVENTORY_MAX_STATE_SPANS:
            summary["lifecycle_truncated"] = True
            return
        spans.insert(
            insert_at,
            {
                "state": state,
                "first_sequence": sequence,
                "last_sequence": sequence,
                "observation_count": 1,
            },
        )

    def _write_track_inventory(self) -> None:
        records = []
        for key in sorted(self._track_inventory):
            summary = self._track_inventory[key]
            confidence_count = int(summary["confidence_count"])
            records.append(
                {
                    "track_id": summary["track_id"],
                    "output_kind": summary["output_kind"],
                    "first_sequence": int(summary["first_sequence"]),
                    "last_sequence": int(summary["last_sequence"]),
                    "observation_count": int(summary["observation_count"]),
                    "tracked_count": int(summary["tracked_count"]),
                    "lost_count": int(summary["lost_count"]),
                    "empty_count": int(summary["empty_count"]),
                    "keyframe_count": int(summary["keyframe_count"]),
                    "confidence_count": confidence_count,
                    "last_state": str(summary["last_state"]),
                    "mean_confidence": _mean_confidence(summary),
                    "minimum_confidence": summary["minimum_confidence"],
                    "maximum_confidence": summary["maximum_confidence"],
                    "state_spans": tuple(
                        {
                            "state": str(span["state"]),
                            "first_sequence": int(span["first_sequence"]),
                            "last_sequence": int(span["last_sequence"]),
                            "observation_count": int(
                                span["observation_count"]
                            ),
                        }
                        for span in summary["state_spans"]
                    ),
                    "lifecycle_truncated": bool(
                        summary["lifecycle_truncated"]
                    ),
                }
            )
        _write_json_atomic(
            self._run_dir / "indexes" / "track_inventory.json",
            {
                "schema_version": TRACK_INVENTORY_SCHEMA_VERSION,
                "run_id": self._record.run_id,
                "tracks": records,
            },
        )

    def _write_result_catalog(
        self,
        issues: tuple[Mapping[str, Any], ...],
    ) -> None:
        entity_count_by_output: dict[str, int] = {}
        for output_kind, _entity_id in self._entity_inventory:
            entity_count_by_output[output_kind] = (
                entity_count_by_output.get(output_kind, 0) + 1
            )

        output_records = []
        for output_kind in sorted(self._output_inventory):
            summary = self._output_inventory[output_kind]
            confidence_count = int(summary["confidence_count"])
            output_records.append(
                {
                    "record_type": "output",
                    "output_kind": output_kind,
                    "first_sequence": int(summary["first_sequence"]),
                    "last_sequence": int(summary["last_sequence"]),
                    "observation_count": int(
                        summary["observation_count"]
                    ),
                    "empty_count": int(summary["empty_count"]),
                    "entity_count": entity_count_by_output.get(
                        output_kind,
                        0,
                    ),
                    "confidence_count": confidence_count,
                    "mean_confidence": _mean_confidence(summary),
                    "minimum_confidence": summary["minimum_confidence"],
                    "maximum_confidence": summary["maximum_confidence"],
                }
            )

        entity_records = []
        for key in sorted(self._entity_inventory):
            summary = self._entity_inventory[key]
            confidence_count = int(summary["confidence_count"])
            entity_records.append(
                {
                    "record_type": "entity",
                    "entity_id": str(summary["track_id"]),
                    "entity_type": str(summary["entity_type"]),
                    "output_kind": str(summary["output_kind"]),
                    "first_sequence": int(summary["first_sequence"]),
                    "last_sequence": int(summary["last_sequence"]),
                    "observation_count": int(
                        summary["observation_count"]
                    ),
                    "tracked_count": int(summary["tracked_count"]),
                    "lost_count": int(summary["lost_count"]),
                    "empty_count": int(summary["empty_count"]),
                    "keyframe_count": int(summary["keyframe_count"]),
                    "last_state": str(summary["last_state"]),
                    "confidence_count": confidence_count,
                    "mean_confidence": _mean_confidence(summary),
                    "minimum_confidence": summary["minimum_confidence"],
                    "maximum_confidence": summary["maximum_confidence"],
                    "lifecycle_truncated": bool(
                        summary["lifecycle_truncated"]
                    ),
                }
            )

        issue_summaries: dict[str, dict[str, Any]] = {}
        for issue in issues:
            code = str(issue.get("code") or "").strip() or "unknown_issue"
            severity = (
                str(issue.get("severity") or "unknown").strip().lower()
                or "unknown"
            )
            summary_key = f"{severity}\0{code}"
            summary = issue_summaries.get(summary_key)
            if summary is None:
                summary = {
                    "record_type": "issue",
                    "code": code,
                    "severity": severity,
                    "occurrence_count": 0,
                    "first_sequence": None,
                    "last_sequence": None,
                    "unscoped_count": 0,
                    "message_preview": "",
                    "message_truncated": False,
                    "evidence_ref": str(
                        issue.get("evidence_ref") or ""
                    ).strip(),
                }
                issue_summaries[summary_key] = summary
            summary["occurrence_count"] = (
                int(summary["occurrence_count"]) + 1
            )
            sequence_value = issue.get("sequence_number")
            if sequence_value is None:
                summary["unscoped_count"] = (
                    int(summary["unscoped_count"]) + 1
                )
            else:
                try:
                    sequence_number = int(sequence_value)
                except (TypeError, ValueError, OverflowError):
                    summary["unscoped_count"] = (
                        int(summary["unscoped_count"]) + 1
                    )
                else:
                    if sequence_number < 0:
                        summary["unscoped_count"] = (
                            int(summary["unscoped_count"]) + 1
                        )
                    else:
                        first = summary["first_sequence"]
                        last = summary["last_sequence"]
                        summary["first_sequence"] = (
                            sequence_number
                            if first is None
                            else min(int(first), sequence_number)
                        )
                        summary["last_sequence"] = (
                            sequence_number
                            if last is None
                            else max(int(last), sequence_number)
                        )
            message = str(issue.get("message") or "")
            if not summary["message_preview"] and message:
                summary["message_preview"] = message[:256]
            if len(message) > 256:
                summary["message_truncated"] = True
        issue_records = [
            issue_summaries[key]
            for key in sorted(
                issue_summaries,
                key=lambda item: tuple(item.split("\0", 1)),
            )
        ]

        lines: list[str] = []
        sections: dict[str, dict[str, int]] = {}
        byte_offset = 0
        issue_partitions: dict[str, dict[str, int]] = {}
        for section_name, records in (
            ("outputs", output_records),
            ("entities", entity_records),
            ("issues", issue_records),
        ):
            section_offset = byte_offset
            records_to_write = list(records)
            partition_items = []
            if section_name == "issues":
                partition_items = [
                    (
                        severity,
                        tuple(
                            item
                            for item in records_to_write
                            if str(item.get("severity") or "") == severity
                        ),
                    )
                    for severity in sorted(
                        {
                            str(item.get("severity") or "")
                            for item in records_to_write
                        }
                    )
                ]
            if partition_items:
                records_to_write = []
                for severity, partition_records in partition_items:
                    partition_offset = byte_offset
                    records_to_write.extend(partition_records)
                    for item in partition_records:
                        line = (
                            json.dumps(
                                item,
                                ensure_ascii=False,
                                sort_keys=True,
                                separators=(",", ":"),
                            )
                            + "\n"
                        )
                        lines.append(line)
                        byte_offset += len(line.encode("utf-8"))
                    issue_partitions[severity] = {
                        "byte_offset": partition_offset,
                        "end_offset": byte_offset,
                        "count": len(partition_records),
                    }
            else:
                for item in records_to_write:
                    line = (
                        json.dumps(
                            item,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        )
                        + "\n"
                    )
                    lines.append(line)
                    byte_offset += len(line.encode("utf-8"))
            sections[section_name] = {
                "byte_offset": section_offset,
                "end_offset": byte_offset,
                "count": len(records),
            }

        file_name = "result_catalog.jsonl"
        _write_text_atomic(
            self._run_dir / "indexes" / file_name,
            "".join(lines),
        )
        _write_json_atomic(
            self._run_dir / "indexes" / "result_catalog.json",
            {
                "schema_version": RESULT_CATALOG_SCHEMA_VERSION,
                "run_id": self._record.run_id,
                "file": f"indexes/{file_name}",
                "byte_size": byte_offset,
                "sections": sections,
                "issue_partitions": issue_partitions,
            },
        )

    def _write_frame_index(self) -> None:
        _write_json_atomic(
            self._run_dir / "indexes" / "frame_index.json",
            {
                "schema_version": 1,
                "run_id": self._record.run_id,
                "chunks": tuple(self._frame_index_chunks),
            },
        )


@dataclass(frozen=True, slots=True)
class TemporalTrackBox:
    track_id: str
    source_frame_ref: SourceFrameRef
    bbox: tuple[float, float, float, float]


@dataclass(slots=True)
class _RunLookup:
    directory: Path
    revision: tuple | None
    project_ref: str
    project_generation: int | None
    sequences: dict[SourceFrameRef, list[int]]
    tracks: tuple[tuple, tuple[TemporalTrackBox, ...]] | None = None


def _file_revision(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


class TemporalRunQueryService:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._lookup: _RunLookup | None = None

    def _run_dir(self, run_id: str) -> Path:
        run_dir = _resolve_run_dir(self.root, run_id)
        if run_dir is None:
            raise LookupError(f"Temporal CV run not found: {run_id}")
        return run_dir

    def get_run(self, run_id: str) -> TemporalRunRecord:
        path = self._run_dir(run_id) / "run_record.json"
        if not path.is_file():
            raise LookupError(f"Temporal CV run not found: {run_id}")
        return _record_from_dict(_read_json(path))

    def get_run_config(self, run_id: str) -> Mapping[str, Any]:
        self.get_run(run_id)
        return _read_json(self._run_dir(run_id) / "config_snapshot.json")

    def get_run_provenance(self, run_id: str) -> Mapping[str, Any]:
        self.get_run(run_id)
        return _read_json(self._run_dir(run_id) / "provenance.json")

    def get_run_runtime_receipt(self, run_id: str) -> Mapping[str, Any]:
        self.get_run(run_id)
        path = self._run_dir(run_id) / "runtime_receipt.json"
        return _read_json(path) if path.is_file() else {}

    def get_run_input_snapshot(self, run_id: str) -> Mapping[str, Any]:
        self.get_run(run_id)
        return _read_json(self._run_dir(run_id) / "input_snapshot.json")

    def _run_lookup(self, run_id: str) -> _RunLookup:
        """Keep only one completed input index, never the source JSON or observations."""
        directory = self._run_dir(run_id)
        snapshot_path = directory / "input_snapshot.json"
        commit_path = directory / "commit.json"
        revision = None
        if commit_path.is_file():
            revision = (
                run_id, directory, _file_revision(directory / "run_record.json"),
                _file_revision(commit_path), _file_revision(snapshot_path),
            )
            cached = self._lookup
            if cached is not None and cached.revision == revision:
                return cached
            if self.get_run(run_id).status != StoredRunStatus.COMPLETED:
                revision = None
        snapshot = _read_json(snapshot_path)
        sequences: dict[SourceFrameRef, list[int]] = {}
        for entry in snapshot.get("entries") or ():
            if not isinstance(entry, Mapping):
                continue
            raw_ref = entry.get("source_frame_ref")
            if isinstance(raw_ref, Mapping):
                sequence = int(entry.get("sequence_number", -1))
                if sequence >= 0:
                    sequences.setdefault(SourceFrameRef.from_dict(raw_ref), []).append(sequence)
        lookup = _RunLookup(
            directory, revision, str(snapshot.get("project_ref") or ""),
            snapshot.get("project_generation"), sequences,
        )
        self._lookup = lookup if revision is not None else None
        return lookup

    def get_run_input_binding(self, run_id: str) -> Mapping[str, Any]:
        lookup = self._run_lookup(run_id)
        return {
            "project_ref": lookup.project_ref,
            "project_generation": lookup.project_generation,
        }

    def validate_terminal_commit(
        self,
        run_id: str,
        *,
        required_indexes: Iterable[str] = (),
    ) -> Mapping[str, Any]:
        """Validate the terminal publication marker for an immutable run."""

        record = self.get_run(run_id)
        run_dir = self._run_dir(run_id)
        commit_path = run_dir / "commit.json"
        if record.status not in TERMINAL_STATUSES or not commit_path.is_file():
            raise TemporalRunIndexUnavailableError(
                f"Temporal run {run_id!r} is not committed."
            )
        commit = _read_json(commit_path)
        if not isinstance(commit, Mapping):
            raise TemporalRunStoreError(
                f"Invalid terminal commit for run {run_id!r}."
            )
        try:
            chunk_count = int(commit["chunk_count"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid terminal commit for run {run_id!r}."
            ) from exc
        if (
            str(commit.get("run_id") or "") != run_id
            or str(commit.get("status") or "") != record.status.value
            or chunk_count < 0
            or chunk_count != record.next_chunk_sequence
        ):
            raise TemporalRunStoreError(
                f"Terminal commit identity mismatch for run {run_id!r}."
            )
        indexes = commit.get("indexes")
        if not isinstance(indexes, Mapping):
            raise TemporalRunStoreError(
                f"Invalid terminal commit indexes for run {run_id!r}."
            )
        normalized_required = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in tuple(required_indexes or ())
                if str(item or "").strip()
            )
        )
        if any(name not in indexes for name in normalized_required):
            raise TemporalRunIndexUnavailableError(
                f"Required terminal index is unavailable for run {run_id!r}."
            )
        return commit

    def list_runs(self) -> tuple[TemporalRunRecord, ...]:
        manifest = self.root / "temporal_run_manifest.json"
        if not manifest.is_file():
            return ()
        records = []
        for item in _read_json(manifest).get("run_refs") or ():
            run_id = str(item.get("run_id") or "") if isinstance(item, Mapping) else ""
            if run_id:
                records.append(self.get_run(run_id))
        return tuple(records)

    def query_track_inventory(
        self,
        run_id: str,
    ) -> tuple[TemporalTrackInventoryRecord, ...]:
        record = self.get_run(run_id)
        run_dir = self._run_dir(run_id)
        commit = self.validate_terminal_commit(
            run_id,
            required_indexes=("track_inventory",),
        )
        committed_indexes = commit.get("indexes")
        assert isinstance(committed_indexes, Mapping)
        try:
            committed_schema_version = int(
                committed_indexes["track_inventory"]
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid track inventory commit for run {run_id!r}."
            ) from exc
        if committed_schema_version not in {
            1,
            TRACK_INVENTORY_SCHEMA_VERSION,
        }:
            raise TemporalRunStoreError(
                f"Unsupported track inventory commit for run {run_id!r}."
            )
        path = run_dir / "indexes" / "track_inventory.json"
        if not path.is_file():
            raise TemporalRunIndexUnavailableError(
                f"Track inventory index is unavailable for run {run_id!r}."
            )
        payload = _read_json(path)
        try:
            schema_version = int(payload.get("schema_version", 0))
        except (TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid track inventory schema for run {run_id!r}."
            ) from exc
        if schema_version != committed_schema_version:
            raise TemporalRunStoreError(
                f"Track inventory schema mismatch for run {run_id!r}."
            )
        if schema_version not in {1, TRACK_INVENTORY_SCHEMA_VERSION}:
            raise TemporalRunStoreError(
                f"Unsupported track inventory schema for run {run_id!r}."
            )
        if str(payload.get("run_id") or "") != run_id:
            raise TemporalRunStoreError(
                f"Track inventory identity mismatch for run {run_id!r}."
            )
        records = []
        seen_keys: set[tuple[str, str]] = set()
        for item in payload.get("tracks") or ():
            if not isinstance(item, Mapping):
                raise TemporalRunStoreError(
                    f"Invalid track inventory entry for run {run_id!r}."
                )
            try:
                track_id = str(item.get("track_id") or "").strip()
                output_kind = str(item.get("output_kind") or "").strip()
                first_sequence = int(item["first_sequence"])
                last_sequence = int(item["last_sequence"])
                observation_count = int(item["observation_count"])
                tracked_count = int(item["tracked_count"])
                lost_count = int(item["lost_count"])
                empty_count = int(item["empty_count"])
                keyframe_count = int(item["keyframe_count"])
                confidence_count = int(item["confidence_count"])
                confidences = tuple(
                    (
                        float(item[name])
                        if item.get(name) is not None
                        else None
                    )
                    for name in (
                        "mean_confidence",
                        "minimum_confidence",
                        "maximum_confidence",
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise TemporalRunStoreError(
                    f"Invalid track inventory values for run {run_id!r}."
                ) from exc
            if (
                not track_id
                or output_kind not in TRACK_INVENTORY_OUTPUT_KINDS
                or first_sequence < 0
                or last_sequence < first_sequence
                or observation_count <= 0
                or tracked_count < 0
                or lost_count < 0
                or tracked_count + lost_count > observation_count
                or lost_count > observation_count
                or empty_count < 0
                or empty_count > observation_count
                or keyframe_count < 0
                or keyframe_count > observation_count
                or confidence_count < 0
                or confidence_count > observation_count
                or any(
                    value is not None and not math.isfinite(value)
                    for value in confidences
                )
                or (
                    confidence_count == 0
                    and any(value is not None for value in confidences)
                )
                or (
                    confidence_count > 0
                    and any(value is None for value in confidences)
                )
                or (
                    confidence_count > 0
                    and not (
                        confidences[1] <= confidences[0] <= confidences[2]
                    )
                )
            ):
                raise TemporalRunStoreError(
                    f"Invalid track inventory values for run {run_id!r}."
                )
            key = (output_kind, track_id)
            if key in seen_keys:
                raise TemporalRunStoreError(
                    f"Duplicate track inventory entry for run {run_id!r}."
                )
            seen_keys.add(key)
            state_spans: list[TemporalTrackStateSpan] = []
            lifecycle_truncated = schema_version == 1 or bool(
                item.get("lifecycle_truncated", False)
            )
            if schema_version >= 2:
                raw_spans = item.get("state_spans")
                if (
                    not isinstance(raw_spans, (list, tuple))
                    or len(raw_spans) > TRACK_INVENTORY_MAX_STATE_SPANS
                ):
                    raise TemporalRunStoreError(
                        f"Invalid track inventory lifecycle for run {run_id!r}."
                    )
                previous_last = -1
                represented_count = 0
                try:
                    for raw_span in raw_spans:
                        if not isinstance(raw_span, Mapping):
                            raise TypeError
                        span = TemporalTrackStateSpan(
                            state=str(raw_span.get("state") or "").strip(),
                            first_sequence=int(raw_span["first_sequence"]),
                            last_sequence=int(raw_span["last_sequence"]),
                            observation_count=int(
                                raw_span["observation_count"]
                            ),
                        )
                        if (
                            not span.state
                            or span.first_sequence < first_sequence
                            or span.last_sequence > last_sequence
                            or span.last_sequence < span.first_sequence
                            or span.first_sequence <= previous_last
                            or span.observation_count <= 0
                        ):
                            raise ValueError
                        state_spans.append(span)
                        previous_last = span.last_sequence
                        represented_count += span.observation_count
                except (KeyError, TypeError, ValueError, OverflowError) as exc:
                    raise TemporalRunStoreError(
                        f"Invalid track inventory lifecycle for run {run_id!r}."
                    ) from exc
                if (
                    represented_count > observation_count
                    or (
                        not lifecycle_truncated
                        and represented_count != observation_count
                    )
                    or (
                        not lifecycle_truncated
                        and state_spans
                        and state_spans[-1].state
                        != str(item.get("last_state") or "")
                    )
                ):
                    raise TemporalRunStoreError(
                        f"Invalid track inventory lifecycle for run {run_id!r}."
                    )
            records.append(
                TemporalTrackInventoryRecord(
                    track_id=track_id,
                    output_kind=output_kind,
                    first_sequence=first_sequence,
                    last_sequence=last_sequence,
                    observation_count=observation_count,
                    tracked_count=tracked_count,
                    lost_count=lost_count,
                    empty_count=empty_count,
                    keyframe_count=keyframe_count,
                    confidence_count=confidence_count,
                    last_state=str(item.get("last_state") or ""),
                    mean_confidence=confidences[0],
                    minimum_confidence=confidences[1],
                    maximum_confidence=confidences[2],
                    state_spans=tuple(state_spans),
                    lifecycle_truncated=lifecycle_truncated,
                )
            )
        return tuple(records)

    def query_output_channel_page(
        self,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> TemporalOutputChannelPage:
        items, next_cursor, total_count = self._query_result_catalog_page(
            run_id,
            section="outputs",
            cursor=cursor,
            limit=limit,
        )
        return TemporalOutputChannelPage(
            items=tuple(
                self._parse_output_catalog_record(run_id, item)
                for item in items
            ),
            next_cursor=next_cursor,
            total_count=total_count,
        )

    def query_entity_inventory_page(
        self,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> TemporalEntityInventoryPage:
        items, next_cursor, total_count = self._query_result_catalog_page(
            run_id,
            section="entities",
            cursor=cursor,
            limit=limit,
        )
        return TemporalEntityInventoryPage(
            items=tuple(
                self._parse_entity_catalog_record(run_id, item)
                for item in items
            ),
            next_cursor=next_cursor,
            total_count=total_count,
        )

    def query_issue_inventory_page(
        self,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
        severity: str = "",
    ) -> TemporalIssueInventoryPage:
        items, next_cursor, total_count = self._query_result_catalog_page(
            run_id,
            section="issues",
            cursor=cursor,
            limit=limit,
            severity=severity,
        )
        return TemporalIssueInventoryPage(
            items=tuple(
                self._parse_issue_catalog_record(run_id, item)
                for item in items
            ),
            next_cursor=next_cursor,
            total_count=total_count,
        )

    def _query_result_catalog_page(
        self,
        run_id: str,
        *,
        section: str,
        cursor: str,
        limit: int,
        severity: str = "",
    ) -> tuple[tuple[Mapping[str, Any], ...], str, int]:
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("Result catalog page limit must be an integer.")
        if not 1 <= limit <= RESULT_CATALOG_MAX_PAGE_SIZE:
            raise ValueError(
                "Result catalog page limit must be between 1 and "
                f"{RESULT_CATALOG_MAX_PAGE_SIZE}."
            )
        if section not in {"outputs", "entities", "issues"}:
            raise ValueError(f"Unsupported result catalog section: {section!r}.")
        normalized_severity = (
            str(severity or "").strip().lower()
            if section == "issues"
            else ""
        )
        if len(normalized_severity) > 64 or "\0" in normalized_severity:
            raise ValueError("Invalid result catalog severity filter.")

        record = self.get_run(run_id)
        run_dir = self._run_dir(run_id)
        commit_path = run_dir / "commit.json"
        if record.status not in TERMINAL_STATUSES or not commit_path.is_file():
            raise TemporalRunIndexUnavailableError(
                f"Result catalog is not committed for run {run_id!r}."
            )
        commit = _read_json(commit_path)
        if (
            str(commit.get("run_id") or "") != run_id
            or str(commit.get("status") or "") != record.status.value
        ):
            raise TemporalRunStoreError(
                f"Result catalog commit identity mismatch for run {run_id!r}."
            )
        committed_indexes = commit.get("indexes")
        if (
            not isinstance(committed_indexes, Mapping)
            or "result_catalog" not in committed_indexes
        ):
            raise TemporalRunIndexUnavailableError(
                f"Result catalog is unavailable for run {run_id!r}."
            )
        try:
            committed_schema = int(committed_indexes["result_catalog"])
        except (TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid result catalog commit for run {run_id!r}."
            ) from exc
        if committed_schema not in RESULT_CATALOG_COMPATIBLE_SCHEMA_VERSIONS:
            raise TemporalRunStoreError(
                f"Unsupported result catalog commit for run {run_id!r}."
            )

        manifest_path = run_dir / "indexes" / "result_catalog.json"
        if not manifest_path.is_file():
            raise TemporalRunIndexUnavailableError(
                f"Result catalog is unavailable for run {run_id!r}."
            )
        manifest = _read_json(manifest_path)
        try:
            schema_version = int(manifest["schema_version"])
            byte_size = int(manifest["byte_size"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid result catalog manifest for run {run_id!r}."
            ) from exc
        if (
            schema_version != committed_schema
            or str(manifest.get("run_id") or "") != run_id
            or str(manifest.get("file") or "")
            != "indexes/result_catalog.jsonl"
            or byte_size < 0
        ):
            raise TemporalRunStoreError(
                f"Invalid result catalog manifest for run {run_id!r}."
            )
        raw_sections = manifest.get("sections")
        if not isinstance(raw_sections, Mapping):
            raise TemporalRunStoreError(
                f"Invalid result catalog sections for run {run_id!r}."
            )
        sections: dict[str, tuple[int, int, int]] = {}
        try:
            previous_end = 0
            for section_name in ("outputs", "entities", "issues"):
                raw_section = raw_sections[section_name]
                if not isinstance(raw_section, Mapping):
                    raise TypeError
                byte_offset = int(raw_section["byte_offset"])
                end_offset = int(raw_section["end_offset"])
                count = int(raw_section["count"])
                if (
                    byte_offset != previous_end
                    or end_offset < byte_offset
                    or end_offset > byte_size
                    or count < 0
                ):
                    raise ValueError
                sections[section_name] = (
                    byte_offset,
                    end_offset,
                    count,
                )
                previous_end = end_offset
            if previous_end != byte_size:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid result catalog sections for run {run_id!r}."
            ) from exc

        issue_partitions: dict[str, tuple[int, int, int]] = {}
        raw_partitions = manifest.get("issue_partitions")
        if not isinstance(raw_partitions, Mapping):
            raise TemporalRunStoreError(
                f"Invalid result catalog issue partitions for run {run_id!r}."
            )
        try:
            issue_section_start, issue_section_end, _issue_count = sections[
                "issues"
            ]
            previous_partition_end = issue_section_start
            for raw_severity in sorted(raw_partitions):
                severity_key = str(raw_severity or "").strip().lower()
                raw_partition = raw_partitions[raw_severity]
                if not isinstance(raw_partition, Mapping):
                    raise TypeError
                partition_start = int(raw_partition["byte_offset"])
                partition_end = int(raw_partition["end_offset"])
                partition_count = int(raw_partition["count"])
                if (
                    not severity_key
                    or severity_key in issue_partitions
                    or partition_start != previous_partition_end
                    or partition_end < partition_start
                    or partition_end > issue_section_end
                    or partition_count < 0
                ):
                    raise ValueError
                issue_partitions[severity_key] = (
                    partition_start,
                    partition_end,
                    partition_count,
                )
                previous_partition_end = partition_end
            if previous_partition_end != issue_section_end:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid result catalog issue partitions for run {run_id!r}."
            ) from exc

        catalog_path = run_dir / "indexes" / "result_catalog.jsonl"
        if (
            not catalog_path.is_file()
            or catalog_path.stat().st_size != byte_size
        ):
            raise TemporalRunStoreError(
                f"Result catalog data is incomplete for run {run_id!r}."
            )
        cursor_section = section
        if section == "issues" and normalized_severity:
            cursor_section = f"issues:{normalized_severity}"
            selected_partition = issue_partitions.get(normalized_severity)
            if selected_partition is None:
                return (), "", 0
            section_offset, section_end, total_count = selected_partition
        else:
            section_offset, section_end, total_count = sections[section]
        ordinal, byte_offset = _decode_result_catalog_cursor(
            cursor,
            run_id=run_id,
            section=cursor_section,
            byte_size=byte_size,
            default_byte_offset=section_offset,
            schema_version=schema_version,
        )
        if (
            ordinal < 0
            or ordinal > total_count
            or byte_offset < section_offset
            or byte_offset > section_end
            or (ordinal == 0 and byte_offset != section_offset)
            or (ordinal == total_count and byte_offset != section_end)
        ):
            raise TemporalRunStoreError(
                f"Invalid result catalog cursor for run {run_id!r}."
            )

        page_items: list[Mapping[str, Any]] = []
        next_ordinal = ordinal
        next_offset = byte_offset
        with catalog_path.open("rb") as handle:
            handle.seek(byte_offset)
            while next_ordinal < total_count and len(page_items) < limit:
                line = handle.readline()
                next_offset = handle.tell()
                if not line or next_offset > section_end:
                    raise TemporalRunStoreError(
                        f"Result catalog page is incomplete for run {run_id!r}."
                    )
                try:
                    item = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise TemporalRunStoreError(
                        f"Invalid result catalog record for run {run_id!r}."
                    ) from exc
                if (
                    not isinstance(item, Mapping)
                    or str(item.get("record_type") or "")
                    != {
                    "outputs": "output",
                    "entities": "entity",
                        "issues": "issue",
                    }[section]
                    or (
                        section == "issues"
                        and normalized_severity
                        and str(item.get("severity") or "").strip().lower()
                        != normalized_severity
                    )
                ):
                    raise TemporalRunStoreError(
                        f"Invalid result catalog record for run {run_id!r}."
                    )
                page_items.append(item)
                next_ordinal += 1
        if next_ordinal == total_count and next_offset != section_end:
            raise TemporalRunStoreError(
                f"Invalid result catalog boundary for run {run_id!r}."
            )
        next_cursor = (
            _encode_result_catalog_cursor(
                run_id=run_id,
                section=cursor_section,
                ordinal=next_ordinal,
                byte_offset=next_offset,
                byte_size=byte_size,
                schema_version=schema_version,
            )
            if next_ordinal < total_count
            else ""
        )
        return tuple(page_items), next_cursor, total_count

    @staticmethod
    def _parse_output_catalog_record(
        run_id: str,
        item: Mapping[str, Any],
    ) -> TemporalOutputChannelRecord:
        try:
            record = TemporalOutputChannelRecord(
                output_kind=str(item.get("output_kind") or "").strip(),
                first_sequence=int(item["first_sequence"]),
                last_sequence=int(item["last_sequence"]),
                observation_count=int(item["observation_count"]),
                empty_count=int(item["empty_count"]),
                entity_count=int(item["entity_count"]),
                confidence_count=int(item["confidence_count"]),
                mean_confidence=_optional_finite_float(
                    item.get("mean_confidence")
                ),
                minimum_confidence=_optional_finite_float(
                    item.get("minimum_confidence")
                ),
                maximum_confidence=_optional_finite_float(
                    item.get("maximum_confidence")
                ),
            )
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid output catalog record for run {run_id!r}."
            ) from exc
        if (
            not record.output_kind
            or record.first_sequence < 0
            or record.last_sequence < record.first_sequence
            or record.observation_count <= 0
            or not 0 <= record.empty_count <= record.observation_count
            or record.entity_count < 0
            or not 0 <= record.confidence_count <= record.observation_count
            or not _valid_confidence_summary(record)
        ):
            raise TemporalRunStoreError(
                f"Invalid output catalog record for run {run_id!r}."
            )
        return record

    @staticmethod
    def _parse_entity_catalog_record(
        run_id: str,
        item: Mapping[str, Any],
    ) -> TemporalEntityInventoryRecord:
        try:
            record = TemporalEntityInventoryRecord(
                entity_id=str(item.get("entity_id") or "").strip(),
                entity_type=str(item.get("entity_type") or "").strip(),
                output_kind=str(item.get("output_kind") or "").strip(),
                first_sequence=int(item["first_sequence"]),
                last_sequence=int(item["last_sequence"]),
                observation_count=int(item["observation_count"]),
                tracked_count=int(item["tracked_count"]),
                lost_count=int(item["lost_count"]),
                empty_count=int(item["empty_count"]),
                keyframe_count=int(item["keyframe_count"]),
                last_state=str(item.get("last_state") or ""),
                confidence_count=int(item["confidence_count"]),
                mean_confidence=_optional_finite_float(
                    item.get("mean_confidence")
                ),
                minimum_confidence=_optional_finite_float(
                    item.get("minimum_confidence")
                ),
                maximum_confidence=_optional_finite_float(
                    item.get("maximum_confidence")
                ),
                lifecycle_truncated=bool(
                    item.get("lifecycle_truncated", False)
                ),
            )
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid entity catalog record for run {run_id!r}."
            ) from exc
        if (
            not record.entity_id
            or not record.output_kind
            or record.first_sequence < 0
            or record.last_sequence < record.first_sequence
            or record.observation_count <= 0
            or record.tracked_count < 0
            or record.lost_count < 0
            or record.tracked_count + record.lost_count
            > record.observation_count
            or not 0 <= record.empty_count <= record.observation_count
            or not 0 <= record.keyframe_count <= record.observation_count
            or not 0 <= record.confidence_count <= record.observation_count
            or not _valid_confidence_summary(record)
        ):
            raise TemporalRunStoreError(
                f"Invalid entity catalog record for run {run_id!r}."
            )
        return record

    @staticmethod
    def _parse_issue_catalog_record(
        run_id: str,
        item: Mapping[str, Any],
    ) -> TemporalIssueInventoryRecord:
        try:
            first_sequence = (
                int(item["first_sequence"])
                if item.get("first_sequence") is not None
                else None
            )
            last_sequence = (
                int(item["last_sequence"])
                if item.get("last_sequence") is not None
                else None
            )
            record = TemporalIssueInventoryRecord(
                code=str(item.get("code") or "").strip(),
                severity=(
                    str(item.get("severity") or "unknown").strip().lower()
                    or "unknown"
                ),
                occurrence_count=int(item["occurrence_count"]),
                first_sequence=first_sequence,
                last_sequence=last_sequence,
                unscoped_count=int(item["unscoped_count"]),
                message_preview=str(item.get("message_preview") or ""),
                message_truncated=bool(
                    item.get("message_truncated", False)
                ),
                evidence_ref=str(item.get("evidence_ref") or "").strip(),
            )
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid issue catalog record for run {run_id!r}."
            ) from exc
        if (
            not record.code
            or not record.severity
            or record.occurrence_count <= 0
            or not 0 <= record.unscoped_count <= record.occurrence_count
            or len(record.message_preview) > 256
            or len(record.evidence_ref) > 512
            or (record.first_sequence is None)
            != (record.last_sequence is None)
            or (
                record.first_sequence is None
                and record.unscoped_count != record.occurrence_count
            )
            or (
                record.first_sequence is not None
                and record.unscoped_count >= record.occurrence_count
            )
            or (
                record.first_sequence is not None
                and (
                    record.first_sequence < 0
                    or record.last_sequence < record.first_sequence
                )
            )
        ):
            raise TemporalRunStoreError(
                f"Invalid issue catalog record for run {run_id!r}."
            )
        return record

    def query_frame(self, run_id: str, source_frame_ref: SourceFrameRef) -> tuple[TemporalObservation, ...]:
        record = self.get_run(run_id)
        indexed = self._query_frame_from_index(run_id, source_frame_ref)
        if indexed is not None:
            return indexed
        result: list[TemporalObservation] = []
        for sequence in range(record.next_chunk_sequence):
            path = self._run_dir(run_id) / "chunks" / f"observations_{sequence:06d}.jsonl"
            if not path.is_file():
                raise TemporalRunStoreError(f"Committed observation chunk is missing: {path}")
            for line in path.read_text(encoding="utf-8").splitlines():
                observation = _observation_from_dict(json.loads(line))
                if observation.source_frame_ref == source_frame_ref:
                    result.append(observation)
        return tuple(result)

    def _query_frame_from_index(
        self,
        run_id: str,
        source_frame_ref: SourceFrameRef,
    ) -> tuple[TemporalObservation, ...] | None:
        """Read only indexed observation lines for new committed runs.

        ``None`` means this is a legacy run without the index marker and the
        caller may use its compatibility scan. An existing malformed index is
        an error, never a reason to fall back to scanning the full run.
        """

        sequence_values = self._sequences_for_source_ref(
            run_id,
            source_frame_ref,
        )
        return self._read_indexed_observations(
            run_id,
            requested_sequences=(
                set(sequence_values)
                if sequence_values
                else None
            ),
            source_frame_ref=source_frame_ref,
        )

    def _load_frame_index_descriptors(
        self,
        run_id: str,
    ) -> tuple[tuple[int, int | None, int | None, int, str], ...] | None:
        """Return validated descriptors for a committed indexed run.

        ``None`` is reserved for non-terminal runs or legacy runs whose commit
        marker does not advertise the frame-location index. Once a current
        terminal commit advertises the index, missing or malformed sidecars
        fail closed.
        """

        run_dir = self._run_dir(run_id)
        record = self.get_run(run_id)
        commit_path = run_dir / "commit.json"
        if record.status not in TERMINAL_STATUSES or not commit_path.is_file():
            return None

        commit = _read_json(commit_path)
        indexes = commit.get("indexes")
        if (
            not isinstance(indexes, Mapping)
            or indexes.get("frame_locations") != 1
        ):
            return None
        if (
            str(commit.get("run_id") or "") != run_id
            or str(commit.get("status") or "") != record.status.value
        ):
            raise TemporalRunStoreError(
                f"Frame location commit identity mismatch for run {run_id!r}."
            )
        try:
            committed_chunk_count = int(commit["chunk_count"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Invalid frame location commit for run {run_id!r}."
            ) from exc
        if committed_chunk_count != record.next_chunk_sequence:
            raise TemporalRunStoreError(
                f"Frame location commit chunk count mismatch for run {run_id!r}."
            )

        index_dir = run_dir / "indexes"
        if not _within_directory(index_dir, run_dir):
            raise TemporalRunStoreError(f"Invalid frame index directory for run {run_id!r}.")
        index_path = index_dir / "frame_index.json"
        if not index_path.is_file():
            raise TemporalRunIndexUnavailableError(
                f"Frame location index is unavailable for run {run_id!r}."
            )
        payload = _read_json(index_path)
        try:
            schema_version = int(payload.get("schema_version", 0))
        except (TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                f"Unsupported frame index schema for run {run_id!r}."
            ) from exc
        if schema_version != 1:
            raise TemporalRunStoreError(
                f"Unsupported frame index schema for run {run_id!r}."
            )
        if str(payload.get("run_id") or "") != run_id:
            raise TemporalRunStoreError(
                f"Frame index identity mismatch for run {run_id!r}."
            )
        chunks = payload.get("chunks")
        if not isinstance(chunks, list):
            raise TemporalRunStoreError(
                f"Invalid frame index chunks for run {run_id!r}."
            )

        descriptors: list[
            tuple[int, int | None, int | None, int, str]
        ] = []
        seen_chunks: set[int] = set()
        seen_files: set[str] = set()
        # The writer publishes regular files directly in indexes/. Validate the
        # directory once and check every descriptor against a fresh listing.
        with os.scandir(index_dir) as files:
            available = {entry.name for entry in files if entry.is_file(follow_symlinks=False)}
        for descriptor in chunks:
            if not isinstance(descriptor, Mapping):
                raise TemporalRunStoreError(
                    f"Invalid frame index descriptor for run {run_id!r}."
                )
            try:
                chunk_sequence = int(descriptor["chunk_sequence"])
                entry_count = int(descriptor["entry_count"])
                raw_minimum = descriptor["min_sequence"]
                raw_maximum = descriptor["max_sequence"]
                minimum = (
                    None if raw_minimum is None else int(raw_minimum)
                )
                maximum = (
                    None if raw_maximum is None else int(raw_maximum)
                )
                relative_index_path = str(descriptor["file"])
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise TemporalRunStoreError(
                    f"Invalid frame index descriptor for run {run_id!r}."
                ) from exc
            relative_path = Path(relative_index_path)
            if (
                chunk_sequence < 0
                or chunk_sequence >= record.next_chunk_sequence
                or entry_count < 0
                or (
                    entry_count == 0
                    and (minimum is not None or maximum is not None)
                )
                or (
                    entry_count > 0
                    and (
                        minimum is None
                        or maximum is None
                        or minimum < 0
                        or maximum < minimum
                    )
                )
                or not relative_index_path.startswith("indexes/")
                or relative_path.is_absolute()
                or ".." in relative_path.parts
                or chunk_sequence in seen_chunks
                or relative_index_path in seen_files
            ):
                raise TemporalRunStoreError(
                    f"Invalid frame index descriptor for run {run_id!r}."
                )
            seen_chunks.add(chunk_sequence)
            seen_files.add(relative_index_path)
            if relative_path.parent != Path("indexes") or relative_path.name not in available:
                raise TemporalRunIndexUnavailableError(
                    f"Frame location chunk is unavailable for run "
                    f"{run_id!r}: {relative_index_path}"
                )
            descriptors.append(
                (
                    chunk_sequence,
                    minimum,
                    maximum,
                    entry_count,
                    relative_index_path,
                )
            )
        if seen_chunks != set(range(record.next_chunk_sequence)):
            raise TemporalRunStoreError(
                f"Incomplete frame index descriptors for run {run_id!r}."
            )
        return tuple(sorted(descriptors, key=lambda item: item[0]))

    def _read_indexed_observations(
        self,
        run_id: str,
        *,
        requested_sequences: set[int] | None,
        source_frame_ref: SourceFrameRef | None = None,
    ) -> tuple[TemporalObservation, ...] | None:
        """Read bounded observation chunks through the frame-location index."""

        descriptors = self._load_frame_index_descriptors(run_id)
        if descriptors is None:
            return None

        sequences = (
            None
            if requested_sequences is None
            else {
                int(sequence)
                for sequence in requested_sequences
                if int(sequence) >= 0
            }
        )
        if sequences == set():
            return ()
        minimum_requested = min(sequences) if sequences is not None else None
        maximum_requested = max(sequences) if sequences is not None else None
        run_dir = self._run_dir(run_id)
        by_chunk: dict[
            int,
            list[tuple[int, int, SourceFrameRef]],
        ] = {}
        seen_locations: set[tuple[int, int]] = set()

        for (
            chunk_sequence,
            minimum,
            maximum,
            entry_count,
            relative_index_path,
        ) in descriptors:
            if entry_count == 0:
                continue
            assert minimum is not None and maximum is not None
            if (
                sequences is not None
                and (
                    minimum > maximum_requested
                    or maximum < minimum_requested
                )
            ):
                continue
            location_path = run_dir / Path(relative_index_path)
            try:
                lines = location_path.read_text(encoding="utf-8").splitlines()
                if len(lines) != entry_count:
                    raise ValueError("location entry count mismatch")
                descriptor_line_indexes: set[int] = set()
                for raw_line in lines:
                    item = json.loads(raw_line)
                    if not isinstance(item, Mapping):
                        raise ValueError("location entry is not an object")
                    item_sequence = int(item["sequence_number"])
                    line_index = int(item["line_index"])
                    raw_ref = item["source_frame_ref"]
                    if not isinstance(raw_ref, Mapping):
                        raise ValueError("source_frame_ref is not an object")
                    indexed_ref = SourceFrameRef.from_dict(raw_ref)
                    location_key = (chunk_sequence, line_index)
                    if (
                        item_sequence < minimum
                        or item_sequence > maximum
                        or line_index < 0
                        or line_index >= entry_count
                        or location_key in seen_locations
                    ):
                        raise ValueError("invalid or duplicate location entry")
                    seen_locations.add(location_key)
                    descriptor_line_indexes.add(line_index)
                    if (
                        (sequences is None or item_sequence in sequences)
                        and (
                            source_frame_ref is None
                            or indexed_ref == source_frame_ref
                        )
                    ):
                        by_chunk.setdefault(chunk_sequence, []).append(
                            (line_index, item_sequence, indexed_ref)
                        )
                if descriptor_line_indexes != set(range(entry_count)):
                    raise ValueError("incomplete location line coverage")
            except (
                KeyError,
                TypeError,
                ValueError,
                OverflowError,
                json.JSONDecodeError,
            ) as exc:
                raise TemporalRunStoreError(
                    f"Invalid frame location chunk for run {run_id!r}."
                ) from exc

        result: list[tuple[int, int, int, TemporalObservation]] = []
        for chunk_sequence in sorted(by_chunk):
            chunk_path = (
                run_dir
                / "chunks"
                / f"observations_{chunk_sequence:06d}.jsonl"
            )
            if not chunk_path.is_file():
                raise TemporalRunStoreError(
                    f"Indexed observation chunk is missing: {chunk_path}"
                )
            chunk_lines = chunk_path.read_text(encoding="utf-8").splitlines()
            for line_index, item_sequence, indexed_ref in by_chunk[chunk_sequence]:
                if line_index >= len(chunk_lines):
                    raise TemporalRunStoreError(
                        f"Invalid indexed observation line for run {run_id!r}."
                    )
                try:
                    observation = _observation_from_dict(
                        json.loads(chunk_lines[line_index])
                    )
                except (
                    KeyError,
                    TypeError,
                    ValueError,
                    json.JSONDecodeError,
                ) as exc:
                    raise TemporalRunStoreError(
                        f"Invalid indexed observation for run {run_id!r}."
                    ) from exc
                if (
                    observation.sequence_number != item_sequence
                    or observation.source_frame_ref != indexed_ref
                    or (
                        source_frame_ref is not None
                        and observation.source_frame_ref != source_frame_ref
                    )
                ):
                    raise TemporalRunStoreError(
                        f"Frame location identity mismatch for run {run_id!r}."
                    )
                result.append(
                    (
                        item_sequence,
                        chunk_sequence,
                        line_index,
                        observation,
                    )
                )
        return tuple(
            item
            for _, _, _, item in sorted(
                result,
                key=lambda value: value[:3],
            )
        )

    def query_frame_state(
        self,
        run_id: str,
        source_frame_ref: SourceFrameRef,
    ) -> FrameQueryResult:
        observations = self.query_frame(run_id, source_frame_ref)
        if observations:
            status = (
                FrameQueryStatus.VALID_EMPTY
                if all(item.empty for item in observations)
                else FrameQueryStatus.OBSERVED
            )
            return FrameQueryResult(status, observations)
        record = self.get_run(run_id)
        sequence = self._sequence_for_source_ref(run_id, source_frame_ref)
        if sequence is None:
            return FrameQueryResult(FrameQueryStatus.NOT_ANALYZED)
        issue_codes = tuple(
            str(item.get("code") or "run_issue")
            for item in record.issues
            if item.get("sequence_number") is not None
            and int(item["sequence_number"]) == sequence
        )
        error_codes = {
            "input_snapshot_mismatch",
            "method_execution_failed", "run_execution_failed",
            "frame_reader_close_failed", "method_close_failed",
        }
        if any(code in error_codes for code in issue_codes):
            return FrameQueryResult(FrameQueryStatus.ERROR, issue_codes=issue_codes)
        if issue_codes:
            return FrameQueryResult(FrameQueryStatus.GAP, issue_codes=issue_codes)
        if sequence >= record.coverage.visited_count:
            return FrameQueryResult(FrameQueryStatus.UNVISITED)
        return FrameQueryResult(FrameQueryStatus.NOT_ANALYZED)

    def evaluate_freshness(
        self,
        run_id: str,
        current_revisions: Mapping[str, str],
    ) -> RunFreshnessStatus:
        refs = self._source_refs(run_id)
        if any(ref.asset_id not in current_revisions for ref in refs):
            return RunFreshnessStatus.ORPHANED
        if any(current_revisions[ref.asset_id] != ref.asset_revision_id for ref in refs):
            return RunFreshnessStatus.STALE
        return RunFreshnessStatus.CURRENT

    def query_run_observations(self, run_id: str) -> tuple[TemporalObservation, ...]:
        return tuple(self._iter_observations(run_id))

    def query_track_boxes(self, run_id: str) -> tuple[TemporalTrackBox, ...]:
        """Read compact trajectory geometry, including observations without an ID."""
        lookup = self._run_lookup(run_id)
        catalog_revision = None
        if lookup.revision is not None:
            index_dir = lookup.directory / "indexes"
            try:
                catalog_revision = (
                    _file_revision(index_dir / "result_catalog.json"),
                    _file_revision(index_dir / "result_catalog.jsonl"),
                )
            except FileNotFoundError as exc:
                raise TemporalRunIndexUnavailableError(
                    f"Result catalog is unavailable for run {run_id!r}."
                ) from exc
            tracks = lookup.tracks
            if tracks is not None and tracks[0] == catalog_revision:
                return tracks[1]
            self.validate_terminal_commit(run_id, required_indexes=("result_catalog",))
            # Unlike the per-ID inventory, output channels include anonymous tracks.
            cursor = ""
            while True:
                page = self.query_output_channel_page(run_id, cursor=cursor)
                if any(item.output_kind == "track_observation" for item in page.items):
                    break
                if not page.next_cursor:
                    lookup.tracks = catalog_revision, ()
                    return ()
                cursor = page.next_cursor
        boxes = []
        for observation in self._iter_observations(run_id):
            if observation.output_kind != "track_observation":
                continue
            bbox = observation.payload.get("bbox")
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                continue
            boxes.append(TemporalTrackBox(
                str(observation.payload.get("track_id") or "track"),
                observation.source_frame_ref,
                tuple(float(value) for value in bbox),
            ))
        result = tuple(boxes)
        if catalog_revision is not None:
            lookup.tracks = catalog_revision, result
        return result

    def query_track_mask_preview(
        self,
        run_id: str,
        track_id: str,
        *,
        max_preview_bytes: int = 256 * 1024,
        max_preview_dimension: int = 256,
    ) -> TemporalTrackMaskPreview:
        """Load one selected mask thumbnail without scanning/decoding all masks."""

        normalized_track_id = str(track_id or "").strip()
        if not normalized_track_id:
            raise ValueError("Mask preview track_id is required.")
        if (
            isinstance(max_preview_bytes, bool)
            or not isinstance(max_preview_bytes, int)
            or not 0 < max_preview_bytes <= 256 * 1024
        ):
            raise ValueError("Mask preview byte budget must be within 1..262144.")
        if (
            isinstance(max_preview_dimension, bool)
            or not isinstance(max_preview_dimension, int)
            or not 0 < max_preview_dimension <= 256
        ):
            raise ValueError("Mask preview dimension budget must be within 1..256.")
        inventory = tuple(
            item
            for item in self.query_track_inventory(run_id)
            if item.track_id == normalized_track_id
            and item.output_kind == "track_mask_observation"
        )
        if len(inventory) != 1:
            raise LookupError(
                f"Mask track inventory is unavailable: {normalized_track_id}"
            )
        sequence_number = inventory[0].first_sequence
        observations = self._read_indexed_observations(
            run_id,
            requested_sequences={sequence_number},
        )
        if observations is None:
            raise TemporalRunIndexUnavailableError(
                f"Indexed mask preview is unavailable for run {run_id!r}."
            )
        matches = tuple(
            item
            for item in observations
            if item.output_kind == "track_mask_observation"
            and str(item.payload.get("track_id") or "") == normalized_track_id
        )
        if len(matches) != 1:
            raise TemporalRunStoreError(
                "Indexed mask preview observation is missing or ambiguous."
            )
        observation = matches[0]
        payload = observation.payload
        artifact_hash = str(payload.get("artifact_hash") or "").strip().lower()
        try:
            coverage_ratio = float(payload["coverage_ratio"])
            width = int(payload["width"])
            height = int(payload["height"])
            mask_byte_count = int(payload["mask_byte_count"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise TemporalRunStoreError(
                "Mask preview metadata is invalid."
            ) from exc
        issues: list[str] = []
        thumbnail_bytes = b""
        media_type = str(payload.get("thumbnail_media_type") or "").strip()
        artifact_ref = str(payload.get("thumbnail_artifact_ref") or "").strip()
        thumbnail_hash = str(
            payload.get("thumbnail_artifact_hash") or ""
        ).strip().lower()
        thumbnail_width = int(payload.get("thumbnail_width") or 0)
        thumbnail_height = int(payload.get("thumbnail_height") or 0)
        if not artifact_ref:
            issues.append("mask_thumbnail_unavailable")
        elif not media_type.startswith("image/"):
            issues.append("mask_thumbnail_media_type_invalid")
        elif (
            thumbnail_width <= 0
            or thumbnail_height <= 0
            or thumbnail_width > max_preview_dimension
            or thumbnail_height > max_preview_dimension
        ):
            issues.append("mask_thumbnail_dimension_budget_exceeded")
        elif not _valid_sha256_digest(thumbnail_hash):
            issues.append("mask_thumbnail_hash_invalid")
        else:
            run_dir = self._run_dir(run_id)
            preview_path = run_dir / Path(artifact_ref)
            if (
                not _within_directory(preview_path, run_dir)
                or not preview_path.is_file()
                or preview_path.is_symlink()
            ):
                issues.append("mask_thumbnail_artifact_unavailable")
            else:
                size = preview_path.stat().st_size
                if size > max_preview_bytes:
                    issues.append("mask_thumbnail_byte_budget_exceeded")
                else:
                    thumbnail_bytes = preview_path.read_bytes()
                    actual_hash = (
                        "sha256:"
                        + hashlib.sha256(thumbnail_bytes).hexdigest()
                    )
                    if actual_hash != thumbnail_hash:
                        thumbnail_bytes = b""
                        issues.append("mask_thumbnail_hash_mismatch")
        return TemporalTrackMaskPreview(
            run_id=str(run_id),
            track_id=normalized_track_id,
            sequence_number=sequence_number,
            artifact_hash=artifact_hash,
            coverage_ratio=coverage_ratio,
            width=width,
            height=height,
            mask_byte_count=mask_byte_count,
            thumbnail_bytes=thumbnail_bytes,
            thumbnail_media_type=media_type,
            issue_codes=tuple(issues),
        )

    def project_to_timeline(
        self,
        run_id: str,
        *,
        timeline_id: str,
        timeline_revision: int,
        start_frame: int,
        end_frame: int,
        max_points: int | None = None,
        require_indexed: bool = False,
    ) -> tuple[TimelineObservationProjection, ...]:
        snapshot_path = self._run_dir(run_id) / "input_snapshot.json"
        snapshot = _read_json(snapshot_path)
        if str(snapshot.get("timeline_id") or "") != str(timeline_id or ""):
            raise TemporalRunStoreError(
                f"Run {run_id!r} belongs to another timeline identity."
            )
        if int(snapshot.get("timeline_revision", -1)) != int(timeline_revision):
            raise TemporalRunStoreError(
                f"Run {run_id!r} belongs to timeline revision "
                f"{snapshot.get('timeline_revision')!r}, requested {timeline_revision!r}."
            )
        visible_sequences = set()
        visible_entries = []
        for entry in snapshot.get("entries") or ():
            placement = entry.get("timeline_placement") if isinstance(entry, Mapping) else None
            if not isinstance(placement, Mapping):
                continue
            frame = int(placement.get("timeline_frame_index", -1))
            if int(start_frame) <= frame <= int(end_frame):
                sequence = int(entry.get("sequence_number", -1))
                visible_sequences.add(sequence)
                visible_entries.append((entry, placement, frame, sequence))
        if not visible_entries:
            return ()
        indexed_observations = self._read_indexed_observations(
            run_id,
            requested_sequences=visible_sequences,
        )
        if indexed_observations is None and require_indexed:
            raise TemporalRunIndexUnavailableError(
                f"Indexed Timeline projection is unavailable for run {run_id!r}."
            )
        observations_by_sequence: dict[int, list[TemporalObservation]] = {}
        observation_source = (
            indexed_observations
            if indexed_observations is not None
            else self._iter_observations(run_id)
        )
        for observation in observation_source:
            if observation.sequence_number in visible_sequences:
                observations_by_sequence.setdefault(observation.sequence_number, []).append(
                    observation
                )
        issues_by_sequence: dict[int, list[str]] = {}
        for issue in self.get_run(run_id).issues:
            sequence = issue.get("sequence_number")
            if sequence is None:
                continue
            issues_by_sequence.setdefault(int(sequence), []).append(
                str(issue.get("code") or "run_issue")
            )
        projections: list[TimelineObservationProjection] = []
        for entry, placement, frame, sequence in visible_entries:
            projections.append(
                TimelineObservationProjection(
                    timeline_frame_index=frame,
                    sequence_number=sequence,
                    observations=tuple(observations_by_sequence.get(sequence, ())),
                    issue_codes=tuple(issues_by_sequence.get(sequence, ())),
                )
            )
        return _downsample_projections(tuple(projections), max_points)

    def reproject_to_timeline(
        self,
        run_id: str,
        *,
        mapping_service,
        start_frame: int,
        end_frame: int,
        max_points: int | None = None,
        require_indexed: bool = False,
    ) -> tuple[TimelineObservationProjection, ...]:
        snapshot = _read_json(self._run_dir(run_id) / "input_snapshot.json")
        issues_by_sequence: dict[int, list[str]] = {}
        for issue in self.get_run(run_id).issues:
            if issue.get("sequence_number") is not None:
                issues_by_sequence.setdefault(int(issue["sequence_number"]), []).append(
                    str(issue.get("code") or "run_issue")
                )
        evidence: dict[SourceFrameRef, dict[str, Any]] = {}
        for entry in snapshot.get("entries") or ():
            if not isinstance(entry, Mapping) or not isinstance(entry.get("source_frame_ref"), Mapping):
                continue
            ref = SourceFrameRef.from_dict(entry["source_frame_ref"])
            sequence = int(entry.get("sequence_number", -1))
            bucket = evidence.setdefault(ref, {"sequences": [], "issues": []})
            bucket["sequences"].append(sequence)
            bucket["issues"].extend(issues_by_sequence.get(sequence, ()))
        visible_placements: dict[SourceFrameRef, tuple[object, ...]] = {}
        for ref in evidence:
            placements = tuple(
                placement for placement in mapping_service.project_source_ref(ref)
                if int(start_frame) <= int(placement.timeline_frame_index) <= int(end_frame)
            )
            if placements:
                visible_placements[ref] = placements
        if not visible_placements:
            return ()
        visible_sequences = {
            int(sequence)
            for ref in visible_placements
            for sequence in evidence[ref]["sequences"]
            if int(sequence) >= 0
        }
        indexed_observations = self._read_indexed_observations(
            run_id,
            requested_sequences=visible_sequences,
        )
        if indexed_observations is None and require_indexed:
            raise TemporalRunIndexUnavailableError(
                f"Indexed Timeline reprojection is unavailable for run {run_id!r}."
            )
        observations_by_ref: dict[SourceFrameRef, list[TemporalObservation]] = {}
        observation_source = (
            indexed_observations
            if indexed_observations is not None
            else self._iter_observations(run_id)
        )
        for observation in observation_source:
            if observation.source_frame_ref in visible_placements:
                observations_by_ref.setdefault(observation.source_frame_ref, []).append(observation)
        projections = []
        for ref, placements in visible_placements.items():
            bucket = evidence[ref]
            for placement in placements:
                frame = int(placement.timeline_frame_index)
                observations = tuple(observations_by_ref.get(ref, ()))
                sequence = min(
                    (item.sequence_number for item in observations),
                    default=min(bucket["sequences"], default=-1),
                )
                projections.append(
                    TimelineObservationProjection(
                        frame, sequence, observations,
                        tuple(dict.fromkeys(bucket["issues"])),
                    )
                )
        ordered = tuple(sorted(projections, key=lambda item: (item.timeline_frame_index, item.sequence_number)))
        return _downsample_projections(ordered, max_points)

    def project_event_intervals(
        self,
        run_id: str,
        *,
        mapping_service,
        start_frame: int,
        end_frame: int,
        require_indexed: bool = False,
    ) -> tuple[tuple[TemporalEventInterval, ...], tuple[str, ...]]:
        """Return typed event intervals from one bounded indexed Timeline read."""

        provenance = self.get_run_provenance(run_id)
        raw_schemas = (
            provenance.get("output_schemas", ())
            if isinstance(provenance, Mapping)
            else ()
        )
        event_schemas: list[TemporalOutputSchema] = []
        for raw_schema in tuple(raw_schemas or ()):
            if not isinstance(raw_schema, Mapping):
                continue
            if (
                str(raw_schema.get("output_kind") or "").strip()
                != "temporal_event"
            ):
                continue
            try:
                candidate = TemporalOutputSchema.from_mapping(raw_schema)
            except (TypeError, ValueError) as exc:
                raise TemporalRunStoreError(
                    f"Typed temporal event schema is invalid for run "
                    f"{run_id!r}."
                ) from exc
            if candidate.event is None:
                raise TemporalRunStoreError(
                    f"Temporal event contract is unavailable for run "
                    f"{run_id!r}."
                )
            event_schemas.append(candidate)
        if len(event_schemas) != 1:
            raise TemporalRunStoreError(
                f"Typed temporal event schema is unavailable or ambiguous "
                f"for run {run_id!r}."
            )
        schema = event_schemas[0]
        start = int(start_frame)
        end = int(end_frame)
        if start < 0 or end < start:
            raise ValueError("Event Timeline bounds are invalid.")
        projections = self.reproject_to_timeline(
            run_id,
            mapping_service=mapping_service,
            start_frame=start,
            end_frame=end,
            max_points=None,
            require_indexed=require_indexed,
        )
        return project_temporal_event_intervals(
            schema,
            projections,
            input_start=start,
            input_end=end,
            anchor_frame=(start + end) // 2,
        )

    def _source_refs(self, run_id: str) -> tuple[SourceFrameRef, ...]:
        snapshot = _read_json(self._run_dir(run_id) / "input_snapshot.json")
        refs = []
        for entry in snapshot.get("entries") or ():
            if isinstance(entry, Mapping) and isinstance(entry.get("source_frame_ref"), Mapping):
                refs.append(SourceFrameRef.from_dict(entry["source_frame_ref"]))
        return tuple(refs) if refs else tuple(item.source_frame_ref for item in self._iter_observations(run_id))

    def _sequence_for_source_ref(self, run_id: str, source_frame_ref: SourceFrameRef) -> int | None:
        sequences = self._sequences_for_source_ref(run_id, source_frame_ref)
        return sequences[0] if sequences else None

    def _sequences_for_source_ref(
        self,
        run_id: str,
        source_frame_ref: SourceFrameRef,
    ) -> tuple[int, ...]:
        return tuple(self._run_lookup(run_id).sequences.get(source_frame_ref, ()))

    def _iter_observations(self, run_id: str):
        record = self.get_run(run_id)
        run_dir = self._run_dir(run_id)
        for sequence in range(record.next_chunk_sequence):
            path = run_dir / "chunks" / f"observations_{sequence:06d}.jsonl"
            if not path.is_file():
                raise TemporalRunStoreError(f"Committed observation chunk is missing: {path}")
            for line in path.read_text(encoding="utf-8").splitlines():
                yield _observation_from_dict(json.loads(line))


def _downsample_projections(
    projections: tuple[TimelineObservationProjection, ...],
    max_points: int | None,
) -> tuple[TimelineObservationProjection, ...]:
    if max_points is None or max_points <= 0 or len(projections) <= max_points:
        return projections
    bucket_size = len(projections) / float(max_points)
    selected: dict[tuple[int, int], TimelineObservationProjection] = {}
    for bucket_index in range(max_points):
        start = int(bucket_index * bucket_size)
        end = max(start + 1, int((bucket_index + 1) * bucket_size))
        bucket = projections[start:min(end, len(projections))]
        if not bucket:
            continue
        candidate = max(bucket, key=_projection_signal_score)
        selected[(candidate.timeline_frame_index, candidate.sequence_number)] = candidate
        for item in bucket:
            if item.issue_codes:
                selected[(item.timeline_frame_index, item.sequence_number)] = item
    return tuple(selected[key] for key in sorted(selected))


def _projection_signal_score(projection: TimelineObservationProjection) -> tuple[float, int]:
    score = float("-inf")
    for observation in projection.observations:
        for key in (
            "motion_ratio", "mean_magnitude", "max_magnitude", "confidence",
            "node_latency_ms", "score",
        ):
            value = observation.payload.get(key)
            if isinstance(value, (int, float)):
                score = max(score, float(value))
    return (score, -projection.timeline_frame_index)


def _record_to_dict(record: TemporalRunRecord) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_id": record.run_id,
        "status": record.status.value,
        "processor_id": record.processor_id,
        "input_snapshot_id": record.input_snapshot_id,
        "input_snapshot_hash": record.input_snapshot_hash,
        "config_hash": record.config_hash,
        "coverage": asdict(record.coverage),
        "next_chunk_sequence": record.next_chunk_sequence,
        "issues": [dict(item) for item in record.issues],
        "parameter_revision": record.parameter_revision,
        "stale": record.stale,
        "stale_reason": record.stale_reason,
        "duration_ms": record.duration_ms,
    }


def _record_from_dict(payload: Mapping[str, Any]) -> TemporalRunRecord:
    return TemporalRunRecord(
        run_id=str(payload["run_id"]),
        status=StoredRunStatus(str(payload["status"])),
        processor_id=str(payload["processor_id"]),
        input_snapshot_id=str(payload["input_snapshot_id"]),
        input_snapshot_hash=str(payload["input_snapshot_hash"]),
        config_hash=str(payload["config_hash"]),
        coverage=RunCoverage(**dict(payload["coverage"])),
        next_chunk_sequence=int(payload.get("next_chunk_sequence", 0)),
        issues=tuple(dict(item) for item in payload.get("issues") or ()),
        parameter_revision=int(payload.get("parameter_revision", 0)),
        stale=bool(payload.get("stale", False)),
        stale_reason=str(payload.get("stale_reason") or ""),
        duration_ms=max(0.0, float(payload.get("duration_ms", 0.0))),
    )


def _observation_to_dict(item: TemporalObservation) -> dict[str, Any]:
    return {
        "sequence_number": item.sequence_number,
        "source_frame_ref": item.source_frame_ref.to_dict(),
        "output_kind": item.output_kind,
        "payload": dict(item.payload),
        "empty": item.empty,
    }


def _observation_from_dict(payload: Mapping[str, Any]) -> TemporalObservation:
    return TemporalObservation(
        sequence_number=int(payload["sequence_number"]),
        source_frame_ref=SourceFrameRef.from_dict(payload["source_frame_ref"]),
        output_kind=str(payload["output_kind"]),
        payload=dict(payload.get("payload") or {}),
        empty=bool(payload.get("empty", False)),
    )


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TemporalRunStoreError(f"JSON root is not an object: {path}")
    return payload


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(5):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt >= 4:
                    raise
                delay = 0.01 * (2**attempt)
                logger.warning(
                    "Temporal run atomic replace was temporarily denied; retrying "
                    "path=%s attempt=%s delay_ms=%.0f",
                    path,
                    attempt + 1,
                    delay * 1000.0,
                )
                time.sleep(delay)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def _valid_sha256_digest(value: object) -> bool:
    normalized = str(value or "").strip().lower()
    if not normalized.startswith("sha256:") or len(normalized) != 71:
        return False
    try:
        int(normalized[7:], 16)
    except ValueError:
        return False
    return True


__all__ = [
    "FrameQueryResult",
    "FrameQueryStatus",
    "RunCoverage",
    "StoredRunStatus",
    "RunFreshnessStatus",
    "TemporalEntityInventoryPage",
    "TemporalEntityInventoryRecord",
    "TemporalIssueInventoryPage",
    "TemporalIssueInventoryRecord",
    "TemporalOutputChannelPage",
    "TemporalOutputChannelRecord",
    "TemporalRunQueryService",
    "TemporalRunRecord",
    "TemporalRunIndexUnavailableError",
    "TemporalRunStoreError",
    "TemporalRunStoreService",
    "TemporalTrackBox",
    "TemporalTrackInventoryRecord",
    "TemporalTrackMaskPreview",
    "TemporalTrackStateSpan",
    "TimelineObservationProjection",
    "TemporalRunWriter",
]
