from __future__ import annotations

from typing import Any, Dict


_STATE_BADGES = {
    "carried": "RUN",
    "selected": "SEL",
    "rejected": "REJ",
    "fallback": "FB",
    "condition": "COND",
    "merged": "MERGE",
    "forwarded": "PASS",
    "sink": "SINK",
    "executed": "STEP",
    "error": "ERR",
    "missing": "MISS",
    "inactive": "IDLE",
}


def runtime_state_badge(state: str) -> str:
    normalized = str(state or "").strip()
    return _STATE_BADGES.get(normalized, normalized[:5].upper() or "")


def apply_runtime_state(
    entry: Dict[str, Any] | None,
    *,
    state: str,
    active: bool | None = None,
    branch: str = "",
    reason: str = "",
) -> Dict[str, Any]:
    result = dict(entry or {})
    normalized = str(state or "").strip()
    if active is None:
        active = normalized not in {"missing", "rejected", "inactive", "error"}
    result["state"] = normalized
    result["active"] = bool(active)
    if branch:
        result["branch"] = str(branch)
    if reason:
        result["reason"] = str(reason)
    badge = runtime_state_badge(normalized)
    if badge:
        result["state_badge"] = badge
    return result
