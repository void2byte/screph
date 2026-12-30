"""Schema provider for selector-facing user settings."""

from __future__ import annotations

import os
from pathlib import Path
from copy import deepcopy
from typing import Any

from packaging.version import InvalidVersion, Version

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)
from utils.app_paths import get_runtime_file
from screen_selector.geometry_change_settings import GEOMETRY_CHANGE_DEFAULTS
from screen_selector.autosave_settings import default_selector_autosave_path, valid_autosave_path
from screen_selector.selector.application.dataset_area_policy import (
    DEFAULT_DATASET_RELATION_PREFER_MODEL,
    DEFAULT_DATASET_RELATION_WARNING_SUPPRESSED,
)
from screen_selector.cursor_guides import (
    CURSOR_GUIDES_CURSOR_MODES,
    CURSOR_GUIDES_CURSOR_MODE_SETTING_KEY,
    DEFAULT_CURSOR_GUIDES_CURSOR_MODE,
)
from screen_selector.microphone_prewarm import (
    DEFAULT_MICROPHONE_PREWARM_MODE,
    MICROPHONE_PREWARM_MODES,
    MICROPHONE_PREWARM_SETTING_KEY,
)
from screen_selector.voice_annotation_settings import (
    DEFAULT_VOICE_ANNOTATION_AUTOSTART_ENABLED,
)
from screen_selector.selector.application.save_profile_service import (
    DEFAULT_PROJECT_PYTHON_VERSION,
    PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS,
)
from screen_selector.project_consumer_policy import PROJECT_CONSUMER_IDS
from screen_selector.selector.domain.magnifier_zoom import (
    MAGNIFIER_ENABLED_DEFAULT,
    MAGNIFIER_RELATIVE_ZOOM_DEFAULT,
    MAGNIFIER_RELATIVE_ZOOM_MAXIMUM,
    MAGNIFIER_RELATIVE_ZOOM_MINIMUM,
    MAGNIFIER_STATIC_ZOOM_DEFAULT,
    MAGNIFIER_STATIC_ZOOM_ENABLED_DEFAULT,
    MAGNIFIER_STATIC_ZOOM_MAXIMUM,
    MAGNIFIER_STATIC_ZOOM_MINIMUM,
)

GRAPH_DETAIL_DEFAULTS = {
    "thumbnails": False,
    "description": False,
    "coordinates": False,
    "entity_type": False,
}

