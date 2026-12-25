"""Voice task parsing and response construction."""

from __future__ import annotations


def _mentions_voice_helper(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("voice", "голос", "распознаван"))


def _looks_like_voice_open_llm_settings_task(text: str) -> bool:
    if not text:
        return False
    return (
        _mentions_voice_helper(text)
        and "llm" in text
        and any(marker in text for marker in ("settings", "настрой", "open", "открой"))
    )


def _looks_like_voice_state_task(text: str) -> bool:
    if not text:
        return False
    return _mentions_voice_helper(text) and any(
        marker in text for marker in ("state", "status", "состоя", "статус", "готов")
    )


def _looks_like_voice_open_workspace_task(text: str) -> bool:
    if not text:
        return False
    return (
        _mentions_voice_helper(text)
        and any(
            marker in text
            for marker in ("workspace", "агент", "ассистент", "assistant")
        )
        and any(marker in text for marker in ("open", "открой", "покажи"))
    )
