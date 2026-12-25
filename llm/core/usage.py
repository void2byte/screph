from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
import threading
import tempfile
import time
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from operator import index as integer_index
from pathlib import Path
from typing import Any
from uuid import uuid4

from utils.app_paths import get_runtime_file

from .contracts import LLMInvokeResponse
from .usage_totals import aggregate_usage_payloads

_USAGE_LOCKS_GUARD = threading.Lock()
_USAGE_LOCKS: dict[str, threading.RLock] = {}
_MAX_USAGE_RECORD_BYTES = 1024 * 1024
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLMUsageEvent:
    timestamp: float
    feature: str
    profile_id: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float | None
    latency_ms: int
    status: str
    error_code: str = ""


@dataclass(frozen=True)
class LLMUsageSummary:
    event_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float | None = None
    latency_ms: int = 0
    error_count: int = 0
    last_timestamp: float | None = None
    last_model: str = ""
    last_status: str = ""


@dataclass(frozen=True)
class LLMUsagePrunePlan:
    """Opaque, generation-bound plan produced by the usage-store owner."""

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


@dataclass(frozen=True)
class LLMUsagePruneReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_count: int
    removed_bytes: int
    retained_count: int
    protected_invalid_count: int
    generation_before: str
    generation_after: str


class LLMUsagePruneError(RuntimeError):
    pass


class LLMUsagePlanExpiredError(LLMUsagePruneError):
    pass


class LLMUsageStoreChangedError(LLMUsagePruneError):
    pass


class LLMUsageStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path)
            if path is not None
            else get_runtime_file("llm", "usage_events.jsonl")
        )

    def append_response(
        self,
        *,
        feature: str,
        response: LLMInvokeResponse,
        status: str = "ok",
    ) -> None:
        event = LLMUsageEvent(
            timestamp=time.time(),
            feature=str(feature or ""),
            profile_id=response.profile_id,
            model=response.model,
            prompt_tokens=response.usage.prompt_tokens,
            completion_tokens=response.usage.completion_tokens,
            total_tokens=response.usage.total_tokens,
            cost_usd=response.cost_usd,
            latency_ms=response.latency_ms,
            status=status,
            error_code=str(response.error_code or ""),
        )
        self.append(event)

    def append(self, event: LLMUsageEvent) -> None:
        line = json.dumps(asdict(event), ensure_ascii=False, allow_nan=False) + "\n"
        if len(line.encode("utf-8")) > _MAX_USAGE_RECORD_BYTES:
            raise ValueError("LLM usage event exceeds the 1 MiB limit.")
        with _usage_lock(self.path):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line)

    def tail(
        self,
        limit: int = 100,
        *,
        profile_id: str = "",
        feature: str = "",
    ) -> list[dict[str, Any]]:
        requested = max(0, int(limit))
        if requested == 0 or not self.path.exists():
            return []
        result: list[dict[str, Any]] = []
        with _usage_lock(self.path):
            for line in _iter_lines_reverse(self.path):
                item = _parse_usage_line(line)
                if item is None:
                    continue
                if (
                    profile_id
                    and str(item.get("profile_id") or "") != profile_id
                ):
                    continue
                if feature and str(item.get("feature") or "") != feature:
                    continue
                result.append(item)
                if len(result) >= requested:
                    break
        result.reverse()
        return result

    def preview_prune(
        self,
        *,
        max_age_days: int | None = None,
        max_events: int | None = None,
        minimum_retained: int = 0,
        now: float | None = None,
        ttl_seconds: float = 300.0,
    ) -> LLMUsagePrunePlan:
        """Build a bounded policy plan without modifying the usage file."""

        normalized_age = _optional_non_negative_int(
            max_age_days,
            field_name="max_age_days",
        )
        normalized_events = _optional_non_negative_int(
            max_events,
            field_name="max_events",
        )
        if normalized_age is None and normalized_events is None:
            raise ValueError("At least one usage retention limit is required.")
        normalized_minimum = _required_non_negative_int(minimum_retained, "minimum_retained")
        reference_timestamp = _finite_number(time.time() if now is None else now, "now")
        ttl = _finite_number(ttl_seconds, "ttl_seconds")
        if ttl <= 0:
            raise ValueError("ttl_seconds must be positive.")
        expires_at = _finite_number(reference_timestamp + ttl, "expires_at")
        with _usage_lock(self.path), _usage_source(self.path) as (source, size):
            scan = _scan_usage(source, size)
            selection = _select_prune_rows(
                source, scan,
                max_age_days=normalized_age,
                max_events=normalized_events,
                minimum_retained=normalized_minimum,
                reference_timestamp=reference_timestamp,
            )
            generation = scan.generation
            digest = _prune_digest(
                store_id=self.store_id,
                generation=generation,
                max_age_days=normalized_age,
                max_events=normalized_events,
                minimum_retained=normalized_minimum,
                reference_timestamp=reference_timestamp,
                expires_at=expires_at,
                selection=selection,
            )
        return LLMUsagePrunePlan(
            plan_id=f"llm_usage_prune_{uuid4().hex}",
            store_id=self.store_id,
            generation=generation,
            digest=digest,
            reference_timestamp=reference_timestamp,
            expires_at=expires_at,
            max_age_days=normalized_age,
            max_events=normalized_events,
            minimum_retained=normalized_minimum,
            candidate_count=selection.candidate_count,
            candidate_bytes=selection.candidate_bytes,
            retained_count=selection.retained_count,
            protected_invalid_count=selection.protected_invalid_count,
        )

    def execute_prune(
        self,
        plan: LLMUsagePrunePlan,
        *,
        now: float | None = None,
    ) -> LLMUsagePruneReceipt:
        """Execute exactly a still-valid owner plan using atomic replacement."""

        if not isinstance(plan, LLMUsagePrunePlan):
            raise TypeError("LLM usage cleanup requires LLMUsagePrunePlan.")
        if plan.store_id != self.store_id:
            raise LLMUsagePruneError(
                "Usage cleanup plan belongs to another store."
            )
        started_at = _finite_number(time.time() if now is None else now, "now")
        _finite_number(plan.reference_timestamp, "reference_timestamp")
        _finite_number(plan.expires_at, "expires_at")
        if plan.expires_at <= plan.reference_timestamp:
            raise LLMUsagePruneError("Usage cleanup plan has an invalid lifetime.")
        if started_at >= plan.expires_at:
            raise LLMUsagePlanExpiredError("Usage cleanup plan has expired.")
        _optional_non_negative_int(plan.max_age_days, field_name="max_age_days")
        _optional_non_negative_int(plan.max_events, field_name="max_events")
        _required_non_negative_int(plan.minimum_retained, "minimum_retained")
        with _usage_lock(self.path):
            temporary = None
            try:
                with ExitStack() as resources:
                    source, size = resources.enter_context(_usage_source(self.path))
                    scan = _scan_usage(source, size)
                    generation_before = scan.generation
                    if generation_before != plan.generation:
                        raise LLMUsageStoreChangedError("Usage store changed after cleanup preview.")
                    output = None
                    if plan.candidate_count:
                        descriptor, name = tempfile.mkstemp(
                            prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent,
                        )
                        temporary = Path(name)
                        try:
                            output = os.fdopen(descriptor, "wb")
                        except BaseException:
                            os.close(descriptor)
                            raise
                        resources.enter_context(output)
                    selection = _select_prune_rows(
                        source, scan,
                        max_age_days=plan.max_age_days, max_events=plan.max_events,
                        minimum_retained=plan.minimum_retained,
                        reference_timestamp=plan.reference_timestamp, output=output,
                    )
                    digest = _prune_digest(
                        store_id=self.store_id, generation=generation_before,
                        max_age_days=plan.max_age_days, max_events=plan.max_events,
                        minimum_retained=plan.minimum_retained,
                        reference_timestamp=plan.reference_timestamp,
                        expires_at=plan.expires_at, selection=selection,
                    )
                    if (
                        digest != plan.digest
                        or selection.candidate_count != plan.candidate_count
                        or selection.candidate_bytes != plan.candidate_bytes
                        or selection.retained_count != plan.retained_count
                        or selection.protected_invalid_count != plan.protected_invalid_count
                    ):
                        raise LLMUsageStoreChangedError(
                            "Usage cleanup candidates no longer match the preview."
                        )
                    if output is not None:
                        output.flush()
                        os.fsync(output.fileno())
                # The source is closed and its named identity revalidated before
                # publication (Windows does not guarantee replacement of open files).
                if temporary is not None:
                    os.replace(temporary, self.path)
                generation_after = selection.generation_after or generation_before
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not remove usage cleanup staging file", exc_info=True)
        completed_at = time.time()
        return LLMUsagePruneReceipt(
            plan_id=plan.plan_id,
            started_at=started_at,
            completed_at=completed_at,
            removed_count=selection.candidate_count,
            removed_bytes=selection.candidate_bytes,
            retained_count=selection.retained_count,
            protected_invalid_count=selection.protected_invalid_count,
            generation_before=generation_before,
            generation_after=generation_after,
        )

    @property
    def store_id(self) -> str:
        identity = str(self.path.resolve(strict=False)).casefold()
        return "sha256:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def summarize(
        self,
        *,
        profile_id: str = "",
        feature: str = "",
        limit: int = 1000,
    ) -> LLMUsageSummary:
        events = self.tail(limit=limit, profile_id=profile_id, feature=feature)
        totals = aggregate_usage_payloads(events)
        latency_ms = 0
        error_count = 0
        last_timestamp: float | None = None
        last_model = ""
        last_status = ""
        for event in events:
            latency_ms += _as_int(event.get("latency_ms"))
            status = str(event.get("status") or "")
            error_code = str(event.get("error_code") or "")
            if (status and status != "ok") or error_code:
                error_count += 1
            timestamp = _as_float_or_none(event.get("timestamp"))
            if timestamp is not None:
                last_timestamp = timestamp
            last_model = str(event.get("model") or last_model)
            last_status = status or last_status
        return LLMUsageSummary(
            event_count=len(events),
            prompt_tokens=totals.get("prompt_tokens", 0),
            completion_tokens=totals.get("completion_tokens", 0),
            total_tokens=totals.get("total_tokens", 0),
            cost_usd=totals["cost_usd"],
            latency_ms=latency_ms,
            error_count=error_count,
            last_timestamp=last_timestamp,
            last_model=last_model,
            last_status=last_status,
        )


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0


