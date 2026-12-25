"""Deletion of Agent dialogues, live and archived, by the person's plan: preview, then execute.

Nothing here runs by itself. Old dialogues are compressed and archived by ``conversations.ageing``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4

from screph_storage import archive, space, trash
from screph_storage.walk import long_path, remove_tree
from utils.app_paths import get_runtime_file

from .session_storage import dialogue_folders, dialogue_storage, last_used, unfinished_reason

_QUARANTINE = ".retention_quarantine"
_MAX_TREE_ENTRIES = 100_000
_MAX_TREE_BYTES = 4 * 1024 * 1024 * 1024
logger = logging.getLogger(__name__)


class AgentSessionRetentionError(RuntimeError):
    pass


class AgentSessionPlanExpiredError(AgentSessionRetentionError):
    pass


class AgentSessionStoreChangedError(AgentSessionRetentionError):
    pass


@dataclass(frozen=True, slots=True)
class AgentSessionRetentionIssue:
    code: str
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class AgentSessionCandidate:
    session_id: str
    generation: str
    byte_count: int
    updated_at: float
    archived: bool = False


@dataclass(frozen=True, slots=True)
class AgentSessionRetentionPlan:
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
    candidates: tuple[AgentSessionCandidate, ...]
    protected: tuple[tuple[str, tuple[str, ...]], ...]
    issues: tuple[AgentSessionRetentionIssue, ...]

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)

    @property
    def candidate_bytes(self) -> int:
        return sum(item.byte_count for item in self.candidates)

    @property
    def protected_count(self) -> int:
        return sum(len(session_ids) for _reason, session_ids in self.protected)

    def protected_session_ids(self, reason: str) -> tuple[str, ...]:
        return next(
            (
                session_ids
                for item_reason, session_ids in self.protected
                if item_reason == reason
            ),
            (),
        )


@dataclass(frozen=True, slots=True)
class AgentSessionRetentionReceipt:
    plan_id: str
    started_at: float
    completed_at: float
    removed_session_ids: tuple[str, ...]
    removed_bytes: int
    quarantined_session_ids: tuple[str, ...]
    failed_session_ids: tuple[str, ...]
    issues: tuple[AgentSessionRetentionIssue, ...]


def default_sessions_root() -> Path:
    return get_runtime_file("runtime", "ai_assistant", "sessions")


def preview_agent_session_prune(
    sessions_root: str | Path | None = None,
    *,
    max_age_days: int | None = None,
    max_sessions: int | None = None,
    minimum_retained: int = 1,
    grace_period_hours: int = 24,
    protected_session_ids: Iterable[str] = (),
    now: float | None = None,
    ttl_seconds: float = 300.0,
) -> AgentSessionRetentionPlan:
    normalized_age = _optional_non_negative_int(
        max_age_days,
        field_name="max_age_days",
    )
    normalized_count = _optional_non_negative_int(
        max_sessions,
        field_name="max_sessions",
    )
    if normalized_age is None and normalized_count is None:
        raise ValueError("At least one Agent retention limit is required.")
    root = (
        Path(sessions_root)
        if sessions_root is not None
        else default_sessions_root()
    ).resolve(strict=False)
    reference_timestamp = float(time.time() if now is None else now)
    minimum = max(0, int(minimum_retained))
    grace_hours = max(0, int(grace_period_hours))
    explicit_protected = {
        str(item or "").strip()
        for item in protected_session_ids
        if str(item or "").strip()
    }
    protected: dict[str, list[str]] = {}
    issues: list[AgentSessionRetentionIssue] = []
    eligible: list[AgentSessionCandidate] = []
    all_session_ids: list[str] = []

    if root.exists():
        _assert_plain_directory(root, root=root, label="sessions root")
        for entry in sorted(dialogue_folders(root), key=lambda item: item.name):
            session_dir = root / entry.name
            session_id = entry.name
            all_session_ids.append(session_id)
            if session_id in explicit_protected:
                _protect(protected, "explicit", session_id)
                continue
            try:
                _assert_plain_directory(
                    session_dir,
                    root=root,
                    label="Agent session",
                )
                # A local projection is not the native history authority. Keep
                # its binding until an owner-supported native deletion flow is
                # available, rather than orphan a retained Codex conversation.
                # OpenHands keeps its history inside this folder.
                binding = session_dir / "backend.json"
                if binding.exists():
                    if binding.stat().st_size > 8192 or binding.is_symlink():
                        _protect(protected, "invalid_backend_binding", session_id)
                        continue
                    backend = json.loads(binding.read_text(encoding="utf-8"))
                    if not isinstance(backend, dict) or backend.get("schema_version") != 1:
                        _protect(protected, "invalid_backend_binding", session_id)
                        continue
                    if native_history_outside(backend):
                        _protect(protected, "native_history_owner", session_id)
                        continue
                updated_at = last_used(session_dir)
                if updated_at is None:
                    _protect(protected, "not_a_dialogue", session_id)
                    continue
                unfinished = unfinished_reason(session_dir)
                if unfinished:
                    if unfinished == "invalid_actions":
                        issues.append(
                            AgentSessionRetentionIssue(
                                "actions_stream_invalid",
                                session_id,
                            )
                        )
                    _protect(protected, unfinished, session_id)
                    continue
                if updated_at >= reference_timestamp - grace_hours * 3600:
                    _protect(protected, "grace_period", session_id)
                    continue
                generation, byte_count = _tree_generation(session_dir)
                eligible.append(
                    AgentSessionCandidate(
                        session_id=session_id,
                        generation=generation,
                        byte_count=byte_count,
                        updated_at=updated_at,
                    )
                )
            except Exception:
                issues.append(
                    AgentSessionRetentionIssue(
                        "session_inventory_failed",
                        session_id,
                    )
                )
                _protect(protected, "inventory_error", session_id)
        live = set(all_session_ids)
        for saved in archive.records(dialogue_storage(root)):
            session_id = saved["path"]
            if session_id in live:
                continue
            all_session_ids.append(session_id)
            if session_id in explicit_protected:
                _protect(protected, "explicit", session_id)
            elif saved["data"].get("native_outside", True):
                _protect(protected, "native_history_owner", session_id)
            elif saved["changed_at"] >= reference_timestamp - grace_hours * 3600:
                _protect(protected, "grace_period", session_id)
            else:
                eligible.append(
                    AgentSessionCandidate(
                        session_id=session_id,
                        generation="sha256:" + saved["sha256"],
                        byte_count=saved["archive_bytes"],
                        updated_at=saved["changed_at"],
                        archived=True,
                    )
                )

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
    generation = _candidate_generation(candidates)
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
    return AgentSessionRetentionPlan(
        plan_id=f"agent_session_prune_{uuid4().hex}",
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


def execute_agent_session_prune(
    plan: AgentSessionRetentionPlan,
    sessions_root: str | Path | None = None,
    *,
    now: float | None = None,
) -> AgentSessionRetentionReceipt:
    if not isinstance(plan, AgentSessionRetentionPlan):
        raise TypeError(
            "Agent cleanup requires AgentSessionRetentionPlan."
        )
    root = (
        Path(sessions_root)
        if sessions_root is not None
        else default_sessions_root()
    ).resolve(strict=False)
    if _path_identity(root) != plan.root_id:
        raise AgentSessionRetentionError(
            "Agent cleanup plan belongs to another sessions root."
        )
    started_at = float(time.time() if now is None else now)
    if started_at > plan.expires_at:
        raise AgentSessionPlanExpiredError(
            "Agent cleanup plan has expired."
        )

    project = dialogue_storage(root)
    for candidate in plan.candidates:
        session_dir = root / candidate.session_id
        if candidate.archived:
            saved = archive.record(project, candidate.session_id)
            if saved is None or session_dir.exists() or "sha256:" + saved["sha256"] != candidate.generation:
                raise AgentSessionStoreChangedError(
                    f"Archived Agent session {candidate.session_id!r} changed "
                    "after cleanup preview."
                )
            continue
        _assert_plain_directory(
            session_dir,
            root=root,
            label="Agent session candidate",
        )
        if unfinished_reason(session_dir):
            raise AgentSessionStoreChangedError(
                f"Agent session {candidate.session_id!r} became protected."
            )
        generation, byte_count = _tree_generation(session_dir)
        if (
            generation != candidate.generation
            or byte_count != candidate.byte_count
        ):
            raise AgentSessionStoreChangedError(
                f"Agent session {candidate.session_id!r} changed "
                "after cleanup preview."
            )
    if _candidate_generation(plan.candidates) != plan.generation:
        raise AgentSessionStoreChangedError(
            "Agent cleanup candidate generation is invalid."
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
        raise AgentSessionStoreChangedError(
            "Agent cleanup plan digest is invalid."
        )

    removed: list[str] = []
    quarantined: list[str] = []
    failed: list[str] = []
    issues: list[AgentSessionRetentionIssue] = []
    removed_bytes = 0
    finish_deletions(root)
    quarantine_root = root / _QUARANTINE
    for candidate in plan.candidates:
        source = root / candidate.session_id
        target = quarantine_root / (
            f"{candidate.session_id}--{uuid4().hex}.gc"
        )
        try:
            if candidate.archived:
                removed_bytes += archive.delete(project, candidate.session_id)
                removed.append(candidate.session_id)
                continue
            quarantine_root.mkdir(parents=True, exist_ok=True)
            _assert_plain_directory(
                quarantine_root,
                root=root,
                label="Agent retention quarantine",
            )
            os.replace(source, target)
            # Originals of its compressed images: a deleted dialogue leaves no copy.
            trashed = trash.discard(project, candidate.session_id)
            space.adjust(project, live=-candidate.byte_count, trash=-trashed)
            try:
                remove_tree(target)
            except OSError:
                quarantined.append(candidate.session_id)
                issues.append(
                    AgentSessionRetentionIssue(
                        "quarantine_delete_failed",
                        candidate.session_id,
                    )
                )
                continue
            removed.append(candidate.session_id)
            removed_bytes += candidate.byte_count + trashed
        except Exception:
            failed.append(candidate.session_id)
            issues.append(
                AgentSessionRetentionIssue(
                    "session_remove_failed",
                    candidate.session_id,
                )
            )
    try:
        quarantine_root.rmdir()
    except OSError:
        pass
    return AgentSessionRetentionReceipt(
        plan_id=plan.plan_id,
        started_at=started_at,
        completed_at=time.time(),
        removed_session_ids=tuple(removed),
        removed_bytes=removed_bytes,
        quarantined_session_ids=tuple(quarantined),
        failed_session_ids=tuple(failed),
        issues=tuple(issues),
    )


def finish_deletions(sessions_root: str | Path) -> None:
    """Delete what an earlier deletion had to leave, for example an open file. The person has confirmed it."""
    quarantine = Path(sessions_root) / _QUARANTINE
    try:
        with os.scandir(quarantine) as entries:
            left = [entry.path for entry in entries if entry.name.endswith(".gc")]
    except OSError:
        return
    for path in left:
        try:
            remove_tree(path)
        except OSError:
            logger.warning("agent.dialogue.deletion_unfinished path=%s", path, exc_info=True)
    try:
        quarantine.rmdir()
    except OSError:
        pass


def native_history_outside(binding: dict[str, Any]) -> bool:
    """True when the executor keeps its own copy of the conversation elsewhere: deleting or archiving the
    dialogue here neither removes nor returns it."""
    return binding.get("backend_id") not in {"custom", "openhands", "external"}


def _tree_generation(path: Path) -> tuple[str, int]:
    _assert_plain_directory(path, root=path.parent, label="Agent session")
    digest = hashlib.sha256()
    entry_count = 0
    byte_count = 0
    pending = [(long_path(path), "")]
    while pending:
        parent, prefix = pending.pop()
        with os.scandir(parent) as entries:
            children = sorted(entries, key=lambda item: item.name)
        for entry in children:
            info = entry.stat(follow_symlinks=False)
            if entry.is_symlink() or _is_reparse(info):
                raise AgentSessionRetentionError(
                    "Agent session contains a symlink/reparse point."
                )
            relative = prefix + entry.name
            entry_count += 1
            if entry_count > _MAX_TREE_ENTRIES:
                raise AgentSessionRetentionError(
                    "Agent session exceeds the entry limit."
                )
            if stat.S_ISDIR(info.st_mode):
                digest.update(f"d:{relative}\n".encode("utf-8"))
                pending.append((entry.path, relative + "/"))
            elif stat.S_ISREG(info.st_mode):
                byte_count += int(info.st_size)
                if byte_count > _MAX_TREE_BYTES:
                    raise AgentSessionRetentionError(
                        "Agent session exceeds the byte limit."
                    )
                digest.update(
                    (
                        f"f:{relative}:{int(info.st_size)}:"
                        f"{int(info.st_mtime_ns)}\n"
                    ).encode("utf-8")
                )
            else:
                raise AgentSessionRetentionError(
                    "Agent session contains a non-regular entry."
                )
    return "sha256:" + digest.hexdigest(), byte_count


def _assert_plain_directory(path: Path, *, root: Path, label: str) -> None:
    absolute_root = Path(os.path.abspath(root))
    absolute_path = Path(os.path.abspath(path))
    if not absolute_root.exists():
        raise AgentSessionRetentionError(
            f"{label} storage root does not exist."
        )
    root_info = absolute_root.lstat()
    if (
        not stat.S_ISDIR(root_info.st_mode)
        or stat.S_ISLNK(root_info.st_mode)
        or _is_reparse(root_info)
    ):
        raise AgentSessionRetentionError(
            f"{label} storage root is not a plain directory."
        )
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise AgentSessionRetentionError(
            f"{label} escapes its storage root."
        ) from exc
    current = absolute_root
    for part in relative.parts:
        current = current / part
        if not current.exists():
            raise AgentSessionRetentionError(f"{label} does not exist.")
        info = current.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse(info)
        ):
            raise AgentSessionRetentionError(
                f"{label} is not a plain directory."
            )


def _is_reparse(info: os.stat_result) -> bool:
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
    return bool(flag and attributes & flag)


def _protect(
    protected: dict[str, list[str]],
    reason: str,
    session_id: str,
) -> None:
    protected.setdefault(reason, []).append(session_id)


def _candidate_generation(
    candidates: Iterable[AgentSessionCandidate],
) -> str:
    digest = hashlib.sha256()
    for candidate in candidates:
        digest.update(
            (
                f"{candidate.session_id}:{candidate.generation}:"
                f"{candidate.byte_count}:{candidate.updated_at}\n"
            ).encode("utf-8")
        )
    return "sha256:" + digest.hexdigest()


def _plan_digest(
    *,
    root_id: str,
    generation: str,
    max_age_days: int | None,
    max_sessions: int | None,
    minimum_retained: int,
    grace_period_hours: int,
    reference_timestamp: float,
    candidates: Iterable[AgentSessionCandidate],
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


def _path_identity(path: Path) -> str:
    normalized = str(path.resolve(strict=False)).casefold()
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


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
    "AgentSessionCandidate",
    "AgentSessionPlanExpiredError",
    "AgentSessionRetentionError",
    "AgentSessionRetentionIssue",
    "AgentSessionRetentionPlan",
    "AgentSessionRetentionReceipt",
    "AgentSessionStoreChangedError",
    "execute_agent_session_prune",
    "preview_agent_session_prune",
]
