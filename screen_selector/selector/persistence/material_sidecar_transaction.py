"""Bind temporal material publication to the canonical commit, under its lock."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

from .project_location import safe_project_path


def _digest(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _bytes(path: Path) -> bytes | None:
    safe_project_path(path)
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"Unsafe project material file: {path}")
    with path.open("rb") as stream:
        data = stream.read(64 * 1024 * 1024 + 1)
    if len(data) > 64 * 1024 * 1024:
        raise ValueError(f"Project material file is too large: {path}")
    return data


def _atomic(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("wb") as stream:
            stream.write(data)
            stream.flush()
            import os

            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _journal(project: Path) -> Path:
    return project.with_name(f".{project.name}.material-transaction.json")


def publish_temporal_material(
    project: Path, canonical_tmp: Path, data: bytes | None
) -> None:
    from screen_selector.selector.application.temporal_markup_service import (
        temporal_markup_path,
        build_temporal_markup_project_ref,
    )

    build_temporal_markup_project_ref(project, data)
    recover_temporal_material(project)
    target = temporal_markup_path(project)
    before = _bytes(target)
    if before == data:
        return
    backup = project.with_name(f".{project.name}.material-{uuid.uuid4().hex}.backup")
    if before is not None:
        _atomic(backup, before)
    payload = {
        "schema_version": "1.0.0",
        "target": target.name,
        "backup": backup.name,
        "before_sha256": _digest(before),
        "after_sha256": _digest(data),
        "canonical_before": _digest(_bytes(project)),
        "canonical_after": _digest(_bytes(canonical_tmp)),
    }
    _atomic(_journal(project), json.dumps(payload, sort_keys=True).encode("utf-8"))
    if _bytes(target) != before:
        raise ValueError(
            "Temporal material changed during publication; backup retained"
        )
    if data is None:
        target.unlink(missing_ok=True)
    else:
        _atomic(target, data)


def recover_temporal_material(project: Path) -> None:
    journal = _journal(project)
    raw = _bytes(journal)
    if raw is None:
        return
    payload = json.loads(raw)
    if (
        not isinstance(payload, dict)
        or set(payload)
        != {
            "schema_version",
            "target",
            "backup",
            "before_sha256",
            "after_sha256",
            "canonical_before",
            "canonical_after",
        }
        or payload.get("schema_version") != "1.0.0"
    ):
        raise ValueError("Unsupported temporal material recovery journal")
    for field in (
        "before_sha256",
        "after_sha256",
        "canonical_before",
        "canonical_after",
    ):
        value = payload[field]
        if value is not None and (
            not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
        ):
            raise ValueError("Invalid temporal material recovery digest")
    if payload["canonical_after"] is None:
        raise ValueError("Temporal material recovery has no canonical commit digest")
    from screen_selector.selector.application.temporal_markup_service import (
        temporal_markup_path,
    )

    target = temporal_markup_path(project)
    backup_name = payload.get("backup", "")
    if (
        payload.get("target") != target.name
        or not isinstance(backup_name, str)
        or re.fullmatch(
            re.escape(f".{project.name}.material-") + r"[0-9a-f]{32}\.backup",
            backup_name,
        )
        is None
    ):
        raise ValueError("Unsafe temporal material recovery refs")
    backup = project.parent / backup_name
    canonical = _digest(_bytes(project))
    current = _digest(_bytes(target))
    before, after = payload["before_sha256"], payload["after_sha256"]
    if canonical == payload["canonical_after"]:
        if current != after:
            raise ValueError("Committed temporal material changed; backup retained")
    elif canonical == payload["canonical_before"]:
        if current not in {before, after}:
            raise ValueError(
                "Temporal recovery conflict; current data and backup retained"
            )
        if current != before:
            if before is None:
                target.unlink(missing_ok=True)
            else:
                original = _bytes(backup)
                if _digest(original) != before:
                    raise ValueError(
                        "Temporal recovery backup is unavailable or changed"
                    )
                _atomic(target, original)
    else:
        raise ValueError("Canonical revision does not match temporal recovery journal")
    journal.unlink()
    backup.unlink(missing_ok=True)
