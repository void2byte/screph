"""Durable, redacted Screph-side telemetry for OpenHands turns."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .staged_artifacts import redact_diagnostic_text


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _bounded_id(value: object, *, name: str) -> str:
    normalized = str(value or "").strip()
    if not _SAFE_ID_RE.fullmatch(normalized):
        raise ValueError(f"{name} must be a bounded filesystem-safe identifier")
    return normalized


def _redact_payload(value: Any, *, depth: int = 0) -> Any:
    if depth > 8:
        return "[TRUNCATED]"
    if isinstance(value, str):
        return redact_diagnostic_text(value)[:4096]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, Mapping):
        return {
            str(key)[:128]: _redact_payload(item, depth=depth + 1)
            for key, item in list(value.items())[:128]
        }
    if isinstance(value, (list, tuple)):
        return [
            _redact_payload(item, depth=depth + 1)
            for item in list(value)[:256]
        ]
    return redact_diagnostic_text(str(value))[:4096]


def persist_codegen_turn_artifact(
    *,
    persistence_dir: Path | None,
    conversation_id: str,
    turn_id: str,
    outcome: str,
    tool_policy: str,
    steps: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
    usage: Mapping[str, Any],
    cost: Mapping[str, Any],
    workspace_changes: list[dict[str, Any]],
    recovery: Mapping[str, Any],
) -> Path | None:
    if persistence_dir is None:
        return None
    safe_conversation_id = _bounded_id(
        conversation_id,
        name="conversation_id",
    )
    safe_turn_id = _bounded_id(turn_id, name="turn_id")
    root = (
        Path(persistence_dir)
        / "screph_observability"
        / safe_conversation_id
    )
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{safe_turn_id}.json"
    payload = _redact_payload(
        {
            "schema": "screph.codegen.agent.turn.v1",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "conversation_id": safe_conversation_id,
            "turn_id": safe_turn_id,
            "outcome": str(outcome or "unknown"),
            "tool_policy": str(tool_policy or ""),
            "steps": steps,
            "timeline": timeline,
            "usage": dict(usage or {}),
            "cost": dict(cost or {}),
            "workspace_changes": workspace_changes,
            "recovery": dict(recovery or {}),
        }
    )
    fd, temporary_text = tempfile.mkstemp(
        prefix=f".{safe_turn_id}.",
        suffix=".tmp",
        dir=str(root),
    )
    temporary = Path(temporary_text)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return target


__all__ = ["persist_codegen_turn_artifact"]