def _as_float_or_none(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) and not isinstance(value, bool) else None


def _finite_number(value: Any, label: str) -> float:
    result = _as_float_or_none(value)
    if result is None:
        raise ValueError(f"{label} must be finite.")
    return result


def _usage_lock(path: Path) -> threading.RLock:
    key = str(path.resolve(strict=False)).casefold()
    with _USAGE_LOCKS_GUARD:
        lock = _USAGE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _USAGE_LOCKS[key] = lock
        return lock


def _iter_lines_reverse(
    path: Path,
    *,
    chunk_size: int = 64 * 1024,
):
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        pending = b""
        discarding = False
        while position > 0:
            read_size = min(max(1024, min(64 * 1024, int(chunk_size))), position)
            position -= read_size
            handle.seek(position)
            parts = handle.read(read_size).split(b"\n")
            suffix = parts.pop()
            if not discarding:
                if len(suffix) + len(pending) > _MAX_USAGE_RECORD_BYTES:
                    discarding = True
                    pending = b""
                else:
                    pending = suffix + pending
            if not parts:
                continue
            if not discarding and pending.strip():
                yield pending
            for raw_line in reversed(parts[1:]):
                if len(raw_line) <= _MAX_USAGE_RECORD_BYTES and raw_line.strip():
                    yield raw_line
            pending = parts[0]
            discarding = len(pending) > _MAX_USAGE_RECORD_BYTES
            if discarding:
                pending = b""
        if not discarding and pending.strip():
            yield pending


