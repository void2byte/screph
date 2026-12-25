"""Schema provider for codegen local UI state."""

from __future__ import annotations

from typing import Any

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)


def _optional_spec(
    key: str,
    value_type: type,
    *,
    default: Any = None,
    validator=None,
    description: str = "",
) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=(value_type, type(None)),
        default=default,
        validator=validator,
        scope=SettingsScope.LOCAL_STATE,
        owner="codegen_local_state",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=description,
    )


def _non_negative(value: int | None) -> bool:
    return value is None or int(value) >= 0


def _sort_order(value: int | None) -> bool:
    return value is None or int(value) in (0, 1)


def iter_codegen_local_state_specs() -> tuple[SettingSpec, ...]:
    return (
        _optional_spec(
            "local_state.codegen.widget.main_splitter_state",
            str,
            description="Base64-encoded codegen main splitter state.",
        ),
        _optional_spec(
            "local_state.codegen.widget.main_splitter_sizes",
            str,
            default="",
            description="Comma-separated codegen main splitter sizes.",
        ),
        _optional_spec(
            "local_state.codegen.widget.runtime_console_height",
            int,
            default=0,
            validator=_non_negative,
            description="Saved height of the Codegen runtime console dock.",
        ),
        _optional_spec(
            "local_state.codegen.widget.runtime_console_visible",
            bool,
            default=True,
            description="Whether the Codegen runtime console dock is visible.",
        ),
        _optional_spec(
            "local_state.codegen.logging.environment",
            str,
            default="dev",
            description="Selected codegen logging environment preview mode.",
        ),
        _optional_spec(
            "local_state.codegen.logging.level",
            str,
            default="INFO",
            description="Selected codegen logging preview level.",
        ),
        _optional_spec(
            "local_state.codegen.logging.path",
            str,
            default="",
            description="Custom codegen log directory path.",
        ),
        _optional_spec(
            "local_state.codegen.logging.max_bytes",
            int,
            default=700_000,
            validator=_non_negative,
            description="Codegen logging max bytes UI value.",
        ),
        _optional_spec(
            "local_state.codegen.logging.backup_count",
            int,
            default=3,
            validator=_non_negative,
            description="Codegen logging backup count UI value.",
        ),
        _optional_spec(
            "local_state.codegen.logging.tail_chars",
            int,
            default=12_000,
            validator=_non_negative,
            description="Codegen log preview tail character count.",
        ),
        _optional_spec(
            "local_state.codegen.logging.preview_filter",
            str,
            default="",
            description="Codegen log preview filter text.",
        ),
        _optional_spec(
            "local_state.codegen.file_explorer.header_state",
            str,
            description="Base64-encoded codegen file explorer header state.",
        ),
        _optional_spec(
            "local_state.codegen.file_explorer.hidden_columns",
            str,
            default="",
            description="Comma-separated hidden file explorer columns.",
        ),
        _optional_spec(
            "local_state.codegen.file_explorer.sort_column",
            int,
            default=0,
            validator=_non_negative,
            description="Saved sort column for the codegen file explorer.",
        ),
        _optional_spec(
            "local_state.codegen.file_explorer.sort_order",
            int,
            default=0,
            validator=_sort_order,
            description="Saved sort order for the codegen file explorer.",
        ),
    )


def get_codegen_local_state_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="codegen_local_state",
        specs=iter_codegen_local_state_specs(),
    )
