"""Gemini model settings for the GUI."""

from __future__ import annotations


TITLE = "Gemini"

STATIC_MODELS = [
    ("gemini-3-pro-preview", "Gemini 3 Pro (reasoning, предпросмотр)"),
    ("gemini-2.5-pro", "Gemini 2.5 Pro (флагман)"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash (быстрый)"),
    ("gemini-2.0-flash", "Gemini 2.0 Flash"),
    ("gemini-2.0-flash-lite", "Gemini 2.0 Flash Lite (экономный)"),
]


def model_priority(model_id: str) -> tuple[int, int, str]:
    lowered = str(model_id or "").strip().lower()
    if lowered.startswith("gemini-3"):
        family = 0
    elif lowered.startswith("gemini-2.5-pro"):
        family = 1
    elif lowered.startswith("gemini-2.5-flash"):
        family = 2
    elif lowered.startswith("gemini-2.0-flash"):
        family = 3
    elif lowered.startswith("gemini-1.5-pro"):
        family = 4
    elif lowered.startswith("gemini-1.5-flash"):
        family = 5
    else:
        family = 9

    if "lite" in lowered:
        size = 2
    elif "flash" in lowered:
        size = 1
    else:
        size = 0
    return (family, size, lowered)


def _extract_model_id(item: dict) -> str:
    raw_name = str(item.get("name") or "").strip()
    return raw_name.split("/", 1)[1] if "/" in raw_name else raw_name


def is_supported_model(item: dict) -> bool:
    model_id = _extract_model_id(item)
    lowered = model_id.lower()
    if not lowered.startswith("gemini"):
        return False

    methods = item.get("supportedGenerationMethods")
    methods = methods if isinstance(methods, list) else []
    if methods and "generateContent" not in methods:
        return False

    excluded_keywords = (
        "embedding",
        "aqa",
        "imagegeneration",
        "tts",
        "transcribe",
    )
    return not any(part in lowered for part in excluded_keywords)


def prepare_live_models(raw_models: object) -> list[tuple[str, str]]:
    items = raw_models if isinstance(raw_models, list) else []
    model_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        if not is_supported_model(item):
            continue
        model_id = _extract_model_id(item)
        if model_id:
            model_ids.add(model_id)

    ordered = sorted(model_ids, key=model_priority)
    return [(model_id, model_id) for model_id in ordered]
