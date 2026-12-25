"""Service layer for logging settings persistence and runtime apply."""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass, field
from typing import Any

from settings_modules.logging_schema import (
    CODEGEN_LOG_LEVEL_DEFAULT,
    CRASH_REPORT_DEFAULTS,
    LOG_LEVEL_NAMES,
    MODULE_FLAG_DEFAULTS,
    log_level_name_to_int,
)
from settings_core.requirements import require_settings_manager
from utils.app_paths import get_default_log_file_path
from utils.runtime_detection import is_packaged_runtime


@dataclass(frozen=True)
class LoggingSettingsPayload:
    root_level: str = "INFO"
    log_to_file: bool = False
    console_enabled: bool = False
    module_flags: dict[str, bool] = field(default_factory=dict)
    module_levels: dict[str, str] = field(default_factory=dict)
    crash_reports: dict[str, Any] = field(default_factory=dict)

    def general_payload(self) -> dict[str, object]:
        return {
            "ROOT_LOG_LEVEL": self.root_level,
            "LOG_TO_FILE": self.log_to_file,
            "CONSOLE_ENABLED": self.console_enabled,
        }

    def module_payload(self) -> dict[str, object]:
        payload: dict[str, object] = dict(self.module_flags)
        if "codegen" in self.module_levels:
            payload["CODEGEN_LOG_LEVEL"] = self.module_levels["codegen"]
        return payload


@dataclass(frozen=True)
class StartupLoggingResult:
    settings_manager: Any
    payload: LoggingSettingsPayload
    log_file: str | None
    clear_log: bool


