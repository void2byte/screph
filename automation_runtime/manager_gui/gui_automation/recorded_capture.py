import math
import os
import threading
import time
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, List

import numpy as np
from PIL import Image

from vision.screen_capture import ScreenCapture


class RecordedSourceState(str, Enum):
    READY = "ready"
    EOF = "eof"
    FAILED = "failed"
    CLOSED = "closed"


class RecordedCaptureError(RuntimeError):
    """A recorded source failed before reaching a normal terminal state."""

    def __init__(self, code: str, detail: str):
        self.code = str(code).strip()
        self.detail = str(detail).strip()
        if not self.code or not self.detail:
            raise ValueError("recorded capture error code/detail must not be empty")
        super().__init__(f"{self.code}: {self.detail}")


@dataclass(frozen=True, slots=True)
class RecordedCaptureStatus:
    state: RecordedSourceState
    source_kind: str
    current_frame_index: int
    total_frames: Optional[int]
    loop_count: int
    error_code: str = ""
    detail: str = ""

    def as_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["state"] = self.state.value
        return payload


def _parse_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_speed_factor(value: Any, *, default: float = 1.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed) or parsed <= 0:
        return default
    return max(0.01, parsed)


def _normalize_region(
    region: Optional[Tuple[int, int, int, int]],
) -> Optional[Tuple[int, int, int, int]]:
    if region is None:
        return None
    left, top, right, bottom = region
    left = max(0, int(left))
    top = max(0, int(top))
    right = max(left + 1, int(right))
    bottom = max(top + 1, int(bottom))
    return left, top, right, bottom


class _ImageSequenceSource:
    def __init__(self, frames: List[Path], loop: bool):
        self._frames = tuple(Path(frame) for frame in frames)
        self._loop = bool(loop)
        self._index = 0
        self._loop_count = 0
        self._closed = False
        self._state = (
            RecordedSourceState.READY if self._frames else RecordedSourceState.EOF
        )
        self._error_code = ""
        self._detail = "" if self._frames else "image sequence contains no frames"

    def next_frame(self) -> Optional[np.ndarray]:
        if self._closed or self._state is RecordedSourceState.EOF:
            return None
        if self._state is RecordedSourceState.FAILED:
            raise RecordedCaptureError(self._error_code, self._detail)
        if self._index >= len(self._frames):
            if not self._loop:
                self._state = RecordedSourceState.EOF
                self._detail = "image sequence reached EOF"
                return None
            self._index = 0
            self._loop_count += 1
        path = self._frames[self._index]
        try:
            with Image.open(path) as image:
                frame = np.array(image.convert("RGB"))
        except Exception as exc:
            self._state = RecordedSourceState.FAILED
            self._error_code = "image_frame_decode_failed"
            self._detail = f"cannot decode recorded frame {path}: {exc}"
            raise RecordedCaptureError(self._error_code, self._detail) from exc
        if frame.size == 0:
            self._state = RecordedSourceState.FAILED
            self._error_code = "image_frame_empty"
            self._detail = f"recorded frame is empty: {path}"
            raise RecordedCaptureError(self._error_code, self._detail)
        self._index += 1
        return frame

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._state = RecordedSourceState.CLOSED

    @property
    def current_frame_index(self) -> int:
        return self._index

    @property
    def total_frames(self) -> int:
        return len(self._frames)

    @property
    def status(self) -> RecordedCaptureStatus:
        return RecordedCaptureStatus(
            state=self._state,
            source_kind="folder",
            current_frame_index=self._index,
            total_frames=len(self._frames),
            loop_count=self._loop_count,
            error_code=self._error_code,
            detail=self._detail,
        )


