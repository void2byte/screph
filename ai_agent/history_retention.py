"""Generation-bound retention for Agent action-history JSONL stores."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from utils.app_paths import get_runtime_file


_MAX_HISTORY_BYTES = 512 * 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


class AgentHistoryRetentionError(RuntimeError):
    pass


class AgentHistoryPlanExpiredError(AgentHistoryRetentionError):
    pass


class AgentHistoryStoreChangedError(AgentHistoryRetentionError):
    pass


@dataclass(frozen=True, slots=True)
class AgentHistoryRetentionPlan:
    plan_id: str
    store_id: str
    generation: str
    digest: str
    reference_timestamp: float
    expires_at: float
    max_age_days: int | None
    max_events: int | None
    minimum_retained: int
    candidate_count: int
    candidate_bytes: int
    retained_count: int
    protected_invalid_count: int


@dataclass(frozen=True, slots=True)
class AgentHistoryRetentionReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_count: int
    removed_bytes: int
    retained_count: int
    protected_invalid_count: int
    generation_before: str
    generation_after: str


def default_agent_history_path() -> Path:
    return get_runtime_file("runtime", "ai_assistant", "history.jsonl")


def agent_history_lock(path: str | Path) -> threading.RLock:
    key = str(Path(path).resolve(strict=False)).casefold()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def preview_agent_history_prune(
    history_path: str | Path | None = None,
    *,
    max_age_days: int | None = None,
    max_events: int | None = None,
    minimum_retained: int = 0,
    now: float | None = None,
    ttl_seconds: float = 300.0,
) -> AgentHistoryRetentionPlan:
    normalized_age = _optional_non_negative_int(
        max_age_days,
        field_name="max_age_days",
    )
    normalized_events = _optional_non_negative_int(
        max_events,
        field_name="max_events",
    )
    if normalized_age is None and normalized_events is None:
        raise ValueError(
            "At least one Agent history retention limit is required."
        )
    path = (
        Path(history_path)
        if history_path is not None
        else default_agent_history_path()
    )
    reference_timestamp = float(time.time() if now is None else now)
    minimum = max(0, int(minimum_retained))
    with agent_history_lock(path):
        raw = _read_plain_history(path)
        rows = _history_rows(raw)
        candidates, protected_invalid = _select_candidates(
            rows,
            max_age_days=normalized_age,
            max_events=normalized_events,
            minimum_retained=minimum,
            reference_timestamp=reference_timestamp,
        )
        generation = _content_generation(raw)
        candidate_bytes = sum(
            len(rows[index][0]) for index in candidates
        )
        digest = _plan_digest(
            store_id=_path_identity(path),
            generation=generation,
            max_age_days=normalized_age,
            max_events=normalized_events,
            minimum_retained=minimum,
            reference_timestamp=reference_timestamp,
            rows=rows,
            candidates=candidates,
        )
    return AgentHistoryRetentionPlan(
        plan_id=f"agent_history_prune_{uuid4().hex}",
        store_id=_path_identity(path),
        generation=generation,
        digest=digest,
        reference_timestamp=reference_timestamp,
        expires_at=reference_timestamp + max(1.0, float(ttl_seconds)),
        max_age_days=normalized_age,
        max_events=normalized_events,
        minimum_retained=minimum,
        candidate_count=len(candidates),
        candidate_bytes=candidate_bytes,
        retained_count=len(rows) - len(candidates),
        protected_invalid_count=protected_invalid,
    )


def execute_agent_history_prune(
    plan: AgentHistoryRetentionPlan,
    history_path: str | Path | None = None,
    *,
    now: float | None = None,
) -> AgentHistoryRetentionReceipt:
    if not isinstance(plan, AgentHistoryRetentionPlan):
        raise TypeError(
            "Agent history cleanup requires "
            "AgentHistoryRetentionPlan."
        )
    path = (
        Path(history_path)
        if history_path is not None
        else default_agent_history_path()
    )
    if _path_identity(path) != plan.store_id:
        raise AgentHistoryRetentionError(
            "Agent history plan belongs to another store."
        )
    started_at = float(time.time() if now is None else now)
    if started_at > plan.expires_at:
        raise AgentHistoryPlanExpiredError(
            "Agent history cleanup plan has expired."
        )

    with agent_history_lock(path):
        raw = _read_plain_history(path)
        generation_before = _content_generation(raw)
        if generation_before != plan.generation:
            raise AgentHistoryStoreChangedError(
                "Agent history changed after cleanup preview."
            )
        rows = _history_rows(raw)
        candidates, protected_invalid = _select_candidates(
            rows,
            max_age_days=plan.max_age_days,
            max_events=plan.max_events,
            minimum_retained=plan.minimum_retained,
            reference_timestamp=plan.reference_timestamp,
        )
        candidate_bytes = sum(
            len(rows[index][0]) for index in candidates
        )
        digest = _plan_digest(
            store_id=plan.store_id,
            generation=generation_before,
            max_age_days=plan.max_age_days,
            max_events=plan.max_events,
            minimum_retained=plan.minimum_retained,
            reference_timestamp=plan.reference_timestamp,
            rows=rows,
            candidates=candidates,
        )
        if (
            digest != plan.digest
            or len(candidates) != plan.candidate_count
            or candidate_bytes != plan.candidate_bytes
        ):
            raise AgentHistoryStoreChangedError(
                "Agent history candidates no longer match the preview."
            )
        candidate_set = set(candidates)
        compacted = b"".join(
            raw_line
            for index, (raw_line, _payload, _timestamp) in enumerate(rows)
            if index not in candidate_set
        )
        if candidates:
            _atomic_write(path, compacted)
        generation_after = _content_generation(compacted)
    return AgentHistoryRetentionReceipt(
        plan_id=plan.plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_count=len(candidates),
        removed_bytes=candidate_bytes,
        retained_count=len(rows) - len(candidates),
        protected_invalid_count=protected_invalid,
        generation_before=generation_before,
        generation_after=generation_after,
    )


def _read_plain_history(path: Path) -> bytes:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return b""
    except OSError as exc:
        raise AgentHistoryRetentionError(
            "Agent history is unavailable."
        ) from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse(info)
        or info.st_size < 0
        or info.st_size > _MAX_HISTORY_BYTES
    ):
        raise AgentHistoryRetentionError(
            "Agent history is not a bounded regular file."
        )
    raw = path.read_bytes()
    if len(raw) != info.st_size:
        raise AgentHistoryStoreChangedError(
            "Agent history changed while it was being read."
        )
    return raw


def _history_rows(
    raw: bytes,
) -> list[tuple[bytes, dict | None, float | None]]:
    rows: list[tuple[bytes, dict | None, float | None]] = []
    for raw_line in raw.splitlines(keepends=True):
        payload: dict | None = None
        timestamp: float | None = None
        text = raw_line.strip()
        if text:
            try:
                decoded = json.loads(text.decode("utf-8"))
                if isinstance(decoded, dict):
                    payload = decoded
                    timestamp = _parse_timestamp(decoded.get("ts"))
            except (UnicodeDecodeError, ValueError):
                pass
        rows.append((raw_line, payload, timestamp))
    return rows


def _select_candidates(
    rows: list[tuple[bytes, dict | None, float | None]],
    *,
    max_age_days: int | None,
    max_events: int | None,
    minimum_retained: int,
    reference_timestamp: float,
) -> tuple[tuple[int, ...], int]:
    valid = [
        (index, timestamp)
        for index, (_raw, _payload, timestamp) in enumerate(rows)
        if timestamp is not None
    ]
    protected_invalid = len(rows) - len(valid)
    retained_by_count = (
        {index for index, _timestamp in valid[-max_events:]}
        if max_events is not None and max_events
        else (set() if max_events == 0 else None)
    )
    cutoff = (
        reference_timestamp - max_age_days * 24 * 60 * 60
        if max_age_days is not None
        else None
    )
    proposed = [
        index
        for index, timestamp in valid
        if (
            (cutoff is not None and timestamp < cutoff)
            or (
                retained_by_count is not None
                and index not in retained_by_count
            )
        )
    ]
    maximum_removals = max(
        0,
        len(valid) - max(0, int(minimum_retained)),
    )
    return tuple(proposed[:maximum_removals]), protected_invalid


def _plan_digest(
    *,
    store_id: str,
    generation: str,
    max_age_days: int | None,
    max_events: int | None,
    minimum_retained: int,
    reference_timestamp: float,
    rows: list[tuple[bytes, dict | None, float | None]],
    candidates: tuple[int, ...],
) -> str:
    payload = {
        "store_id": store_id,
        "generation": generation,
        "max_age_days": max_age_days,
        "max_events": max_events,
        "minimum_retained": minimum_retained,
        "reference_timestamp": reference_timestamp,
        "candidate_indexes": list(candidates),
        "candidate_fingerprints": [
            hashlib.sha256(rows[index][0]).hexdigest()
            for index in candidates
        ],
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _parse_timestamp(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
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
    normalized = str(path.resolve(strict=False)).casefold()
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _content_generation(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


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
    "AgentHistoryPlanExpiredError",
    "AgentHistoryRetentionError",
    "AgentHistoryRetentionPlan",
    "AgentHistoryRetentionReceipt",
    "AgentHistoryStoreChangedError",
    "agent_history_lock",
    "default_agent_history_path",
    "execute_agent_history_prune",
    "preview_agent_history_prune",
]
