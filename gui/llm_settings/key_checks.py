"""Provider API-key validation helpers for the LLM settings GUI."""

from __future__ import annotations

from dataclasses import dataclass

import requests

from voice_control.utils.openai_speech import (
    extract_openai_error_message,
    list_visible_openai_speech_models,
)

from . import anthropic, gemini, openai


@dataclass(frozen=True)
class ProviderKeyCheckResult:
    """Structured result of a provider key check."""

    ok: bool
    level: str
    summary: str
    details: str = ""

    def message(self) -> str:
        if self.details:
            return f"{self.summary}\n{self.details}"
        return self.summary


def run_provider_key_check(
    provider: str,
    api_key: str,
    *,
    mode: str = "quick",
    timeout_s: float = 12.0,
) -> ProviderKeyCheckResult:
    """Run the selected API-key check for a provider."""

    normalized_provider = str(provider or "").strip().lower()
    normalized_mode = str(mode or "quick").strip().lower()
    normalized_key = str(api_key or "").strip()

    if not normalized_key:
        return ProviderKeyCheckResult(
            ok=False,
            level="error",
            summary="API key is empty.",
        )

    if normalized_provider == "openai":
        return _run_openai_check(normalized_key, normalized_mode, timeout_s)
    if normalized_provider == "anthropic":
        return _run_anthropic_check(normalized_key, normalized_mode, timeout_s)
    if normalized_provider == "gemini":
        return _run_gemini_check(normalized_key, normalized_mode, timeout_s)
    return ProviderKeyCheckResult(
        ok=False,
        level="error",
        summary="Unknown provider.",
    )


def _run_openai_check(
    api_key: str,
    mode: str,
    timeout_s: float,
) -> ProviderKeyCheckResult:
    response = requests.get(
        "https://api.openai.com/v1/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout_s,
    )
    error = _result_from_http_error("OpenAI", response)
    if error is not None:
        return error

    payload = response.json()
    raw_models = payload.get("data", []) if isinstance(payload, dict) else []
    llm_models = [model_id for model_id, _name in openai.prepare_live_models(raw_models)]

    if mode == "quick":
        return ProviderKeyCheckResult(
            ok=True,
            level="success",
            summary="OpenAI key authenticated successfully.",
            details=f"Visible LLM models: {len(llm_models)}.",
        )

    if not llm_models:
        return ProviderKeyCheckResult(
            ok=False,
            level="warning",
            summary="OpenAI key authenticated, but no visible LLM models were returned.",
            details="Check project access, billing, and model permissions.",
        )

    top_models = ", ".join(llm_models[:4])
    if mode == "models":
        return ProviderKeyCheckResult(
            ok=True,
            level="success",
            summary=f"OpenAI returned {len(llm_models)} visible LLM models.",
            details=f"Examples: {top_models}.",
        )

    vision_count = sum(
        1 for model_id in llm_models if model_id.startswith(("gpt-4.1", "gpt-4o", "gpt-5"))
    )
    reasoning_count = sum(
        1 for model_id in llm_models if model_id.startswith(("o1", "o3", "o4", "gpt-5"))
    )
    fast_count = sum(
        1 for model_id in llm_models if any(token in model_id for token in ("mini", "nano"))
    )
    speech_models, speech_error = list_visible_openai_speech_models(
        api_key,
        timeout_s=timeout_s,
        force_refresh=True,
    )

    details_parts = [
        f"LLM models: {len(llm_models)}.",
        f"Vision-capable families: {vision_count}.",
        f"Reasoning families: {reasoning_count}.",
        f"Fast/small variants: {fast_count}.",
        f"Recommended examples: {top_models}.",
    ]
    if speech_models:
        details_parts.append(f"Speech models visible: {len(speech_models)}.")
    elif speech_error:
        details_parts.append(f"Speech API note: {speech_error}")

    return ProviderKeyCheckResult(
        ok=True,
        level="success",
        summary="OpenAI key works and returned a capability summary.",
        details=" ".join(details_parts),
    )


