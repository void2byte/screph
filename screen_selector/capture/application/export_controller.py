"""Controller for exporting captured frames."""

from __future__ import annotations

from dataclasses import dataclass, replace
from copy import deepcopy
from collections import OrderedDict
from datetime import datetime, timezone
import logging
import math
import os
from pathlib import Path
import tempfile
import threading
import uuid
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFileDialog
from shiboken6 import isValid

from utils.app_paths import get_runtime_file
from runtime.qt_jobs import CommittedJobValue, JobCancelled, JobResult, JobStatus, QtJobController
from utils.file_publication import write_json_atomic
from ..domain.capture_export import CAPTURE_EXPORT_SCHEMA_VERSION
from ..domain.image_output import save_new_capture_image
from .video_cut_editor import (
    TimelineVideoExportRequest,
    VideoCutEditor,
)

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)


def _save_png_frame(image: QImage, file_path: str, *, png_level: int, strip_alpha: bool) -> bool:
    if not isinstance(image, QImage) or image.isNull():
        logger.error("Cannot export an empty or unsupported frame: %s", file_path)
        return False
    if strip_alpha and image.hasAlphaChannel():
        image = image.convertToFormat(QImage.Format_RGB888)
    save_new_capture_image(
        image, file_path, image_format="png", quality=100, compression_level=png_level
    )
    return True


@dataclass(frozen=True, slots=True)
class FrameExportSelection:
    start_frame: int
    end_frame: int
    selection_id: str = ""
    source: str = "timeline"
    label: str = ""
    tags: tuple[str, ...] = ()
    note: str = ""

    @property
    def normalized_start_frame(self) -> int:
        return min(self.start_frame, self.end_frame)

    @property
    def normalized_end_frame(self) -> int:
        return max(self.start_frame, self.end_frame)


@dataclass(frozen=True, slots=True)
class ExportFramesRequest:
    export_dir: str | None = None
    format: str = "png"
    selection: FrameExportSelection | None = None
    selections: tuple[FrameExportSelection, ...] = ()


@dataclass(frozen=True, slots=True)
class ExportJob:
    export_path: str
    frames: tuple[QImage, ...]
    selection: FrameExportSelection | None = None


class _ExportProgress:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: tuple[int, int] | None = None

    def update(self, current: int, total: int) -> None:
        with self._lock:
            self._latest = (current, total)

    def take(self) -> tuple[int, int] | None:
        with self._lock:
            latest, self._latest = self._latest, None
        return latest


def _write_png_export(
    jobs: tuple[ExportJob, ...],
    documents: tuple[tuple[Path, dict], ...],
    *,
    png_level: int,
    strip_alpha: bool,
    checkpoint: Callable[[], None],
    progress: _ExportProgress,
) -> str:
    total = sum(len(job.frames) for job in jobs)
    written = 0
    for job in jobs:
        checkpoint()
        Path(job.export_path).mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(job.frames, start=1):
            checkpoint()
            file_path = str(Path(job.export_path) / f"frame_{index:06d}.png")
            if not _save_png_frame(
                frame, file_path, png_level=png_level, strip_alpha=strip_alpha
            ):
                raise OSError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось сохранить кадр {index}: {file_path}",
                ).format(index=index, file_path=file_path))
            written += 1
            progress.update(written, total)
    # The root manifest is the last file, and appears only after all frames.
    for path, payload in documents:
        checkpoint()
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, payload)
    return QCoreApplication.translate(
        "CaptureMessages",
        "Успешно экспортировано {written} кадров",
    ).format(written=written)


