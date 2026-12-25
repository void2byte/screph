"""Safe summaries for configuration values written to logs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Iterable


REDACTED = "<redacted>"
_SENSITIVE_KEY_PARTS = (
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "folder_id",
    "iam_token",
    "password",
    "private_key",
    "secret",
    "token",
)


def is_sensitive_config_key(key: object) -> bool:
    normalized = str(key or "").strip().lower().replace("-", "_")
    return any(part in normalized for part in _SENSITIVE_KEY_PARTS)


def redact_sensitive_config(value: Any) -> Any:
    """Recursively redact values whose mapping keys indicate credentials."""
    if isinstance(value, Mapping):
        redacted: dict[Any, Any] = {}
        for key, item in value.items():
            redacted[key] = (
                REDACTED
                if is_sensitive_config_key(key)
                else redact_sensitive_config(item)
            )
        return redacted
    if isinstance(value, tuple):
        return tuple(redact_sensitive_config(item) for item in value)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [redact_sensitive_config(item) for item in value]
    return value


def safe_config_summary(
    config: Mapping[str, Any] | None,
    *,
    allowed_keys: Iterable[str],
) -> dict[str, Any]:
    """Return an allowlisted, recursively redacted config summary."""
    source = config or {}
    summary: dict[str, Any] = {}
    for key in allowed_keys:
        if is_sensitive_config_key(key):
            raise ValueError(f"Sensitive key cannot be allowlisted for logging: {key}")
        if key in source:
            summary[key] = redact_sensitive_config(source[key])
    return summary
