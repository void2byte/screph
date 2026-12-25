from __future__ import annotations

import hashlib
from typing import Any, Dict, List


SEMANTIC_COMMAND_HISTORY_PROPERTY = "semantic_command_history"
SEMANTIC_COMMAND_HISTORY_LIMIT = 10
SEMANTIC_SOURCE_TEXT_PREVIEW_LIMIT = 120


def semantic_source_text_reference(source_text: str) -> Dict[str, Any]:
    text = str(source_text or "")
    if not text:
        return {}
    preview = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(preview) > SEMANTIC_SOURCE_TEXT_PREVIEW_LIMIT:
        preview = f"{preview[:SEMANTIC_SOURCE_TEXT_PREVIEW_LIMIT]}..."
    return {
        "source_text_preview": preview,
        "source_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "source_text_length": len(text),
    }


def compact_semantic_history_entry(entry: Any) -> Dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    compact = {
        str(key): value
        for key, value in entry.items()
        if str(key) != "source_text"
    }
    if "source_text" in entry:
        compact.update(
            semantic_source_text_reference(str(entry.get("source_text") or ""))
        )
    return compact


def compact_semantic_command_history(history: Any) -> List[Dict[str, Any]]:
    if not isinstance(history, list):
        return []
    compacted: List[Dict[str, Any]] = []
    for raw_entry in history:
        entry = compact_semantic_history_entry(raw_entry)
        if entry:
            compacted.append(entry)
    return compacted[-SEMANTIC_COMMAND_HISTORY_LIMIT:]


def compact_properties_for_project(properties: Any) -> Dict[str, Any]:
    if not isinstance(properties, dict):
        return {}
    compact = dict(properties)
    if SEMANTIC_COMMAND_HISTORY_PROPERTY in compact:
        history = compact_semantic_command_history(
            compact.get(SEMANTIC_COMMAND_HISTORY_PROPERTY)
        )
        if history:
            compact[SEMANTIC_COMMAND_HISTORY_PROPERTY] = history
        else:
            compact.pop(SEMANTIC_COMMAND_HISTORY_PROPERTY, None)
    return compact
