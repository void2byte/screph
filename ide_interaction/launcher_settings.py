"""Typed settings access for external code-tool launchers."""

from __future__ import annotations

import logging
import shlex
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ide_interaction.settings_schema import IDE_INTERACTION_USER_DEFAULTS
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from settings_core.stores import get_nested
from screph_process.messages import translate

logger = logging.getLogger(__name__)

OWNER = "ide_interaction"
STORE_NAME = "CodeToolLauncherSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:ide_interaction.launchers>"

PEARAI_NAMESPACE = "pearai"
CODEX_VSCODE_NAMESPACE = "codex_vscode"
SUPPORTED_LAUNCHER_NAMESPACES = {PEARAI_NAMESPACE, CODEX_VSCODE_NAMESPACE}

EXECUTABLE_PATH_SUFFIX = "executable_path"
WORKSPACE_SUFFIX = "workspace"
EXTRA_ARGS_SUFFIX = "extra_args"
BRIDGE_EXTENSION_CONSENT_SUFFIX = "bridge_extension_consent"
READINESS_STRATEGY_SUFFIX = "readiness_strategy"
READINESS_FIXED_DELAY_MS_SUFFIX = "readiness_fixed_delay_ms"
CONSENT_ACCEPTED = "accepted"
CONSENT_DECLINED = "declined"
CONSENT_UNSET = ""
CONSENT_VALUES = {CONSENT_ACCEPTED, CONSENT_DECLINED, CONSENT_UNSET}
READINESS_STRATEGIES = {
    "fixed_delay",
}

_REPORTED_ISSUES: set[tuple[str, str, str]] = set()


def _default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(IDE_INTERACTION_USER_DEFAULTS, key, fallback))


def _launcher_key(namespace: str, suffix: str) -> str:
    return f"{_normalize_namespace(namespace)}.{suffix}"


def _normalize_namespace(namespace: str) -> str:
    normalized = str(namespace or "").strip().lower()
    if normalized not in SUPPORTED_LAUNCHER_NAMESPACES:
        return PEARAI_NAMESPACE
    return normalized


def _report_once(
    *,
    key: str,
    message: str,
    reason: str,
    details: str = "",
    fallback_value: Any = None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    path: str = SETTINGS_MANAGER_PATH,
    context: str,
) -> None:
    issue_id = (context, key, reason)
    if issue_id in _REPORTED_ISSUES:
        return
    _REPORTED_ISSUES.add(issue_id)
    report_settings_issue(
        SettingsIssue(
            key=key,
            owner=OWNER,
            store=STORE_NAME,
            path=path,
            reason=reason,
            message=message,
            details=details,
            fallback_value=fallback_value,
            severity=severity,
            user_action=(
                translate(
                    "CodeIntegrationMessages",
                    "Проверьте раздел «Код и IDE» или выполните явный сброс IDE "
                    "interaction settings.",
                )
            ),
        )
    )


def _report_missing_backend_once(context: str) -> None:
    _report_once(
        key="ide.launcher.settings_backend_missing",
        message=(
            translate(
                "CodeIntegrationMessages",
                "IDE launcher запущен без backend настроек. Используются in-memory/default "
                "значения до закрытия окна.",
            )
        ),
        reason="settings_backend_missing",
        details=translate(
            "CodeIntegrationMessages",
            "{context} не получил injected settings_manager.",
        ).format(context=context),
        fallback_value="IDE launcher defaults",
        severity=SettingsIssueSeverity.WARNING,
        path=IN_MEMORY_PATH,
        context=context,
    )


def _fallback_after_read_error(
    *,
    key: str,
    default: Any,
    context: str,
    exc: Exception,
) -> Any:
    logger.exception("Failed to load IDE launcher setting %s", key)
    _report_once(
        key=key,
        message=(
            translate(
                "CodeIntegrationMessages",
                "Не удалось загрузить настройку IDE launcher. Будет использовано значение "
                "по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "CodeIntegrationMessages",
            "Context: {context}\n"
            "Ошибка: {exc}",
        ).format(context=context, exc=exc),
        fallback_value=default,
        context=context,
    )
    return deepcopy(default)


def _load_value(
    settings_manager: Any,
    *,
    key: str,
    default: Any,
    expected_type: type,
    context: str,
) -> Any:
    if settings_manager is None:
        _report_missing_backend_once(context)
        return deepcopy(default)
    try:
        return settings_manager.get_setting(
            key,
            deepcopy(default),
            expected_type=expected_type,
        )
    except TypeError:
        try:
            return settings_manager.get_setting(key, deepcopy(default))
        except Exception as exc:
            return _fallback_after_read_error(
                key=key,
                default=default,
                context=context,
                exc=exc,
            )
    except Exception as exc:
        return _fallback_after_read_error(
            key=key,
            default=default,
            context=context,
            exc=exc,
        )


def _persist_value(
    settings_manager: Any,
    *,
    key: str,
    value: Any,
    context: str,
) -> bool:
    if settings_manager is None:
        _report_missing_backend_once(context)
        return False
    try:
        result = settings_manager.set_setting(key, value)
    except Exception as exc:
        logger.exception("Failed to save IDE launcher setting %s", key)
        _report_once(
            key=key,
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось сохранить настройку IDE launcher.",
            ),
            reason="save_failed",
            details=translate(
                "CodeIntegrationMessages",
                "Context: {context}\n"
                "Ошибка: {exc}",
            ).format(context=context, exc=exc),
            fallback_value=value,
            context=context,
        )
        return False
    if result is False:
        _report_once(
            key=key,
            message=translate(
                "CodeIntegrationMessages",
                "Backend настроек отказался сохранить настройку IDE launcher.",
            ),
            reason="save_failed",
            details=f"Context: {context}",
            fallback_value=value,
            context=context,
        )
        return False
    return True


