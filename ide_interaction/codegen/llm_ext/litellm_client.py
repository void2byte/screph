from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from llm.core.profiles import LLMProfileService, read_profile_secret
from screph_process.messages import translate


@dataclass(frozen=True)
class LiteLLMConfig:
    profile_id: str = ""
    kind: str = ""
    model: str = ""
    api_base: str = ""
    api_key: str = ""


def _default_read_secret(key: str, default: str = "") -> str:
    return read_profile_secret(key, default)


def load_litellm_config(
    read_secret: Optional[Callable[[str, str], str]] = None,
    *,
    settings_manager=None,
    profile_id: str = "",
    feature: str = "codegen",
) -> LiteLLMConfig:
    profile_service = LLMProfileService(
        settings_manager=settings_manager,
        read_secret=read_secret or _default_read_secret,
    )
    profile = profile_service.resolve_profile(profile_id=profile_id, feature=feature)
    return LiteLLMConfig(
        profile_id=profile.id,
        kind=profile.kind,
        model=profile.model,
        api_base=(profile.api_base or "").strip(),
        api_key=profile_service.get_api_key(profile.id),
    )


def _normalize_openai_base_for_models(api_base: str) -> str:
    base = (api_base or "").strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/v1"):
        return base + "/models"
    return base + "/v1/models"


def list_models(*, api_base: str, api_key: str = "", timeout_s: float = 2.0) -> list[str]:
    url = _normalize_openai_base_for_models(api_base)
    if not url:
        return []

    req = urllib.request.Request(url, method="GET")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")

    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            raw = resp.read()
    except Exception:
        return []

    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return []

    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []

    out: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mid = item.get("id")
        if isinstance(mid, str) and mid.strip():
            out.append(mid.strip())
    return out


def probe_litellm_endpoint(
    *,
    api_base: str,
    api_key: str = "",
    timeout_s: float = 1.5,
) -> Dict[str, Any]:
    base = (api_base or "").strip().rstrip("/")
    if not base:
        return {"ok": False, "details": translate(
            "CodeIntegrationMessages",
            "API base профиля пуст",
        )}

    for path in ("/health", "/v1/models"):
        url = base + path
        req = urllib.request.Request(url, method="GET")
        if api_key:
            req.add_header("Authorization", f"Bearer {api_key}")
        try:
            with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
                _ = resp.read(256)
            return {"ok": True, "details": f"OK: {path}"}
        except urllib.error.HTTPError as e:
            return {"ok": False, "details": f"HTTP {int(e.code)}: {path}"}
        except Exception:
            continue

    return {"ok": False, "details": translate("CodeIntegrationMessages", "Нет ответа от LiteLLM")}


def completion_text(
    *,
    model: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    api_base: str = "",
    api_key: str = "",
) -> Dict[str, Any]:
    from llm.core.execution_policy import require_metered_execution
    require_metered_execution("direct Codegen completion")
    import litellm

    kwargs: Dict[str, Any] = {}
    if api_key:
        kwargs["api_key"] = api_key
    if api_base:
        kwargs["api_base"] = api_base
    if max_tokens is not None:
        kwargs["max_tokens"] = int(max_tokens)
    resp = litellm.completion(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        **kwargs,
    )

    text = ""
    try:
        text = resp.choices[0].message.content or ""
    except Exception:
        try:
            text = (
                resp.get("choices", [{}])[0].get("message", {}).get("content", "") or ""
            )
        except Exception:
            text = ""

    usage: Dict[str, Any] = {}
    try:
        raw_usage = getattr(resp, "usage", None)
        if isinstance(raw_usage, dict):
            usage = raw_usage
        else:
            usage = dict(raw_usage) if raw_usage is not None else {}
    except Exception:
        try:
            usage = resp.get("usage", {}) if isinstance(resp, dict) else {}
        except Exception:
            usage = {}

    return {"text": text, "usage": usage, "raw": resp}


def _extract_stream_delta_text(chunk: Any) -> str:
    try:
        choices = getattr(chunk, "choices", None)
        if choices is None and isinstance(chunk, dict):
            choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            return ""

        c0 = choices[0]
        delta = getattr(c0, "delta", None)
        if delta is None and isinstance(c0, dict):
            delta = c0.get("delta")

        if delta is not None:
            content = getattr(delta, "content", None)
            if content is None and isinstance(delta, dict):
                content = delta.get("content")
            return content or ""

        text = getattr(c0, "text", None)
        if text is None and isinstance(c0, dict):
            text = c0.get("text")
        return text or ""
    except Exception:
        return ""


