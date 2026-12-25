"""Service layer for codegen local UI state."""

from __future__ import annotations

import base64
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from settings_core import JsonSettingsStore, SettingsRegistry, SettingsService
from settings_core.stores import set_nested
from settings_modules.settings_fallback_notifier import (
    report_settings_default_fallback,
)
from utils.app_paths import get_runtime_file

from ide_interaction.codegen.local_state_schema import (
    get_codegen_local_state_provider,
)
from screph_process.messages import translate


logger = logging.getLogger(__name__)


FILE_EXPLORER_HEADER_STATE_KEY = "local_state.codegen.file_explorer.header_state"
FILE_EXPLORER_HIDDEN_COLUMNS_KEY = "local_state.codegen.file_explorer.hidden_columns"
FILE_EXPLORER_SORT_COLUMN_KEY = "local_state.codegen.file_explorer.sort_column"
FILE_EXPLORER_SORT_ORDER_KEY = "local_state.codegen.file_explorer.sort_order"
WIDGET_SPLITTER_STATE_KEY = "local_state.codegen.widget.main_splitter_state"
WIDGET_SPLITTER_SIZES_KEY = "local_state.codegen.widget.main_splitter_sizes"
WIDGET_RUNTIME_CONSOLE_HEIGHT_KEY = "local_state.codegen.widget.runtime_console_height"
WIDGET_RUNTIME_CONSOLE_VISIBLE_KEY = "local_state.codegen.widget.runtime_console_visible"
CODEGEN_LOGGING_KEYS: dict[str, str] = {
    "environment": "local_state.codegen.logging.environment",
    "level": "local_state.codegen.logging.level",
    "path": "local_state.codegen.logging.path",
    "max_bytes": "local_state.codegen.logging.max_bytes",
    "backup_count": "local_state.codegen.logging.backup_count",
    "tail_chars": "local_state.codegen.logging.tail_chars",
    "preview_filter": "local_state.codegen.logging.preview_filter",
}


@dataclass(frozen=True)
class CodegenFileExplorerState:
    header_state: bytes | None = None
    hidden_columns: set[int] = field(default_factory=set)
    sort_column: int = 0
    sort_order: int = 0


@dataclass(frozen=True)
class CodegenWidgetUiState:
    splitter_state: bytes | None = None
    splitter_sizes: list[int] = field(default_factory=list)
    runtime_console_height: int = 0
    runtime_console_visible: bool = True


def get_codegen_local_state_path() -> str:
    return os.fspath(get_runtime_file("local_state", "codegen_ui.json"))


def build_codegen_local_state_registry() -> SettingsRegistry:
    registry = SettingsRegistry()
    registry.register_provider(get_codegen_local_state_provider())
    return registry


