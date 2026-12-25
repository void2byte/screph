"""Owner-side retention for global static CV result sessions."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from uuid import uuid4

from .paths import get_cv_results_dir


_MANIFEST_PATH = Path("manifests") / "result_manifest.json"
_RECENT_SESSIONS_NAME = "recent_sessions.json"
_TEMPORAL_DIRECTORY_NAME = "temporal"
_QUARANTINE_NAME = ".retention_quarantine"
_MAX_JSON_BYTES = 8 * 1024 * 1024
_MAX_TREE_ENTRIES = 200_000
_MAX_TREE_BYTES = 16 * 1024 * 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class CVResultRetentionError(RuntimeError):
    pass


class CVResultPlanExpiredError(CVResultRetentionError):
    pass


class CVResultStoreChangedError(CVResultRetentionError):
    pass


@dataclass(frozen=True, slots=True)
class CVResultRetentionIssue:
    code: str
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class CVResultCandidate:
    session_id: str
    generation: str
    byte_count: int
    updated_at: float


@dataclass(frozen=True, slots=True)
class CVResultRetentionPlan:
    plan_id: str
    root_id: str
    generation: str
    digest: str
    reference_timestamp: float
    expires_at: float
    max_age_days: int | None
    max_sessions: int | None
    minimum_retained: int
    grace_period_hours: int
    candidates: tuple[CVResultCandidate, ...]
    protected: tuple[tuple[str, tuple[str, ...]], ...]
    issues: tuple[CVResultRetentionIssue, ...]

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)

    @property
    def candidate_bytes(self) -> int:
        return sum(item.byte_count for item in self.candidates)

    @property
    def protected_count(self) -> int:
        return sum(len(session_ids) for _reason, session_ids in self.protected)


@dataclass(frozen=True, slots=True)
class CVResultRetentionReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_session_ids: tuple[str, ...]
    removed_bytes: int
    quarantined_session_ids: tuple[str, ...]
    failed_session_ids: tuple[str, ...]
    issues: tuple[CVResultRetentionIssue, ...]


def preview_cv_result_prune(
    results_root: str | Path | None = None,
    *,
    max_age_days: int | None = None,
    max_sessions: int | None = None,
    minimum_retained: int = 1,
    grace_period_hours: int = 24,
    protected_session_ids: Iterable[str] = (),
    now: float | None = None,
    ttl_seconds: float = 300.0,
) -> CVResultRetentionPlan:
    """Build a plan for complete, manifest-owned static result sessions."""

    normalized_age = _optional_non_negative_int(
        max_age_days,
        field_name="max_age_days",
    )
    normalized_count = _optional_non_negative_int(
        max_sessions,
        field_name="max_sessions",
    )
    if normalized_age is None and normalized_count is None:
        raise ValueError("At least one CV-result retention limit is required.")
    root = _absolute_lexical(
        Path(results_root)
        if results_root is not None
        else get_cv_results_dir()
    )
    reference_timestamp = float(time.time() if now is None else now)
    minimum = max(0, int(minimum_retained))
    grace_hours = max(0, int(grace_period_hours))
    explicitly_protected = {
        str(item or "").strip()
        for item in protected_session_ids
        if str(item or "").strip()
    }

    with _cv_store_lock():
        (
            generation,
            all_session_ids,
            owned,
            protected,
            issues,
        ) = _inventory_sessions(root)

    if owned:
        latest = max(
            owned,
            key=lambda item: (item.updated_at, item.session_id),
        )
        explicitly_protected.add(latest.session_id)

    eligible: list[CVResultCandidate] = []
    for item in owned:
        if item.session_id in explicitly_protected:
            _protect(protected, "latest_or_explicit", item.session_id)
        elif (
            item.updated_at
            >= reference_timestamp - grace_hours * 3600
        ):
            _protect(protected, "grace_period", item.session_id)
        else:
            eligible.append(item)

    eligible.sort(
        key=lambda item: (item.updated_at, item.session_id),
        reverse=True,
    )
    retained_by_count = (
        {item.session_id for item in eligible[:normalized_count]}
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
                and item.session_id not in retained_by_count
            )
        )
    ]
    proposed.sort(key=lambda item: (item.updated_at, item.session_id))
    maximum_removals = max(0, len(all_session_ids) - minimum)
    candidates = tuple(proposed[:maximum_removals])
    for item in proposed[maximum_removals:]:
        _protect(protected, "minimum_retained", item.session_id)

    protected_rows = tuple(
        (reason, tuple(sorted(session_ids)))
        for reason, session_ids in sorted(protected.items())
    )
    root_id = _path_identity(root)
    digest = _plan_digest(
        root_id=root_id,
        generation=generation,
        max_age_days=normalized_age,
        max_sessions=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        reference_timestamp=reference_timestamp,
        candidates=candidates,
    )
    return CVResultRetentionPlan(
        plan_id=f"cv_result_prune_{uuid4().hex}",
        root_id=root_id,
        generation=generation,
        digest=digest,
        reference_timestamp=reference_timestamp,
        expires_at=reference_timestamp + max(1.0, float(ttl_seconds)),
        max_age_days=normalized_age,
        max_sessions=normalized_count,
        minimum_retained=minimum,
        grace_period_hours=grace_hours,
        candidates=candidates,
        protected=protected_rows,
        issues=tuple(issues),
    )


def execute_cv_result_prune(
    plan: CVResultRetentionPlan,
    results_root: str | Path | None = None,
    *,
    now: float | None = None,
) -> CVResultRetentionReceipt:
    """Delete only unchanged sessions from the exact previewed generation."""

    if not isinstance(plan, CVResultRetentionPlan):
        raise TypeError("CV cleanup requires CVResultRetentionPlan.")
    root = _absolute_lexical(
        Path(results_root)
        if results_root is not None
        else get_cv_results_dir()
    )
    if _path_identity(root) != plan.root_id:
        raise CVResultRetentionError(
            "CV cleanup plan belongs to another results root."
        )
    started_at = float(time.time() if now is None else now)
    if started_at > plan.expires_at:
        raise CVResultPlanExpiredError("CV cleanup plan has expired.")

    removed: list[str] = []
    quarantined: list[str] = []
    failed: list[str] = []
    issues: list[CVResultRetentionIssue] = []
    removed_bytes = 0

    with _cv_store_lock():
        if not root.exists():
            if not plan.candidates and plan.generation == _empty_generation():
                return _empty_receipt(plan.plan_id, started_at)
            raise CVResultStoreChangedError(
                "CV results root changed after cleanup preview."
            )
        _assert_plain_directory(root, root=root, label="CV results root")
        generation, _rows, recent_valid = _root_generation(root)
        if generation != plan.generation:
            raise CVResultStoreChangedError(
                "CV result set changed after cleanup preview."
            )
        if not recent_valid:
            raise CVResultStoreChangedError(
                "CV recent-session index became invalid."
            )
        for candidate in plan.candidates:
            session_dir = root / candidate.session_id
            _assert_plain_directory(
                session_dir,
                root=root,
                label="CV result candidate",
            )
            updated_at = _owned_session_timestamp(session_dir)
            generation_now, byte_count = _tree_generation(session_dir)
            if (
                updated_at != candidate.updated_at
                or generation_now != candidate.generation
                or byte_count != candidate.byte_count
            ):
                raise CVResultStoreChangedError(
                    f"CV session {candidate.session_id!r} changed "
                    "after cleanup preview."
                )
        if (
            _plan_digest(
                root_id=plan.root_id,
                generation=plan.generation,
                max_age_days=plan.max_age_days,
                max_sessions=plan.max_sessions,
                minimum_retained=plan.minimum_retained,
                grace_period_hours=plan.grace_period_hours,
                reference_timestamp=plan.reference_timestamp,
                candidates=plan.candidates,
            )
            != plan.digest
        ):
            raise CVResultStoreChangedError(
                "CV cleanup plan digest is invalid."
            )

        quarantine_root = root / _QUARANTINE_NAME
        for candidate in plan.candidates:
            source = root / candidate.session_id
            target = quarantine_root / (
                f"{candidate.session_id}--{uuid4().hex}.gc"
            )
            moved_to_quarantine = False
            try:
                quarantine_root.mkdir(parents=True, exist_ok=True)
                _assert_plain_directory(
                    quarantine_root,
                    root=root,
                    label="CV retention quarantine",
                )
                os.replace(source, target)
                moved_to_quarantine = True
                generation_now, byte_count = _tree_generation(target)
                if (
                    generation_now != candidate.generation
                    or byte_count != candidate.byte_count
                ):
                    quarantined.append(candidate.session_id)
                    issues.append(
                        CVResultRetentionIssue(
                            "quarantine_generation_changed",
                            candidate.session_id,
                        )
                    )
                    continue
                try:
                    shutil.rmtree(target)
                except Exception:
                    quarantined.append(candidate.session_id)
                    issues.append(
                        CVResultRetentionIssue(
                            "quarantine_delete_failed",
                            candidate.session_id,
                        )
                    )
                    continue
                removed.append(candidate.session_id)
                removed_bytes += candidate.byte_count
            except Exception:
                if moved_to_quarantine:
                    quarantined.append(candidate.session_id)
                    issues.append(
                        CVResultRetentionIssue(
                            "quarantine_validation_failed",
                            candidate.session_id,
                        )
                    )
                else:
                    failed.append(candidate.session_id)
                    issues.append(
                        CVResultRetentionIssue(
                            "cv_session_remove_failed",
                            candidate.session_id,
                        )
                    )

        moved_ids = {*removed, *quarantined}
        if moved_ids:
            try:
                _remove_recent_session_ids(root, moved_ids)
            except Exception:
                issues.append(
                    CVResultRetentionIssue("recent_sessions_update_failed")
                )
        try:
            quarantine_root.rmdir()
        except OSError:
            pass

    return CVResultRetentionReceipt(
        plan_id=plan.plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_session_ids=tuple(removed),
        removed_bytes=removed_bytes,
        quarantined_session_ids=tuple(quarantined),
        failed_session_ids=tuple(failed),
        issues=tuple(issues),
    )


def _inventory_sessions(
    root: Path,
) -> tuple[
    str,
    list[str],
    list[CVResultCandidate],
    dict[str, list[str]],
    list[CVResultRetentionIssue],
]:
    if not root.exists():
        return _empty_generation(), [], [], {}, []
    _assert_plain_directory(root, root=root, label="CV results root")
    generation, rows, recent_valid = _root_generation(root)
    protected: dict[str, list[str]] = {}
    issues: list[CVResultRetentionIssue] = []
    all_session_ids: list[str] = []
    owned: list[CVResultCandidate] = []
    for session_id, kind in rows:
        if session_id in {
            _RECENT_SESSIONS_NAME,
            _TEMPORAL_DIRECTORY_NAME,
            "frame_trials",  # Preview-only storage owns separate leases and retention.
        }:
            continue
        if kind != "directory":
            issues.append(
                CVResultRetentionIssue(
                    "unsupported_results_entry",
                    session_id,
                )
            )
            continue
        all_session_ids.append(session_id)
        if not recent_valid:
            _protect(protected, "recent_index_invalid", session_id)
            continue
        session_dir = root / session_id
        try:
            _assert_plain_directory(
                session_dir,
                root=root,
                label="CV result session",
            )
            updated_at = _owned_session_timestamp(session_dir)
            if updated_at is None:
                issues.append(
                    CVResultRetentionIssue(
                        "result_manifest_invalid",
                        session_id,
                    )
                )
                _protect(protected, "invalid_manifest", session_id)
                continue
            session_generation, byte_count = _tree_generation(session_dir)
            owned.append(
                CVResultCandidate(
                    session_id=session_id,
                    generation=session_generation,
                    byte_count=byte_count,
                    updated_at=updated_at,
                )
            )
        except Exception:
            issues.append(
                CVResultRetentionIssue(
                    "cv_session_inventory_failed",
                    session_id,
                )
            )
            _protect(protected, "inventory_error", session_id)
    return generation, all_session_ids, owned, protected, issues


def _root_generation(
    root: Path,
) -> tuple[str, list[tuple[str, str]], bool]:
    digest = hashlib.sha256()
    rows: list[tuple[str, str]] = []
    recent_valid = True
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
        if entry.name == _RECENT_SESSIONS_NAME:
            raw, valid = _read_recent_sessions(Path(entry.path))
            recent_valid = valid
            digest.update(hashlib.sha256(raw).digest())
    return "sha256:" + digest.hexdigest(), rows, recent_valid


def _owned_session_timestamp(session_dir: Path) -> float | None:
    payload = _bounded_json_object(session_dir / _MANIFEST_PATH)
    if payload is None:
        return None
    if str(payload.get("json_role") or "") != "cv_result_manifest":
        return None
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        return None
    if str(metadata.get("session_id") or "").strip() != session_dir.name:
        return None
    return _parse_timestamp(payload.get("created_at"))


def _read_recent_sessions(path: Path) -> tuple[bytes, bool]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return b"", True
    except OSError:
        return b"", False
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse(info)
        or info.st_size < 0
        or info.st_size > _MAX_JSON_BYTES
    ):
        return b"", False
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return b"", False
    valid = (
        len(raw) == info.st_size
        and isinstance(payload, list)
        and all(isinstance(item, str) for item in payload)
    )
    return raw, valid


def _remove_recent_session_ids(root: Path, removed_ids: set[str]) -> None:
    path = root / _RECENT_SESSIONS_NAME
    if not path.exists():
        return
    raw, valid = _read_recent_sessions(path)
    if not valid:
        raise CVResultRetentionError("CV recent-session index is invalid.")
    payload = json.loads(raw.decode("utf-8"))
    retained = [item for item in payload if item not in removed_ids]
    if retained == payload:
        return
    encoded = json.dumps(
        retained,
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")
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
    _assert_plain_directory(path, root=path.parent, label="CV result session")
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
                raise CVResultRetentionError(
                    "CV result contains a symlink/reparse point."
                )
            item = Path(entry.path)
            relative = item.relative_to(path).as_posix()
            entry_count += 1
            if entry_count > _MAX_TREE_ENTRIES:
                raise CVResultRetentionError(
                    "CV result exceeds the entry limit."
                )
            if stat.S_ISDIR(info.st_mode):
                digest.update(f"d:{relative}\n".encode("utf-8"))
                pending.append(item)
            elif stat.S_ISREG(info.st_mode):
                byte_count += max(0, int(info.st_size))
                if byte_count > _MAX_TREE_BYTES:
                    raise CVResultRetentionError(
                        "CV result exceeds the byte limit."
                    )
                digest.update(
                    (
                        f"f:{relative}:{int(info.st_size)}:"
                        f"{int(info.st_mtime_ns)}\n"
                    ).encode("utf-8")
                )
            else:
                raise CVResultRetentionError(
                    "CV result contains a non-regular entry."
                )
    return "sha256:" + digest.hexdigest(), byte_count


def _assert_plain_directory(path: Path, *, root: Path, label: str) -> None:
    absolute_root = _absolute_lexical(root)
    absolute_path = _absolute_lexical(path)
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise CVResultRetentionError(
            f"{label} escapes its storage root."
        ) from exc
    current = absolute_root
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise CVResultRetentionError(
                f"{label} does not exist."
            ) from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse(info)
        ):
            raise CVResultRetentionError(
                f"{label} is not a plain directory."
            )


def _cv_store_lock():
    # Imported only for an explicit preview/execute operation. The result
    # store's single-writer lock is the authoritative coordination point.
    from .store import _SAVE_RESULT_LOCK

    return _SAVE_RESULT_LOCK


def _plan_digest(
    *,
    root_id: str,
    generation: str,
    max_age_days: int | None,
    max_sessions: int | None,
    minimum_retained: int,
    grace_period_hours: int,
    reference_timestamp: float,
    candidates: Iterable[CVResultCandidate],
) -> str:
    payload = {
        "root_id": root_id,
        "generation": generation,
        "max_age_days": max_age_days,
        "max_sessions": max_sessions,
        "minimum_retained": minimum_retained,
        "grace_period_hours": grace_period_hours,
        "reference_timestamp": reference_timestamp,
        "candidates": [
            {
                "session_id": item.session_id,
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
) -> CVResultRetentionReceipt:
    return CVResultRetentionReceipt(
        plan_id=plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_session_ids=(),
        removed_bytes=0,
        quarantined_session_ids=(),
        failed_session_ids=(),
        issues=(),
    )


def _protect(
    protected: dict[str, list[str]],
    reason: str,
    session_id: str,
) -> None:
    protected.setdefault(reason, []).append(session_id)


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
    "CVResultCandidate",
    "CVResultPlanExpiredError",
    "CVResultRetentionError",
    "CVResultRetentionIssue",
    "CVResultRetentionPlan",
    "CVResultRetentionReceipt",
    "CVResultStoreChangedError",
    "execute_cv_result_prune",
    "preview_cv_result_prune",
]
