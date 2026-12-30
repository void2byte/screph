from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from .contracts import LLMProfile
from .profiles import LLMProfileService


@dataclass(frozen=True)
class LLMModelInfo:
    id: str
    label: str
    source: str = "manual"
    metadata: dict[str, Any] | None = None


class LLMModelCatalogService:
    def __init__(self, profile_service: LLMProfileService | None = None) -> None:
        if profile_service is None:
            raise ValueError(
                "LLMModelCatalogService requires an injected LLMProfileService"
            )
        self.profile_service = profile_service

    def list_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        if profile.kind == "chatgpt":
            from .chatgpt import get_chatgpt_service

            state = get_chatgpt_service(self.profile_service.settings_manager).require_account()
            return [LLMModelInfo(id=item.id, label=item.label, source="chatgpt_account",
                                 metadata={"supports_vision": "image" in item.modalities})
                    for item in state.models]
        if profile.kind == "proxy":
            models = self._list_proxy_models(profile)
        elif profile.id != "custom_openai_compat" and _is_ollama_profile(profile):
            models = self._list_ollama_models(profile)
        elif profile.api_base:
            # Never send the credentials of a custom server to a vendor inferred from its model ID.
            models = self._list_openai_compatible_models(profile)
        elif _is_gemini_profile(profile):
            models = self._list_gemini_models(profile)
        elif _is_anthropic_profile(profile):
            models = self._list_anthropic_models(profile)
        elif _is_openrouter_profile(profile):
            models = self._list_openrouter_models(profile)
        elif _is_openai_profile(profile):
            models = self._list_openai_models(profile)
        else:
            models = []
        return models

    def describe_model(self, profile: LLMProfile, model_id: str) -> tuple[str, str]:
        """Get optional display and billing metadata without changing the requested route."""
        try:
            models = self.list_models(profile)
        except Exception:
            # An explicit alias can be usable even when the server has no /models API.
            return model_id, ""
        for item in models:
            if item.id == model_id:
                metadata = item.metadata or {}
                canonical = (
                    metadata.get("model_canonical_name")
                    or metadata.get("canonical_model")
                    or metadata.get("canonical_model_name")
                    or ""
                )
                return str(item.label or model_id).strip() or model_id, str(canonical).strip()
        return model_id, ""

    def _list_openai_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        api_key = self.profile_service.get_api_key(profile.id)
        payload = _get_json(
            "https://api.openai.com/v1/models",
            headers=_bearer_headers(api_key),
        )
        return _parse_openai_style_models(payload, source="openai")

    def _list_anthropic_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        api_key = self.profile_service.get_api_key(profile.id)
        payload = _get_json(
            "https://api.anthropic.com/v1/models",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
        )
        items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []
        result: list[LLMModelInfo] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id") or "").strip()
            if not model_id:
                continue
            display = str(item.get("display_name") or model_id).strip() or model_id
            if not model_id.startswith("anthropic/"):
                model_id = f"anthropic/{model_id}"
            result.append(
                LLMModelInfo(
                    id=model_id,
                    label=display,
                    source="anthropic",
                    metadata=dict(item),
                )
            )
        return result

    def _list_gemini_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        api_key = self.profile_service.get_api_key(profile.id)
        payload = _get_json(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": api_key},
        )
        items = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []
        result: list[LLMModelInfo] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods")
            if isinstance(methods, list) and not any(
                str(name) in {"generateContent", "streamGenerateContent"}
                for name in methods
            ):
                continue
            raw_name = str(item.get("name") or "").strip()
            if not raw_name:
                continue
            model_name = raw_name.split("/", 1)[-1]
            model_id = model_name if model_name.startswith("gemini/") else f"gemini/{model_name}"
            display = str(item.get("displayName") or model_name).strip() or model_name
            result.append(
                LLMModelInfo(
                    id=model_id,
                    label=display,
                    source="gemini",
                    metadata=dict(item),
                )
            )
        return result

    def _list_openrouter_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        api_key = self.profile_service.get_api_key(profile.id)
        headers = _bearer_headers(api_key)
        payload = None
        last_error: Exception | None = None
        for url in (
            "https://openrouter.ai/api/v1/models/user",
            "https://openrouter.ai/api/v1/models",
        ):
            try:
                payload = _get_json(url, headers=headers)
                break
            except Exception as exc:
                last_error = exc
        if payload is None:
            if last_error is not None:
                raise last_error
            return []
        return _parse_openrouter_models(payload)

    def _list_openai_compatible_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        api_key = self.profile_service.get_api_key(profile.id)
        payload = _get_json(
            _models_url(profile.api_base or ""),
            headers=_bearer_headers(api_key) if api_key else {},
        )
        return _parse_openai_style_models(payload, source="openai_compatible")

    def _list_ollama_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        api_base = _normalize_local_base(profile.api_base, "http://127.0.0.1:11434")
        payload = _get_json(f"{api_base}/api/tags")
        items = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []
        result: list[LLMModelInfo] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "").strip()
            if not name:
                continue
            model_id = name if name.startswith("ollama/") else f"ollama/{name}"
            result.append(
                LLMModelInfo(
                    id=model_id,
                    label=name,
                    source="ollama",
                    metadata=dict(item),
                )
            )
        return result

    def _list_proxy_models(self, profile: LLMProfile) -> list[LLMModelInfo]:
        api_base = str(profile.api_base or "").rstrip("/")
        if not api_base:
            return []
        api_key = self.profile_service.get_api_key(profile.id)
        headers = _bearer_headers(api_key) if api_key else {}
        last_error: Exception | None = None
        payload = None
        for suffix in ("/model/info", "/v1/model/info"):
            try:
                payload = _get_json(f"{api_base}{suffix}", headers=headers)
                break
            except Exception as exc:
                last_error = exc
        if payload is not None:
            items = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(items, list):
                items = payload if isinstance(payload, list) else []
            result: list[LLMModelInfo] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                model_id = str(
                    item.get("model_name") or item.get("id") or item.get("model") or ""
                ).strip()
                if not model_id:
                    continue
                metadata = {k: v for k, v in item.items() if k not in {"api_key"}}
                canonical = _proxy_canonical_model(metadata)
                if canonical:
                    metadata["model_canonical_name"] = canonical
                result.append(
                    LLMModelInfo(
                        id=model_id,
                        label=model_id,
                        source="proxy_model_info",
                        metadata=metadata,
                    )
                )
            return result
        payload = _get_json(_models_url(api_base), headers=headers)
        if payload is None and last_error is not None:
            raise last_error
        return _parse_openai_style_models(payload or {}, source="proxy_v1_models")


