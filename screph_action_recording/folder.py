"""One recording on disk. The folder is complete after every line, also while it is being written."""

from __future__ import annotations

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import tempfile
import threading

logger = logging.getLogger(__name__)

EVENTS_FILE = "action_events.jsonl"
FRAMES_FILE = "action_frame_index.jsonl"
MANIFEST_FILE = "manifest.json"
IMAGE_FORMATS = ("png", "jpg")

# Frames waiting for their encoder. Beyond it a frame is refused and its row says so.
QUEUE_BYTES = 768 * 1024 * 1024
MAX_FRAME_ERROR_LENGTH = 512


@dataclass(slots=True)
class _FrameSave:
    """Shared by rows for one frame. A failed Future would keep the picture via its traceback."""

    written: int | None = None
    error: str | None = None


def create_recording_folder(output: str | Path) -> Path:
    """A new folder inside ``output``; an existing recording is never reused."""
    root = Path(output).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=datetime.now().strftime("actions_%Y%m%d_%H%M%S_"), dir=root))


def save_picture(picture, path: Path, *, image_format: str = "png", quality: int = 95,
                 compression: int = 1) -> None:
    """Encode a frame into a new file. The file appears under its name only when it is complete."""
    from PIL import Image

    mode = {"bgr8": "BGR", "bgra8": "BGRX", "rgb8": "RGB"}[picture.pixel_format]
    image = Image.frombuffer("RGB", (picture.width, picture.height), picture.pixels, "raw", mode,
                             picture.stride, 1)
    options = ({"quality": quality, "subsampling": 0} if image_format == "jpg"
               else {"compress_level": compression})
    part = path.with_name(path.name + ".part")
    try:
        with open(part, "xb") as output:
            image.save(output, "JPEG" if image_format == "jpg" else "PNG", **options)
        os.rename(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


class RecordingFolder:
    """Writes frames, events and the frame index of one recording.

    Encoding runs on worker threads. Rows keep their order and the row of a frame is written after
    its file, so every row a reader finds points to a complete picture or names the failure.
    """

    def __init__(self, folder: str | Path, *, image_format: str = "png", quality: int = 95,
                 compression: int = 1, workers: int = 2, queue_bytes: int = QUEUE_BYTES):
        if image_format not in IMAGE_FORMATS:
            raise ValueError(f"Unknown frame format: {image_format}")
        self.path = Path(folder)
        self.path.mkdir(parents=True, exist_ok=True)
        self._format = image_format
        self._quality, self._compression = int(quality), int(compression)
        self._pool = ThreadPoolExecutor(max(1, workers), thread_name_prefix="recording-frame")
        self._lock = threading.RLock()
        self._events = open(self.path / EVENTS_FILE, "x", encoding="utf-8", newline="\n")
        self._frames = open(self.path / FRAMES_FILE, "x", encoding="utf-8", newline="\n")
        self._rows: deque[tuple[dict, _FrameSave | None]] = deque()
        self._saved: dict[int, _FrameSave] = {}
        self._waiting_bytes, self._queue_bytes = 0, int(queue_bytes)
        self.event_count = self.record_count = self.frame_count = self.failed_frames = 0
        self.written_bytes = 0
        self._actions: set[str] = set()
        self.closed = False

    def frame_name(self, index: int) -> str:
        return f"frame_{index:06d}.{self._format}"

    def add_frame(self, index: int, picture) -> dict:
        """Queue a frame for encoding and return its storage state."""
        name, size = self.frame_name(index), len(picture.pixels)
        with self._lock:
            if self.closed:
                raise RuntimeError("The recording folder is closed")
            if self._waiting_bytes + size > self._queue_bytes:
                reason = "frame queue is full"
                self.lose_frame(index, reason)
                return {"path": name, "status": "failed", "error": reason}
            future = self._pool.submit(self._encode, picture, self.path / name)
            self.frame_count += 1
            self._waiting_bytes += size
            self._saved[index] = saved = _FrameSave()
            future.add_done_callback(lambda done: self._settled(size, saved, done))
        return {"path": name, "status": "pending"}

    def lose_frame(self, index: int, reason: str) -> None:
        """A frame that was taken and never arrived. Its rows will name the reason."""
        with self._lock:
            if self.closed:
                raise RuntimeError("The recording folder is closed")
            self.frame_count += 1
            self.failed_frames += 1
            self._saved[index] = _FrameSave(error=(reason or "OSError")[:MAX_FRAME_ERROR_LENGTH])

    def _encode(self, picture, path: Path) -> int:
        save_picture(picture, path, image_format=self._format, quality=self._quality,
                     compression=self._compression)
        return path.stat().st_size

    def _settled(self, size: int, saved: _FrameSave, done: Future[int]) -> None:
        with self._lock:
            self._waiting_bytes -= size
            error = done.exception()
            if error is None:
                saved.written = done.result()
                self.written_bytes += saved.written
            else:
                self.failed_frames += 1
                saved.error = (str(error) or type(error).__name__)[:MAX_FRAME_ERROR_LENGTH]
                logger.error("Saving a recorded frame failed: %s", saved.error)
            self._write_ready_rows()

    def add_event(self, payload: dict) -> None:
        with self._lock:
            self.event_count += 1
            if payload.get("type") != "snapshot" and payload.get("action_id"):
                self._actions.add(payload["action_id"])
            self._write(self._events, payload)

    def add_record(self, record: dict) -> None:
        with self._lock:
            self.record_count += 1
            self._rows.append((dict(record), self._saved.get(record.get("frame_index"))))
            self._write_ready_rows()

    def _write_ready_rows(self) -> None:
        while self._rows:
            record, saved = self._rows[0]
            if saved is not None:
                if saved.written is None and saved.error is None:
                    return
                record.setdefault("path", self.frame_name(record["frame_index"]))
                record["disk_save_status"] = "failed" if saved.error else "written"
                record.pop("disk_save_error", None)
                if saved.error:
                    record["disk_save_error"] = saved.error
            self._rows.popleft()
            self._write(self._frames, record)

    @staticmethod
    def _write(stream, row: dict) -> None:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()

    @property
    def action_count(self) -> int:
        return len(self._actions)

    def write_manifest(self, manifest: dict) -> None:
        """Replace the manifest at once: a reader never sees half of it."""
        text = json.dumps({
            "schema_version": 1,
            "mode": "action_sequence",
            "recording_strategy": "action_sequence",
            "storage_mode": "automatic",
            "frame_timeline": "action_index",
            "timed_frame_capture": False,
            "time_reference": "active_capture_elapsed_ms",
            "action_count": self.action_count,
            "event_count": self.event_count,
            "frame_count": self.frame_count,
            "failed_frame_count": self.failed_frames,
            "written_bytes": self.written_bytes,
            **manifest,
            "artifacts": {"action_events": EVENTS_FILE, "action_frame_index": FRAMES_FILE},
        }, ensure_ascii=False, indent=2)
        part = self.path / (MANIFEST_FILE + ".part")
        part.write_text(text, encoding="utf-8")
        os.replace(part, self.path / MANIFEST_FILE)

    def close(self) -> None:
        """Finish the queued frames and rows."""
        self._pool.shutdown(wait=True)
        with self._lock:
            if self.closed:
                return
            self.closed = True
            self._write_ready_rows()
            self._saved.clear()
            self._events.close()
            self._frames.close()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