def _run_anthropic_check(
    api_key: str,
    mode: str,
    timeout_s: float,
) -> ProviderKeyCheckResult:
    response = requests.get(
        "https://api.anthropic.com/v1/models",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        timeout=timeout_s,
    )
    error = _result_from_http_error("Anthropic", response)
    if error is not None:
        return error

    payload = response.json()
    raw_models = payload.get("data", []) if isinstance(payload, dict) else []
    llm_models = [model_id for model_id, _name in anthropic.prepare_live_models(raw_models)]

    if mode == "quick":
        return ProviderKeyCheckResult(
            ok=True,
            level="success",
            summary="Anthropic key authenticated successfully.",
            details=f"Visible Claude models: {len(llm_models)}.",
        )

    if not llm_models:
        return ProviderKeyCheckResult(
            ok=False,
            level="warning",
            summary="Anthropic key authenticated, but no Claude models were returned.",
            details="Check account access and provider permissions.",
        )

    top_models = ", ".join(llm_models[:4])
    if mode == "models":
        return ProviderKeyCheckResult(
            ok=True,
            level="success",
            summary=f"Anthropic returned {len(llm_models)} visible Claude models.",
            details=f"Examples: {top_models}.",
        )

    opus_count = sum(1 for model_id in llm_models if "opus" in model_id)
    sonnet_count = sum(1 for model_id in llm_models if "sonnet" in model_id)
    haiku_count = sum(1 for model_id in llm_models if "haiku" in model_id)
    return ProviderKeyCheckResult(
        ok=True,
        level="success",
        summary="Anthropic key works and returned a capability summary.",
        details=(
            f"Claude models: {len(llm_models)}. "
            f"Opus: {opus_count}. Sonnet: {sonnet_count}. Haiku: {haiku_count}. "
            f"Recommended examples: {top_models}."
        ),
    )


def _run_gemini_check(
    api_key: str,
    mode: str,
    timeout_s: float,
) -> ProviderKeyCheckResult:
    collected = []
    page_token = ""
    url = "https://generativelanguage.googleapis.com/v1beta/models"

    while True:
        params = {"key": api_key, "pageSize": 1000}
        if page_token:
            params["pageToken"] = page_token

        response = requests.get(url, params=params, timeout=timeout_s)
        error = _result_from_http_error("Gemini", response)
        if error is not None:
            return error

        payload = response.json()
        models = payload.get("models", []) if isinstance(payload, dict) else []
        if isinstance(models, list):
            collected.extend(models)

        page_token = (
            str(payload.get("nextPageToken") or "").strip()
            if isinstance(payload, dict)
            else ""
        )
        if not page_token:
            break

    llm_models = [model_id for model_id, _name in gemini.prepare_live_models(collected)]

    if mode == "quick":
        return ProviderKeyCheckResult(
            ok=True,
            level="success",
            summary="Gemini key authenticated successfully.",
            details=f"Visible Gemini models: {len(llm_models)}.",
        )

    if not llm_models:
        return ProviderKeyCheckResult(
            ok=False,
            level="warning",
            summary="Gemini key authenticated, but no visible Gemini models were returned.",
            details="Check API enablement and project permissions.",
        )

    top_models = ", ".join(llm_models[:4])
    if mode == "models":
        return ProviderKeyCheckResult(
            ok=True,
            level="success",
            summary=f"Gemini returned {len(llm_models)} visible models.",
            details=f"Examples: {top_models}.",
        )

    flash_count = sum(1 for model_id in llm_models if "flash" in model_id)
    pro_count = sum(1 for model_id in llm_models if "pro" in model_id)
    image_count = sum(
        1
        for model_id in llm_models
        if any(token in model_id for token in ("vision", "image", "gemini-2.0", "gemini-2.5"))
    )
    return ProviderKeyCheckResult(
        ok=True,
        level="success",
        summary="Gemini key works and returned a capability summary.",
        details=(
            f"Gemini models: {len(llm_models)}. "
            f"Flash: {flash_count}. Pro: {pro_count}. "
            f"Likely multimodal/image-capable: {image_count}. "
            f"Recommended examples: {top_models}."
        ),
    )


def _result_from_http_error(
    provider_name: str,
    response: requests.Response,
) -> ProviderKeyCheckResult | None:
    if response.status_code == 200:
        return None

    message = ""
    level = "error"
    summary = f"{provider_name} request failed with HTTP {response.status_code}."

    try:
        payload = response.json()
    except Exception:
        payload = None

    if provider_name == "OpenAI":
        extracted = extract_openai_error_message(response)
        if extracted:
            message = extracted
    elif isinstance(payload, dict):
        if isinstance(payload.get("error"), dict):
            message = str(payload["error"].get("message") or "").strip()
        elif payload.get("error"):
            message = str(payload.get("error") or "").strip()
        elif payload.get("message"):
            message = str(payload.get("message") or "").strip()

    if response.status_code in {401, 403}:
        summary = f"{provider_name} rejected the key."
    elif response.status_code == 429:
        level = "warning"
        summary = f"{provider_name} key is valid, but quota or rate limits were hit."

    details = message or response.text.strip()
    return ProviderKeyCheckResult(
        ok=False,
        level=level,
        summary=summary,
        details=details,
    )
