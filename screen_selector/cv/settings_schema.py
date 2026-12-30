"""Schema provider for CV and model settings."""

from __future__ import annotations

from copy import deepcopy
from functools import partial
from typing import Any

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)
from screen_selector.cv.app_mode import SELECTABLE_APP_MODES
from screen_selector.cv.panel.layout_state import PANEL_LAYOUT_KEY, valid_panel_layout
from vision.recognition_options import REUSE_DEFAULTS, is_valid_reuse_value
from vision.model_settings_defaults import (
    OMNIPARSER_SETTINGS_DEFAULTS,
    SAM_SETTINGS_DEFAULTS,
    YOLO_SETTINGS_DEFAULTS,
)
from vision.auto_tune.config import (
    CV_VLM_DEFAULT_TIMEOUT_MINUTES,
    CV_VLM_MAX_TIMEOUT_MINUTES,
    CV_VLM_MIN_TIMEOUT_MINUTES,
)


CV_USER_DEFAULTS: dict[str, Any] = {
    "cv": {
        "app_mode": "general",
        "agent": {
            "quick_project_context": False,
        },
        "panel": {
            "auto_recalculate_result": True,
            "auto_compute_cost": True,
            "save_params_history": False,
            "confirm_factory_reset": True,
            "confirm_method_replacement": True,
            "preview_max_size": 300,
            "show_metrics": True,
            "show_llm_debug_panel": True,
            "geometry_commit_policy": "prompt",
            "stale_result_policy": "keep_marked",
        },
        "results": {
            "save_data": True,
        },
        "industrial": {
            "allow_side_effect_steps": False,
            "default_units": "px",
            "require_review_before_export": True,
            "trace_level": "summary",
        },
        "uav": {
            "allow_side_effect_steps": False,
            "default_frame_sampling_fps": 2.0,
            "default_source_kind": "image_file",
            "geo_policy": "require_explicit_geo_transform",
            "max_video_decode_seconds": 120,
            "model_runtime_policy": "local_required",
            "require_review_before_export": True,
            "trace_level": "summary",
        },
        "ground_robotics": {
            "allow_external_readonly_adapters": False,
            "allow_side_effect_steps": False,
            "default_source_kind": "sensor_bundle",
            "max_sensor_sync_delta_ms": 50,
            "max_transform_age_ms": 250,
            "model_runtime_policy": "local_required",
            "require_review_before_export": True,
            "trace_level": "summary",
        },
        "overlay": {
            "default_alpha": 128,
            "default_color": {
                "r": 0,
                "g": 255,
                "b": 0,
            },
        },
        "ocr": {
            "tesseract_path": "",
            "language": "eng",
            "save_images": False,
            # RapidOCR execution on this machine; part of the model identity.
            "neural": {
                "threads": 2,
                "device": "auto",
            },
            # Client role: recognize on another PC of the same LAN (ADR-042).
            "remote": {
                "enabled": False,
                "host": "",
                "port": 47631,
                "fallback": "local",
            },
            # Server role of this PC (ADR-042, ADR-044). Its shared key lives in secure storage.
            "server": {
                "bind_address": "",
                "port": 47631,
                "allowed_clients": "",
                # Markup projects served to clients: "name=path; name=path".
                "projects": "",
                "autostart": False,
                **REUSE_DEFAULTS,
            },
        },
        "prompts": {
            "system": None,
            "algorithm_selector": None,
            "combined": None,
            "algorithm_contexts": None,
        },
        "point_prompt": {
            "enabled": False,
            "auto_method": True,
            "method_id": "Point-Region-Grow",
            "scope": "full_source",
        },
        "autotune": {
            "new_regions": {"enabled": False, "ask_prompt": True},
            "new_regions": {"enabled": False, "ask_prompt": True},
            "mode": "llm_only",
            "heuristics": {},
            "llm": {
                "enabled": True,
                "max_tokens": None,
                "temperature": None,
                "use_global_generation_params": False,
                "timeout": CV_VLM_DEFAULT_TIMEOUT_MINUTES,
                "cache_results": True,
                "retry_count": 0,
                "delegate_algorithm_selection": False,
                "algorithm_selection_confidence_threshold": 0.6,
                "custom_prompt": None,
                "include_full_image_context": False,
            },
            "analyze_histogram": True,
            "analyze_colors": True,
            "analyze_edges": True,
            "analyze_texture": False,
            "max_analysis_size": 512,
        }
    },
    "sam": deepcopy(SAM_SETTINGS_DEFAULTS),
    "yolo": deepcopy(YOLO_SETTINGS_DEFAULTS),
    "omniparser": deepcopy(OMNIPARSER_SETTINGS_DEFAULTS),
}


