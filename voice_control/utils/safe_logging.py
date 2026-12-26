"""Explicit configuration fields selected by the provider for its log entry."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def safe_config_summary(
    config: Mapping[str, Any] | None,
    *,
    allowed_keys: Iterable[str],
) -> dict[str, Any]:
    source = config or {}
    return {key: source[key] for key in allowed_keys if key in source}
