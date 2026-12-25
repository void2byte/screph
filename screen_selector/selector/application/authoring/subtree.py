from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from screen_selector.selector.domain.models import ScreenElement

logger = logging.getLogger(__name__)


def element_subtree_ids(
    elements_data: Mapping[str, Any] | None,
    root_ids: object,
) -> list[str]:
    elements = elements_data if isinstance(elements_data, Mapping) else {}
    roots = _normalized_ids(root_ids)
    if not roots:
        return []

    children_by_parent: dict[str, list[str]] = {}
    known_ids: set[str] = set()
    for key, raw in elements.items():
        element_id = _element_id(key, raw)
        if not element_id:
            logger.error(
                "Element visibility: skip element without id: key=%r value=%r",
                key,
                raw,
            )
            continue
        known_ids.add(element_id)
        parent_id = _parent_id(raw)
        if parent_id:
            children_by_parent.setdefault(parent_id, []).append(element_id)

    result: list[str] = []
    seen: set[str] = set()
    for root_id in roots:
        if root_id not in known_ids:
            _append_unique(result, seen, root_id)
            continue
        stack = [root_id]
        while stack:
            element_id = stack.pop()
            if element_id in seen:
                continue
            seen.add(element_id)
            result.append(element_id)
            for child_id in reversed(children_by_parent.get(element_id, ())):
                stack.append(child_id)
    return result


def _normalized_ids(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    else:
        try:
            items = list(value)  # type: ignore[arg-type]
        except TypeError:
            items = [value]
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _element_id(key: object, raw: object) -> str:
    if isinstance(raw, ScreenElement):
        return str(raw.id or key or "").strip()
    if isinstance(raw, Mapping):
        return str(raw.get("id") or key or "").strip()
    return str(key or "").strip()


def _parent_id(raw: object) -> str:
    if isinstance(raw, ScreenElement):
        return str(raw.parent_id or "").strip()
    if isinstance(raw, Mapping):
        return str(raw.get("parent_id") or "").strip()
    return ""


def _append_unique(result: list[str], seen: set[str], element_id: str) -> None:
    if element_id and element_id not in seen:
        seen.add(element_id)
        result.append(element_id)