CV_LOCAL_STATE_DEFAULTS: dict[str, Any] = {
    "cv_panel": {
        "apply_to_full_image": False,
        "auto_apply_future_selection": False,
        "segment_geometry": None,
        "save_segments_mode": None,
        "per_segment_color": False,
        "control_values": {},
        "last_mode": None,
        "method_params": {},
        "layout": {},
        "pipeline": {
            "collapsed_steps": {},
            "last_spec": None,
            "user_presets": {},
            "last_preset": "",
            "step_settings_window": {},
        },
        "method_flow": {
            "authored_draft": None,
            "last_graph_spec": None,
            "active_tab": "linear",
            "has_local_edits": False,
            "workspace_width": 960,
            "workspace_height": 540,
            "snap_to_grid": False,
            "grid_size": 20,
            "show_minimap": True,
            "minimap_width": 220,
            "minimap_height": 150,
            "show_edge_labels": True,
            "show_runtime_badges": True,
            "show_validation_badges": True,
            "auto_layout_h_spacing": 280,
            "auto_layout_v_spacing": 180,
            "protect_required_nodes": True,
            "node_layout_defaults": {},
            "recent_node_types": [],
            "favorite_node_types": [],
            "recent_snippet_ids": [],
            "extract_contours_image_warning_suppressed": False,
        },
    },
    "model_assets": {
        "verification": {},
    },
}


_CHOICES: dict[str, tuple[Any, ...]] = {
    # Persisted preference validity is independent of installed plugin readiness.
    # Importing settings must not discover/validate every connected plugin tree.
    "cv.app_mode": tuple(mode.value for mode in SELECTABLE_APP_MODES),
    "cv.industrial.default_units": ("px", "mm"),
    "cv.industrial.trace_level": ("summary", "detailed"),
    "cv.uav.default_source_kind": (
        "image_file",
        "video_file",
        "frame_sequence",
        "capture_import",
    ),
    "cv.uav.geo_policy": ("require_explicit_geo_transform", "image_only"),
    "cv.uav.model_runtime_policy": ("local_required", "deterministic_only"),
    "cv.uav.trace_level": ("summary", "detailed"),
    "cv.ground_robotics.default_source_kind": (
        "sensor_bundle",
        "rosbag2",
        "mcap",
        "frame_sequence",
        "capture_import",
    ),
    "cv.ground_robotics.model_runtime_policy": (
        "local_required",
        "deterministic_only",
    ),
    "cv.ground_robotics.trace_level": ("summary", "detailed"),
    "cv.autotune.mode": ("llm_only", "heuristic"),
    # Mirrors vision.ocr_neural.DEVICES; only "auto" may resolve to the CPU.
    "cv.ocr.neural.device": ("auto", "cpu", "cuda", "directml"),
    "cv.ocr.remote.fallback": ("local", "error"),
    "cv.panel.geometry_commit_policy": ("prompt", "mark_stale", "refresh_current"),
    "cv.panel.stale_result_policy": ("keep_marked", "clear"),
    "cv_panel.method_flow.active_tab": ("linear", "advanced"),
}

