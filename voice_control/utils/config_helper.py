"""JSON-only standalone config helper for reusable voice_control code."""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from voice_control.runtime_paths import get_voice_runtime_file
from voice_control.settings_defaults import get_voice_control_default_settings
from screph_process.messages import translate


logger = logging.getLogger(__name__)

VOICE_CONTROL_DEFAULT_SETTINGS: dict[str, Any] = get_voice_control_default_settings()
SUPPORTED_RECOGNIZER_TYPES = {"vosk", "yandex", "google", "openai"}


def _build_local_config_defaults() -> dict[str, Any]:
    defaults = get_voice_control_default_settings()
    defaults.setdefault("ui_behavior", {}).update(
        {
            "auto_hide_on_focus_loss": True,
            "focus_loss_scope": "screen_selector_only",
        }
    )
    defaults.setdefault(
        "notifications",
        {
            "show_on_startup": True,
            "show_on_capture": True,
            "show_on_save": True,
            "sound_enabled": True,
        },
    )
    return defaults


class ConfigError(Exception):
    """Standalone config error."""


@dataclass
class ConfigChangeEvent:
    """Single config mutation event."""

    key: str
    old_value: Any
    new_value: Any
    timestamp: float
    source: str


class ConfigHelper:
    """Small JSON config backend for standalone voice_control runs."""

    def __init__(
        self,
        config_path: str | None = None,
        format: Any | None = None,
        auto_reload: bool = False,
        backup_count: int = 5,
    ) -> None:
        if format not in (None, "json"):
            logger.info(
                "ConfigHelper format=%s is ignored; standalone config is JSON-only.",
                format,
            )

        self._config_path = config_path
        self._auto_reload = auto_reload
        self._backup_count = max(0, int(backup_count))
        self._config_data: dict[str, Any] = {}
        self._defaults: dict[str, Any] = _build_local_config_defaults()
        self._change_listeners: list[Callable[[ConfigChangeEvent], None]] = []
        self._last_modified: float | None = None
        self._lock = threading.RLock()

        if self._config_path and os.path.exists(self._config_path):
            self.load_config()

        if self._auto_reload and self._config_path:
            self._start_file_monitoring()

    def _start_file_monitoring(self) -> None:
        def monitor_file() -> None:
            while True:
                try:
                    config_path = self._config_path
                    if config_path and os.path.exists(config_path):
                        current_modified = os.path.getmtime(config_path)
                        if (
                            self._last_modified is not None
                            and current_modified > self._last_modified
                        ):
                            old_config = self.get_all()
                            self.load_config()
                            self._notify_changes(
                                old_config,
                                self.get_all(),
                                "file_reload",
                            )
                        self._last_modified = current_modified
                    time.sleep(1)
                except Exception:
                    logger.debug(
                        "Standalone voice config monitor iteration failed.",
                        exc_info=True,
                    )
                    time.sleep(5)

        threading.Thread(target=monitor_file, daemon=True).start()

    def load_config(self, file_path: str | None = None) -> None:
        config_file = os.fspath(file_path or self._config_path or "")
        if not config_file:
            raise ConfigError("No configuration file specified")
        if not os.path.exists(config_file):
            raise ConfigError(f"Configuration file not found: {config_file}")

        try:
            with self._lock:
                loaded = self._read_json(config_file)
                if not isinstance(loaded, dict):
                    raise ConfigError(
                        "Standalone voice_control config root must be a JSON object."
                    )

                merged = deepcopy(self._defaults)
                changed = self._merge_loaded_data(
                    merged,
                    loaded,
                    config_file=config_file,
                )
                if self._normalize_recognizer_type(merged, config_file):
                    changed = True

                self._config_data = merged
                self._last_modified = os.path.getmtime(config_file)

                if changed:
                    self._persist_normalized_config(config_file)
        except Exception as exc:
            self._reset_invalid_config_file(config_file, exc)

    def save_config(
        self,
        file_path: str | None = None,
        create_backup: bool = True,
    ) -> None:
        config_file = os.fspath(file_path or self._config_path or "")
        if not config_file:
            raise ConfigError("No configuration file specified")

        try:
            with self._lock:
                if create_backup and os.path.exists(config_file):
                    self._create_backup(config_file)

                Path(config_file).parent.mkdir(parents=True, exist_ok=True)
                with open(config_file, "w", encoding="utf-8") as file_handle:
                    json.dump(
                        self._config_data,
                        file_handle,
                        indent=2,
                        ensure_ascii=False,
                    )
                    file_handle.write("\n")

                self._last_modified = os.path.getmtime(config_file)
        except Exception as exc:
            raise ConfigError(f"Failed to save configuration: {exc}") from exc

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            fallback = self._get_nested_value(self._defaults, key, default)
            return self._get_nested_value(self._config_data, key, fallback)

    def get_setting(
        self,
        key: str,
        default: Any = None,
        expected_type: type | None = None,
    ) -> Any:
        del expected_type
        return self.get(key, default)

    def set(self, key: str, value: Any, source: str = "manual") -> None:
        with self._lock:
            old_value = self._get_nested_value(self._config_data, key)
            self._set_nested_value(self._config_data, key, value)
            self._emit_change(key, old_value, value, source)

    def set_setting(self, key: str, value: Any) -> bool:
        try:
            self.set(key, value)
            self.save_config()
            return True
        except Exception:
            logger.exception("Failed to save standalone voice setting %s", key)
            return False

    def update(self, data: dict[str, Any], source: str = "bulk_update") -> None:
        if not isinstance(data, dict):
            raise ConfigError("Standalone voice config update expects a mapping")

        with self._lock:
            old_config = deepcopy(self._config_data)
            self._deep_merge(self._config_data, data)
            self._notify_changes(old_config, self._config_data, source)

    def update_settings(self, payload: dict[str, Any]) -> bool:
        try:
            self.update(payload)
            self.save_config()
            return True
        except Exception:
            logger.exception("Failed to update standalone voice settings")
            return False

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._config_data)

    def reset_to_defaults(self) -> None:
        with self._lock:
            old_config = deepcopy(self._config_data)
            self._config_data = deepcopy(self._defaults)
            self._notify_changes(old_config, self._config_data, "reset_defaults")

    def add_change_listener(
        self,
        listener: Callable[[ConfigChangeEvent], None],
    ) -> None:
        with self._lock:
            self._change_listeners.append(listener)

    def remove_change_listener(
        self,
        listener: Callable[[ConfigChangeEvent], None],
    ) -> None:
        with self._lock:
            if listener in self._change_listeners:
                self._change_listeners.remove(listener)

    def _emit_change(
        self,
        key: str,
        old_value: Any,
        new_value: Any,
        source: str,
    ) -> None:
        event = ConfigChangeEvent(
            key=key,
            old_value=old_value,
            new_value=new_value,
            timestamp=time.time(),
            source=source,
        )
        for listener in tuple(self._change_listeners):
            try:
                listener(event)
            except Exception:
                logger.debug(
                    "Standalone voice config listener failed for %s",
                    key,
                    exc_info=True,
                )

    def _read_json(self, file_path: str) -> Any:
        with open(file_path, "r", encoding="utf-8") as file_handle:
            return json.load(file_handle)

    def _persist_normalized_config(self, config_file: str) -> None:
        try:
            self.save_config(file_path=config_file, create_backup=True)
        except Exception as exc:
            _report_config_issue(
                key="voice.config.normalized_save_failed",
                path=config_file,
                message=(
                    translate(
                        "VoiceMessages",
                        "Не удалось сохранить нормализованные standalone настройки "
                        "voice_control.",
                    )
                ),
                reason="save_failed",
                details=translate(
                    "VoiceMessages",
                    "Файл: {config_file}\n"
                    "Ошибка: {exc}",
                ).format(config_file=config_file, exc=exc),
            )

    def _reset_invalid_config_file(self, config_file: str, exc: Exception) -> None:
        _report_config_issue(
            key="voice.config.invalid_payload",
            path=config_file,
            message=(
                translate(
                    "VoiceMessages",
                    "Локальный voice_control_config.json поврежден или имеет "
                    "неподдерживаемую структуру. Выполнен сброс к значениям по умолчанию.",
                )
            ),
            reason=_describe_config_error(exc),
            details=translate(
                "VoiceMessages",
                "Файл: {config_file}\n"
                "Ошибка: {exc}",
            ).format(config_file=config_file, exc=exc),
        )
        self._config_data = deepcopy(self._defaults)
        self._persist_normalized_config(config_file)
        if os.path.exists(config_file):
            self._last_modified = os.path.getmtime(config_file)

    def _merge_loaded_data(
        self,
        target: dict[str, Any],
        source: dict[str, Any],
        *,
        config_file: str,
        path: str = "",
    ) -> bool:
        changed = False
        for key, value in source.items():
            full_key = f"{path}.{key}" if path else key
            existing = target.get(key)
            if isinstance(existing, dict):
                if isinstance(value, dict):
                    if self._merge_loaded_data(
                        existing,
                        value,
                        config_file=config_file,
                        path=full_key,
                    ):
                        changed = True
                    continue
                changed = True
                _report_config_issue(
                    key="voice.config.invalid_section",
                    path=config_file,
                    message=(
                        translate(
                            "VoiceMessages",
                            "Одна из секций standalone настроек voice_control имеет "
                            "неверный тип и была сброшена к значению по умолчанию.",
                        )
                    ),
                    reason="invalid_section_type",
                    details=(
                        translate(
                            "VoiceMessages",
                            "Ключ: {full_key}\n"
                            "Ожидался объект, получен: {name}",
                        ).format(full_key=full_key, name=type(value).__name__)
                    ),
                )
                continue

            target[key] = deepcopy(value)
        return changed

    def _normalize_recognizer_type(
        self,
        data: dict[str, Any],
        config_file: str,
    ) -> bool:
        voice_recognition = data.get("voice_recognition")
        if not isinstance(voice_recognition, dict):
            return False

        recognizer_type = str(voice_recognition.get("recognizer_type") or "").strip()
        if not recognizer_type:
            return False

        default_recognizer = str(
            self._defaults["voice_recognition"].get("recognizer_type", "vosk")
        )

        if recognizer_type == "google_web":
            voice_recognition["recognizer_type"] = default_recognizer
            _report_config_issue(
                key="voice.config.legacy_recognizer_type",
                path=config_file,
                message=(
                    translate(
                        "VoiceMessages",
                        "Устаревший тип voice recognizer больше не поддерживается. "
                        "Используется значение по умолчанию.",
                    )
                ),
                reason="legacy_reset",
                details=(
                    "voice_recognition.recognizer_type: "
                    f"google_web -> {default_recognizer}"
                ),
                fallback_value=default_recognizer,
            )
            return True

        if recognizer_type not in SUPPORTED_RECOGNIZER_TYPES:
            voice_recognition["recognizer_type"] = default_recognizer
            _report_config_issue(
                key="voice.config.invalid_recognizer_type",
                path=config_file,
                message=(
                    translate(
                        "VoiceMessages",
                        "Сохраненный тип voice recognizer больше не поддерживается. "
                        "Используется значение по умолчанию.",
                    )
                ),
                reason="unsupported_value",
                details=(
                    "voice_recognition.recognizer_type: "
                    f"{recognizer_type} -> {default_recognizer}"
                ),
                fallback_value=default_recognizer,
            )
            return True

        return False

    def _create_backup(self, file_path: str) -> None:
        try:
            backup_dir = Path(file_path).parent / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            timestamp = int(time.time())
            backup_name = f"{Path(file_path).stem}_{timestamp}{Path(file_path).suffix}"
            backup_path = backup_dir / backup_name
            shutil.copy2(file_path, backup_path)
            self._cleanup_old_backups(backup_dir, Path(file_path).stem)
        except Exception:
            logger.debug("Failed to create standalone voice config backup.", exc_info=True)

    def _cleanup_old_backups(self, backup_dir: Path, file_stem: str) -> None:
        try:
            backups: list[tuple[float, Path]] = []
            for backup_file in backup_dir.glob(f"{file_stem}_*"):
                if backup_file.is_file():
                    backups.append((backup_file.stat().st_mtime, backup_file))
            backups.sort(reverse=True)
            for _, backup_file in backups[self._backup_count :]:
                backup_file.unlink()
        except Exception:
            logger.debug(
                "Failed to prune standalone voice config backups.",
                exc_info=True,
            )

    def _get_nested_value(
        self,
        data: dict[str, Any],
        key: str,
        default: Any = None,
    ) -> Any:
        current: Any = data
        for part in str(key).split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return default
        return current

    def _set_nested_value(
        self,
        data: dict[str, Any],
        key: str,
        value: Any,
    ) -> None:
        parts = str(key).split(".")
        current: dict[str, Any] = data
        for part in parts[:-1]:
            nested = current.get(part)
            if not isinstance(nested, dict):
                nested = {}
                current[part] = nested
            current = nested
        current[parts[-1]] = value

    def _deep_merge(
        self,
        target: dict[str, Any],
        source: dict[str, Any],
    ) -> None:
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                self._deep_merge(target[key], value)
            else:
                target[key] = deepcopy(value)

    def _notify_changes(
        self,
        old_config: dict[str, Any],
        new_config: dict[str, Any],
        source: str,
    ) -> None:
        def find_changes(
            old_data: dict[str, Any],
            new_data: dict[str, Any],
            prefix: str = "",
        ) -> list[ConfigChangeEvent]:
            changes: list[ConfigChangeEvent] = []

            for key, new_value in new_data.items():
                full_key = f"{prefix}.{key}" if prefix else key
                old_value = old_data.get(key)
                if isinstance(new_value, dict) and isinstance(old_value, dict):
                    changes.extend(find_changes(old_value, new_value, full_key))
                elif old_value != new_value:
                    changes.append(
                        ConfigChangeEvent(
                            key=full_key,
                            old_value=old_value,
                            new_value=new_value,
                            timestamp=time.time(),
                            source=source,
                        )
                    )

            for key, old_value in old_data.items():
                if key not in new_data:
                    full_key = f"{prefix}.{key}" if prefix else key
                    changes.append(
                        ConfigChangeEvent(
                            key=full_key,
                            old_value=old_value,
                            new_value=None,
                            timestamp=time.time(),
                            source=source,
                        )
                    )

            return changes

        for change in find_changes(old_config, new_config):
            for listener in tuple(self._change_listeners):
                try:
                    listener(change)
                except Exception:
                    logger.debug(
                        "Standalone voice config listener failed for %s",
                        change.key,
                        exc_info=True,
                    )


