from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, Literal

from .access import LLMAccessService, direct_profile_requires_key
from .catalog import LLMModelCatalogService, LLMModelInfo
from .contracts import LLMProfile
from .chatgpt import CHATGPT_KIND, CHATGPT_PROFILE_ID, CHATGPT_ROLES, get_chatgpt_service
from .profiles import LLMProfileService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLMConnectionDefinition:
    id: str
    label: str
    profile_id: str
    kind: Literal["direct", "proxy", "chatgpt"]
    default_model: str
    default_api_base: str = ""
    key_label: str = "API key"
    endpoint_label: str = ""
    endpoint_placeholder: str = ""
    api_key_required: bool = True
    endpoint_editable: bool = False
    advanced_only: bool = False


@dataclass(frozen=True)
class LLMConnectionState:
    connection_id: str
    label: str
    profile_id: str
    configured: bool
    authenticated: bool
    has_api_key: bool
    api_base: str = ""
    model_count: int = 0
    details: str = ""
    budget: dict[str, object] | None = None
    rate_limits: dict[str, object] | None = None


@dataclass(frozen=True)
class LLMAvailableModel:
    role: str
    connection_id: str
    provider_label: str
    profile_id: str
    model_id: str
    display_label: str
    source: str
    authenticated: bool
    configured: bool
    warning: str = ""


CONNECTION_DEFINITIONS: tuple[LLMConnectionDefinition, ...] = (
    LLMConnectionDefinition(
        id="chatgpt", label="ChatGPT / Codex", profile_id=CHATGPT_PROFILE_ID,
        kind="chatgpt", default_model="", api_key_required=False,
    ),
    LLMConnectionDefinition(
        id="openai",
        label="OpenAI",
        profile_id="openai_direct",
        kind="direct",
        default_model="openai/gpt-5-mini",
    ),
    LLMConnectionDefinition(
        id="anthropic",
        label="Anthropic",
        profile_id="anthropic_direct",
        kind="direct",
        default_model="anthropic/claude-3-5-sonnet-latest",
    ),
    LLMConnectionDefinition(
        id="gemini",
        label="Gemini",
        profile_id="gemini_direct",
        kind="direct",
        default_model="gemini/gemini-2.0-flash",
    ),
    LLMConnectionDefinition(
        id="openrouter",
        label="OpenRouter",
        profile_id="openrouter_direct",
        kind="direct",
        default_model="openai/gpt-4o-mini",
    ),
    LLMConnectionDefinition(
        id="ollama",
        label="Ollama",
        profile_id="ollama_local",
        kind="direct",
        default_model="ollama/llama3.2",
        default_api_base="http://127.0.0.1:11434",
        key_label="API key",
        endpoint_label="Endpoint",
        endpoint_placeholder="http://127.0.0.1:11434",
        api_key_required=False,
        endpoint_editable=True,
    ),
    LLMConnectionDefinition(
        id="lmstudio",
        label="LM Studio",
        profile_id="lmstudio_local",
        kind="direct",
        default_model="lmstudio/local-model",
        default_api_base="http://127.0.0.1:1234",
        key_label="API key",
        endpoint_label="Endpoint",
        endpoint_placeholder="http://127.0.0.1:1234",
        api_key_required=False,
        endpoint_editable=True,
    ),
    LLMConnectionDefinition(
        id="custom_openai_compat",
        label="Custom OpenAI-compatible",
        profile_id="custom_openai_compat",
        kind="direct",
        default_model="openai/gpt-4.1-mini",
        key_label="API key",
        endpoint_label="Endpoint",
        endpoint_placeholder="https://api.example/v1",
        api_key_required=False,
        endpoint_editable=True,
    ),
    LLMConnectionDefinition(
        id="litellm_proxy",
        label="LiteLLM Proxy",
        profile_id="litellm_proxy",
        kind="proxy",
        default_model="managed-model",
        key_label="Virtual key",
        endpoint_label="Proxy URL",
        endpoint_placeholder="http://localhost:4000",
        api_key_required=True,
        endpoint_editable=True,
        advanced_only=True,
    ),
)


