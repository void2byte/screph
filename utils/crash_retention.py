"""Safe, previewable retention for application-owned crash report folders."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import stat
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from uuid import uuid4

import psutil

from utils.app_paths import get_runtime_file


_MAX_METADATA_BYTES = 2 * 1024 * 1024
_MAX_TREE_ENTRIES = 50_000
_MAX_TREE_BYTES = 2 * 1024 * 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


class CrashReportRetentionError(RuntimeError):
    pass


class CrashReportPlanExpiredError(CrashReportRetentionError):
    pass


class CrashReportStoreChangedError(CrashReportRetentionError):
    pass


@dataclass(frozen=True, slots=True)
class CrashReportRetentionIssue:
    code: str
    report_id: str = ""


@dataclass(frozen=True, slots=True)
class CrashReportCandidate:
    report_id: str
    generation: str
    byte_count: int
    updated_at: float


@dataclass(frozen=True, slots=True)
class CrashReportRetentionPlan:
    plan_id: str
    root_id: str
    generation: str
    digest: str
    reference_timestamp: float
    expires_at: float
    max_age_days: int | None
    max_reports: int | None
    minimum_retained: int
    grace_period_hours: int
    candidates: tuple[CrashReportCandidate, ...]
    protected: tuple[tuple[str, tuple[str, ...]], ...]
    issues: tuple[CrashReportRetentionIssue, ...]

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)

    @property
    def candidate_bytes(self) -> int:
        return sum(item.byte_count for item in self.candidates)

    @property
    def protected_count(self) -> int:
        return sum(len(report_ids) for _reason, report_ids in self.protected)


@dataclass(frozen=True, slots=True)
class CrashReportRetentionReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_report_ids: tuple[str, ...]
    removed_bytes: int
    quarantined_report_ids: tuple[str, ...]
    failed_report_ids: tuple[str, ...]
    issues: tuple[CrashReportRetentionIssue, ...]


def default_crash_reports_root() -> Path:
    return get_runtime_file("logs", "crash_reports")


def preview_crash_report_prune(
    reports_root: str | Path | None = None,
    *,
    max_age_days: int | None = None,
    max_reports: int | None = None,
    minimum_retained: int = 1,
    grace_period_hours: int = 24,
    protected_report_ids: Iterable[str] = (),
    now: float | None = None,
    ttl_seconds: float = 300.0,
) -> CrashReportRetentionPlan:
    """Return an immutable plan without creating or changing storage."""

    normalized_age = _optional_non_negative_int(
        max_age_days,
        field_name="max_age_days",
    )
    normalized_count = _optional_non_negative_int(
        max_reports,
        field_name="max_reports",
    )
    if normalized_age is None and normalized_count is None:
        raise ValueError("At least one crash-report retention limit is required.")

    root = _absolute_lexical(
        Path(reports_root)
        if reports_root is not None
        else default_crash_reports_root()
    )
    reference_timestamp = float(time.time() if now is None else now)
    lifetime = float(ttl_seconds)
    if not math.isfinite(reference_timestamp) or not math.isfinite(lifetime) or lifetime <= 0:
        raise ValueError("Crash cleanup timestamps must be finite and TTL must be positive.")
    minimum = max(0, int(minimum_retained))
    grace_hours = max(0, int(grace_period_hours))
    explicitly_protected = {
        str(item or "").strip()
        for item in protected_report_ids
        if str(item or "").strip()
    }
    explicitly_protected.update(_active_report_ids(root))

    with _retention_lock(root):
        (
            root_generation,
            all_report_ids,
            eligible,
            protected,
            issues,
        ) = _inventory_reports(
            root,
            reference_timestamp=reference_timestamp,
            grace_period_hours=grace_hours,
            explicitly_protected=explicitly_protected,
        )

    eligible.sort(
        key=lambda item: (item.updated_at, item.report_id),
        reverse=True,
    )
    retained_by_count = (
        {item.report_id for item in eligible[:normalized_count]}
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
                and item.report_id not in retained_by_count
            )
        )
    ]
    proposed.sort(key=lambda item: (item.updated_at, item.report_id))
    maximum_removals = max(0, len(all_report_ids) - minimum)
    candidates = tuple(proposed[:maximum_removals])
    for item in proposed[maximum_removals:]:
        _protect(protected, "minimum_retained", item.report_id)

    protected_rows = tuple(
        (reason, tuple(sorted(report_ids)))
        for reason, report_ids in sorted(protected.items())
    )
    root_id = _path_identity(root)
    digest = _plan_digest(
        root_id=root_id,
        generation=root_generation,
        max_age_days=normalized_age,
        max_reports=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        reference_timestamp=reference_timestamp,
        candidates=candidates,
    )
    return CrashReportRetentionPlan(
        plan_id=f"crash_report_prune_{uuid4().hex}",
        root_id=root_id,
        generation=root_generation,
        digest=digest,
        reference_timestamp=reference_timestamp,
        expires_at=reference_timestamp + lifetime,
        max_age_days=normalized_age,
        max_reports=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        candidates=candidates,
        protected=protected_rows,
        issues=tuple(issues),
    )


def execute_crash_report_prune(
    plan: CrashReportRetentionPlan,
    reports_root: str | Path | None = None,
    *,
    now: float | None = None,
) -> CrashReportRetentionReceipt:
    """Execute only the unchanged candidates from a still-valid owner plan."""

    if not isinstance(plan, CrashReportRetentionPlan):
        raise TypeError("Crash cleanup requires CrashReportRetentionPlan.")
    root = _absolute_lexical(
        Path(reports_root)
        if reports_root is not None
        else default_crash_reports_root()
    )
    if _path_identity(root) != plan.root_id:
        raise CrashReportRetentionError(
            "Crash cleanup plan belongs to another reports root."
        )
    started_at = float(time.time() if now is None else now)
    if not math.isfinite(started_at) or not math.isfinite(plan.expires_at):
        raise CrashReportRetentionError("Crash cleanup timestamps must be finite.")
    if started_at > plan.expires_at:
        raise CrashReportPlanExpiredError("Crash cleanup plan has expired.")

    removed: list[str] = []
    quarantined: list[str] = []
    failed: list[str] = []
    issues: list[CrashReportRetentionIssue] = []
    removed_bytes = 0

    with _retention_lock(root):
        if not root.exists():
            if not plan.candidates and plan.generation == _empty_generation():
                return CrashReportRetentionReceipt(
                    plan_id=plan.plan_id,
                    started_at=started_at,
                    completed_at=time.time(),
                    removed_report_ids=(),
                    removed_bytes=0,
                    quarantined_report_ids=(),
                    failed_report_ids=(),
                    issues=(),
                )
            raise CrashReportStoreChangedError(
                "Crash reports root changed after cleanup preview."
            )
        _assert_plain_directory(root, root=root, label="crash reports root")
        current_generation, _report_ids = _root_generation(root)
        if current_generation != plan.generation:
            raise CrashReportStoreChangedError(
                "Crash report set changed after cleanup preview."
            )
        active_ids = _active_report_ids(root)
        if any(item.report_id in active_ids for item in plan.candidates):
            raise CrashReportStoreChangedError(
                "A crash report candidate became the active session."
            )
        for candidate in plan.candidates:
            report_dir = root / candidate.report_id
            _assert_plain_directory(
                report_dir,
                root=root,
                label="crash report candidate",
            )
            if _report_has_live_process(report_dir):
                raise CrashReportStoreChangedError(
                    "A crash report candidate belongs to a running process."
                )
            generation, byte_count = _tree_generation(report_dir)
            if (
                generation != candidate.generation
                or byte_count != candidate.byte_count
            ):
                raise CrashReportStoreChangedError(
                    f"Crash report {candidate.report_id!r} changed "
                    "after cleanup preview."
                )
        if (
            _plan_digest(
                root_id=plan.root_id,
                generation=plan.generation,
                max_age_days=plan.max_age_days,
                max_reports=plan.max_reports,
                minimum_retained=plan.minimum_retained,
                grace_period_hours=plan.grace_period_hours,
                reference_timestamp=plan.reference_timestamp,
                candidates=plan.candidates,
            )
            != plan.digest
        ):
            raise CrashReportStoreChangedError(
                "Crash cleanup plan digest is invalid."
            )

        quarantine_root = root / ".retention_quarantine"
        for candidate in plan.candidates:
            source = root / candidate.report_id
            target = quarantine_root / (
                f"{candidate.report_id}--{uuid4().hex}.gc"
            )
            moved_to_quarantine = False
            try:
                quarantine_root.mkdir(parents=True, exist_ok=True)
                _assert_plain_directory(
                    quarantine_root,
                    root=root,
                    label="crash retention quarantine",
                )
                os.replace(source, target)
                moved_to_quarantine = True
                generation, byte_count = _tree_generation(target)
                if (
                    generation != candidate.generation
                    or byte_count != candidate.byte_count
                ):
                    quarantined.append(candidate.report_id)
                    issues.append(
                        CrashReportRetentionIssue(
                            "quarantine_generation_changed",
                            candidate.report_id,
                        )
                    )
                    continue
                try:
                    shutil.rmtree(target)
                except Exception:
                    quarantined.append(candidate.report_id)
                    issues.append(
                        CrashReportRetentionIssue(
                            "quarantine_delete_failed",
                            candidate.report_id,
                        )
                    )
                    continue
                removed.append(candidate.report_id)
                removed_bytes += candidate.byte_count
            except Exception:
                if moved_to_quarantine:
                    quarantined.append(candidate.report_id)
                    issues.append(
                        CrashReportRetentionIssue(
                            "quarantine_validation_failed",
                            candidate.report_id,
                        )
                    )
                else:
                    failed.append(candidate.report_id)
                    issues.append(
                        CrashReportRetentionIssue(
                            "crash_report_remove_failed",
                            candidate.report_id,
                        )
                    )
        try:
            quarantine_root.rmdir()
        except OSError:
            pass

    return CrashReportRetentionReceipt(
        plan_id=plan.plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_report_ids=tuple(removed),
        removed_bytes=removed_bytes,
        quarantined_report_ids=tuple(quarantined),
        failed_report_ids=tuple(failed),
        issues=tuple(issues),
    )


def _inventory_reports(
    root: Path,
    *,
    reference_timestamp: float,
    grace_period_hours: int,
    explicitly_protected: set[str],
) -> tuple[
    str,
    list[str],
    list[CrashReportCandidate],
    dict[str, list[str]],
    list[CrashReportRetentionIssue],
]:
    protected: dict[str, list[str]] = {}
    issues: list[CrashReportRetentionIssue] = []
    eligible: list[CrashReportCandidate] = []
    all_report_ids: list[str] = []
    if not root.exists():
        return _empty_generation(), all_report_ids, eligible, protected, issues

    _assert_plain_directory(root, root=root, label="crash reports root")
    root_generation, child_rows = _root_generation(root)
    for report_id, kind in child_rows:
        if report_id == ".retention_quarantine":
            continue
        if kind != "directory":
            issues.append(
                CrashReportRetentionIssue(
                    "unsupported_report_entry",
                    report_id,
                )
            )
            continue
        all_report_ids.append(report_id)
        if report_id in explicitly_protected:
            _protect(protected, "active_session", report_id)
            continue
        report_dir = root / report_id
        try:
            _assert_plain_directory(
                report_dir,
                root=root,
                label="crash report",
            )
            updated_at = _owned_report_timestamp(report_dir)
            if updated_at is None:
                issues.append(
                    CrashReportRetentionIssue(
                        "report_metadata_invalid",
                        report_id,
                    )
                )
                _protect(protected, "invalid_metadata", report_id)
                continue
            if _report_has_live_process(report_dir):
                _protect(protected, "active_process", report_id)
                continue
            if (
                updated_at
                >= reference_timestamp - grace_period_hours * 3600
            ):
                _protect(protected, "grace_period", report_id)
                continue
            generation, byte_count = _tree_generation(report_dir)
            eligible.append(
                CrashReportCandidate(
                    report_id=report_id,
                    generation=generation,
                    byte_count=byte_count,
                    updated_at=updated_at,
                )
            )
        except Exception:
            issues.append(
                CrashReportRetentionIssue(
                    "report_inventory_failed",
                    report_id,
                )
            )
            _protect(protected, "inventory_error", report_id)
    return root_generation, all_report_ids, eligible, protected, issues


def _root_generation(
    root: Path,
) -> tuple[str, list[tuple[str, str]]]:
    digest = hashlib.sha256()
    rows: list[tuple[str, str]] = []
    with os.scandir(root) as entries:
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
        if entry.name == ".retention_quarantine":
            continue
        rows.append((entry.name, kind))
        digest.update(f"{kind}:{entry.name}\n".encode("utf-8"))
    return "sha256:" + digest.hexdigest(), rows


def _owned_report_metadata(report_dir: Path) -> dict | None:
    path = report_dir / "session.json"
    try:
        info = path.lstat()
    except OSError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse(info)
        or info.st_size < 0
        or info.st_size > _MAX_METADATA_BYTES
    ):
        return None
    try:
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            raw = stream.read(_MAX_METADATA_BYTES + 1)
            final = os.fstat(stream.fileno())
        def identity(item):
            return item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns
        if identity(info) != identity(opened) or identity(opened) != identity(final):
            return None
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if len(raw) != info.st_size or not isinstance(payload, dict):
        return None
    if str(payload.get("session_id") or "").strip() != report_dir.name:
        return None
    return payload


def _owned_report_timestamp(report_dir: Path) -> float | None:
    payload = _owned_report_metadata(report_dir)
    if payload is None:
        return None
    for key in ("updated_at", "started_at"):
        parsed = _parse_timestamp(payload.get(key))
        if parsed is not None:
            return parsed
    return None


def _report_has_live_process(report_dir: Path) -> bool:
    payload = _owned_report_metadata(report_dir)
    if payload is None or "exit_code" in payload or payload.get("state") == "clean_shutdown":
        return False
    pid = payload.get("pid")
    started_at = _parse_timestamp(payload.get("started_at"))
    if type(pid) is not int or pid <= 0 or started_at is None:
        return False
    try:
        # A newly created process with a recycled PID does not own an old report.
        return psutil.Process(pid).create_time() <= started_at + 1.0
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False
    except (psutil.AccessDenied, OSError):
        return True


def _tree_generation(path: Path) -> tuple[str, int]:
    _assert_plain_directory(path, root=path.parent, label="crash report")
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
                raise CrashReportRetentionError(
                    "Crash report contains a symlink/reparse point."
                )
            item = Path(entry.path)
            relative = item.relative_to(path).as_posix()
            entry_count += 1
            if entry_count > _MAX_TREE_ENTRIES:
                raise CrashReportRetentionError(
                    "Crash report exceeds the entry limit."
                )
            if stat.S_ISDIR(info.st_mode):
                digest.update(f"d:{relative}\n".encode("utf-8"))
                pending.append(item)
            elif stat.S_ISREG(info.st_mode):
                byte_count += max(0, int(info.st_size))
                if byte_count > _MAX_TREE_BYTES:
                    raise CrashReportRetentionError(
                        "Crash report exceeds the byte limit."
                    )
                digest.update(
                    (
                        f"f:{relative}:{int(info.st_size)}:"
                        f"{int(info.st_mtime_ns)}\n"
                    ).encode("utf-8")
                )
            else:
                raise CrashReportRetentionError(
                    "Crash report contains a non-regular entry."
                )
    return "sha256:" + digest.hexdigest(), byte_count


def _assert_plain_directory(path: Path, *, root: Path, label: str) -> None:
    absolute_root = _absolute_lexical(root)
    absolute_path = _absolute_lexical(path)
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise CrashReportRetentionError(
            f"{label} escapes its storage root."
        ) from exc
    current = absolute_root
    parts: tuple[str | None, ...] = (None, *relative.parts)
    for part in parts:
        if part is not None:
            current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise CrashReportRetentionError(
                f"{label} does not exist."
            ) from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse(info)
        ):
            raise CrashReportRetentionError(
                f"{label} is not a plain directory."
            )


def _active_report_ids(root: Path) -> set[str]:
    try:
        from utils.crash_reporting import get_crash_report_manager

        manager = get_crash_report_manager()
        report_dir = getattr(manager, "report_dir", None)
        if report_dir is None:
            return set()
        active = _absolute_lexical(Path(report_dir))
        if active.parent == root:
            return {active.name}
    except Exception:
        pass
    return set()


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
    report_id: str,
) -> None:
    protected.setdefault(reason, []).append(report_id)


def _plan_digest(
    *,
    root_id: str,
    generation: str,
    max_age_days: int | None,
    max_reports: int | None,
    minimum_retained: int,
    grace_period_hours: int,
    reference_timestamp: float,
    candidates: Iterable[CrashReportCandidate],
) -> str:
    payload = {
        "root_id": root_id,
        "generation": generation,
        "max_age_days": max_age_days,
        "max_reports": max_reports,
        "minimum_retained": minimum_retained,
        "grace_period_hours": grace_period_hours,
        "reference_timestamp": reference_timestamp,
        "candidates": [
            {
                "report_id": item.report_id,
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


def _parse_timestamp(value: object) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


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
    "CrashReportCandidate",
    "CrashReportPlanExpiredError",
    "CrashReportRetentionError",
    "CrashReportRetentionIssue",
    "CrashReportRetentionPlan",
    "CrashReportRetentionReceipt",
    "CrashReportStoreChangedError",
    "default_crash_reports_root",
    "execute_crash_report_prune",
    "preview_crash_report_prune",
]