_voice_control_config_helper: ConfigHelper | None = None


def get_voice_control_config() -> ConfigHelper:
    global _voice_control_config_helper
    if _voice_control_config_helper is None:
        config_path = get_voice_runtime_file("voice_control_config.json")
        helper = ConfigHelper(config_path=os.fspath(config_path), auto_reload=True)
        try:
            current = helper.get_all()
        except Exception:
            current = {}

        if "voice_recognition" not in current and "voice_annotation" not in current:
            try:
                helper.update(_build_local_config_defaults(), source="defaults")
                helper.save_config()
            except Exception as exc:
                _report_config_issue(
                    key="voice.config.defaults_bootstrap",
                    path=config_path,
                    message=(
                        translate(
                            "VoiceMessages",
                            "Не удалось сохранить стартовые настройки voice_control.",
                        )
                    ),
                    reason="save_failed",
                    details=translate(
                        "VoiceMessages",
                        "Файл: {config_path}\n"
                        "Ошибка: {exc}",
                    ).format(config_path=config_path, exc=exc),
                )

        _voice_control_config_helper = helper
    return _voice_control_config_helper


def _describe_config_error(exc: Exception) -> str:
    if isinstance(exc, json.JSONDecodeError):
        return "invalid_json"
    if isinstance(exc, ConfigError):
        return "invalid_payload"
    return "load_failed"


def _report_config_issue(
    *,
    key: str,
    path: str | os.PathLike[str],
    message: str,
    reason: str,
    details: str = "",
    fallback_value: Any = None,
) -> None:
    logger.error(
        "Voice settings issue key=%s path=%s reason=%s message=%s details=%s",
        key,
        path,
        reason,
        message,
        details,
    )
    try:
        from settings_core.issues import SettingsIssue, report_settings_issue

        report_settings_issue(
            SettingsIssue(
                key=key,
                owner="voice_control",
                store="ConfigHelper",
                path=os.fspath(path),
                reason=reason,
                message=message,
                details=details,
                fallback_value=fallback_value,
                user_action=(
                    translate(
                        "VoiceMessages",
                        "Проверьте локальный voice_control_config.json или сбросьте "
                        "настройки voice_control.",
                    )
                ),
            )
        )
    except Exception:
        logger.exception("Failed to report voice settings issue: %s", key)
