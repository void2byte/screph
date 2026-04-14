from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from utils.app_paths import get_runtime_file


def _history_path() -> Path:
    return get_runtime_file(
        "ide_interaction",
        "clickermann_integration",
        "runtime_history.jsonl",
    )


def append_clickermann_history_entry(payload: dict[str, Any]) -> Path:
    target = _history_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    line = dict(payload or {})
    line.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    return target


def load_recent_clickermann_history(limit: int = 20) -> list[dict[str, Any]]:
    target = _history_path()
    if not target.exists():
        return []
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []
    items: list[dict[str, Any]] = []
    for raw in reversed(lines):
        raw = str(raw or "").strip()
        if not raw:
            continue
        try:
            items.append(json.loads(raw))
        except Exception:
            continue
        if len(items) >= max(1, int(limit)):
            break
    return items


def format_recent_clickermann_history(limit: int = 20) -> str:
    items = load_recent_clickermann_history(limit=limit)
    if not items:
        return "История запусков Clickermann пока пуста."
    lines: list[str] = []
    for item in items:
        ts = str(item.get("ts") or "?")
        event = str(item.get("event") or "?")
        script_path = str(item.get("script_path") or "")
        state = str(item.get("state") or "")
        exit_code = item.get("exit_code")
        duration_s = item.get("duration_s")
        last_error = str(item.get("last_error") or "")
        row = [f"[{ts}] {event}"]
        if script_path:
            row.append(script_path)
        if state:
            row.append(f"state={state}")
        if exit_code is not None:
            row.append(f"exit={exit_code}")
        if duration_s is not None:
            row.append(f"duration={duration_s}s")
        if last_error:
            row.append(f"error={last_error}")
        lines.append(" | ".join(row))
    return "\n".join(lines)


def recent_clickermann_history_entries(limit: int = 100) -> list[dict[str, Any]]:
    return load_recent_clickermann_history(limit=limit)
