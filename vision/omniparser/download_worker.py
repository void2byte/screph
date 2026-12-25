"""Download and publish complete, verified OmniParser model directories."""

import logging
from pathlib import Path
import shutil
import tempfile
import threading
from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from runtime.qt_jobs import JobCancelled, JobResult, JobStatus, QtJobController
from vision.model_artifacts import download_huggingface_artifact
from vision.model_asset_status import omniparser_model_status
from vision.model_paths import contained_model_path
from .models_registry import get_model_info, OmniParserModel
from .model_manager import OmniParserModelManager, OMNIPARSER_MODELS_DIR

logger = logging.getLogger(__name__)


class OmniParserDownloadWorker(QObject):
    """A synchronous operation run inside the batch's managed background job."""

    progress = Signal(str, str, int, int, float)
    file_downloaded = Signal(str, str)
    finished = Signal(str, bool, str)

    def __init__(
        self, model_key: str, models_dir: str | None = None, parent=None, *,
        cancelled: threading.Event | None = None,
        checkpoint: Callable[[], None] | None = None,
    ):
        super().__init__(parent)
        self.model_key = model_key
        self.models_dir = models_dir or OMNIPARSER_MODELS_DIR
        self._cancelled = cancelled if cancelled is not None else threading.Event()
        self._checkpoint = checkpoint

    @Slot()
    def cancel(self):
        self._cancelled.set()

    def _check_cancelled(self):
        if self._cancelled.is_set():
            raise InterruptedError(QCoreApplication.translate("VisionMessages", "Загрузка отменена"))
        if self._checkpoint is not None:
            self._checkpoint()

    def run(self) -> tuple[bool, str]:
        try:
            self._check_cancelled()
            model_info = get_model_info(self.model_key)
            if model_info is None:
                raise ValueError(QCoreApplication.translate(
                    "VisionMessages",
                    "Неизвестная модель: {model_key}",
                ).format(model_key=self.model_key))
            self._download_model(model_info)
        except (InterruptedError, JobCancelled):
            result = False, QCoreApplication.translate("VisionMessages", "Загрузка отменена")
        except Exception as exc:
            logger.exception("Failed to download OmniParser model: %s", self.model_key)
            result = False, str(exc)
        else:
            result = True, ""
        self.finished.emit(self.model_key, *result)
        return result

    def _download_model(self, model_info: OmniParserModel):
        manager = OmniParserModelManager(self.models_dir)
        target_folder = Path(manager.get_model_folder(self.model_key))
        target_folder.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            dir=target_folder.parent, prefix=f".{target_folder.name}.download."
        ) as staging_root:
            staged_folder = contained_model_path(Path(staging_root), model_info.folder_name)
            staged_folder.mkdir()
            total = len(model_info.artifacts)
            for index, artifact in enumerate(model_info.artifacts):
                self._check_cancelled()
                filename = Path(artifact.local_path).name
                self.progress.emit(self.model_key, filename, index + 1, total, index / total * 100)
                downloaded_path = download_huggingface_artifact(
                    repo_id=artifact.repo_id, filename=artifact.remote_path
                )
                self._check_cancelled()
                destination = contained_model_path(staged_folder, artifact.local_path)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(downloaded_path, destination)
                self._check_cancelled()
                self.file_downloaded.emit(self.model_key, filename)
            status = omniparser_model_status(
                self.model_key, models_dir=staging_root, validate_hash=True
            )
            if not status.is_ready:
                raise RuntimeError(
                    f"Downloaded model is not ready: {status.status}; {status.verification_message}"
                )
            self._check_cancelled()
            manager.publish_staged_model(self.model_key, staged_folder)
        self.progress.emit(self.model_key, "", total, total, 100.0)

class OmniParserBatchDownloader(QObject):
    """One managed background job; completion is delivered after its thread exits."""

    model_started = Signal(str)
    model_progress = Signal(str, float)
    model_finished = Signal(str, bool, str)
    all_finished = Signal(int, int)

    def __init__(self, model_keys: list[str], models_dir: str | None = None, parent=None):
        super().__init__(parent)
        self.model_keys = tuple(model_keys)
        self.models_dir = models_dir or OMNIPARSER_MODELS_DIR
        self._cancelled = threading.Event()
        self._counts = (0, 0)
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._on_finished)

    @Slot()
    def cancel(self):
        self._cancelled.set()
        self._jobs.cancel("Model download cancelled")

    def start(self):
        self._jobs.start("omniparser.download", self._run_batch)

    def _run_batch(self, _request, token):
        success_count = fail_count = 0
        for model_key in self.model_keys:
            if self._cancelled.is_set():
                break
            token.checkpoint()
            self.model_started.emit(model_key)
            worker = OmniParserDownloadWorker(
                model_key, self.models_dir, cancelled=self._cancelled, checkpoint=token.checkpoint
            )
            worker.progress.connect(
                lambda key, _filename, _current, _total, percent: self.model_progress.emit(key, percent)
            )
            success, error = worker.run()
            success_count += int(success)
            fail_count += int(not success)
            self._counts = success_count, fail_count
            self.model_finished.emit(model_key, success, error)
        return self._counts

    @Slot(object)
    def _on_finished(self, result: JobResult):
        success_count, fail_count = self._counts
        if result.status == JobStatus.FAILED:
            fail_count += 1
            logger.error("OmniParser batch failed: %s", result.error)
        self.all_finished.emit(success_count, fail_count)
