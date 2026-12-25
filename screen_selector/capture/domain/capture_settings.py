"""Model objects and persistence for capture settings."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QCoreApplication, QObject, Signal

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from screen_selector.shared.frame_bound_delete_policy import (
    FRAME_BOUND_DELETE_POLICY_ASK,
    normalize_frame_bound_delete_policy,
)
from utils.app_paths import get_runtime_file

from .external_sources import serialize_media_source_specs
from screph_capture.window_target import WindowHint
from .image_series import (
    DEFAULT_IMAGE_FILENAME_TEMPLATE,
    validate_image_series_filename_template,
)

logger = logging.getLogger(__name__)

_SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
_UNCHANGED = object()


CANONICAL_CAPTURE_MODES = frozenset({"automatic"})
RECORDING_STRATEGIES = frozenset({"timed", "action_sequence"})
USER_ACTION_PROVIDERS = frozenset({"disabled", "ll_hooks", "raw_input", "polling"})
ACTION_BEFORE_STRATEGIES = frozenset({"previous_after", "ring_buffer", "sync_hook"})
AUTOMATION_AGENT_EXPORT_MODES = frozenset({"unfiltered", "redacted", "disabled"})
INPUT_PROVIDER_FALLBACK_POLICIES = frozenset({"auto", "disabled"})
CAPTURE_SCOPE_MODES = frozenset(
    {
        "selected_region",
        "selected_monitor",
        "active_monitor",
        "selected_window",
        "follow_active_window",
    }
)
CAPTURE_SOURCE_TYPES = frozenset(
    {"screen", "camera", "media_files", "video_file", "image_sequence", "stream"}
)
OPENCV_BACKENDS = frozenset({"auto", "msmf", "dshow", "ffmpeg", "gstreamer"})
IMAGE_SEQUENCE_FORMATS = frozenset({"png", "jpeg"})
IMAGE_SEQUENCE_CHANNELS = frozenset({"none", "r", "g", "b"})
ACTION_CV_METHOD_CATALOG_PROFILES = frozenset({"safe_local", "all_pipeline"})
ACTION_CV_IMAGE_PRIVACY_MODES = frozenset(
    {"roi_only", "allow_unredacted", "block_unredacted"}
)
ACTION_CV_LLM_RESPONSE_CONTRACTS = frozenset(
    {"object_descriptor", "cv_plan", "hybrid_plan_and_descriptor"}
)
ACTION_CV_LLM_DESCRIPTOR_DETAIL_LEVELS = frozenset({"compact", "normal", "verbose"})


def normalize_capture_mode_name(mode_name: str) -> str:
    """Return canonical capture mode name."""
    return str(mode_name or "").strip().lower()


def normalize_recording_strategy_name(strategy_name: str) -> str:
    """Return canonical recording strategy name."""
    normalized = str(strategy_name or "").strip().lower()
    return normalized if normalized in RECORDING_STRATEGIES else "timed"


def normalize_user_action_provider(provider_name: str) -> str:
    """Return canonical user-action provider name."""
    normalized = str(provider_name or "").strip().lower()
    return normalized if normalized in USER_ACTION_PROVIDERS else "disabled"


def normalize_action_before_strategy(strategy_name: str) -> str:
    """Return canonical action-sequence before-frame strategy."""
    normalized = str(strategy_name or "").strip().lower()
    if normalized in ACTION_BEFORE_STRATEGIES:
        return normalized
    return "previous_after"


def normalize_automation_agent_export_mode(mode_name: str) -> str:
    """Return canonical automation-context agent export mode."""
    normalized = str(mode_name or "").strip().lower()
    if normalized in AUTOMATION_AGENT_EXPORT_MODES:
        return normalized
    return "disabled"


def normalize_input_provider_fallback_policy(policy_name: str) -> str:
    """Return canonical input provider fallback policy."""
    normalized = str(policy_name or "").strip().lower()
    if normalized in INPUT_PROVIDER_FALLBACK_POLICIES:
        return normalized
    return "disabled"


def normalize_capture_scope_mode(mode_name: str) -> str:
    """Return canonical capture scope mode."""
    normalized = str(mode_name or "").strip().lower()
    if normalized in CAPTURE_SCOPE_MODES:
        return normalized
    return "selected_region"


def normalize_image_series_format(format_name: str) -> str:
    """Return canonical image-sequence format name."""
    normalized = str(format_name or "").strip().lower()
    if normalized == "jpg":
        normalized = "jpeg"
    return normalized if normalized in IMAGE_SEQUENCE_FORMATS else "png"


def normalize_image_series_channel(channel_name: str) -> str:
    """Return canonical single-channel capture option."""
    normalized = str(channel_name or "").strip().lower()
    if normalized in IMAGE_SEQUENCE_CHANNELS:
        return normalized
    if "(r)" in normalized or normalized.endswith(" r") or normalized == "red":
        return "r"
    if "(g)" in normalized or normalized.endswith(" g") or normalized == "green":
        return "g"
    if "(b)" in normalized or normalized.endswith(" b") or normalized == "blue":
        return "b"
    return "none"


def normalize_image_series_filename_template(template: str) -> str:
    """Keep a safe filename template for image-sequence capture."""
    default_template = DEFAULT_IMAGE_FILENAME_TEMPLATE
    normalized = str(template or "").strip()
    if not normalized:
        return default_template
    try:
        validate_image_series_filename_template(normalized)
    except ValueError:
        logger.warning(
            "Invalid image-series filename template %r, falling back to default",
            normalized,
        )
        return default_template
    return normalized


def normalize_action_cv_method_catalog_profile(profile: str) -> str:
    """Return canonical action-CV method catalog profile."""
    normalized = str(profile or "").strip().lower()
    return normalized if normalized in ACTION_CV_METHOD_CATALOG_PROFILES else "safe_local"


def normalize_action_cv_image_privacy_mode(mode: str) -> str:
    """Return canonical image privacy mode for action-CV LLM requests."""
    normalized = str(mode or "").strip().lower()
    if normalized in ACTION_CV_IMAGE_PRIVACY_MODES:
        return normalized
    return "block_unredacted"


def normalize_action_cv_llm_response_contract(contract: str) -> str:
    """Return canonical Action CV LLM response contract."""
    normalized = str(contract or "").strip().lower()
    if normalized in ACTION_CV_LLM_RESPONSE_CONTRACTS:
        return normalized
    return "object_descriptor"


def normalize_action_cv_llm_descriptor_detail_level(level: str) -> str:
    """Return canonical Action CV LLM object-description detail level."""
    normalized = str(level or "").strip().lower()
    if normalized in ACTION_CV_LLM_DESCRIPTOR_DETAIL_LEVELS:
        return normalized
    return "normal"


@dataclass
class CaptureMode:
    """Capture mode metadata."""

    name: str
    display_name: str
    description: str
    supports_buffer_settings: bool = False


CAPTURE_MODES = {
    "automatic": CaptureMode(
        name="automatic",
        display_name="Автоматически",
        description="Кадры сохраняются на диск, память используется как ограниченный кэш",
        supports_buffer_settings=True,
    ),
}


@dataclass
class BufferSettings:
    """Upper bound for the adaptive frame cache and fixed flush policy."""

    size_mb: int = 1024
    auto_flush: bool = True
    flush_threshold: float = 0.8


@dataclass
class ExportSettings:
    """Export settings."""

    auto_save: bool = False
    auto_save_interval: int = 100
    png_compression_level: int = 9
    png_strip_alpha: bool = True
    jpg_quality: int = 90


@dataclass
class PlaybackSettings:
    """Playback settings for captured frames."""

    speed: float = 1.0
    loop: bool = False


@dataclass
class SourceSettings:
    """Capture/import source settings."""

    source_type: str = "screen"
    source_path: str = ""
    source_paths: list[dict] = field(default_factory=list)
    source_last_directory: str = ""
    stream_url: str = ""
    camera_index: int = 0
    backend: str = "auto"
    auto_start_stream: bool = False


@dataclass
class CaptureScopeSettings:
    """Screen scope policy for live screen capture."""

    mode: str = "selected_region"
    window_hint: WindowHint | None = None
    monitor_device_name: str = ""
    window_capture_cursor: bool = True

    def __post_init__(self):
        if self.window_hint is not None and not isinstance(self.window_hint, WindowHint):
            raise ValueError("Capture scope requires a typed descriptive window hint")

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "window_hint": self.window_hint.to_dict() if self.window_hint else None,
            "monitor_device_name": self.monitor_device_name,
            "window_capture_cursor": self.window_capture_cursor,
        }


@dataclass
class ImageSeriesSettings:
    """Settings that affect frame-sequence capture and encoding."""

    format: str = "png"
    png_compression_level: int = 0
    jpg_quality: int = 95
    grayscale: bool = False
    channel: str = "none"
    strip_alpha: bool = True
    max_frames: int = 1000
    auto_cleanup: bool = True
    filename_template: str = "capture_{timestamp}_{index:06d}"


@dataclass
class UserActionLoggingSettings:
    """Settings for recording user input alongside capture sessions."""

    enabled: bool = True
    summary_document: bool = True
    full_document: bool = True
    mouse_moves_in_full_document: bool = True
    poll_interval_ms: int = 20
    provider: str = "disabled"


@dataclass
class ActionSequenceSettings:
    """Settings for action-triggered frame capture."""

    enabled: bool = True
    capture_on_mouse_down: bool = True
    capture_on_mouse_up: bool = True
    capture_on_mouse_click: bool = True
    capture_on_key_down: bool = True
    capture_on_key_up: bool = False
    capture_on_key_click: bool = True
    capture_session_start_frame: bool = True
    capture_session_stop_frame: bool = True
    capture_before_strategy: str = "previous_after"
    capture_after_delay_ms: int = 120
    capture_state_change_delay_ms: int = 500
    max_frames_per_action: int = 4
    min_ms_between_action_frames: int = 50
    ring_buffer_interval_ms: int = 100
    ring_buffer_max_age_ms: int = 1000
    classify_mouse_clicks: bool = True
    mouse_click_max_duration_ms: int = 250
    classify_key_clicks: bool = True
    key_click_max_duration_ms: int = 250
    group_key_repeats: bool = True
    group_text_input: bool = True
    include_pointer_move_markers: bool = False
    include_mouse_move_frames: bool = False
    show_overlay: bool = True
    overlay_notice_seconds: int = 15
    folder_path: str = ""  # where recordings into a folder go; empty: the folder of the recorder
    folder_machine: str = ""  # the SSH address recorded last; empty: this computer
    frame_filename_template: str = "action_{action_id}_{phase}_{frame_index:06d}"


@dataclass
class AutomationContextSettings:
    """Artifact policy for automation-context exports."""

    enabled: bool = True
    capture_windows_ui: bool = False
    write_raw_events: bool = True
    write_agent_context: bool = True
    agent_export_mode: str = "disabled"


@dataclass
class ActionTimelineSettings:
    """Display policy for action-sequence timeline overlays."""

    show_action_track: bool = True
    show_derived_before: bool = True
    show_quality_warnings: bool = True
    bound_data_delete_policy: str = FRAME_BOUND_DELETE_POLICY_ASK
    reorder_on_grouping: bool = True


@dataclass
class InputDiagnosticsSettings:
    """Input stream diagnostics and fallback policy."""

    show_stream_warnings: bool = True
    save_diagnostics_in_manifest: bool = True
    provider_fallback: str = "disabled"


@dataclass
class CapturePrivacySettings:
    """Privacy policy for automation-context exports."""

    redaction_enabled: bool = False


@dataclass
class ActionCvConsumerSettings:
    """Settings for post-recording action-based CV labeling."""

    delegate_labeling_llm: bool = False
    auto_run_on_recording_stop: bool = True
    cache_llm_responses_on_disk: bool = True
    method_catalog_profile: str = "safe_local"
    image_privacy_mode: str = "block_unredacted"
    max_images_per_action: int = 3
    llm_response_contract: str = "object_descriptor"
    execute_llm_plans: bool = False
    llm_queue_retry_count: int = 0
    roi_hint_size_px: int = 192
    redaction_padding_px: int = 16
    descriptor_detail_level: str = "normal"
    include_future_search_recommendation: bool = True
    include_alternative_methods: bool = True
    require_review_default: bool = True


class CaptureSettings(QObject):
    """Owns capture settings state and persists it."""

    fps_changed = Signal(int)
    mode_changed = Signal(str)
    recording_strategy_changed = Signal(str)
    buffer_settings_changed = Signal(BufferSettings)
    export_settings_changed = Signal(ExportSettings)
    auto_save_changed = Signal(bool)
    playback_settings_changed = Signal(PlaybackSettings)
    source_settings_changed = Signal(SourceSettings)
    capture_scope_settings_changed = Signal(object)
    image_series_settings_changed = Signal(object)
    user_action_logging_settings_changed = Signal(object)
    action_sequence_settings_changed = Signal(object)
    automation_context_settings_changed = Signal(object)
    action_timeline_settings_changed = Signal(object)
    input_diagnostics_settings_changed = Signal(object)
    privacy_settings_changed = Signal(object)
    action_cv_consumer_settings_changed = Signal(object)

    def __init__(self, parent=None, *, settings_manager=None):
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._fps = 4
        self._current_mode = "automatic"
        self._recording_strategy = "timed"
        self._buffer_settings = BufferSettings()
        self._export_settings = ExportSettings()
        self._playback_settings = PlaybackSettings()
        self._source_settings = SourceSettings()
        self._capture_scope_settings = CaptureScopeSettings()
        self._image_series_settings = ImageSeriesSettings()
        self._user_action_logging_settings = UserActionLoggingSettings()
        self._action_sequence_settings = ActionSequenceSettings()
        self._automation_context_settings = AutomationContextSettings()
        self._action_timeline_settings = ActionTimelineSettings()
        self._input_diagnostics_settings = InputDiagnosticsSettings()
        self._privacy_settings = CapturePrivacySettings()
        self._action_cv_consumer_settings = ActionCvConsumerSettings()
        self._settings_store_path = (
            _SETTINGS_MANAGER_PATH
            if self._settings_manager is not None
            else "<in-memory:screen_selector.capture>"
        )
        self._missing_backend_issue_reported = False
        self._legacy_settings_file = get_runtime_file(
            "screen_selector", "capture", "recording_tab_settings.json"
        )
        self._legacy_advanced_settings_file = get_runtime_file(
            "screen_selector", "capture", "advanced_settings.json"
        )
        self._loading = False
        self._pending_persistence_keys: set[str] = set()
        self._load_settings()

    @property
    def fps(self) -> int:
        return self._fps

    @fps.setter
    def fps(self, value: int):
        if 1 <= value <= 60 and value != self._fps:
            old_fps = self._fps
            self._fps = value
            self.fps_changed.emit(value)
            logger.info("FPS changed: %s -> %s", old_fps, value)
            self._save_to_file()

    def set_fps(self, value: int):
        self.fps = value

    def apply_committed_settings(self, values, *, settings_manager):
        """Project already persisted Agent values without writing them again."""
        from PySide6.QtCore import QThread

        if QThread.currentThread() != self.thread():
            raise RuntimeError("Capture settings projection requires its owner thread")
        if self._settings_manager is not settings_manager:
            return ()
        from ..settings.agent_settings_commit import apply_model_commit

        return apply_model_commit(self, values)

    @property
    def current_mode(self) -> str:
        return self._current_mode

    @current_mode.setter
    def current_mode(self, mode_name: str):
        normalized_mode = normalize_capture_mode_name(mode_name)
        if normalized_mode in CAPTURE_MODES and normalized_mode != self._current_mode:
            old_mode = self._current_mode
            self._current_mode = normalized_mode
            self.mode_changed.emit(normalized_mode)
            logger.info("Capture mode changed: %s -> %s", old_mode, normalized_mode)

    def set_mode(self, mode_name: str) -> bool:
        normalized_mode = normalize_capture_mode_name(mode_name)
        if normalized_mode in CAPTURE_MODES:
            self.current_mode = normalized_mode
            return True
        return False

    def get_current_mode_info(self) -> CaptureMode:
        return CAPTURE_MODES[self._current_mode]

    def get_available_modes(self) -> dict[str, CaptureMode]:
        return CAPTURE_MODES.copy()

    @property
    def recording_strategy(self) -> str:
        return self._recording_strategy

    @recording_strategy.setter
    def recording_strategy(self, strategy_name: str):
        normalized_strategy = normalize_recording_strategy_name(strategy_name)
        if normalized_strategy != self._recording_strategy:
            old_strategy = self._recording_strategy
            self._recording_strategy = normalized_strategy
            self.recording_strategy_changed.emit(normalized_strategy)
            logger.info(
                "Recording strategy changed: %s -> %s",
                old_strategy,
                normalized_strategy,
            )
            self._save_to_file()

    def set_recording_strategy(self, strategy_name: str) -> bool:
        normalized_strategy = normalize_recording_strategy_name(strategy_name)
        if normalized_strategy in RECORDING_STRATEGIES:
            self.recording_strategy = normalized_strategy
            return True
        return False

    @property
    def buffer_settings(self) -> BufferSettings:
        return self._buffer_settings

    def update_buffer_settings(
        self,
        size_mb: Optional[int] = None,
    ):
        if (
            size_mb is not None
            and 16 <= size_mb <= 1024
            and size_mb != self._buffer_settings.size_mb
        ):
            self._buffer_settings.size_mb = size_mb
            self.buffer_settings_changed.emit(self._buffer_settings)
            logger.info("Buffer settings updated: %s", self._buffer_settings)
            self._save_to_file()

    @property
    def export_settings(self) -> ExportSettings:
        return self._export_settings

    def update_export_settings(
        self,
        auto_save: Optional[bool] = None,
        auto_save_interval: Optional[int] = None,
        png_compression_level: Optional[int] = None,
        png_strip_alpha: Optional[bool] = None,
        jpg_quality: Optional[int] = None,
    ):
        changed = False

        if auto_save is not None:
            old_auto_save = self._export_settings.auto_save
            self._export_settings.auto_save = auto_save
            changed = True
            if old_auto_save != auto_save:
                self.auto_save_changed.emit(auto_save)

        if auto_save_interval is not None and auto_save_interval > 0:
            self._export_settings.auto_save_interval = auto_save_interval
            changed = True

        if png_compression_level is not None:
            self._export_settings.png_compression_level = png_compression_level
            changed = True

        if png_strip_alpha is not None:
            self._export_settings.png_strip_alpha = png_strip_alpha
            changed = True

        if jpg_quality is not None:
            self._export_settings.jpg_quality = jpg_quality
            changed = True

        if changed:
            self.export_settings_changed.emit(self._export_settings)
            logger.info("Export settings updated: %s", self._export_settings)
            self._save_to_file()

    @property
    def auto_save(self) -> bool:
        return self._export_settings.auto_save

    @auto_save.setter
    def auto_save(self, value: bool):
        if value != self._export_settings.auto_save:
            self._export_settings.auto_save = value
            self.auto_save_changed.emit(value)
            self.export_settings_changed.emit(self._export_settings)
            logger.info("Auto-save %s", "enabled" if value else "disabled")
            self._save_to_file()

    @property
    def playback_settings(self) -> PlaybackSettings:
        return self._playback_settings

    def update_playback_settings(
        self,
        speed: Optional[float] = None,
        loop: Optional[bool] = None,
    ):
        changed = False

        if speed is not None:
            normalized_speed = max(0.25, min(5.0, float(speed)))
            if normalized_speed != self._playback_settings.speed:
                self._playback_settings.speed = normalized_speed
                changed = True

        if loop is not None and bool(loop) != self._playback_settings.loop:
            self._playback_settings.loop = bool(loop)
            changed = True

        if changed:
            self.playback_settings_changed.emit(self._playback_settings)
            logger.info("Playback settings updated: %s", self._playback_settings)
            self._save_to_file()

    @property
    def source_settings(self) -> SourceSettings:
        return self._source_settings

    def update_source_settings(
        self,
        source_type: Optional[str] = None,
        source_path: Optional[str] = None,
        source_paths: Optional[object] = None,
        source_last_directory: Optional[str] = None,
        stream_url: Optional[str] = None,
        camera_index: Optional[int] = None,
        backend: Optional[str] = None,
        auto_start_stream: Optional[bool] = None,
    ) -> bool:
        changed = False

        if source_type is not None:
            normalized_source_type = str(source_type).strip()
            if (
                normalized_source_type in CAPTURE_SOURCE_TYPES
                and normalized_source_type != self._source_settings.source_type
            ):
                self._source_settings.source_type = normalized_source_type
                changed = True

        if source_path is not None:
            normalized_source_path = str(source_path).strip()
            if normalized_source_path != self._source_settings.source_path:
                self._source_settings.source_path = normalized_source_path
                changed = True

        if source_paths is not None:
            normalized_source_paths = serialize_media_source_specs(source_paths)
            if normalized_source_paths != self._source_settings.source_paths:
                self._source_settings.source_paths = normalized_source_paths
                changed = True

        if source_last_directory is not None:
            normalized_last_directory = str(source_last_directory).strip()
            if (
                normalized_last_directory
                != self._source_settings.source_last_directory
            ):
                self._source_settings.source_last_directory = normalized_last_directory
                changed = True

        if stream_url is not None:
            normalized_stream_url = str(stream_url).strip()
            if normalized_stream_url != self._source_settings.stream_url:
                self._source_settings.stream_url = normalized_stream_url
                changed = True

        if camera_index is not None:
            normalized_camera_index = max(0, int(camera_index))
            if normalized_camera_index != self._source_settings.camera_index:
                self._source_settings.camera_index = normalized_camera_index
                changed = True

        if backend is not None:
            normalized_backend = str(backend).strip().lower()
            if (
                normalized_backend in OPENCV_BACKENDS
                and normalized_backend != self._source_settings.backend
            ):
                self._source_settings.backend = normalized_backend
                changed = True

        if (
            auto_start_stream is not None
            and bool(auto_start_stream) != self._source_settings.auto_start_stream
        ):
            self._source_settings.auto_start_stream = bool(auto_start_stream)
            changed = True

        if changed:
            self.source_settings_changed.emit(self._source_settings)
            logger.info("Source settings updated: %s", self._source_settings)
        return self._save_to_file()

    @property
    def capture_scope_settings(self) -> CaptureScopeSettings:
        return self._capture_scope_settings

    def update_capture_scope_settings(
        self,
        mode: Optional[str] = None,
        window_hint=_UNCHANGED,
        monitor_device_name: Optional[str] = None,
        window_capture_cursor: Optional[bool] = None,
    ) -> None:
        changed = False
        if mode is not None:
            normalized_mode = normalize_capture_scope_mode(mode)
            if normalized_mode != self._capture_scope_settings.mode:
                self._capture_scope_settings.mode = normalized_mode
                changed = True

        if window_hint is not _UNCHANGED:
            if isinstance(window_hint, dict):
                window_hint = WindowHint.from_dict(window_hint)
            if window_hint is not None and not isinstance(window_hint, WindowHint):
                raise ValueError("Capture scope requires a descriptive window hint")
            if window_hint != self._capture_scope_settings.window_hint:
                self._capture_scope_settings.window_hint = window_hint
                changed = True

        if monitor_device_name is not None:
            normalized_device_name = str(monitor_device_name).strip()
            if (
                normalized_device_name
                != self._capture_scope_settings.monitor_device_name
            ):
                self._capture_scope_settings.monitor_device_name = (
                    normalized_device_name
                )
                changed = True

        if (
            window_capture_cursor is not None
            and bool(window_capture_cursor)
            != self._capture_scope_settings.window_capture_cursor
        ):
            self._capture_scope_settings.window_capture_cursor = bool(
                window_capture_cursor
            )
            changed = True

        if changed:
            self.capture_scope_settings_changed.emit(self._capture_scope_settings)
            logger.info("Capture scope settings updated: %s", self._capture_scope_settings)
            self._save_to_file()

    @property
    def image_series_settings(self) -> ImageSeriesSettings:
        return self._image_series_settings

    def update_image_series_settings(
        self,
        format: Optional[str] = None,
        png_compression_level: Optional[int] = None,
        jpg_quality: Optional[int] = None,
        grayscale: Optional[bool] = None,
        channel: Optional[str] = None,
        strip_alpha: Optional[bool] = None,
        max_frames: Optional[int] = None,
        auto_cleanup: Optional[bool] = None,
        filename_template: Optional[str] = None,
    ):
        changed = False

        if format is not None:
            normalized_format = normalize_image_series_format(format)
            if normalized_format != self._image_series_settings.format:
                self._image_series_settings.format = normalized_format
                changed = True

        if png_compression_level is not None:
            normalized_png_level = max(0, min(9, int(png_compression_level)))
            if (
                normalized_png_level
                != self._image_series_settings.png_compression_level
            ):
                self._image_series_settings.png_compression_level = (
                    normalized_png_level
                )
                changed = True

        if jpg_quality is not None:
            normalized_jpg_quality = max(1, min(100, int(jpg_quality)))
            if normalized_jpg_quality != self._image_series_settings.jpg_quality:
                self._image_series_settings.jpg_quality = normalized_jpg_quality
                changed = True

        if grayscale is not None and bool(grayscale) != self._image_series_settings.grayscale:
            self._image_series_settings.grayscale = bool(grayscale)
            changed = True

        if channel is not None:
            normalized_channel = normalize_image_series_channel(channel)
            if normalized_channel != self._image_series_settings.channel:
                self._image_series_settings.channel = normalized_channel
                changed = True

        if strip_alpha is not None and bool(strip_alpha) != self._image_series_settings.strip_alpha:
            self._image_series_settings.strip_alpha = bool(strip_alpha)
            changed = True

        if max_frames is not None:
            normalized_max_frames = max(1, int(max_frames))
            if normalized_max_frames != self._image_series_settings.max_frames:
                self._image_series_settings.max_frames = normalized_max_frames
                changed = True

        if auto_cleanup is not None and bool(auto_cleanup) != self._image_series_settings.auto_cleanup:
            self._image_series_settings.auto_cleanup = bool(auto_cleanup)
            changed = True

        if filename_template is not None:
            normalized_filename_template = normalize_image_series_filename_template(
                filename_template
            )
            if normalized_filename_template != self._image_series_settings.filename_template:
                self._image_series_settings.filename_template = (
                    normalized_filename_template
                )
                changed = True

        if changed:
            self.image_series_settings_changed.emit(self._image_series_settings)
            logger.info(
                "Image-series settings updated: %s", self._image_series_settings
            )
            self._save_to_file()

    @property
    def user_action_logging_settings(self) -> UserActionLoggingSettings:
        return self._user_action_logging_settings

    def update_user_action_logging_settings(
        self,
        enabled: Optional[bool] = None,
        summary_document: Optional[bool] = None,
        full_document: Optional[bool] = None,
        mouse_moves_in_full_document: Optional[bool] = None,
        poll_interval_ms: Optional[int] = None,
        provider: Optional[str] = None,
    ):
        changed = False

        if (
            enabled is not None
            and bool(enabled) != self._user_action_logging_settings.enabled
        ):
            self._user_action_logging_settings.enabled = bool(enabled)
            changed = True

        if (
            summary_document is not None
            and bool(summary_document)
            != self._user_action_logging_settings.summary_document
        ):
            self._user_action_logging_settings.summary_document = bool(summary_document)
            changed = True

        if (
            full_document is not None
            and bool(full_document)
            != self._user_action_logging_settings.full_document
        ):
            self._user_action_logging_settings.full_document = bool(full_document)
            changed = True

        if (
            mouse_moves_in_full_document is not None
            and bool(mouse_moves_in_full_document)
            != self._user_action_logging_settings.mouse_moves_in_full_document
        ):
            self._user_action_logging_settings.mouse_moves_in_full_document = bool(
                mouse_moves_in_full_document
            )
            changed = True

        if poll_interval_ms is not None:
            normalized_poll_interval_ms = max(5, int(poll_interval_ms))
            if (
                normalized_poll_interval_ms
                != self._user_action_logging_settings.poll_interval_ms
            ):
                self._user_action_logging_settings.poll_interval_ms = (
                    normalized_poll_interval_ms
                )
                changed = True

        if provider is not None:
            raw_provider = str(provider or "").strip().lower()
            normalized_provider = normalize_user_action_provider(provider)
            if raw_provider not in USER_ACTION_PROVIDERS:
                self._report_invalid_choice(
                    key="capture.user_actions.provider",
                    value=raw_provider,
                    fallback_value=normalized_provider,
                )
            if normalized_provider != self._user_action_logging_settings.provider:
                self._user_action_logging_settings.provider = normalized_provider
                changed = True

        if changed:
            self.user_action_logging_settings_changed.emit(
                self._user_action_logging_settings
            )
            logger.info(
                "User-action logging settings updated: %s",
                self._user_action_logging_settings,
            )
            self._save_to_file()

    @property
    def action_sequence_settings(self) -> ActionSequenceSettings:
        return self._action_sequence_settings

    def update_action_sequence_settings(
        self,
        enabled: Optional[bool] = None,
        capture_on_mouse_down: Optional[bool] = None,
        capture_on_mouse_up: Optional[bool] = None,
        capture_on_mouse_click: Optional[bool] = None,
        capture_on_key_down: Optional[bool] = None,
        capture_on_key_up: Optional[bool] = None,
        capture_on_key_click: Optional[bool] = None,
        capture_session_start_frame: Optional[bool] = None,
        capture_session_stop_frame: Optional[bool] = None,
        capture_before_strategy: Optional[str] = None,
        capture_after_delay_ms: Optional[int] = None,
        capture_state_change_delay_ms: Optional[int] = None,
        max_frames_per_action: Optional[int] = None,
        min_ms_between_action_frames: Optional[int] = None,
        ring_buffer_interval_ms: Optional[int] = None,
        ring_buffer_max_age_ms: Optional[int] = None,
        classify_mouse_clicks: Optional[bool] = None,
        mouse_click_max_duration_ms: Optional[int] = None,
        classify_key_clicks: Optional[bool] = None,
        key_click_max_duration_ms: Optional[int] = None,
        group_key_repeats: Optional[bool] = None,
        group_text_input: Optional[bool] = None,
        include_pointer_move_markers: Optional[bool] = None,
        include_mouse_move_frames: Optional[bool] = None,
        show_overlay: Optional[bool] = None,
        overlay_notice_seconds: Optional[int] = None,
        folder_path: Optional[str] = None,
        folder_machine: Optional[str] = None,
        frame_filename_template: Optional[str] = None,
    ):
        changed = False
        settings = self._action_sequence_settings

        bool_updates = {
            "enabled": enabled,
            "capture_on_mouse_down": capture_on_mouse_down,
            "capture_on_mouse_up": capture_on_mouse_up,
            "capture_on_mouse_click": capture_on_mouse_click,
            "capture_on_key_down": capture_on_key_down,
            "capture_on_key_up": capture_on_key_up,
            "capture_on_key_click": capture_on_key_click,
            "capture_session_start_frame": capture_session_start_frame,
            "capture_session_stop_frame": capture_session_stop_frame,
            "classify_mouse_clicks": classify_mouse_clicks,
            "classify_key_clicks": classify_key_clicks,
            "group_key_repeats": group_key_repeats,
            "group_text_input": group_text_input,
            "include_pointer_move_markers": include_pointer_move_markers,
            "include_mouse_move_frames": include_mouse_move_frames,
            "show_overlay": show_overlay,
        }
        for field_name, value in bool_updates.items():
            if value is not None and bool(value) != getattr(settings, field_name):
                setattr(settings, field_name, bool(value))
                changed = True

        if capture_before_strategy is not None:
            normalized_before = normalize_action_before_strategy(
                capture_before_strategy
            )
            if normalized_before != settings.capture_before_strategy:
                settings.capture_before_strategy = normalized_before
                changed = True

        int_updates = {
            "capture_after_delay_ms": (capture_after_delay_ms, 0),
            "capture_state_change_delay_ms": (capture_state_change_delay_ms, 0),
            "max_frames_per_action": (max_frames_per_action, 1),
            "min_ms_between_action_frames": (min_ms_between_action_frames, 0),
            "ring_buffer_interval_ms": (ring_buffer_interval_ms, 20),
            "ring_buffer_max_age_ms": (ring_buffer_max_age_ms, 0),
            "mouse_click_max_duration_ms": (mouse_click_max_duration_ms, 1),
            "key_click_max_duration_ms": (key_click_max_duration_ms, 1),
            "overlay_notice_seconds": (overlay_notice_seconds, 0),
        }
        for field_name, (value, minimum) in int_updates.items():
            if value is not None:
                normalized_value = max(minimum, int(value))
                if normalized_value != getattr(settings, field_name):
                    setattr(settings, field_name, normalized_value)
                    changed = True

        for field_name, value in (("folder_path", folder_path), ("folder_machine", folder_machine)):
            if value is not None and str(value).strip() != getattr(settings, field_name):
                setattr(settings, field_name, str(value).strip())
                changed = True

        if frame_filename_template is not None:
            normalized_template = str(frame_filename_template or "").strip()
            if not normalized_template:
                normalized_template = ActionSequenceSettings().frame_filename_template
            if normalized_template != settings.frame_filename_template:
                settings.frame_filename_template = normalized_template
                changed = True

        if changed:
            self.action_sequence_settings_changed.emit(settings)
            logger.info("Action-sequence settings updated: %s", settings)
            self._save_to_file()

    @property
    def automation_context_settings(self) -> AutomationContextSettings:
        return self._automation_context_settings

    def update_automation_context_settings(
        self,
        enabled: Optional[bool] = None,
        capture_windows_ui: Optional[bool] = None,
        write_raw_events: Optional[bool] = None,
        write_agent_context: Optional[bool] = None,
        agent_export_mode: Optional[str] = None,
    ) -> None:
        changed = False
        settings = self._automation_context_settings

        bool_updates = {
            "enabled": enabled,
            "capture_windows_ui": capture_windows_ui,
            "write_raw_events": write_raw_events,
            "write_agent_context": write_agent_context,
        }
        for field_name, value in bool_updates.items():
            if value is not None and bool(value) != getattr(settings, field_name):
                setattr(settings, field_name, bool(value))
                changed = True

        if agent_export_mode is not None:
            raw_mode = str(agent_export_mode or "").strip().lower()
            normalized_mode = normalize_automation_agent_export_mode(agent_export_mode)
            if raw_mode not in AUTOMATION_AGENT_EXPORT_MODES:
                self._report_invalid_choice(
                    key="capture.automation_context.agent_export_mode",
                    value=raw_mode,
                    fallback_value=normalized_mode,
                )
            if normalized_mode != settings.agent_export_mode:
                settings.agent_export_mode = normalized_mode
                changed = True

        if changed:
            self.automation_context_settings_changed.emit(settings)
            logger.info("Automation context settings updated: %s", settings)
            self._save_to_file()

    @property
    def action_timeline_settings(self) -> ActionTimelineSettings:
        return self._action_timeline_settings

    def update_action_timeline_settings(
        self,
        show_action_track: Optional[bool] = None,
        show_derived_before: Optional[bool] = None,
        show_quality_warnings: Optional[bool] = None,
        bound_data_delete_policy: Optional[str] = None,
        reorder_on_grouping: Optional[bool] = None,
    ) -> None:
        changed = False
        settings = self._action_timeline_settings
        for field_name, value in {
            "show_action_track": show_action_track,
            "show_derived_before": show_derived_before,
            "show_quality_warnings": show_quality_warnings,
            "reorder_on_grouping": reorder_on_grouping,
        }.items():
            if value is not None and bool(value) != getattr(settings, field_name):
                setattr(settings, field_name, bool(value))
                changed = True
        if bound_data_delete_policy is not None:
            normalized_policy = normalize_frame_bound_delete_policy(
                bound_data_delete_policy
            )
            if normalized_policy != settings.bound_data_delete_policy:
                settings.bound_data_delete_policy = normalized_policy
                changed = True

        if changed:
            self.action_timeline_settings_changed.emit(settings)
            logger.info("Action timeline settings updated: %s", settings)
            self._save_to_file()

    @property
    def input_diagnostics_settings(self) -> InputDiagnosticsSettings:
        return self._input_diagnostics_settings

    def update_input_diagnostics_settings(
        self,
        show_stream_warnings: Optional[bool] = None,
        save_diagnostics_in_manifest: Optional[bool] = None,
        provider_fallback: Optional[str] = None,
    ) -> None:
        changed = False
        settings = self._input_diagnostics_settings
        for field_name, value in {
            "show_stream_warnings": show_stream_warnings,
            "save_diagnostics_in_manifest": save_diagnostics_in_manifest,
        }.items():
            if value is not None and bool(value) != getattr(settings, field_name):
                setattr(settings, field_name, bool(value))
                changed = True

        if provider_fallback is not None:
            raw_policy = str(provider_fallback or "").strip().lower()
            normalized_policy = normalize_input_provider_fallback_policy(
                provider_fallback
            )
            if raw_policy not in INPUT_PROVIDER_FALLBACK_POLICIES:
                self._report_invalid_choice(
                    key="capture.input_diagnostics.provider_fallback",
                    value=raw_policy,
                    fallback_value=normalized_policy,
                )
            if normalized_policy != settings.provider_fallback:
                settings.provider_fallback = normalized_policy
                changed = True

        if changed:
            self.input_diagnostics_settings_changed.emit(settings)
            logger.info("Input diagnostics settings updated: %s", settings)
            self._save_to_file()

    def get_timeline_settings(self) -> dict:
        """Expose capture-owned action timeline settings to the CV timeline bridge."""
        return {
            "show_action_track": self._action_timeline_settings.show_action_track,
            "show_derived_before": (
                self._action_timeline_settings.show_derived_before
            ),
            "show_quality_warnings": (
                self._action_timeline_settings.show_quality_warnings
            ),
        }

    @property
    def privacy_settings(self) -> CapturePrivacySettings:
        return self._privacy_settings

    def update_privacy_settings(
        self,
        redaction_enabled: Optional[bool] = None,
    ) -> None:
        changed = False
        settings = self._privacy_settings
        if (
            redaction_enabled is not None
            and bool(redaction_enabled) != settings.redaction_enabled
        ):
            settings.redaction_enabled = bool(redaction_enabled)
            changed = True

        if changed:
            self.privacy_settings_changed.emit(settings)
            logger.info("Capture privacy settings updated: %s", settings)
            self._save_to_file()

    @property
    def action_cv_consumer_settings(self) -> ActionCvConsumerSettings:
        return self._action_cv_consumer_settings

    def update_action_cv_consumer_settings(
        self,
        delegate_labeling_llm: Optional[bool] = None,
        auto_run_on_recording_stop: Optional[bool] = None,
        cache_llm_responses_on_disk: Optional[bool] = None,
        method_catalog_profile: Optional[str] = None,
        image_privacy_mode: Optional[str] = None,
        max_images_per_action: Optional[int] = None,
        llm_response_contract: Optional[str] = None,
        execute_llm_plans: Optional[bool] = None,
        llm_queue_retry_count: Optional[int] = None,
        roi_hint_size_px: Optional[int] = None,
        redaction_padding_px: Optional[int] = None,
        descriptor_detail_level: Optional[str] = None,
        include_future_search_recommendation: Optional[bool] = None,
        include_alternative_methods: Optional[bool] = None,
        require_review_default: Optional[bool] = None,
    ) -> None:
        changed = False
        settings = self._action_cv_consumer_settings

        bool_updates = {
            "delegate_labeling_llm": delegate_labeling_llm,
            "auto_run_on_recording_stop": auto_run_on_recording_stop,
            "cache_llm_responses_on_disk": cache_llm_responses_on_disk,
            "execute_llm_plans": execute_llm_plans,
            "include_future_search_recommendation": include_future_search_recommendation,
            "include_alternative_methods": include_alternative_methods,
            "require_review_default": require_review_default,
        }
        for field_name, value in bool_updates.items():
            if value is not None and bool(value) != getattr(settings, field_name):
                setattr(settings, field_name, bool(value))
                changed = True

        if method_catalog_profile is not None:
            normalized_profile = normalize_action_cv_method_catalog_profile(
                method_catalog_profile
            )
            if normalized_profile != settings.method_catalog_profile:
                settings.method_catalog_profile = normalized_profile
                changed = True

        if image_privacy_mode is not None:
            raw_privacy = str(image_privacy_mode or "").strip().lower()
            normalized_privacy = normalize_action_cv_image_privacy_mode(
                image_privacy_mode
            )
            if raw_privacy not in ACTION_CV_IMAGE_PRIVACY_MODES:
                self._report_invalid_choice(
                    key="capture.action_cv.image_privacy_mode",
                    value=raw_privacy,
                    fallback_value=normalized_privacy,
                )
            if normalized_privacy != settings.image_privacy_mode:
                settings.image_privacy_mode = normalized_privacy
                changed = True

        if max_images_per_action is not None:
            normalized_max_images = max(1, min(10, int(max_images_per_action)))
            if normalized_max_images != settings.max_images_per_action:
                settings.max_images_per_action = normalized_max_images
                changed = True

        if llm_response_contract is not None:
            normalized_contract = normalize_action_cv_llm_response_contract(
                llm_response_contract
            )
            if normalized_contract != settings.llm_response_contract:
                settings.llm_response_contract = normalized_contract
                changed = True

        if descriptor_detail_level is not None:
            normalized_detail = normalize_action_cv_llm_descriptor_detail_level(
                descriptor_detail_level
            )
            if normalized_detail != settings.descriptor_detail_level:
                settings.descriptor_detail_level = normalized_detail
                changed = True

        int_updates = {
            "llm_queue_retry_count": (
                llm_queue_retry_count,
                0,
                5,
            ),
            "roi_hint_size_px": (
                roi_hint_size_px,
                32,
                1024,
            ),
            "redaction_padding_px": (
                redaction_padding_px,
                0,
                512,
            ),
        }
        for field_name, update in int_updates.items():
            value, minimum, maximum = update
            if value is None:
                continue
            normalized_value = max(minimum, min(maximum, int(value)))
            if normalized_value != getattr(settings, field_name):
                setattr(settings, field_name, normalized_value)
                changed = True

        if changed:
            self.action_cv_consumer_settings_changed.emit(settings)
            logger.info("Action CV consumer settings updated: %s", settings)
            self._save_to_file()

    def get_settings_dict(self) -> dict:
        return {
            "fps": self._fps,
            "recording_strategy": self._recording_strategy,
            "buffer_settings": {
                "size_mb": self._buffer_settings.size_mb,
            },
            "export_settings": {
                "auto_save": self._export_settings.auto_save,
                "auto_save_interval": self._export_settings.auto_save_interval,
                "png_compression_level": self._export_settings.png_compression_level,
                "png_strip_alpha": self._export_settings.png_strip_alpha,
                "jpg_quality": self._export_settings.jpg_quality,
            },
            "playback_settings": {
                "speed": self._playback_settings.speed,
                "loop": self._playback_settings.loop,
            },
            "source_settings": {
                "source_type": self._source_settings.source_type,
                "source_path": self._source_settings.source_path,
                "source_paths": list(self._source_settings.source_paths),
                "source_last_directory": self._source_settings.source_last_directory,
                "stream_url": self._source_settings.stream_url,
                "camera_index": self._source_settings.camera_index,
                "backend": self._source_settings.backend,
                "auto_start_stream": self._source_settings.auto_start_stream,
            },
            "capture_scope_settings": self._capture_scope_settings.to_dict(),
            "image_series_settings": {
                "format": self._image_series_settings.format,
                "png_compression_level": self._image_series_settings.png_compression_level,
                "jpg_quality": self._image_series_settings.jpg_quality,
                "grayscale": self._image_series_settings.grayscale,
                "channel": self._image_series_settings.channel,
                "strip_alpha": self._image_series_settings.strip_alpha,
                "max_frames": self._image_series_settings.max_frames,
                "auto_cleanup": self._image_series_settings.auto_cleanup,
                "filename_template": self._image_series_settings.filename_template,
            },
            "user_action_logging_settings": {
                "enabled": self._user_action_logging_settings.enabled,
                "summary_document": (
                    self._user_action_logging_settings.summary_document
                ),
                "full_document": self._user_action_logging_settings.full_document,
                "mouse_moves_in_full_document": (
                    self._user_action_logging_settings.mouse_moves_in_full_document
                ),
                "poll_interval_ms": (
                    self._user_action_logging_settings.poll_interval_ms
                ),
                "provider": self._user_action_logging_settings.provider,
            },
            "action_sequence_settings": {
                "enabled": self._action_sequence_settings.enabled,
                "capture_on_mouse_down": (
                    self._action_sequence_settings.capture_on_mouse_down
                ),
                "capture_on_mouse_up": (
                    self._action_sequence_settings.capture_on_mouse_up
                ),
                "capture_on_mouse_click": (
                    self._action_sequence_settings.capture_on_mouse_click
                ),
                "capture_on_key_down": (
                    self._action_sequence_settings.capture_on_key_down
                ),
                "capture_on_key_up": self._action_sequence_settings.capture_on_key_up,
                "capture_on_key_click": (
                    self._action_sequence_settings.capture_on_key_click
                ),
                "capture_session_start_frame": (
                    self._action_sequence_settings.capture_session_start_frame
                ),
                "capture_session_stop_frame": (
                    self._action_sequence_settings.capture_session_stop_frame
                ),
                "capture_before_strategy": (
                    self._action_sequence_settings.capture_before_strategy
                ),
                "capture_after_delay_ms": (
                    self._action_sequence_settings.capture_after_delay_ms
                ),
                "capture_state_change_delay_ms": (
                    self._action_sequence_settings.capture_state_change_delay_ms
                ),
                "max_frames_per_action": (
                    self._action_sequence_settings.max_frames_per_action
                ),
                "min_ms_between_action_frames": (
                    self._action_sequence_settings.min_ms_between_action_frames
                ),
                "ring_buffer_interval_ms": (
                    self._action_sequence_settings.ring_buffer_interval_ms
                ),
                "ring_buffer_max_age_ms": (
                    self._action_sequence_settings.ring_buffer_max_age_ms
                ),
                "classify_mouse_clicks": (
                    self._action_sequence_settings.classify_mouse_clicks
                ),
                "mouse_click_max_duration_ms": (
                    self._action_sequence_settings.mouse_click_max_duration_ms
                ),
                "classify_key_clicks": (
                    self._action_sequence_settings.classify_key_clicks
                ),
                "key_click_max_duration_ms": (
                    self._action_sequence_settings.key_click_max_duration_ms
                ),
                "group_key_repeats": self._action_sequence_settings.group_key_repeats,
                "group_text_input": self._action_sequence_settings.group_text_input,
                "include_pointer_move_markers": (
                    self._action_sequence_settings.include_pointer_move_markers
                ),
                "include_mouse_move_frames": (
                    self._action_sequence_settings.include_mouse_move_frames
                ),
                "show_overlay": self._action_sequence_settings.show_overlay,
                "overlay_notice_seconds": self._action_sequence_settings.overlay_notice_seconds,
                "folder_path": self._action_sequence_settings.folder_path,
                "folder_machine": self._action_sequence_settings.folder_machine,
                "frame_filename_template": (
                    self._action_sequence_settings.frame_filename_template
                ),
            },
            "automation_context_settings": {
                "enabled": self._automation_context_settings.enabled,
                "capture_windows_ui": (
                    self._automation_context_settings.capture_windows_ui
                ),
                "write_raw_events": (
                    self._automation_context_settings.write_raw_events
                ),
                "write_agent_context": (
                    self._automation_context_settings.write_agent_context
                ),
                "agent_export_mode": (
                    self._automation_context_settings.agent_export_mode
                ),
            },
            "action_timeline_settings": {
                "show_action_track": self._action_timeline_settings.show_action_track,
                "show_derived_before": (
                    self._action_timeline_settings.show_derived_before
                ),
                "show_quality_warnings": (
                    self._action_timeline_settings.show_quality_warnings
                ),
                "bound_data_delete_policy": (
                    self._action_timeline_settings.bound_data_delete_policy
                ),
                "reorder_on_grouping": (
                    self._action_timeline_settings.reorder_on_grouping
                ),
            },
            "input_diagnostics_settings": {
                "show_stream_warnings": (
                    self._input_diagnostics_settings.show_stream_warnings
                ),
                "save_diagnostics_in_manifest": (
                    self._input_diagnostics_settings.save_diagnostics_in_manifest
                ),
                "provider_fallback": (
                    self._input_diagnostics_settings.provider_fallback
                ),
            },
            "privacy_settings": {
                "redaction_enabled": self._privacy_settings.redaction_enabled,
            },
            "action_cv_consumer_settings": {
                "delegate_labeling_llm": (
                    self._action_cv_consumer_settings.delegate_labeling_llm
                ),
                "auto_run_on_recording_stop": (
                    self._action_cv_consumer_settings.auto_run_on_recording_stop
                ),
                "cache_llm_responses_on_disk": (
                    self._action_cv_consumer_settings.cache_llm_responses_on_disk
                ),
                "method_catalog_profile": (
                    self._action_cv_consumer_settings.method_catalog_profile
                ),
                "image_privacy_mode": (
                    self._action_cv_consumer_settings.image_privacy_mode
                ),
                "max_images_per_action": (
                    self._action_cv_consumer_settings.max_images_per_action
                ),
                "llm_response_contract": (
                    self._action_cv_consumer_settings.llm_response_contract
                ),
                "execute_llm_plans": (
                    self._action_cv_consumer_settings.execute_llm_plans
                ),
                "llm_queue_retry_count": (
                    self._action_cv_consumer_settings.llm_queue_retry_count
                ),
                "roi_hint_size_px": (
                    self._action_cv_consumer_settings.roi_hint_size_px
                ),
                "redaction_padding_px": (
                    self._action_cv_consumer_settings.redaction_padding_px
                ),
                "descriptor_detail_level": (
                    self._action_cv_consumer_settings.descriptor_detail_level
                ),
                "include_future_search_recommendation": (
                    self._action_cv_consumer_settings.include_future_search_recommendation
                ),
                "include_alternative_methods": (
                    self._action_cv_consumer_settings.include_alternative_methods
                ),
                "require_review_default": (
                    self._action_cv_consumer_settings.require_review_default
                ),
            },
        }

    def load_from_dict(self, settings: dict):
        if "fps" in settings:
            self.fps = settings["fps"]

        if "recording_strategy" in settings:
            self.set_recording_strategy(settings["recording_strategy"])

        if "buffer_settings" in settings:
            buffer = settings["buffer_settings"]
            self.update_buffer_settings(
                size_mb=buffer.get("size_mb"),
            )

        if "export_settings" in settings:
            export = settings["export_settings"]
            self.update_export_settings(
                auto_save=export.get("auto_save"),
                auto_save_interval=export.get("auto_save_interval"),
                png_compression_level=export.get("png_compression_level"),
                png_strip_alpha=export.get("png_strip_alpha"),
                jpg_quality=export.get("jpg_quality"),
            )

        if "playback_settings" in settings:
            playback = settings["playback_settings"]
            self.update_playback_settings(
                speed=playback.get("speed"),
                loop=playback.get("loop"),
            )

        if "source_settings" in settings:
            source = settings["source_settings"]
            self.update_source_settings(
                source_type=source.get("source_type"),
                source_path=source.get("source_path"),
                source_paths=source.get("source_paths"),
                source_last_directory=source.get("source_last_directory"),
                stream_url=source.get("stream_url"),
                camera_index=source.get("camera_index"),
                backend=source.get("backend"),
                auto_start_stream=source.get("auto_start_stream"),
            )

        if "capture_scope_settings" in settings:
            capture_scope = settings["capture_scope_settings"]
            self.update_capture_scope_settings(
                mode=capture_scope.get("mode"),
                window_hint=capture_scope.get("window_hint"),
                monitor_device_name=capture_scope.get("monitor_device_name"),
                window_capture_cursor=capture_scope.get("window_capture_cursor"),
            )

        if "image_series_settings" in settings:
            image_series = settings["image_series_settings"]
            self.update_image_series_settings(
                format=image_series.get("format"),
                png_compression_level=image_series.get("png_compression_level"),
                jpg_quality=image_series.get("jpg_quality"),
                grayscale=image_series.get("grayscale"),
                channel=image_series.get("channel"),
                strip_alpha=image_series.get("strip_alpha"),
                max_frames=image_series.get("max_frames"),
                auto_cleanup=image_series.get("auto_cleanup"),
                filename_template=image_series.get("filename_template"),
            )

        if "user_action_logging_settings" in settings:
            user_actions = settings["user_action_logging_settings"]
            self.update_user_action_logging_settings(
                enabled=user_actions.get("enabled"),
                summary_document=user_actions.get("summary_document"),
                full_document=user_actions.get("full_document"),
                mouse_moves_in_full_document=user_actions.get(
                    "mouse_moves_in_full_document"
                ),
                poll_interval_ms=user_actions.get("poll_interval_ms"),
                provider=user_actions.get("provider"),
            )

        if "action_sequence_settings" in settings:
            action_sequence = settings["action_sequence_settings"]
            self.update_action_sequence_settings(
                enabled=action_sequence.get("enabled"),
                capture_on_mouse_down=action_sequence.get("capture_on_mouse_down"),
                capture_on_mouse_up=action_sequence.get("capture_on_mouse_up"),
                capture_on_mouse_click=action_sequence.get("capture_on_mouse_click"),
                capture_on_key_down=action_sequence.get("capture_on_key_down"),
                capture_on_key_up=action_sequence.get("capture_on_key_up"),
                capture_on_key_click=action_sequence.get("capture_on_key_click"),
                capture_session_start_frame=action_sequence.get(
                    "capture_session_start_frame"
                ),
                capture_session_stop_frame=action_sequence.get(
                    "capture_session_stop_frame"
                ),
                capture_before_strategy=action_sequence.get(
                    "capture_before_strategy"
                ),
                capture_after_delay_ms=action_sequence.get(
                    "capture_after_delay_ms"
                ),
                capture_state_change_delay_ms=action_sequence.get(
                    "capture_state_change_delay_ms"
                ),
                max_frames_per_action=action_sequence.get("max_frames_per_action"),
                min_ms_between_action_frames=action_sequence.get(
                    "min_ms_between_action_frames"
                ),
                ring_buffer_interval_ms=action_sequence.get(
                    "ring_buffer_interval_ms"
                ),
                ring_buffer_max_age_ms=action_sequence.get("ring_buffer_max_age_ms"),
                classify_mouse_clicks=action_sequence.get("classify_mouse_clicks"),
                mouse_click_max_duration_ms=action_sequence.get(
                    "mouse_click_max_duration_ms"
                ),
                classify_key_clicks=action_sequence.get("classify_key_clicks"),
                key_click_max_duration_ms=action_sequence.get(
                    "key_click_max_duration_ms"
                ),
                group_key_repeats=action_sequence.get("group_key_repeats"),
                group_text_input=action_sequence.get("group_text_input"),
                include_pointer_move_markers=action_sequence.get(
                    "include_pointer_move_markers"
                ),
                include_mouse_move_frames=action_sequence.get(
                    "include_mouse_move_frames"
                ),
                show_overlay=action_sequence.get("show_overlay"),
                overlay_notice_seconds=action_sequence.get("overlay_notice_seconds"),
                folder_path=action_sequence.get("folder_path"),
                folder_machine=action_sequence.get("folder_machine"),
                frame_filename_template=action_sequence.get(
                    "frame_filename_template"
                ),
            )

        if "automation_context_settings" in settings:
            automation_context = settings["automation_context_settings"]
            self.update_automation_context_settings(
                enabled=automation_context.get("enabled"),
                capture_windows_ui=automation_context.get("capture_windows_ui"),
                write_raw_events=automation_context.get("write_raw_events"),
                write_agent_context=automation_context.get("write_agent_context"),
                agent_export_mode=automation_context.get("agent_export_mode"),
            )

        if "action_timeline_settings" in settings:
            action_timeline = settings["action_timeline_settings"]
            self.update_action_timeline_settings(
                show_action_track=action_timeline.get("show_action_track"),
                show_derived_before=action_timeline.get("show_derived_before"),
                show_quality_warnings=action_timeline.get("show_quality_warnings"),
                bound_data_delete_policy=action_timeline.get(
                    "bound_data_delete_policy"
                ),
                reorder_on_grouping=action_timeline.get("reorder_on_grouping"),
            )

        if "input_diagnostics_settings" in settings:
            input_diagnostics = settings["input_diagnostics_settings"]
            self.update_input_diagnostics_settings(
                show_stream_warnings=input_diagnostics.get("show_stream_warnings"),
                save_diagnostics_in_manifest=input_diagnostics.get(
                    "save_diagnostics_in_manifest"
                ),
                provider_fallback=input_diagnostics.get("provider_fallback"),
            )

        if "privacy_settings" in settings:
            privacy = settings["privacy_settings"]
            self.update_privacy_settings(
                redaction_enabled=privacy.get("redaction_enabled"),
            )

        if "action_cv_consumer_settings" in settings:
            action_cv = settings["action_cv_consumer_settings"]
            self.update_action_cv_consumer_settings(
                delegate_labeling_llm=action_cv.get("delegate_labeling_llm"),
                auto_run_on_recording_stop=action_cv.get(
                    "auto_run_on_recording_stop"
                ),
                cache_llm_responses_on_disk=action_cv.get(
                    "cache_llm_responses_on_disk"
                ),
                method_catalog_profile=action_cv.get("method_catalog_profile"),
                image_privacy_mode=action_cv.get("image_privacy_mode"),
                max_images_per_action=action_cv.get("max_images_per_action"),
                llm_response_contract=action_cv.get("llm_response_contract"),
                execute_llm_plans=action_cv.get("execute_llm_plans"),
                llm_queue_retry_count=action_cv.get("llm_queue_retry_count"),
                roi_hint_size_px=action_cv.get("roi_hint_size_px"),
                redaction_padding_px=action_cv.get("redaction_padding_px"),
                descriptor_detail_level=action_cv.get("descriptor_detail_level"),
                include_future_search_recommendation=action_cv.get(
                    "include_future_search_recommendation"
                ),
                include_alternative_methods=action_cv.get("include_alternative_methods"),
                require_review_default=action_cv.get("require_review_default"),
            )

        logger.info("Capture settings loaded from dict")

    def _report_settings_issue(
        self,
        *,
        key: str,
        message: str,
        reason: str,
        details: str = "",
        fallback_value=None,
        severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
        path: str | Path | None = None,
    ) -> None:
        report_settings_issue(
            SettingsIssue(
                key=key,
                owner="screen_selector.capture",
                store="CaptureSettings",
                path=str(path or self._settings_store_path),
                reason=reason,
                message=message,
                details=details,
                fallback_value=fallback_value,
                severity=severity,
                user_action=(
                    QCoreApplication.translate(
                        "CaptureMessages",
                        "Проверьте файл настроек захвата или сбросьте настройки захвата.",
                    )
                ),
            )
        )

    def _report_invalid_choice(
        self,
        *,
        key: str,
        value: str,
        fallback_value: str,
    ) -> None:
        self._report_settings_issue(
            key=key,
            message=QCoreApplication.translate(
                "CaptureMessages",
                "Некорректная настройка захвата заблокирована.",
            ),
            reason="invalid_security_or_provider_choice",
            details=f"value={value!r}",
            fallback_value=fallback_value,
        )

    def _load_settings(self):
        try:
            self._loading = True
            self._reset_legacy_settings_files_if_present()
            self.load_from_dict(self._load_from_settings_manager())
        except Exception as exc:
            logger.exception("Failed to load capture settings")
            self._report_settings_issue(
                key="capture.settings.load",
                message=(
                    QCoreApplication.translate(
                        "CaptureMessages",
                        "Не удалось загрузить настройки захвата. Используются значения по "
                        "умолчанию.",
                    )
                ),
                reason="default_fallback",
                details=QCoreApplication.translate(
                    "CaptureMessages",
                    "Store: {settings_store_path}\n"
                    "Ошибка: {exc}",
                ).format(settings_store_path=self._settings_store_path, exc=exc),
                fallback_value="capture settings defaults",
            )
        finally:
            self._loading = False

    def _load_from_settings_manager(self) -> dict:
        defaults = self.get_settings_dict()
        manager = self._settings_manager
        if manager is None:
            self._report_missing_settings_backend_once()
            return defaults
        buffer_defaults = defaults["buffer_settings"]
        export_defaults = defaults["export_settings"]
        playback_defaults = defaults["playback_settings"]
        source_defaults = defaults["source_settings"]
        capture_scope_defaults = defaults["capture_scope_settings"]
        image_series_defaults = defaults["image_series_settings"]
        user_action_defaults = defaults["user_action_logging_settings"]
        action_sequence_defaults = defaults["action_sequence_settings"]
        automation_context_defaults = defaults["automation_context_settings"]
        action_timeline_defaults = defaults["action_timeline_settings"]
        input_diagnostics_defaults = defaults["input_diagnostics_settings"]
        privacy_defaults = defaults["privacy_settings"]
        action_cv_defaults = defaults["action_cv_consumer_settings"]
        return {
            "fps": manager.get_setting(
                "capture.fps",
                defaults["fps"],
                expected_type=int,
            ),
            "recording_strategy": manager.get_setting(
                "capture.recording_strategy",
                defaults["recording_strategy"],
                expected_type=str,
            ),
            "buffer_settings": {
                "size_mb": manager.get_setting(
                    "capture.buffer.size_mb",
                    buffer_defaults["size_mb"],
                    expected_type=int,
                ),
            },
            "export_settings": {
                "auto_save": manager.get_setting(
                    "capture.export.auto_save",
                    export_defaults["auto_save"],
                    expected_type=bool,
                ),
                "auto_save_interval": manager.get_setting(
                    "capture.export.auto_save_interval",
                    export_defaults["auto_save_interval"],
                    expected_type=int,
                ),
                "png_compression_level": manager.get_setting(
                    "capture.export.png_compression_level",
                    export_defaults["png_compression_level"],
                    expected_type=int,
                ),
                "png_strip_alpha": manager.get_setting(
                    "capture.export.png_strip_alpha",
                    export_defaults["png_strip_alpha"],
                    expected_type=bool,
                ),
                "jpg_quality": manager.get_setting(
                    "capture.export.jpg_quality",
                    export_defaults["jpg_quality"],
                    expected_type=int,
                ),
            },
            "playback_settings": {
                "speed": manager.get_setting(
                    "capture.playback.speed",
                    playback_defaults["speed"],
                    expected_type=float,
                ),
                "loop": manager.get_setting(
                    "capture.playback.loop",
                    playback_defaults["loop"],
                    expected_type=bool,
                ),
            },
            "source_settings": {
                "source_type": manager.get_setting(
                    "capture.source.source_type",
                    source_defaults["source_type"],
                    expected_type=str,
                ),
                "source_path": manager.get_setting(
                    "capture.source.source_path",
                    source_defaults["source_path"],
                    expected_type=str,
                ),
                "source_paths": manager.get_setting(
                    "capture.source.source_paths",
                    source_defaults["source_paths"],
                ),
                "source_last_directory": manager.get_setting(
                    "capture.source.source_last_directory",
                    source_defaults["source_last_directory"],
                    expected_type=str,
                ),
                "stream_url": manager.get_setting(
                    "capture.source.stream_url",
                    source_defaults["stream_url"],
                    expected_type=str,
                ),
                "camera_index": manager.get_setting(
                    "capture.source.camera_index",
                    source_defaults["camera_index"],
                    expected_type=int,
                ),
                "backend": manager.get_setting(
                    "capture.source.backend",
                    source_defaults["backend"],
                    expected_type=str,
                ),
                "auto_start_stream": manager.get_setting(
                    "capture.source.auto_start_stream",
                    source_defaults["auto_start_stream"],
                    expected_type=bool,
                ),
            },
            "capture_scope_settings": {
                "mode": manager.get_setting(
                    "capture.scope.mode",
                    capture_scope_defaults["mode"],
                    expected_type=str,
                ),
                "window_hint": manager.get_setting(
                    "capture.scope.window_hint",
                    capture_scope_defaults["window_hint"],
                ),
                "monitor_device_name": manager.get_setting(
                    "capture.scope.monitor_device_name",
                    capture_scope_defaults["monitor_device_name"],
                    expected_type=str,
                ),
                "window_capture_cursor": manager.get_setting(
                    "capture.scope.window_capture_cursor",
                    capture_scope_defaults["window_capture_cursor"],
                    expected_type=bool,
                ),
            },
            "image_series_settings": {
                "format": manager.get_setting(
                    "capture.image_series.format",
                    image_series_defaults["format"],
                    expected_type=str,
                ),
                "png_compression_level": manager.get_setting(
                    "capture.image_series.png_compression_level",
                    image_series_defaults["png_compression_level"],
                    expected_type=int,
                ),
                "jpg_quality": manager.get_setting(
                    "capture.image_series.jpg_quality",
                    image_series_defaults["jpg_quality"],
                    expected_type=int,
                ),
                "grayscale": manager.get_setting(
                    "capture.image_series.grayscale",
                    image_series_defaults["grayscale"],
                    expected_type=bool,
                ),
                "channel": manager.get_setting(
                    "capture.image_series.channel",
                    image_series_defaults["channel"],
                    expected_type=str,
                ),
                "strip_alpha": manager.get_setting(
                    "capture.image_series.strip_alpha",
                    image_series_defaults["strip_alpha"],
                    expected_type=bool,
                ),
                "max_frames": manager.get_setting(
                    "capture.image_series.max_frames",
                    image_series_defaults["max_frames"],
                    expected_type=int,
                ),
                "auto_cleanup": manager.get_setting(
                    "capture.image_series.auto_cleanup",
                    image_series_defaults["auto_cleanup"],
                    expected_type=bool,
                ),
                "filename_template": manager.get_setting(
                    "capture.image_series.filename_template",
                    image_series_defaults["filename_template"],
                    expected_type=str,
                ),
            },
            "user_action_logging_settings": {
                "enabled": manager.get_setting(
                    "capture.user_actions.enabled",
                    user_action_defaults["enabled"],
                    expected_type=bool,
                ),
                "summary_document": manager.get_setting(
                    "capture.user_actions.summary_document",
                    user_action_defaults["summary_document"],
                    expected_type=bool,
                ),
                "full_document": manager.get_setting(
                    "capture.user_actions.full_document",
                    user_action_defaults["full_document"],
                    expected_type=bool,
                ),
                "mouse_moves_in_full_document": manager.get_setting(
                    "capture.user_actions.mouse_moves_in_full_document",
                    user_action_defaults["mouse_moves_in_full_document"],
                    expected_type=bool,
                ),
                "poll_interval_ms": manager.get_setting(
                    "capture.user_actions.poll_interval_ms",
                    user_action_defaults["poll_interval_ms"],
                    expected_type=int,
                ),
                "provider": manager.get_setting(
                    "capture.user_actions.provider",
                    user_action_defaults["provider"],
                    expected_type=str,
                ),
            },
            "action_sequence_settings": {
                "enabled": manager.get_setting(
                    "capture.action_sequence.enabled",
                    action_sequence_defaults["enabled"],
                    expected_type=bool,
                ),
                "capture_on_mouse_down": manager.get_setting(
                    "capture.action_sequence.capture_on_mouse_down",
                    action_sequence_defaults["capture_on_mouse_down"],
                    expected_type=bool,
                ),
                "capture_on_mouse_up": manager.get_setting(
                    "capture.action_sequence.capture_on_mouse_up",
                    action_sequence_defaults["capture_on_mouse_up"],
                    expected_type=bool,
                ),
                "capture_on_mouse_click": manager.get_setting(
                    "capture.action_sequence.capture_on_mouse_click",
                    action_sequence_defaults["capture_on_mouse_click"],
                    expected_type=bool,
                ),
                "capture_on_key_down": manager.get_setting(
                    "capture.action_sequence.capture_on_key_down",
                    action_sequence_defaults["capture_on_key_down"],
                    expected_type=bool,
                ),
                "capture_on_key_up": manager.get_setting(
                    "capture.action_sequence.capture_on_key_up",
                    action_sequence_defaults["capture_on_key_up"],
                    expected_type=bool,
                ),
                "capture_on_key_click": manager.get_setting(
                    "capture.action_sequence.capture_on_key_click",
                    action_sequence_defaults["capture_on_key_click"],
                    expected_type=bool,
                ),
                "capture_session_start_frame": manager.get_setting(
                    "capture.action_sequence.capture_session_start_frame",
                    action_sequence_defaults["capture_session_start_frame"],
                    expected_type=bool,
                ),
                "capture_session_stop_frame": manager.get_setting(
                    "capture.action_sequence.capture_session_stop_frame",
                    action_sequence_defaults["capture_session_stop_frame"],
                    expected_type=bool,
                ),
                "capture_before_strategy": manager.get_setting(
                    "capture.action_sequence.capture_before_strategy",
                    action_sequence_defaults["capture_before_strategy"],
                    expected_type=str,
                ),
                "capture_after_delay_ms": manager.get_setting(
                    "capture.action_sequence.capture_after_delay_ms",
                    action_sequence_defaults["capture_after_delay_ms"],
                    expected_type=int,
                ),
                "capture_state_change_delay_ms": manager.get_setting(
                    "capture.action_sequence.capture_state_change_delay_ms",
                    action_sequence_defaults["capture_state_change_delay_ms"],
                    expected_type=int,
                ),
                "max_frames_per_action": manager.get_setting(
                    "capture.action_sequence.max_frames_per_action",
                    action_sequence_defaults["max_frames_per_action"],
                    expected_type=int,
                ),
                "min_ms_between_action_frames": manager.get_setting(
                    "capture.action_sequence.min_ms_between_action_frames",
                    action_sequence_defaults["min_ms_between_action_frames"],
                    expected_type=int,
                ),
                "ring_buffer_interval_ms": manager.get_setting(
                    "capture.action_sequence.ring_buffer_interval_ms",
                    action_sequence_defaults["ring_buffer_interval_ms"],
                    expected_type=int,
                ),
                "ring_buffer_max_age_ms": manager.get_setting(
                    "capture.action_sequence.ring_buffer_max_age_ms",
                    action_sequence_defaults["ring_buffer_max_age_ms"],
                    expected_type=int,
                ),
                "classify_mouse_clicks": manager.get_setting(
                    "capture.action_sequence.classify_mouse_clicks",
                    action_sequence_defaults["classify_mouse_clicks"],
                    expected_type=bool,
                ),
                "mouse_click_max_duration_ms": manager.get_setting(
                    "capture.action_sequence.mouse_click_max_duration_ms",
                    action_sequence_defaults["mouse_click_max_duration_ms"],
                    expected_type=int,
                ),
                "classify_key_clicks": manager.get_setting(
                    "capture.action_sequence.classify_key_clicks",
                    action_sequence_defaults["classify_key_clicks"],
                    expected_type=bool,
                ),
                "key_click_max_duration_ms": manager.get_setting(
                    "capture.action_sequence.key_click_max_duration_ms",
                    action_sequence_defaults["key_click_max_duration_ms"],
                    expected_type=int,
                ),
                "group_key_repeats": manager.get_setting(
                    "capture.action_sequence.group_key_repeats",
                    action_sequence_defaults["group_key_repeats"],
                    expected_type=bool,
                ),
                "group_text_input": manager.get_setting(
                    "capture.action_sequence.group_text_input",
                    action_sequence_defaults["group_text_input"],
                    expected_type=bool,
                ),
                "include_pointer_move_markers": manager.get_setting(
                    "capture.action_sequence.include_pointer_move_markers",
                    action_sequence_defaults["include_pointer_move_markers"],
                    expected_type=bool,
                ),
                "include_mouse_move_frames": manager.get_setting(
                    "capture.action_sequence.include_mouse_move_frames",
                    action_sequence_defaults["include_mouse_move_frames"],
                    expected_type=bool,
                ),
                "show_overlay": manager.get_setting(
                    "capture.action_sequence.show_overlay",
                    action_sequence_defaults["show_overlay"],
                    expected_type=bool,
                ),
                "overlay_notice_seconds": manager.get_setting(
                    "capture.action_sequence.overlay_notice_seconds",
                    action_sequence_defaults["overlay_notice_seconds"],
                    expected_type=int,
                ),
                "folder_path": manager.get_setting(
                    "capture.action_sequence.folder_path",
                    action_sequence_defaults["folder_path"],
                    expected_type=str,
                ),
                "folder_machine": manager.get_setting(
                    "capture.action_sequence.folder_machine",
                    action_sequence_defaults["folder_machine"],
                    expected_type=str,
                ),
                "frame_filename_template": manager.get_setting(
                    "capture.action_sequence.frame_filename_template",
                    action_sequence_defaults["frame_filename_template"],
                    expected_type=str,
                ),
            },
            "automation_context_settings": {
                "enabled": manager.get_setting(
                    "capture.automation_context.enabled",
                    automation_context_defaults["enabled"],
                    expected_type=bool,
                ),
                "capture_windows_ui": manager.get_setting(
                    "capture.automation_context.capture_windows_ui",
                    automation_context_defaults["capture_windows_ui"],
                    expected_type=bool,
                ),
                "write_raw_events": manager.get_setting(
                    "capture.automation_context.write_raw_events",
                    automation_context_defaults["write_raw_events"],
                    expected_type=bool,
                ),
                "write_agent_context": manager.get_setting(
                    "capture.automation_context.write_agent_context",
                    automation_context_defaults["write_agent_context"],
                    expected_type=bool,
                ),
                "agent_export_mode": manager.get_setting(
                    "capture.automation_context.agent_export_mode",
                    automation_context_defaults["agent_export_mode"],
                    expected_type=str,
                ),
            },
            "action_timeline_settings": {
                "show_action_track": manager.get_setting(
                    "capture.timeline.show_action_track",
                    action_timeline_defaults["show_action_track"],
                    expected_type=bool,
                ),
                "show_derived_before": manager.get_setting(
                    "capture.timeline.show_derived_before",
                    action_timeline_defaults["show_derived_before"],
                    expected_type=bool,
                ),
                "show_quality_warnings": manager.get_setting(
                    "capture.timeline.show_quality_warnings",
                    action_timeline_defaults["show_quality_warnings"],
                    expected_type=bool,
                ),
                "bound_data_delete_policy": manager.get_setting(
                    "capture.timeline.bound_data_delete_policy",
                    action_timeline_defaults["bound_data_delete_policy"],
                    expected_type=str,
                ),
                "reorder_on_grouping": manager.get_setting(
                    "capture.timeline.reorder_on_grouping",
                    action_timeline_defaults["reorder_on_grouping"],
                    expected_type=bool,
                ),
            },
            "input_diagnostics_settings": {
                "show_stream_warnings": manager.get_setting(
                    "capture.input_diagnostics.show_stream_warnings",
                    input_diagnostics_defaults["show_stream_warnings"],
                    expected_type=bool,
                ),
                "save_diagnostics_in_manifest": manager.get_setting(
                    "capture.input_diagnostics.save_diagnostics_in_manifest",
                    input_diagnostics_defaults["save_diagnostics_in_manifest"],
                    expected_type=bool,
                ),
                "provider_fallback": manager.get_setting(
                    "capture.input_diagnostics.provider_fallback",
                    input_diagnostics_defaults["provider_fallback"],
                    expected_type=str,
                ),
            },
            "privacy_settings": {
                "redaction_enabled": manager.get_setting(
                    "capture.privacy.redaction_enabled",
                    privacy_defaults["redaction_enabled"],
                    expected_type=bool,
                ),
            },
            "action_cv_consumer_settings": {
                "delegate_labeling_llm": manager.get_setting(
                    "capture.action_cv.delegate_labeling_llm",
                    action_cv_defaults["delegate_labeling_llm"],
                    expected_type=bool,
                ),
                "auto_run_on_recording_stop": manager.get_setting(
                    "capture.action_cv.auto_run_on_recording_stop",
                    action_cv_defaults["auto_run_on_recording_stop"],
                    expected_type=bool,
                ),
                "cache_llm_responses_on_disk": manager.get_setting(
                    "capture.action_cv.cache_llm_responses_on_disk",
                    action_cv_defaults["cache_llm_responses_on_disk"],
                    expected_type=bool,
                ),
                "method_catalog_profile": manager.get_setting(
                    "capture.action_cv.method_catalog_profile",
                    action_cv_defaults["method_catalog_profile"],
                    expected_type=str,
                ),
                "image_privacy_mode": manager.get_setting(
                    "capture.action_cv.image_privacy_mode",
                    action_cv_defaults["image_privacy_mode"],
                    expected_type=str,
                ),
                "max_images_per_action": manager.get_setting(
                    "capture.action_cv.max_images_per_action",
                    action_cv_defaults["max_images_per_action"],
                    expected_type=int,
                ),
                "llm_response_contract": manager.get_setting(
                    "capture.action_cv.llm_response_contract",
                    action_cv_defaults["llm_response_contract"],
                    expected_type=str,
                ),
                "execute_llm_plans": manager.get_setting(
                    "capture.action_cv.execute_llm_plans",
                    action_cv_defaults["execute_llm_plans"],
                    expected_type=bool,
                ),
                "llm_queue_retry_count": manager.get_setting(
                    "capture.action_cv.llm_queue_retry_count",
                    action_cv_defaults["llm_queue_retry_count"],
                    expected_type=int,
                ),
                "roi_hint_size_px": manager.get_setting(
                    "capture.action_cv.roi_hint_size_px",
                    action_cv_defaults["roi_hint_size_px"],
                    expected_type=int,
                ),
                "redaction_padding_px": manager.get_setting(
                    "capture.action_cv.redaction_padding_px",
                    action_cv_defaults["redaction_padding_px"],
                    expected_type=int,
                ),
                "descriptor_detail_level": manager.get_setting(
                    "capture.action_cv.descriptor_detail_level",
                    action_cv_defaults["descriptor_detail_level"],
                    expected_type=str,
                ),
                "include_future_search_recommendation": manager.get_setting(
                    "capture.action_cv.include_future_search_recommendation",
                    action_cv_defaults["include_future_search_recommendation"],
                    expected_type=bool,
                ),
                "include_alternative_methods": manager.get_setting(
                    "capture.action_cv.include_alternative_methods",
                    action_cv_defaults["include_alternative_methods"],
                    expected_type=bool,
                ),
                "require_review_default": manager.get_setting(
                    "capture.action_cv.require_review_default",
                    action_cv_defaults["require_review_default"],
                    expected_type=bool,
                ),
            },
        }

    def _save_to_file(self) -> bool:
        if self._loading:
            return False
        try:
            manager = self._settings_manager
            if manager is None:
                self._report_missing_settings_backend_once()
                return False
            missing = object()
            for key, value in _provider_values(self.get_settings_dict()):
                if key not in self._pending_persistence_keys and manager.get_setting(key, missing) == value:
                    continue
                # The shared manager can apply a failed write in memory. Keep
                # that key pending so equality cannot hide an unsaved value.
                self._pending_persistence_keys.add(key)
                if manager.set_setting(key, value) is False:
                    self._report_settings_issue(
                        key="capture.settings.save",
                        message=QCoreApplication.translate(
                            "CaptureMessages",
                            "Не удалось сохранить часть настроек захвата.",
                        ),
                        reason="save_failed",
                        details=(
                            QCoreApplication.translate(
                                "CaptureMessages",
                                "Store: {settings_store_path}\n"
                                "Ключ: {key}",
                            ).format(settings_store_path=self._settings_store_path, key=key)
                        ),
                    )
                    return False
                self._pending_persistence_keys.discard(key)
            return True
        except Exception as exc:
            logger.exception("Failed to save capture settings")
            self._report_settings_issue(
                key="capture.settings.save",
                message=QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось сохранить настройки захвата.",
                ),
                reason="save_failed",
                details=QCoreApplication.translate(
                    "CaptureMessages",
                    "Store: {settings_store_path}\n"
                    "Ошибка: {exc}",
                ).format(settings_store_path=self._settings_store_path, exc=exc),
            )
            return False

    def _report_missing_settings_backend_once(self) -> None:
        if self._missing_backend_issue_reported:
            return
        self._missing_backend_issue_reported = True
        self._report_settings_issue(
            key="capture.settings.backend_missing",
            message=(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Настройки захвата запущены без backend настроек. Изменения будут жить "
                    "только в памяти до закрытия окна.",
                )
            ),
            reason="settings_backend_missing",
            details=QCoreApplication.translate(
                "CaptureMessages",
                "CaptureSettings создан без injected settings_manager.",
            ),
            fallback_value="in-memory capture defaults",
            severity=SettingsIssueSeverity.WARNING,
        )

    def _reset_legacy_settings_files_if_present(self) -> None:
        self._reset_legacy_settings_file(
            self._legacy_settings_file,
            key="capture.settings.legacy_file",
            label="recording_tab_settings.json",
        )
        self._reset_legacy_settings_file(
            self._legacy_advanced_settings_file,
            key="capture.settings.legacy_advanced_file",
            label="advanced_settings.json",
        )

    def _reset_legacy_settings_file(
        self,
        path: Path,
        *,
        key: str,
        label: str,
    ) -> None:
        if not path.exists():
            return
        self._report_settings_issue(
            key=key,
            message=(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Устаревший файл {label} больше не используется. Настройки захвата "
                    "будут взяты из общей системы настроек.",
                ).format(label=label)
            ),
            reason="legacy_reset",
            details=QCoreApplication.translate("CaptureMessages", "Файл: {path}").format(path=path),
            fallback_value="capture provider settings",
            path=path,
        )
        try:
            path.unlink()
        except Exception as exc:
            logger.exception("Failed to delete legacy capture settings file")
            self._report_settings_issue(
                key=f"{key}.delete",
                message=QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось удалить устаревший файл {label}.",
                ).format(label=label),
                reason="delete_failed",
                details=QCoreApplication.translate(
                    "CaptureMessages",
                    "Файл: {path}\n"
                    "Ошибка: {exc}",
                ).format(path=path, exc=exc),
                path=path,
            )


def _provider_values(settings: dict) -> tuple[tuple[str, object], ...]:
    buffer_settings = settings["buffer_settings"]
    export_settings = settings["export_settings"]
    playback_settings = settings["playback_settings"]
    source_settings = settings["source_settings"]
    capture_scope_settings = settings["capture_scope_settings"]
    image_series_settings = settings["image_series_settings"]
    user_action_logging_settings = settings["user_action_logging_settings"]
    action_sequence_settings = settings["action_sequence_settings"]
    automation_context_settings = settings["automation_context_settings"]
    action_timeline_settings = settings["action_timeline_settings"]
    input_diagnostics_settings = settings["input_diagnostics_settings"]
    privacy_settings = settings["privacy_settings"]
    action_cv_consumer_settings = settings["action_cv_consumer_settings"]
    return (
        ("capture.fps", settings["fps"]),
        ("capture.recording_strategy", settings["recording_strategy"]),
        ("capture.buffer.size_mb", buffer_settings["size_mb"]),
        ("capture.export.auto_save", export_settings["auto_save"]),
        (
            "capture.export.auto_save_interval",
            export_settings["auto_save_interval"],
        ),
        (
            "capture.export.png_compression_level",
            export_settings["png_compression_level"],
        ),
        ("capture.export.png_strip_alpha", export_settings["png_strip_alpha"]),
        ("capture.export.jpg_quality", export_settings["jpg_quality"]),
        ("capture.playback.speed", playback_settings["speed"]),
        ("capture.playback.loop", playback_settings["loop"]),
        ("capture.source.source_type", source_settings["source_type"]),
        ("capture.source.source_path", source_settings["source_path"]),
        ("capture.source.source_paths", source_settings["source_paths"]),
        (
            "capture.source.source_last_directory",
            source_settings["source_last_directory"],
        ),
        ("capture.source.stream_url", source_settings["stream_url"]),
        ("capture.source.camera_index", source_settings["camera_index"]),
        ("capture.source.backend", source_settings["backend"]),
        (
            "capture.source.auto_start_stream",
            source_settings["auto_start_stream"],
        ),
        ("capture.scope.mode", capture_scope_settings["mode"]),
        ("capture.scope.window_hint", capture_scope_settings["window_hint"]),
        (
            "capture.scope.monitor_device_name",
            capture_scope_settings["monitor_device_name"],
        ),
        (
            "capture.scope.window_capture_cursor",
            capture_scope_settings["window_capture_cursor"],
        ),
        ("capture.image_series.format", image_series_settings["format"]),
        (
            "capture.image_series.png_compression_level",
            image_series_settings["png_compression_level"],
        ),
        ("capture.image_series.jpg_quality", image_series_settings["jpg_quality"]),
        ("capture.image_series.grayscale", image_series_settings["grayscale"]),
        ("capture.image_series.channel", image_series_settings["channel"]),
        ("capture.image_series.strip_alpha", image_series_settings["strip_alpha"]),
        ("capture.image_series.max_frames", image_series_settings["max_frames"]),
        ("capture.image_series.auto_cleanup", image_series_settings["auto_cleanup"]),
        (
            "capture.image_series.filename_template",
            image_series_settings["filename_template"],
        ),
        ("capture.user_actions.enabled", user_action_logging_settings["enabled"]),
        (
            "capture.user_actions.summary_document",
            user_action_logging_settings["summary_document"],
        ),
        (
            "capture.user_actions.full_document",
            user_action_logging_settings["full_document"],
        ),
        (
            "capture.user_actions.mouse_moves_in_full_document",
            user_action_logging_settings["mouse_moves_in_full_document"],
        ),
        (
            "capture.user_actions.poll_interval_ms",
            user_action_logging_settings["poll_interval_ms"],
        ),
        ("capture.user_actions.provider", user_action_logging_settings["provider"]),
        ("capture.action_sequence.enabled", action_sequence_settings["enabled"]),
        (
            "capture.action_sequence.capture_on_mouse_down",
            action_sequence_settings["capture_on_mouse_down"],
        ),
        (
            "capture.action_sequence.capture_on_mouse_up",
            action_sequence_settings["capture_on_mouse_up"],
        ),
        (
            "capture.action_sequence.capture_on_mouse_click",
            action_sequence_settings["capture_on_mouse_click"],
        ),
        (
            "capture.action_sequence.capture_on_key_down",
            action_sequence_settings["capture_on_key_down"],
        ),
        (
            "capture.action_sequence.capture_on_key_up",
            action_sequence_settings["capture_on_key_up"],
        ),
        (
            "capture.action_sequence.capture_on_key_click",
            action_sequence_settings["capture_on_key_click"],
        ),
        (
            "capture.action_sequence.capture_session_start_frame",
            action_sequence_settings["capture_session_start_frame"],
        ),
        (
            "capture.action_sequence.capture_session_stop_frame",
            action_sequence_settings["capture_session_stop_frame"],
        ),
        (
            "capture.action_sequence.capture_before_strategy",
            action_sequence_settings["capture_before_strategy"],
        ),
        (
            "capture.action_sequence.capture_after_delay_ms",
            action_sequence_settings["capture_after_delay_ms"],
        ),
        (
            "capture.action_sequence.capture_state_change_delay_ms",
            action_sequence_settings["capture_state_change_delay_ms"],
        ),
        (
            "capture.action_sequence.max_frames_per_action",
            action_sequence_settings["max_frames_per_action"],
        ),
        (
            "capture.action_sequence.min_ms_between_action_frames",
            action_sequence_settings["min_ms_between_action_frames"],
        ),
        (
            "capture.action_sequence.ring_buffer_interval_ms",
            action_sequence_settings["ring_buffer_interval_ms"],
        ),
        (
            "capture.action_sequence.ring_buffer_max_age_ms",
            action_sequence_settings["ring_buffer_max_age_ms"],
        ),
        (
            "capture.action_sequence.classify_mouse_clicks",
            action_sequence_settings["classify_mouse_clicks"],
        ),
        (
            "capture.action_sequence.mouse_click_max_duration_ms",
            action_sequence_settings["mouse_click_max_duration_ms"],
        ),
        (
            "capture.action_sequence.classify_key_clicks",
            action_sequence_settings["classify_key_clicks"],
        ),
        (
            "capture.action_sequence.key_click_max_duration_ms",
            action_sequence_settings["key_click_max_duration_ms"],
        ),
        (
            "capture.action_sequence.group_key_repeats",
            action_sequence_settings["group_key_repeats"],
        ),
        (
            "capture.action_sequence.group_text_input",
            action_sequence_settings["group_text_input"],
        ),
        (
            "capture.action_sequence.include_pointer_move_markers",
            action_sequence_settings["include_pointer_move_markers"],
        ),
        (
            "capture.action_sequence.include_mouse_move_frames",
            action_sequence_settings["include_mouse_move_frames"],
        ),
        (
            "capture.action_sequence.show_overlay",
            action_sequence_settings["show_overlay"],
        ),
        (
            "capture.action_sequence.overlay_notice_seconds",
            action_sequence_settings["overlay_notice_seconds"],
        ),
        (
            "capture.action_sequence.folder_path",
            action_sequence_settings["folder_path"],
        ),
        (
            "capture.action_sequence.folder_machine",
            action_sequence_settings["folder_machine"],
        ),
        (
            "capture.action_sequence.frame_filename_template",
            action_sequence_settings["frame_filename_template"],
        ),
        (
            "capture.automation_context.enabled",
            automation_context_settings["enabled"],
        ),
        (
            "capture.automation_context.capture_windows_ui",
            automation_context_settings["capture_windows_ui"],
        ),
        (
            "capture.automation_context.write_raw_events",
            automation_context_settings["write_raw_events"],
        ),
        (
            "capture.automation_context.write_agent_context",
            automation_context_settings["write_agent_context"],
        ),
        (
            "capture.automation_context.agent_export_mode",
            automation_context_settings["agent_export_mode"],
        ),
        (
            "capture.timeline.show_action_track",
            action_timeline_settings["show_action_track"],
        ),
        (
            "capture.timeline.show_derived_before",
            action_timeline_settings["show_derived_before"],
        ),
        (
            "capture.timeline.show_quality_warnings",
            action_timeline_settings["show_quality_warnings"],
        ),
        (
            "capture.timeline.bound_data_delete_policy",
            action_timeline_settings["bound_data_delete_policy"],
        ),
        (
            "capture.timeline.reorder_on_grouping",
            action_timeline_settings["reorder_on_grouping"],
        ),
        (
            "capture.input_diagnostics.show_stream_warnings",
            input_diagnostics_settings["show_stream_warnings"],
        ),
        (
            "capture.input_diagnostics.save_diagnostics_in_manifest",
            input_diagnostics_settings["save_diagnostics_in_manifest"],
        ),
        (
            "capture.input_diagnostics.provider_fallback",
            input_diagnostics_settings["provider_fallback"],
        ),
        (
            "capture.privacy.redaction_enabled",
            privacy_settings["redaction_enabled"],
        ),
        (
            "capture.action_cv.delegate_labeling_llm",
            action_cv_consumer_settings["delegate_labeling_llm"],
        ),
        (
            "capture.action_cv.auto_run_on_recording_stop",
            action_cv_consumer_settings["auto_run_on_recording_stop"],
        ),
        (
            "capture.action_cv.cache_llm_responses_on_disk",
            action_cv_consumer_settings["cache_llm_responses_on_disk"],
        ),
        (
            "capture.action_cv.method_catalog_profile",
            action_cv_consumer_settings["method_catalog_profile"],
        ),
        (
            "capture.action_cv.image_privacy_mode",
            action_cv_consumer_settings["image_privacy_mode"],
        ),
        (
            "capture.action_cv.max_images_per_action",
            action_cv_consumer_settings["max_images_per_action"],
        ),
        (
            "capture.action_cv.llm_response_contract",
            action_cv_consumer_settings["llm_response_contract"],
        ),
        (
            "capture.action_cv.execute_llm_plans",
            action_cv_consumer_settings["execute_llm_plans"],
        ),
        (
            "capture.action_cv.llm_queue_retry_count",
            action_cv_consumer_settings["llm_queue_retry_count"],
        ),
        (
            "capture.action_cv.roi_hint_size_px",
            action_cv_consumer_settings["roi_hint_size_px"],
        ),
        (
            "capture.action_cv.redaction_padding_px",
            action_cv_consumer_settings["redaction_padding_px"],
        ),
        (
            "capture.action_cv.descriptor_detail_level",
            action_cv_consumer_settings["descriptor_detail_level"],
        ),
        (
            "capture.action_cv.include_future_search_recommendation",
            action_cv_consumer_settings["include_future_search_recommendation"],
        ),
        (
            "capture.action_cv.include_alternative_methods",
            action_cv_consumer_settings["include_alternative_methods"],
        ),
        (
            "capture.action_cv.require_review_default",
            action_cv_consumer_settings["require_review_default"],
        ),
    )
