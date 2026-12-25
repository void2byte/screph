"""Safe, previewable retention for application-owned rotated log files."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Iterable, Iterator
from uuid import uuid4

from utils.app_paths import get_runtime_file


_MAX_LOG_FILE_BYTES = 256 * 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}
_DEFAULT_ROTATING_BASE_NAMES = frozenset({"log.txt"})


class LogRetentionError(RuntimeError):
    pass


class LogRetentionPlanExpiredError(LogRetentionError):
    pass


class LogStoreChangedError(LogRetentionError):
    pass


@dataclass(frozen=True, slots=True)
class LogRetentionIssue:
    code: str
    file_name: str = ""


@dataclass(frozen=True, slots=True)
class LogRetentionCandidate:
    file_name: str
    generation: str
    byte_count: int
    updated_at: float


@dataclass(frozen=True, slots=True)
class LogRetentionPlan:
    plan_id: str
    root_id: str
    generation: str
    digest: str
    reference_timestamp: float
    expires_at: float
    max_age_days: int | None
    max_files: int | None
    minimum_retained: int
    grace_period_hours: int
    candidates: tuple[LogRetentionCandidate, ...]
    protected: tuple[tuple[str, tuple[str, ...]], ...]
    issues: tuple[LogRetentionIssue, ...]

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)

    @property
    def candidate_bytes(self) -> int:
        return sum(item.byte_count for item in self.candidates)

    @property
    def protected_count(self) -> int:
        return sum(len(file_names) for _reason, file_names in self.protected)


@dataclass(frozen=True, slots=True)
class LogRetentionReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_file_names: tuple[str, ...]
    removed_bytes: int
    quarantined_file_names: tuple[str, ...]
    failed_file_names: tuple[str, ...]
    issues: tuple[LogRetentionIssue, ...]


def default_logs_root() -> Path:
    return get_runtime_file("logs")


def preview_rotated_log_prune(
    logs_root: str | Path | None = None,
    *,
    max_age_days: int | None = None,
    max_files: int | None = None,
    minimum_retained: int = 1,
    grace_period_hours: int = 24,
    now: float | None = None,
    ttl_seconds: float = 300.0,
) -> LogRetentionPlan:
    """Build a no-write cleanup plan for proven rotating-log backups."""

    normalized_age = _optional_non_negative_int(
        max_age_days,
        field_name="max_age_days",
    )
    normalized_count = _optional_non_negative_int(
        max_files,
        field_name="max_files",
    )
    if normalized_age is None and normalized_count is None:
        raise ValueError("At least one rotated-log retention limit is required.")

    root = _absolute_lexical(
        Path(logs_root) if logs_root is not None else default_logs_root()
    )
    reference_timestamp = float(time.time() if now is None else now)
    lifetime = float(ttl_seconds)
    if not math.isfinite(reference_timestamp) or not math.isfinite(lifetime) or lifetime <= 0:
        raise ValueError("Log cleanup timestamps must be finite and TTL must be positive.")
    minimum = max(0, int(minimum_retained))
    grace_hours = max(0, int(grace_period_hours))

    with _retention_lock(root), _active_file_handler_guard(root) as active:
        (
            generation,
            all_managed_names,
            eligible,
            protected,
            issues,
        ) = _inventory_logs(
            root,
            active_paths=active.paths,
            rotating_base_names=active.rotating_base_names,
            reference_timestamp=reference_timestamp,
            grace_period_hours=grace_hours,
        )

    eligible.sort(
        key=lambda item: (item.updated_at, item.file_name),
        reverse=True,
    )
    retained_by_count = (
        {item.file_name for item in eligible[:normalized_count]}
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
                and item.file_name not in retained_by_count
            )
        )
    ]
    proposed.sort(key=lambda item: (item.updated_at, item.file_name))
    maximum_removals = max(0, len(all_managed_names) - minimum)
    candidates = tuple(proposed[:maximum_removals])
    for item in proposed[maximum_removals:]:
        _protect(protected, "minimum_retained", item.file_name)

    protected_rows = tuple(
        (reason, tuple(sorted(file_names)))
        for reason, file_names in sorted(protected.items())
    )
    root_id = _path_identity(root)
    digest = _plan_digest(
        root_id=root_id,
        generation=generation,
        max_age_days=normalized_age,
        max_files=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        reference_timestamp=reference_timestamp,
        candidates=candidates,
    )
    return LogRetentionPlan(
        plan_id=f"rotated_log_prune_{uuid4().hex}",
        root_id=root_id,
        generation=generation,
        digest=digest,
        reference_timestamp=reference_timestamp,
        expires_at=reference_timestamp + lifetime,
        max_age_days=normalized_age,
        max_files=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        candidates=candidates,
        protected=protected_rows,
        issues=tuple(issues),
    )


def execute_rotated_log_prune(
    plan: LogRetentionPlan,
    logs_root: str | Path | None = None,
    *,
    now: float | None = None,
) -> LogRetentionReceipt:
    """Delete only unchanged candidates while active log handlers are locked."""

    if not isinstance(plan, LogRetentionPlan):
        raise TypeError("Rotated-log cleanup requires LogRetentionPlan.")
    root = _absolute_lexical(
        Path(logs_root) if logs_root is not None else default_logs_root()
    )
    if _path_identity(root) != plan.root_id:
        raise LogRetentionError(
            "Rotated-log cleanup plan belongs to another logs root."
        )
    started_at = float(time.time() if now is None else now)
    if not math.isfinite(started_at) or not math.isfinite(plan.expires_at):
        raise LogRetentionError("Log cleanup timestamps must be finite.")
    if started_at > plan.expires_at:
        raise LogRetentionPlanExpiredError(
            "Rotated-log cleanup plan has expired."
        )

    removed: list[str] = []
    quarantined: list[str] = []
    failed: list[str] = []
    issues: list[LogRetentionIssue] = []
    removed_bytes = 0

    with _retention_lock(root), _active_file_handler_guard(root) as active:
        if not root.exists():
            if not plan.candidates and plan.generation == _empty_generation():
                return LogRetentionReceipt(
                    plan_id=plan.plan_id,
                    started_at=started_at,
                    completed_at=time.time(),
                    removed_file_names=(),
                    removed_bytes=0,
                    quarantined_file_names=(),
                    failed_file_names=(),
                    issues=(),
                )
            raise LogStoreChangedError(
                "Logs root changed after cleanup preview."
            )
        _assert_plain_directory(root, root=root, label="logs root")
        (
            generation,
            _all_managed_names,
            _eligible,
            _protected,
            _inventory_issues,
        ) = _inventory_logs(
            root,
            active_paths=active.paths,
            rotating_base_names=active.rotating_base_names,
            reference_timestamp=plan.reference_timestamp,
            grace_period_hours=plan.grace_period_hours,
        )
        if generation != plan.generation:
            raise LogStoreChangedError(
                "Rotated-log set changed after cleanup preview."
            )
        for candidate in plan.candidates:
            source = root / candidate.file_name
            if _absolute_lexical(source) in active.paths:
                raise LogStoreChangedError(
                    "A rotated-log candidate became an active log file."
                )
            generation_now, byte_count = _file_generation(
                source,
                root=root,
            )
            if (
                generation_now != candidate.generation
                or byte_count != candidate.byte_count
            ):
                raise LogStoreChangedError(
                    f"Rotated log {candidate.file_name!r} changed "
                    "after cleanup preview."
                )
        if (
            _plan_digest(
                root_id=plan.root_id,
                generation=plan.generation,
                max_age_days=plan.max_age_days,
                max_files=plan.max_files,
                minimum_retained=plan.minimum_retained,
                grace_period_hours=plan.grace_period_hours,
                reference_timestamp=plan.reference_timestamp,
                candidates=plan.candidates,
            )
            != plan.digest
        ):
            raise LogStoreChangedError(
                "Rotated-log cleanup plan digest is invalid."
            )

        quarantine_root = root / ".retention_quarantine"
        for candidate in plan.candidates:
            source = root / candidate.file_name
            target = quarantine_root / (
                f"{candidate.file_name}--{uuid4().hex}.gc"
            )
            moved_to_quarantine = False
            try:
                quarantine_root.mkdir(parents=True, exist_ok=True)
                _assert_plain_directory(
                    quarantine_root,
                    root=root,
                    label="log retention quarantine",
                )
                os.replace(source, target)
                moved_to_quarantine = True
                generation_now, byte_count = _file_generation(
                    target,
                    root=quarantine_root,
                )
                if (
                    generation_now != candidate.generation
                    or byte_count != candidate.byte_count
                ):
                    quarantined.append(candidate.file_name)
                    issues.append(
                        LogRetentionIssue(
                            "quarantine_generation_changed",
                            candidate.file_name,
                        )
                    )
                    continue
                try:
                    target.unlink()
                except OSError:
                    quarantined.append(candidate.file_name)
                    issues.append(
                        LogRetentionIssue(
                            "quarantine_delete_failed",
                            candidate.file_name,
                        )
                    )
                    continue
                removed.append(candidate.file_name)
                removed_bytes += candidate.byte_count
            except Exception:
                if moved_to_quarantine:
                    quarantined.append(candidate.file_name)
                    issues.append(
                        LogRetentionIssue(
                            "quarantine_validation_failed",
                            candidate.file_name,
                        )
                    )
                else:
                    failed.append(candidate.file_name)
                    issues.append(
                        LogRetentionIssue(
                            "rotated_log_remove_failed",
                            candidate.file_name,
                        )
                    )
        try:
            quarantine_root.rmdir()
        except OSError:
            pass

    return LogRetentionReceipt(
        plan_id=plan.plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_file_names=tuple(removed),
        removed_bytes=removed_bytes,
        quarantined_file_names=tuple(quarantined),
        failed_file_names=tuple(failed),
        issues=tuple(issues),
    )


@dataclass(frozen=True, slots=True)
class _ActiveFileHandlers:
    paths: frozenset[Path]
    rotating_base_names: frozenset[str]


@contextmanager
def _active_file_handler_guard(
    root: Path,
) -> Iterator[_ActiveFileHandlers]:
    handlers = _file_handlers_for_root(root)
    acquired: list[logging.Handler] = []
    try:
        for handler in handlers:
            handler.acquire()
            acquired.append(handler)
        paths = frozenset(
            _absolute_lexical(Path(handler.baseFilename))
            for handler in handlers
            if str(getattr(handler, "baseFilename", "") or "").strip()
        )
        base_names = {
            path.name
            for path in paths
            if path.parent == root
        }
        base_names.update(_DEFAULT_ROTATING_BASE_NAMES)
        yield _ActiveFileHandlers(
            paths=paths,
            rotating_base_names=frozenset(base_names),
        )
    finally:
        for handler in reversed(acquired):
            handler.release()


def _file_handlers_for_root(root: Path) -> tuple[logging.FileHandler, ...]:
    loggers: list[logging.Logger] = [logging.getLogger()]
    registry = logging.root.manager.loggerDict.copy()
    managed_loggers = tuple(value for value in registry.values() if isinstance(value, logging.Logger))
    loggers.extend(managed_loggers)

    result: list[logging.FileHandler] = []
    seen: set[int] = set()
    for logger in loggers:
        for handler in tuple(getattr(logger, "handlers", ())):
            if (
                not isinstance(handler, logging.FileHandler)
                or id(handler) in seen
            ):
                continue
            raw_path = str(
                getattr(handler, "baseFilename", "") or ""
            ).strip()
            if not raw_path:
                continue
            path = _absolute_lexical(Path(raw_path))
            if path.parent != root:
                continue
            seen.add(id(handler))
            result.append(handler)
    return tuple(sorted(result, key=id))


def _inventory_logs(
    root: Path,
    *,
    active_paths: frozenset[Path],
    rotating_base_names: frozenset[str],
    reference_timestamp: float,
    grace_period_hours: int,
) -> tuple[
    str,
    list[str],
    list[LogRetentionCandidate],
    dict[str, list[str]],
    list[LogRetentionIssue],
]:
    if not root.exists():
        return _empty_generation(), [], [], {}, []
    _assert_plain_directory(root, root=root, label="logs root")

    digest = hashlib.sha256()
    all_managed_names: list[str] = []
    eligible: list[LogRetentionCandidate] = []
    protected: dict[str, list[str]] = {}
    issues: list[LogRetentionIssue] = []
    with os.scandir(root) as entries:
        children = sorted(entries, key=lambda item: item.name)
    for entry in children:
        if entry.name == ".retention_quarantine":
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            digest.update(f"unreadable:{entry.name}\n".encode("utf-8"))
            issues.append(LogRetentionIssue("log_entry_unreadable", entry.name))
            continue
        if entry.is_symlink() or _is_reparse(info):
            digest.update(f"unsafe:{entry.name}\n".encode("utf-8"))
            issues.append(LogRetentionIssue("unsafe_log_entry", entry.name))
            continue
        if stat.S_ISDIR(info.st_mode):
            digest.update(f"directory:{entry.name}\n".encode("utf-8"))
            continue
        if not stat.S_ISREG(info.st_mode):
            digest.update(f"other:{entry.name}\n".encode("utf-8"))
            issues.append(
                LogRetentionIssue("unsupported_log_entry", entry.name)
            )
            continue

        path = _absolute_lexical(Path(entry.path))
        is_rotation = _is_managed_rotation(
            entry.name,
            rotating_base_names,
        )
        if not is_rotation:
            digest.update(f"file:{entry.name}\n".encode("utf-8"))
            if path in active_paths or entry.name in rotating_base_names:
                _protect(protected, "current_log", entry.name)
            elif _looks_like_log(entry.name):
                _protect(protected, "unmanaged_log", entry.name)
                issues.append(
                    LogRetentionIssue(
                        "unmanaged_log_protected",
                        entry.name,
                    )
                )
            continue

        all_managed_names.append(entry.name)
        try:
            file_generation, byte_count = _file_generation(
                path,
                root=root,
            )
        except LogRetentionError:
            digest.update(
                (
                    f"managed_invalid:{entry.name}:{int(info.st_size)}:"
                    f"{int(info.st_mtime_ns)}\n"
                ).encode("utf-8")
            )
            _protect(protected, "invalid_managed_log", entry.name)
            issues.append(
                LogRetentionIssue("managed_log_invalid", entry.name)
            )
            continue
        digest.update(
            f"managed:{entry.name}:{file_generation}\n".encode("utf-8")
        )
        if path in active_paths:
            _protect(protected, "active_log", entry.name)
            continue
        updated_at = float(info.st_mtime)
        if (
            updated_at
            >= reference_timestamp - grace_period_hours * 3600
        ):
            _protect(protected, "grace_period", entry.name)
            continue
        eligible.append(
            LogRetentionCandidate(
                file_name=entry.name,
                generation=file_generation,
                byte_count=byte_count,
                updated_at=updated_at,
            )
        )
    return (
        "sha256:" + digest.hexdigest(),
        all_managed_names,
        eligible,
        protected,
        issues,
    )


def _file_generation(path: Path, *, root: Path) -> tuple[str, int]:
    absolute_root = _absolute_lexical(root)
    absolute_path = _absolute_lexical(path)
    if absolute_path.parent != absolute_root:
        raise LogRetentionError("Log file escapes its storage root.")
    try:
        info_before = absolute_path.lstat()
    except OSError as exc:
        raise LogRetentionError("Log file is unavailable.") from exc
    if (
        not stat.S_ISREG(info_before.st_mode)
        or stat.S_ISLNK(info_before.st_mode)
        or _is_reparse(info_before)
        or info_before.st_size < 0
        or info_before.st_size > _MAX_LOG_FILE_BYTES
    ):
        raise LogRetentionError(
            "Log file is not a bounded regular file."
        )
    digest = hashlib.sha256()
    def identity(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    try:
        with absolute_path.open("rb") as handle:
            if identity(os.fstat(handle.fileno())) != identity(info_before):
                raise LogStoreChangedError("Log file was replaced before reading.")
            remaining = info_before.st_size + 1
            received = 0
            while remaining:
                chunk = handle.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                received += len(chunk)
                if received > info_before.st_size:
                    raise LogStoreChangedError("Log file grew while being read.")
                digest.update(chunk)
            final_opened = os.fstat(handle.fileno())
        info_after = absolute_path.lstat()
    except OSError as exc:
        raise LogRetentionError("Log file cannot be read safely.") from exc
    if (
        received != info_before.st_size
        or identity(info_after) != identity(info_before)
        or identity(final_opened) != identity(info_before)
    ):
        raise LogStoreChangedError("Log file changed while being read.")
    payload = (
        f"{info_after.st_dev}:{info_after.st_ino}:{info_after.st_size}:{info_after.st_mtime_ns}:"
        f"{digest.hexdigest()}"
    )
    return (
        "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        int(info_after.st_size),
    )


def _is_managed_rotation(
    file_name: str,
    rotating_base_names: Iterable[str],
) -> bool:
    return any(
        re.fullmatch(re.escape(base_name) + r"\.[1-9][0-9]*", file_name)
        is not None
        for base_name in rotating_base_names
    )


def _looks_like_log(file_name: str) -> bool:
    lowered = file_name.lower()
    return (
        lowered.endswith(".log")
        or lowered.endswith(".txt")
        or ".log." in lowered
        or ".txt." in lowered
    )


def _assert_plain_directory(path: Path, *, root: Path, label: str) -> None:
    absolute_root = _absolute_lexical(root)
    absolute_path = _absolute_lexical(path)
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise LogRetentionError(f"{label} escapes its storage root.") from exc
    current = absolute_root
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise LogRetentionError(f"{label} does not exist.") from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse(info)
        ):
            raise LogRetentionError(
                f"{label} is not a plain directory."
            )


def _retention_lock(root: Path) -> threading.RLock:
    key = str(root).casefold()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def _protect(
    protected: dict[str, list[str]],
    reason: str,
    file_name: str,
) -> None:
    protected.setdefault(reason, []).append(file_name)


def _plan_digest(
    *,
    root_id: str,
    generation: str,
    max_age_days: int | None,
    max_files: int | None,
    minimum_retained: int,
    grace_period_hours: int,
    reference_timestamp: float,
    candidates: Iterable[LogRetentionCandidate],
) -> str:
    payload = {
        "root_id": root_id,
        "generation": generation,
        "max_age_days": max_age_days,
        "max_files": max_files,
        "minimum_retained": minimum_retained,
        "grace_period_hours": grace_period_hours,
        "reference_timestamp": reference_timestamp,
        "candidates": [
            {
                "file_name": item.file_name,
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


def _path_identity(path: Path) -> str:
    normalized = str(_absolute_lexical(path)).casefold()
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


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
    "LogRetentionCandidate",
    "LogRetentionError",
    "LogRetentionIssue",
    "LogRetentionPlan",
    "LogRetentionPlanExpiredError",
    "LogRetentionReceipt",
    "LogStoreChangedError",
    "default_logs_root",
    "execute_rotated_log_prune",
    "preview_rotated_log_prune",
]
