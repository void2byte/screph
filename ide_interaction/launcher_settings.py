"""Typed settings access for external code-tool launchers."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ide_interaction.settings_io import IdeSettingsAccess, ide_default
from screph_process.messages import QT_TRANSLATE_NOOP, translate
from settings_core.access_boundary import SettingsAccessBoundary
from settings_core.issues import SettingsIssueSeverity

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

_ACCESS = IdeSettingsAccess(
    boundary=SettingsAccessBoundary(
        store="CodeToolLauncherSettings",
        owner="ide_interaction",
        in_memory_path="<in-memory:ide_interaction.launchers>",
        user_action=QT_TRANSLATE_NOOP(
            "CodeIntegrationMessages",
            "Проверьте раздел «Код и IDE» или выполните явный сброс IDE interaction settings.",
        ),
        user_action_context="CodeIntegrationMessages",
    ),
    missing_key="ide.launcher.settings_backend_missing",
    missing_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "IDE launcher запущен без backend настроек. Используются in-memory/default значения до "
        "закрытия окна.",
    ),
    missing_fallback="IDE launcher defaults",
    read_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Не удалось загрузить настройку IDE launcher. Будет использовано значение по умолчанию.",
    ),
    save_message=QT_TRANSLATE_NOOP("CodeIntegrationMessages", "Не удалось сохранить настройку IDE launcher."),
    declined_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Backend настроек отказался сохранить настройку IDE launcher.",
    ),
)


def _launcher_key(namespace: str, suffix: str) -> str:
    return f"{_normalize_namespace(namespace)}.{suffix}"


def _normalize_namespace(namespace: str) -> str:
    normalized = str(namespace or "").strip().lower()
    if normalized not in SUPPORTED_LAUNCHER_NAMESPACES:
        raise ValueError(f"Unknown launcher namespace: {namespace!r}")
    return normalized


def _normalize_text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_workspace_text(value: Any, *, namespace: str) -> str:
    text = _normalize_text(value)
    if text:
        return text
    return str(ide_default(_launcher_key(namespace, WORKSPACE_SUFFIX))).strip()


def _parse_extra_args(value: Any, *, settings_manager: Any, key: str, context: str) -> tuple[str, ...]:
    text = _normalize_text(value)
    if not text:
        return ()
    try:
        return tuple(shlex.split(text))
    except Exception as exc:
        _ACCESS.boundary.report_once(
            settings_manager=settings_manager,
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
            context=f"{context}.validation",
        )
        return tuple(text.split())


def _normalize_consent(value: Any, *, settings_manager: Any, key: str, context: str) -> str:
    text = _normalize_text(value).lower()
    if text in CONSENT_VALUES:
        return text
    _ACCESS.boundary.report_once(
        settings_manager=settings_manager,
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
        context=f"{context}.validation",
    )
    return CONSENT_UNSET


def _normalize_readiness_strategy(value: Any, *, settings_manager: Any, key: str, context: str) -> str:
    text = _normalize_text(value).lower()
    if text in READINESS_STRATEGIES:
        return text
    fallback = str(ide_default(key))
    _ACCESS.boundary.report_once(
        settings_manager=settings_manager,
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
        context=f"{context}.validation",
    )
    return fallback if fallback in READINESS_STRATEGIES else "fixed_delay"


def _normalize_int_range(
    value: Any,
    *,
    settings_manager: Any,
    key: str,
    minimum: int,
    maximum: int,
    context: str,
) -> int:
    fallback = int(ide_default(key))
    try:
        parsed = int(value)
    except Exception:
        _ACCESS.boundary.report_once(
            settings_manager=settings_manager,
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
            context=f"{context}.validation",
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
                _ACCESS.load(
                    settings_manager,
                    key=strategy_key,
                    context=context,
                ),
                settings_manager=settings_manager,
                key=strategy_key,
                context=context,
            ),
            readiness_fixed_delay_ms=_normalize_int_range(
                _ACCESS.load(
                    settings_manager,
                    key=fixed_delay_key,
                    context=context,
                ),
                settings_manager=settings_manager,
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
        raise_on_error: bool = False,
    ) -> "CodeToolLauncherRuntimeSettings":
        normalized_namespace = _normalize_namespace(namespace)
        executable_key = _launcher_key(
            normalized_namespace,
            EXECUTABLE_PATH_SUFFIX,
        )
        workspace_key = _launcher_key(normalized_namespace, WORKSPACE_SUFFIX)
        extra_args_key = _launcher_key(normalized_namespace, EXTRA_ARGS_SUFFIX)

        executable_path = _normalize_text(
            _ACCESS.load(
                settings_manager,
                key=executable_key,
                raise_on_error=raise_on_error,
                context=context,
            )
        )
        workspace_text = _normalize_workspace_text(
            _ACCESS.load(
                settings_manager,
                key=workspace_key,
                raise_on_error=raise_on_error,
                context=context,
            ),
            namespace=normalized_namespace,
        )
        extra_args_raw = _normalize_text(
            _ACCESS.load(
                settings_manager,
                key=extra_args_key,
                raise_on_error=raise_on_error,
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
                settings_manager=settings_manager,
                key=extra_args_key,
                context=context,
            ),
        )


def load_pearai_launcher_settings(
    settings_manager: Any,
    *,
    context: str = "PearAILauncher",
    raise_on_error: bool = False,
) -> CodeToolLauncherRuntimeSettings:
    return CodeToolLauncherRuntimeSettings.load(
        settings_manager,
        namespace=PEARAI_NAMESPACE,
        raise_on_error=raise_on_error,
        context=context,
    )


def load_codex_vscode_launcher_settings(
    settings_manager: Any,
    *,
    context: str = "CodexVSCodeLauncher",
    raise_on_error: bool = False,
) -> CodeToolLauncherRuntimeSettings:
    return CodeToolLauncherRuntimeSettings.load(
        settings_manager,
        namespace=CODEX_VSCODE_NAMESPACE,
        raise_on_error=raise_on_error,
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
    namespace = _normalize_namespace(namespace)
    key = _launcher_key(namespace, WORKSPACE_SUFFIX)
    value = _ACCESS.load(settings_manager, key=key, context=context, raise_on_error=True)
    workspace = _normalize_workspace_text(value, namespace=namespace)
    return Path(workspace) if workspace else None


def load_bridge_extension_consent(
    settings_manager: Any,
    namespace: str,
    *,
    context: str = "CodeToolLauncher.bridge_consent",
) -> str:
    normalized_namespace = _normalize_namespace(namespace)
    key = _launcher_key(normalized_namespace, BRIDGE_EXTENSION_CONSENT_SUFFIX)
    return _normalize_consent(
        _ACCESS.load(
            settings_manager,
            key=key,
            context=context,
        ),
        settings_manager=settings_manager,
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
    return _ACCESS.save(
        settings_manager,
        key=key,
        value=CONSENT_ACCEPTED if accepted else CONSENT_DECLINED,
        context=context,
    )
