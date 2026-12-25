"""Schema provider for screen capture settings."""

from __future__ import annotations

from typing import Any

from .domain.image_series import validate_image_series_filename_template

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)


CAPTURE_USER_DEFAULTS: dict[str, Any] = {
    "capture": {
        "fps": 4,
        "recording_strategy": "timed",
        "buffer": {
            "size_mb": 1024,
        },
        "export": {
            "auto_save": False,
            "auto_save_interval": 100,
            "png_compression_level": 9,
            "png_strip_alpha": True,
            "jpg_quality": 90,
        },
        "playback": {
            "speed": 1.0,
            "loop": False,
        },
        "source": {
            "source_type": "screen",
            "source_path": "",
            "source_paths": [],
            "source_last_directory": "",
            "stream_url": "",
            "camera_index": 0,
            "backend": "auto",
            "auto_start_stream": False,
        },
        "scope": {
            "mode": "selected_region",
            "window_hint": None,
            "monitor_device_name": "",
            "window_capture_cursor": True,
        },
        "image_series": {
            "format": "png",
            "png_compression_level": 0,
            "jpg_quality": 95,
            "grayscale": False,
            "channel": "none",
            "strip_alpha": True,
            "max_frames": 1000,
            "auto_cleanup": True,
            "filename_template": "capture_{timestamp}_{index:06d}",
        },
        "user_actions": {
            "enabled": True,
            "summary_document": True,
            "full_document": True,
            "mouse_moves_in_full_document": True,
            "poll_interval_ms": 20,
            "provider": "disabled",
        },
        "action_sequence": {
            "enabled": True,
            "capture_on_mouse_down": True,
            "capture_on_mouse_up": True,
            "capture_on_mouse_click": True,
            "capture_on_key_down": True,
            "capture_on_key_up": False,
            "capture_on_key_click": True,
            "capture_session_start_frame": True,
            "capture_session_stop_frame": True,
            "capture_before_strategy": "previous_after",
            "capture_after_delay_ms": 120,
            "capture_state_change_delay_ms": 500,
            "max_frames_per_action": 4,
            "min_ms_between_action_frames": 50,
            "ring_buffer_interval_ms": 100,
            "ring_buffer_max_age_ms": 1000,
            "classify_mouse_clicks": True,
            "mouse_click_max_duration_ms": 250,
            "classify_key_clicks": True,
            "key_click_max_duration_ms": 250,
            "group_key_repeats": True,
            "group_text_input": True,
            "include_pointer_move_markers": False,
            "include_mouse_move_frames": False,
            "show_overlay": True,
            "overlay_notice_seconds": 15,
            "folder_path": "",
            "folder_machine": "",
            "frame_filename_template": "action_{action_id}_{phase}_{frame_index:06d}",
        },
        "automation_context": {
            "enabled": True,
            "capture_windows_ui": False,
            "write_raw_events": True,
            "write_agent_context": True,
            "agent_export_mode": "disabled",
        },
        "timeline": {
            "show_action_track": True,
            "show_derived_before": True,
            "show_quality_warnings": True,
            "bound_data_delete_policy": "ask",
            "reorder_on_grouping": True,
        },
        "frame_bound": {
            "geometry_change_policy": "stop",
        },
        "input_diagnostics": {
            "show_stream_warnings": True,
            "save_diagnostics_in_manifest": True,
            "provider_fallback": "disabled",
        },
        "privacy": {
            "redaction_enabled": False,
        },
        "action_cv": {
            "delegate_labeling_llm": False,
            "auto_run_on_recording_stop": True,
            "cache_llm_responses_on_disk": True,
            "method_catalog_profile": "safe_local",
            "image_privacy_mode": "block_unredacted",
            "max_images_per_action": 3,
            "llm_response_contract": "object_descriptor",
            "execute_llm_plans": False,
            "llm_queue_retry_count": 0,
            "roi_hint_size_px": 192,
            "redaction_padding_px": 16,
            "descriptor_detail_level": "normal",
            "include_future_search_recommendation": True,
            "include_alternative_methods": True,
            "require_review_default": True,
        },
    }
}


