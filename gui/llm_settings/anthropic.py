"""Anthropic model settings for the GUI."""

from __future__ import annotations


TITLE = "Anthropic"

STATIC_MODELS = [
    ("claude-sonnet-4-20250514", "Claude 4 Sonnet (рекомендуется)"),
    ("claude-opus-4-20250514", "Claude 4 Opus (мощный)"),
    ("claude-3-7-sonnet-latest", "Claude 3.7 Sonnet"),
    ("claude-3-5-sonnet-latest", "Claude 3.5 Sonnet"),
    ("claude-3-5-haiku-latest", "Claude 3.5 Haiku (быстрый)"),
]


def model_priority(model_id: str) -> tuple[int, int, str]:
    lowered = str(model_id or "").strip().lower()
    if "opus-4" in lowered:
        family = 0
    elif "sonnet-4" in lowered:
        family = 1
    elif "3-7-sonnet" in lowered:
        family = 2
    elif "3-5-sonnet" in lowered:
        family = 3
    elif "3-5-haiku" in lowered:
        family = 4
    elif "haiku" in lowered:
        family = 5
    else:
        family = 9
    return (family, 0, lowered)


def is_supported_model_id(model_id: str) -> bool:
    lowered = str(model_id or "").strip().lower()
    if not lowered.startswith("claude-"):
        return False
    excluded_keywords = ("embed", "moderation", "safety")
    return not any(part in lowered for part in excluded_keywords)


def prepare_live_models(raw_models: object) -> list[tuple[str, str]]:
    items = raw_models if isinstance(raw_models, list) else []
    model_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not is_supported_model_id(model_id):
            continue
        model_ids.add(model_id)

    ordered = sorted(model_ids, key=model_priority)
    return [(model_id, model_id) for model_id in ordered]
