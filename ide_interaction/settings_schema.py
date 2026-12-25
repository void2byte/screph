"""Schema provider for IDE interaction and code-tool settings."""

from __future__ import annotations

import os
from typing import Any

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)
from utils.app_paths import get_runtime_file
from ide_interaction.agent_handoff_v2.targets import selection_target_ids
from ide_interaction.agent_handoff_v2.project_file_policy import normalize_project_file_policy


_PROJECT_DIR = os.fspath(get_runtime_file("automation_runtime", "project"))

IDE_INTERACTION_USER_DEFAULTS: dict[str, Any] = {
    "ide": {
        "selected_ide": "trae",
        "send_to_ide_enabled": False,
    },
    "code": {
        "mode": "pearai",
    },
    "agent_handoff": {
        "project_file_policy": {"copy_categories": []},
        "ask_project_file_policy": True,
        "default_projection_strategy": "indexed_bundle",
        "retention_settled_age_days": 30,
        "retention_max_deliveries_per_workspace": 100,
        "retention_max_workspace_mib": 1024,
        "retention_generation_age_days": 30,
        "retention_max_generations_per_project": 20,
        "retention_background_enabled": True,
    },
    "pearai": {
        "enabled": True,
        "executable_path": "",
        "workspace": _PROJECT_DIR,
        "extra_args": "",
        "bridge_extension_consent": "",
    },
    "codex_vscode": {
        "enabled": True,
        "executable_path": "",
        "workspace": _PROJECT_DIR,
        "extra_args": "",
        "bridge_extension_consent": "",
        "readiness_strategy": "fixed_delay",
        "readiness_fixed_delay_ms": 5000,
    },
    "codegen": {
        "industrial_manifest": "",
        "enabled": True,
        "agent_backend": "auto",
        "project_dir": _PROJECT_DIR,
        "output_dir": _PROJECT_DIR,
        "editor": {
            "theme_mode": "auto",
            "font_size": 13,
            "tab_size": 4,
            "insert_spaces": True,
            "word_wrap": "off",
            "minimap_enabled": False,
            "render_whitespace": "selection",
            "bracket_pair_colorization": True,
        },
        "openhands": {
            "workspace_mode": "local",
            "remote_host": "",
            "remote_working_dir": "/workspace",
            "remote_api_key_secret_id": "codegen.openhands.remote_api_key",
            "remote_read_timeout_s": 600,
        },
    },
    "window_commander": {
        "enabled": True,
        "char_delay": 10,
        "message_timeout_ms": 250,
        "operation_timeout_s": 30,
        "default_delay": 3,
        "clear_after_send": False,
        "click_duration": 100,
    },
    "trae": {
        "enabled": True,
    },
    "codex_cli": {"enabled": True, "model": ""},
    "generic_manual": {
        "enabled": True,
    },
}


_CHOICES: dict[str, tuple[Any, ...]] = {
    "ide.selected_ide": selection_target_ids(),
    "agent_handoff.default_projection_strategy": (
        "minimal_contract",
        "indexed_bundle",
        "contextual_resources",
    ),
    "pearai.bridge_extension_consent": ("", "accepted", "declined"),
    "codex_vscode.bridge_extension_consent": ("", "accepted", "declined"),
    "codex_vscode.readiness_strategy": (
        "fixed_delay",
    ),
    "codegen.editor.theme_mode": (
        "auto",
        "light",
        "dark",
        "high_contrast",
    ),
    "codegen.editor.word_wrap": (
        "off",
        "on",
        "wordWrapColumn",
        "bounded",
    ),
    "codegen.editor.render_whitespace": (
        "none",
        "boundary",
        "selection",
        "trailing",
        "all",
    ),
    "codegen.agent_backend": ("auto", "codex", "openhands"),
    "codegen.openhands.workspace_mode": (
        "local",
        "remote_shared",
    ),
}


def _non_empty_text(value: str) -> bool:
    return bool(str(value or "").strip())


def _valid_project_file_policy(value: dict) -> bool:
    try:
        normalize_project_file_policy(value)
        return True
    except ValueError:
        return False


def _range_validator(minimum: int, maximum: int):
    def _validate(value: int) -> bool:
        return minimum <= int(value) <= maximum

    return _validate


_VALIDATORS = {
    "agent_handoff.project_file_policy": _valid_project_file_policy,
    "codex_cli.model": lambda value: len(value) <= 512 and all(c.isalnum() or c in "-_.:/@+" for c in value),
    "code.mode": _non_empty_text,
    "codegen.project_dir": _non_empty_text,
    "codegen.output_dir": _non_empty_text,
    "codegen.editor.font_size": _range_validator(10, 32),
    "codegen.editor.tab_size": _range_validator(1, 8),
    "codegen.openhands.remote_working_dir": _non_empty_text,
    "codegen.openhands.remote_api_key_secret_id": _non_empty_text,
    "codegen.openhands.remote_read_timeout_s": _range_validator(30, 3600),
    "window_commander.char_delay": _range_validator(0, 100),
    "window_commander.message_timeout_ms": _range_validator(50, 2000),
    "window_commander.operation_timeout_s": _range_validator(1, 120),
    "window_commander.default_delay": _range_validator(1, 10),
    "window_commander.click_duration": _range_validator(0, 500),
    "codex_vscode.readiness_fixed_delay_ms": _range_validator(0, 60000),
    "agent_handoff.retention_settled_age_days": _range_validator(1, 3650),
    "agent_handoff.retention_max_deliveries_per_workspace": _range_validator(
        1,
        10_000,
    ),
    "agent_handoff.retention_max_workspace_mib": _range_validator(
        16,
        102_400,
    ),
    "agent_handoff.retention_generation_age_days": _range_validator(1, 3650),
    "agent_handoff.retention_max_generations_per_project": _range_validator(
        1,
        10_000,
    ),
}


def iter_ide_interaction_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(IDE_INTERACTION_USER_DEFAULTS):
        specs.append(_spec(key, default))
    return tuple(specs)


def get_ide_interaction_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="ide_interaction",
        specs=iter_ide_interaction_specs(),
    )


def _spec(key: str, default: Any) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=type(default),
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=SettingsScope.USER,
        owner="ide_interaction",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=f"IDE interaction setting {key}.",
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict) and dotted != "agent_handoff.project_file_policy":
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
