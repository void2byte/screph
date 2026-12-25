"""Shared coordination and safe retention for temporal CV run stores."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable
from uuid import uuid4

from .paths import get_cv_results_dir


_MANIFEST_NAME = "temporal_run_manifest.json"
_RUNS_DIRECTORY_NAME = "runs"
_RUN_RECORD_NAME = "run_record.json"
_QUARANTINE_NAME = ".retention_quarantine"
_TERMINAL_STATUSES = frozenset(
    {"completed", "partial", "cancelled", "failed"}
)
_NON_TERMINAL_STATUSES = frozenset({"created", "running"})
_MAX_JSON_BYTES = 8 * 1024 * 1024
_MAX_RUNS = 100_000
_MAX_TREE_ENTRIES = 500_000
_MAX_TREE_BYTES = 128 * 1024 * 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_COORDINATORS_GUARD = threading.Lock()
_ROOT_LOCKS: dict[str, threading.RLock] = {}
_ACTIVE_WRITERS: dict[str, set[str]] = {}
_ACTIVE_READERS: dict[str, dict[str, set[str]]] = {}


class TemporalRunRetentionError(RuntimeError):
    pass


class TemporalRunPlanExpiredError(TemporalRunRetentionError):
    pass


class TemporalRunStoreChangedError(TemporalRunRetentionError):
    pass


class TemporalRunReaderLease:
    """Explicit retention lease for one immutable run reader."""

    def __init__(self, root: Path, run_id: str, lease_id: str) -> None:
        self.root = root
        self.run_id = run_id
        self.lease_id = lease_id
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        if self._closed:
            return
        lock = temporal_store_lock(self.root)
        with lock:
            leases = temporal_active_readers(self.root)
            run_leases = leases.get(self.run_id)
            if run_leases is not None:
                run_leases.discard(self.lease_id)
                if not run_leases:
                    leases.pop(self.run_id, None)
        self._closed = True

    def __enter__(self) -> "TemporalRunReaderLease":
        if self._closed:
            raise TemporalRunRetentionError("Temporal reader lease is closed.")
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        del exc_type, exc, traceback
        self.close()


@dataclass(frozen=True, slots=True)
class TemporalRunRetentionIssue:
    code: str
    run_id: str = ""


@dataclass(frozen=True, slots=True)
class TemporalRunCandidate:
    run_id: str
    directory_name: str
    generation: str
    byte_count: int
    updated_at: float


@dataclass(frozen=True, slots=True)
class TemporalRunRetentionPlan:
    plan_id: str
    root_id: str
    generation: str
    digest: str
    reference_timestamp: float
    expires_at: float
    max_age_days: int | None
    max_runs: int | None
    minimum_retained: int
    grace_period_hours: int
    candidates: tuple[TemporalRunCandidate, ...]
    protected: tuple[tuple[str, tuple[str, ...]], ...]
    issues: tuple[TemporalRunRetentionIssue, ...]

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)

    @property
    def candidate_bytes(self) -> int:
        return sum(item.byte_count for item in self.candidates)

    @property
    def protected_count(self) -> int:
        return sum(len(run_ids) for _reason, run_ids in self.protected)


@dataclass(frozen=True, slots=True)
class TemporalRunRetentionReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_run_ids: tuple[str, ...]
    removed_bytes: int
    quarantined_run_ids: tuple[str, ...]
    failed_run_ids: tuple[str, ...]
    issues: tuple[TemporalRunRetentionIssue, ...]


@dataclass(frozen=True, slots=True)
class _ManifestRef:
    run_id: str
    directory_name: str
    record_ref: str


def default_temporal_results_root() -> Path:
    return get_cv_results_dir() / "temporal"


def temporal_store_lock(root: str | Path) -> threading.RLock:
    """Return the process-wide coordination lock for one temporal root."""

    key = _root_key(root)
    with _COORDINATORS_GUARD:
        lock = _ROOT_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _ROOT_LOCKS[key] = lock
        return lock


def temporal_active_writers(root: str | Path) -> set[str]:
    """Return the shared writer set; callers mutate it under temporal_store_lock."""

    key = _root_key(root)
    with _COORDINATORS_GUARD:
        active = _ACTIVE_WRITERS.get(key)
        if active is None:
            active = set()
            _ACTIVE_WRITERS[key] = active
        return active


def temporal_active_readers(root: str | Path) -> dict[str, set[str]]:
    """Return the shared reader-lease map under ``temporal_store_lock``."""

    key = _root_key(root)
    with _COORDINATORS_GUARD:
        active = _ACTIVE_READERS.get(key)
        if active is None:
            active = {}
            _ACTIVE_READERS[key] = active
        return active


def acquire_temporal_run_reader_lease(
    temporal_root: str | Path,
    run_id: str,
) -> TemporalRunReaderLease:
    root = _absolute_lexical(Path(temporal_root))
    normalized_run_id = str(run_id or "").strip()
    if (
        not normalized_run_id
        or len(normalized_run_id) > 512
        or any(item in normalized_run_id for item in ("/", "\\", "\x00"))
    ):
        raise ValueError("Temporal reader lease run_id is invalid.")
    lease_id = f"reader_{uuid4().hex}"
    lock = temporal_store_lock(root)
    with lock:
        if not root.exists():
            raise LookupError(
                f"Temporal run {normalized_run_id!r} is unavailable."
            )
        _assert_plain_directory(
            root,
            root=root,
            label="temporal results root",
        )
        _generation, _rows, _raw, _payload, refs, valid = _root_state(root)
        if not valid or normalized_run_id not in {
            item.run_id for item in refs
        }:
            raise LookupError(
                f"Temporal run {normalized_run_id!r} is unavailable."
            )
        temporal_active_readers(root).setdefault(
            normalized_run_id,
            set(),
        ).add(lease_id)
    return TemporalRunReaderLease(root, normalized_run_id, lease_id)


def temporal_protected_run_ids(root: str | Path) -> tuple[str, ...]:
    lock = temporal_store_lock(root)
    with lock:
        return tuple(sorted(temporal_active_readers(root)))


def preview_temporal_run_prune(
    temporal_root: str | Path | None = None,
    *,
    max_age_days: int | None = None,
    max_runs: int | None = None,
    minimum_retained: int = 1,
    grace_period_hours: int = 24,
    protected_run_ids: Iterable[str] = (),
    now: float | None = None,
    ttl_seconds: float = 300.0,
) -> TemporalRunRetentionPlan:
    """Build a plan for terminal, manifest-owned and inactive temporal runs."""

    normalized_age = _optional_non_negative_int(
        max_age_days,
        field_name="max_age_days",
    )
    normalized_count = _optional_non_negative_int(
        max_runs,
        field_name="max_runs",
    )
    if normalized_age is None and normalized_count is None:
        raise ValueError("At least one temporal-run retention limit is required.")
    root = _absolute_lexical(
        Path(temporal_root)
        if temporal_root is not None
        else default_temporal_results_root()
    )
    reference_timestamp = float(time.time() if now is None else now)
    minimum = max(0, int(minimum_retained))
    grace_hours = max(0, int(grace_period_hours))
    explicitly_protected = {
        str(item or "").strip()
        for item in protected_run_ids
        if str(item or "").strip()
    }

    lock = temporal_store_lock(root)
    with lock:
        active = set(temporal_active_writers(root))
        active_readers = set(temporal_active_readers(root))
        (
            generation,
            all_run_ids,
            terminal,
            protected,
            issues,
        ) = _inventory_runs(root, active_run_ids=active)

    if terminal:
        latest = max(
            terminal,
            key=lambda item: (item.updated_at, item.run_id),
        )
        explicitly_protected.add(latest.run_id)

    eligible: list[TemporalRunCandidate] = []
    for item in terminal:
        if item.run_id in active_readers:
            _protect(protected, "active_reader", item.run_id)
        elif item.run_id in explicitly_protected:
            _protect(protected, "latest_or_explicit", item.run_id)
        elif (
            item.updated_at
            >= reference_timestamp - grace_hours * 3600
        ):
            _protect(protected, "grace_period", item.run_id)
        else:
            eligible.append(item)

    eligible.sort(
        key=lambda item: (item.updated_at, item.run_id),
        reverse=True,
    )
    retained_by_count = (
        {item.run_id for item in eligible[:normalized_count]}
        if normalized_count is not None
        else None
    )
    cutoff = (
        reference_timestamp - normalized_age * 24 * 60 * 60
        if normalized_age is not None
        else None
    )
    proposed = [
        item
        for item in eligible
        if (
            (cutoff is not None and item.updated_at < cutoff)
            or (
                retained_by_count is not None
                and item.run_id not in retained_by_count
            )
        )
    ]
    proposed.sort(key=lambda item: (item.updated_at, item.run_id))
    maximum_removals = max(0, len(all_run_ids) - minimum)
    candidates = tuple(proposed[:maximum_removals])
    for item in proposed[maximum_removals:]:
        _protect(protected, "minimum_retained", item.run_id)

    protected_rows = tuple(
        (reason, tuple(sorted(run_ids)))
        for reason, run_ids in sorted(protected.items())
    )
    root_id = _path_identity(root)
    digest = _plan_digest(
        root_id=root_id,
        generation=generation,
        max_age_days=normalized_age,
        max_runs=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        reference_timestamp=reference_timestamp,
        candidates=candidates,
    )
    return TemporalRunRetentionPlan(
        plan_id=f"temporal_run_prune_{uuid4().hex}",
        root_id=root_id,
        generation=generation,
        digest=digest,
        reference_timestamp=reference_timestamp,
        expires_at=reference_timestamp + max(1.0, float(ttl_seconds)),
        max_age_days=normalized_age,
        max_runs=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        candidates=candidates,
        protected=protected_rows,
        issues=tuple(issues),
    )


def execute_temporal_run_prune(
    plan: TemporalRunRetentionPlan,
    temporal_root: str | Path | None = None,
    *,
    now: float | None = None,
) -> TemporalRunRetentionReceipt:
    """Remove exact inactive candidates and atomically repair the run manifest."""

    if not isinstance(plan, TemporalRunRetentionPlan):
        raise TypeError("Temporal cleanup requires TemporalRunRetentionPlan.")
    root = _absolute_lexical(
        Path(temporal_root)
        if temporal_root is not None
        else default_temporal_results_root()
    )
    if _path_identity(root) != plan.root_id:
        raise TemporalRunRetentionError(
            "Temporal cleanup plan belongs to another results root."
        )
    started_at = float(time.time() if now is None else now)
    if started_at > plan.expires_at:
        raise TemporalRunPlanExpiredError(
            "Temporal cleanup plan has expired."
        )

    lock = temporal_store_lock(root)
    with lock:
        if not root.exists():
            if not plan.candidates and plan.generation == _empty_generation():
                return _empty_receipt(plan.plan_id, started_at)
            raise TemporalRunStoreChangedError(
                "Temporal results root changed after cleanup preview."
            )
        _assert_plain_directory(root, root=root, label="temporal results root")
        active = set(temporal_active_writers(root))
        active.update(temporal_active_readers(root))
        if any(item.run_id in active for item in plan.candidates):
            raise TemporalRunStoreChangedError(
                "A temporal cleanup candidate became active."
            )
        generation, _rows, _raw, payload, refs, valid = _root_state(root)
        if not valid or generation != plan.generation:
            raise TemporalRunStoreChangedError(
                "Temporal run set changed after cleanup preview."
            )
        refs_by_id = {item.run_id: item for item in refs}
        for candidate in plan.candidates:
            reference = refs_by_id.get(candidate.run_id)
            if (
                reference is None
                or reference.directory_name != candidate.directory_name
            ):
                raise TemporalRunStoreChangedError(
                    "Temporal run manifest changed after cleanup preview."
                )
            run_dir = root / _RUNS_DIRECTORY_NAME / candidate.directory_name
            _assert_plain_directory(
                run_dir,
                root=root,
                label="temporal run candidate",
            )
            status, updated_at = _owned_run_state(
                run_dir,
                expected_run_id=candidate.run_id,
            )
            generation_now, byte_count = _tree_generation(run_dir)
            if (
                status not in _TERMINAL_STATUSES
                or updated_at != candidate.updated_at
                or generation_now != candidate.generation
                or byte_count != candidate.byte_count
            ):
                raise TemporalRunStoreChangedError(
                    f"Temporal run {candidate.run_id!r} changed "
                    "after cleanup preview."
                )
        if (
            _plan_digest(
                root_id=plan.root_id,
                generation=plan.generation,
                max_age_days=plan.max_age_days,
                max_runs=plan.max_runs,
                minimum_retained=plan.minimum_retained,
                grace_period_hours=plan.grace_period_hours,
                reference_timestamp=plan.reference_timestamp,
                candidates=plan.candidates,
            )
            != plan.digest
        ):
            raise TemporalRunStoreChangedError(
                "Temporal cleanup plan digest is invalid."
            )

        quarantine_root = root / _QUARANTINE_NAME
        moves: list[tuple[TemporalRunCandidate, Path]] = []
        try:
            for candidate in plan.candidates:
                source = (
                    root
                    / _RUNS_DIRECTORY_NAME
                    / candidate.directory_name
                )
                target = quarantine_root / (
                    f"{candidate.directory_name}--{uuid4().hex}.gc"
                )
                quarantine_root.mkdir(parents=True, exist_ok=True)
                _assert_plain_directory(
                    quarantine_root,
                    root=root,
                    label="temporal retention quarantine",
                )
                os.replace(source, target)
                moves.append((candidate, target))
                generation_now, byte_count = _tree_generation(target)
                if (
                    generation_now != candidate.generation
                    or byte_count != candidate.byte_count
                ):
                    raise TemporalRunStoreChangedError(
                        "Temporal run changed while entering quarantine."
                    )
            if moves:
                _write_manifest_without(
                    root,
                    payload,
                    {candidate.run_id for candidate, _target in moves},
                )
        except Exception:
            _restore_quarantined_runs(root, moves)
            raise

        removed: list[str] = []
        quarantined: list[str] = []
        issues: list[TemporalRunRetentionIssue] = []
        removed_bytes = 0
        for candidate, target in moves:
            try:
                shutil.rmtree(target)
                removed.append(candidate.run_id)
                removed_bytes += candidate.byte_count
            except Exception:
                quarantined.append(candidate.run_id)
                issues.append(
                    TemporalRunRetentionIssue(
                        "quarantine_delete_failed",
                        candidate.run_id,
                    )
                )
        try:
            quarantine_root.rmdir()
        except OSError:
            pass

    return TemporalRunRetentionReceipt(
        plan_id=plan.plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_run_ids=tuple(removed),
        removed_bytes=removed_bytes,
        quarantined_run_ids=tuple(quarantined),
        failed_run_ids=(),
        issues=tuple(issues),
    )


def _inventory_runs(
    root: Path,
    *,
    active_run_ids: set[str],
) -> tuple[
    str,
    list[str],
    list[TemporalRunCandidate],
    dict[str, list[str]],
    list[TemporalRunRetentionIssue],
]:
    if not root.exists():
        return _empty_generation(), [], [], {}, []
    _assert_plain_directory(root, root=root, label="temporal results root")
    generation, rows, _raw, _payload, refs, manifest_valid = _root_state(root)
    protected: dict[str, list[str]] = {}
    issues: list[TemporalRunRetentionIssue] = []
    all_run_ids: list[str] = []
    terminal: list[TemporalRunCandidate] = []
    directory_names = {
        name for name, kind in rows if kind == "directory"
    }
    if not manifest_valid:
        for directory_name in sorted(directory_names):
            all_run_ids.append(directory_name)
            _protect(protected, "manifest_invalid", directory_name)
        issues.append(TemporalRunRetentionIssue("temporal_manifest_invalid"))
        return generation, all_run_ids, terminal, protected, issues

    referenced_directories = {item.directory_name for item in refs}
    for directory_name in sorted(directory_names - referenced_directories):
        all_run_ids.append(directory_name)
        _protect(protected, "unregistered_run", directory_name)
        issues.append(
            TemporalRunRetentionIssue(
                "unregistered_run_directory",
                directory_name,
            )
        )
    for name, kind in rows:
        if kind != "directory":
            issues.append(
                TemporalRunRetentionIssue(
                    "unsupported_runs_entry",
                    name,
                )
            )

    for reference in refs:
        all_run_ids.append(reference.run_id)
        run_dir = root / _RUNS_DIRECTORY_NAME / reference.directory_name
        try:
            _assert_plain_directory(
                run_dir,
                root=root,
                label="temporal run",
            )
            status, updated_at = _owned_run_state(
                run_dir,
                expected_run_id=reference.run_id,
            )
            if status is None or updated_at is None:
                raise TemporalRunRetentionError(
                    "Temporal run record is invalid."
                )
            if reference.run_id in active_run_ids:
                _protect(protected, "active_writer", reference.run_id)
                continue
            if status in _NON_TERMINAL_STATUSES:
                _protect(protected, "non_terminal", reference.run_id)
                continue
            if status not in _TERMINAL_STATUSES:
                _protect(protected, "unknown_status", reference.run_id)
                continue
            run_generation, byte_count = _tree_generation(run_dir)
            terminal.append(
                TemporalRunCandidate(
                    run_id=reference.run_id,
                    directory_name=reference.directory_name,
                    generation=run_generation,
                    byte_count=byte_count,
                    updated_at=updated_at,
                )
            )
        except Exception:
            issues.append(
                TemporalRunRetentionIssue(
                    "temporal_run_inventory_failed",
                    reference.run_id,
                )
            )
            _protect(protected, "inventory_error", reference.run_id)
    return generation, all_run_ids, terminal, protected, issues


def _root_state(
    root: Path,
) -> tuple[
    str,
    list[tuple[str, str]],
    bytes,
    dict,
    tuple[_ManifestRef, ...],
    bool,
]:
    runs_root = root / _RUNS_DIRECTORY_NAME
    rows: list[tuple[str, str]] = []
    if runs_root.exists():
        _assert_plain_directory(
            runs_root,
            root=root,
            label="temporal runs root",
        )
        with os.scandir(runs_root) as entries:
            children = sorted(entries, key=lambda item: item.name)
        for entry in children:
            info = entry.stat(follow_symlinks=False)
            if entry.is_symlink() or _is_reparse(info):
                kind = "unsafe"
            elif stat.S_ISDIR(info.st_mode):
                kind = "directory"
            elif stat.S_ISREG(info.st_mode):
                kind = "file"
            else:
                kind = "other"
            rows.append((entry.name, kind))

    raw, payload, refs, valid = _read_manifest(root / _MANIFEST_NAME)
    if not raw and not (root / _MANIFEST_NAME).exists():
        valid = not rows
    digest = hashlib.sha256()
    digest.update(hashlib.sha256(raw).digest())
    for name, kind in rows:
        digest.update(f"{kind}:{name}\n".encode("utf-8"))
    return (
        "sha256:" + digest.hexdigest(),
        rows,
        raw,
        payload,
        refs,
        valid,
    )


def _read_manifest(
    path: Path,
) -> tuple[bytes, dict, tuple[_ManifestRef, ...], bool]:
    payload = _bounded_json_object(path)
    if payload is None:
        return b"", {}, (), False
    try:
        raw = path.read_bytes()
    except OSError:
        return b"", {}, (), False
    if int(payload.get("schema_version", 0)) != 1:
        return raw, payload, (), False
    raw_refs = payload.get("run_refs")
    if not isinstance(raw_refs, list) or len(raw_refs) > _MAX_RUNS:
        return raw, payload, (), False
    refs: list[_ManifestRef] = []
    run_ids: set[str] = set()
    directory_names: set[str] = set()
    for item in raw_refs:
        if not isinstance(item, dict):
            return raw, payload, (), False
        run_id = str(item.get("run_id") or "").strip()
        record_ref = str(item.get("record") or "").replace("\\", "/").strip()
        path_ref = PurePosixPath(record_ref)
        if (
            not run_id
            or path_ref.is_absolute()
            or len(path_ref.parts) != 3
            or path_ref.parts[0] != _RUNS_DIRECTORY_NAME
            or path_ref.parts[2] != _RUN_RECORD_NAME
            or any(part in {"", ".", ".."} for part in path_ref.parts)
            or any(":" in part for part in path_ref.parts)
        ):
            return raw, payload, (), False
        directory_name = path_ref.parts[1]
        if run_id in run_ids or directory_name in directory_names:
            return raw, payload, (), False
        run_ids.add(run_id)
        directory_names.add(directory_name)
        refs.append(
            _ManifestRef(
                run_id=run_id,
                directory_name=directory_name,
                record_ref=record_ref,
            )
        )
    return raw, payload, tuple(refs), True


def _owned_run_state(
    run_dir: Path,
    *,
    expected_run_id: str,
) -> tuple[str | None, float | None]:
    path = run_dir / _RUN_RECORD_NAME
    payload = _bounded_json_object(path)
    if payload is None:
        return None, None
    if str(payload.get("run_id") or "").strip() != expected_run_id:
        return None, None
    status = str(payload.get("status") or "").strip()
    if not status:
        return None, None
    try:
        info = path.stat()
    except OSError:
        return None, None
    return status, float(info.st_mtime)


def _write_manifest_without(
    root: Path,
    payload: dict,
    removed_run_ids: set[str],
) -> None:
    raw_refs = payload.get("run_refs")
    if not isinstance(raw_refs, list):
        raise TemporalRunRetentionError(
            "Temporal run manifest is invalid."
        )
    retained = [
        item
        for item in raw_refs
        if (
            isinstance(item, dict)
            and str(item.get("run_id") or "") not in removed_run_ids
        )
    ]
    if len(raw_refs) - len(retained) != len(removed_run_ids):
        raise TemporalRunStoreChangedError(
            "Temporal run manifest candidate count changed."
        )
    updated = dict(payload)
    updated["run_refs"] = retained
    _write_json_atomic(root / _MANIFEST_NAME, updated)


def _restore_quarantined_runs(
    root: Path,
    moves: list[tuple[TemporalRunCandidate, Path]],
) -> None:
    failures: list[str] = []
    for candidate, target in reversed(moves):
        source = root / _RUNS_DIRECTORY_NAME / candidate.directory_name
        try:
            if target.exists() and not source.exists():
                os.replace(target, source)
        except Exception:
            failures.append(candidate.run_id)
    if failures:
        raise TemporalRunRetentionError(
            "Failed to restore temporal quarantine for: "
            + ", ".join(sorted(failures))
        )


def _write_json_atomic(path: Path, payload: dict) -> None:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _bounded_json_object(path: Path) -> dict | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse(info)
        or info.st_size < 0
        or info.st_size > _MAX_JSON_BYTES
    ):
        return None
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if len(raw) != info.st_size or not isinstance(payload, dict):
        return None
    return payload


def _tree_generation(path: Path) -> tuple[str, int]:
    _assert_plain_directory(path, root=path.parent, label="temporal run")
    digest = hashlib.sha256()
    entry_count = 0
    byte_count = 0
    pending = [path]
    while pending:
        parent = pending.pop()
        with os.scandir(parent) as entries:
            children = sorted(entries, key=lambda item: item.name)
        for entry in children:
            info = entry.stat(follow_symlinks=False)
            if entry.is_symlink() or _is_reparse(info):
                raise TemporalRunRetentionError(
                    "Temporal run contains a symlink/reparse point."
                )
            item = Path(entry.path)
            relative = item.relative_to(path).as_posix()
            entry_count += 1
            if entry_count > _MAX_TREE_ENTRIES:
                raise TemporalRunRetentionError(
                    "Temporal run exceeds the entry limit."
                )
            if stat.S_ISDIR(info.st_mode):
                digest.update(f"d:{relative}\n".encode("utf-8"))
                pending.append(item)
            elif stat.S_ISREG(info.st_mode):
                byte_count += max(0, int(info.st_size))
                if byte_count > _MAX_TREE_BYTES:
                    raise TemporalRunRetentionError(
                        "Temporal run exceeds the byte limit."
                    )
                digest.update(
                    (
                        f"f:{relative}:{int(info.st_size)}:"
                        f"{int(info.st_mtime_ns)}\n"
                    ).encode("utf-8")
                )
            else:
                raise TemporalRunRetentionError(
                    "Temporal run contains a non-regular entry."
                )
    return "sha256:" + digest.hexdigest(), byte_count


def _assert_plain_directory(path: Path, *, root: Path, label: str) -> None:
    absolute_root = _absolute_lexical(root)
    absolute_path = _absolute_lexical(path)
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise TemporalRunRetentionError(
            f"{label} escapes its storage root."
        ) from exc
    current = absolute_root
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise TemporalRunRetentionError(
                f"{label} does not exist."
            ) from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse(info)
        ):
            raise TemporalRunRetentionError(
                f"{label} is not a plain directory."
            )


def _plan_digest(
    *,
    root_id: str,
    generation: str,
    max_age_days: int | None,
    max_runs: int | None,
    minimum_retained: int,
    grace_period_hours: int,
    reference_timestamp: float,
    candidates: Iterable[TemporalRunCandidate],
) -> str:
    payload = {
        "root_id": root_id,
        "generation": generation,
        "max_age_days": max_age_days,
        "max_runs": max_runs,
        "minimum_retained": minimum_retained,
        "grace_period_hours": grace_period_hours,
        "reference_timestamp": reference_timestamp,
        "candidates": [
            {
                "run_id": item.run_id,
                "directory_name": item.directory_name,
                "generation": item.generation,
                "byte_count": item.byte_count,
                "updated_at": item.updated_at,
            }
            for item in candidates
        ],
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _empty_receipt(
    plan_id: str,
    started_at: float,
) -> TemporalRunRetentionReceipt:
    return TemporalRunRetentionReceipt(
        plan_id=plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_run_ids=(),
        removed_bytes=0,
        quarantined_run_ids=(),
        failed_run_ids=(),
        issues=(),
    )


def _protect(
    protected: dict[str, list[str]],
    reason: str,
    run_id: str,
) -> None:
    protected.setdefault(reason, []).append(run_id)


def _root_key(root: str | Path) -> str:
    return str(_absolute_lexical(Path(root))).casefold()


def _path_identity(path: Path) -> str:
    return "sha256:" + hashlib.sha256(
        _root_key(path).encode("utf-8")
    ).hexdigest()


def _absolute_lexical(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _empty_generation() -> str:
    return "sha256:" + hashlib.sha256(b"").hexdigest()


def _is_reparse(info: os.stat_result) -> bool:
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    return bool(attributes & _REPARSE_POINT)


def _optional_non_negative_int(
    value: int | None,
    *,
    field_name: str,
) -> int | None:
    if value is None:
        return None
    normalized = int(value)
    if normalized < 0:
        raise ValueError(f"{field_name} must be non-negative or None.")
    return normalized


__all__ = [
    "TemporalRunReaderLease",
    "TemporalRunCandidate",
    "TemporalRunPlanExpiredError",
    "TemporalRunRetentionError",
    "TemporalRunRetentionIssue",
    "TemporalRunRetentionPlan",
    "TemporalRunRetentionReceipt",
    "TemporalRunStoreChangedError",
    "default_temporal_results_root",
    "acquire_temporal_run_reader_lease",
    "execute_temporal_run_prune",
    "preview_temporal_run_prune",
    "temporal_active_writers",
    "temporal_active_readers",
    "temporal_protected_run_ids",
    "temporal_store_lock",
]