class ExportController(QObject):
    """Coordinates export jobs and PNG auto-save."""

    export_started = Signal(str)
    export_progress = Signal(int, int)
    export_finished = Signal(bool, str)
    auto_save_triggered = Signal()
    error_occurred = Signal(str)

    def __init__(
        self,
        frame_manager: "FrameManager",
        capture_settings: "CaptureSettings",
        parent=None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.capture_settings = capture_settings
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._on_job_finished)
        self._active_kind = ""
        self._export_operations = OrderedDict()
        self._last_start_error = ""
        self._auto_save_checkpoint: int | None = None
        self._closed = False
        self._lifetime_cancel = threading.Event()
        lifetime_cancel = self._lifetime_cancel
        self.destroyed.connect(lambda *_: lifetime_cancel.set())
        self._progress = _ExportProgress()
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(100)
        self._progress_timer.timeout.connect(self._drain_progress)
        self._last_export_directory = str(
            get_runtime_file("screen_selector", "capture", "exports")
        )
        self._auto_save_timer = QTimer(self)
        self._frames_observed = self.frame_manager.get_frame_count()
        self._last_auto_save_count = 0
        self._setup_auto_save()
        self._connect_signals()
        self._on_auto_save_changed(self.capture_settings.auto_save)
        logger.info("ExportController initialized")

    def _setup_auto_save(self):
        self._auto_save_timer.timeout.connect(self._check_auto_save)

    def _connect_signals(self):
        self.capture_settings.auto_save_changed.connect(self._on_auto_save_changed)
        self.frame_manager.frame_added.connect(self._on_frame_added)

    def _on_auto_save_changed(self, enabled: bool):
        if enabled and not self._closed:
            self._auto_save_timer.start(5000)
        else:
            self._auto_save_timer.stop()

    def _on_frame_added(self, _frame_index: int):
        self._frames_observed += 1
        if self.capture_settings.auto_save:
            self._check_auto_save()

    def _check_auto_save(self):
        try:
            if self._closed or self.is_exporting or not self.capture_settings.auto_save:
                return
            frame_count = self.frame_manager.get_frame_count()
            auto_save_interval = self.capture_settings.export_settings.auto_save_interval
            frames_since_last_save = self._frames_observed - self._last_auto_save_count
            if frames_since_last_save >= auto_save_interval and frame_count > 0:
                self._perform_auto_save()
        except Exception as exc:
            logger.error("Auto-save check failed: %s", exc)

    def _perform_auto_save(self):
        try:
            export_path = self._new_auto_save_directory("autosave")
            self._export_png_internal(str(export_path), auto_save=True)
        except Exception as exc:
            logger.error("Auto-save failed: %s", exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка автосохранения: {exc}",
            ).format(exc=exc))

    def export_png(
        self,
        export_dir: str | None = None,
        request: ExportFramesRequest | None = None,
    ):
        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                self.error_occurred.emit(QCoreApplication.translate(
                    "CaptureMessages",
                    "Нет кадров для экспорта",
                ))
                return False

            normalized_request = request or ExportFramesRequest(export_dir=export_dir)
            if not export_dir:
                export_dir = normalized_request.export_dir
            if not export_dir:
                export_dir = QFileDialog.getExistingDirectory(
                    None,
                    self.tr("Выберите директорию для сохранения PNG кадров"),
                    self._last_export_directory,
                )

            if not export_dir:
                return False

            self._last_export_directory = export_dir
            normalized_request = ExportFramesRequest(
                export_dir=export_dir,
                format=normalized_request.format,
                selection=normalized_request.selection,
                selections=normalized_request.selections,
            )
            return self._export_png_internal(export_dir, request=normalized_request)
        except Exception as exc:
            logger.error("PNG export failed: %s", exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при экспорте PNG: {exc}",
            ).format(exc=exc))
            return False

    def start_png_export(self, request: ExportFramesRequest) -> dict:
        """Start an explicitly addressed export and return its owner correlation.

        This port never opens a directory dialog. Publication is observed through
        export_operation_status; a scheduling receipt is not a completed export.
        """
        if not request.export_dir:
            raise ValueError("capture.export_directory_required")
        if not self._export_png_internal(str(request.export_dir), request=request):
            raise RuntimeError(self._last_start_error or "capture.export_start_failed")
        self._last_export_directory = str(request.export_dir)
        active = self._jobs.active_request
        if active is None:
            raise RuntimeError("capture.export_receipt_missing")
        return self.export_operation_status(active.job_id)

    def export_operation_status(self, job_id: str) -> dict:
        if not isValid(self):
            raise RuntimeError("capture.export_owner_unavailable")
        record = self._export_operations.get(job_id)
        if record is None:
            raise ValueError("capture.export_operation_unknown")
        return deepcopy(record)

    def cancel_export_operation(self, job_id: str) -> dict:
        if not isValid(self):
            raise RuntimeError("capture.export_owner_unavailable")
        record = self._export_operations.get(job_id)
        if record is None:
            raise ValueError("capture.export_operation_unknown")
        if record["state"] in {"pending", "cancelling"}:
            active = self._jobs.active_request
            if active is None or active.job_id != job_id:
                raise RuntimeError("capture.export_operation_not_active")
            self._jobs.cancel(self.tr("Экспорт PNG отменён владельцем задания."))
            record["state"] = "cancelling"
        return deepcopy(record)

    def export_timeline_video(self, output_path: str | None = None) -> bool:
        try:
            return self._schedule_timeline_video(output_path)
        except Exception as exc:
            logger.exception("Could not schedule timeline video export")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка экспорта видео: {exc}",
            ).format(exc=exc))
            return False

    def _schedule_timeline_video(self, output_path: str | None) -> bool:
        if self._closed or self.is_exporting:
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Экспорт недоступен: контроллер закрыт или занят",
            ))
            return False
        clips = tuple(deepcopy(self.frame_manager.get_timeline_media_clips()))
        if not clips:
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "На таймлайне нет клипов для экспорта видео",
            ))
            return False
        if any(str(clip.get("source_kind") or "") != "video_file" for clip in clips):
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Экспорт смешанного таймлайна в видео пока недоступен: уберите "
                    "изображения или экспортируйте их в PNG",
                )
            )
            return False
        fps_values = {
            round(float(clip.get("fps") or 0.0), 6)
            for clip in clips
            if float(clip.get("fps") or 0.0) > 0
        }
        if len(fps_values) != 1 or any(
            not math.isfinite(float(clip.get("fps") or 0.0))
            or float(clip.get("fps") or 0.0) <= 0 for clip in clips
        ):
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Нельзя экспортировать видео: FPS исходных клипов неизвестен или "
                    "различается",
                )
            )
            return False
        dimensions = {
            (
                int(clip.get("width") or 0),
                int(clip.get("height") or 0),
            )
            for clip in clips
        }
        if len(dimensions) != 1 or any(width <= 0 or height <= 0 for width, height in dimensions):
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Нельзя экспортировать видео: размер исходных клипов неизвестен или "
                    "различается",
                )
            )
            return False
        if not output_path:
            default_path = Path(self._last_export_directory) / "timeline_export.mp4"
            output_path, _selected_filter = QFileDialog.getSaveFileName(
                None,
                self.tr("Экспорт смонтированного видео"),
                str(default_path),
                self.tr("Видео MP4 (*.mp4)"),
            )
        normalized_path = str(output_path or "").strip()
        if not normalized_path:
            return False
        output = Path(normalized_path)
        if output.suffix.lower() != ".mp4":
            output = output.with_suffix(".mp4")
        if output.exists():
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Файл экспорта уже существует: {name}",
                ).format(name=output.name)
            )
            return False

        request = TimelineVideoExportRequest(
            output_path=output,
            clips=clips,
            fps=next(iter(fps_values)),
        )
        progress = self._progress
        lifetime_cancel = self._lifetime_cancel

        def execute(_job_request, token):
            result = VideoCutEditor().export_timeline_video(
                request,
                progress_callback=progress.update,
                cancel_check=lambda: lifetime_cancel.is_set() or token.is_cancelled,
            )
            return QCoreApplication.translate(
                "CaptureMessages",
                "Видео экспортировано: {result}",
            ).format(result=result)

        self._last_export_directory = str(output.parent)
        self._start_export("VIDEO", execute)
        logger.info(
            "Timeline video export scheduled: clips=%s output=%s",
            len(clips),
            output.name,
        )
        return True

    def export_png_sync(
        self,
        export_dir: str,
        request: ExportFramesRequest | None = None,
    ) -> bool:
        """Synchronously export frames to PNG.

        This is used during application shutdown, where starting a QThread would
        race against widget/controller cleanup.
        """
        try:
            if self._closed or self.is_exporting:
                raise RuntimeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Экспорт недоступен: контроллер закрыт или занят",
                ))
            if self.frame_manager.get_frame_count() <= 0:
                raise RuntimeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Нет кадров для экспорта",
                ))
            export_path = str(export_dir or "").strip()
            if not export_path:
                raise RuntimeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Не задана директория экспорта",
                ))

            export_jobs = self._build_export_jobs(export_path, request)
            if not export_jobs:
                raise RuntimeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Нет кадров для экспорта",
                ))
            documents = self._build_export_documents(export_path, export_jobs, request)
            self._preflight_export(export_jobs, documents)
            settings = self.capture_settings.export_settings
            message = _write_png_export(
                export_jobs, documents,
                png_level=settings.png_compression_level,
                strip_alpha=settings.png_strip_alpha,
                checkpoint=lambda: None, progress=_ExportProgress(),
            )
            self._last_export_directory = export_path
            self.export_finished.emit(
                True,
                QCoreApplication.translate(
                    "CaptureMessages",
                    "{message} в {export_path}",
                ).format(message=message, export_path=export_path),
            )
            logger.info(
                "Synchronous PNG export completed: %s frames to %s",
                sum(len(job.frames) for job in export_jobs),
                export_path,
            )
            return True
        except Exception as exc:
            logger.exception("Synchronous PNG export failed")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка синхронного экспорта PNG: {exc}",
            ).format(exc=exc))
            return False

    @staticmethod
    def _new_auto_save_directory(reason: str) -> Path:
        if not reason or any(not (char.isascii() and (char.isalnum() or char == "_")) for char in reason):
            raise ValueError("Invalid autosave reason")
        directory = get_runtime_file("screen_selector", "capture", "autosave")
        directory.mkdir(parents=True, exist_ok=True)
        reason_prefix = f"{reason}_"
        prefix = f"{reason_prefix}{datetime.now():%Y%m%d_%H%M%S}_"
        return Path(tempfile.mkdtemp(prefix=prefix, dir=directory))

    def auto_save_recording_now(self, *, reason: str = "shutdown") -> tuple[bool, str]:
        """Synchronously write a capture autosave bundle."""
        export_path = self._new_auto_save_directory(reason)
        checkpoint = self._frames_observed
        ok = self.export_png_sync(str(export_path))
        if ok:
            self._last_auto_save_count = checkpoint
            self.auto_save_triggered.emit()
            logger.info("Capture recording autosaved to %s", export_path)
        return ok, str(export_path)

    def _export_png_internal(
        self,
        export_path: str,
        auto_save: bool = False,
        request: ExportFramesRequest | None = None,
    ) -> bool:
        try:
            self._last_start_error = ""
            if self._closed or self.is_exporting:
                raise RuntimeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Экспорт недоступен: контроллер закрыт или занят",
                ))
            export_jobs = self._build_export_jobs(export_path, request)
            if not export_jobs:
                raise RuntimeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Нет кадров для экспорта",
                ))
            documents = self._build_export_documents(export_path, export_jobs, request)
            self._preflight_export(export_jobs, documents)
            settings = self.capture_settings.export_settings
            png_level = settings.png_compression_level
            strip_alpha = settings.png_strip_alpha
            progress = self._progress
            lifetime_cancel = self._lifetime_cancel

            def execute(_request, token):
                def checkpoint():
                    token.checkpoint()
                    if lifetime_cancel.is_set():
                        raise JobCancelled(QCoreApplication.translate(
                            "CaptureMessages",
                            "Экспорт отменен при закрытии",
                        ))

                message = _write_png_export(
                    export_jobs, documents,
                    png_level=png_level, strip_alpha=strip_alpha,
                    checkpoint=checkpoint, progress=progress,
                )
                return CommittedJobValue({"message": QCoreApplication.translate(
                    "CaptureMessages",
                    "{message} в {export_path}",
                ).format(message=message, export_path=export_path),
                    "files": [(Path(job.export_path) / f"frame_{index:06d}.png").relative_to(export_path).as_posix()
                              for job in export_jobs for index in range(1, len(job.frames) + 1)]
                             + [path.relative_to(export_path).as_posix() for path, _payload in documents]})

            operation = self._start_export(
                "PNG", execute,
                auto_save_checkpoint=self._frames_observed if auto_save else None,
            )
            self._export_operations[operation.job_id] = {
                "job_id": operation.job_id, "state": "pending", "format": "png",
                "directory": str(export_path), "frame_count": sum(len(job.frames) for job in export_jobs),
                "files": [], "partial_files_possible": True, "error_code": "", "message": "",
            }
            # Keep active receipts; only old terminal observations may be pruned.
            for identity, record in tuple(self._export_operations.items()):
                if len(self._export_operations) <= 64:
                    break
                if record["state"] not in {"pending", "cancelling"}:
                    del self._export_operations[identity]
            logger.info("Started PNG export of %s jobs to %s", len(export_jobs), export_path)
            return True
        except Exception as exc:
            self._last_start_error = str(exc)
            logger.exception("Could not schedule PNG export")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при экспорте PNG: {exc}",
            ).format(exc=exc))
            return False

    def _start_export(self, kind: str, execute, *, auto_save_checkpoint: int | None = None):
        self._active_kind = kind
        self._auto_save_checkpoint = auto_save_checkpoint
        self._progress.take()
        try:
            operation = self._jobs.start(f"capture.export.{kind.lower()}", execute)
        except Exception:
            self._active_kind = ""
            self._auto_save_checkpoint = None
            raise
        self._progress_timer.start()
        self.export_started.emit(kind)
        return operation

    @Slot()
    def _drain_progress(self) -> None:
        progress = self._progress.take()
        if progress is not None and not self._closed:
            self.export_progress.emit(*progress)

    @Slot(object)
    def _on_job_finished(self, result: JobResult) -> None:
        record = self._export_operations.get(result.request.job_id)
        if record is not None:
            committed = dict(result.value) if result.ok and isinstance(result.value, dict) else {}
            record.update(state="completed" if result.ok else
                          "cancelled" if result.status == JobStatus.CANCELLED else "failed",
                          files=list(committed.get("files") or []), partial_files_possible=not result.ok,
                          error_code=result.error.code.value if result.error else "",
                          message=str(committed.get("message") or (result.error.message if result.error else "")))
        self._progress_timer.stop()
        self._drain_progress()
        checkpoint = self._auto_save_checkpoint
        self._active_kind = ""
        self._auto_save_checkpoint = None
        if result.ok and checkpoint is not None:
            self._last_auto_save_count = checkpoint
            if not self._closed:
                self.auto_save_triggered.emit()
        if not self._closed:
            value = result.value.get("message", "") if isinstance(result.value, dict) else result.value
            message = str(value) if result.ok else (
                result.error.message if result.error else QCoreApplication.translate(
                    "CaptureMessages",
                    "Экспорт завершился без результата",
                )
            )
            self.export_finished.emit(result.ok, message)

    @staticmethod
    def _preflight_export(
        jobs: tuple[ExportJob, ...], documents: tuple[tuple[Path, dict], ...],
    ) -> None:
        for job in jobs:
            for index in range(1, len(job.frames) + 1):
                path = Path(job.export_path) / f"frame_{index:06d}.png"
                if os.path.lexists(path):
                    raise FileExistsError(QCoreApplication.translate(
                        "CaptureMessages",
                        "Файл экспорта уже существует: {path}",
                    ).format(path=path))
        for path, _payload in documents:
            if os.path.lexists(path):
                raise FileExistsError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Файл экспорта уже существует: {path}",
                ).format(path=path))

    def _collect_frames(
        self, selection: FrameExportSelection | None = None,
    ) -> tuple[QImage, ...]:
        frame_count = self.frame_manager.get_frame_count()
        start = 0 if selection is None else max(0, selection.normalized_start_frame)
        end = frame_count - 1 if selection is None else min(
            frame_count - 1, selection.normalized_end_frame
        )
        frames = []
        for index in range(start, end + 1):
            frame = self.frame_manager.get_frame(index)
            if frame is None:
                if self.frame_manager.is_uncached_video_frame(index):
                    raise RuntimeError(
                        QCoreApplication.translate(
                            "CaptureMessages",
                            "Экспорт видео недоступен до фонового декодирования кадров: "
                            "кадр {value}. Используйте асинхронный экспорт видео.",
                        ).format(value=index + 1)
                    )
                raise RuntimeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Кадр {value} недоступен для экспорта",
                ).format(value=index + 1))
            image = frame.toImage() if isinstance(frame, QPixmap) else frame
            if not isinstance(image, QImage):
                raise TypeError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Неподдерживаемый тип кадра {value}",
                ).format(value=index + 1))
            # Detach on the GUI thread; workers never hold QPixmaps or live frames.
            frames.append(image.copy())
        return tuple(frames)

    def _build_export_jobs(
        self, export_path: str, request: ExportFramesRequest | None = None,
    ) -> tuple[ExportJob, ...]:
        if not str(export_path or "").strip():
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Не задана директория экспорта",
            ))
        if request is not None and request.format != "png":
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Экспорт кадров поддерживает только PNG",
            ))
        selections = () if request is None else tuple(request.selections)
        if request is not None and not selections and request.selection is not None:
            selections = (request.selection,)
        if not selections:
            frames = self._collect_frames()
            return (ExportJob(export_path=export_path, frames=frames),) if frames else ()

        jobs = []
        last_frame = self.frame_manager.get_frame_count() - 1
        for index, selection in enumerate(selections, start=1):
            start = max(0, selection.normalized_start_frame)
            end = min(last_frame, selection.normalized_end_frame)
            if start > end:
                raise ValueError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Диапазон кадров находится вне таймлайна",
                ))
            selection = replace(selection, start_frame=start, end_frame=end, tags=tuple(selection.tags))
            frames = self._collect_frames(selection)
            path = export_path if len(selections) == 1 else os.path.join(
                export_path, self._selection_directory_name(index, selection)
            )
            jobs.append(ExportJob(export_path=path, frames=frames, selection=selection))
        return tuple(jobs)

    def _selection_directory_name(
        self,
        index: int,
        selection: FrameExportSelection,
    ) -> str:
        return (
            f"selection_{index:03d}_"
            f"{selection.normalized_start_frame + 1:06d}_"
            f"{selection.normalized_end_frame + 1:06d}"
        )

    def _write_export_manifest(
        self,
        export_path: str,
        export_jobs: tuple[ExportJob, ...],
        request: ExportFramesRequest | None,
        coordinate_contract: dict | None = None,
    ) -> None:
        for path, payload in self._build_export_documents(
            export_path, export_jobs, request, coordinate_contract
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(path, payload)

    def _build_export_documents(
        self, export_path: str, export_jobs: tuple[ExportJob, ...],
        request: ExportFramesRequest | None, coordinate_contract: dict | None = None,
    ) -> tuple[tuple[Path, dict], ...]:
        if request is not None and request.format != "png":
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Экспорт кадров поддерживает только PNG",
            ))
        if coordinate_contract is None:
            coordinate_contract = self._capture_timeline_coordinate_contract()
        created_at = datetime.now(timezone.utc).isoformat()
        batch_id = f"export_{uuid.uuid4().hex}"
        job_entries = [
            self._build_job_manifest_entry(index, export_path, export_job)
            for index, export_job in enumerate(export_jobs, start=1)
        ]
        assets = []
        for job_entry in job_entries:
            assets.extend(list(job_entry.get("assets") or []))
        manifest_payload = {
            "json_role": "capture_export_manifest",
            "schema_version_semver": CAPTURE_EXPORT_SCHEMA_VERSION,
            "schema_version": 1,
            "producer": "Screph",
            "batch_id": batch_id,
            "created_at": created_at,
            "format": "png" if request is None else request.format,
            "root_export_path": export_path,
            "coordinate_contract": coordinate_contract,
            "assets": assets,
            "jobs": job_entries,
            "metadata": {
                "frame_count": sum(len(export_job.frames) for export_job in export_jobs),
                "selection_count": sum(
                    1 for export_job in export_jobs if export_job.selection is not None
                ),
            },
        }
        if request is None:
            manifest_payload["metadata"]["current_frame"] = (
                self.frame_manager.get_current_frame_number()
            )
        documents = []
        for index, export_job in enumerate(export_jobs, start=1):
            if export_job.selection is not None:
                payload = self._build_selection_sidecar(
                    index, export_path, export_job, created_at, coordinate_contract
                )
                documents.append((Path(export_job.export_path) / "selection_export.json", payload))
        documents.append((Path(export_path) / "export_manifest.json", manifest_payload))
        return tuple(documents)

    def _build_job_manifest_entry(
        self,
        index: int,
        root_export_path: str,
        export_job: ExportJob,
    ) -> dict:
        relative_export_path = os.path.relpath(export_job.export_path, root_export_path)
        entry = {
            "job_id": f"job_{index:03d}",
            "relative_export_path": "." if relative_export_path == "." else relative_export_path,
            "frame_count": len(export_job.frames),
            "assets": self._build_frame_asset_entries(
                export_job,
                root_export_path,
                job_id=f"job_{index:03d}",
            ),
        }
        if export_job.selection is None:
            entry["selection"] = None
            return entry
        entry["selection"] = {
            "selection_id": export_job.selection.selection_id,
            "source": export_job.selection.source,
            "start_frame": export_job.selection.normalized_start_frame,
            "end_frame": export_job.selection.normalized_end_frame,
            "label": export_job.selection.label,
            "tags": list(export_job.selection.tags),
            "note": export_job.selection.note,
        }
        return entry

    def _build_selection_sidecar(
        self,
        index: int,
        root_export_path: str,
        export_job: ExportJob,
        created_at: str,
        coordinate_contract: dict,
    ) -> dict:
        relative_export_path = os.path.relpath(export_job.export_path, root_export_path)
        sidecar_payload = {
            "json_role": "capture_selection_export",
            "schema_version_semver": CAPTURE_EXPORT_SCHEMA_VERSION,
            "schema_version": 1,
            "producer": "Screph",
            "export_id": f"selection_export_{index:03d}",
            "created_at": created_at,
            "selection_id": export_job.selection.selection_id,
            "source": export_job.selection.source,
            "start_frame": export_job.selection.normalized_start_frame,
            "end_frame": export_job.selection.normalized_end_frame,
            "label": export_job.selection.label,
            "tags": list(export_job.selection.tags),
            "note": export_job.selection.note,
            "frame_count": len(export_job.frames),
            "relative_export_path": "." if relative_export_path == "." else relative_export_path,
            "coordinate_contract": coordinate_contract,
            "assets": self._build_frame_asset_entries(
                export_job,
                export_job.export_path,
                job_id=f"job_{index:03d}",
            ),
        }
        return sidecar_payload

    def _capture_timeline_coordinate_contract(self) -> dict:
        return {
            "space": "capture_timeline_frame_index",
            "units": "frame",
            "origin": "zero_based",
            "fps": self.capture_settings.fps,
        }

    def _build_frame_asset_entries(
        self,
        export_job: ExportJob,
        root_export_path: str,
        *,
        job_id: str = "",
    ) -> list[dict]:
        assets: list[dict] = []
        base_frame_index = (
            export_job.selection.normalized_start_frame
            if export_job.selection is not None
            else 0
        )
        for index, frame in enumerate(export_job.frames):
            path = os.path.join(export_job.export_path, f"frame_{index + 1:06d}.png")
            rel_path = os.path.relpath(path, root_export_path).replace("\\", "/")
            asset = {
                "role": "frame",
                "ref": "." if rel_path == "." else rel_path,
                "mime": "image/png",
                "frame_index": int(base_frame_index + index),
                "export_sequence_index": int(index),
            }
            if job_id:
                asset["job_id"] = job_id
            size_px = self._frame_size_payload(frame)
            if size_px:
                asset["size_px"] = size_px
            assets.append(asset)
        return assets

    @staticmethod
    def _frame_size_payload(image: QImage) -> dict:
        width, height = image.width(), image.height()
        if width <= 0 or height <= 0:
            return {}
        return {"w": width, "h": height}

    def cancel_export(self) -> None:
        if self._jobs.cancel(QCoreApplication.translate("CaptureMessages", "Экспорт отменен")):
            logger.info("Export cancellation requested")

    @property
    def is_exporting(self) -> bool:
        return bool(self._active_kind or self._jobs.is_running)

    def get_export_info(self) -> dict:
        return {
            "is_exporting": self.is_exporting,
            "last_export_directory": self._last_export_directory,
            "auto_save_enabled": self.capture_settings.auto_save,
            "auto_save_interval": self.capture_settings.export_settings.auto_save_interval,
            "frame_count": self.frame_manager.get_frame_count(),
        }

    def cleanup(self) -> None:
        self._closed = True
        self._lifetime_cancel.set()
        self._auto_save_timer.stop()
        self._progress_timer.stop()
        self.cancel_export()
        logger.info("ExportController cleaned up")
