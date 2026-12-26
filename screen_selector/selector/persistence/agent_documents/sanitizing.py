"""Bound selected document values by the projection profile."""

from __future__ import annotations

from typing import Any, Mapping

from .contracts import MAX_NESTED_ITEMS, _ProjectionAudit


def _bounded_value(
    value: object,
    *,
    path: str,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
    depth: int = 0,
) -> Any:
    if depth > 16:
        audit.truncate(path)
        return None
    if isinstance(value, str):
        return _bounded_text(value, path=path, profile=profile, audit=audit)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            projected = _bounded_value(
                child,
                path=f"{path}.{key_text}",
                profile=profile,
                audit=audit,
                depth=depth + 1,
            )
            if projected not in (None, "", [], {}) or bool(
                profile["include_empty_sections"]
            ):
                result[key_text] = projected
        return result
    if isinstance(value, (list, tuple)):
        items = list(value)
        if len(items) > MAX_NESTED_ITEMS:
            audit.truncate(path)
            items = items[:MAX_NESTED_ITEMS]
        return [
            _bounded_value(
                child,
                path=f"{path}[{index}]",
                profile=profile,
                audit=audit,
                depth=depth + 1,
            )
            for index, child in enumerate(items)
        ]
    return _bounded_text(str(value), path=path, profile=profile, audit=audit)


def _bounded_text(
    value: object,
    *,
    path: str,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> str:
    text = str(value or "")
    limit = int(profile["max_text_chars"])
    if len(text) <= limit:
        return text
    audit.truncate(path)
    return text[:limit]


def _drop_empty(value: Mapping[str, Any]) -> dict[str, Any]:
    return {
        str(key): child
        for key, child in value.items()
        if child not in (None, "", [], {})
    }


def _drop_empty_recursive(value: Any, *, keep_empty: bool) -> Any:
    if keep_empty:
        return value
    if isinstance(value, dict):
        result = {
            key: _drop_empty_recursive(child, keep_empty=False)
            for key, child in value.items()
        }
        return _drop_empty(result)
    if isinstance(value, list):
        return [
            projected
            for child in value
            if (projected := _drop_empty_recursive(child, keep_empty=False))
            not in (None, "", [], {})
        ]
    return value


def _mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _sequence(value: object) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []
