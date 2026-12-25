"""Settings task parsing and response construction."""

from __future__ import annotations

from typing import Any
from ai_agent.intents.common import (
    _coerce_scalar_token,
)


def _looks_like_settings_issue_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("ошиб", "issue", "problem", "fallback")
    ) and any(marker in text for marker in ("настро", "settings", "config"))


def _parse_settings_open_target(text: str) -> str:
    open_markers = ("открой", "open")
    if not any(marker in text for marker in open_markers):
        return ""
    normalized = text
    for marker in (
        "открой",
        "open",
        "страницу",
        "page",
        "настроек",
        "settings",
        "вкладку",
    ):
        normalized = normalized.replace(marker, " ")
    target = " ".join(normalized.split()).strip()
    return target


def _looks_like_settings_current_page_task(text: str) -> bool:
    if not text:
        return False
    page_markers = ("текущ", "current", "сейчас", "opened", "открыт")
    scope_markers = ("страниц", "page", "вкладк", "settings", "настро")
    return any(marker in text for marker in page_markers) and any(
        marker in text for marker in scope_markers
    )


def _parse_settings_reset_key(text: str) -> str:
    if not any(
        marker in text for marker in ("reset", "default", "сброс", "по умолчанию")
    ):
        return ""
    return _parse_setting_key(text)


def _parse_setting_key(text: str) -> str:
    for token in text.replace(",", " ").split():
        if token.count(".") >= 1 and all(part for part in token.split(".")):
            return token.strip()
    return ""


def _looks_like_settings_registry_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text
        for marker in ("registry", "реестр", "providers", "provider", "specs", "спеки")
    ) and any(
        marker in text for marker in ("settings", "настро", "объяс", "поясн", "покажи")
    )


def _parse_settings_search_query(text: str) -> str:
    search_markers = ("найди", "поиск", "search", "найти")
    if not any(marker in text for marker in search_markers):
        return ""
    query = text
    for marker in (
        "найди",
        "найти",
        "поиск",
        "search",
        "в настройках",
        "настроек",
        "настройках",
        "settings",
    ):
        query = query.replace(marker, " ")
    return " ".join(query.split()).strip()


def _parse_settings_assignment(text: str) -> tuple[str, Any] | None:
    normalized = str(text or "").replace(",", " ")
    if not any(
        marker in normalized.lower()
        for marker in ("set", "change", "установ", "измен", "постав")
    ):
        return None
    for token in normalized.split():
        separator = "=" if "=" in token else ":" if ":" in token else ""
        if not separator:
            continue
        key, raw_value = token.split(separator, 1)
        key = key.strip().strip("`\"'")
        raw_value = raw_value.strip().strip("`\"'")
        if "." not in key or not raw_value:
            continue
        return key, _coerce_scalar_token(raw_value)
    return None