class LoggingSettingsService:
    def __init__(
        self,
        settings_manager=None,
        *,
        codegen_enabled: bool = True,
        log_to_file_default: bool = False,
    ) -> None:
        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="LoggingSettingsService",
        )
        self.codegen_enabled = bool(codegen_enabled)
        self.log_to_file_default = bool(log_to_file_default)

    def active_module_flag_keys(self) -> tuple[str, ...]:
        if self.codegen_enabled:
            return tuple(MODULE_FLAG_DEFAULTS)
        return tuple(
            key for key in MODULE_FLAG_DEFAULTS if key != "CODEGEN_LOGGING"
        )

    def load_effective(
        self,
        *,
        root_level_default: str = "INFO",
    ) -> LoggingSettingsPayload:
        root_level = _valid_level_name(
            self.settings_manager.get_setting(
                "logging.level",
                root_level_default,
                expected_type=str,
            ),
            root_level_default,
        )
        module_flags = {
            key: bool(
                self.settings_manager.get_setting(
                    f"logging.module_flags.{key}",
                    default,
                    expected_type=bool,
                )
            )
            for key, default in MODULE_FLAG_DEFAULTS.items()
            if self.codegen_enabled or key != "CODEGEN_LOGGING"
        }
        module_levels: dict[str, str] = {}
        if self.codegen_enabled:
            module_levels["codegen"] = _valid_level_name(
                self.settings_manager.get_setting(
                    "logging.module_levels.codegen",
                    CODEGEN_LOG_LEVEL_DEFAULT,
                    expected_type=str,
                ),
                CODEGEN_LOG_LEVEL_DEFAULT,
            )
        crash_reports = {
            key: self.settings_manager.get_setting(
                f"logging.crash_reports.{key}",
                default,
                expected_type=int if key == "keep_reports" else type(default),
            )
            for key, default in CRASH_REPORT_DEFAULTS.items()
        }
        crash_reports["keep_reports"] = _clamp_keep_reports(
            crash_reports.get("keep_reports", CRASH_REPORT_DEFAULTS["keep_reports"])
        )
        return LoggingSettingsPayload(
            root_level=root_level,
            log_to_file=bool(
                self.settings_manager.get_setting(
                    "logging.to_file",
                    self.log_to_file_default,
                    expected_type=bool,
                )
            ),
            console_enabled=bool(
                self.settings_manager.get_setting(
                    "logging.console_enabled", False, expected_type=bool
                )
            ),
            module_flags=module_flags,
            module_levels=module_levels,
            crash_reports=crash_reports,
        )

    def save_payload(self, payload: LoggingSettingsPayload) -> None:
        for key in self.active_module_flag_keys():
            self.settings_manager.set_setting(
                f"logging.module_flags.{key}",
                bool(payload.module_flags.get(key, MODULE_FLAG_DEFAULTS[key])),
            )
        if self.codegen_enabled:
            self.settings_manager.set_setting(
                "logging.module_levels.codegen",
                _valid_level_name(
                    payload.module_levels.get(
                        "codegen",
                        CODEGEN_LOG_LEVEL_DEFAULT,
                    ),
                    CODEGEN_LOG_LEVEL_DEFAULT,
                ),
            )
        self.settings_manager.set_setting(
            "logging.level",
            _valid_level_name(payload.root_level, "INFO"),
        )
        self.settings_manager.set_setting(
            "logging.to_file",
            bool(payload.log_to_file),
        )
        self.settings_manager.set_setting(
            "logging.console_enabled", bool(payload.console_enabled)
        )
        for key, default in CRASH_REPORT_DEFAULTS.items():
            if key not in payload.crash_reports:
                continue
            value = payload.crash_reports.get(key, default)
            if key == "keep_reports":
                value = _clamp_keep_reports(value)
            self.settings_manager.set_setting(
                f"logging.crash_reports.{key}",
                value,
            )

    def apply_runtime(
        self,
        payload: LoggingSettingsPayload,
        *,
        clear_log: bool = False,
        log_file: str | None = None,
    ) -> None:
        logging_config = importlib.import_module("logging_config")
        for key in self.active_module_flag_keys():
            setattr(
                logging_config,
                key,
                bool(payload.module_flags.get(key, MODULE_FLAG_DEFAULTS[key])),
            )
        if self.codegen_enabled:
            codegen_level = _valid_level_name(
                payload.module_levels.get("codegen", CODEGEN_LOG_LEVEL_DEFAULT),
                CODEGEN_LOG_LEVEL_DEFAULT,
            )
            setattr(
                logging_config,
                "CODEGEN_LOG_LEVEL",
                log_level_name_to_int(codegen_level, logging.INFO),
            )

        effective_log_file = log_file
        if payload.log_to_file and effective_log_file is None:
            effective_log_file = str(get_default_log_file_path())
        logging_config.setup_logging(
            log_level=log_level_name_to_int(payload.root_level, logging.INFO),
            log_file=effective_log_file,
            clear_log=clear_log,
            show_console=(
                payload.console_enabled
                if is_packaged_runtime(module_globals=globals())
                else None
            ),
        )

    def configure_startup(
        self,
        *,
        mode: str = "dev",
        verbose: bool = False,
        explicit_log_file: str | None = None,
    ) -> StartupLoggingResult:
        default_level = startup_default_level_name(mode)
        payload = self.load_effective(root_level_default=default_level)
        if verbose:
            payload = LoggingSettingsPayload(
                root_level="DEBUG",
                log_to_file=payload.log_to_file,
                console_enabled=payload.console_enabled,
                module_flags=payload.module_flags,
                module_levels=payload.module_levels,
                crash_reports=payload.crash_reports,
            )

        log_file = explicit_log_file
        clear_log = False
        if log_file is None and payload.log_to_file:
            log_file = str(get_default_log_file_path())
            clear_log = True

        self.apply_runtime(
            payload,
            clear_log=clear_log,
            log_file=log_file,
        )
        return StartupLoggingResult(
            settings_manager=self.settings_manager,
            payload=payload,
            log_file=log_file,
            clear_log=clear_log,
        )


def _valid_level_name(value: Any, fallback: str) -> str:
    level_name = str(value or "").strip().upper()
    if level_name in LOG_LEVEL_NAMES:
        return level_name
    return str(fallback or "INFO").strip().upper()


def startup_default_level_name(mode: str) -> str:
    return "WARNING" if str(mode or "").lower() == "prod" else "INFO"


def _clamp_keep_reports(value: Any) -> int:
    try:
        return max(1, min(100, int(value)))
    except Exception:
        return int(CRASH_REPORT_DEFAULTS["keep_reports"])
