"""Typed access to code-tool mode settings."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from ide_interaction.settings_io import IdeSettingsAccess, ide_default
from screph_process.messages import QT_TRANSLATE_NOOP
from settings_core.access_boundary import SettingsAccessBoundary

CODE_MODE_KEY = "code.mode"
MODE_ENABLED_KEYS = {
    "codex_cli": "codex_cli.enabled",
    "pearai": "pearai.enabled",
    "codex_vscode": "codex_vscode.enabled",
    "codegen": "codegen.enabled",
    "trae": "trae.enabled",
    "window_commander": "window_commander.enabled",
    "generic_manual": "generic_manual.enabled",
}

_ACCESS = IdeSettingsAccess(
    boundary=SettingsAccessBoundary(
        store="CodeModeSettings",
        owner="ide_interaction",
        in_memory_path="<in-memory:ide_interaction.code_mode>",
        user_action=QT_TRANSLATE_NOOP(
            "CodeIntegrationMessages",
            "Проверьте настройки интеграции с инструментами кода или выполните явный сброс "
            "IDE/code settings.",
        ),
        user_action_context="CodeIntegrationMessages",
    ),
    missing_key="code.mode.settings_backend_missing",
    missing_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Интеграция с инструментами кода запущена без backend настроек. Используются in-memory "
        "значения до закрытия окна.",
    ),
    missing_fallback="in-memory code mode defaults",
    read_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Не удалось загрузить настройку интеграции с инструментами кода. Будет использовано "
        "значение по умолчанию.",
    ),
    save_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Не удалось сохранить настройку интеграции с инструментами кода.",
    ),
    declined_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Backend настроек отказался сохранить настройку интеграции с инструментами кода.",
    ),
)


def normalize_code_mode_name(value: Any) -> str:
    return str(value or "").strip().lower() or ide_default(CODE_MODE_KEY)


def mode_enabled_key(mode: str) -> str:
    return MODE_ENABLED_KEYS.get(normalize_code_mode_name(mode), "")


@dataclass(frozen=True)
class CodeModeSettings:
    mode: str = str(ide_default(CODE_MODE_KEY))
    enabled: bool = True
    enabled_key: str = "pearai.enabled"

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "CodeModeSettings",
    ) -> "CodeModeSettings":
        mode = load_code_mode(settings_manager, context=context)
        enabled_key = mode_enabled_key(mode)
        enabled = True
        if enabled_key:
            enabled = bool(_ACCESS.load(settings_manager, key=enabled_key, context=context))
        return cls(mode=mode, enabled=enabled, enabled_key=enabled_key)

    def with_enabled(self, checked: bool) -> "CodeModeSettings":
        return replace(self, enabled=bool(checked))

    def with_mode(self, mode: str) -> "CodeModeSettings":
        normalized_mode = normalize_code_mode_name(mode)
        return replace(
            self,
            mode=normalized_mode,
            enabled_key=mode_enabled_key(normalized_mode),
        )

    def persist_enabled(
        self,
        settings_manager: Any,
        *,
        context: str = "CodeModeSettings",
    ) -> bool:
        if not self.enabled_key:
            return True
        return _ACCESS.save(
            settings_manager,
            key=self.enabled_key,
            value=bool(self.enabled),
            context=context,
        )

    def persist_mode(
        self,
        settings_manager: Any,
        *,
        context: str = "CodeModeSettings",
    ) -> bool:
        return _ACCESS.save(
            settings_manager,
            key=CODE_MODE_KEY,
            value=normalize_code_mode_name(self.mode),
            context=context,
        )


def load_code_mode(
    settings_manager: Any,
    *,
    context: str = "CodeModeSettings",
    raise_on_error: bool = False,
) -> str:
    mode = _ACCESS.load(
        settings_manager, key=CODE_MODE_KEY, context=context, raise_on_error=raise_on_error,
    )
    return normalize_code_mode_name(mode)


def save_code_mode(
    settings_manager: Any,
    mode: str,
    *,
    context: str = "CodeModeSettings",
) -> bool:
    return CodeModeSettings().with_mode(mode).persist_mode(
        settings_manager,
        context=context,
    )


class InMemoryCodeModeSettingsAdapter:
    """Small settings backend used when a host did not inject SettingsManager."""

    def __init__(self) -> None:
        self._values: dict[str, Any] = {
            CODE_MODE_KEY: ide_default(CODE_MODE_KEY),
        }
        for key in MODE_ENABLED_KEYS.values():
            self._values[key] = ide_default(key)

    def get_setting(self, key: str, default: Any = None, expected_type=None):
        value = self._values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key: str, value: Any) -> bool:
        self._values[key] = value
        return True

    def reload_if_changed(self) -> None:
        return None


def code_mode_settings_backend_or_default(
    settings_manager: Any,
    *,
    context: str,
) -> Any:
    if settings_manager is not None:
        return settings_manager
    _ACCESS.report_missing(context)
    return InMemoryCodeModeSettingsAdapter()