def _bearer_headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float = 10.0,
) -> Any:
    response = httpx.get(url, headers=headers, params=params, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _parse_openai_style_models(payload: dict[str, Any], *, source: str) -> list[LLMModelInfo]:
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    result: list[LLMModelInfo] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        result.append(
            LLMModelInfo(
                id=model_id,
                label=model_id,
                source=source,
                metadata=dict(item),
            )
        )
    return result


def _parse_openrouter_models(payload: dict[str, Any]) -> list[LLMModelInfo]:
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    result: list[LLMModelInfo] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        display = str(item.get("name") or model_id).strip() or model_id
        result.append(
            LLMModelInfo(
                id=model_id,
                label=display,
                source="openrouter",
                metadata=dict(item),
            )
        )
    return result


def _models_url(api_base: str) -> str:
    base = str(api_base or "").strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/v1"):
        return f"{base}/models"
    return f"{base}/v1/models"


def _normalize_local_base(value: str | None, default: str) -> str:
    text = str(value or "").strip().rstrip("/")
    return text or default


def _proxy_canonical_model(metadata: dict[str, Any]) -> str:
    model_info = metadata.get("model_info")
    if isinstance(model_info, dict):
        canonical = str(model_info.get("key") or "").strip()
        if canonical:
            return canonical
    params = metadata.get("litellm_params")
    if isinstance(params, dict):
        canonical = str(params.get("model") or "").strip()
        if canonical:
            return canonical
    return ""


def _is_openai_profile(profile: LLMProfile) -> bool:
    model = str(profile.model or "").lower()
    return model.startswith("openai/") or profile.id == "openai_direct"


def _is_anthropic_profile(profile: LLMProfile) -> bool:
    model = str(profile.model or "").lower()
    return model.startswith("anthropic/") or profile.id == "anthropic_direct"


def _is_gemini_profile(profile: LLMProfile) -> bool:
    model = str(profile.model or "").lower()
    return model.startswith("gemini/") or profile.id == "gemini_direct"


def _is_openrouter_profile(profile: LLMProfile) -> bool:
    model = str(profile.model or "").lower()
    return model.startswith("openrouter/") or profile.id == "openrouter_direct"


def _is_ollama_profile(profile: LLMProfile) -> bool:
    return profile.id == "ollama_local" or profile.model.lower().startswith(("ollama/", "ollama_chat/"))
