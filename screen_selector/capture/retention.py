"""Owner-side retention for complete Capture autosave bundles."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterable
from uuid import uuid4

from utils.app_paths import get_runtime_file


_MANIFEST_NAME = "export_manifest.json"
_QUARANTINE_NAME = ".retention_quarantine"
_MAX_MANIFEST_BYTES = 16 * 1024 * 1024
_MAX_ASSET_REFS = 250_000
_MAX_TREE_ENTRIES = 300_000
_MAX_TREE_BYTES = 64 * 1024 * 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


class CaptureAutosaveRetentionError(RuntimeError):
    pass


class CaptureAutosavePlanExpiredError(CaptureAutosaveRetentionError):
    pass


class CaptureAutosaveStoreChangedError(CaptureAutosaveRetentionError):
    pass


@dataclass(frozen=True, slots=True)
class CaptureAutosaveRetentionIssue:
    code: str
    autosave_id: str = ""


@dataclass(frozen=True, slots=True)
class CaptureAutosaveCandidate:
    autosave_id: str
    generation: str
    byte_count: int
    updated_at: float


@dataclass(frozen=True, slots=True)
class CaptureAutosaveRetentionPlan:
    plan_id: str
    root_id: str
    generation: str
    digest: str
    reference_timestamp: float
    expires_at: float
    max_age_days: int | None
    max_autosaves: int | None
    minimum_retained: int
    grace_period_hours: int
    candidates: tuple[CaptureAutosaveCandidate, ...]
    protected: tuple[tuple[str, tuple[str, ...]], ...]
    issues: tuple[CaptureAutosaveRetentionIssue, ...]

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)

    @property
    def candidate_bytes(self) -> int:
        return sum(item.byte_count for item in self.candidates)

    @property
    def protected_count(self) -> int:
        return sum(len(autosave_ids) for _reason, autosave_ids in self.protected)


@dataclass(frozen=True, slots=True)
class CaptureAutosaveRetentionReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_autosave_ids: tuple[str, ...]
    removed_bytes: int
    quarantined_autosave_ids: tuple[str, ...]
    failed_autosave_ids: tuple[str, ...]
    issues: tuple[CaptureAutosaveRetentionIssue, ...]


def default_capture_autosave_root() -> Path:
    return get_runtime_file("screen_selector", "capture", "autosave")


def preview_capture_autosave_prune(
    autosave_root: str | Path | None = None,
    *,
    max_age_days: int | None = None,
    max_autosaves: int | None = None,
    minimum_retained: int = 1,
    grace_period_hours: int = 24,
    protected_autosave_ids: Iterable[str] = (),
    now: float | None = None,
    ttl_seconds: float = 300.0,
) -> CaptureAutosaveRetentionPlan:
    """Plan cleanup for complete bundles; partial exports are never candidates."""

    normalized_age = _optional_non_negative_int(
        max_age_days,
        field_name="max_age_days",
    )
    normalized_count = _optional_non_negative_int(
        max_autosaves,
        field_name="max_autosaves",
    )
    if normalized_age is None and normalized_count is None:
        raise ValueError("At least one Capture retention limit is required.")
    root = _absolute_lexical(
        Path(autosave_root)
        if autosave_root is not None
        else default_capture_autosave_root()
    )
    reference_timestamp = float(time.time() if now is None else now)
    minimum = max(0, int(minimum_retained))
    grace_hours = max(0, int(grace_period_hours))
    explicitly_protected = {
        str(item or "").strip()
        for item in protected_autosave_ids
        if str(item or "").strip()
    }

    with _retention_lock(root):
        (
            generation,
            all_autosave_ids,
            owned,
            protected,
            issues,
        ) = _inventory_autosaves(root)

    recovery_autosaves = [
        item
        for item in owned
        if (
            "_autosave_" in item.autosave_id
            and not item.autosave_id.startswith("autosave_")
        )
    ]
    if recovery_autosaves:
        latest_recovery = max(
            recovery_autosaves,
            key=lambda item: (item.updated_at, item.autosave_id),
        )
        explicitly_protected.add(latest_recovery.autosave_id)

    eligible: list[CaptureAutosaveCandidate] = []
    for item in owned:
        if item.autosave_id in explicitly_protected:
            _protect(protected, "latest_recovery_or_explicit", item.autosave_id)
        elif (
            item.updated_at
            >= reference_timestamp - grace_hours * 3600
        ):
            _protect(protected, "grace_period", item.autosave_id)
        else:
            eligible.append(item)

    eligible.sort(
        key=lambda item: (item.updated_at, item.autosave_id),
        reverse=True,
    )
    retained_by_count = (
        {item.autosave_id for item in eligible[:normalized_count]}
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
                and item.autosave_id not in retained_by_count
            )
        )
    ]
    proposed.sort(key=lambda item: (item.updated_at, item.autosave_id))
    maximum_removals = max(0, len(all_autosave_ids) - minimum)
    candidates = tuple(proposed[:maximum_removals])
    for item in proposed[maximum_removals:]:
        _protect(protected, "minimum_retained", item.autosave_id)

    protected_rows = tuple(
        (reason, tuple(sorted(autosave_ids)))
        for reason, autosave_ids in sorted(protected.items())
    )
    root_id = _path_identity(root)
    digest = _plan_digest(
        root_id=root_id,
        generation=generation,
        max_age_days=normalized_age,
        max_autosaves=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        reference_timestamp=reference_timestamp,
        candidates=candidates,
    )
    return CaptureAutosaveRetentionPlan(
        plan_id=f"capture_autosave_prune_{uuid4().hex}",
        root_id=root_id,
        generation=generation,
        digest=digest,
        reference_timestamp=reference_timestamp,
        expires_at=reference_timestamp + max(1.0, float(ttl_seconds)),
        max_age_days=normalized_age,
        max_autosaves=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        candidates=candidates,
        protected=protected_rows,
        issues=tuple(issues),
    )


def execute_capture_autosave_prune(
    plan: CaptureAutosaveRetentionPlan,
    autosave_root: str | Path | None = None,
    *,
    now: float | None = None,
) -> CaptureAutosaveRetentionReceipt:
    """Execute the exact plan after revalidating bundle completeness."""

    if not isinstance(plan, CaptureAutosaveRetentionPlan):
        raise TypeError(
            "Capture cleanup requires CaptureAutosaveRetentionPlan."
        )
    root = _absolute_lexical(
        Path(autosave_root)
        if autosave_root is not None
        else default_capture_autosave_root()
    )
    if _path_identity(root) != plan.root_id:
        raise CaptureAutosaveRetentionError(
            "Capture cleanup plan belongs to another autosave root."
        )
    started_at = float(time.time() if now is None else now)
    if started_at > plan.expires_at:
        raise CaptureAutosavePlanExpiredError(
            "Capture cleanup plan has expired."
        )

    removed: list[str] = []
    quarantined: list[str] = []
    failed: list[str] = []
    issues: list[CaptureAutosaveRetentionIssue] = []
    removed_bytes = 0

    with _retention_lock(root):
        if not root.exists():
            if not plan.candidates and plan.generation == _empty_generation():
                return _empty_receipt(plan.plan_id, started_at)
            raise CaptureAutosaveStoreChangedError(
                "Capture autosave root changed after cleanup preview."
            )
        _assert_plain_directory(root, root=root, label="Capture autosave root")
        generation, _rows = _root_generation(root)
        if generation != plan.generation:
            raise CaptureAutosaveStoreChangedError(
                "Capture autosave set changed after cleanup preview."
            )
        for candidate in plan.candidates:
            autosave_dir = root / candidate.autosave_id
            _assert_plain_directory(
                autosave_dir,
                root=root,
                label="Capture autosave candidate",
            )
            updated_at = _owned_complete_autosave_timestamp(autosave_dir)
            generation_now, byte_count = _tree_generation(autosave_dir)
            if (
                updated_at != candidate.updated_at
                or generation_now != candidate.generation
                or byte_count != candidate.byte_count
            ):
                raise CaptureAutosaveStoreChangedError(
                    f"Capture autosave {candidate.autosave_id!r} changed "
                    "after cleanup preview."
                )
        if (
            _plan_digest(
                root_id=plan.root_id,
                generation=plan.generation,
                max_age_days=plan.max_age_days,
                max_autosaves=plan.max_autosaves,
                minimum_retained=plan.minimum_retained,
                grace_period_hours=plan.grace_period_hours,
                reference_timestamp=plan.reference_timestamp,
                candidates=plan.candidates,
            )
            != plan.digest
        ):
            raise CaptureAutosaveStoreChangedError(
                "Capture cleanup plan digest is invalid."
            )

        quarantine_root = root / _QUARANTINE_NAME
        for candidate in plan.candidates:
            source = root / candidate.autosave_id
            target = quarantine_root / (
                f"{candidate.autosave_id}--{uuid4().hex}.gc"
            )
            moved_to_quarantine = False
            try:
                quarantine_root.mkdir(parents=True, exist_ok=True)
                _assert_plain_directory(
                    quarantine_root,
                    root=root,
                    label="Capture retention quarantine",
                )
                os.replace(source, target)
                moved_to_quarantine = True
                generation_now, byte_count = _tree_generation(target)
                if (
                    generation_now != candidate.generation
                    or byte_count != candidate.byte_count
                ):
                    quarantined.append(candidate.autosave_id)
                    issues.append(
                        CaptureAutosaveRetentionIssue(
                            "quarantine_generation_changed",
                            candidate.autosave_id,
                        )
                    )
                    continue
                try:
                    shutil.rmtree(target)
                except Exception:
                    quarantined.append(candidate.autosave_id)
                    issues.append(
                        CaptureAutosaveRetentionIssue(
                            "quarantine_delete_failed",
                            candidate.autosave_id,
                        )
                    )
                    continue
                removed.append(candidate.autosave_id)
                removed_bytes += candidate.byte_count
            except Exception:
                if moved_to_quarantine:
                    quarantined.append(candidate.autosave_id)
                    issues.append(
                        CaptureAutosaveRetentionIssue(
                            "quarantine_validation_failed",
                            candidate.autosave_id,
                        )
                    )
                else:
                    failed.append(candidate.autosave_id)
                    issues.append(
                        CaptureAutosaveRetentionIssue(
                            "capture_autosave_remove_failed",
                            candidate.autosave_id,
                        )
                    )
        try:
            quarantine_root.rmdir()
        except OSError:
            pass

    return CaptureAutosaveRetentionReceipt(
        plan_id=plan.plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_autosave_ids=tuple(removed),
        removed_bytes=removed_bytes,
        quarantined_autosave_ids=tuple(quarantined),
        failed_autosave_ids=tuple(failed),
        issues=tuple(issues),
    )


def _inventory_autosaves(
    root: Path,
) -> tuple[
    str,
    list[str],
    list[CaptureAutosaveCandidate],
    dict[str, list[str]],
    list[CaptureAutosaveRetentionIssue],
]:
    if not root.exists():
        return _empty_generation(), [], [], {}, []
    _assert_plain_directory(root, root=root, label="Capture autosave root")
    generation, rows = _root_generation(root)
    protected: dict[str, list[str]] = {}
    issues: list[CaptureAutosaveRetentionIssue] = []
    all_autosave_ids: list[str] = []
    owned: list[CaptureAutosaveCandidate] = []
    for autosave_id, kind in rows:
        if kind != "directory":
            issues.append(
                CaptureAutosaveRetentionIssue(
                    "unsupported_autosave_entry",
                    autosave_id,
                )
            )
            continue
        all_autosave_ids.append(autosave_id)
        autosave_dir = root / autosave_id
        try:
            _assert_plain_directory(
                autosave_dir,
                root=root,
                label="Capture autosave",
            )
            updated_at = _owned_complete_autosave_timestamp(autosave_dir)
            if updated_at is None:
                issues.append(
                    CaptureAutosaveRetentionIssue(
                        "autosave_incomplete_or_invalid",
                        autosave_id,
                    )
                )
                _protect(protected, "incomplete_or_invalid", autosave_id)
                continue
            autosave_generation, byte_count = _tree_generation(autosave_dir)
            owned.append(
                CaptureAutosaveCandidate(
                    autosave_id=autosave_id,
                    generation=autosave_generation,
                    byte_count=byte_count,
                    updated_at=updated_at,
                )
            )
        except Exception:
            issues.append(
                CaptureAutosaveRetentionIssue(
                    "autosave_inventory_failed",
                    autosave_id,
                )
            )
            _protect(protected, "inventory_error", autosave_id)
    return generation, all_autosave_ids, owned, protected, issues


def _root_generation(
    root: Path,
) -> tuple[str, list[tuple[str, str]]]:
    digest = hashlib.sha256()
    rows: list[tuple[str, str]] = []
    with os.scandir(root) as entries:
        children = sorted(entries, key=lambda item: item.name)
    for entry in children:
        if entry.name == _QUARANTINE_NAME:
            continue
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
        digest.update(f"{kind}:{entry.name}\n".encode("utf-8"))
    return "sha256:" + digest.hexdigest(), rows


def _owned_complete_autosave_timestamp(autosave_dir: Path) -> float | None:
    if "autosave" not in autosave_dir.name.casefold():
        return None
    payload = _bounded_json_object(autosave_dir / _MANIFEST_NAME)
    if payload is None:
        return None
    if (
        str(payload.get("json_role") or "") != "capture_export_manifest"
        or str(payload.get("producer") or "") != "Screph"
    ):
        return None
    assets = payload.get("assets")
    if (
        not isinstance(assets, list)
        or not assets
        or len(assets) > _MAX_ASSET_REFS
    ):
        return None
    for asset in assets:
        if not isinstance(asset, dict):
            return None
        reference = str(asset.get("ref") or "").replace("\\", "/").strip()
        if not _is_safe_relative_ref(reference):
            return None
        path = autosave_dir.joinpath(*PurePosixPath(reference).parts)
        try:
            info = path.lstat()
        except OSError:
            return None
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse(info)
        ):
            return None
    return _parse_timestamp(payload.get("created_at"))


def _is_safe_relative_ref(reference: str) -> bool:
    if not reference or reference in {".", "/"}:
        return False
    path = PurePosixPath(reference)
    if path.is_absolute():
        return False
    if path.parts and ":" in path.parts[0]:
        return False
    return all(part not in {"", ".", ".."} for part in path.parts)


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
        or info.st_size > _MAX_MANIFEST_BYTES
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
    _assert_plain_directory(path, root=path.parent, label="Capture autosave")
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
                raise CaptureAutosaveRetentionError(
                    "Capture autosave contains a symlink/reparse point."
                )
            item = Path(entry.path)
            relative = item.relative_to(path).as_posix()
            entry_count += 1
            if entry_count > _MAX_TREE_ENTRIES:
                raise CaptureAutosaveRetentionError(
                    "Capture autosave exceeds the entry limit."
                )
            if stat.S_ISDIR(info.st_mode):
                digest.update(f"d:{relative}\n".encode("utf-8"))
                pending.append(item)
            elif stat.S_ISREG(info.st_mode):
                byte_count += max(0, int(info.st_size))
                if byte_count > _MAX_TREE_BYTES:
                    raise CaptureAutosaveRetentionError(
                        "Capture autosave exceeds the byte limit."
                    )
                digest.update(
                    (
                        f"f:{relative}:{int(info.st_size)}:"
                        f"{int(info.st_mtime_ns)}\n"
                    ).encode("utf-8")
                )
            else:
                raise CaptureAutosaveRetentionError(
                    "Capture autosave contains a non-regular entry."
                )
    return "sha256:" + digest.hexdigest(), byte_count


def _assert_plain_directory(path: Path, *, root: Path, label: str) -> None:
    absolute_root = _absolute_lexical(root)
    absolute_path = _absolute_lexical(path)
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise CaptureAutosaveRetentionError(
            f"{label} escapes its storage root."
        ) from exc
    current = absolute_root
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise CaptureAutosaveRetentionError(
                f"{label} does not exist."
            ) from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse(info)
        ):
            raise CaptureAutosaveRetentionError(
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


def _plan_digest(
    *,
    root_id: str,
    generation: str,
    max_age_days: int | None,
    max_autosaves: int | None,
    minimum_retained: int,
    grace_period_hours: int,
    reference_timestamp: float,
    candidates: Iterable[CaptureAutosaveCandidate],
) -> str:
    payload = {
        "root_id": root_id,
        "generation": generation,
        "max_age_days": max_age_days,
        "max_autosaves": max_autosaves,
        "minimum_retained": minimum_retained,
        "grace_period_hours": grace_period_hours,
        "reference_timestamp": reference_timestamp,
        "candidates": [
            {
                "autosave_id": item.autosave_id,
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
) -> CaptureAutosaveRetentionReceipt:
    return CaptureAutosaveRetentionReceipt(
        plan_id=plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_autosave_ids=(),
        removed_bytes=0,
        quarantined_autosave_ids=(),
        failed_autosave_ids=(),
        issues=(),
    )


def _protect(
    protected: dict[str, list[str]],
    reason: str,
    autosave_id: str,
) -> None:
    protected.setdefault(reason, []).append(autosave_id)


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
    "CaptureAutosaveCandidate",
    "CaptureAutosavePlanExpiredError",
    "CaptureAutosaveRetentionError",
    "CaptureAutosaveRetentionIssue",
    "CaptureAutosaveRetentionPlan",
    "CaptureAutosaveRetentionReceipt",
    "CaptureAutosaveStoreChangedError",
    "default_capture_autosave_root",
    "execute_capture_autosave_prune",
    "preview_capture_autosave_prune",
]
