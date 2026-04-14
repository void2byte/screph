import os
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, List

import numpy as np
from PIL import Image

from vision.screen_capture import ScreenCapture


def _parse_bool(value: Optional[str]) -> bool:
    if not value:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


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
        self._frames = frames
        self._loop = loop
        self._index = 0

    def next_frame(self) -> Optional[np.ndarray]:
        if not self._frames:
            return None
        if self._index >= len(self._frames):
            if not self._loop:
                return None
            self._index = 0
        path = self._frames[self._index]
        self._index += 1
        image = Image.open(path)
        return np.array(image)


class _VideoSource:
    """Источник кадров из видеофайла (использует OpenCV)."""

    def __init__(self, video_path: Path, loop: bool, speed_factor: float = 1.0):
        self._video_path = video_path
        self._loop = loop
        self._speed_factor = max(0.01, speed_factor)  # Минимум 0.01
        self._cap = None
        self._frame_index = 0
        self._total_frames = 0
        self._fps = 0.0
        self._last_frame_time = 0.0
        self._open_capture()

    def _open_capture(self):
        import cv2

        self._cap = cv2.VideoCapture(str(self._video_path))
        if not self._cap.isOpened():
            raise RuntimeError(f"Не удалось открыть видео: {self._video_path}")
        
        self._total_frames = int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self._fps = self._cap.get(cv2.CAP_PROP_FPS) or 30.0
        self._frame_index = 0

    def _close_capture(self):
        if self._cap is not None:
            self._cap.release()
        self._cap = None

    def close(self):
        """Закрывает видео и освобождает ресурсы."""
        self._close_capture()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    @property
    def current_frame_index(self) -> int:
        """Текущий индекс кадра (0-based)."""
        return self._frame_index

    @property
    def total_frames(self) -> int:
        """Общее количество кадров в видео."""
        return self._total_frames

    @property
    def fps(self) -> float:
        """Частота кадров видео."""
        return self._fps

    @property
    def speed_factor(self) -> float:
        """Множитель скорости воспроизведения."""
        return self._speed_factor

    @speed_factor.setter
    def speed_factor(self, value: float):
        self._speed_factor = max(0.01, value)

    def next_frame(self) -> Optional[np.ndarray]:
        import cv2
        import time as time_module

        if self._cap is None:
            return None

        # Ожидание между кадрами с учётом speed_factor
        if self._last_frame_time > 0 and self._fps > 0:
            frame_delay = 1.0 / (self._fps * self._speed_factor)
            elapsed = time_module.time() - self._last_frame_time
            if elapsed < frame_delay:
                time_module.sleep(frame_delay - elapsed)

        ret, frame = self._cap.read()
        self._last_frame_time = time_module.time()

        if not ret:
            if not self._loop:
                return None
            # Перематываем видео в начало
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self._frame_index = 0
            ret, frame = self._cap.read()
            if not ret:
                return None

        self._frame_index += 1

        # OpenCV возвращает BGR, преобразуем в RGB
        return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)


class RecordedScreenCapture:
    def __init__(self, source_path: str, loop: bool = True, speed_factor: float = 1.0):
        self._source_path = Path(source_path)
        self._loop = loop
        self._speed_factor = speed_factor
        self._source = self._build_source()

    def _build_source(self):
        if self._source_path.is_dir():
            frames = sorted(
                [
                    p
                    for p in self._source_path.iterdir()
                    if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}
                ]
            )
            return _ImageSequenceSource(frames, self._loop)
        if self._source_path.is_file():
            return _VideoSource(self._source_path, self._loop, self._speed_factor)
        raise FileNotFoundError(str(self._source_path))

    def close(self):
        """Закрывает источник и освобождает ресурсы."""
        if hasattr(self._source, "close"):
            self._source.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    @property
    def current_frame_index(self) -> int:
        """Текущий индекс кадра."""
        if hasattr(self._source, "current_frame_index"):
            return self._source.current_frame_index
        if hasattr(self._source, "_index"):
            return self._source._index
        return 0

    @property
    def total_frames(self) -> Optional[int]:
        """Общее количество кадров (если известно)."""
        if hasattr(self._source, "total_frames"):
            return self._source.total_frames
        if hasattr(self._source, "_frames"):
            return len(self._source._frames)
        return None

    @property
    def fps(self) -> Optional[float]:
        """Частота кадров (для видео)."""
        if hasattr(self._source, "fps"):
            return self._source.fps
        return None

    @property
    def speed_factor(self) -> float:
        """Множитель скорости воспроизведения."""
        if hasattr(self._source, "speed_factor"):
            return self._source.speed_factor
        return self._speed_factor

    @speed_factor.setter
    def speed_factor(self, value: float):
        self._speed_factor = value
        if hasattr(self._source, "speed_factor"):
            self._source.speed_factor = value


    def capture_screen_numpy(
        self, region: Optional[Tuple[int, int, int, int]] = None
    ) -> Optional[np.ndarray]:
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
        loop = _parse_bool(os.getenv("AM_RECORDING_LOOP", "1"))
        return RecordedScreenCapture(recorded_path, loop=loop)
    return ScreenCapture(template_config.get("screen_capture_config"))
