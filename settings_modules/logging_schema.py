"""Schema provider for Screph logging settings."""

from __future__ import annotations

import logging
from typing import Any

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)


LOG_LEVEL_NAMES = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
CODEGEN_LOG_LEVEL_DEFAULT = "DEBUG"

MODULE_FLAG_DEFAULTS: dict[str, bool] = {
    "CORE_LOGGING": True,
    "VOICE_CONTROL_LOGGING": False,
    "VISION_LOGGING": True,
    "SCREEN_SELECTOR_LOGGING": True,
    "CANVAS_LOGGING": False,
    "SEQUENCE_LOGGING": True,
    "TIMELINE_LOGGING": False,
    "GUI_LOGGING": True,
    "SETTINGS_MODULES_LOGGING": True,
    "LLM_LOGGING": True,
    "UTILS_LOGGING": True,
    "IDE_INTERACTION_LOGGING": True,
    "CODEGEN_LOGGING": True,
    "INPUT_DEVICES_LOGGING": True,
    "AUTOMATION_MANAGER_LOGGING": True,
    "AUTOMATION_RUNTIME_LOGGING": True,
    "AUTOMATION_MANAGER_FILE_LOGGING": False,
}

CRASH_REPORT_DEFAULTS: dict[str, Any] = {
    # Minimal level: crash detection (faulthandler file, session marker).
    "enabled": True,
    # Detailed level: GUI input breadcrumbs and heartbeat snapshots. A new key
    # instead of a migration: until 2026-12-19 "enabled" switched both levels
    # and stored True as a default for everyone, so an explicit choice of the
    # detailed level cannot be told apart. Every user starts with it off.
    "detailed_enabled": False,
    # Upload a new crash report at the next start without asking.
    "auto_send": False,
    "native_enabled": True,
    "all_threads": True,
    "session_log_enabled": True,
    "keep_reports": 10,
    "offer_send_on_startup": True,
    "last_prompted_session_id": "",
}
_CRASH_REPORT_DESCRIPTIONS = {
    "enabled": "Save a crash report for abnormal exits (minimal level).",
    "detailed_enabled": (
        "Record GUI input breadcrumbs and heartbeat snapshots for crash "
        "analysis; applies at once, costs interface responsiveness."
    ),
    "auto_send": "Send a new crash report at the next start without asking.",
}


def _keep_reports_is_valid(value: int) -> bool:
    return 1 <= int(value) <= 100


def _spec(
    key: str,
    value_type: type,
    *,
    default: Any,
    choices: tuple[Any, ...] | None = None,
    validator=None,
    description: str = "",
) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=value_type,
        default=default,
        choices=choices,
        validator=validator,
        scope=SettingsScope.USER,
        owner="logging",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=description,
    )


def iter_logging_specs(*, default_log_to_file: bool = False) -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = [
        _spec(
            "logging.level",
            str,
            default="INFO",
            choices=LOG_LEVEL_NAMES,
            description="Root logger level used at startup and runtime.",
        ),
        _spec(
            "logging.to_file",
            bool,
            default=bool(default_log_to_file),
            description="Write the main application log to the runtime log file.",
        ),
        _spec(
            "logging.console_enabled",
            bool,
            default=False,
            description="Show a console for output from the packaged GUI application.",
        ),
        _spec(
            "logging.module_levels.codegen",
            str,
            default=CODEGEN_LOG_LEVEL_DEFAULT,
            choices=LOG_LEVEL_NAMES,
            description="Logger level for ide_interaction.codegen.",
        ),
    ]
    for flag_name, default in MODULE_FLAG_DEFAULTS.items():
        specs.append(
            _spec(
                f"logging.module_flags.{flag_name}",
                bool,
                default=default,
                description=f"Enable logging for {flag_name}.",
            )
        )
    for key, default in CRASH_REPORT_DEFAULTS.items():
        value_type = int if key == "keep_reports" else type(default)
        specs.append(
            _spec(
                f"logging.crash_reports.{key}",
                value_type,
                default=default,
                validator=_keep_reports_is_valid if key == "keep_reports" else None,
                description=_CRASH_REPORT_DESCRIPTIONS.get(
                    key, f"Crash-report setting {key}."
                ),
            )
        )
    return tuple(specs)


def get_logging_provider(*, default_log_to_file: bool = False) -> SettingsProvider:
    return SettingsProvider(
        owner="logging",
        specs=iter_logging_specs(default_log_to_file=default_log_to_file),
    )


def log_level_name_to_int(value: str, fallback: int = logging.INFO) -> int:
    level_name = str(value or "").strip().upper()
    if level_name not in LOG_LEVEL_NAMES:
        return int(fallback)
    return int(getattr(logging, level_name, fallback))
