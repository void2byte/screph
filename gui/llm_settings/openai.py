"""OpenAI model settings for the GUI."""

from __future__ import annotations


TITLE = "OpenAI"

STATIC_MODELS = [
    ("gpt-4.1", "GPT-4.1 (рекомендуется)"),
    ("gpt-4.1-mini", "GPT-4.1 Mini (быстрый, дешёвый)"),
    ("gpt-4o", "GPT-4o (универсальный)"),
    ("gpt-4o-mini", "GPT-4o Mini (экономный)"),
    ("o3-mini", "o3-mini (усиленное мышление)"),
]


def model_priority(model_id: str) -> tuple[int, int, str]:
    lowered = str(model_id or "").strip().lower()
    if lowered.startswith("gpt-5"):
        family = 0
    elif lowered.startswith("gpt-4.1"):
        family = 1
    elif lowered.startswith("gpt-4o"):
        family = 2
    elif lowered.startswith("chatgpt-4o"):
        family = 3
    elif lowered.startswith("o4"):
        family = 4
    elif lowered.startswith("o3"):
        family = 5
    elif lowered.startswith("o1"):
        family = 6
    else:
        family = 9

    if "nano" in lowered:
        size = 2
    elif "mini" in lowered:
        size = 1
    else:
        size = 0
    return (family, size, lowered)


def is_supported_model_id(model_id: str) -> bool:
    lowered = str(model_id or "").strip().lower()
    if not lowered:
        return False

    allowed_prefixes = (
        "gpt-",
        "o1",
        "o3",
        "o4",
        "chatgpt-4o",
    )
    if not lowered.startswith(allowed_prefixes):
        return False

    excluded_keywords = (
        "audio",
        "transcribe",
        "tts",
        "realtime",
        "search-preview",
        "search",
        "moderation",
        "embedding",
        "whisper",
        "dall-e",
        "image",
        "computer-use",
        "omni-moderation",
        "instruct",
        "babbage",
        "davinci",
        "ft:",
    )
    return not any(part in lowered for part in excluded_keywords)


def prepare_live_models(raw_models: object) -> list[tuple[str, str]]:
    items = raw_models if isinstance(raw_models, list) else []
    by_model_id: dict[str, int] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not is_supported_model_id(model_id):
            continue
        created_ts = int(item.get("created") or 0)
        by_model_id[model_id] = max(created_ts, by_model_id.get(model_id, 0))

    ordered = sorted(
        by_model_id.items(),
        key=lambda entry: (model_priority(entry[0]), -int(entry[1] or 0)),
    )
    return [(model_id, model_id) for model_id, _created_ts in ordered]
