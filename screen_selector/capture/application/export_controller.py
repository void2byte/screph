"""Controller for exporting captured frames."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from typing import TYPE_CHECKING, List, Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog

from utils.app_paths import get_runtime_file

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)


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
    frames: List
    selection: FrameExportSelection | None = None


class ExportWorker(QThread):
    """Background worker for PNG export."""

    progress_updated = Signal(int, int)
    export_finished = Signal(bool, str)

    def __init__(
        self,
        export_jobs: List[ExportJob],
        fps: int,
        capture_settings: Optional["CaptureSettings"] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.export_jobs = export_jobs
        self.fps = fps
        self.capture_settings = capture_settings
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            self._export_png()
        except Exception as exc:
            logger.error("Export error: %s", exc)
            self.export_finished.emit(False, f"Ошибка при экспорте: {exc}")

    def _export_png(self):
        total_frames = sum(len(export_job.frames) for export_job in self.export_jobs)
        successful_exports = 0
        last_export_path = ""

        export_settings = self.capture_settings.export_settings if self.capture_settings else None
        png_level = export_settings.png_compression_level if export_settings else 9
        strip_alpha = export_settings.png_strip_alpha if export_settings else True

        processed_frames = 0
        for export_job in self.export_jobs:
            export_path = export_job.export_path
            frames = export_job.frames
            os.makedirs(export_path, exist_ok=True)
            last_export_path = export_path
            for index, frame in enumerate(frames):
                if self._cancelled:
                    self.export_finished.emit(False, "Экспорт отменен")
                    return

                try:
                    file_path = os.path.join(export_path, f"frame_{index + 1:06d}.png")
                    if hasattr(frame, "save"):
                        image = frame.toImage() if hasattr(frame, "toImage") else None
                        if image is None:
                            frame.save(file_path, "PNG")
                        else:
                            if strip_alpha and image.hasAlphaChannel():
                                image = image.convertToFormat(QImage.Format_RGB888)
                            quality = max(0, min(9, int(png_level))) * 10
                            image.save(file_path, "PNG", quality)
                    elif hasattr(frame, "toImage"):
                        image = frame.toImage()
                        if strip_alpha and image.hasAlphaChannel():
                            image = image.convertToFormat(QImage.Format_RGB888)
                        quality = max(0, min(9, int(png_level))) * 10
                        image.save(file_path, "PNG", quality)
                    else:
                        logger.warning("Unsupported frame type: %s", type(frame))
                        continue

                    successful_exports += 1
                    processed_frames += 1
                    self.progress_updated.emit(processed_frames, total_frames)
                except Exception as exc:
                    logger.error("Error saving frame %s: %s", index + 1, exc)

        if successful_exports == total_frames:
            self.export_finished.emit(
                True,
                f"Успешно экспортировано {successful_exports} кадров в {last_export_path}",
            )
        else:
            self.export_finished.emit(
                False,
                f"Экспортировано {successful_exports} из {total_frames} кадров",
            )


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
        self._export_worker: Optional[ExportWorker] = None
        self._last_export_directory = str(
            get_runtime_file("screen_selector", "capture", "exports")
        )
        self._auto_save_timer: Optional[QTimer] = None
        self._last_auto_save_count = 0
        self._setup_auto_save()
        self._connect_signals()
        self._on_auto_save_changed(self.capture_settings.auto_save)
        logger.info("ExportController initialized")

    def _setup_auto_save(self):
        self._auto_save_timer = QTimer()
        self._auto_save_timer.timeout.connect(self._check_auto_save)
        self._auto_save_timer.start(5000)

    def _connect_signals(self):
        self.capture_settings.auto_save_changed.connect(self._on_auto_save_changed)
        self.frame_manager.frame_added.connect(self._on_frame_added)

    def _on_auto_save_changed(self, enabled: bool):
        if enabled:
            self._auto_save_timer.start(5000)
        else:
            self._auto_save_timer.stop()

    def _on_frame_added(self, _frame_index: int):
        if self.capture_settings.auto_save:
            self._check_auto_save()

    def _check_auto_save(self):
        try:
            if not self.capture_settings.auto_save:
                return
            frame_count = self.frame_manager.get_frame_count()
            auto_save_interval = self.capture_settings.export_settings.auto_save_interval
            frames_since_last_save = frame_count - self._last_auto_save_count
            if frames_since_last_save >= auto_save_interval and frame_count > 0:
                self._perform_auto_save()
                self._last_auto_save_count = frame_count
        except Exception as exc:
            logger.error("Auto-save check failed: %s", exc)

    def _perform_auto_save(self):
        try:
            from datetime import datetime

            auto_save_dir = get_runtime_file("screen_selector", "capture", "autosave")
            auto_save_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            export_path = auto_save_dir / f"autosave_{timestamp}"
            self._export_png_internal(str(export_path), auto_save=True)
            self.auto_save_triggered.emit()
            logger.info("Auto-save exported to %s", export_path)
        except Exception as exc:
            logger.error("Auto-save failed: %s", exc)
            self.error_occurred.emit(f"Ошибка автосохранения: {exc}")

    def export_png(
        self,
        export_dir: Optional[str] = None,
        request: ExportFramesRequest | None = None,
    ):
        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                self.error_occurred.emit("Нет кадров для экспорта")
                return False

            normalized_request = request or ExportFramesRequest(export_dir=export_dir)
            if not export_dir:
                export_dir = normalized_request.export_dir
            if not export_dir:
                export_dir = QFileDialog.getExistingDirectory(
                    None,
                    "Выберите директорию для сохранения PNG кадров",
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
            self.error_occurred.emit(f"Ошибка при экспорте PNG: {exc}")
            return False

    def _export_png_internal(
        self,
        export_path: str,
        auto_save: bool = False,
        request: ExportFramesRequest | None = None,
    ):
        if self._export_worker and self._export_worker.isRunning():
            self.error_occurred.emit("Экспорт уже выполняется")
            return False

        export_jobs = self._build_export_jobs(export_path, request)
        if not export_jobs:
            self.error_occurred.emit("Нет кадров для экспорта")
            return False

        self._write_export_manifest(export_path, export_jobs, request)

        self._export_worker = ExportWorker(
            export_jobs,
            self.capture_settings.fps,
            self.capture_settings,
        )
        self._export_worker.progress_updated.connect(self.export_progress.emit)
        self._export_worker.export_finished.connect(self._on_export_finished)
        self._export_worker.start()
        self.export_started.emit("PNG")

        if not auto_save:
            logger.info(
                "Started PNG export of %s jobs to %s",
                len(export_jobs),
                export_path,
            )
        return True

    def _on_export_finished(self, success: bool, message: str):
        self.export_finished.emit(success, message)
        if self._export_worker:
            self._export_worker.deleteLater()
            self._export_worker = None

    def _collect_frames(
        self,
        selection: FrameExportSelection | None = None,
    ) -> List:
        frames: List = []
        frame_count = self.frame_manager.get_frame_count()
        start_index = 0
        end_index = frame_count - 1
        if selection is not None and frame_count > 0:
            start_index = max(0, min(selection.normalized_start_frame, frame_count - 1))
            end_index = max(start_index, min(selection.normalized_end_frame, frame_count - 1))
        for index in range(start_index, end_index + 1):
            frame = self.frame_manager.get_frame(index)
            if frame is not None:
                frames.append(frame)
        return frames

    def _build_export_jobs(
        self,
        export_path: str,
        request: ExportFramesRequest | None = None,
    ) -> List[ExportJob]:
        if request is None:
            frames = self._collect_frames()
            return [ExportJob(export_path=export_path, frames=frames)] if frames else []

        selections = tuple(request.selections or ())
        if not selections and request.selection is not None:
            selections = (request.selection,)

        if not selections:
            frames = self._collect_frames()
            return [ExportJob(export_path=export_path, frames=frames)] if frames else []

        if len(selections) == 1:
            frames = self._collect_frames(selections[0])
            return (
                [ExportJob(export_path=export_path, frames=frames, selection=selections[0])]
                if frames
                else []
            )

        jobs: List[ExportJob] = []
        for index, selection in enumerate(selections, start=1):
            frames = self._collect_frames(selection)
            if not frames:
                continue
            selection_dir = os.path.join(
                export_path,
                self._selection_directory_name(index, selection),
            )
            jobs.append(
                ExportJob(
                    export_path=selection_dir,
                    frames=frames,
                    selection=selection,
                )
            )
        return jobs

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
        export_jobs: List[ExportJob],
        request: ExportFramesRequest | None,
    ) -> None:
        os.makedirs(export_path, exist_ok=True)
        created_at = datetime.now(timezone.utc).isoformat()
        batch_id = datetime.now().strftime("export_%Y%m%d_%H%M%S")
        manifest_payload = {
            "schema_version": 1,
            "batch_id": batch_id,
            "created_at": created_at,
            "format": "png" if request is None else request.format,
            "root_export_path": export_path,
            "jobs": [
                self._build_job_manifest_entry(index, export_path, export_job)
                for index, export_job in enumerate(export_jobs, start=1)
            ],
            "metadata": {
                "frame_count": sum(len(export_job.frames) for export_job in export_jobs),
                "selection_count": sum(
                    1 for export_job in export_jobs if export_job.selection is not None
                ),
            },
        }
        manifest_path = os.path.join(export_path, "export_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest_payload, handle, ensure_ascii=False, indent=2)

        for index, export_job in enumerate(export_jobs, start=1):
            self._write_selection_sidecar(index, export_path, export_job, created_at)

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

    def _write_selection_sidecar(
        self,
        index: int,
        root_export_path: str,
        export_job: ExportJob,
        created_at: str,
    ) -> None:
        if export_job.selection is None:
            return
        os.makedirs(export_job.export_path, exist_ok=True)
        relative_export_path = os.path.relpath(export_job.export_path, root_export_path)
        sidecar_payload = {
            "schema_version": 1,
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
        }
        sidecar_path = os.path.join(export_job.export_path, "selection_export.json")
        with open(sidecar_path, "w", encoding="utf-8") as handle:
            json.dump(sidecar_payload, handle, ensure_ascii=False, indent=2)

    def cancel_export(self):
        if self._export_worker and self._export_worker.isRunning():
            self._export_worker.cancel()
            self._export_worker.wait(3000)
            if self._export_worker.isRunning():
                self._export_worker.terminate()
                self._export_worker.wait(1000)
            logger.info("Export cancelled")

    @property
    def is_exporting(self) -> bool:
        return self._export_worker is not None and self._export_worker.isRunning()

    def get_export_info(self) -> dict:
        return {
            "is_exporting": self.is_exporting,
            "last_export_directory": self._last_export_directory,
            "auto_save_enabled": self.capture_settings.auto_save,
            "auto_save_interval": self.capture_settings.export_settings.auto_save_interval,
            "frame_count": self.frame_manager.get_frame_count(),
        }

    def cleanup(self):
        try:
            if self.is_exporting:
                self.cancel_export()
            if self._auto_save_timer:
                self._auto_save_timer.stop()
                self._auto_save_timer = None
            logger.info("ExportController cleaned up")
        except Exception as exc:
            logger.error("Error cleaning ExportController: %s", exc)