SELECTOR_USER_DEFAULTS: dict[str, Any] = {
    "selector": {
        "app_mode": "general",
        "graph_details": dict(GRAPH_DETAIL_DEFAULTS),
        "canvas": {
            "cursor_hints_enabled": True,
            "cv_settings_shown": False,
        },
        "geometry_change": dict(GEOMETRY_CHANGE_DEFAULTS),
    },
    "hotkeys": {
        "start_selection": "Ctrl+Alt+S",
        "minimize_dialog": "S",
    },
    "selection": {
        "voice_annotation_autostart_enabled": (
            DEFAULT_VOICE_ANNOTATION_AUTOSTART_ENABLED
        ),
        "voice_microphone_prewarm_mode": DEFAULT_MICROPHONE_PREWARM_MODE,
        "min_width": 1,
        "min_height": 1,
        "link_min_sizes": True,
        "darkening_factor": 0.5,
        "geometry": {
            "vertex_handle_size": 8,
            "path_hit_width": 3.0,
            "close_snap_radius": 12.0,
            "magnetic_lasso_width": 18,
            "magnetic_lasso_contrast": 20,
            "magnetic_lasso_frequency": 57,
            "cursor_guides_enabled": True,
            "cursor_guides_cursor_mode": DEFAULT_CURSOR_GUIDES_CURSOR_MODE,
            "cursor_guides_horizontal": True,
            "cursor_guides_vertical": True,
            "cursor_guides_color": "#00C2FF",
            "cursor_guides_width": 1.0,
            "cursor_guides_opacity_percent": 65,
            "cursor_guides_dashed": True,
            "auto_pan_enabled": True,
            "auto_pan_speed_percent": 100,
        },
        "style": {
            "fixed_thickness": True,
            "reveal_on_hover": True,
            "default_width": 1.0,
            "selected_width": 2.0,
            "highlight_width": 2.0,
            "edge_width": 1.5,
            "dash_len_ratio": 3.0,
            "dash_gap_ratio": 2.0,
            "default_color": "#000000",
            "selected_color": "#FF0000",
            "highlight_color": "#00FF00",
            "edge_color": "#FFD700",
            "edge_routing": "orthogonal",
            "edge_parallel_offset": 8.0,
            "edge_min_length": 14.0,
            "edge_endpoint_offset": 6.0,
            "edge_bend_offset": 10.0,
            "edge_smoothness": 0.65,
            "edge_repulsion_distance": 18.0,
            "edge_repulsion_strength": 10.0,
            "edge_repulsion_smoothing": 0.25,
            "edge_bend_stability": True,
        },
        "edges": {
            "focus_mode": False,
            "dataset_relation_warning_suppressed": DEFAULT_DATASET_RELATION_WARNING_SUPPRESSED,
            "dataset_relation_prefer_model": DEFAULT_DATASET_RELATION_PREFER_MODEL,
        },
        "selection_area": {
            "default_workspace_width": 1280,
            "default_workspace_height": 720,
        },
    },
    "magnifier": {
        "enabled": MAGNIFIER_ENABLED_DEFAULT,
        "relative_zoom": MAGNIFIER_RELATIVE_ZOOM_DEFAULT,
        "static_zoom_enabled": MAGNIFIER_STATIC_ZOOM_ENABLED_DEFAULT,
        "static_zoom_factor": MAGNIFIER_STATIC_ZOOM_DEFAULT,
    },
    "notifications": {
        "show_on_startup": True,
        "show_on_capture": True,
        "show_on_save": True,
    },
    "files": {
        "initial_save_dir": "",
        "add_timestamp": True,
        "timestamp_format": "%Y%m%d_%H%M%S",
        "image_format": "png",
        "jpg_quality": 90,
        "png_compression": 6,
        "create_subdirs_by_date": False,
    },
    "ui": {
        "highlight_color": "#FF0000",
        "selection_border_width": 2,
        "auto_save_path": default_selector_autosave_path(),
        "remember_last_save_location": True,
        "tooltips_enabled": True,
        "tooltip_show_delay_ms": 1000,
        "tooltip_max_width_px": 380,
        "tooltip_spoiler_enabled": True,
    },
}

SAVE_PROFILE_DEFAULTS: dict[str, Any] = {
    "project_target_by_mode": {
        "general": "screph_cv",
        "gui_automation": "screph_automate",
        "industrial": "screph_cv",
        "uav": "screph_cv",
        "ground_robotics": "screph_cv",
    },
    "code_tool_mode": "codegen",
    "open_code_tool_after_save": False,
    "auto_start_code_agent": True,
    "save_scope": "current_project",
    "feature_output_profile": {
        "mode": "full",
        "coordinate_space": "screenshot_raw_px",
        "include_color_formats": ["rgb", "hex", "hsv"],
        "include_assets": True,
        "include_summary": True,
        "include_owner_links": True,
        "include_debug": False,
    },
    "result_project": {
        "agent_documents": {
            "enabled": False,
            "use_for_agent_handoff": True,
            "detail_level": "balanced",
            "archive_referenced_json": True,
            "include_geometry": True,
            "include_relations": True,
            "include_visual_resource_catalog": True,
            "include_cv_summaries": True,
            "include_capture_context": False,
            "include_ui_state": False,
            "include_diagnostics": False,
            "include_empty_sections": False,
            "pretty_print": False,
            "max_entities_per_section": 500,
            "max_text_chars": 4000,
        },
        "python_environment": {
            "enabled": True,
            "manager": "auto",
            "python_version": DEFAULT_PROJECT_PYTHON_VERSION,
            "missing_component_action": "ask",
            "dependency_versions": dict(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS),
            "create_pyproject": True,
            "create_requirements": True,
            "sync_dependencies": True,
            "allow_network": True,
            "include_target_dependencies": True,
            "include_ml_dependencies": False,
            "setup_timeout_seconds": 900,
        },
    },
}