class LLMConnectionService:
    def __init__(
        self,
        profile_service: LLMProfileService | None = None,
        catalog_service: LLMModelCatalogService | None = None,
        access_service: LLMAccessService | None = None,
    ) -> None:
        if profile_service is None:
            raise ValueError(
                "LLMConnectionService requires an injected LLMProfileService"
            )
        self.profile_service = profile_service
        self.catalog_service = catalog_service or LLMModelCatalogService(
            self.profile_service
        )
        self.access_service = access_service or LLMAccessService(
            self.profile_service,
            self.catalog_service,
        )
        self._access_status_by_profile: dict[str, Any] = {}

    def list_definitions(
        self, *, include_advanced: bool = False
    ) -> list[LLMConnectionDefinition]:
        return [
            item
            for item in CONNECTION_DEFINITIONS
            if include_advanced or not item.advanced_only
        ]

    def get_definition(self, connection_id: str) -> LLMConnectionDefinition:
        normalized = str(connection_id or "").strip().lower()
        for item in CONNECTION_DEFINITIONS:
            if item.id == normalized:
                return item
        raise KeyError(f"Unknown LLM connection: {connection_id}")

    def get_definition_by_profile_id(
        self,
        profile_id: str,
    ) -> LLMConnectionDefinition | None:
        normalized = str(profile_id or "").strip()
        for item in CONNECTION_DEFINITIONS:
            if item.profile_id == normalized:
                return item
        return None

    def get_profile_id(self, connection_id: str) -> str:
        return self.get_definition(connection_id).profile_id

    def get_api_key(self, connection_id: str) -> str:
        return self.profile_service.get_api_key(self.get_profile_id(connection_id))

    def delete_api_key(self, connection_id: str) -> None:
        self.profile_service.delete_api_key(self.get_profile_id(connection_id))

    def ensure_profile(self, connection_id: str) -> LLMProfile:
        definition = self.get_definition(connection_id)
        existing = self._existing_profile(definition)
        profile = self._build_profile(definition, existing=existing)
        if profile != existing:
            self.profile_service.save_profile(profile)
        return profile

    def ensure_profile_for_id(self, profile_id: str) -> LLMProfile:
        normalized = str(profile_id or "").strip()
        try:
            return self.profile_service.get_profile(normalized)
        except Exception as missing_error:
            definition = self.get_definition_by_profile_id(normalized)
            if definition is None:
                raise missing_error
        return self.ensure_profile(definition.id)

    def ensure_role_profile(self, role: str) -> LLMProfile | None:
        profile_id = self.profile_service.get_role_profile_id(role)
        if not profile_id:
            return None
        return self.ensure_profile_for_id(profile_id)

    def save_connection(
        self,
        connection_id: str,
        *,
        api_key: str | None = None,
        api_base: str | None = None,
        enabled: bool | None = None,
        refresh_models: bool = False,
    ) -> LLMProfile:
        definition = self.get_definition(connection_id)
        existing = self._existing_profile(definition)
        profile = self._build_profile(
            definition,
            existing=existing,
            api_base=api_base,
            enabled=enabled,
        )
        self.profile_service.save_profile(profile, api_key=api_key)
        if refresh_models:
            profile = self.refresh_models(connection_id)
        return profile

    def refresh_models(self, connection_id: str) -> LLMProfile:
        profile = self.ensure_profile(connection_id)
        models = self.catalog_service.list_models(profile)
        selected = _choose_preferred_model(models, current_model=profile.model)
        if selected and selected != profile.model:
            profile = replace(profile, model=selected)
            self.profile_service.save_profile(profile)
        return profile

    def get_state(self, connection_id: str) -> LLMConnectionState:
        definition = self.get_definition(connection_id)
        if definition.kind == CHATGPT_KIND:
            state = get_chatgpt_service(self.profile_service.settings_manager).snapshot
            return LLMConnectionState(
                connection_id=definition.id, label=definition.label, profile_id=definition.profile_id,
                configured=state.authenticated, authenticated=state.authenticated,
                has_api_key=False, model_count=len(state.models), details=state.error_code,
            )
        existing = self._existing_profile(definition)
        profile = existing or self._build_profile(definition)
        has_api_key = self.profile_service.profile_has_api_key(profile.id)
        if existing is None and not has_api_key:
            return LLMConnectionState(
                connection_id=definition.id,
                label=definition.label,
                profile_id=profile.id,
                configured=False,
                authenticated=False,
                has_api_key=False,
                api_base="",
                model_count=0,
                details="",
                budget={},
                rate_limits={},
            )
        access = self._access_status_by_profile.get(profile.id)
        configured = self._connection_has_enough_input(
            definition,
            profile,
            existing=existing,
        )
        return LLMConnectionState(
            connection_id=definition.id,
            label=definition.label,
            profile_id=profile.id,
            configured=(
                bool(getattr(access, "configured", False))
                if access is not None
                else configured
            ),
            authenticated=bool(getattr(access, "authenticated", False)),
            has_api_key=has_api_key,
            api_base=str(profile.api_base or ""),
            model_count=len(tuple(getattr(access, "allowed_models", ()) or ())),
            details=str(getattr(access, "details", "") or ""),
            budget=dict(getattr(access, "budget", {}) or {}),
            rate_limits=dict(getattr(access, "rate_limits", {}) or {}),
        )

    def record_access_status(self, profile: LLMProfile, status: Any) -> None:
        profile_id = str(getattr(profile, "id", "") or "").strip()
        status_profile_id = str(getattr(status, "profile_id", "") or profile_id)
        if not profile_id or status_profile_id != profile_id:
            raise ValueError("LLM access status does not match the checked profile")
        self._access_status_by_profile[profile_id] = status

    def list_available_models(
        self, *, role: str, include_advanced: bool = False
    ) -> list[LLMAvailableModel]:
        rows: list[LLMAvailableModel] = []
        saved_profiles = {profile.id: profile for profile in self.profile_service.list_profiles()}
        for definition in self.list_definitions(include_advanced=include_advanced):
            saved = saved_profiles.get(definition.profile_id)
            if saved is not None and not saved.enabled:
                continue
            if definition.kind == CHATGPT_KIND:
                state = get_chatgpt_service(self.profile_service.settings_manager).snapshot
                if role not in CHATGPT_ROLES or not state.authenticated:
                    continue
                for model in state.models:
                    if "text" not in model.modalities or (role == "cv" and "image" not in model.modalities):
                        continue
                    rows.append(LLMAvailableModel(
                        role=role, connection_id=definition.id, provider_label=definition.label,
                        profile_id=definition.profile_id, model_id=model.id,
                        display_label=f"{model.label} · {definition.label}", source="chatgpt_account",
                        authenticated=True, configured=True,
                    ))
                continue
            existing = self._existing_profile(definition)
            profile = existing or self._build_profile(definition)
            if not self._connection_has_enough_input(
                definition, profile, existing=existing
            ):
                continue
            rows.extend(self._profile_model_rows(role, profile, definition.id, definition.label))
        known_profile_ids = {definition.profile_id for definition in CONNECTION_DEFINITIONS}
        for profile in saved_profiles.values():
            if not profile.enabled or profile.kind == CHATGPT_KIND or profile.id in known_profile_ids:
                continue
            has_key = self.profile_service.profile_has_api_key(profile.id)
            if profile.kind == "proxy" and not (profile.api_base and has_key):
                continue
            if profile.kind == "direct" and direct_profile_requires_key(profile) and not has_key:
                continue
            rows.extend(self._profile_model_rows(role, profile, "saved_profile", profile.label))
        return _sort_available_models(rows)

    def _profile_model_rows(
        self, role: str, profile: LLMProfile, connection_id: str, label: str
    ) -> list[LLMAvailableModel]:
        access = self._access_status_by_profile.get(profile.id)
        model_ids = tuple(getattr(access, "allowed_models", ()) or ())
        authenticated = bool(getattr(access, "authenticated", False))
        verified_ids = set(model_ids) if authenticated else set()
        if profile.model and profile.model not in model_ids:
            model_ids = (*model_ids, profile.model)
        models = [
            LLMModelInfo(id=str(model_id), label=str(model_id),
                         source="verified" if model_id in verified_ids else "configured")
            for model_id in model_ids if str(model_id or "").strip()
        ]
        return [
            LLMAvailableModel(
                role=role, connection_id=connection_id, provider_label=label,
                profile_id=profile.id, model_id=model.id,
                display_label=f"{model.label} · {label}", source=model.source,
                authenticated=authenticated, configured=True,
                warning="" if model.source == "verified" else "Access has not been verified in this session",
            )
            for model in _filter_models_for_role(role, models)
        ]

    def _existing_profile(
        self, definition: LLMConnectionDefinition
    ) -> LLMProfile | None:
        try:
            return self.profile_service.get_profile(definition.profile_id)
        except Exception:
            return None

    def _connection_has_enough_input(
        self,
        definition: LLMConnectionDefinition,
        profile: LLMProfile,
        *,
        existing: LLMProfile | None,
    ) -> bool:
        if definition.kind == CHATGPT_KIND:
            return get_chatgpt_service(self.profile_service.settings_manager).snapshot.authenticated
        has_api_key = self.profile_service.profile_has_api_key(profile.id)
        if existing is None and not has_api_key:
            return False
        if definition.id in {"ollama", "lmstudio"}:
            return existing is not None and bool(profile.api_base)
        if definition.id == "custom_openai_compat":
            return existing is not None and bool(profile.api_base)
        if definition.id == "litellm_proxy":
            return bool(profile.api_base and has_api_key)
        return bool(has_api_key)

    def _build_profile(
        self,
        definition: LLMConnectionDefinition,
        *,
        existing: LLMProfile | None = None,
        api_base: str | None = None,
        enabled: bool | None = None,
    ) -> LLMProfile:
        model = str(
            (existing.model if existing is not None else "") or definition.default_model
        ).strip()
        if definition.kind == CHATGPT_KIND and not model:
            models = get_chatgpt_service(self.profile_service.settings_manager).snapshot.models
            model = next((item.id for item in models if item.default), "")
        resolved_base = (
            str(api_base).strip()
            if api_base is not None
            else str(
                (existing.api_base if existing is not None else "")
                or definition.default_api_base
            ).strip()
        )
        return LLMProfile(
            id=definition.profile_id,
            label=definition.label,
            kind=definition.kind,
            model=model,
            api_base=resolved_base or None,
            timeout_seconds=float(
                existing.timeout_seconds if existing is not None else (120.0 if definition.kind == CHATGPT_KIND else 60.0)
            ),
            retry_count=int(existing.retry_count if existing is not None else 2),
            enabled=bool(
                existing.enabled
                if enabled is None and existing is not None
                else enabled if enabled is not None else True
            ),
        )