def completion_text_stream(
    *,
    model: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    api_base: str = "",
    api_key: str = "",
    on_delta: Optional[Callable[[str], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    from llm.core.execution_policy import require_metered_execution
    require_metered_execution("direct Codegen stream")
    import litellm

    kwargs: Dict[str, Any] = {}
    if api_key:
        kwargs["api_key"] = api_key
    if api_base:
        kwargs["api_base"] = api_base
    if max_tokens is not None:
        kwargs["max_tokens"] = int(max_tokens)
    stream = litellm.completion(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        stream=True,
        **kwargs,
    )

    text_parts: list[str] = []
    last_chunk: Any = None
    for chunk in stream:
        last_chunk = chunk
        if should_stop is not None and should_stop():
            raise InterruptedError("Отменено пользователем")

        delta = _extract_stream_delta_text(chunk)
        if not delta:
            continue

        text_parts.append(delta)
        if on_delta is not None:
            try:
                on_delta(delta)
            except Exception:
                pass

    usage: Dict[str, Any] = {}
    try:
        raw_usage = getattr(last_chunk, "usage", None)
        if isinstance(raw_usage, dict):
            usage = raw_usage
        else:
            usage = dict(raw_usage) if raw_usage is not None else {}
    except Exception:
        try:
            usage = last_chunk.get("usage", {}) if isinstance(last_chunk, dict) else {}
        except Exception:
            usage = {}

    return {"text": "".join(text_parts), "usage": usage}


def _to_int(value: Any) -> int:
    try:
        if value is None:
            return 0
        return max(0, int(float(value)))
    except Exception:
        return 0


def _extract_usage_tokens(usage: Dict[str, Any]) -> tuple[int, int, int]:
    prompt_tokens = _to_int(
        usage.get("prompt_tokens")
        or usage.get("input_tokens")
        or usage.get("prompt_token_count")
    )
    completion_tokens = _to_int(
        usage.get("completion_tokens")
        or usage.get("output_tokens")
        or usage.get("candidates_token_count")
    )
    total_tokens = _to_int(
        usage.get("total_tokens")
        or usage.get("total_token_count")
        or (prompt_tokens + completion_tokens)
    )
    if total_tokens <= 0:
        total_tokens = prompt_tokens + completion_tokens
    return prompt_tokens, completion_tokens, total_tokens


def estimate_litellm_cost(*, model: str, usage: Dict[str, Any]) -> Dict[str, Any]:
    prompt_tokens, completion_tokens, total_tokens = _extract_usage_tokens(usage)
    result: Dict[str, Any] = {
        "model": str(model or ""),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
    }
    if total_tokens <= 0:
        return result

    try:
        import litellm

        payload = {
            "model": str(model or ""),
            "usage": {
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
                "total_tokens": int(total_tokens),
            },
        }
        cost_value = None
        try:
            cost_value = litellm.completion_cost(completion_response=payload)
        except TypeError:
            cost_value = litellm.completion_cost(
                model=str(model or ""),
                prompt_tokens=int(prompt_tokens),
                completion_tokens=int(completion_tokens),
            )
        if isinstance(cost_value, (int, float)):
            result["usd"] = float(cost_value)
            return result
    except Exception:
        pass

    model_key = str(model or "").strip().lower()
    known_rates = [
        ("gpt-4o-mini", (0.15, 0.60)),
        ("gpt-4o", (2.50, 10.00)),
        ("claude-3-5-haiku", (0.80, 4.00)),
        ("claude-3-5-sonnet", (3.00, 15.00)),
        ("claude-3-7-sonnet", (3.00, 15.00)),
        ("gemini-1.5-flash", (0.35, 1.05)),
        ("gemini-1.5-pro", (3.50, 10.50)),
        ("gemini-2.0-flash", (0.35, 1.05)),
    ]
    price_in = 0.0
    price_out = 0.0
    for key, rates in known_rates:
        if key in model_key:
            price_in, price_out = rates
            break
    if price_in > 0.0 or price_out > 0.0:
        usd = (float(prompt_tokens) / 1_000_000.0) * price_in + (
            float(completion_tokens) / 1_000_000.0
        ) * price_out
        result["usd"] = float(usd)
        result["usd_estimated"] = True
    return result
