from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from .catalog import LLMModelCatalogService
from .contracts import LLMProfile
from .profiles import LLMProfileService
from screph_process.messages import translate


@dataclass(frozen=True)
class LLMAccessStatus:
    configured: bool
    authenticated: bool
    profile_id: str = ""
    model: str = ""
    details: str = ""
    error_code: str = ""
    allowed_models: tuple[str, ...] = ()
    budget: dict[str, Any] = field(default_factory=dict)
    rate_limits: dict[str, Any] = field(default_factory=dict)


class LLMAccessService:
    def __init__(
        self,
        profile_service: LLMProfileService | None = None,
        catalog_service: LLMModelCatalogService | None = None,
    ) -> None:
        if profile_service is None:
            raise ValueError(
                "LLMAccessService requires an injected LLMProfileService"
            )
        self.profile_service = profile_service
        self.catalog_service = catalog_service or LLMModelCatalogService(
            self.profile_service
        )

    def check_profile(self, profile: LLMProfile) -> LLMAccessStatus:
        if not profile.enabled:
            return LLMAccessStatus(
                configured=False,
                authenticated=False,
                profile_id=profile.id,
                model=profile.model,
                details=translate("LlmMessages", "Профиль отключен"),
                error_code="not_configured",
            )
        if profile.kind == "chatgpt":
            from .chatgpt import get_chatgpt_service
            from .errors import LLMError

            try:
                state = get_chatgpt_service(self.profile_service.settings_manager).refresh()
                return LLMAccessStatus(
                    configured=True, authenticated=state.authenticated, profile_id=profile.id,
                    model=profile.model, details="ChatGPT / Codex" if state.authenticated else "Sign in to ChatGPT",
                    error_code=state.error_code or ("" if state.authenticated else "auth_failed"),
                    allowed_models=tuple(item.id for item in state.models),
                    rate_limits={str(index): asdict(limit) for index, limit in enumerate(state.limits)},
                )
            except LLMError as exc:
                return LLMAccessStatus(configured=True, authenticated=False, profile_id=profile.id,
                                       model=profile.model, details=str(exc), error_code=exc.code)
        api_key = self.profile_service.get_api_key(profile.id)
        if profile.kind == "proxy" and (not profile.api_base or not api_key):
            return LLMAccessStatus(
                configured=False,
                authenticated=False,
                profile_id=profile.id,
                model=profile.model,
                details=translate("LlmMessages", "Для LiteLLM Proxy нужны URL и virtual key"),
                error_code="not_configured",
            )
        if (
            profile.kind == "direct"
            and direct_profile_requires_key(profile)
            and not api_key
        ):
            return LLMAccessStatus(
                configured=False,
                authenticated=False,
                profile_id=profile.id,
                model=profile.model,
                details=translate("LlmMessages", "Для direct-профиля нужен API key"),
                error_code="not_configured",
            )
        try:
            models = self.catalog_service.list_models(profile)
        except Exception as exc:
            return LLMAccessStatus(
                configured=True,
                authenticated=False,
                profile_id=profile.id,
                model=profile.model,
                details=str(exc),
                error_code="auth_failed",
            )
        budget: dict[str, Any] = {}
        rate_limits: dict[str, Any] = {}
        details = "OK"
        if profile.kind == "proxy":
            try:
                key_info = self._fetch_proxy_key_info(profile, api_key)
                budget, rate_limits = _extract_proxy_resource_status(key_info)
            except Exception as exc:
                details = f"OK; resource status unavailable: {exc}"
        return LLMAccessStatus(
            configured=True,
            authenticated=True,
            profile_id=profile.id,
            model=profile.model,
            details=details,
            # A configured fallback keeps a manual model selectable, but a
            # successful catalog request does not verify that model's access.
            allowed_models=tuple(
                item.id for item in models if item.source not in {"manual", "profile_manual"}
            ),
            budget=budget,
            rate_limits=rate_limits,
        )

    def check_role(self, role: str) -> LLMAccessStatus:
        try:
            profile = self.profile_service.resolve_profile(feature=role)
        except Exception as exc:
            return LLMAccessStatus(
                configured=False,
                authenticated=False,
                details=str(exc),
                error_code="not_configured",
            )
        return self.check_profile(profile)

    def _fetch_proxy_key_info(
        self,
        profile: LLMProfile,
        api_key: str,
    ) -> dict[str, Any]:
        api_base = str(profile.api_base or "").strip().rstrip("/")
        if not api_base or not api_key:
            return {}
        headers = {"Authorization": f"Bearer {api_key}"}
        last_error: Exception | None = None
        for base in _proxy_management_bases(api_base):
            for suffix in ("/key/info", "/v1/key/info"):
                try:
                    response = httpx.get(
                        f"{base}{suffix}",
                        headers=headers,
                        timeout=10.0,
                    )
                    response.raise_for_status()
                    payload = response.json()
                    return payload if isinstance(payload, dict) else {}
                except Exception as exc:
                    last_error = exc
        if last_error is not None:
            raise last_error
        return {}


def direct_profile_requires_key(profile: LLMProfile) -> bool:
    if profile.id in {"custom_openai_compat", "ollama_local", "lmstudio_local"}:
        return False
    model = profile.model.lower()
    if model.startswith(("ollama/", "lm_studio/", "local/")):
        return False
    if profile.api_base and not model.startswith(("openai/", "anthropic/", "gemini/")):
        return False
    return True


def _proxy_management_bases(api_base: str) -> tuple[str, ...]:
    base = api_base.rstrip("/")
    bases = []
    if base.endswith("/v1"):
        bases.append(base[:-3])
    bases.append(base)
    result: list[str] = []
    seen: set[str] = set()
    for item in bases:
        if item and item not in seen:
            result.append(item)
            seen.add(item)
    return tuple(result)


def _extract_proxy_resource_status(
    payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    info = payload.get("info") if isinstance(payload, dict) else {}
    if isinstance(info, list):
        info = next((item for item in info if isinstance(item, dict)), {})
    if not isinstance(info, dict):
        return {}, {}

    budget = _pick_fields(
        info,
        (
            "spend",
            "max_budget",
            "soft_budget",
            "budget_duration",
            "budget_reset_at",
            "expires",
            "key_alias",
            "team_id",
            "user_id",
            "metadata",
            "models",
            "model_max_budget",
        ),
    )
    budget_table = info.get("litellm_budget_table")
    if isinstance(budget_table, dict):
        for key, value in _pick_fields(
            budget_table,
            (
                "max_budget",
                "soft_budget",
                "budget_duration",
                "budget_reset_at",
                "created_at",
                "updated_at",
            ),
        ).items():
            budget[f"budget_table.{key}"] = value

    rate_limits = _pick_fields(
        info,
        (
            "rpm_limit",
            "tpm_limit",
            "max_parallel_requests",
            "model_rpm_limit",
            "model_tpm_limit",
        ),
    )
    return budget, rate_limits


def _pick_fields(source: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in names:
        value = source.get(name)
        if value not in (None, "", [], {}):
            result[name] = value
    return result