def _choose_preferred_model(
    models: list[LLMModelInfo], *, current_model: str = ""
) -> str:
    current_model = str(current_model or "").strip()
    if current_model and any(item.id == current_model for item in models):
        return current_model
    for preferred_prefix in (
        "openai/gpt-5",
        "openai/gpt-4.1",
        "anthropic/claude-sonnet",
        "anthropic/claude-3-5-sonnet",
        "gemini/gemini-2.5",
        "gemini/gemini-2.0",
        "ollama/",
    ):
        for item in models:
            if item.id.startswith(preferred_prefix):
                return item.id
    return str(models[0].id) if models else current_model


def _filter_models_for_role(
    role: str, models: list[LLMModelInfo]
) -> list[LLMModelInfo]:
    normalized = str(role or "").strip().lower()
    if normalized == "cv":
        vision = [
            item for item in models if _looks_like_vision_model(item.id, item.metadata)
        ]
        return vision or models
    return list(models)


def _looks_like_vision_model(model_id: str, metadata: dict[str, object] | None) -> bool:
    text = str(model_id or "").lower()
    if any(
        token in text
        for token in ("vision", "vl", "llava", "gpt-4o", "gpt-5", "gemini", "claude")
    ):
        return True
    info = metadata or {}
    for key in ("supports_vision", "vision", "image_input"):
        if bool(info.get(key)):
            return True
    return False


def _sort_available_models(rows: list[LLMAvailableModel]) -> list[LLMAvailableModel]:
    return sorted(
        rows,
        key=lambda item: (
            0 if item.configured and item.authenticated else 1,
            item.provider_label.lower(),
            item.display_label.lower(),
        ),
    )
