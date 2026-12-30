"""Controller for OpenCV capture sources and frame import from disk."""

from __future__ import annotations

import logging
import os
import time
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from secrets import token_hex
from typing import TYPE_CHECKING, Callable, Iterable, Optional

from PySide6.QtCore import (
    QObject,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFileDialog
from screph_process.platform_support import supports_screen_capture, supports_live_source_capture
from ..platform_messages import screen_capture_unavailable_message, live_source_unavailable_message

from ..domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    SUPPORTED_VIDEO_SUFFIXES,
    MediaSourceSpec,
    media_source_paths,
    media_source_spec_from_path,
    normalize_media_source_specs,
    serialize_media_source_specs,
)
from .media_import import (
    MediaImportResult,
)
from .source_fingerprint_controller import SourceFingerprintController
from .video_frame_scheduler import VideoFrameScheduler
from .media_import_jobs import MediaImportJobs
from .media_import_lifecycle import (
    MediaImportCommit, MediaImportLifecycle, MediaImportOperation, PendingMediaImport,
)
from . import live_capture
from screph_capture.live_protocol import LiveSourceRequest
from .live_process import LiveCaptureProcess

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings, SourceSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)


def _path_label(path: object) -> str:
    value = str(path or "").strip()
    if not value:
        return ""
    return Path(value).name or value