class _VideoSource:
    """Frame source from a video file (uses OpenCV)."""

    def __init__(self, video_path: Path, loop: bool, speed_factor: float = 1.0):
        self._video_path = Path(video_path)
        self._loop = bool(loop)
        self._speed_factor = _parse_speed_factor(speed_factor)
        self._cap = None
        self._frame_index = 0
        self._total_frames = 0
        self._fps = 0.0
        self._last_frame_time = 0.0
        self._loop_count = 0
        self._state = RecordedSourceState.READY
        self._error_code = ""
        self._detail = ""
        self._closed_event = threading.Event()
        self._lock = threading.RLock()
        self._open_capture()

    def _open_capture(self):
        import cv2

        try:
            capture = cv2.VideoCapture(str(self._video_path))
        except Exception as exc:
            self._state = RecordedSourceState.FAILED
            self._error_code = "video_open_failed"
            self._detail = f"cannot create recorded video decoder: {exc}"
            raise RecordedCaptureError(self._error_code, self._detail) from exc
        if not capture.isOpened():
            capture.release()
            self._state = RecordedSourceState.FAILED
            self._error_code = "video_open_failed"
            self._detail = f"cannot open recorded video: {self._video_path}"
            raise RecordedCaptureError(self._error_code, self._detail)

        self._cap = capture
        raw_total = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        raw_fps = capture.get(cv2.CAP_PROP_FPS)
        self._total_frames = (
            max(0, int(raw_total)) if math.isfinite(float(raw_total or 0)) else 0
        )
        self._fps = (
            float(raw_fps)
            if math.isfinite(float(raw_fps or 0)) and float(raw_fps) > 0
            else 30.0
        )
        self._frame_index = 0
        self._last_frame_time = 0.0
        self._state = RecordedSourceState.READY

    def _close_capture_locked(self):
        if self._cap is not None:
            self._cap.release()
        self._cap = None
        self._last_frame_time = 0.0

    def close(self):
        """Closes the video and releases resources."""
        self._closed_event.set()
        with self._lock:
            if self._state is RecordedSourceState.CLOSED:
                return
            self._close_capture_locked()
            self._state = RecordedSourceState.CLOSED

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    @property
    def current_frame_index(self) -> int:
        """Current frame index (0-based)."""
        return self._frame_index

    @property
    def total_frames(self) -> int:
        """Total number of frames in the video."""
        return self._total_frames

    @property
    def fps(self) -> float:
        """Video frame rate."""
        return self._fps

    @property
    def speed_factor(self) -> float:
        """Playback speed multiplier."""
        return self._speed_factor

    @speed_factor.setter
    def speed_factor(self, value: float):
        self._speed_factor = _parse_speed_factor(value, default=self._speed_factor)

    @property
    def status(self) -> RecordedCaptureStatus:
        with self._lock:
            return RecordedCaptureStatus(
                state=self._state,
                source_kind="video",
                current_frame_index=self._frame_index,
                total_frames=self._total_frames,
                loop_count=self._loop_count,
                error_code=self._error_code,
                detail=self._detail,
            )

    def _fail_locked(self, code: str, detail: str, *, cause=None):
        self._error_code = code
        self._detail = detail
        self._state = RecordedSourceState.FAILED
        self._closed_event.set()
        self._close_capture_locked()
        error = RecordedCaptureError(code, detail)
        if cause is None:
            raise error
        raise error from cause

    def _read_locked(self):
        try:
            return self._cap.read()
        except Exception as exc:
            self._fail_locked(
                "video_read_failed",
                f"recorded video decoder raised at frame {self._frame_index}: {exc}",
                cause=exc,
            )

    def _rewind_and_read_locked(self):
        import cv2

        try:
            rewound = bool(self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0))
        except Exception as exc:
            self._fail_locked(
                "video_rewind_failed",
                f"cannot rewind recorded video: {exc}",
                cause=exc,
            )
        if not rewound:
            self._fail_locked(
                "video_rewind_failed",
                "recorded video decoder rejected rewind to frame zero",
            )
        ret, frame = self._read_locked()
        if not ret or frame is None or getattr(frame, "size", 0) == 0:
            self._fail_locked(
                "video_loop_restart_failed",
                "recorded video cannot decode the first frame after rewind",
            )
        self._frame_index = 0
        self._loop_count += 1
        self._last_frame_time = 0.0
        return frame

    def _wait_for_pacing(self) -> bool:
        if self._last_frame_time <= 0 or self._fps <= 0:
            return not self._closed_event.is_set()
        frame_delay = 1.0 / (self._fps * self._speed_factor)
        remaining = frame_delay - (time.monotonic() - self._last_frame_time)
        if remaining <= 0:
            return not self._closed_event.is_set()
        return not self._closed_event.wait(remaining)

    def next_frame(self) -> Optional[np.ndarray]:
        import cv2

        with self._lock:
            if self._state in {RecordedSourceState.EOF, RecordedSourceState.CLOSED}:
                return None
            if self._state is RecordedSourceState.FAILED:
                raise RecordedCaptureError(self._error_code, self._detail)
        if not self._wait_for_pacing():
            return None
        with self._lock:
            if self._state in {RecordedSourceState.EOF, RecordedSourceState.CLOSED}:
                return None
            if self._state is RecordedSourceState.FAILED:
                raise RecordedCaptureError(self._error_code, self._detail)
            if self._cap is None:
                self._fail_locked(
                    "video_capture_missing",
                    "recorded video is ready but has no decoder handle",
                )

            ret, frame = self._read_locked()
            if not ret or frame is None or getattr(frame, "size", 0) == 0:
                if self._loop:
                    frame = self._rewind_and_read_locked()
                else:
                    if (
                        self._total_frames > 0
                        and self._frame_index < self._total_frames
                    ):
                        self._fail_locked(
                            "video_decode_failed",
                            "recorded video ended before the advertised frame count "
                            f"({self._frame_index}/{self._total_frames})",
                        )
                    self._state = RecordedSourceState.EOF
                    self._detail = "recorded video reached EOF"
                    self._close_capture_locked()
                    return None

            try:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            except Exception as exc:
                self._fail_locked(
                    "video_color_conversion_failed",
                    f"cannot convert decoded frame {self._frame_index} to RGB: {exc}",
                    cause=exc,
                )
            self._frame_index += 1
            self._last_frame_time = time.monotonic()
            return rgb