def _normalize_text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_workspace_text(value: Any, *, namespace: str) -> str:
    text = _normalize_text(value)
    if text:
        return text
    return str(_default(_launcher_key(namespace, WORKSPACE_SUFFIX), "")).strip()


def _parse_extra_args(value: Any, *, key: str, context: str) -> tuple[str, ...]:
    text = _normalize_text(value)
    if not text:
        return ()
    try:
        return tuple(shlex.split(text))
    except Exception as exc:
        _report_once(
            key=key,
            message=(
                translate(
                    "CodeIntegrationMessages",
                    "Настройка extra args для IDE launcher имеет некорректный формат. "
                    "Будет использован безопасный whitespace split.",
                )
            ),
            reason="invalid_value",
            details=translate(
                "CodeIntegrationMessages",
                "Context: {context}\n"
                "Ошибка: {exc}\n"
                "Значение: {value!r}",
            ).format(context=context, exc=exc, value=value),
            fallback_value=tuple(text.split()),
            severity=SettingsIssueSeverity.WARNING,
            context=context,
        )
        return tuple(text.split())


def _normalize_consent(value: Any, *, key: str, context: str) -> str:
    text = _normalize_text(value).lower()
    if text in CONSENT_VALUES:
        return text
    _report_once(
        key=key,
        message=(
            translate(
                "CodeIntegrationMessages",
                "Настройка согласия на установку IDE bridge extension имеет некорректное "
                "значение. Согласие будет считаться не заданным.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "CodeIntegrationMessages",
            "Context: {context}\n"
            "Значение: {value!r}",
        ).format(context=context, value=value),
        fallback_value=CONSENT_UNSET,
        context=context,
    )
    return CONSENT_UNSET


def _normalize_readiness_strategy(value: Any, *, key: str, context: str) -> str:
    text = _normalize_text(value).lower()
    if text in READINESS_STRATEGIES:
        return text
    fallback = str(_default(key, "fixed_delay"))
    _report_once(
        key=key,
        message=(
            translate(
                "CodeIntegrationMessages",
                "Настройка Codex VS Code readiness strategy имеет некорректное значение. "
                "Будет использована фиксированная задержка.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "CodeIntegrationMessages",
            "Context: {context}\n"
            "Значение: {value!r}",
        ).format(context=context, value=value),
        fallback_value=fallback,
        context=context,
    )
    return fallback if fallback in READINESS_STRATEGIES else "fixed_delay"


def _normalize_int_range(
    value: Any,
    *,
    key: str,
    minimum: int,
    maximum: int,
    context: str,
) -> int:
    fallback = int(_default(key, minimum))
    try:
        parsed = int(value)
    except Exception:
        _report_once(
            key=key,
            message=(
                translate(
                    "CodeIntegrationMessages",
                    "Числовая настройка Codex VS Code readiness имеет некорректное "
                    "значение. Будет использован default.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CodeIntegrationMessages",
                "Context: {context}\n"
                "Значение: {value!r}",
            ).format(context=context, value=value),
            fallback_value=fallback,
            context=context,
        )
        parsed = fallback
    return max(minimum, min(parsed, maximum))


@dataclass(frozen=True)
class CodexVSCodeBridgeOptions:
    readiness_strategy: str = "fixed_delay"
    readiness_fixed_delay_ms: int = 5000

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "CodexVSCodeBridgeOptions",
    ) -> "CodexVSCodeBridgeOptions":
        namespace = CODEX_VSCODE_NAMESPACE

        def key(suffix: str) -> str:
            return _launcher_key(namespace, suffix)

        strategy_key = key(READINESS_STRATEGY_SUFFIX)
        fixed_delay_key = key(READINESS_FIXED_DELAY_MS_SUFFIX)
        return cls(
            readiness_strategy=_normalize_readiness_strategy(
                _load_value(
                    settings_manager,
                    key=strategy_key,
                    default=_default(strategy_key, "fixed_delay"),
                    expected_type=str,
                    context=context,
                ),
                key=strategy_key,
                context=context,
            ),
            readiness_fixed_delay_ms=_normalize_int_range(
                _load_value(
                    settings_manager,
                    key=fixed_delay_key,
                    default=_default(fixed_delay_key, 5000),
                    expected_type=int,
                    context=context,
                ),
                key=fixed_delay_key,
                minimum=0,
                maximum=60000,
                context=context,
            ),
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "readiness_strategy": self.readiness_strategy,
            "readiness_fixed_delay_ms": self.readiness_fixed_delay_ms,
        }


@dataclass(frozen=True)
class CodeToolLauncherRuntimeSettings:
    namespace: str
    executable_path: str = ""
    workspace: Path = Path(".")
    workspace_text: str = ""
    extra_args_raw: str = ""
    extra_args: tuple[str, ...] = ()

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        namespace: str,
        context: str = "CodeToolLauncherRuntimeSettings",
    ) -> "CodeToolLauncherRuntimeSettings":
        normalized_namespace = _normalize_namespace(namespace)
        executable_key = _launcher_key(
            normalized_namespace,
            EXECUTABLE_PATH_SUFFIX,
        )
        workspace_key = _launcher_key(normalized_namespace, WORKSPACE_SUFFIX)
        extra_args_key = _launcher_key(normalized_namespace, EXTRA_ARGS_SUFFIX)

        executable_path = _normalize_text(
            _load_value(
                settings_manager,
                key=executable_key,
                default=_default(executable_key, ""),
                expected_type=str,
                context=context,
            )
        )
        workspace_text = _normalize_workspace_text(
            _load_value(
                settings_manager,
                key=workspace_key,
                default=_default(workspace_key, ""),
                expected_type=str,
                context=context,
            ),
            namespace=normalized_namespace,
        )
        extra_args_raw = _normalize_text(
            _load_value(
                settings_manager,
                key=extra_args_key,
                default=_default(extra_args_key, ""),
                expected_type=str,
                context=context,
            )
        )
        return cls(
            namespace=normalized_namespace,
            executable_path=executable_path,
            workspace=Path(workspace_text),
            workspace_text=workspace_text,
            extra_args_raw=extra_args_raw,
            extra_args=_parse_extra_args(
                extra_args_raw,
                key=extra_args_key,
                context=context,
            ),
        )


def load_pearai_launcher_settings(
    settings_manager: Any,
    *,
    context: str = "PearAILauncher",
) -> CodeToolLauncherRuntimeSettings:
    return CodeToolLauncherRuntimeSettings.load(
        settings_manager,
        namespace=PEARAI_NAMESPACE,
        context=context,
    )


def load_codex_vscode_launcher_settings(
    settings_manager: Any,
    *,
    context: str = "CodexVSCodeLauncher",
) -> CodeToolLauncherRuntimeSettings:
    return CodeToolLauncherRuntimeSettings.load(
        settings_manager,
        namespace=CODEX_VSCODE_NAMESPACE,
        context=context,
    )


def load_codex_vscode_bridge_options(
    settings_manager: Any,
    *,
    context: str = "CodexVSCodeBridgeOptions",
) -> CodexVSCodeBridgeOptions:
    return CodexVSCodeBridgeOptions.load(settings_manager, context=context)


def load_launcher_workspace(
    settings_manager: Any,
    namespace: str,
    *,
    context: str = "CodeToolLauncher.workspace",
) -> Path | None:
    settings = CodeToolLauncherRuntimeSettings.load(
        settings_manager,
        namespace=namespace,
        context=context,
    )
    return settings.workspace if settings.workspace_text else None


def load_bridge_extension_consent(
    settings_manager: Any,
    namespace: str,
    *,
    context: str = "CodeToolLauncher.bridge_consent",
) -> str:
    normalized_namespace = _normalize_namespace(namespace)
    key = _launcher_key(normalized_namespace, BRIDGE_EXTENSION_CONSENT_SUFFIX)
    return _normalize_consent(
        _load_value(
            settings_manager,
            key=key,
            default=_default(key, CONSENT_UNSET),
            expected_type=str,
            context=context,
        ),
        key=key,
        context=context,
    )


def save_bridge_extension_consent(
    settings_manager: Any,
    namespace: str,
    accepted: bool,
    *,
    context: str = "CodeToolLauncher.bridge_consent",
) -> bool:
    normalized_namespace = _normalize_namespace(namespace)
    key = _launcher_key(normalized_namespace, BRIDGE_EXTENSION_CONSENT_SUFFIX)
    return _persist_value(
        settings_manager,
        key=key,
        value=CONSENT_ACCEPTED if accepted else CONSENT_DECLINED,
        context=context,
    )
