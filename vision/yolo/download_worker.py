"""Download verified YOLO release files in a worker thread."""

import logging
import threading

from PySide6.QtCore import QCoreApplication, QObject, Signal

from vision.model_artifacts import download_trusted_yolo_release
from vision.model_asset_status import yolo_model_status
from .model_manager import YoloModelManager, YOLO_MODELS_DIR

logger = logging.getLogger(__name__)


class ModelDownloadWorker(QObject):
    progress = Signal(int, str)
    model_downloaded = Signal(str, bool, str)
    finished = Signal()

    def __init__(
        self, models_to_download: list[tuple[str, str, int]], models_dir: str | None = None
    ):
        super().__init__()
        self.models_to_download = tuple(models_to_download)
        self.models_dir = models_dir or YOLO_MODELS_DIR
        self._cancelled = threading.Event()
        self._model_manager = YoloModelManager(self.models_dir)

    def cancel(self):
        self._cancelled.set()

    def run(self):
        try:
            total = len(self.models_to_download)
            for index, (model_name, _model_type, _row) in enumerate(self.models_to_download):
                if self._cancelled.is_set():
                    break
                try:
                    destination = self._model_manager.resolve_model_path(model_name)
                    self.progress.emit(
                        int(index / total * 100), QCoreApplication.translate(
                            "VisionMessages",
                            "Загрузка {name}...",
                        ).format(name=destination.name)
                    )
                    download_trusted_yolo_release(
                        model_name,
                        destination,
                        cancelled=self._cancelled.is_set,
                    )
                    status = yolo_model_status(
                        model_name, models_dir=self.models_dir, validate_hash=True
                    )
                    if self._cancelled.is_set():
                        break
                    if not status.is_ready:
                        raise RuntimeError(
                            "Downloaded YOLO model is not ready: "
                            f"{status.status}; path={status.path}; {status.verification_message}"
                        )
                    self.model_downloaded.emit(model_name, True, "")
                except InterruptedError:
                    break
                except Exception as exc:
                    logger.exception("Failed to download YOLO model: %s", model_name)
                    self.model_downloaded.emit(model_name, False, str(exc))
            if not self._cancelled.is_set():
                self.progress.emit(100, QCoreApplication.translate(
                    "VisionMessages",
                    "Загрузка завершена!",
                ))
        finally:
            self.finished.emit()
