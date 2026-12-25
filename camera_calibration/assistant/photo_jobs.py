"""Bounded equipment-photo preparation independent of widget lifetime."""
from pathlib import Path
from hashlib import sha256
import tempfile
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QByteArray, QBuffer, QCoreApplication, QIODevice, QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtGui import QImage, QImageReader

from ai_agent.chat.transient_images import AgentTransientImage
from camera_calibration.application.jobs import CalibrationJobs
from camera_calibration.application.job_protocol import workspace_path
from ui_common.application_shutdown import application_shutdown_barrier
from .research_jobs import _ResearchWorkspaceRetirement


def decode_equipment_photo(path, revision, label, cancelled):
    def checkpoint():
        if cancelled.is_set():
            raise ValueError("camera.photo_cancelled")

    checkpoint()
    # Read a bounded immutable buffer: the file cannot grow past the limit
    # between a stat check and the decoder opening it again.
    with Path(path).open("rb") as stream:
        data = stream.read(12_000_001)
    checkpoint()
    if len(data) > 12_000_000:
        raise ValueError("camera.photo_byte_limit")
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    size = reader.size()
    if not size.isValid() or size.width() * size.height() > 24_000_000:
        raise ValueError("camera.photo_pixel_limit")
    reader.setAutoTransform(True)
    image = reader.read().convertToFormat(QImage.Format.Format_RGBA8888)
    checkpoint()
    if image.isNull():
        raise ValueError("camera.photo_decode_failed")
    if image.width() * image.height() > 24_000_000:
        raise ValueError("camera.photo_pixel_limit")
    original_width, original_height = image.width(), image.height()
    if max(original_width, original_height) > 2048:
        image = image.scaled(2048, 2048, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    raw = bytes(image.constBits())
    checkpoint()
    frame = AgentTransientImage(uuid4().hex, image.width(), image.height(), raw,
        source={"kind": "camera_equipment", "session_id": revision[0],
                "original_width": original_width, "original_height": original_height,
                "original_file_sha256": sha256(data).hexdigest(),
                "resampling": "fit_2048_edge" if image.width() != original_width or image.height() != original_height else "none"}, label=label)
    thumbnail = image.scaled(128, 72, Qt.AspectRatioMode.KeepAspectRatio)
    checkpoint()
    return frame, thumbnail


def execute_equipment_photo(payload, directory):
    if set(payload) != {"path", "revision", "label"}:
        raise ValueError("camera.photo_invalid_request")
    app = QCoreApplication.instance() or QCoreApplication([])
    frame, _thumbnail = decode_equipment_photo(payload["path"], payload["revision"], payload["label"], Event())
    workspace_path(directory, "equipment.rgba").write_bytes(frame.rgba)
    return frame.reference()


def accept_equipment_photo(document, directory, cancelled):
    if cancelled.is_set():
        raise ValueError("camera.photo_cancelled")
    width, height = document["width"], document["height"]
    if type(width) is not int or type(height) is not int or not 0 < width <= 2048 or not 0 < height <= 2048:
        raise ValueError("camera.photo_invalid_result")
    with workspace_path(directory, "equipment.rgba").open("rb") as stream:
        rgba = stream.read(width * height * 4 + 1)
    frame = AgentTransientImage(document["id"], width, height, rgba, source=document["source"], label=document["label"])
    if frame.reference()["sha256"] != document["sha256"]:
        raise ValueError("camera.photo_invalid_result")
    image = QImage(rgba, width, height, width * 4, QImage.Format.Format_RGBA8888)
    thumbnail = image.scaled(128, 72, Qt.AspectRatioMode.KeepAspectRatio)
    if cancelled.is_set():
        raise ValueError("camera.photo_cancelled")
    return frame, thumbnail


class EquipmentPhotoSignals(QObject):
    completed = Signal(str, object, str)
    finished = Signal(str)


class EquipmentPhotoWorker(QRunnable):
    def __init__(self, document, directory, job_id, cancelled, signals):
        super().__init__()
        self.arguments = document, directory, cancelled
        self.job_id, self.cancelled, self.signals = job_id, cancelled, signals

    def run(self):
        try:
            result, error = accept_equipment_photo(*self.arguments), ""
        except Exception as exc:
            result = None
            # Never put the selected local path or a decoder exception in chat.
            error = str(exc) if isinstance(exc, ValueError) and str(exc).startswith("camera.photo_") else "camera.photo_decode_failed"
        if not self.cancelled.is_set():
            self.signals.completed.emit(self.job_id, result, error)
        self.signals.finished.emit(self.job_id)


class CameraEquipmentPhotoService(QObject):
    """Reuse contained calibration jobs, retaining only bounded local preparation."""
    completed = Signal(str, object, str)
    finished = Signal(str)

    def __init__(self, owner):
        super().__init__(QCoreApplication.instance())
        self.workspace = Path(tempfile.mkdtemp(prefix="screph-camera-research-"))
        self.jobs = CalibrationJobs(self)
        self._retirement = _ResearchWorkspaceRetirement(self, self.jobs, self.workspace)
        self._barrier = application_shutdown_barrier()
        self._job_id, self._closed = "", False
        self._issued = 0
        self.cancelled = Event()
        self.jobs.completed.connect(self._decoded)
        self.jobs.failed.connect(self._failed)
        self.jobs.cancelled.connect(self._finished)
        self.jobs.cleanup_blocked.connect(lambda job_id, _error: self.completed.emit(job_id, None, "camera.photo_cleanup_blocked"))
        owner.destroyed.connect(self.close)

    def start(self, path, revision, label, cancelled):
        if self._closed or self._job_id:
            raise ValueError("camera.photo_worker_unavailable")
        if self._issued >= 24:
            raise ValueError("camera.photo_session_limit")
        self.cancelled = cancelled
        self._job_id = self.jobs.start("equipment_photo", {"path": path, "revision": revision, "label": label}, self.workspace)
        self._issued += 1
        self._barrier.retain(self, request_stop=self.close, is_stopped=lambda: not self._job_id)
        return self._job_id

    def cancel(self):
        self.cancelled.set()
        self.jobs.cancel()

    def close(self, *_):
        self._closed = True
        self.cancel()
        if not self._job_id:
            self.deleteLater()

    def _decoded(self, job_id, document):
        if self.cancelled.is_set():
            self._finished(job_id)
            return
        signals = EquipmentPhotoSignals(self)
        signals.completed.connect(self.completed)
        signals.finished.connect(self._finished)
        signals.finished.connect(signals.deleteLater)
        try:
            QThreadPool.globalInstance().start(EquipmentPhotoWorker(document, self.workspace / job_id, job_id, self.cancelled, signals))
        except RuntimeError:
            signals.deleteLater()
            self._failed(job_id, "")

    def _failed(self, job_id, _error):
        if not self.cancelled.is_set():
            self.completed.emit(job_id, None, "camera.photo_decode_failed")
        self._finished(job_id)

    def _finished(self, job_id):
        self._job_id = ""
        self._barrier.forget(self)
        self.finished.emit(job_id)
        if self._closed:
            self.deleteLater()