_CHOICES: dict[str, tuple[Any, ...]] = {
    "capture.recording_strategy": ("timed", "action_sequence"),
    "capture.source.source_type": (
        "screen",
        "camera",
        "media_files",
        "video_file",
        "image_sequence",
        "stream",
    ),
    "capture.source.backend": ("auto", "msmf", "dshow", "ffmpeg", "gstreamer"),
    "capture.scope.mode": (
        "selected_region",
        "selected_monitor",
        "active_monitor",
        "selected_window",
        "follow_active_window",
    ),
    "capture.image_series.format": ("png", "jpeg"),
    "capture.image_series.channel": ("none", "r", "g", "b"),
    "capture.user_actions.provider": (
        "disabled",
        "ll_hooks",
        "raw_input",
        "polling",
    ),
    "capture.action_sequence.capture_before_strategy": (
        "previous_after",
        "ring_buffer",
        "sync_hook",
    ),
    "capture.automation_context.agent_export_mode": (
        "unfiltered",
        "redacted",
        "disabled",
    ),
    "capture.input_diagnostics.provider_fallback": ("auto", "disabled"),
    "capture.timeline.bound_data_delete_policy": (
        "ask",
        "delete",
        "detach",
        "keep_invalid",
    ),
    "capture.frame_bound.geometry_change_policy": ("stop", "restart"),
    "capture.action_cv.method_catalog_profile": ("safe_local", "all_pipeline"),
    "capture.action_cv.image_privacy_mode": (
        "roi_only",
        "allow_unredacted",
        "block_unredacted",
    ),
    "capture.action_cv.llm_response_contract": (
        "object_descriptor",
        "cv_plan",
        "hybrid_plan_and_descriptor",
    ),
    "capture.action_cv.descriptor_detail_level": ("compact", "normal", "verbose"),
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


def _filename_template_valid(value: str) -> bool:
    try:
        validate_image_series_filename_template(value)
        return True
    except ValueError:
        return False


def _window_hint_valid(value) -> bool:
    if value is None:
        return True
    # Reading an unrelated OCR setting in a host program needs no local capture library.
    from screph_capture.window_target import WindowHint

    try:
        WindowHint.from_dict(value)
        return True
    except (ValueError, TypeError):
        return False


_VALIDATORS = {
    "capture.fps": _between(1, 60),
    "capture.buffer.size_mb": _between(16, 1024),
    "capture.export.auto_save_interval": _minimum(1),
    "capture.export.png_compression_level": _between(0, 9),
    "capture.export.jpg_quality": _between(1, 100),
    "capture.playback.speed": _between(0.25, 5.0),
    "capture.source.camera_index": _minimum(0),
    "capture.scope.window_hint": _window_hint_valid,
    "capture.image_series.png_compression_level": _between(0, 9),
    "capture.image_series.jpg_quality": _between(1, 100),
    "capture.image_series.max_frames": _minimum(1),
    "capture.image_series.filename_template": _filename_template_valid,
    "capture.user_actions.poll_interval_ms": _minimum(5),
    "capture.action_sequence.capture_after_delay_ms": _minimum(0),
    "capture.action_sequence.capture_state_change_delay_ms": _minimum(0),
    "capture.action_sequence.max_frames_per_action": _minimum(1),
    "capture.action_sequence.min_ms_between_action_frames": _minimum(0),
    "capture.action_sequence.ring_buffer_interval_ms": _minimum(20),
    "capture.action_sequence.ring_buffer_max_age_ms": _minimum(0),
    "capture.action_sequence.mouse_click_max_duration_ms": _minimum(1),
    "capture.action_sequence.key_click_max_duration_ms": _minimum(1),
    "capture.action_sequence.overlay_notice_seconds": _minimum(0),
    "capture.action_cv.max_images_per_action": _between(1, 10),
    "capture.action_cv.llm_queue_retry_count": _between(0, 5),
    "capture.action_cv.roi_hint_size_px": _between(32, 1024),
    "capture.action_cv.redaction_padding_px": _between(0, 512),
}


def iter_capture_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(CAPTURE_USER_DEFAULTS):
        specs.append(_spec(key, default))
    return tuple(specs)


def get_capture_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="screen_selector.capture",
        specs=iter_capture_specs(),
    )


def _spec(key: str, default: Any) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=(dict, type(None)) if key == "capture.scope.window_hint" else type(default),
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=SettingsScope.USER,
        owner="screen_selector.capture",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=f"Capture setting {key}.",
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
