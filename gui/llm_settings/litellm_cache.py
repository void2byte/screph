"""LiteLLM model-list caching helpers for the GUI."""

from __future__ import annotations

import json
import time
from pathlib import Path

from utils.app_paths import get_runtime_file


def cache_file(cache_root: Path | None = None) -> Path:
    if cache_root is not None:
        return (cache_root / "settings_modules" / "litellm_models_cache_gui.json").resolve()

    return get_runtime_file("settings_modules", "litellm_models_cache_gui.json")


def read_cache(cache_root: Path | None = None) -> dict:
    path = cache_file(cache_root)
    if not path.exists():
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
        payload = json.loads(raw)
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def write_cache(payload: dict, cache_root: Path | None = None) -> None:
    path = cache_file(cache_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def get_litellm_models_cached(
    *,
    api_base: str,
    api_key: str,
    timeout_s: float = 2.5,
    force_refresh: bool = False,
    cache_root: Path | None = None,
) -> tuple[list[str], str]:
    key = str(api_base or "").strip()
    now = int(time.time())
    ttl_s = 3600
    cache = read_cache(cache_root)
    by_base = cache.get("by_base") if isinstance(cache.get("by_base"), dict) else {}
    entry = by_base.get(key) if isinstance(by_base.get(key), dict) else {}
    cached_models = entry.get("models") if isinstance(entry.get("models"), list) else []
    cached_models = [str(x).strip() for x in cached_models if str(x).strip()]
    cached_ts = int(entry.get("ts") or 0)
    if not force_refresh and cached_models and (now - cached_ts) <= ttl_s:
        return (cached_models, "cache")

    fresh: list[str] = []
    try:
        from ide_interaction.codegen.llm_ext.litellm_client import (
            list_models as _litellm_list_models,
        )

        fresh = _litellm_list_models(
            api_base=str(api_base or ""),
            api_key=str(api_key or ""),
            timeout_s=float(timeout_s),
        )
    except Exception:
        fresh = []

    if fresh:
        unique = sorted({str(x).strip() for x in fresh if str(x).strip()})
        by_base[key] = {"ts": now, "models": unique}
        cache["by_base"] = by_base
        write_cache(cache, cache_root)
        return (unique, "network")

    if cached_models:
        return (cached_models, "stale_cache")
    return ([], "none")
