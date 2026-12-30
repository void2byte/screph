"""Disk-backed capture frames with bounded, pressure-aware memory ownership.

Ordinary cached file writes deliberately use the OS cache manager. There is no
second RAM-only recording mode and no FIFO deletion of retained frame indices.
Only QImage values cross the worker boundary; QPixmap stays with FrameManager.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass
import logging
from pathlib import Path
from string import Formatter
import shutil
import threading
import time

import psutil
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from .image_output import prepare_image_for_output, save_new_capture_image
from .image_series import create_image_series_directory, image_series_filename

MiB = 1024 * 1024
logger = logging.getLogger(__name__)


class AdaptiveFrameBudget:
    """Leave OS/application headroom; never preallocate the configured ceiling."""

    def __init__(self, limit_mb=1024, *, sample=psutil.virtual_memory):
        self.limit_bytes = min(1024 * MiB, max(1, int(limit_mb)) * MiB)
        self._sample = sample
        self._next_sample = 0.0
        self._budget = 0

    def bytes(self, resident: int, *, force=False) -> int:
        now = time.monotonic()
        if force or now >= self._next_sample:
            memory = self._sample()
            reserve = max(512 * MiB, int(memory.total) // 10)
            # Count our reclaimable images back into the pool to avoid shrinking
            # the target merely because this cache itself has filled up.
            pool = max(0, int(memory.available) + resident - reserve)
            self._budget = min(self.limit_bytes, int(memory.total) // 8, pool // 4)
            self._next_sample = now + 1.0
        return self._budget


@dataclass(frozen=True)
class FrameEncoding:
    fmt: str = "PNG"
    quality: int = 95
    compression_level: int = 1
    strip_alpha: bool = True
    grayscale: bool = False
    channel: str = "none"
    filename_template: str = "capture_{timestamp}_{index:06d}"


@dataclass
class _StoredFrame:
    key: int
    path: Path
    image: QImage | None
    size: int
    encoding: FrameEncoding
    generation: int
    state: str = "pending"
    error: str = ""


@dataclass(frozen=True)
class RetainedFrameSnapshot:
    """Qt-free lifetime barrier for an immutable set of admitted frame files."""

    condition: object
    entries: tuple

    def __deepcopy__(self, memo):
        return self

    def wait(self, timeout=30.0):
        deadline = time.monotonic() + timeout
        with self.condition:
            while any(entry.state == "pending" for entry in self.entries):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out publishing the captured timeline")
                self.condition.wait(remaining)
            for entry in self.entries:
                if entry.state != "written":
                    raise OSError(entry.error or "Capture frame is not durable")


class CapturedFrameStore:
    """One serial writer, a byte-bounded admission queue and an evictable cache.

    Accepted frames stay readable even if a write fails. Admission then stops;
    the owner must report the failure, never claim the series was saved.
    Workers finish their finite queue and exit, so an idle store owns no thread.
    """

    def __init__(self, *, memory_limit_mb=1024, budget=None):
        self._budget = budget or AdaptiveFrameBudget(memory_limit_mb)
        self._condition = threading.Condition()
        self._entries: dict[int, _StoredFrame] = {}
        self._cache: OrderedDict[int, _StoredFrame] = OrderedDict()
        self._queue: deque[_StoredFrame] = deque()
        self._thread: threading.Thread | None = None
        self._pending = 0
        self._pending_bytes = 0
        self._resident_bytes = 0
        self._next_key = 0
        self._series_index = 0
        self._generation = 0
        self._directory: Path | None = None
        self._sealed = False
        self._closed = False
        self._error = ""
        self._errors: deque[str] = deque()
        self._written = 0
        self._completed: deque[int] = deque()

    @property
    def directory(self):
        return self._directory

    @property
    def pending(self):
        with self._condition:
            return self._pending

    @property
    def active(self):
        with self._condition:
            return bool(self._thread and self._thread.is_alive())

    @property
    def accepting(self):
        with self._condition:
            return not self._sealed and not self._closed and self._directory is not None

    def begin(self, output_dir: str | Path) -> Path:
        with self._condition:
            if self._closed:
                raise RuntimeError("Capture storage is closed")
            directory = create_image_series_directory(output_dir)
            self._directory = directory
            self._generation += 1
            self._series_index = 0
            self._written = 0
            self._sealed = False
            self._error = ""
            return directory

    def set_memory_limit(self, limit_mb: int):
        with self._condition:
            self._budget = AdaptiveFrameBudget(limit_mb)
            self._trim_locked(self._budget.bytes(self._resident_bytes))

    def append(self, image: QImage, encoding: FrameEncoding) -> int:
        if image.isNull():
            raise ValueError("Cannot retain an empty capture frame")
        # Lossless pixels are canonical before admission. JPEG remains pending
        # until the worker has decoded the actual encoded file.
        image = prepare_image_for_output(
            image, grayscale=encoding.grayscale, channel=encoding.channel,
            strip_alpha=encoding.strip_alpha,
        )
        size = int(image.sizeInBytes())
        with self._condition:
            if self._closed or self._sealed or self._directory is None:
                raise RuntimeError("Capture storage series is not open")
            if self._error:
                raise OSError(self._error)
            budget = self._budget.bytes(self._resident_bytes)
            queue_limit = min(128 * MiB, budget)
            self._trim_locked(max(0, budget - size))
            if size > queue_limit or self._pending_bytes + size > queue_limit:
                raise BufferError(
                    QCoreApplication.translate("CaptureStorage",
                    "Недостаточно памяти для очереди кадров: диск не успевает "
                    "за записью или свободная память заканчивается. "
                    "Уже принятые кадры сохраняются.")
                )
            path = self._directory / image_series_filename(
                encoding.filename_template, index=self._series_index,
                image_format=encoding.fmt,
            )
            if not any(field == "index" for _, field, _, _ in Formatter().parse(encoding.filename_template)):
                path = path.with_stem(f"{path.stem}_{self._series_index:06d}")
            key = self._next_key
            entry = _StoredFrame(key, path, image.copy(), size, encoding, self._generation)
            self._entries[key] = entry
            self._queue.append(entry)
            self._pending += 1
            self._pending_bytes += size
            self._resident_bytes += size
            self._next_key += 1
            self._series_index += 1
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="screph-capture-store", daemon=False,
                )
                try:
                    self._thread.start()
                except BaseException:
                    self._queue.pop()
                    del self._entries[key]
                    self._pending -= 1
                    self._pending_bytes -= size
                    self._resident_bytes -= size
                    raise
            return key

    def image(self, key: int) -> QImage | None:
        with self._condition:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.state == "pending" and entry.encoding.fmt.upper() in {"JPEG", "JPG"}:
                return None
            self._trim_locked(self._budget.bytes(self._resident_bytes))
            if entry.image is not None:
                if key in self._cache:
                    self._cache.move_to_end(key)
                return QImage(entry.image)
            path = entry.path
        image = QImage(str(path))
        if image.isNull():
            raise OSError(QCoreApplication.translate(
                "CaptureStorage", "Не удалось прочитать сохранённый кадр: {path}",
            ).format(path=path))
        size = int(image.sizeInBytes())
        with self._condition:
            budget = self._budget.bytes(self._resident_bytes)
            self._trim_locked(max(0, budget - size))
            if key in self._entries and self._resident_bytes + size <= budget:
                # Another reader may have populated the cache while I/O ran.
                if entry.image is None:
                    entry.image = image
                    entry.size = size
                    self._cache[key] = entry
                    self._resident_bytes += size
        return image

    def preview_source(self, key: int) -> QImage | Path | None:
        """Snapshot canonical cached pixels or a path, without doing file I/O."""
        with self._condition:
            entry = self._entries.get(key)
            if entry is None or entry.state == "pending":
                return None
            if entry.state == "failed":
                raise OSError(entry.error)
            self._trim_locked(self._budget.bytes(self._resident_bytes))
            if entry.image is not None:
                self._cache.move_to_end(key)
                return QImage(entry.image)
            return entry.path

    def state(self, key: int) -> dict:
        with self._condition:
            entry = self._entries[key]
            return {"state": entry.state, "status": entry.state,
                    "path": str(entry.path), "error": entry.error}

    def retain_snapshot(self, keys):
        """Retain exact admitted entries independently of the GUI/frame index."""
        with self._condition:
            return RetainedFrameSnapshot(self._condition, tuple(self._entries[key] for key in keys))

    def validate_retained_snapshot(self, snapshot: RetainedFrameSnapshot) -> None:
        with self._condition:
            if self._closed or snapshot.condition is not self._condition:
                raise RuntimeError("Frame checkpoint belongs to another or closed store")
            if any(entry.state == "failed" for entry in snapshot.entries):
                raise OSError("A retained capture frame could not be saved")

    def restore_retained_snapshot(self, snapshot: RetainedFrameSnapshot) -> None:
        """Reattach session entries, including a finite pending writer queue."""
        with self._condition:
            self.validate_retained_snapshot(snapshot)
            for key in tuple(self._entries):
                self.release(key)
            for entry in snapshot.entries:
                self._entries[entry.key] = entry
                if entry.image is not None and entry.state != "pending":
                    self._resident_bytes += entry.size
                    self._cache[entry.key] = entry
            self._trim_locked(self._budget.bytes(self._resident_bytes))

    def restore_files(self, paths, *, cached_index=None, cached_image=None):
        """Adopt validated project-owned encoded frames without re-encoding."""
        with self._condition:
            if self._closed or self._pending:
                raise RuntimeError("Capture storage is closed or still writing")
            keys = []
            for path in paths:
                key = self._next_key
                self._next_key += 1
                self._entries[key] = _StoredFrame(key, Path(path), None, 0, FrameEncoding(), self._generation, state="written")
                if len(keys) == cached_index and cached_image is not None:
                    entry = self._entries[key]
                    entry.image = cached_image.copy()
                    entry.size = int(entry.image.sizeInBytes())
                    self._resident_bytes += entry.size
                    self._cache[key] = entry
                keys.append(key)
            # Appends begin a fresh runtime series; saved assets remain immutable.
            self._directory = None
            self._sealed = False
            return keys

    def release(self, key: int):
        with self._condition:
            entry = self._entries.pop(key, None)
            self._cache.pop(key, None)
            if entry is not None and entry.state != "pending" and entry.image is not None:
                self._resident_bytes -= entry.size
                entry.image = None

    def clear(self, *, reset_series=True):
        with self._condition:
            for key in tuple(self._entries):
                self.release(key)
            if reset_series:
                self._directory = None
                self._generation += 1
            self._error = ""
            self._errors.clear()
            self._completed.clear()

    def finish(self):
        with self._condition:
            self._sealed = True

    def close(self):
        with self._condition:
            self._closed = True
            self._sealed = True

    def flush(self, timeout=30.0):
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._condition:
            while self._pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out saving capture frames")
                self._condition.wait(remaining)
            if self._error:
                raise OSError(self._error)

    def maintain(self):
        with self._condition:
            self._trim_locked(self._budget.bytes(self._resident_bytes))

    def take_errors(self):
        with self._condition:
            errors = tuple(self._errors)
            self._errors.clear()
            return errors

    def take_completed(self):
        with self._condition:
            completed = tuple(self._completed)
            self._completed.clear()
            return completed

    def diagnostics(self):
        with self._condition:
            return {"pending_frames": self._pending,
                    "pending_bytes": self._pending_bytes,
                    "resident_bytes": self._resident_bytes,
                    "memory_budget_bytes": self._budget.bytes(self._resident_bytes),
                    "written_frames": self._written, "error": self._error,
                    "directory": str(self._directory or "")}

    def _trim_locked(self, target):
        while self._resident_bytes > target and self._cache:
            _, entry = self._cache.popitem(last=False)
            if entry.image is not None:
                self._resident_bytes -= entry.size
                entry.image = None

    def _write(self, entry):
        encoding = entry.encoding
        image = entry.image
        if shutil.disk_usage(entry.path.parent).free < max(256 * MiB, entry.size * 2):
            raise OSError(QCoreApplication.translate(
                "CaptureStorage", "Недостаточно свободного места для сохранения кадров",
            ))
        save_new_capture_image(
            image, entry.path, image_format=encoding.fmt,
            quality=encoding.quality, compression_level=encoding.compression_level,
        )
        # The cache must hold the same pixels as a later disk read, including
        # JPEG quantization and configured output transformations.
        if encoding.fmt.upper() in {"JPEG", "JPG"}:
            image = QImage(str(entry.path))
            if image.isNull():
                raise OSError(QCoreApplication.translate(
                    "CaptureStorage", "Не удалось проверить записанный кадр",
                ))
        return image

    def _run(self):
        while True:
            with self._condition:
                if not self._queue:
                    # Clear ownership under the same lock used by admission.
                    self._thread = None
                    self._condition.notify_all()
                    return
                entry = self._queue.popleft()
            error = ""
            try:
                written_image = self._write(entry)
            except Exception as exc:
                logger.error("Failed to save captured frame: %s path=%s", exc, entry.path)
                error = QCoreApplication.translate(
                    "CaptureStorage", "Не удалось сохранить кадр: {error}",
                ).format(error=exc)
            with self._condition:
                self._pending -= 1
                self._pending_bytes -= entry.size
                self._resident_bytes -= entry.size
                entry.state = "failed" if error else "written"
                entry.error = error
                if error:
                    if entry.generation == self._generation:
                        self._error = error
                        if not self._errors:
                            self._errors.append(error)
                else:
                    entry.image = written_image
                    entry.size = int(written_image.sizeInBytes())
                    if entry.generation == self._generation:
                        self._written += 1
                if entry.key in self._entries:
                    self._completed.append(entry.key)
                    self._resident_bytes += entry.size
                    if not error:
                        self._cache[entry.key] = entry
                        self._trim_locked(self._budget.bytes(self._resident_bytes))
                else:
                    entry.image = None
                self._condition.notify_all()