class RecordedScreenCapture:
    def __init__(self, source_path: str, loop: bool = True, speed_factor: float = 1.0):
        self._source_path = Path(source_path)
        self._loop = loop
        self._speed_factor = _parse_speed_factor(speed_factor)
        self._closed = False
        self._cleanup_complete = False
        self._cleanup_lock = threading.Lock()
        self._source_kind = "unknown"
        self._source = self._build_source()

    def _build_source(self):
        if self._source_path.is_dir():
            self._source_kind = "folder"
            frames = sorted(
                [
                    p
                    for p in self._source_path.iterdir()
                    if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}
                ]
            )
            return _ImageSequenceSource(frames, self._loop)
        if self._source_path.is_file():
            self._source_kind = "video"
            return _VideoSource(self._source_path, self._loop, self._speed_factor)
        raise FileNotFoundError(str(self._source_path))

    def close(self):
        """Closes the source and releases resources."""
        self._closed = True
        with self._cleanup_lock:
            if self._cleanup_complete:
                return
            close = getattr(self._source, "close", None)
            if callable(close):
                close()
            self._cleanup_complete = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            self.close()
        except Exception as cleanup_error:
            if exc_val is None:
                raise
            exc_val.add_note("Recorded capture cleanup remains incomplete; retry cleanup_owner.close().")
            exc_val.cleanup_owner = self
            exc_val.cleanup_error = cleanup_error
        return False

    @property
    def current_frame_index(self) -> int:
        """Current frame index."""
        if hasattr(self._source, "current_frame_index"):
            return self._source.current_frame_index
        return 0

    @property
    def total_frames(self) -> Optional[int]:
        """Total number of frames (if known)."""
        if hasattr(self._source, "total_frames"):
            return self._source.total_frames
        return None

    @property
    def fps(self) -> Optional[float]:
        """Frame rate (for video)."""
        if hasattr(self._source, "fps"):
            return self._source.fps
        return None

    @property
    def speed_factor(self) -> float:
        """Playback speed multiplier."""
        if hasattr(self._source, "speed_factor"):
            return self._source.speed_factor
        return self._speed_factor

    @speed_factor.setter
    def speed_factor(self, value: float):
        self._speed_factor = _parse_speed_factor(value, default=self._speed_factor)
        if hasattr(self._source, "speed_factor"):
            self._source.speed_factor = self._speed_factor

    @property
    def status(self) -> RecordedCaptureStatus:
        source_status = getattr(self._source, "status", None)
        if isinstance(source_status, RecordedCaptureStatus):
            return source_status
        return RecordedCaptureStatus(
            state=(
                RecordedSourceState.CLOSED
                if self._closed
                else RecordedSourceState.READY
            ),
            source_kind=self._source_kind,
            current_frame_index=self.current_frame_index,
            total_frames=self.total_frames,
            loop_count=0,
        )

    @property
    def diagnostics(self) -> Dict[str, Any]:
        payload = self.status.as_dict()
        payload["source_path"] = str(self._source_path.resolve(strict=False))
        payload["loop"] = self._loop
        payload["speed_factor"] = self.speed_factor
        return payload

    def capture_screen_numpy(
        self, region: Optional[Tuple[int, int, int, int]] = None
    ) -> Optional[np.ndarray]:
        if self._closed:
            return None
        frame = self._source.next_frame()
        if frame is None:
            return None
        normalized = _normalize_region(region)
        if normalized is None:
            return frame
        left, top, right, bottom = normalized
        return frame[top:bottom, left:right]

    def capture_screen(
        self, region: Optional[Tuple[int, int, int, int]] = None
    ) -> Optional[Image.Image]:
        frame = self.capture_screen_numpy(region)
        if frame is None:
            return None
        return Image.fromarray(frame)


def create_screen_capture(template_config: Optional[Dict[str, Any]] = None):
    template_config = template_config or {}
    recorded_path = template_config.get("recorded_capture_path") or os.getenv(
        "AM_RECORDING_PATH"
    )
    if recorded_path:
        configured_loop = template_config.get("recorded_capture_loop")
        loop_value = (
            configured_loop
            if configured_loop is not None
            else os.getenv("AM_RECORDING_LOOP")
        )
        loop = _parse_bool(loop_value, default=True)

        configured_speed = template_config.get("recorded_capture_speed_factor")
        speed_value = (
            configured_speed
            if configured_speed is not None
            else os.getenv("AM_SPEED_FACTOR")
        )
        speed_factor = _parse_speed_factor(speed_value, default=1.0)
        return RecordedScreenCapture(
            str(recorded_path),
            loop=loop,
            speed_factor=speed_factor,
        )
    return ScreenCapture(template_config.get("screen_capture_config"))
