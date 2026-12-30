from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .access import LLMAccessStatus, direct_profile_requires_key
from .contracts import LLMProfile
from .chatgpt import CHATGPT_KIND, CHATGPT_PROFILE_ID, account_models_for_role, get_chatgpt_service
from .errors import LLMNotConfiguredError
from .profiles import LLMProfileService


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
    ) -> None:
        if profile_service is None:
            raise ValueError(
                "LLMConnectionService requires an injected LLMProfileService"
            )
        self.profile_service = profile_service
        self._checked: dict[str, tuple[LLMProfile, LLMAccessStatus]] = {}

    def list_definitions(self) -> list[LLMConnectionDefinition]:
        """Only the connection editor hides advanced rows, never the model picker."""
        return [item for item in CONNECTION_DEFINITIONS if not item.advanced_only]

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
        profile_id = self.get_profile_id(connection_id)
        self.profile_service.delete_api_key(profile_id)
        self.forget_access(profile_id)

    def ensure_profile(self, connection_id: str) -> LLMProfile:
        definition = self.get_definition(connection_id)
        existing = self.profile_service.find_profile(definition.profile_id)
        if existing is not None:
            if not existing.enabled:
                raise LLMNotConfiguredError(f"LLM profile is disabled: {existing.id}")
            return existing
        profile = self._build_profile(definition)
        self.profile_service.save_profile(profile)
        return profile

    def ensure_profile_for_id(self, profile_id: str) -> LLMProfile:
        definition = self.get_definition_by_profile_id(profile_id)
        if definition is not None:
            return self.ensure_profile(definition.id)
        return self.profile_service.get_profile(profile_id)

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
    ) -> LLMProfile:
        definition = self.get_definition(connection_id)
        existing = self.profile_service.find_profile(definition.profile_id)
        profile = self._build_profile(
            definition,
            existing=existing,
            api_base=api_base,
            enabled=enabled,
        )
        self.profile_service.save_profile(profile, api_key=api_key)
        self.forget_access(profile.id)
        return profile

    def forget_access(self, profile_id: str) -> None:
        self._checked.pop(profile_id, None)

    def _access_for(self, profile: LLMProfile) -> LLMAccessStatus | None:
        result = self._checked.get(profile.id)
        return result[1] if result and result[0] == profile else None

    def get_state(self, connection_id: str) -> LLMConnectionState:
        definition = self.get_definition(connection_id)
        if definition.kind == CHATGPT_KIND:
            state = get_chatgpt_service(self.profile_service.settings_manager).snapshot
            return LLMConnectionState(
                connection_id=definition.id, label=definition.label, profile_id=definition.profile_id,
                configured=state.authenticated, authenticated=state.authenticated,
                has_api_key=False, model_count=len(state.models), details=state.error_code,
            )
        has_key = self.profile_service.profile_has_api_key(definition.profile_id)
        try:
            existing = self.profile_service.find_profile(definition.profile_id)
        except LLMNotConfiguredError as exc:
            return LLMConnectionState(
                definition.id, definition.label, definition.profile_id,
                configured=False, authenticated=False, has_api_key=has_key, details=str(exc),
            )
        if existing is None and (not has_key or definition.endpoint_editable):
            return LLMConnectionState(
                definition.id, definition.label, definition.profile_id,
                configured=False, authenticated=False, has_api_key=has_key,
            )
        profile = existing or self._build_profile(definition)
        configured = self._connection_has_enough_input(definition, profile, has_key=has_key)
        access = self._access_for(profile) if configured else None
        return LLMConnectionState(
            connection_id=definition.id,
            label=definition.label,
            profile_id=profile.id,
            configured=access.configured if access else configured,
            authenticated=bool(access and access.authenticated),
            has_api_key=has_key,
            api_base=profile.api_base or "",
            model_count=len(access.allowed_models) if access else 0,
            details=access.details if access else "",
            budget=dict(access.budget) if access else {},
            rate_limits=dict(access.rate_limits) if access else {},
        )

    def record_access_status(self, profile: LLMProfile, status: LLMAccessStatus) -> None:
        if not profile.id or status.profile_id != profile.id:
            raise ValueError("LLM access status does not match the checked profile")
        self._checked[profile.id] = (profile, status)

    def list_available_models(self, *, role: str) -> list[LLMAvailableModel]:
        """Return configured choices without contacting a server or changing assignments."""
        return self.models_by_role((role,))[role]

    def models_by_role(self, roles: Iterable[str]) -> dict[str, list[LLMAvailableModel]]:
        """Read each connection once so all task pickers see the same local state."""
        choices: dict[str, list[LLMAvailableModel]] = {role: [] for role in roles}
        profiles = {p.id: p for p in self.profile_service.list_profiles()}
        for definition in CONNECTION_DEFINITIONS:
            saved = profiles.get(definition.profile_id)
            if definition.kind == CHATGPT_KIND:
                if saved is None or saved.enabled:
                    self._add_account_models(choices, definition)
            elif saved is None and not definition.endpoint_editable:
                # A stored API key alone can expose a preset without creating a profile.
                profiles[definition.profile_id] = self._build_profile(definition)

        for profile in profiles.values():
            if not profile.enabled or profile.kind == CHATGPT_KIND:
                continue
            definition = self.get_definition_by_profile_id(profile.id)
            if not self._connection_has_enough_input(
                definition, profile, has_key=self.profile_service.profile_has_api_key(profile.id),
            ):
                continue
            connection_id = definition.id if definition else "saved_profile"
            for role, rows in choices.items():
                rows.extend(self._profile_model_rows(role, profile, connection_id, profile.label))
        return {role: _sort_available_models(rows) for role, rows in choices.items()}

    def _add_account_models(
        self, choices: dict[str, list[LLMAvailableModel]], definition: LLMConnectionDefinition,
    ) -> None:
        state = get_chatgpt_service(self.profile_service.settings_manager).snapshot
        for role in choices:
            for model in account_models_for_role(state, role):
                choices[role].append(LLMAvailableModel(
                    role=role, connection_id=definition.id, provider_label=definition.label,
                    profile_id=definition.profile_id, model_id=model.id,
                    display_label=f"{model.label} · {definition.label}", source="chatgpt_account",
                    authenticated=True, configured=True,
                ))

    def _profile_model_rows(
        self, role: str, profile: LLMProfile, connection_id: str, label: str
    ) -> list[LLMAvailableModel]:
        access = self._access_for(profile)
        verified = set(access.allowed_models) if access and access.authenticated else set()
        # A proxy alias need not contain the vendor name or the word "vision".
        # Manual choices stay available, but a catalog response only verifies listed IDs.
        ids = dict.fromkeys((*access.allowed_models, profile.model) if verified else (profile.model,))
        return [
            LLMAvailableModel(
                role=role, connection_id=connection_id, provider_label=label,
                profile_id=profile.id, model_id=model, display_label=f"{model} · {label}",
                source="verified" if model in verified else "configured",
                authenticated=bool(access and access.authenticated), configured=True,
                warning="" if model in verified else "Access has not been verified in this session",
            )
            for model in ids if model
        ]

    @staticmethod
    def _connection_has_enough_input(
        definition: LLMConnectionDefinition | None, profile: LLMProfile, *, has_key: bool,
    ) -> bool:
        if not profile.enabled or (definition and definition.endpoint_editable and not profile.api_base):
            return False
        if profile.kind == "proxy":
            return bool(profile.api_base and has_key)
        return profile.kind == "direct" and (has_key or not direct_profile_requires_key(profile))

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
            label=existing.label if existing else definition.label,
            kind=existing.kind if existing else definition.kind,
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


def _sort_available_models(rows: list[LLMAvailableModel]) -> list[LLMAvailableModel]:
    return sorted(
        rows,
        key=lambda item: (
            0 if item.configured and item.authenticated else 1,
            item.provider_label.lower(),
            item.display_label.lower(),
        ),
    )
