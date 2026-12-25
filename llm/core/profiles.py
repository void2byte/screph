from __future__ import annotations

import logging
import re
from dataclasses import asdict
from typing import Any, Callable, Iterable

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from settings_core.requirements import require_settings_manager

from .contracts import LLMProfile, LLMRoleSelection
from .errors import LLMNotConfiguredError
from screph_process.messages import translate


VALID_PROFILE_KINDS = {"proxy", "direct", "chatgpt"}
ROLE_KEYS = (
    "agent",
    "cv",
    "codegen",
    "test",
    "semantic_selection",
    "model_training",
)
logger = logging.getLogger(__name__)


def profile_secret_key(profile_id: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", str(profile_id or "").strip())
    normalized = normalized.strip("_").upper()
    if not normalized:
        normalized = "UNNAMED"
    return f"LLM_PROFILE_{normalized}_API_KEY"


class LLMProfileService:
    def __init__(
        self,
        settings_manager: Any,
        *,
        read_secret: Callable[[str, str], str] | None = None,
        write_secret: Callable[[str, str], bool] | None = None,
        delete_secret: Callable[[str], bool] | None = None,
    ) -> None:
        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="LLMProfileService",
        )
        if not callable(getattr(self.settings_manager, "get_setting", None)):
            raise TypeError("LLMProfileService settings_manager has no get_setting()")
        if not callable(getattr(self.settings_manager, "set_setting", None)):
            raise TypeError("LLMProfileService settings_manager has no set_setting()")
        self._read_secret = read_secret or read_profile_secret
        self._write_secret = write_secret or _default_write_secret
        self._delete_secret = delete_secret or _default_delete_secret

    def list_profiles(self) -> list[LLMProfile]:
        profiles = self._profiles_payload()
        result: list[LLMProfile] = []
        for profile_id, payload in profiles.items():
            try:
                result.append(_profile_from_payload(profile_id, payload))
            except Exception as exc:
                self._report_malformed_profile(profile_id, exc)
        return sorted(result, key=lambda item: (item.label.lower(), item.id.lower()))

    def get_profile(self, profile_id: str) -> LLMProfile:
        profile_id = str(profile_id or "").strip()
        if not profile_id:
            raise LLMNotConfiguredError("LLM profile id is empty")
        payload = self._profiles_payload().get(profile_id)
        if not isinstance(payload, dict):
            raise LLMNotConfiguredError(f"LLM profile is not configured: {profile_id}")
        try:
            profile = _profile_from_payload(profile_id, payload)
        except Exception as exc:
            self._report_malformed_profile(profile_id, exc)
            raise LLMNotConfiguredError(
                f"LLM profile is malformed: {profile_id}"
            ) from exc
        if not profile.enabled:
            raise LLMNotConfiguredError(f"LLM profile is disabled: {profile_id}")
        return profile

    def resolve_profile(self, *, profile_id: str = "", feature: str = "") -> LLMProfile:
        selected = str(profile_id or "").strip()
        if not selected and feature:
            selected = self.get_role_profile_id(feature)
        if selected and feature:
            self._validate_role_profile(_normalize_role(feature), selected)
        return self.get_profile(selected)

    def resolve_profile_and_model(
        self,
        *,
        profile_id: str = "",
        feature: str = "",
        model_id: str = "",
    ) -> tuple[LLMProfile, str]:
        profile = self.resolve_profile(profile_id=profile_id, feature=feature)
        effective_model = str(model_id or "").strip()
        if (
            not effective_model
            and feature
            and profile.id == self.get_role_profile_id(feature)
        ):
            effective_model = self.get_role_model_id(feature)
        effective_model = effective_model or str(profile.model or "").strip()
        if not effective_model:
            raise LLMNotConfiguredError("LLM model is not configured")
        return profile, effective_model

    def save_profile(self, profile: LLMProfile, *, api_key: str | None = None) -> None:
        if profile.kind == "chatgpt" and (api_key is not None or profile.api_base):
            raise ValueError("ChatGPT account profiles cannot contain API keys or endpoints")
        payload = self._profiles_payload(strict=True)
        payload[profile.id] = {
            "label": profile.label,
            "kind": profile.kind,
            "model": profile.model,
            "api_base": profile.api_base,
            "timeout_seconds": float(profile.timeout_seconds),
            "retry_count": int(profile.retry_count),
            "enabled": bool(profile.enabled),
        }
        if api_key is not None:
            value = str(api_key or "").strip()
            if value:
                if not self._write_secret(profile_secret_key(profile.id), value):
                    raise RuntimeError(f"Failed to save API key for LLM profile: {profile.id}")
            elif self.get_api_key(profile.id):
                if not self._delete_secret(profile_secret_key(profile.id)):
                    raise RuntimeError(f"Failed to delete API key for LLM profile: {profile.id}")
        self._set_setting("llm.profiles", payload)

    def delete_profile(self, profile_id: str) -> None:
        profile_id = str(profile_id or "").strip()
        payload = self._profiles_payload(strict=True)
        if profile_id in payload:
            del payload[profile_id]
            self._set_setting("llm.profiles", payload)
        self._delete_secret(profile_secret_key(profile_id))
        for role in ROLE_KEYS:
            if self.get_role_profile_id(role) == profile_id:
                self.set_role_selection(role, "", "")

    def get_role_profile_id(self, role: str) -> str:
        normalized = _normalize_role(role)
        return str(
            self._get_setting(f"llm.roles.{normalized}.profile_id", "") or ""
        ).strip()

    def set_role_profile_id(self, role: str, profile_id: str) -> None:
        normalized = _normalize_role(role)
        profile_id = str(profile_id or "").strip()
        current = self.get_role_profile_id(normalized)
        if profile_id:
            self._validate_role_profile(normalized, profile_id)
        self._set_setting(f"llm.roles.{normalized}.profile_id", profile_id)
        if profile_id != current:
            self._set_setting(f"llm.roles.{normalized}.model_id", "")

    def get_role_model_id(self, role: str) -> str:
        normalized = _normalize_role(role)
        return str(self._get_setting(f"llm.roles.{normalized}.model_id", "") or "").strip()

    def set_role_model_id(self, role: str, model_id: str) -> None:
        normalized = _normalize_role(role)
        self._set_setting(f"llm.roles.{normalized}.model_id", str(model_id or "").strip())

    def get_role_selection(self, role: str) -> LLMRoleSelection:
        normalized = _normalize_role(role)
        return LLMRoleSelection(
            role=normalized,
            profile_id=self.get_role_profile_id(normalized),
            model_id=self.get_role_model_id(normalized),
        )

    def set_role_selection(self, role: str, profile_id: str, model_id: str = "") -> None:
        normalized = _normalize_role(role)
        profile_id = str(profile_id or "").strip()
        model_id = str(model_id or "").strip()
        if profile_id:
            self._validate_role_profile(normalized, profile_id)
        self._set_setting(f"llm.roles.{normalized}.profile_id", profile_id)
        self._set_setting(f"llm.roles.{normalized}.model_id", model_id)

    def set_roles_selection(
        self, roles: Iterable[str], profile_id: str, model_id: str = ""
    ) -> None:
        """Apply one selection to all requested roles as a single saved change."""
        normalized_roles = tuple(dict.fromkeys(_normalize_role(role) for role in roles))
        if not normalized_roles:
            raise ValueError("At least one LLM role is required")
        profile_id = str(profile_id or "").strip()
        model_id = str(model_id or "").strip()
        for role in normalized_roles:
            if profile_id:
                self._validate_role_profile(role, profile_id)

        writer = getattr(self.settings_manager, "apply_settings_patch", None)
        if not callable(writer):
            raise TypeError("LLMProfileService settings_manager has no apply_settings_patch()")
        patch = {
            f"llm.roles.{role}.{field}": value
            for role in normalized_roles
            for field, value in (("profile_id", profile_id), ("model_id", model_id))
        }
        expected_values = {key: self._get_setting(key, "") for key in patch}
        if writer(patch, expected_values) is False:
            raise RuntimeError("Failed to save LLM role selections")

    def get_api_key(self, profile_id: str) -> str:
        return str(self._read_secret(profile_secret_key(profile_id), "") or "").strip()

    def _validate_role_profile(self, role: str, profile_id: str) -> None:
        from .chatgpt import CHATGPT_ROLES

        profile = self.get_profile(profile_id)
        if profile.kind == "chatgpt" and role not in CHATGPT_ROLES:
            raise ValueError(f"ChatGPT account inference is not supported for role {role}")

    def profile_has_api_key(self, profile_id: str) -> bool:
        return bool(self.get_api_key(profile_id))

    def delete_api_key(self, profile_id: str) -> None:
        self._delete_secret(profile_secret_key(profile_id))

    def _profiles_payload(
        self,
        *,
        strict: bool = False,
    ) -> dict[str, dict[str, Any]]:
        raw = self._get_setting("llm.profiles", {})
        if not isinstance(raw, dict):
            error = TypeError("llm.profiles must be an object")
            self._report_malformed_profile(
                "<root>",
                error,
            )
            if strict:
                raise RuntimeError(
                    "Malformed llm.profiles root was not modified"
                ) from error
            return {}
        result: dict[str, dict[str, Any]] = {}
        for profile_id, payload in raw.items():
            if isinstance(payload, dict):
                result[str(profile_id)] = dict(payload)
            else:
                error = TypeError("profile payload must be an object")
                self._report_malformed_profile(
                    str(profile_id),
                    error,
                )
                if strict:
                    raise RuntimeError(
                        f"Malformed LLM profile {profile_id!r} was not modified"
                    ) from error
        return result

    def _get_setting(self, key: str, default: Any) -> Any:
        return self.settings_manager.get_setting(key, default)

    def _set_setting(self, key: str, value: Any) -> None:
        if self.settings_manager.set_setting(key, value) is False:
            raise RuntimeError(f"Failed to save setting: {key}")

    def _report_malformed_profile(self, profile_id: str, exc: Exception) -> None:
        normalized_id = str(profile_id or "<unknown>").strip() or "<unknown>"
        logger.error("Malformed LLM profile %s: %s", normalized_id, exc)
        report_settings_issue(
            SettingsIssue(
                key=f"llm.profiles.{normalized_id}",
                owner="LLMProfileService",
                store="InjectedSettingsManager",
                path="<injected-settings-manager>",
                reason="malformed_llm_profile",
                message=translate(
                    "LlmMessages",
                    "Некорректный профиль подключения исключён из доступных подключений.",
                ),
                details=f"{type(exc).__name__}: {exc}",
                fallback_value=None,
                severity=SettingsIssueSeverity.ERROR,
                user_action=translate(
                    "LlmMessages",
                    "Исправьте или удалите профиль в настройках LLM.",
                ),
            )
        )