_DESCRIPTIONS: dict[str, str] = {
    "cv.agent.quick_project_context": "Include bounded descriptions of other project regions in the next quick image request; useful same-project CV history remains available by default.",
    "cv.panel.confirm_method_replacement": (
        "Ask before replacing the selected processing step; read on each replacement."
    ),
    PANEL_LAYOUT_KEY: "Local CV panel section, stage size, splitter and arrangement state.",
    "cv.panel.auto_compute_cost": (
        "Gate automatic ROI calculations by estimated CPU/memory cost and session timings."
    ),
    "cv.app_mode": (
        "Selectable CV app mode. ground_robotics is intentionally deferred "
        "and will be exposed later through the app-mode entrypoints."
    ),
    "cv.panel.geometry_commit_policy": (
        "Policy applied once when a draft Selector geometry edit is finished; "
        "prompt follows selector.geometry_change (configured actions, optional confirmation)."
    ),
    "cv.ocr.neural.threads": (
        "CPU threads of the RapidOCR model on this machine (1..64). Applied to the "
        "next recognition; an OCR model bound to an application keeps its value until that application closes."
    ),
    "cv.ocr.remote.enabled": (
        "Send RapidOCR images to the recognition server of another PC in the local "
        "network instead of recognizing on this computer."
    ),
    "cv.ocr.remote.host": (
        "IPv4 address of the recognition server in the local network, or its host name "
        "(resolved to a private IPv4 address on each connection)."
    ),
    "cv.ocr.remote.port": "TCP port of the recognition server (1024..65535).",
    "cv.ocr.remote.fallback": (
        "When the recognition server cannot answer: local recognizes on this computer "
        "with a warning, error fails the recognition."
    ),
    "cv.ocr.server.bind_address": (
        "IPv4 address of this computer on which its recognition server listens. "
        "Only the user changes it."
    ),
    "cv.ocr.server.port": "TCP port of this computer's recognition server (1024..65535).",
    "cv.ocr.server.allowed_clients": (
        "Comma-separated IPv4 addresses of the PCs allowed to use this computer's "
        "recognition server, or private networks a.b.c.d/nn no wider than /12 "
        "(virtual machines; the server also listens on this computer's address in such a network)."
    ),
    "cv.ocr.server.projects": (
        "Markup projects whose saved bindings this computer's recognition server evaluates "
        "for its clients: name=absolute path of the project file, separated by semicolons."
    ),
    "cv.ocr.server.autostart": (
        "Start this computer's recognition server when the program starts."
    ),
    "cv.ocr.server.reuse_position": "Reuse a template match if the pixels at its position are unchanged.",
    "cv.ocr.server.reuse_misses": "Skip a failed template search until the search area changes.",
    "cv.ocr.server.reuse_text": "Reuse recognized text while its image region remains unchanged.",
    "cv.ocr.server.send_tracked_crop": "Send the tracked search area instead of the full frame when possible.",
    "cv.ocr.server.tracked_crop_percent": "Largest crop to send as a percentage of the frame area (1..100).",
    "cv.ocr.server.reuse_ttl_s": "Recognition cache lifetime in seconds (1..600).",
    "cv.ocr.server.reuse_entries": "Maximum number of recognition cache entries (1..16384).",
    "cv.ocr.server.reuse_mib": "Recognition cache size limit in MiB (1..128).",
    # The settings history uses a description as a label of at most 256 characters.
    "cv.ocr.neural.device": (
        "RapidOCR device: auto (GPU of the OCR environment when it starts, else CPU), "
        "cpu, cuda or directml. An exact device that cannot start is an error, not a CPU run."
    ),
    "cv.panel.stale_result_policy": (
        "Whether CV results from an older selection context remain visible and marked."
    ),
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


def _optional_between(minimum: float, maximum: float):
    def _validate(value) -> bool:
        return value is None or _between(minimum, maximum)(value)

    return _validate


def _ipv4_or_empty(value) -> bool:
    from screph_client.contracts import RecognitionConfigurationError, lan_address

    try:
        return value == "" or lan_address(value) == value
    except RecognitionConfigurationError:
        return False


def _server_host_or_empty(value) -> bool:
    from screph_client.contracts import RecognitionConfigurationError, server_host

    try:
        return value == "" or server_host(value) == value
    except RecognitionConfigurationError:
        return False


def _ipv4_list(value) -> bool:
    from screph_client.contracts import RecognitionConfigurationError, allowed_clients

    try:
        allowed_clients(value)
    except RecognitionConfigurationError:
        return False
    return True


def _published_projects(value) -> bool:
    from vision.ocr_lan_contracts import parse_projects

    try:
        parse_projects(value)
    except ValueError:
        return False
    return True


_VALIDATORS = {
    "cv.ocr.neural.threads": _between(1, 64),
    "cv.ocr.remote.host": _server_host_or_empty,
    "cv.ocr.remote.port": _between(1024, 65535),
    "cv.ocr.server.bind_address": _ipv4_or_empty,
    "cv.ocr.server.port": _between(1024, 65535),
    "cv.ocr.server.allowed_clients": _ipv4_list,
    "cv.ocr.server.projects": _published_projects,
    **{f"cv.ocr.server.{name}": partial(is_valid_reuse_value, name) for name in REUSE_DEFAULTS},
    "cv.panel.preview_max_size": _between(64, 4000),
    "cv.overlay.default_alpha": _between(0, 255),
    "cv.overlay.default_color.r": _between(0, 255),
    "cv.overlay.default_color.g": _between(0, 255),
    "cv.overlay.default_color.b": _between(0, 255),
    "cv.autotune.llm.max_tokens": _optional_between(1, 200000),
    "cv.autotune.llm.temperature": _optional_between(0.0, 2.0),
    "cv.autotune.llm.timeout": _between(
        CV_VLM_MIN_TIMEOUT_MINUTES,
        CV_VLM_MAX_TIMEOUT_MINUTES,
    ),
    "cv.autotune.llm.retry_count": _minimum(0),
    "cv.autotune.llm.algorithm_selection_confidence_threshold": _between(0.0, 1.0),
    "cv.autotune.max_analysis_size": _minimum(64),
    "cv.uav.default_frame_sampling_fps": _between(0.01, 240.0),
    "cv.uav.max_video_decode_seconds": _minimum(1),
    "cv.ground_robotics.max_sensor_sync_delta_ms": _minimum(0),
    "cv.ground_robotics.max_transform_age_ms": _minimum(0),
    "yolo.confidence_threshold": _between(0.0, 1.0),
    "yolo.nms_threshold": _between(0.0, 1.0),
    "yolo.max_detections": _minimum(1),
    "cv_panel.method_flow.workspace_width": _between(640, 960),
    "cv_panel.method_flow.workspace_height": _between(360, 540),
    "cv_panel.method_flow.grid_size": _between(8, 80),
    "cv_panel.method_flow.minimap_width": _between(160, 360),
    "cv_panel.method_flow.minimap_height": _between(100, 260),
    "cv_panel.method_flow.auto_layout_h_spacing": _between(180, 520),
    "cv_panel.method_flow.auto_layout_v_spacing": _between(120, 360),
}


_FLEXIBLE_KEYS = {
    "cv_panel.segment_geometry",
    "cv_panel.save_segments_mode",
    "cv_panel.last_mode",
    "cv_panel.pipeline.last_spec",
    "cv_panel.method_flow.authored_draft",
    "cv_panel.method_flow.last_graph_spec",
    "cv.autotune.llm.max_tokens",
    "cv.autotune.llm.temperature",
    "cv.autotune.llm.custom_prompt",
    "cv.prompts.system",
    "cv.prompts.algorithm_selector",
    "cv.prompts.combined",
    "cv.prompts.algorithm_contexts",
    "model_assets.verification",
}

_VALIDATORS[PANEL_LAYOUT_KEY] = valid_panel_layout


def iter_cv_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(CV_USER_DEFAULTS):
        specs.append(_spec(key, default, scope=SettingsScope.USER))
    for key, default in _flatten_defaults(CV_LOCAL_STATE_DEFAULTS):
        specs.append(_spec(key, default, scope=SettingsScope.LOCAL_STATE))
    return tuple(specs)


def get_cv_provider() -> SettingsProvider:
    return SettingsProvider(owner="screen_selector.cv", specs=iter_cv_specs())


def _spec(
    key: str,
    default: Any,
    *,
    scope: SettingsScope,
) -> SettingSpec:
    value_type: type | tuple[type, ...]
    if key in _FLEXIBLE_KEYS:
        value_type = object
    else:
        value_type = type(default)
    return SettingSpec(
        key=key,
        value_type=value_type,
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=scope,
        owner="screen_selector.cv",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=_DESCRIPTIONS.get(key, f"CV setting {key}."),
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield dotted, value
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
