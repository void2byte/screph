"""Model objects and persistence for capture settings."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QObject, Signal

from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)

CANONICAL_CAPTURE_MODES = frozenset({"ram_images", "disk_images"})
CAPTURE_MODE_ALIASES = {
    "simple": "ram_images",
    "optimized": "disk_images",
    "encoded_disk": "disk_images",
}
CAPTURE_SOURCE_TYPES = frozenset(
    {"screen", "camera", "video_file", "image_sequence", "stream"}
)
OPENCV_BACKENDS = frozenset({"auto", "msmf", "dshow", "ffmpeg", "gstreamer"})
IMAGE_SEQUENCE_FORMATS = frozenset({"png", "jpeg"})
IMAGE_SEQUENCE_CHANNELS = frozenset({"none", "r", "g", "b"})


def normalize_capture_mode_name(mode_name: str) -> str:
    """Return canonical capture mode name."""
    return CAPTURE_MODE_ALIASES.get(mode_name, mode_name)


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
    default_template = "capture_{timestamp}_{index:06d}"
    normalized = str(template or "").strip()
    if not normalized:
        return default_template
    try:
        normalized.format(timestamp="20260101_000000", index=1)
    except Exception:
        logger.warning(
            "Invalid image-series filename template %r, falling back to default",
            normalized,
        )
        return default_template
    return normalized


@dataclass
class CaptureMode:
    """Capture mode metadata."""

    name: str
    display_name: str
    description: str
    supports_buffer_settings: bool = False


CAPTURE_MODES = {
    "ram_images": CaptureMode(
        name="ram_images",
        display_name="Изображения в RAM",
        description="Хранение захваченных кадров в памяти",
        supports_buffer_settings=True,
    ),
    "disk_images": CaptureMode(
        name="disk_images",
        display_name="Изображения на диск",
        description="Сохранение кадров в папку проекта",
        supports_buffer_settings=False,
    ),
}


@dataclass
class BufferSettings:
    """RAM buffer settings."""

    size_mb: int = 50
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
    stream_url: str = ""
    camera_index: int = 0
    backend: str = "auto"
    auto_start_stream: bool = False


@dataclass
class ImageSeriesSettings:
    """Settings that affect frame-sequence capture and encoding."""

    format: str = "png"
    png_compression_level: int = 0
    jpg_quality: int = 90
    grayscale: bool = False
    channel: str = "none"
    strip_alpha: bool = True
    max_frames: int = 1000
    auto_cleanup: bool = True
    filename_template: str = "capture_{timestamp}_{index:06d}"


class CaptureSettings(QObject):
    """Owns capture settings state and persists it."""

    fps_changed = Signal(int)
    mode_changed = Signal(str)
    buffer_settings_changed = Signal(BufferSettings)
    export_settings_changed = Signal(ExportSettings)
    auto_save_changed = Signal(bool)
    playback_settings_changed = Signal(PlaybackSettings)
    source_settings_changed = Signal(SourceSettings)
    image_series_settings_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fps = 4
        self._current_mode = "ram_images"
        self._buffer_settings = BufferSettings()
        self._export_settings = ExportSettings()
        self._playback_settings = PlaybackSettings()
        self._source_settings = SourceSettings()
        self._image_series_settings = ImageSeriesSettings()
        self._settings_file = get_runtime_file(
            "screen_selector", "capture", "recording_tab_settings.json"
        )
        self._loading = False
        self._load_from_file()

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
            self._save_to_file()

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
    def buffer_settings(self) -> BufferSettings:
        return self._buffer_settings

    def update_buffer_settings(
        self,
        size_mb: Optional[int] = None,
        auto_flush: Optional[bool] = None,
        flush_threshold: Optional[float] = None,
    ):
        changed = False

        if size_mb is not None and 1 <= size_mb <= 1000:
            self._buffer_settings.size_mb = size_mb
            changed = True

        if auto_flush is not None:
            self._buffer_settings.auto_flush = auto_flush
            changed = True

        if flush_threshold is not None and 0.0 <= flush_threshold <= 1.0:
            self._buffer_settings.flush_threshold = flush_threshold
            changed = True

        if changed:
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
        stream_url: Optional[str] = None,
        camera_index: Optional[int] = None,
        backend: Optional[str] = None,
        auto_start_stream: Optional[bool] = None,
    ):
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

    def get_settings_dict(self) -> dict:
        return {
            "fps": self._fps,
            "mode": self._current_mode,
            "buffer_settings": {
                "size_mb": self._buffer_settings.size_mb,
                "auto_flush": self._buffer_settings.auto_flush,
                "flush_threshold": self._buffer_settings.flush_threshold,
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
                "stream_url": self._source_settings.stream_url,
                "camera_index": self._source_settings.camera_index,
                "backend": self._source_settings.backend,
                "auto_start_stream": self._source_settings.auto_start_stream,
            },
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
        }

    def load_from_dict(self, settings: dict):
        if "fps" in settings:
            self.fps = settings["fps"]

        if "mode" in settings:
            self.set_mode(settings["mode"])

        if "buffer_settings" in settings:
            buffer = settings["buffer_settings"]
            self.update_buffer_settings(
                size_mb=buffer.get("size_mb"),
                auto_flush=buffer.get("auto_flush"),
                flush_threshold=buffer.get("flush_threshold"),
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
                stream_url=source.get("stream_url"),
                camera_index=source.get("camera_index"),
                backend=source.get("backend"),
                auto_start_stream=source.get("auto_start_stream"),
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

        logger.info("Capture settings loaded from dict")

    def _load_from_file(self):
        migrated_legacy_image_series = False
        try:
            self._loading = True
            data = {}
            if self._settings_file.exists():
                with self._settings_file.open("r", encoding="utf-8") as file_handle:
                    data = json.load(file_handle)
                if isinstance(data, dict):
                    self.load_from_dict(data)

            has_image_series_settings = isinstance(data, dict) and bool(
                data.get("image_series_settings")
            )
            if not has_image_series_settings:
                legacy_image_series = self._load_legacy_image_series_settings()
                if legacy_image_series is not None:
                    self._image_series_settings = legacy_image_series
                    migrated_legacy_image_series = True
        except Exception as exc:
            logger.warning("Failed to load capture settings: %s", exc)
        finally:
            self._loading = False
        if migrated_legacy_image_series:
            self._save_to_file()

    def _save_to_file(self):
        if self._loading:
            return
        try:
            self._settings_file.parent.mkdir(parents=True, exist_ok=True)
            with self._settings_file.open("w", encoding="utf-8") as file_handle:
                json.dump(
                    self.get_settings_dict(),
                    file_handle,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception as exc:
            logger.warning("Failed to save capture settings: %s", exc)

    def _load_legacy_image_series_settings(self) -> Optional[ImageSeriesSettings]:
        legacy_file = get_runtime_file(
            "screen_selector", "capture", "advanced_settings.json"
        )
        if not legacy_file.exists():
            return None
        try:
            with legacy_file.open("r", encoding="utf-8") as file_handle:
                data = json.load(file_handle)
            raw = data.get("image_series", {}) if isinstance(data, dict) else {}
            if not isinstance(raw, dict) or not raw:
                return None

            default_settings = ImageSeriesSettings()
            legacy_compression_enabled = raw.get("compression_enabled")
            png_compression_level = raw.get("compression_level")
            if png_compression_level is None:
                png_compression_level = (
                    0
                    if legacy_compression_enabled is False
                    else default_settings.png_compression_level
                )

            return ImageSeriesSettings(
                format=normalize_image_series_format(
                    raw.get("format", default_settings.format)
                ),
                png_compression_level=max(0, min(9, int(png_compression_level))),
                jpg_quality=max(
                    1, min(100, int(raw.get("quality", default_settings.jpg_quality)))
                ),
                grayscale=bool(raw.get("grayscale", default_settings.grayscale)),
                channel=normalize_image_series_channel(
                    raw.get("channel", default_settings.channel)
                ),
                strip_alpha=bool(raw.get("strip_alpha", default_settings.strip_alpha)),
                max_frames=max(
                    1, int(raw.get("max_frames", default_settings.max_frames))
                ),
                auto_cleanup=bool(
                    raw.get("auto_cleanup", default_settings.auto_cleanup)
                ),
                filename_template=normalize_image_series_filename_template(
                    raw.get("filename_template", default_settings.filename_template)
                ),
            )
        except Exception as exc:
            logger.warning("Failed to load legacy image-series settings: %s", exc)
            return None