def choose_first_profile(profiles: Iterable[LLMProfile]) -> str:
    for profile in profiles:
        if profile.enabled:
            return profile.id
    return ""


def _profile_from_payload(profile_id: str, payload: dict[str, Any]) -> LLMProfile:
    profile_id = str(profile_id or "").strip()
    label = str(payload.get("label") or profile_id).strip() or profile_id
    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in VALID_PROFILE_KINDS:
        raise ValueError(f"Invalid LLM profile kind: {kind!r}")
    model = str(payload.get("model") or "").strip()
    if not model and kind != "chatgpt":
        raise ValueError("LLM profile model must not be empty")
    api_base = str(payload.get("api_base") or "").strip() or None
    if kind == "chatgpt" and api_base:
        raise ValueError("ChatGPT account profiles cannot contain an API endpoint")
    return LLMProfile(
        id=profile_id,
        label=label,
        kind=kind,  # type: ignore[arg-type]
        model=model,
        api_base=api_base,
        timeout_seconds=float(payload.get("timeout_seconds") or 60.0),
        retry_count=int(payload.get("retry_count") or 0),
        enabled=bool(payload.get("enabled", True)),
    )


def profile_to_dict(profile: LLMProfile) -> dict[str, Any]:
    return asdict(profile)


def _normalize_role(role: str) -> str:
    normalized = str(role or "").strip().lower()
    if normalized not in ROLE_KEYS:
        raise ValueError(f"Unknown LLM role: {role}")
    return normalized


def read_profile_secret(key: str, default: str = "") -> str:
    """Read an LLM profile secret without hiding backend failures."""
    from secrets_config import read_secret
    from utils.secret_types import SecretBackendError, SecretReadStatus

    result = read_secret(key)
    if result.status is SecretReadStatus.FOUND:
        return result.value
    if result.status is SecretReadStatus.MISSING:
        return default
    raise SecretBackendError(key, result.error)


def _default_write_secret(key: str, value: str) -> bool:
    try:
        from secrets_config import set_secret

        return bool(set_secret(key, value))
    except Exception:
        return False


def _default_delete_secret(key: str) -> bool:
    try:
        from secrets_config import delete_secret

        return bool(delete_secret(key))
    except Exception:
        return False
