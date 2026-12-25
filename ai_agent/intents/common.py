"""Common task parsing and response construction."""

from __future__ import annotations

from typing import Any


def _normalize_task_text(text: str) -> str:
    return str(text or "").strip().lower().replace("ё", "е")


def _extract_quoted_values(text: str) -> list[str]:
    if not text:
        return []
    values: list[str] = []
    current = []
    quote = ""
    for char in text:
        if quote:
            if char == quote:
                value = "".join(current).strip()
                if value:
                    values.append(value)
                current = []
                quote = ""
            else:
                current.append(char)
            continue
        if char in ('"', "'"):
            quote = char
            current = []
    return values


def _coerce_scalar_token(value: str) -> Any:
    normalized = str(value or "").strip()
    lowered = normalized.lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    try:
        if "." in normalized:
            return float(normalized)
        return int(normalized)
    except Exception:
        return normalized


def _safe_int(value: object, *, default: int) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)