class SourceController(QObject):
    """Manages frame sources other than direct screen capture."""


    preview_updated = Signal(object)  # QPixmap
    source_status_changed = Signal(str)
    source_loaded = Signal(str, int)  # source_path, frame_count
    source_type_changed = Signal(str)
    stream_state_changed = Signal(str)
    recording_starting = Signal()
    recording_start_aborted = Signal()
    stream_started = Signal()
    stream_stopped = Signal()
    recording_started = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    recording_stopped = Signal()
    output_path_ready = Signal(str)
    frame_captured = Signal(object)  # QPixmap
    error_occurred = Signal(str)
    preview_loading = Signal(str)
    media_import_state_changed = Signal(object)
    external_frame_state_changed = Signal(object)
    external_frame_ready = Signal(int)
    source_fingerprint_started = Signal(str)
    source_fingerprint_progress = Signal(object, object)
    source_fingerprint_completed = Signal(object)
    source_fingerprint_failed = Signal(str)
    source_fingerprint_cancelled = Signal()

    LIVE_SOURCE_TYPES = {"camera", "stream"}
    STATIC_SOURCE_TYPES = {"video_file", "image_sequence", "media_files"}

    def __init__(
        self,
        frame_manager: "FrameManager",
        capture_settings: "CaptureSettings",
        parent=None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.capture_settings = capture_settings
        self.frame_manager.storage_failed.connect(self._on_storage_failed)
        self.frame_manager.storage_settled.connect(self._on_storage_settled)
        self._live = LiveCaptureProcess()
        self._live.state_changed.connect(self._on_live_state)
        self._live.settled.connect(self._on_live_settled)
        self.destroyed.connect(self._live.close)
        self._live_generation = 0
        self._calibration_source_authority = token_hex(16)
        self._live_request = None
        self._record_after_ns = 0
        self._recording_owns_start = False
        self.last_live_frame_metadata = {}
        self._capture_timer: Optional[QTimer] = None
        self._stream_state = "stopped"
        self._recording_state = "stopped"
        self._storage_finalizing = False
        self._last_preview: Optional[QPixmap] = None
        self._last_source_type = self.capture_settings.source_settings.source_type
        self._last_open_directory = (
            self.capture_settings.source_settings.source_last_directory or os.getcwd()
        )
        self._cleanup_started = False
        self._media_import_lifecycle = MediaImportLifecycle()
        self._media_import_state: dict[str, object] = {
            "job_id": 0,
            "state": "idle",
            "operation": "",
            "message": "",
        }
        self._media_import_jobs = MediaImportJobs(self)
        self._media_import_jobs.progress.connect(self._on_media_import_status_changed)
        self._media_import_jobs.finished.connect(self._on_media_import_finished)
        self.video_scheduler = VideoFrameScheduler(
            frame_manager,
            lambda settings=capture_settings: str(
                getattr(settings.source_settings, "backend", "auto") or "auto"
            ),
            self,
        )
        self.video_scheduler.preview_updated.connect(self._on_video_preview_updated)
        self.video_scheduler.error_occurred.connect(self.error_occurred.emit)
        self.video_scheduler.external_frame_state_changed.connect(
            self.external_frame_state_changed.emit
        )
        self.video_scheduler.external_frame_ready.connect(self.external_frame_ready.emit)
        self._fingerprint_controller = SourceFingerprintController(self)
        self._source_fingerprint_jobs = OrderedDict()
        self._source_fingerprint_job_id = None
        self._fingerprint_controller.progress.connect(self._on_source_fingerprint_progress)
        self._fingerprint_controller.finished.connect(self._on_source_fingerprint_finished)
        self._fingerprint_controller.failed.connect(self._on_source_fingerprint_failed)
        self._fingerprint_controller.cancelled.connect(self._on_source_fingerprint_cancelled)

        self._setup_timer()
        self._connect_signals()
        self._announce_source_state(self.capture_settings.source_settings)

    @property
    def source_fingerprint_busy(self) -> bool:
        return self._source_fingerprint_job_id is not None or self._fingerprint_controller.is_running

    def start_source_fingerprint(self, source: MediaSourceSpec) -> str:
        if self._cleanup_started:
            raise RuntimeError("capture.source_fingerprint_closed")
        if self.source_fingerprint_busy:
            raise RuntimeError("capture.source_fingerprint_busy")
        if not isinstance(source, MediaSourceSpec) or not any(
            item.kind == source.kind and item.asset_id == source.asset_id and item.asset_revision_id == source.asset_revision_id
            and item.path == source.path and item.resolved_frame_paths == source.resolved_frame_paths
            for item in self.frame_manager.get_timeline_media_source_specs()
        ):
            raise ValueError("capture.source_fingerprint_source_stale")
        job_id = token_hex(16)
        self._source_fingerprint_jobs[job_id] = {
            "job_id": job_id, "state": "running", "source": source,
            "asset_id": source.asset_id, "asset_revision_id": source.asset_revision_id,
            "done_bytes": 0, "total_bytes": 0, "cancellation_requested": False,
        }
        self._source_fingerprint_job_id = job_id
        try:
            self._fingerprint_controller.start(source)
        except Exception:
            self._finish_source_fingerprint(job_id, "failed", error_code="capture.source_fingerprint_start_failed")
            raise
        self.source_fingerprint_started.emit(source.asset_id)
        return job_id

    def source_fingerprint_status(self, job_id: str) -> dict:
        record = self._source_fingerprint_jobs.get(job_id)
        if record is None:
            raise LookupError("capture.source_fingerprint_job_unknown")
        return {key: dict(value) if isinstance(value, dict) else value
                for key, value in record.items() if key != "source"}

    def cancel_source_fingerprint(self, job_id: str | None = None) -> bool:
        active = self._source_fingerprint_job_id
        if active is None or (job_id is not None and job_id != active):
            return False
        record = self._source_fingerprint_jobs[active]
        if record["cancellation_requested"]:
            return True
        record["cancellation_requested"] = True
        if self._fingerprint_controller.is_running:
            self._fingerprint_controller.cancel()
        return True

    def _finish_source_fingerprint(self, job_id, state, **receipt):
        record = self._source_fingerprint_jobs[job_id]
        record.update(state=state, **receipt)
        if self._source_fingerprint_job_id == job_id:
            self._source_fingerprint_job_id = None
        terminal = [key for key, value in self._source_fingerprint_jobs.items() if value["state"] != "running"]
        for key in terminal[:-16]:
            self._source_fingerprint_jobs.pop(key)

    @Slot(object, object)
    def _on_source_fingerprint_progress(self, done, total):
        active = self._source_fingerprint_job_id
        if active is not None:
            self._source_fingerprint_jobs[active].update(done_bytes=int(done), total_bytes=int(total))
        self.source_fingerprint_progress.emit(done, total)

    @Slot(str)
    def _on_source_fingerprint_failed(self, message):
        active = self._source_fingerprint_job_id
        if active is not None:
            self._finish_source_fingerprint(active, "failed", error_code="capture.source_fingerprint_failed")
        self.source_fingerprint_failed.emit(message)

    @Slot()
    def _on_source_fingerprint_cancelled(self):
        active = self._source_fingerprint_job_id
        if active is not None:
            self._finish_source_fingerprint(active, "cancelled")
        self.source_fingerprint_cancelled.emit()

    @Slot(object)
    def _on_source_fingerprint_finished(self, enriched: MediaSourceSpec) -> None:
        job_id = self._source_fingerprint_job_id
        if job_id is None or self._cleanup_started:
            return
        record = self._source_fingerprint_jobs[job_id]
        if record["cancellation_requested"]:
            self._on_source_fingerprint_cancelled()
            return
        previous = self.frame_manager.get_timeline_media_source_specs()
        applied = False
        try:
            expected = record["source"]
            if (enriched.asset_id, enriched.asset_revision_id, enriched.path, enriched.resolved_frame_paths) != (
                expected.asset_id, expected.asset_revision_id, expected.path, expected.resolved_frame_paths
            ):
                raise ValueError("capture.source_fingerprint_result_mismatch")
            self.frame_manager.update_timeline_source_verification(enriched)
            applied = True
            committed = self._commit_media_source_settings(
                self.frame_manager.get_timeline_media_source_specs()
            )
            if committed is not True:
                raise OSError("capture.source_fingerprint_settings_not_committed")
        except Exception as exc:
            if applied:
                self._rollback_source_fingerprint(previous, enriched)
            if record["state"] != "running":
                return
            message = f"{type(exc).__name__}: {exc}"
            logger.exception("Source fingerprint persistence failed")
            self._finish_source_fingerprint(job_id, "failed", error_code="capture.source_fingerprint_commit_failed")
            self.source_fingerprint_failed.emit(message)
            self.error_occurred.emit(message)
            return
        if self._cleanup_started or self._source_fingerprint_job_id != job_id:
            return
        if record["cancellation_requested"]:
            self._on_source_fingerprint_cancelled()
            return
        self._finish_source_fingerprint(job_id, "completed", verification={
            "algorithm": enriched.fingerprint_algorithm, "digest": enriched.fingerprint_digest,
            "size_bytes": enriched.fingerprint_size_bytes,
            "verification_level": enriched.fingerprint_verification_level,
        })
        self.source_fingerprint_completed.emit(enriched)

    def _rollback_source_fingerprint(self, previous, enriched):
        fields = ("fingerprint_algorithm", "fingerprint_digest", "fingerprint_size_bytes",
                  "fingerprint_modified_ns", "fingerprint_verification_level")
        previous_by_clip = {item.clip_id: item for item in previous if (
            item.asset_id, item.asset_revision_id, item.path, item.resolved_frame_paths
        ) == (enriched.asset_id, enriched.asset_revision_id, enriched.path, enriched.resolved_frame_paths)}
        for original in previous_by_clip.values():
            self.frame_manager.update_timeline_source_verification(original, expected=enriched)
        # Only undo this receipt's proof in settings; preserve reentrant edits.
        settings = self.capture_settings.source_settings
        current = list(normalize_media_source_specs(settings.source_paths))
        restored = []
        changed = False
        for item in current:
            original = previous_by_clip.get(item.clip_id)
            if original is not None and (
                item.asset_id, item.asset_revision_id, item.path, item.resolved_frame_paths
            ) == (original.asset_id, original.asset_revision_id, original.path, original.resolved_frame_paths) and all(
                getattr(item, field) == getattr(enriched, field) for field in fields
            ):
                item = replace(item, **{field: getattr(original, field) for field in fields})
                changed = True
            restored.append(item)
        if changed:
            try:
                self.capture_settings.update_source_settings(source_paths=serialize_media_source_specs(restored))
            except Exception:
                logger.exception("Source fingerprint settings rollback failed")

    def _setup_timer(self) -> None:
        self._capture_timer = QTimer(self)
        self._capture_timer.timeout.connect(self._read_stream_frame)
        self._update_timer_interval(self.capture_settings.fps)

    def _connect_signals(self) -> None:
        self.capture_settings.fps_changed.connect(self._update_timer_interval)
        self.capture_settings.source_settings_changed.connect(
            self._on_source_settings_changed
        )

    def _update_timer_interval(self, fps: int) -> None:
        interval_ms = max(1, int(1000 / max(1, int(fps))))
        if self._capture_timer is not None:
            self._capture_timer.setInterval(interval_ms)

    def _on_source_settings_changed(self, source_settings: "SourceSettings") -> None:
        current_source_type = source_settings.source_type
        if self._cleanup_started:
            return
        was_live = self._stream_state in {"starting", "playing"}
        request = self._live_request
        if request is not None:
            try:
                changed = LiveSourceRequest.from_settings(request.generation, source_settings).identity != request.identity
            except ValueError:
                changed = True
            if changed:
                self.stop_live_source()
                # Explicit settings change replaces preview, not a recording session.
                if was_live and current_source_type in self.LIVE_SOURCE_TYPES:
                    self.start_live_source()
        if current_source_type != self._last_source_type:
            if current_source_type not in self.STATIC_SOURCE_TYPES:
                self._cancel_media_import_jobs()
            self.source_type_changed.emit(current_source_type)
        self._last_source_type = current_source_type
        self._announce_source_state(source_settings)

    def _announce_source_state(self, source_settings: "SourceSettings") -> None:
        description = self.describe_source(source_settings)
        self.source_status_changed.emit(description)

    def describe_source(self, source_settings: Optional["SourceSettings"] = None) -> str:
        settings = source_settings or self.capture_settings.source_settings
        source_type = settings.source_type
        if source_type == "screen":
            if not supports_screen_capture():
                return screen_capture_unavailable_message()
            return self.tr("Источник: экран")
        if source_type == "camera":
            if not supports_live_source_capture():
                return live_source_unavailable_message()
            return self.tr("Источник: камера #{index}").format(
                index=settings.camera_index,
            )
        if source_type == "video_file":
            path = settings.source_path or self.tr("не выбран")
            return self.tr("Источник: видеофайл {path}").format(path=path)
        if source_type == "image_sequence":
            path = settings.source_path or self.tr("не выбрана")
            return self.tr("Источник: папка кадров {path}").format(path=path)
        if source_type == "media_files":
            specs = self._source_settings_specs(settings)
            return self.tr("Источник: файлы/папки {sources}").format(
                sources=self._format_source_specs(specs),
            )
        if source_type == "stream":
            if not supports_live_source_capture():
                return live_source_unavailable_message()
            url = settings.stream_url or self.tr("не указан")
            return self.tr("Источник: поток {url}").format(url=url)
        return self.tr("Источник не выбран")

    @staticmethod
    def encode_media_source_paths(source_paths: Iterable[str]) -> str:
        import json

        return json.dumps(
            serialize_media_source_specs(source_paths),
            ensure_ascii=False,
        )

    @staticmethod
    def decode_media_source_paths(source_path: str) -> list[str]:
        return media_source_paths(source_path, only_enabled=False)

    @staticmethod
    def _normalize_source_paths(source_paths: Iterable[str] | str | os.PathLike) -> list[str]:
        return media_source_paths(source_paths, only_enabled=False)

    def _format_source_paths(self, source_paths: Iterable[str]) -> str:
        return self._format_source_specs(
            normalize_media_source_specs(source_paths)
        )

    def _format_source_specs(self, source_specs: Iterable[MediaSourceSpec]) -> str:
        specs = list(source_specs)
        if not specs:
            return self.tr("не выбраны")
        if len(specs) == 1:
            return specs[0].path
        first_name = Path(specs[0].path).name or specs[0].path
        return self.tr("{count} источников, первый: {first}").format(
            count=len(specs),
            first=first_name,
        )

    @staticmethod
    def _summarize_source_specs_for_log(
        source_specs: Iterable[MediaSourceSpec],
    ) -> str:
        specs = list(source_specs)
        if not specs:
            return "count=0"
        kind_counts: dict[str, int] = {}
        for spec in specs:
            kind = str(spec.kind or "unknown")
            kind_counts[kind] = kind_counts.get(kind, 0) + 1
        kind_summary = ",".join(
            f"{kind}:{count}" for kind, count in sorted(kind_counts.items())
        )
        names = [_path_label(spec.path) for spec in specs[:3]]
        if len(specs) > 3:
            names.append(f"...+{len(specs) - 3}")
        return (
            f"count={len(specs)} kinds={kind_summary or 'unknown'} "
            f"first={names}"
        )

    def _emit_media_import_state(
        self,
        *,
        job_id: int,
        state: str,
        operation: str,
        message: str = "",
        current: int = 0,
        total: int = 0,
        label: str = "",
        error: str = "",
    ) -> None:
        payload = {
            "job_id": int(job_id),
            "state": str(state or "idle"),
            "operation": str(operation or ""),
            "message": str(message or ""),
            "current": max(0, int(current or 0)),
            "total": max(0, int(total or 0)),
            "label": str(label or ""),
            "error": str(error or ""),
        }
        self._media_import_state = payload
        operation_token = self._media_import_lifecycle.operation
        if self._cleanup_started:
            return
        self.media_import_state_changed.emit(dict(payload))
        if (
            self._cleanup_started or self._media_import_state is not payload
            or not self._media_import_lifecycle.is_current(operation_token)
        ):
            return
        if message:
            self.source_status_changed.emit(message)
        if (
            self._cleanup_started or self._media_import_state is not payload
            or not self._media_import_lifecycle.is_current(operation_token)
        ):
            return
        if payload["state"] in {
            "checking",
            "preparing_first_frame",
            "committing",
        }:
            self.preview_loading.emit(message or self.tr("Импорт источников кадров..."))

    @Slot(int, str, str)
    def _on_media_import_status_changed(
        self,
        job_id: int,
        operation: str,
        message: str,
    ) -> None:
        pending = self._media_import_lifecycle.pending
        if (pending is None or not self._media_import_is_current(pending.operation)
                or job_id != pending.job_id):
            return
        normalized = str(message or "").strip()
        state = "checking"
        current = 0
        total = 0
        label = ""
        display_message = normalized
        prefix = "Проверка источника "
        if normalized.startswith(prefix):
            rest = normalized[len(prefix) :]
            counter, _, raw_label = rest.partition(":")
            current_text, _, total_text = counter.partition("/")
            try:
                current = int(current_text.strip())
                total = int(total_text.strip())
            except (TypeError, ValueError):
                current = 0
                total = 0
            label = raw_label.strip()
            display_message = self.tr(
                "Проверка источника {current}/{total}: {label}"
            ).format(current=current, total=total, label=label)
        elif "первого кадра" in normalized.lower():
            state = "preparing_first_frame"
            display_message = self.tr("Подготовка первого кадра...")
        self._emit_media_import_state(
            job_id=job_id,
            state=state,
            operation=operation,
            message=display_message,
            current=current,
            total=total,
            label=label,
        )

    def get_media_import_state(self) -> dict[str, object]:
        return dict(self._media_import_state)


    @Slot(object)
    def _on_video_preview_updated(self, pixmap: QPixmap) -> None:
        if self._cleanup_started or self.is_stream_active:
            return
        self._last_preview = pixmap
        self.preview_updated.emit(pixmap)

    def request_external_frame(self, frame_index: int) -> bool:
        return self.video_scheduler.request_external_frame(frame_index)

    def request_external_thumbnail_frame(self, frame_index: int) -> bool:
        return self.video_scheduler.request_external_thumbnail_frame(frame_index)

    def get_external_frame_state(self, frame_index: int) -> dict[str, object]:
        return self.video_scheduler.get_external_frame_state(frame_index)

    def _live_is_current(self, request):
        return (not self._cleanup_started and request is not None
                and self._live_request == request and self._stream_state in {"starting", "playing"})

    def _emit_preview_from_frame(self, frame) -> Optional[QPixmap]:
        request = self._live_request
        if (not self._live_is_current(request) or frame.generation != request.generation
                or frame.source_identity != request.identity):
            return None
        pixmap = live_capture.frame_to_pixmap(frame)
        if self._stream_state == "starting":
            self._stream_state = "playing"
            self.stream_state_changed.emit("playing")
            if not self._live_is_current(request):
                return None
            self.stream_started.emit()
            if self._live_is_current(request):
                self.source_status_changed.emit(self.describe_source())
        if not self._live_is_current(request):
            return None
        self._last_preview = pixmap
        self.last_live_frame_metadata = {
            **frame.provenance(),
            "calibration_source": self._calibration_source_descriptor(request, frame.width, frame.height),
        }
        if self._recording_state == "starting" and frame.acquired_monotonic_ns >= self._record_after_ns:
            if (self.frame_manager.timeline_id, self.frame_manager.timeline_revision) != self._recording_timeline_identity:
                self._stop_recording_state()
                self.error_occurred.emit(self.tr("Таймлайн изменился во время начала записи"))
                return None
            self._configure_recording_storage()
            output_dir = self.frame_manager.begin_storage_series(replace_frames=True)
            if not self._live_is_current(request) or self._recording_state != "starting":
                self._storage_finalizing = True
                self.frame_manager.finish_storage()
                return None
            self._storage_finalizing = False
            self._recording_state = "recording"
            self.output_path_ready.emit(str(output_dir))
            if not self._live_is_current(request) or self._recording_state != "recording":
                return None
            self.recording_started.emit()
        if not self._live_is_current(request):
            return None
        self.preview_updated.emit(pixmap)
        if (self._live_is_current(request) and self._recording_state == "recording"
                and frame.acquired_monotonic_ns >= self._record_after_ns):
            self.frame_manager.add_frame(pixmap, metadata={"live_source": dict(self.last_live_frame_metadata)})
            if self._live_is_current(request) and self._recording_state == "recording":
                self.frame_captured.emit(pixmap)
        return pixmap

    def _read_stream_frame(self) -> None:
        # Poll one owned packet and issue at most one bounded demand. Never native I/O.
        if self._stream_state not in {"starting", "playing"} or self._cleanup_started:
            return
        request = self._live_request
        try:
            frame = self._live.take_latest()
            if frame is not None:
                self._emit_preview_from_frame(frame)
            if self._stream_state in {"starting", "playing"} and not self._cleanup_started:
                self._live.request_frame()
        except Exception as exc:
            self.stop_live_source()
            if (request is not None and self._live_request is None
                    and self._live_generation == request.generation + 1):
                self.error_occurred.emit(self.tr("Ошибка live-кадра: {error}").format(error=exc))

    @Slot()
    def _on_live_state(self):
        state = self._live.snapshot()
        if state["phase"] == "shutdown_blocked" and not self._cleanup_started:
            self._live_generation += 1
            self._live_request = None
            self._capture_timer.stop()
            self._stream_state = "shutdown_blocked"
            self._stop_recording_state()
            self._live.stop()
            self.stream_state_changed.emit("shutdown_blocked")
            return
        request = self._live_request
        if (not self._live_is_current(request) or state["generation"] != request.generation):
            return
        if state["error"]:
            self.stop_live_source()
            if self._live_request is None and self._live_generation == request.generation + 1:
                self.error_occurred.emit(self.tr("Live-источник остановлен: {code}").format(code=state["error"]))

    @Slot()
    def _on_live_settled(self):
        if self._stream_state not in {"stopping", "shutdown_blocked"}:
            return
        self._stream_state = "stopped"
        completed_generation = self._live_generation
        if not self._cleanup_started:
            self.stream_state_changed.emit("stopped")
            if self._live_generation != completed_generation:
                return
            self.stream_stopped.emit()
            if self._live_generation == completed_generation:
                self.source_status_changed.emit(self.describe_source())

    def open_video_file(self, file_path: Optional[str] = None) -> bool:
        try:
            if not file_path:
                file_path, _ = QFileDialog.getOpenFileName(
                    None,
                    self.tr("Открыть видео"),
                    self._last_open_directory,
                    (
                        self.tr("Видео (*.mkv *.avi *.mp4 *.mov *.m4v *.webm *.mpeg *.mpg)")
                        + ";;"
                        + self.tr("Все файлы (*)")
                    ),
                )
            if not file_path:
                return False
            return self.open_media_sources([media_source_spec_from_path(file_path)])
        except Exception as exc:
            logger.error("Error while opening video: %s", exc)
            self.error_occurred.emit(
                self.tr("Ошибка при открытии видео: {error}").format(error=exc)
            )
            return False

    def open_image_sequence(self, directory: Optional[str] = None) -> bool:
        try:
            if not directory:
                directory = QFileDialog.getExistingDirectory(
                    None,
                    self.tr("Открыть папку кадров"),
                    self._last_open_directory,
                )
            if not directory:
                return False
            return self.open_media_sources([media_source_spec_from_path(directory)])
        except Exception as exc:
            logger.error("Error while opening frame folder: %s", exc)
            self.error_occurred.emit(
                self.tr("Ошибка при открытии папки кадров: {error}").format(
                    error=exc,
                )
            )
            return False

    def open_media_sources(
        self,
        source_paths: object,
        *,
        focus_frame_index: int | None = None,
    ) -> bool:
        try:
            new_specs = normalize_media_source_specs(source_paths)
            if not new_specs:
                self.error_occurred.emit(
                    self.tr(
                        "Не выбраны поддерживаемые файлы или папки для источника кадров"
                    )
                )
                return False

            existing_specs = self._current_timeline_source_specs()
            specs = normalize_media_source_specs([*existing_specs, *new_specs])
            new_start_frame = self._current_timeline_frame_count() if existing_specs else 0
            target_frame = new_start_frame
            if focus_frame_index is not None:
                target_frame += max(0, int(focus_frame_index))
            return self._replace_external_sources(
                specs,
                operation="open",
                success_message=self.tr("Источник подключён: {sources}").format(
                    sources=self._format_source_specs(new_specs),
                ),
                focus_frame_index=target_frame,
            )
        except Exception as exc:
            logger.error("Error while opening frame files/folders: %s", exc)
            self.error_occurred.emit(
                self.tr("Ошибка при открытии файлов/папок кадров: {error}").format(
                    error=exc,
                )
            )
            return False

    def replace_media_sources(
        self,
        source_paths: object,
        *,
        focus_frame_index: int | None = None,
        timeline_id: str | None = None,
        timeline_revision: int | None = None,
    ) -> bool:
        try:
            specs = normalize_media_source_specs(source_paths)
            if not specs:
                self.error_occurred.emit(
                    self.tr(
                        "Не выбраны поддерживаемые файлы или папки для источника кадров"
                    )
                )
                return False
            return self._replace_external_sources(
                specs,
                operation="replace",
                success_message=self.tr("Источники подключены: {sources}").format(
                    sources=self._format_source_specs(specs),
                ),
                focus_frame_index=(
                    max(0, int(focus_frame_index))
                    if focus_frame_index is not None
                    else 0
                ),
                timeline_id=timeline_id,
                timeline_revision=timeline_revision,
            )
        except Exception as exc:
            logger.error("Error while replacing frame files/folders: %s", exc)
            self.error_occurred.emit(
                self.tr("Ошибка при замене файлов/папок кадров: {error}").format(
                    error=exc,
                )
            )
            return False

    def _current_timeline_source_specs(self) -> list[MediaSourceSpec]:
        settings = self.capture_settings.source_settings
        if settings.source_type != "media_files":
            return []
        if not self.frame_manager.has_external_source():
            return []
        specs = [
            spec
            for spec in self._source_settings_specs(settings)
            if spec.enabled and spec.path
        ]
        if specs:
            return specs
        message = self.tr(
            "Нельзя добавить источник на таймлайн: текущие клипы есть в памяти, но настройки источников пусты"
        )
        logger.error("Cannot add a timeline source: clips are in memory but source settings are empty")
        raise RuntimeError(message)

    def _current_timeline_frame_count(self) -> int:
        clips_getter = getattr(self.frame_manager, "get_timeline_media_clips", None)
        clips = clips_getter() if callable(clips_getter) else []
        if clips:
            return max(
                (
                    self._safe_int(dict(clip).get("end_frame"), default=-1) + 1
                    for clip in clips
                    if isinstance(clip, dict)
                ),
                default=0,
            )
        return max(0, int(self.frame_manager.get_frame_count() or 0))

    def remove_media_clip_from_timeline(self, clip_id: str) -> bool:
        normalized_clip_id = str(clip_id or "").strip()
        if not normalized_clip_id:
            message = self.tr("Нельзя удалить клип: не передан идентификатор клипа")
            logger.error("Cannot remove timeline clip: missing clip ID")
            self.error_occurred.emit(message)
            return False

        clips_getter = getattr(self.frame_manager, "get_timeline_media_clips", None)
        clips = clips_getter() if callable(clips_getter) else []
        clip = next(
            (
                dict(candidate)
                for candidate in clips
                if isinstance(candidate, dict)
                and str(candidate.get("clip_id") or "") == normalized_clip_id
            ),
            None,
        )
        if clip is None:
            message = self.tr("Клип таймлайна не найден: {clip_id}").format(
                clip_id=normalized_clip_id,
            )
            logger.error("Timeline clip not found: clip_id=%s", normalized_clip_id)
            self.error_occurred.emit(message)
            return False

        settings = self.capture_settings.source_settings
        source_specs = self._source_settings_specs(settings)
        enabled_positions = [
            (index, spec)
            for index, spec in enumerate(source_specs)
            if spec.enabled and spec.path
        ]
        if not enabled_positions:
            message = self.tr(
                "Нельзя удалить клип: в настройках нет активных файлов/папок источника"
            )
            logger.error("Cannot remove clip: no active source files or folders in settings, clip_id=%s",
                         normalized_clip_id)
            self.error_occurred.emit(message)
            return False

        remove_index = self._settings_index_for_clip(clip, enabled_positions)
        if remove_index is None:
            message = self.tr(
                "Нельзя удалить клип: экземпляр таймлайна не совпадает с текущим списком источников"
            )
            logger.error(
                "Cannot remove clip: timeline does not match the current sources, "
                "clip_id=%s clip_source=%s clip_range=%s-%s sources=%s",
                normalized_clip_id,
                _path_label(clip.get("source_path")),
                clip.get("start_frame"),
                clip.get("end_frame"),
                self._summarize_source_specs_for_log(source_specs),
            )
            self.error_occurred.emit(message)
            return False

        removed_spec = source_specs[remove_index]
        remaining_specs = [
            spec for index, spec in enumerate(source_specs) if index != remove_index
        ]
        remaining_enabled = [
            spec for spec in remaining_specs if spec.enabled and spec.path
        ]

        self.stop_live_source()
        if remaining_enabled:
            if not self._replace_external_sources(
                remaining_specs,
                operation="remove",
                success_message=self.tr("Клип удалён с таймлайна: {name}").format(
                    name=Path(removed_spec.path).name or removed_spec.path,
                ),
            ):
                return False
            if self.is_media_update_pending:
                return True
        else:
            self._cancel_media_import_jobs()
            self.video_scheduler.cancel()
            self.frame_manager.clear_frames()
            self._last_preview = None
            self.capture_settings.update_source_settings(
                source_type="screen",
                source_path="",
                source_paths=[],
                source_last_directory=self._last_open_directory,
            )

        label = Path(removed_spec.path).name or removed_spec.path
        message = self.tr("Клип удалён с таймлайна: {name}").format(name=label)
        logger.info(
            "Timeline media clip removed: clip_id=%s source=%s remaining_sources=%s",
            normalized_clip_id,
            _path_label(removed_spec.path),
            len(remaining_enabled),
        )
        self.source_status_changed.emit(message)
        return True

    def move_media_clip_in_timeline(self, clip_id: str, target_index: int) -> bool:
        normalized_clip_id = str(clip_id or "").strip()
        normalized_target_index = self._safe_int(target_index, default=-1)
        if not normalized_clip_id or normalized_target_index < 0:
            message = self.tr("Нельзя переместить клип: не передан клип или позиция")
            logger.error(
                "Cannot move clip: invalid clip ID or position, clip_id=%s target_index=%s",
                normalized_clip_id,
                target_index,
            )
            self.error_occurred.emit(message)
            return False

        clips_getter = getattr(self.frame_manager, "get_timeline_media_clips", None)
        clips = clips_getter() if callable(clips_getter) else []
        clip = next(
            (
                dict(candidate)
                for candidate in clips
                if isinstance(candidate, dict)
                and str(candidate.get("clip_id") or "") == normalized_clip_id
            ),
            None,
        )
        if clip is None:
            message = self.tr("Клип таймлайна не найден: {clip_id}").format(
                clip_id=normalized_clip_id,
            )
            logger.error("Timeline clip not found: clip_id=%s", normalized_clip_id)
            self.error_occurred.emit(message)
            return False

        source_specs = self._source_settings_specs(
            self.capture_settings.source_settings
        )
        enabled_positions = [
            (index, spec)
            for index, spec in enumerate(source_specs)
            if spec.enabled and spec.path
        ]
        if len(enabled_positions) <= 1:
            message = self.tr("Нельзя изменить порядок: на таймлайне меньше двух клипов")
            logger.error("Cannot reorder timeline with fewer than two clips: clip_id=%s", normalized_clip_id)
            self.error_occurred.emit(message)
            return False

        move_index = self._settings_index_for_clip(clip, enabled_positions)
        if move_index is None:
            message = self.tr(
                "Нельзя переместить клип: экземпляр таймлайна не совпадает с текущим списком источников"
            )
            logger.error(
                "Cannot move clip: timeline does not match the current sources, "
                "clip_id=%s clip_source=%s clip_range=%s-%s sources=%s",
                normalized_clip_id,
                _path_label(clip.get("source_path")),
                clip.get("start_frame"),
                clip.get("end_frame"),
                self._summarize_source_specs_for_log(source_specs),
            )
            self.error_occurred.emit(message)
            return False

        old_enabled_index = self._enabled_index_for_settings_index(
            move_index,
            enabled_positions,
        )
        if old_enabled_index < 0:
            message = self.tr("Клип таймлайна не активен: {clip_id}").format(
                clip_id=normalized_clip_id,
            )
            logger.error("Timeline clip is inactive: clip_id=%s", normalized_clip_id)
            self.error_occurred.emit(message)
            return False

        target_before_removal = max(
            0,
            min(normalized_target_index, len(enabled_positions)),
        )
        if target_before_removal in {old_enabled_index, old_enabled_index + 1}:
            label = Path(source_specs[move_index].path).name or source_specs[move_index].path
            self.source_status_changed.emit(
                self.tr("Клип уже на этой позиции: {name}").format(name=label)
            )
            return True

        target_after_removal = target_before_removal
        if target_before_removal > old_enabled_index:
            target_after_removal -= 1

        reordered_specs = list(source_specs)
        moved_spec = reordered_specs.pop(move_index)
        remaining_enabled_positions = [
            (index, spec)
            for index, spec in enumerate(reordered_specs)
            if spec.enabled and spec.path
        ]
        insert_index = self._settings_insert_index_for_enabled_target(
            remaining_enabled_positions,
            target_after_removal,
            len(reordered_specs),
        )
        reordered_specs.insert(insert_index, moved_spec)

        self.stop_live_source()
        if not self._replace_external_sources(
            reordered_specs,
            operation="reorder",
            success_message=self.tr("Клип перемещён на таймлайне: {name}").format(
                name=Path(moved_spec.path).name or moved_spec.path,
            ),
        ):
            return False
        if self.is_media_update_pending:
            return True
        label = Path(moved_spec.path).name or moved_spec.path
        message = self.tr("Клип перемещён на таймлайне: {name}").format(name=label)
        logger.info(
            "Timeline media clip moved: clip_id=%s source=%s old_index=%s target_index=%s",
            normalized_clip_id,
            _path_label(moved_spec.path),
            old_enabled_index,
            target_before_removal,
        )
        self.source_status_changed.emit(message)
        return True

    def replace_timeline_media_sources(
        self,
        source_specs: Iterable[MediaSourceSpec],
        *,
        success_message: str,
        expected_timeline_id: str,
        expected_timeline_revision: int,
        on_committed: Callable[[], None],
        focus_frame_index: int | None = None,
    ) -> bool:
        return self._replace_external_sources(
            source_specs,
            operation="replace",
            success_message=success_message,
            focus_frame_index=focus_frame_index,
            commit=MediaImportCommit(
                expected_timeline_id, expected_timeline_revision, on_committed,
            ),
        )

    def commit_virtual_timeline_edit(self) -> bool:
        getter = getattr(self.frame_manager, "get_timeline_media_source_specs", None)
        if not callable(getter):
            logger.error(
                "Virtual timeline edit was not persisted: frame manager has no spec getter"
            )
            self.error_occurred.emit(
                self.tr("Не удалось сохранить виртуальный монтаж таймлайна")
            )
            return False
        specs = list(getter())
        if not specs and self.frame_manager.get_frame_count() > 0:
            logger.error(
                "Virtual timeline edit was not persisted: timeline specs are empty"
            )
            self.error_occurred.emit(
                self.tr("Не удалось сохранить виртуальный монтаж: список сегментов пуст")
            )
            return False
        committed = self._commit_media_source_settings(specs)
        if committed is not True:
            return False
        logger.info(
            "Virtual timeline edit persisted: segments=%s frames=%s",
            len(specs),
            self.frame_manager.get_frame_count(),
        )
        return True

    @staticmethod
    def _enabled_index_for_settings_index(
        settings_index: int,
        enabled_positions: list[tuple[int, MediaSourceSpec]],
    ) -> int:
        for enabled_index, (candidate_index, _spec) in enumerate(enabled_positions):
            if candidate_index == settings_index:
                return enabled_index
        return -1

    @staticmethod
    def _settings_insert_index_for_enabled_target(
        remaining_enabled_positions: list[tuple[int, MediaSourceSpec]],
        enabled_target_index: int,
        fallback_end_index: int,
    ) -> int:
        if not remaining_enabled_positions:
            return fallback_end_index
        normalized_target = max(0, int(enabled_target_index))
        if normalized_target >= len(remaining_enabled_positions):
            return remaining_enabled_positions[-1][0] + 1
        return remaining_enabled_positions[normalized_target][0]

    def _settings_index_for_clip(
        self,
        clip: dict[str, object],
        enabled_positions: list[tuple[int, MediaSourceSpec]],
    ) -> int | None:
        source_index = self._safe_int(clip.get("source_index"), default=-1)
        if 0 <= source_index < len(enabled_positions):
            settings_index, spec = enabled_positions[source_index]
            if self._spec_matches_timeline_clip(spec, clip):
                return settings_index

        for settings_index, spec in enabled_positions:
            if self._spec_matches_timeline_clip(spec, clip):
                return settings_index
        return None

    @staticmethod
    def _spec_matches_timeline_clip(
        spec: MediaSourceSpec,
        clip: dict[str, object],
    ) -> bool:
        return str(spec.clip_id or "") == str(clip.get("clip_id") or "")

    @staticmethod
    def _safe_int(value: object, *, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _load_external_source(self, source_path: str) -> bool:
        spec = media_source_spec_from_path(source_path)
        return self._replace_external_sources(
            [spec],
            operation="open",
            success_message=self.tr("Источник подключён: {source}").format(
                source=spec.path,
            ),
        )

    def _replace_external_sources(
        self,
        source_specs: Iterable[MediaSourceSpec],
        *,
        operation: str,
        success_message: str,
        focus_frame_index: int | None = None,
        timeline_id: str | None = None,
        timeline_revision: int | None = None,
        commit: MediaImportCommit | None = None,
    ) -> bool:
        if self._cleanup_started:
            return False
        if commit is not None and not commit.matches(self.frame_manager):
            self.error_occurred.emit(self.tr("Таймлайн изменился до применения монтажа"))
            return False
        specs = [spec for spec in normalize_media_source_specs(source_specs) if spec.enabled]
        if not specs:
            self.error_occurred.emit(
                self.tr(
                    "Не выбраны поддерживаемые файлы или папки для источника кадров"
                )
            )
            return False

        operation_token = self._media_import_lifecycle.begin()
        self._cancel_media_import_jobs(operation_token=operation_token)
        if not self._media_import_is_current(operation_token):
            return True
        self.stop_live_source()
        if not self._media_import_is_current(operation_token):
            return True
        self.video_scheduler.cancel()
        if not self._media_import_is_current(operation_token):
            return True
        focus_frame_index = (
            max(0, int(focus_frame_index)) if focus_frame_index is not None else None
        )
        normalized_timeline_id = str(timeline_id or "").strip()
        timeline_identity = (
            (normalized_timeline_id, int(timeline_revision))
            if normalized_timeline_id and timeline_revision is not None
            else None
        )
        if self._requires_async_media_import(specs):
            return self._start_media_import(
                specs,
                operation=operation,
                success_message=success_message,
                commit=commit,
                focus_frame_index=focus_frame_index,
                timeline_identity=timeline_identity,
                operation_token=operation_token,
            )

        self.video_scheduler.clear_frame_states()
        if not self._media_import_is_current(operation_token):
            return True
        if not self._load_external_sources(specs, operation_token=operation_token):
            return False
        if not self._media_import_is_current(operation_token):
            return True
        self._restore_timeline_identity(timeline_identity)
        if not self._media_import_is_current(operation_token):
            return True
        self._commit_media_source_settings(specs, operation_token=operation_token)
        if not self._media_import_is_current(operation_token):
            return True
        if commit is not None:
            commit.on_committed()
        if not self._media_import_is_current(operation_token):
            return True
        self._focus_media_frame(focus_frame_index, operation_token=operation_token)
        if not self._media_import_is_current(operation_token):
            return True
        self.source_status_changed.emit(success_message or self.describe_source())
        return True

    def _media_import_is_current(self, operation_token: MediaImportOperation) -> bool:
        return (
            not self._cleanup_started
            and self._media_import_lifecycle.is_current(operation_token)
        )

    def _restore_timeline_identity(self, identity: tuple[str, int] | None) -> None:
        if identity is None:
            return
        self.frame_manager.restore_timeline_identity(identity[0], identity[1])

    def _load_external_sources(
        self, source_specs: Iterable[MediaSourceSpec], *,
        operation_token: MediaImportOperation,
    ) -> bool:
        specs = [spec for spec in normalize_media_source_specs(source_specs) if spec.enabled]
        if not specs:
            self.error_occurred.emit(
                self.tr(
                    "Не выбраны поддерживаемые файлы или папки для источника кадров"
                )
            )
            return False

        self.stop_live_source()
        if not self._media_import_is_current(operation_token):
            return True
        buffer_settings = self.capture_settings.buffer_settings
        loaded = self.frame_manager.set_external_media_sources(
            specs,
            buffer_settings.size_mb,
            buffer_settings.auto_flush,
            buffer_settings.flush_threshold,
        )
        if not self._media_import_is_current(operation_token):
            return True
        if not loaded:
            reason = str(
                getattr(self.frame_manager, "last_external_source_error", "") or ""
            ).strip()
            message = self.tr("Не удалось подключить источник кадров")
            if reason:
                message = f"{message}: {reason}"
            self.error_occurred.emit(message)
            return False

        frame_count = self.frame_manager.get_frame_count()
        if frame_count > 0 and not self.frame_manager.has_video_external_source():
            first_frame = self.frame_manager.get_frame(0)
            if not self._media_import_is_current(operation_token):
                return True
            if first_frame is not None and not first_frame.isNull():
                self._last_preview = first_frame
                self.preview_updated.emit(first_frame)
                if not self._media_import_is_current(operation_token):
                    return True
        self.source_loaded.emit(self._format_source_specs(specs), frame_count)
        return True

    def _focus_media_frame(
        self, focus_frame_index: int | None, *,
        operation_token: MediaImportOperation,
    ) -> bool:
        if focus_frame_index is None:
            return False
        frame_count = self.frame_manager.get_frame_count()
        if frame_count <= 0:
            return False
        normalized_frame = max(0, min(int(focus_frame_index), frame_count - 1))
        if not self.frame_manager.set_current_frame(normalized_frame):
            logger.error(
                "Failed to select the first frame of the new source: frame=%s total=%s",
                normalized_frame,
                frame_count,
            )
            return False
        if not self._media_import_is_current(operation_token):
            return False
        cached = self.frame_manager.get_cached_external_frame(normalized_frame)
        if cached is not None and not cached.isNull():
            self._last_preview = cached
            self.preview_updated.emit(cached)
            return True
        frame = self.frame_manager.get_frame(normalized_frame)
        if not self._media_import_is_current(operation_token):
            return False
        if frame is not None and not frame.isNull():
            self._last_preview = frame
            self.preview_updated.emit(frame)
            return True
        return self.request_external_frame(normalized_frame)

    def _commit_media_source_settings(
        self, specs: Iterable[MediaSourceSpec], *,
        operation_token: MediaImportOperation | None = None,
    ) -> bool:
        normalized_specs = list(normalize_media_source_specs(specs))
        self._last_open_directory = self._resolve_last_open_directory(normalized_specs)
        committed = self.capture_settings.update_source_settings(
            source_type="media_files",
            source_path=self._format_source_specs(normalized_specs),
            source_paths=serialize_media_source_specs(normalized_specs),
            source_last_directory=self._last_open_directory,
        )
        if operation_token is None or self._media_import_is_current(operation_token):
            self.source_status_changed.emit(self.describe_source())
        return committed

    @staticmethod
    def _requires_async_media_import(specs: Iterable[MediaSourceSpec]) -> bool:
        for spec in specs:
            suffix = Path(spec.path).suffix.lower()
            if spec.kind in {SOURCE_KIND_IMAGE_FOLDER, SOURCE_KIND_VIDEO_FILE} or suffix in SUPPORTED_VIDEO_SUFFIXES:
                return True
        return False

    def _start_media_import(
        self, specs: list[MediaSourceSpec], *, operation: str,
        success_message: str, commit: MediaImportCommit | None = None,
        focus_frame_index: int | None = None,
        timeline_identity: tuple[str, int] | None = None,
        operation_token: MediaImportOperation,
    ) -> bool:
        settings = self.capture_settings.source_settings
        backend = str(getattr(settings, "backend", "auto") or "auto")
        job_id = self._media_import_jobs.start(
            specs, operation=operation, backend=backend,
            success_message=success_message,
        )
        if not self._media_import_is_current(operation_token):
            return True
        self._media_import_lifecycle.pending = PendingMediaImport(
            operation_token, job_id, focus_frame_index, timeline_identity, commit,
        )
        self.video_scheduler.clear_frame_states()
        if not self._media_import_is_current(operation_token):
            return True
        logger.info(
            "Media import scheduled: job_id=%s operation=%s sources=%s",
            job_id, operation, self._summarize_source_specs_for_log(specs),
        )
        self._emit_media_import_state(
            job_id=job_id, state="checking", operation=operation,
            message=self.tr("Импорт источников кадров..."),
            current=0, total=len(specs),
        )
        return True

    def _fail_media_import(self, result: MediaImportResult, message: str) -> None:
        pending = self._media_import_lifecycle.take_pending()
        if pending is None or not self._media_import_is_current(pending.operation):
            return
        logger.error("Media import failed: job_id=%s error=%s", result.job_id, message)
        self._emit_media_import_state(
            job_id=result.job_id,
            state="failed",
            operation=result.operation,
            message=self.tr("Импорт источников не выполнен"),
            error=message,
        )
        if self._media_import_is_current(pending.operation):
            self.error_occurred.emit(message)

    @Slot(object)
    def _on_media_import_finished(self, result: MediaImportResult) -> None:
        pending = self._media_import_lifecycle.pending
        if (pending is None or not self._media_import_is_current(pending.operation)
                or result.job_id != pending.job_id):
            return
        commit = pending.commit
        if result.success and commit is not None and not commit.matches(self.frame_manager):
            result = replace(
                result, success=False,
                error_message=self.tr("Таймлайн изменился во время загрузки результата монтажа"),
            )
        if not result.success:
            message = result.error_message or self.tr(
                "Не удалось импортировать источники кадров"
            )
            self._fail_media_import(result, message)
            return

        self._emit_media_import_state(
            job_id=result.job_id,
            state="committing",
            operation=result.operation,
            message=self.tr("Подключение импортированных источников..."),
            current=len(result.specs),
            total=len(result.specs),
        )
        # Signal consumers may cancel this request or open another source.
        if self._cleanup_started or not self._media_import_lifecycle.is_pending(pending):
            return
        if commit is not None and not commit.matches(self.frame_manager):
            self._fail_media_import(
                result,
                self.tr("Таймлайн изменился во время загрузки результата монтажа"),
            )
            return
        buffer_settings = self.capture_settings.buffer_settings
        reason = ""
        try:
            loaded = self.frame_manager.set_external_media_sources(
                result.specs,
                buffer_settings.size_mb,
                buffer_settings.auto_flush,
                buffer_settings.flush_threshold,
            )
            if self._cleanup_started or not self._media_import_lifecycle.is_pending(pending):
                return
            if loaded:
                self._restore_timeline_identity(pending.timeline_identity)
        except Exception as exc:
            logger.exception("Imported sources could not be installed")
            loaded = False
            reason = str(exc)
        if self._cleanup_started or not self._media_import_lifecycle.is_pending(pending):
            return
        if not loaded:
            reason = reason or str(
                getattr(self.frame_manager, "last_external_source_error", "") or ""
            ).strip()
            message = self.tr("Не удалось подключить импортированные источники кадров")
            if reason:
                message = f"{message}: {reason}"
            self._fail_media_import(result, message)
            return

        if result.first_frame is not None and not result.first_frame.isNull():
            pixmap = QPixmap.fromImage(result.first_frame)
            if not pixmap.isNull():
                source_generation = self.frame_manager.external_source_generation
                if self.frame_manager.cache_external_frame(
                    result.first_frame_index,
                    pixmap,
                    source_generation=source_generation,
                ):
                    if not self.frame_manager.cache_external_frame_image(
                        result.first_frame_index,
                        result.first_frame,
                        source_generation=source_generation,
                    ):
                        logger.warning(
                            "Media import first frame image cache insert failed: "
                            "frame=%s generation=%s",
                            result.first_frame_index,
                            source_generation,
                        )
                    self.video_scheduler.mark_frame_ready(result.first_frame_index)
                    if self._cleanup_started or not self._media_import_lifecycle.is_pending(pending):
                        return
                self._last_preview = pixmap

        completion_error = ""
        try:
            self._commit_media_source_settings(result.specs, operation_token=pending.operation)
            if self._cleanup_started or not self._media_import_lifecycle.is_pending(pending):
                return
            if commit is not None:
                commit.on_committed()
        except Exception as exc:
            logger.exception("Imported sources could not finalize their settings or frame data")
            completion_error = self.tr(
                "Источники подключены, но не удалось обновить настройки или привязанные данные: {error}"
            ).format(error=exc)
            self.error_occurred.emit(completion_error)
        if self._cleanup_started or not self._media_import_lifecycle.is_pending(pending):
            return
        self._media_import_lifecycle.take_pending()
        operation = pending.operation
        source_generation = self.frame_manager.external_source_generation

        def completion_is_current() -> bool:
            return (
                not self._cleanup_started
                and self._media_import_lifecycle.is_current(operation)
                and self.frame_manager.external_source_generation == source_generation
            )

        # Commit is complete before notifying presentation consumers. They may
        # immediately open another source, which owns all subsequent signals.
        self._emit_media_import_state(
            job_id=result.job_id,
            state="failed" if completion_error else "ready",
            operation=result.operation,
            message=completion_error or result.status_message or self.describe_source(),
            error=completion_error,
            current=len(result.specs),
            total=len(result.specs),
        )
        if not completion_is_current():
            return
        frame_count = self.frame_manager.get_frame_count()
        self.source_loaded.emit(self._format_source_specs(result.specs), frame_count)
        if not completion_is_current():
            return
        focused_new_frame = self._focus_media_frame(
            pending.focus_frame_index, operation_token=pending.operation,
        )
        if not completion_is_current():
            return
        if (
            not focused_new_frame
            and self._last_preview is not None
            and not self._last_preview.isNull()
        ):
            self.preview_updated.emit(self._last_preview)

    def _cancel_media_import_jobs(
        self, *, timeout_ms: int = 0, emit_state: bool = True,
        operation_token: MediaImportOperation | None = None,
    ) -> bool:
        if operation_token is None:
            operation_token = self._media_import_lifecycle.begin()
        pending = self._media_import_lifecycle.take_pending()
        stopped = self._media_import_jobs.cancel(timeout_ms=timeout_ms)
        if (pending is not None and emit_state
                and self._media_import_is_current(operation_token)):
            self._emit_media_import_state(
                job_id=pending.job_id, state="cancelled", operation="",
                message=self.tr("Импорт источников отменён"),
            )
        return stopped

    @property
    def is_media_update_pending(self) -> bool:
        return self._media_import_lifecycle.pending is not None

    def has_active_media_import(self) -> bool:
        return bool(self._media_import_jobs.job_ids)

    def active_media_import_summary(self) -> str:
        jobs = self._media_import_jobs.job_ids
        if not jobs:
            return ""
        state = dict(self._media_import_state)
        message = str(state.get("message") or "").strip()
        operation = str(state.get("operation") or "").strip()
        current = state.get("current")
        total = state.get("total")
        parts = []
        if message:
            parts.append(message)
        if operation:
            parts.append(f"operation={operation}")
        if current is not None and total is not None:
            parts.append(f"{current}/{total}")
        parts.append(f"jobs={','.join(str(job_id) for job_id in jobs)}")
        return "; ".join(parts)

    def wait_for_active_media_import(self, *, timeout_ms: int = 0) -> bool:
        return self._media_import_jobs.wait(timeout_ms=max(0, int(timeout_ms)))

    def cancel_active_media_import(self, *, timeout_ms: int = 5000) -> bool:
        return self._cancel_media_import_jobs(timeout_ms=max(0, int(timeout_ms)))



    def _resolve_last_open_directory(self, source_specs: Iterable[MediaSourceSpec]) -> str:
        for spec in source_specs:
            path = Path(spec.path)
            if path.is_dir():
                return str(path)
            if path.parent:
                return str(path.parent)
        return self._last_open_directory

    def _source_settings_specs(self, source_settings: "SourceSettings") -> list[MediaSourceSpec]:
        specs = normalize_media_source_specs(getattr(source_settings, "source_paths", []))
        if specs:
            return specs
        return normalize_media_source_specs(source_settings.source_path)

    def start_live_source(self) -> bool:
        """Return request acceptance; first accepted frame emits stream_started later."""
        if self._cleanup_started:
            return False
        try:
            request = LiveSourceRequest.from_settings(self._live_generation + 1, self.capture_settings.source_settings)
        except (TypeError, ValueError) as exc:
            self.error_occurred.emit(self.tr("Live-источник недоступен: {error}").format(error=exc))
            return False
        if not supports_live_source_capture():
            message = live_source_unavailable_message()
            self.source_status_changed.emit(message)
            self.error_occurred.emit(message)
            return False
        if self.is_stream_active and self._live_request and self._live_request.identity == request.identity:
            return True
        self._cancel_media_import_jobs()
        self._live_generation = request.generation
        self._live_request = request
        self._last_preview = None
        self.last_live_frame_metadata = {}
        try:
            self._live.start(request)
        except Exception as exc:
            self._live_request = None
            self.error_occurred.emit(self.tr("Не удалось запустить live-источник: {error}").format(error=exc))
            return False
        self._stream_state = "starting"
        self._capture_timer.start()
        self.stream_state_changed.emit("starting")
        if self._live_is_current(request):
            self.source_status_changed.emit(self.tr("Live-источник запускается; остановка доступна без ожидания чтения."))
        return self._live_is_current(request)

    def clear_project_source(self) -> None:
        """Discard current-source jobs before the project timeline is cleared."""
        self.cancel_active_media_import(timeout_ms=0)
        if self._fingerprint_controller.is_running:
            self.cancel_source_fingerprint()
        self.video_scheduler.cancel()
        self.stop_live_source()
        self._last_preview = None

    def stop_live_source(self) -> bool:
        """Revoke publication immediately; actual process exit is asynchronous."""
        if self._stream_state in {"stopped", "stopping"}:
            return False
        was_active = True
        self._live_generation += 1
        stop_generation = self._live_generation
        self._live_request = None
        if self._capture_timer is not None:
            self._capture_timer.stop()
        self._stream_state = "stopping"
        self._last_preview = None
        self.last_live_frame_metadata = {}
        self._stop_recording_state()
        if self._live_generation != stop_generation:
            return was_active
        if not self._cleanup_started:
            self.stream_state_changed.emit("stopping")
        if self._live_generation == stop_generation:
            self._live.stop()
        return was_active

    def _stop_recording_state(self):
        previous = self._recording_state
        if previous in {"stopped", "stopping"}:
            return
        self._recording_state = "stopped" if previous == "starting" else "stopping"
        self._recording_owns_start = False
        if previous in {"recording", "paused"}:
            self._storage_finalizing = True
            self.frame_manager.finish_storage()
        if self._cleanup_started:
            return
        if previous == "starting":
            self.recording_start_aborted.emit()

    def start_recording(self, *, replace_external=False) -> bool:
        if self.frame_manager.has_external_source() and not replace_external:
            self.error_occurred.emit(self.tr("Подтвердите замену файлового таймлайна перед записью"))
            return False
        if self._cleanup_started:
            return False
        if self._recording_state in {"starting", "recording"}:
            return True
        if self._recording_state == "paused":
            return self.resume_recording()
        if self._storage_finalizing:
            self.error_occurred.emit(self.tr("Сохранение предыдущей записи ещё не завершено"))
            return False
        owned_start = not self.is_stream_active
        self._recording_timeline_identity = (self.frame_manager.timeline_id, self.frame_manager.timeline_revision)
        if not self.start_live_source():
            return False
        self._record_after_ns = time.monotonic_ns()
        self._recording_owns_start = owned_start
        self._recording_state = "starting"
        self.recording_starting.emit()
        return self._recording_state == "starting"

    def _configure_recording_storage(self) -> None:
        buffer = getattr(self.capture_settings, "buffer_settings", None)
        series = getattr(self.capture_settings, "image_series_settings", None)
        self.frame_manager.configure_storage(
            memory_limit_mb=min(1024, max(1, int(getattr(buffer, "size_mb", 1024)))),
            fmt=str(getattr(series, "format", "PNG")).upper(),
            quality=int(getattr(series, "jpg_quality", 95)),
            compression_level=int(getattr(series, "png_compression_level", 1)),
            strip_alpha=bool(getattr(series, "strip_alpha", True)),
            grayscale=bool(getattr(series, "grayscale", False)),
            channel=str(getattr(series, "channel", "none")),
            filename_template=str(getattr(series, "filename_template", "capture_{timestamp}_{index:06d}")),
        )

    def _on_storage_failed(self, message: str) -> None:
        if self._recording_state in {"recording", "paused"}:
            self.stop_recording()
            self.error_occurred.emit(self.tr("Ошибка сохранения кадра: {error}").format(error=message))
        elif self._storage_finalizing:
            self.error_occurred.emit(self.tr("Ошибка сохранения кадра: {error}").format(error=message))

    def _on_storage_settled(self) -> None:
        self._storage_finalizing = False
        if self._recording_state == "stopping":
            self._recording_state = "stopped"
            if not self._cleanup_started:
                self.recording_stopped.emit()

    def pause_recording(self) -> bool:
        if self._recording_state != "recording":
            return False
        self._recording_state = "paused"
        self.recording_paused.emit()
        return True

    def resume_recording(self) -> bool:
        if self._recording_state != "paused" or self._stream_state != "playing":
            return False
        self._record_after_ns = time.monotonic_ns()
        self._recording_state = "recording"
        self.recording_resumed.emit()
        return True

    def stop_recording(self) -> bool:
        if self._recording_state in {"stopped", "stopping"}:
            return False
        cancel_open = self._recording_state == "starting" and self._recording_owns_start
        self._stop_recording_state()
        if cancel_open:
            self.stop_live_source()
        return True

    @property
    def recording_state(self):
        return self._recording_state

    @property
    def stream_state(self):
        return self._stream_state

    def show_current_preview(self) -> None:
        if self._last_preview is not None and not self._last_preview.isNull():
            self.preview_updated.emit(self._last_preview)

    def calibration_frame_snapshot(self) -> dict:
        """Copy live pixels without acquiring a second device.

        This source key identifies the Capture session, not a physical camera.
        The consumer separately verifies optical settings and processing state.
        """
        source = self.calibration_source_context()
        metadata = dict(self.last_live_frame_metadata)
        import numpy as np
        from PySide6.QtGui import QImage
        image = self._last_preview.toImage().convertToFormat(QImage.Format.Format_RGB888)
        if image.width() * image.height() > 32_000_000:
            raise ValueError(self.tr("Кадр превышает лимит калибровки: 32 миллиона пикселей."))
        rows = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())
        rgb = rows[:, :image.width() * 3].reshape(image.height(), image.width(), 3)
        return {"image": rgb[:, :, ::-1].copy(), "source_key": source["source_revision"],
                "sequence": metadata["sequence"], "provenance": metadata}

    def _calibration_source_descriptor(self, request, width, height):
        return {"source_id": request.identity,
                "source_revision": f"capture:{self._calibration_source_authority}:{request.generation}",
                "geometry": {"image_size": [width, height],
                    "sensor_mode": f"capture-live:{request.source_type}:{request.backend}:{width}x{height}",
                    "orientation": 0, "crop": None, "binning": [1, 1], "processing_chain": []}}

    def calibration_source_context(self) -> dict:
        """Read fresh owned metadata, never acquire or decode an extra frame.

        A process-local authority plus generation requires explicit operator
        confirmation after reopen/replacement, even when indices and sizes match.
        """
        request = self._live_request
        metadata = dict(self.last_live_frame_metadata)
        if (self._stream_state != "playing" or not self._live_is_current(request)
                or metadata.get("generation") != request.generation
                or metadata.get("source_identity") != request.identity
                or LiveSourceRequest.from_settings(request.generation, self.capture_settings.source_settings).identity != request.identity
                or self._last_preview is None or self._last_preview.isNull()):
            raise ValueError(self.tr("Сначала запустите камеру или поток во вкладке «Захват»."))
        age = time.monotonic_ns() - int(metadata.get("acquired_monotonic_ns", 0))
        if not 0 <= age <= 5_000_000_000:
            raise ValueError(self.tr("Свежего кадра камеры нет. Проверьте поток захвата."))
        source = metadata.get("calibration_source")
        expected = self._calibration_source_descriptor(request, self._last_preview.width(), self._last_preview.height())
        if source != expected:
            raise ValueError(self.tr("Кадр не содержит актуальное происхождение источника калибровки."))
        from copy import deepcopy
        return deepcopy(source)

    def calibration_provenance_for_preview(self, pixmap) -> dict:
        """Provenance only for the exact owned preview being handed to Canvas."""
        if (not isinstance(pixmap, QPixmap) or self._last_preview is None
                or pixmap.cacheKey() != self._last_preview.cacheKey()):
            return {}
        try:
            source = self.calibration_source_context()
        except ValueError:
            return {}
        return {"live_source": {**dict(self.last_live_frame_metadata), "calibration_source": source}}

    @property
    def is_stream_active(self) -> bool:
        return self._stream_state in {"starting", "playing", "stopping", "shutdown_blocked"}

    @property
    def is_recording(self) -> bool:
        return self._recording_state == "recording"

    @property
    def is_paused(self) -> bool:
        return self._recording_state == "paused"

    def cleanup(self) -> None:
        if self._cleanup_started:
            return
        self._cleanup_started = True
        if self._source_fingerprint_job_id is not None:
            self._finish_source_fingerprint(self._source_fingerprint_job_id, "cancelled")
        self._fingerprint_controller.shutdown()
        self._cancel_media_import_jobs(emit_state=False)
        self._media_import_jobs.shutdown()
        self.video_scheduler.cleanup()
        self.stop_live_source()
        self._live.close()
        if self._capture_timer is not None:
            self._capture_timer.stop()
            self._capture_timer = None