def _parse_usage_line(line: str | bytes) -> dict[str, Any] | None:
    try:
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        payload = json.loads(line, parse_float=lambda value: _finite_number(value, "JSON number"),
                             parse_constant=lambda value: _finite_number(value, "JSON number"))
    except (UnicodeError, ValueError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _file_identity(info):
    # Windows Python can report different ctime values for fstat and path.stat
    # on the same unchanged file. Compare identity/size/mtime and both content
    # digests instead of treating that platform discrepancy as a stale store.
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


@contextmanager
def _usage_source(path: Path):
    try:
        source = path.open("rb")
    except FileNotFoundError:
        with io.BytesIO() as source:
            yield source, 0
            if path.exists():
                raise LLMUsageStoreChangedError("Usage store appeared during cleanup scan.")
        return
    with source:
        identity = _file_identity(os.fstat(source.fileno()))
        yield source, identity[2]
        try:
            unchanged = (
                _file_identity(os.fstat(source.fileno())) == identity
                and _file_identity(path.stat()) == identity
            )
        except FileNotFoundError:
            unchanged = False
        if not unchanged:
            raise LLMUsageStoreChangedError("Usage store changed during cleanup scan.")


def _usage_rows(source, size, generation):
    """Yield byte spans and timestamps with at most one bounded JSON row in memory."""
    source.seek(0)
    remaining = size
    while remaining:
        offset = source.tell()
        raw = source.readline(min(_MAX_USAGE_RECORD_BYTES + 1, remaining))
        if not raw:
            raise LLMUsageStoreChangedError("Usage store was truncated during cleanup scan.")
        remaining -= len(raw)
        generation.update(raw)
        oversized = len(raw) > _MAX_USAGE_RECORD_BYTES
        if oversized and not raw.endswith(b"\n"):
            while remaining:
                chunk = source.readline(min(64 * 1024, remaining))
                if not chunk:
                    raise LLMUsageStoreChangedError("Usage store was truncated during cleanup scan.")
                remaining -= len(chunk)
                generation.update(chunk)
                if chunk.endswith(b"\n"):
                    break
        payload = None if oversized else _parse_usage_line(raw)
        timestamp = _as_float_or_none(payload.get("timestamp")) if payload is not None else None
        yield offset, source.tell() - offset, timestamp


@dataclass(frozen=True)
class _UsageScan:
    generation: str
    size: int
    row_count: int
    eligible_count: int


def _scan_usage(source, size):
    generation = hashlib.sha256()
    row_count = eligible_count = 0
    for _offset, _length, timestamp in _usage_rows(source, size, generation):
        row_count += 1
        eligible_count += timestamp is not None
    return _UsageScan("sha256:" + generation.hexdigest(), size, row_count, eligible_count)


@dataclass(frozen=True)
class _PruneSelection:
    candidate_count: int
    candidate_bytes: int
    retained_count: int
    protected_invalid_count: int
    candidate_digest: str
    generation_after: str | None


def _select_prune_rows(
    source,
    scan: _UsageScan,
    *,
    max_age_days: int | None,
    max_events: int | None,
    minimum_retained: int,
    reference_timestamp: float,
    output=None,
) -> _PruneSelection:
    cutoff = (
        reference_timestamp - (max_age_days * 24 * 60 * 60)
        if max_age_days is not None
        else None
    )
    maximum_removals = max(0, scan.eligible_count - minimum_retained)
    count_cutoff = max(0, scan.eligible_count - max_events) if max_events is not None else 0
    generation = hashlib.sha256()
    retained_generation = hashlib.sha256()
    candidates = hashlib.sha256()
    eligible_index = removed_count = removed_bytes = 0
    for row_index, (offset, length, timestamp) in enumerate(_usage_rows(source, scan.size, generation)):
        remove = False
        if timestamp is not None:
            too_old = cutoff is not None and timestamp < cutoff
            beyond_count = eligible_index < count_cutoff
            remove = (too_old or beyond_count) and removed_count < maximum_removals
            eligible_index += 1
        if remove:
            removed_count += 1
            removed_bytes += length
            candidates.update(f"{row_index}:{length}\n".encode("ascii"))
        elif output is not None:
            # Re-read only this retained span; the iterator resumes at exactly
            # the same byte offset. Even a giant invalid line is copied in chunks.
            source.seek(offset)
            remaining = length
            while remaining:
                chunk = source.read(min(64 * 1024, remaining))
                if not chunk:
                    raise LLMUsageStoreChangedError("Usage store was truncated during cleanup copy.")
                output.write(chunk)
                retained_generation.update(chunk)
                remaining -= len(chunk)
    if "sha256:" + generation.hexdigest() != scan.generation:
        raise LLMUsageStoreChangedError("Usage store changed between cleanup scans.")
    return _PruneSelection(
        removed_count, removed_bytes, scan.row_count - removed_count,
        scan.row_count - scan.eligible_count, candidates.hexdigest(),
        "sha256:" + retained_generation.hexdigest() if output is not None else None,
    )


def _prune_digest(
    *,
    store_id: str,
    generation: str,
    max_age_days: int | None,
    max_events: int | None,
    minimum_retained: int,
    reference_timestamp: float,
    expires_at: float,
    selection: _PruneSelection,
) -> str:
    payload = {
        "format": "llm-usage-prune.v2",
        "store_id": store_id,
        "generation": generation,
        "max_age_days": max_age_days,
        "max_events": max_events,
        "minimum_retained": minimum_retained,
        "reference_timestamp": reference_timestamp,
        "expires_at": expires_at,
        "candidate_count": selection.candidate_count,
        "candidate_bytes": selection.candidate_bytes,
        "candidate_digest": selection.candidate_digest,
        "retained_count": selection.retained_count,
        "protected_invalid_count": selection.protected_invalid_count,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _optional_non_negative_int(
    value: int | None,
    *,
    field_name: str,
) -> int | None:
    if value is None:
        return None
    return _required_non_negative_int(value, field_name)


def _required_non_negative_int(value: int, field_name: str) -> int:
    try:
        normalized = integer_index(value)
    except TypeError as exc:
        raise ValueError(f"{field_name} must be a non-negative integer.") from exc
    if isinstance(value, bool) or normalized < 0:
        raise ValueError(f"{field_name} must be a non-negative integer.")
    return normalized
