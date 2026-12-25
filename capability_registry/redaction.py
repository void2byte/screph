"""Defensive redaction for capability evidence."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit, urlunsplit


_SENSITIVE_KEY_PARTS = (
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "password",
    "secret",
    "token",
)
_PATH_KEY_PARTS = (
    "path",
    "directory",
    "filename",
)
_MAX_DEPTH = 4
_MAX_ITEMS = 64
_MAX_STRING = 512


def sanitize_evidence_facts(facts: Mapping[str, Any]) -> dict[str, Any]:
    return {
        str(key): _sanitize_value(str(key), value, depth=0)
        for key, value in list(facts.items())[:_MAX_ITEMS]
    }


def _sanitize_value(key: str, value: Any, *, depth: int) -> Any:
    lowered = key.lower()
    if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
        return "<redacted>"
    if any(part in lowered for part in _PATH_KEY_PARTS):
        return "<path-redacted>"
    if depth >= _MAX_DEPTH:
        return "<truncated>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _sanitize_string(value)
    if isinstance(value, Mapping):
        return {
            str(child_key): _sanitize_value(
                str(child_key),
                child_value,
                depth=depth + 1,
            )
            for child_key, child_value in list(value.items())[:_MAX_ITEMS]
        }
    if isinstance(value, Sequence) and not isinstance(
        value,
        (str, bytes, bytearray),
    ):
        return [
            _sanitize_value(key, item, depth=depth + 1)
            for item in list(value)[:_MAX_ITEMS]
        ]
    return _sanitize_string(str(value))


def _sanitize_string(value: str) -> str:
    text = str(value or "")
    if "://" in text:
        try:
            parsed = urlsplit(text)
            # Surrounding text or a second URL would keep its credentials.
            if not parsed.scheme or "://" in parsed.netloc + parsed.path:
                return "<url-redacted>"
            hostname = parsed.hostname or ""
            if parsed.port:
                hostname = f"{hostname}:{parsed.port}"
            text = urlunsplit((parsed.scheme, hostname, parsed.path, "", ""))
        except Exception:
            text = "<url-redacted>"
    if len(text) > _MAX_STRING:
        return f"{text[:_MAX_STRING]}…"
    return text
