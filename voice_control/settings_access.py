"""Optional settings adapter for reusable voice_control code.

The voice_control package must be usable both inside Screph and as a standalone
building block. Runtime modules should import this adapter and receive a host
backend explicitly instead of reaching into Screph application singletons.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import copy
import logging
from typing import Any, Protocol, runtime_checkable

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from screph_process.messages import translate


logger = logging.getLogger(__name__)

_registered_backend: Any = None
_REPORTED_BACKEND_ISSUES: set[tuple[str, str]] = set()


@runtime_checkable
class VoiceSettingsBackend(Protocol):
    def get_setting(
        self,
        key: str,
        default: Any = None,
        expected_type: type | None = None,
    ) -> Any: ...

    def set_setting(self, key: str, value: Any) -> bool: ...

    def update_settings(self, payload: Mapping[str, Any]) -> bool: ...


class VoiceSettingsFacade:
    """Small compatibility surface shared by Screph and standalone stores."""

    def __init__(self, backend: Any) -> None:
        self._backend = backend

    @property
    def backend(self) -> Any:
        return self._backend

    def get_setting(
        self,
        key: str,
        default: Any = None,
        expected_type: type | None = None,
    ) -> Any:
        value = _backend_get(
            self._backend,
            key,
            default,
            expected_type=expected_type,
        )
        return _coerce(value, expected_type, default)

    def set_setting(self, key: str, value: Any) -> bool:
        return _backend_set(self._backend, key, value)

    def update_settings(self, payload: Mapping[str, Any]) -> bool:
        return _backend_update(self._backend, payload)

    def get(self, key: str, default: Any = None) -> Any:
        return self.get_setting(key, default)

    def set(self, key: str, value: Any, source: str = "manual") -> None:
        if not _backend_set(self._backend, key, value, source=source):
            raise RuntimeError(f"Failed to set voice setting: {key}")

    def update(self, payload: Mapping[str, Any], source: str = "bulk_update") -> None:
        if not _backend_update(self._backend, payload, source=source):
            raise RuntimeError("Failed to update voice settings")

    def get_all(self) -> dict[str, Any]:
        getter = getattr(self._backend, "get_all", None)
        if callable(getter):
            try:
                data = getter()
                if isinstance(data, dict):
                    return copy.deepcopy(data)
            except Exception:
                logger.exception("Failed to read all voice settings")

        getter = getattr(self._backend, "get_all_settings", None)
        if callable(getter):
            try:
                data = getter()
                if isinstance(data, dict):
                    return copy.deepcopy(data)
            except Exception:
                logger.exception("Failed to read all Screph settings")

        return {}


def set_voice_settings_backend(backend: Any | Callable[[], Any] | None) -> None:
    """Register a host-provided settings backend for embedded voice_control."""

    global _registered_backend
    _registered_backend = backend


def clear_voice_settings_backend() -> None:
    """Clear an injected backend."""

    set_voice_settings_backend(None)


def get_voice_settings_backend() -> VoiceSettingsFacade | None:
    """Return a facade for settings access, or ``None`` when unavailable."""

    backend = _resolve_registered_backend()
    if backend is None:
        _report_voice_backend_issue_once(
            reason="settings_backend_missing",
            message=(
                translate(
                    "VoiceMessages",
                    "Voice settings backend недоступен. Зарегистрируйте единый host "
                    "SettingsManager через set_voice_settings_backend(...).",
                )
            ),
            fallback_value=None,
        )
        return None
    if isinstance(backend, VoiceSettingsFacade):
        return backend
    if not _supports_voice_backend_contract(backend):
        logger.error(
            "Voice settings backend %s does not implement required contract",
            type(backend).__name__,
        )
        _report_voice_backend_issue_once(
            reason="settings_backend_contract_invalid",
            message=(
                translate(
                    "VoiceMessages",
                    "Voice settings backend не реализует обязательный contract "
                    "get_setting/set_setting/update_settings.",
                )
            ),
            details=f"Backend type: {type(backend).__name__}",
            fallback_value="call_site_default",
        )
        return None
    return VoiceSettingsFacade(backend)


def get_voice_setting(
    key: str,
    default: Any = None,
    expected_type: type | None = None,
) -> Any:
    backend = get_voice_settings_backend()
    if backend is None:
        return default
    return backend.get_setting(key, default, expected_type=expected_type)


def set_voice_setting(key: str, value: Any) -> bool:
    backend = get_voice_settings_backend()
    if backend is None:
        return False
    return backend.set_setting(key, value)


def update_voice_settings(payload: Mapping[str, Any]) -> bool:
    backend = get_voice_settings_backend()
    if backend is None:
        return False
    return backend.update_settings(payload)


def _resolve_registered_backend() -> Any:
    if _registered_backend is None:
        return None
    if callable(_registered_backend):
        try:
            return _registered_backend()
        except Exception:
            logger.exception("Registered voice settings backend failed")
            _report_voice_backend_issue_once(
                reason="settings_backend_failed",
                message=(
                    translate(
                        "VoiceMessages",
                        "Injected voice settings backend завершился ошибкой. Voice "
                        "settings недоступны до исправления host backend.",
                    )
                ),
                fallback_value=None,
            )
            return None
    return _registered_backend


def _backend_get(
    backend: Any,
    key: str,
    default: Any = None,
    *,
    expected_type: type | None = None,
) -> Any:
    getter = getattr(backend, "get_setting", None)
    if not callable(getter):
        return default
    try:
        value = getter(key, default, expected_type=expected_type)
        return default if value is None else value
    except TypeError:
        try:
            value = getter(key, default)
            return default if value is None else value
        except Exception:
            logger.exception("Failed to read voice setting %s", key)
            return default
    except Exception:
        logger.exception("Failed to read voice setting %s", key)
        return default


def _backend_set(backend: Any, key: str, value: Any, *, source: str = "manual") -> bool:
    del source
    setter = getattr(backend, "set_setting", None)
    if not callable(setter):
        return False
    try:
        return bool(setter(key, value))
    except Exception:
        logger.exception("Failed to set voice setting %s", key)
        return False


def _backend_update(
    backend: Any,
    payload: Mapping[str, Any],
    *,
    source: str = "bulk_update",
) -> bool:
    del source
    updater = getattr(backend, "update_settings", None)
    if not callable(updater):
        return False
    try:
        return bool(updater(dict(payload)))
    except Exception:
        logger.exception("Failed to update voice settings")
        return False


def _supports_voice_backend_contract(backend: Any) -> bool:
    return all(
        callable(getattr(backend, name, None))
        for name in ("get_setting", "set_setting", "update_settings")
    )


def _report_voice_backend_issue_once(
    *,
    reason: str,
    message: str,
    details: str = "",
    fallback_value: Any = None,
) -> None:
    dedupe_key = (reason, str(fallback_value))
    if dedupe_key in _REPORTED_BACKEND_ISSUES:
        return
    _REPORTED_BACKEND_ISSUES.add(dedupe_key)
    report_settings_issue(
        SettingsIssue(
            key="voice.settings.backend",
            owner="voice_control",
            store="VoiceSettingsBackend",
            path="<voice-settings-backend>",
            reason=reason,
            message=message,
            details=details,
            fallback_value=fallback_value,
            severity=SettingsIssueSeverity.ERROR,
            user_action=(
                translate(
                    "VoiceMessages",
                    "Передайте settings_manager явно или зарегистрируйте его через "
                    "set_voice_settings_backend(...).",
                )
            ),
        )
    )


def _coerce(value: Any, expected_type: type | None, default: Any) -> Any:
    if expected_type is None or value is None:
        return value
    if isinstance(value, expected_type):
        return value
    try:
        if expected_type is bool:
            return _coerce_bool(value, default)
        return expected_type(value)
    except Exception:
        logger.exception(
            "Voice setting value %r cannot be coerced to %s",
            value,
            getattr(expected_type, "__name__", expected_type),
        )
        return default


def _coerce_bool(value: Any, default: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    return bool(default)
