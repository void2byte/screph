"""Codegen settings facade backed only by the central SettingsManager."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import Any

from utils.app_paths import get_runtime_file


@dataclass
class PathSettings:
    """Filesystem locations shown in the Codegen settings UI."""

    default_project_dir: str = os.fspath(
        get_runtime_file("automation_runtime", "project")
    )
    default_output_dir: str = os.fspath(
        get_runtime_file("automation_runtime", "project")
    )


_EDITOR_THEME_MODES = frozenset({"auto", "light", "dark", "high_contrast"})
_EDITOR_WORD_WRAP_MODES = frozenset(
    {"off", "on", "wordWrapColumn", "bounded"}
)
_EDITOR_RENDER_WHITESPACE_MODES = frozenset(
    {"none", "boundary", "selection", "trailing", "all"}
)
_CODEGEN_AGENT_BACKENDS = frozenset({"auto", "codex", "openhands"})


@dataclass
class EditorSettings:
    """User-facing settings for the mandatory embedded Monaco editor."""

    theme_mode: str = "auto"
    font_size: int = 13
    tab_size: int = 4
    insert_spaces: bool = True
    word_wrap: str = "off"
    minimap_enabled: bool = False
    render_whitespace: str = "selection"
    bracket_pair_colorization: bool = True

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if self.theme_mode not in _EDITOR_THEME_MODES:
            raise ValueError(
                f"Unsupported Codegen editor theme_mode: {self.theme_mode}"
            )
        _require_integer_range(self.font_size, 10, 32, "font_size")
        _require_integer_range(self.tab_size, 1, 8, "tab_size")
        _require_boolean(self.insert_spaces, "insert_spaces")
        if self.word_wrap not in _EDITOR_WORD_WRAP_MODES:
            raise ValueError(
                f"Unsupported Codegen editor word_wrap: {self.word_wrap}"
            )
        _require_boolean(self.minimap_enabled, "minimap_enabled")
        if self.render_whitespace not in _EDITOR_RENDER_WHITESPACE_MODES:
            raise ValueError(
                "Unsupported Codegen editor render_whitespace: "
                f"{self.render_whitespace}"
            )
        _require_boolean(
            self.bracket_pair_colorization,
            "bracket_pair_colorization",
        )


@dataclass
class OpenHandsRuntimeSettings:
    """Workspace isolation configuration for the single OpenHands backend."""

    workspace_mode: str = "local"
    remote_host: str = ""
    remote_working_dir: str = "/workspace"
    remote_api_key_secret_id: str = "codegen.openhands.remote_api_key"
    remote_read_timeout_s: int = 600

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if self.workspace_mode not in {"local", "remote_shared"}:
            raise ValueError(
                "Unsupported Codegen OpenHands workspace_mode: "
                f"{self.workspace_mode}"
            )
        _require_integer_range(
            self.remote_read_timeout_s,
            30,
            3600,
            "remote_read_timeout_s",
        )
        if not str(self.remote_api_key_secret_id or "").strip():
            raise ValueError(
                "Codegen OpenHands remote_api_key_secret_id is required."
            )
        if self.workspace_mode == "remote_shared":
            from .agent_core.openhands_workspace_runtime import (
                OpenHandsWorkspaceConfiguration,
            )

            OpenHandsWorkspaceConfiguration(
                mode=self.workspace_mode,
                remote_host=self.remote_host,
                remote_working_dir=self.remote_working_dir,
                remote_api_key_secret_id=self.remote_api_key_secret_id,
                remote_read_timeout_s=self.remote_read_timeout_s,
            )


@dataclass
class AgentSettings:
    backend: str = "auto"

    def validate(self) -> None:
        if self.backend not in _CODEGEN_AGENT_BACKENDS:
            raise ValueError(f"Unsupported Codegen agent backend: {self.backend}")


_CODEGEN_PROVIDER_FIELDS: tuple[tuple[str, str, type], ...] = (
    ("codegen.agent_backend", "agent.backend", str),
    ("codegen.project_dir", "paths.default_project_dir", str),
    ("codegen.output_dir", "paths.default_output_dir", str),
    ("codegen.editor.theme_mode", "editor.theme_mode", str),
    ("codegen.editor.font_size", "editor.font_size", int),
    ("codegen.editor.tab_size", "editor.tab_size", int),
    ("codegen.editor.insert_spaces", "editor.insert_spaces", bool),
    ("codegen.editor.word_wrap", "editor.word_wrap", str),
    ("codegen.editor.minimap_enabled", "editor.minimap_enabled", bool),
    (
        "codegen.editor.render_whitespace",
        "editor.render_whitespace",
        str,
    ),
    (
        "codegen.editor.bracket_pair_colorization",
        "editor.bracket_pair_colorization",
        bool,
    ),
    (
        "codegen.openhands.workspace_mode",
        "openhands.workspace_mode",
        str,
    ),
    ("codegen.openhands.remote_host", "openhands.remote_host", str),
    (
        "codegen.openhands.remote_working_dir",
        "openhands.remote_working_dir",
        str,
    ),
    (
        "codegen.openhands.remote_api_key_secret_id",
        "openhands.remote_api_key_secret_id",
        str,
    ),
    (
        "codegen.openhands.remote_read_timeout_s",
        "openhands.remote_read_timeout_s",
        int,
    ),
)


def _require_integer_range(
    value: Any,
    minimum: int,
    maximum: int,
    field_name: str,
) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(
            f"Codegen editor {field_name} must be an integer in "
            f"[{minimum}, {maximum}]."
        )


def _require_boolean(value: Any, field_name: str) -> None:
    if type(value) is not bool:
        raise ValueError(f"Codegen editor {field_name} must be a boolean.")


def _get_attr_path(root: Any, attr_path: str) -> Any:
    current = root
    for part in attr_path.split("."):
        current = getattr(current, part)
    return current


def _set_attr_path(root: Any, attr_path: str, value: Any) -> None:
    parts = attr_path.split(".")
    current = root
    for part in parts[:-1]:
        current = getattr(current, part)
    setattr(current, parts[-1], value)


class CodegenSettings:
    """Small typed view over the canonical Screph settings service."""

    def __init__(self, *, settings_manager: Any) -> None:
        if settings_manager is None:
            raise ValueError("CodegenSettings requires an injected settings_manager")
        self.settings_manager = settings_manager
        self.paths = PathSettings()
        self.editor = EditorSettings()
        self.agent = AgentSettings()
        self.openhands = OpenHandsRuntimeSettings()

    def load(self) -> bool:
        for key, attr_path, expected_type in _CODEGEN_PROVIDER_FIELDS:
            default = _get_attr_path(self, attr_path)
            value = self.settings_manager.get_setting(
                key,
                default,
                expected_type=expected_type,
            )
            _set_attr_path(self, attr_path, value)
        self.editor.validate()
        self.agent.validate()
        self.openhands.validate()
        return True

    def save(self) -> bool:
        self.editor.validate()
        self.agent.validate()
        self.openhands.validate()
        failed_keys: list[str] = []
        for key, value in self._provider_values():
            if self.settings_manager.set_setting(key, value) is False:
                failed_keys.append(key)
        if failed_keys:
            raise RuntimeError(
                "SettingsManager rejected Codegen keys: "
                + ", ".join(failed_keys)
            )
        return True

    def reset_defaults(self) -> None:
        self.paths = PathSettings()
        self.editor = EditorSettings()
        self.agent = AgentSettings()
        self.openhands = OpenHandsRuntimeSettings()

    def to_dict(self) -> dict[str, Any]:
        return {
            "paths": asdict(self.paths),
            "editor": asdict(self.editor),
            "agent": asdict(self.agent),
            "openhands": asdict(self.openhands),
        }

    def _provider_values(self) -> tuple[tuple[str, Any], ...]:
        return tuple(
            (key, _get_attr_path(self, attr_path))
            for key, attr_path, _expected_type in _CODEGEN_PROVIDER_FIELDS
        )


_settings_instance: CodegenSettings | None = None


def get_codegen_settings(*, settings_manager: Any) -> CodegenSettings:
    """Return the process facade bound to the injected central manager."""

    global _settings_instance
    if (
        _settings_instance is None
        or _settings_instance.settings_manager is not settings_manager
    ):
        _settings_instance = CodegenSettings(settings_manager=settings_manager)
        _settings_instance.load()
    return _settings_instance


def save_codegen_settings(*, settings_manager: Any) -> bool:
    """Persist the active facade through the injected central manager."""

    settings = get_codegen_settings(settings_manager=settings_manager)
    return settings.save()
