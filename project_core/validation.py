"""Neutral strict value primitives shared by Screph project contracts."""

from __future__ import annotations

from datetime import UTC, datetime
import re


_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_UTC_TIMESTAMP_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$"
)


def validate_sha256_digest(value: object) -> str:
    """Require the one canonical spelling used for SHA-256 evidence."""

    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError("digest must use exact sha256:<lowercase hex> syntax")
    return value


def validate_utc_timestamp(value: object) -> str:
    """Require a real RFC 3339 calendar instant in the UTC ``Z`` form."""

    if type(value) is not str or _UTC_TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise ValueError("timestamp must use exact RFC 3339 UTC Z syntax")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("timestamp is not a valid calendar instant") from exc
    if parsed.utcoffset() != UTC.utcoffset(parsed):
        raise ValueError("timestamp must be UTC")
    return value


__all__ = ["validate_sha256_digest", "validate_utc_timestamp"]