_CHOICES: dict[str, tuple[Any, ...]] = {
    "selector.app_mode": (
        "general",
        "gui_automation",
        "industrial",
        "uav",
        "ground_robotics",
    ),
    "files.image_format": ("png", "jpg"),
    CURSOR_GUIDES_CURSOR_MODE_SETTING_KEY: CURSOR_GUIDES_CURSOR_MODES,
    MICROPHONE_PREWARM_SETTING_KEY: MICROPHONE_PREWARM_MODES,
}


# Storage preserves known incompatible preferences. New delivery is gated by
# the consumer policy rather than silently resetting the whole save profile.
_SAVE_PROFILE_TARGETS_BY_MODE = {
    mode: PROJECT_CONSUMER_IDS for mode in SAVE_PROFILE_DEFAULTS["project_target_by_mode"]
}
_SAVE_PROFILE_SCOPES = {"current_project", "subproject", "ask_each_time"}
_SAVE_PROFILE_OUTPUT_MODES = {"compact", "full", "automation", "llm", "debug"}
_SAVE_PROFILE_COORDINATE_SPACES = {
    "screenshot",
    "screenshot_raw_px",
    "canvas",
    "canvas_logical_px",
    "screen",
    "screen_physical_px",
    "screen_logical_px",
    "window",
    "window_logical_px",
    "window_client_logical_px",
}
_SAVE_PROFILE_COLOR_FORMATS = {"rgb", "hex", "hsv"}
_SAVE_PROFILE_FEATURE_BOOL_KEYS = {
    "include_assets",
    "include_summary",
    "include_owner_links",
    "include_debug",
}
_SAVE_PROFILE_AGENT_DOCUMENT_DETAIL_LEVELS = {"compact", "balanced", "audit"}
_SAVE_PROFILE_AGENT_DOCUMENT_BOOL_KEYS = {
    "enabled",
    "use_for_agent_handoff",
    "archive_referenced_json",
    "include_geometry",
    "include_relations",
    "include_visual_resource_catalog",
    "include_cv_summaries",
    "include_capture_context",
    "include_ui_state",
    "include_diagnostics",
    "include_empty_sections",
    "pretty_print",
}
_SAVE_PROFILE_PYTHON_ENVIRONMENT_MANAGERS = {"auto", "uv", "venv"}
_SAVE_PROFILE_PYTHON_ENVIRONMENT_MISSING_ACTIONS = {"ask", "install", "fail"}
_SAVE_PROFILE_PYTHON_ENVIRONMENT_BOOL_KEYS = {
    "enabled",
    "create_pyproject",
    "create_requirements",
    "sync_dependencies",
    "allow_network",
    "include_target_dependencies",
    "include_ml_dependencies",
}


def _between(minimum: float, maximum: float):
    def _validate(value) -> bool:
        numeric = float(value)
        return minimum <= numeric <= maximum

    return _validate


def _minimum(minimum: int):
    def _validate(value) -> bool:
        return int(value) >= minimum

    return _validate


def _hex_color(value: str) -> bool:
    text = str(value or "").strip()
    if len(text) != 7 or not text.startswith("#"):
        return False
    return all(char in "0123456789abcdefABCDEF" for char in text[1:])


def _copy_save_profile_defaults() -> dict[str, Any]:
    return deepcopy(SAVE_PROFILE_DEFAULTS)


def _valid_optional_str_choice(
    payload: dict[str, Any],
    key: str,
    choices: set[str],
) -> bool:
    if key not in payload:
        return True
    value = str(payload.get(key) or "").strip().lower()
    return bool(value and value in choices)


def _valid_optional_bool(payload: dict[str, Any], key: str) -> bool:
    return key not in payload or isinstance(payload.get(key), bool)