class CodegenLocalStateService:
    def __init__(self, store_path: str | None = None) -> None:
        self.store_path = store_path or get_codegen_local_state_path()
        self.store = JsonSettingsStore(self.store_path)
        self.registry = build_codegen_local_state_registry()
        self._settings = SettingsService(
            self.registry,
            self.store,
            auto_load=False,
        )
        self.reload()

    def reload(self) -> None:
        try:
            loaded = self.store.load()
        except Exception as exc:
            report_settings_default_fallback(
                key="codegen.local_state.load",
                message=(
                    translate(
                        "CodeIntegrationMessages",
                        "Не удалось загрузить локальное состояние codegen. Состояние "
                        "интерфейса будет сброшено по умолчанию.",
                    )
                ),
                details=f"{self.store_path}: {exc}",
            )
            loaded = {}
            self._safe_save_raw(loaded)
        if self._prune_deprecated_state(loaded):
            self._safe_save_raw(loaded)
        self._settings._data = dict(loaded or {})

    def load_file_explorer_state(self) -> CodegenFileExplorerState:
        self.reload()
        return CodegenFileExplorerState(
            header_state=self._decode_bytes(
                key=FILE_EXPLORER_HEADER_STATE_KEY,
                payload=self._settings.get(FILE_EXPLORER_HEADER_STATE_KEY),
                issue_key="codegen.file_explorer.header_state_decode_failed",
                message=(
                    translate(
                        "CodeIntegrationMessages",
                        "Сохраненное состояние проводника codegen повреждено. Заголовок "
                        "таблицы будет сброшен.",
                    )
                ),
            ),
            hidden_columns=self._decode_columns(
                self._settings.get(FILE_EXPLORER_HIDDEN_COLUMNS_KEY)
            ),
            sort_column=int(self._settings.get(FILE_EXPLORER_SORT_COLUMN_KEY)),
            sort_order=int(self._settings.get(FILE_EXPLORER_SORT_ORDER_KEY)),
        )

    def load_widget_ui_state(self) -> CodegenWidgetUiState:
        self.reload()
        return CodegenWidgetUiState(
            splitter_state=self._decode_bytes(
                key=WIDGET_SPLITTER_STATE_KEY,
                payload=self._settings.get(WIDGET_SPLITTER_STATE_KEY),
                issue_key="codegen.widget.splitter_state_decode_failed",
                message=(
                    translate(
                        "CodeIntegrationMessages",
                        "Сохраненное состояние основного разделителя codegen повреждено и "
                        "будет сброшено.",
                    )
                ),
            ),
            splitter_sizes=self._decode_int_list(
                key=WIDGET_SPLITTER_SIZES_KEY,
                payload=self._settings.get(WIDGET_SPLITTER_SIZES_KEY),
                issue_key="codegen.widget.splitter_sizes_decode_failed",
                message=(
                    translate(
                        "CodeIntegrationMessages",
                        "Сохраненные размеры основного разделителя codegen повреждены и "
                        "будут сброшены.",
                    )
                ),
            ),
            runtime_console_height=max(
                0,
                int(self._settings.get(WIDGET_RUNTIME_CONSOLE_HEIGHT_KEY) or 0),
            ),
            runtime_console_visible=bool(
                self._settings.get(WIDGET_RUNTIME_CONSOLE_VISIBLE_KEY)
            ),
        )

    def load_logging_state(self) -> dict[str, str | int]:
        self.reload()
        return {
            "environment": str(self._settings.get(CODEGEN_LOGGING_KEYS["environment"])),
            "level": str(self._settings.get(CODEGEN_LOGGING_KEYS["level"])).upper(),
            "path": str(self._settings.get(CODEGEN_LOGGING_KEYS["path"]) or ""),
            "max_bytes": int(self._settings.get(CODEGEN_LOGGING_KEYS["max_bytes"])),
            "backup_count": int(
                self._settings.get(CODEGEN_LOGGING_KEYS["backup_count"])
            ),
            "tail_chars": int(self._settings.get(CODEGEN_LOGGING_KEYS["tail_chars"])),
            "preview_filter": str(
                self._settings.get(CODEGEN_LOGGING_KEYS["preview_filter"]) or ""
            ),
        }

    def save_file_explorer_state(
        self,
        *,
        header_state: bytes | None,
        hidden_columns: Iterable[int],
        sort_column: int,
        sort_order: int,
    ) -> None:
        self.reload()
        self._set_or_remove(
            FILE_EXPLORER_HEADER_STATE_KEY,
            _encode_bytes(header_state),
        )
        set_nested(
            self._settings._data,
            FILE_EXPLORER_HIDDEN_COLUMNS_KEY,
            _encode_columns(hidden_columns),
        )
        self._set_validated(FILE_EXPLORER_SORT_COLUMN_KEY, int(sort_column))
        self._set_validated(FILE_EXPLORER_SORT_ORDER_KEY, int(sort_order))
        self._save_current()

    def save_widget_splitter_state(
        self,
        *,
        splitter_state: bytes | None,
        splitter_sizes: Iterable[int],
    ) -> None:
        self.reload()
        self._set_or_remove(
            WIDGET_SPLITTER_STATE_KEY,
            _encode_bytes(splitter_state),
        )
        set_nested(
            self._settings._data,
            WIDGET_SPLITTER_SIZES_KEY,
            _encode_int_list(splitter_sizes),
        )
        self._save_current()

    def save_runtime_console_state(self, *, height: int, visible: bool) -> None:
        self.reload()
        self._set_validated(WIDGET_RUNTIME_CONSOLE_HEIGHT_KEY, max(0, int(height)))
        self._set_validated(WIDGET_RUNTIME_CONSOLE_VISIBLE_KEY, bool(visible))
        self._save_current()

    def save_logging_state(self, payload: Mapping[str, Any]) -> None:
        self.reload()
        for name, key in CODEGEN_LOGGING_KEYS.items():
            if name not in payload:
                continue
            value = payload[name]
            if name in {"max_bytes", "backup_count", "tail_chars"}:
                value = int(value)
            else:
                value = str(value or "")
                if name == "level":
                    value = value.upper()
            self._set_validated(key, value)
        self._save_current()

    def _decode_bytes(
        self,
        *,
        key: str,
        payload: str | None,
        issue_key: str,
        message: str,
    ) -> bytes | None:
        if payload in (None, ""):
            return None
        try:
            return base64.b64decode(str(payload).encode("ascii"), validate=True)
        except Exception as exc:
            report_settings_default_fallback(
                key=issue_key,
                message=message,
                details=f"{key}: {exc}",
            )
            self.reload()
            self._remove_key(key)
            self._save_current()
            return None

    def _decode_columns(self, payload: str | None) -> set[int]:
        if not payload:
            return set()
        try:
            return {
                int(item.strip())
                for item in str(payload).split(",")
                if item.strip()
            }
        except Exception as exc:
            report_settings_default_fallback(
                key="codegen.file_explorer.hidden_columns_decode_failed",
                message=(
                    translate(
                        "CodeIntegrationMessages",
                        "Список скрытых колонок проводника codegen поврежден. Колонки "
                        "будут сброшены.",
                    )
                ),
                details=f"{FILE_EXPLORER_HIDDEN_COLUMNS_KEY}: {exc}",
            )
            self.reload()
            self._remove_key(FILE_EXPLORER_HIDDEN_COLUMNS_KEY)
            self._save_current()
            return set()

    def _decode_int_list(
        self,
        *,
        key: str,
        payload: str | None,
        issue_key: str,
        message: str,
    ) -> list[int]:
        if not payload:
            return []
        try:
            return [
                int(item.strip())
                for item in str(payload).split(",")
                if item.strip()
            ]
        except Exception as exc:
            report_settings_default_fallback(
                key=issue_key,
                message=message,
                details=f"{key}: {exc}",
            )
            self.reload()
            self._remove_key(key)
            self._save_current()
            return []

    def _set_validated(self, key: str, value: Any) -> None:
        spec = self.registry.get(key)
        if spec is None:
            raise KeyError(f"Unknown codegen local-state key: {key}")
        set_nested(self._settings._data, key, spec.validate(value))

    def _set_or_remove(self, key: str, value) -> None:
        if value in (None, ""):
            self._remove_key(key)
            return
        set_nested(self._settings._data, key, value)

    def _prune_deprecated_state(self, payload: dict[str, Any]) -> bool:
        changed = False
        local_state = payload.get("local_state")
        if not isinstance(local_state, dict):
            return False
        codegen = local_state.get("codegen")
        if not isinstance(codegen, dict):
            return False
        for removed_key in ("chat_tuning", "chat_session"):
            if removed_key in codegen:
                codegen.pop(removed_key, None)
                changed = True
        widget = codegen.get("widget")
        if isinstance(widget, dict) and "right_tab_index" in widget:
            widget.pop("right_tab_index", None)
            changed = True
            if not widget:
                codegen.pop("widget", None)
        if not codegen:
            local_state.pop("codegen", None)
        if not local_state:
            payload.pop("local_state", None)
        return changed

    def _remove_key(self, dotted_key: str) -> None:
        parts = dotted_key.split(".")
        current = self._settings._data
        parents: list[tuple[dict, str]] = []
        for part in parts[:-1]:
            next_value = current.get(part)
            if not isinstance(next_value, dict):
                return
            parents.append((current, part))
            current = next_value
        current.pop(parts[-1], None)
        for parent, part in reversed(parents):
            child = parent.get(part)
            if isinstance(child, dict) and not child:
                parent.pop(part, None)

    def _save_current(self) -> None:
        self._safe_save_raw(self._settings._data)

    def _safe_save_raw(self, payload: dict) -> None:
        try:
            self.store.save(payload)
        except Exception:
            logger.exception(
                "Failed to save codegen local state path=%s",
                self.store_path,
            )


def _encode_bytes(value: bytes | None) -> str | None:
    if value in (None, b""):
        return None
    try:
        raw = bytes(value)
    except Exception:
        raw = value
    return base64.b64encode(raw).decode("ascii")


def _encode_columns(columns: Iterable[int]) -> str:
    normalized = sorted({int(column) for column in columns if int(column) >= 0})
    return ",".join(str(column) for column in normalized)


def _encode_int_list(values: Iterable[int]) -> str:
    return ",".join(str(int(value)) for value in values)