def _valid_color_formats(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return False
    if not items:
        return False
    return all(
        str(item or "").strip().lower() in _SAVE_PROFILE_COLOR_FORMATS for item in items
    )


def _valid_save_profile_payload(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    if {
        "agent_document_profile",
        "project_python_environment_profile",
    }.intersection(value):
        return False
    targets = value.get("project_target_by_mode")
    if not isinstance(targets, dict):
        return False
    if set(targets) != set(_SAVE_PROFILE_TARGETS_BY_MODE):
        return False
    if any(
        str(targets.get(mode) or "").strip() not in _SAVE_PROFILE_TARGETS_BY_MODE[mode]
        for mode in _SAVE_PROFILE_TARGETS_BY_MODE
    ):
        return False
    if not _valid_optional_str_choice(value, "save_scope", _SAVE_PROFILE_SCOPES):
        return False
    if "code_tool_mode" in value and not str(value.get("code_tool_mode") or "").strip():
        return False
    if not _valid_optional_bool(value, "open_code_tool_after_save"):
        return False
    if not _valid_optional_bool(value, "auto_start_code_agent"):
        return False

    feature = value.get("feature_output_profile", {})
    if feature is not None and not isinstance(feature, dict):
        return False
    feature = feature or {}
    if not _valid_optional_str_choice(feature, "mode", _SAVE_PROFILE_OUTPUT_MODES):
        return False
    if not _valid_optional_str_choice(
        feature, "coordinate_space", _SAVE_PROFILE_COORDINATE_SPACES
    ):
        return False
    if not _valid_color_formats(feature.get("include_color_formats")):
        return False
    if not all(
        _valid_optional_bool(feature, key) for key in _SAVE_PROFILE_FEATURE_BOOL_KEYS
    ):
        return False

    result_project = value.get("result_project", {})
    if result_project is not None and not isinstance(result_project, dict):
        return False
    result_project = result_project or {}
    agent_documents = result_project.get("agent_documents", {})
    if agent_documents is not None and not isinstance(agent_documents, dict):
        return False
    agent_documents = agent_documents or {}
    if not _valid_optional_str_choice(
        agent_documents,
        "detail_level",
        _SAVE_PROFILE_AGENT_DOCUMENT_DETAIL_LEVELS,
    ):
        return False
    if not all(
        _valid_optional_bool(agent_documents, key)
        for key in _SAVE_PROFILE_AGENT_DOCUMENT_BOOL_KEYS
    ):
        return False
    max_entities = agent_documents.get("max_entities_per_section", 500)
    max_text = agent_documents.get("max_text_chars", 4000)
    if not (
        isinstance(max_entities, int)
        and not isinstance(max_entities, bool)
        and 1 <= max_entities <= 10_000
        and isinstance(max_text, int)
        and not isinstance(max_text, bool)
        and 128 <= max_text <= 65_536
    ):
        return False

    python_environment = result_project.get("python_environment", {})
    if python_environment is not None and not isinstance(python_environment, dict):
        return False
    python_environment = python_environment or {}
    if not _valid_optional_str_choice(
        python_environment,
        "manager",
        _SAVE_PROFILE_PYTHON_ENVIRONMENT_MANAGERS,
    ):
        return False
    if not _valid_optional_str_choice(
        python_environment,
        "missing_component_action",
        _SAVE_PROFILE_PYTHON_ENVIRONMENT_MISSING_ACTIONS,
    ):
        return False
    if not all(
        _valid_optional_bool(python_environment, key)
        for key in _SAVE_PROFILE_PYTHON_ENVIRONMENT_BOOL_KEYS
    ):
        return False
    python_version = python_environment.get(
        "python_version", DEFAULT_PROJECT_PYTHON_VERSION
    )
    if not _valid_exact_python_version(python_version):
        return False
    dependency_versions = python_environment.get(
        "dependency_versions", PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS
    )
    if not _valid_dependency_versions(dependency_versions):
        return False
    setup_timeout = python_environment.get("setup_timeout_seconds", 900)
    return (
        isinstance(setup_timeout, int)
        and not isinstance(setup_timeout, bool)
        and 30 <= setup_timeout <= 3600
    )


def _valid_exact_python_version(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        version = Version(value.strip())
    except InvalidVersion:
        return False
    return bool(
        len(version.release) == 3
        and not version.epoch
        and version.pre is None
        and version.post is None
        and version.dev is None
        and version.local is None
    )


def _valid_dependency_versions(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    if set(value) - set(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS):
        return False
    for version in value.values():
        if not isinstance(version, str) or not version.strip():
            return False
        try:
            Version(version.strip())
        except InvalidVersion:
            return False
    return True


_VALIDATORS = {
    "ui.auto_save_path": valid_autosave_path,
    "files.initial_save_dir": lambda value: not value or Path(value).is_absolute(),
    "selection.min_width": _minimum(1),
    "selection.min_height": _minimum(1),
    "selection.darkening_factor": _between(0.0, 1.0),
    "selection.geometry.vertex_handle_size": _minimum(1),
    "selection.geometry.path_hit_width": _minimum(0),
    "selection.geometry.close_snap_radius": _minimum(0),
    "selection.geometry.magnetic_lasso_width": _between(1, 256),
    "selection.geometry.magnetic_lasso_contrast": _between(1, 100),
    "selection.geometry.magnetic_lasso_frequency": _between(0, 100),
    "selection.geometry.cursor_guides_color": _hex_color,
    "selection.geometry.cursor_guides_width": _between(0.5, 10.0),
    "selection.geometry.cursor_guides_opacity_percent": _between(0, 100),
    "selection.geometry.auto_pan_speed_percent": _between(25, 300),
    "selection.selection_area.default_workspace_width": _minimum(1),
    "selection.selection_area.default_workspace_height": _minimum(1),
    "selection.style.default_width": _minimum(0),
    "selection.style.selected_width": _minimum(0),
    "selection.style.highlight_width": _minimum(0),
    "selection.style.edge_width": _minimum(0),
    "selection.style.default_color": _hex_color,
    "selection.style.selected_color": _hex_color,
    "selection.style.highlight_color": _hex_color,
    "selection.style.edge_color": _hex_color,
    "ui.highlight_color": _hex_color,
    "ui.selection_border_width": _between(1, 10),
    "ui.tooltip_show_delay_ms": _minimum(0),
    "ui.tooltip_max_width_px": _minimum(120),
    "magnifier.relative_zoom": _between(
        MAGNIFIER_RELATIVE_ZOOM_MINIMUM,
        MAGNIFIER_RELATIVE_ZOOM_MAXIMUM,
    ),
    "magnifier.static_zoom_factor": _between(
        MAGNIFIER_STATIC_ZOOM_MINIMUM,
        MAGNIFIER_STATIC_ZOOM_MAXIMUM,
    ),
    "files.jpg_quality": _between(1, 100),
    "files.png_compression": _between(0, 9),
}


def _spec(key: str, default: Any) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=type(default),
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=SettingsScope.USER,
        owner="screen_selector",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=f"Selector setting {key}.",
    )


def iter_screen_selector_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = [SettingSpec(
        key="program.contexts", value_type=dict, default_factory=dict,
        validator=lambda value: isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()),
        scope=SettingsScope.USER, owner="screen_selector",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description="Opaque installed plugin contexts by execution domain; unavailable identities are retained.",
    )]
    for key, default in _flatten_defaults(SELECTOR_USER_DEFAULTS):
        specs.append(_spec(key, default))
    specs.append(
        SettingSpec(
            key="save_profile",
            value_type=dict,
            default_factory=_copy_save_profile_defaults,
            validator=_valid_save_profile_payload,
            scope=SettingsScope.USER,
            owner="screen_selector",
            fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
            description="Selector save/export dialog profile.",
        )
    )
    return tuple(specs)


def get_screen_selector_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="screen_selector",
        specs=iter_screen_selector_specs(),
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
