"""Модель для управления кадрами и их хранением."""

import logging
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import numpy as np
from PySide6.QtCore import QObject, Signal, QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QPixmap

from .capture_settings import normalize_image_series_channel

logger = logging.getLogger(__name__)


class _FrameSource:
    def get_total_frames(self) -> int:
        raise NotImplementedError

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        raise NotImplementedError


class _ImageSequenceSource(_FrameSource):
    def __init__(self, source_path: Path):
        self._frames = sorted(
            [
                p
                for p in source_path.iterdir()
                if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}
            ]
        )

    def get_total_frames(self) -> int:
        return len(self._frames)

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        if 0 <= frame_index < len(self._frames):
            image = QImage(str(self._frames[frame_index]))
            if image.isNull():
                return None
            return QPixmap.fromImage(image)
        return None


class _VideoFileSource(_FrameSource):
    def __init__(self, source_path: Path):
        self._source_path = source_path
        self._cap = None
        self._frame_count = 0
        self._init_capture()

    def _init_capture(self):
        import cv2

        self._cap = cv2.VideoCapture(str(self._source_path))
        self._frame_count = (
            int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT)) if self._cap else 0
        )

    def get_total_frames(self) -> int:
        return max(0, self._frame_count)

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        if self._cap is None:
            return None
        if frame_index < 0:
            return None
        import cv2

        self._cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width, _ = frame.shape
        image = QImage(frame.data, width, height, QImage.Format_RGB888)
        image = image.copy()
        return QPixmap.fromImage(image)


class FrameManager(QObject):
    """Управляет коллекцией захваченных кадров."""

    # Сигналы
    frame_added = Signal(int)  # frame_number
    frames_cleared = Signal()
    frame_count_changed = Signal(int)  # new_count
    current_frame_changed = Signal(int)  # frame_index

    def __init__(self, parent=None):
        super().__init__(parent)

        # Данные кадров
        self._captured_frames: List[QPixmap] = []
        self._compressed_frames: List[bytes] = []
        self._frame_timestamps: List[datetime] = []
        self._current_frame = 0
        self._frame_source: Optional[_FrameSource] = None
        self._frame_cache: "OrderedDict[int, QPixmap]" = OrderedDict()
        self._cache_bytes = 0
        self._cache_max_bytes = 0
        self._cache_flush_threshold = 0.8
        self._cache_auto_flush = True
        self._ram_bytes = 0
        self._ram_max_bytes = 0
        self._ram_auto_flush = True
        self._ram_flush_threshold = 0.8
        self._store_compressed = False
        self._compressed_format = "PNG"
        self._compressed_quality = 90
        self._compressed_png_level = 9
        self._compressed_strip_alpha = True
        self._image_grayscale = False
        self._image_channel = "none"

    @property
    def captured_frames(self) -> List[QPixmap]:
        """Возвращает список захваченных кадров."""
        return self._captured_frames

    @property
    def frame_timestamps(self) -> List[datetime]:
        """Возвращает список временных меток кадров."""
        return self._frame_timestamps

    @property
    def current_frame(self) -> int:
        """Возвращает номер текущего кадра."""
        return self._current_frame

    @current_frame.setter
    def current_frame(self, value: int):
        """Устанавливает номер текущего кадра."""
        if 0 <= value < self.get_frame_count():
            old_frame = self._current_frame
            self._current_frame = value
            if old_frame != value:
                self.current_frame_changed.emit(value)

    def get_current_frame_number(self) -> int:
        """Возвращает номер текущего кадра."""
        return self._current_frame

    def set_current_frame(self, frame_index: int) -> bool:
        """Устанавливает текущий кадр по индексу.

        Args:
            frame_index: Индекс кадра

        Returns:
            True если кадр установлен успешно, False иначе
        """
        if 0 <= frame_index < self.get_frame_count():
            old_frame = self._current_frame
            self._current_frame = frame_index
            if old_frame != frame_index:
                self.current_frame_changed.emit(frame_index)
            return True
        return False

    @property
    def total_frames(self) -> int:
        """Возвращает общее количество кадров."""
        return self.get_frame_count()

    def add_frame(self, pixmap: QPixmap) -> int:
        """Добавляет новый кадр.

        Args:
            pixmap: Кадр для добавления

        Returns:
            Номер добавленного кадра
        """
        if self._frame_source is not None:
            self.clear_external_source()
        if self._store_compressed:
            encoded = self._encode_pixmap(pixmap)
            if encoded is not None:
                self._compressed_frames.append(encoded)
                self._captured_frames.append(pixmap if self._cache_max_bytes == 0 else QPixmap())
                self._ram_bytes += len(encoded)
                self._enforce_ram_limit()
            else:
                self._captured_frames.append(pixmap)
        else:
            self._captured_frames.append(pixmap)
        self._frame_timestamps.append(datetime.now())

        frame_number = len(self._captured_frames) - 1

        # Эмитируем сигналы
        self.frame_added.emit(frame_number)
        self.frame_count_changed.emit(self.total_frames)

        logger.debug(f"Добавлен кадр {frame_number}, всего кадров: {self.total_frames}")
        return frame_number

    def get_frame(self, frame_number: int) -> Optional[QPixmap]:
        """Возвращает кадр по номеру.

        Args:
            frame_number: Номер кадра

        Returns:
            Кадр или None если номер некорректный
        """
        if self._frame_source is not None:
            return self._get_frame_from_source(frame_number)
        if 0 <= frame_number < len(self._captured_frames):
            if self._store_compressed and frame_number < len(self._compressed_frames):
                cached = self._frame_cache.get(frame_number)
                if cached is not None:
                    self._frame_cache.move_to_end(frame_number)
                    return cached
                pixmap = self._decode_frame(self._compressed_frames[frame_number])
                if pixmap is None:
                    return None
                self._frame_cache[frame_number] = pixmap
                self._cache_bytes += self._estimate_pixmap_bytes(pixmap)
                self._enforce_cache_limit()
                return pixmap
            return self._captured_frames[frame_number]
        return None

    def get_current_frame(self) -> Optional[QPixmap]:
        """Возвращает текущий кадр."""
        return self.get_frame(self._current_frame)

    def get_frame_array(
        self, frame_number: int, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        pixmap = self.get_frame(frame_number)
        if pixmap is None or pixmap.isNull():
            return None
        return self._pixmap_to_numpy(pixmap, color_format)

    def get_current_frame_array(
        self, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        pixmap = self.get_current_frame()
        if pixmap is None or pixmap.isNull():
            return None
        return self._pixmap_to_numpy(pixmap, color_format)

    def get_frames_array(
        self,
        start: int = 0,
        end: Optional[int] = None,
        step: int = 1,
        color_format: str = "bgr",
    ) -> List[np.ndarray]:
        if end is None or end > self.total_frames:
            end = self.total_frames
        result: List[np.ndarray] = []
        for i in range(start, end, step):
            frame = self.get_frame_array(i, color_format)
            if frame is not None:
                result.append(frame)
        return result

    def clear_frames(self):
        """Очищает все кадры."""
        self.clear_external_source()
        self._captured_frames.clear()
        self._compressed_frames.clear()
        self._frame_timestamps.clear()
        self._current_frame = 0
        self._frame_cache.clear()
        self._cache_bytes = 0
        self._ram_bytes = 0

        # Эмитируем сигналы
        self.frames_cleared.emit()
        self.frame_count_changed.emit(0)

        logger.info("Все кадры очищены")

    def get_frame_timestamp(self, frame_number: int) -> Optional[datetime]:
        """Возвращает временную метку кадра.

        Args:
            frame_number: Номер кадра

        Returns:
            Временная метка или None если номер некорректный
        """
        if 0 <= frame_number < len(self._frame_timestamps):
            return self._frame_timestamps[frame_number]
        return None

    def get_recording_duration(self) -> float:
        """Возвращает длительность записи в секундах.

        Returns:
            Длительность записи или 0 если нет кадров
        """
        if len(self._frame_timestamps) < 2:
            return 0.0

        start_time = self._frame_timestamps[0]
        end_time = self._frame_timestamps[-1]
        return (end_time - start_time).total_seconds()

    def get_frame_count(self) -> int:
        """Возвращает количество кадров.

        Returns:
            Количество кадров
        """
        if self._frame_source is not None:
            return self._frame_source.get_total_frames()
        return len(self._captured_frames)

    def set_frames_from_list(
        self, frames: List[QPixmap], timestamps: Optional[List[datetime]] = None
    ):
        """Устанавливает кадры из списка (для загрузки из файла).

        Args:
            frames: Список кадров
            timestamps: Список временных меток (опционально)
        """
        self.clear_external_source()
        self._captured_frames = frames.copy()
        self._compressed_frames.clear()
        self._frame_cache.clear()
        self._cache_bytes = 0
        self._ram_bytes = 0

        if timestamps and len(timestamps) == len(frames):
            self._frame_timestamps = timestamps.copy()
        else:
            # Генерируем временные метки с текущим временем
            current_time = datetime.now()
            self._frame_timestamps = [current_time for _ in frames]

        self._current_frame = 0

        # Эмитируем сигналы
        self.frame_count_changed.emit(self.total_frames)

        logger.info(f"Загружено {len(frames)} кадров")

    def set_external_source(
        self,
        source_path: str,
        size_mb: int,
        auto_flush: bool,
        flush_threshold: float,
    ) -> bool:
        path = Path(source_path)
        if not path.exists():
            return False
        try:
            if path.is_dir():
                self._frame_source = _ImageSequenceSource(path)
            else:
                self._frame_source = _VideoFileSource(path)
        except Exception as e:
            logger.error(f"Ошибка подключения источника кадров: {e}")
            return False
        self._cache_max_bytes = max(1, int(size_mb)) * 1024 * 1024
        self._cache_auto_flush = bool(auto_flush)
        self._cache_flush_threshold = max(0.1, min(1.0, float(flush_threshold)))
        self._frame_cache.clear()
        self._cache_bytes = 0
        self._current_frame = 0
        self._captured_frames.clear()
        self._compressed_frames.clear()
        self._frame_timestamps.clear()
        self.frames_cleared.emit()
        self.frame_count_changed.emit(self.get_frame_count())
        return True

    def clear_external_source(self):
        if self._frame_source is None:
            return
        self._frame_source = None
        self._frame_cache.clear()
        self._cache_bytes = 0
        self._cache_max_bytes = 0
        self._current_frame = 0
        self._compressed_frames.clear()
        self._ram_bytes = 0

    def has_external_source(self) -> bool:
        return self._frame_source is not None

    def _get_frame_from_source(self, frame_index: int) -> Optional[QPixmap]:
        if frame_index < 0:
            return None
        cached = self._frame_cache.get(frame_index)
        if cached is not None:
            self._frame_cache.move_to_end(frame_index)
            return cached
        if self._frame_source is None:
            return None
        frame = self._frame_source.get_frame(frame_index)
        if frame is None:
            return None
        size_bytes = self._estimate_pixmap_bytes(frame)
        self._frame_cache[frame_index] = frame
        self._cache_bytes += size_bytes
        self._enforce_cache_limit()
        return frame

    def _estimate_pixmap_bytes(self, pixmap: QPixmap) -> int:
        image = pixmap.toImage()
        if hasattr(image, "sizeInBytes"):
            return int(image.sizeInBytes())
        return int(image.bytesPerLine() * image.height())

    def _enforce_cache_limit(self):
        if self._cache_max_bytes <= 0:
            return
        limit = self._cache_max_bytes
        target = (
            limit * self._cache_flush_threshold if self._cache_auto_flush else limit
        )
        while self._cache_bytes > limit and self._frame_cache:
            _, pixmap = self._frame_cache.popitem(last=False)
            self._cache_bytes -= self._estimate_pixmap_bytes(pixmap)
        if self._cache_auto_flush:
            while self._cache_bytes > target and self._frame_cache:
                _, pixmap = self._frame_cache.popitem(last=False)
                self._cache_bytes -= self._estimate_pixmap_bytes(pixmap)

    def configure_ram_storage(
        self,
        enabled: bool,
        size_mb: int,
        auto_flush: bool,
        flush_threshold: float,
        fmt: str = "PNG",
        quality: int = 90,
        compression_level: int = 9,
        strip_alpha: bool = True,
        grayscale: bool = False,
        channel: str = "none",
        cache_size_mb: Optional[int] = None,
    ):
        self._store_compressed = bool(enabled)
        self._ram_max_bytes = max(0, int(size_mb)) * 1024 * 1024
        self._ram_auto_flush = bool(auto_flush)
        self._ram_flush_threshold = max(0.1, min(1.0, float(flush_threshold)))
        self._compressed_format = str(fmt).upper()
        self._compressed_quality = max(1, min(100, int(quality)))
        self._compressed_png_level = max(0, min(9, int(compression_level)))
        self._compressed_strip_alpha = bool(strip_alpha)
        self._image_grayscale = bool(grayscale)
        self._image_channel = normalize_image_series_channel(channel)
        if cache_size_mb is not None:
            self._cache_max_bytes = max(0, int(cache_size_mb)) * 1024 * 1024
        self._frame_cache.clear()
        self._cache_bytes = 0
        if not self._store_compressed:
            self._compressed_frames.clear()
            self._ram_bytes = 0
        else:
            self._ram_bytes = sum(len(frame) for frame in self._compressed_frames)

    def _encode_pixmap(self, pixmap: QPixmap) -> Optional[bytes]:
        try:
            image = self._prepare_image_for_storage(pixmap.toImage())
            data = QByteArray()
            buffer = QBuffer(data)
            if not buffer.open(QIODevice.WriteOnly):
                return None
            fmt = self._compressed_format
            if fmt == "PNG":
                quality = self._compressed_png_level * 10
            else:
                quality = self._compressed_quality
            ok = image.save(buffer, fmt, quality)
            buffer.close()
            if not ok:
                return None
            return bytes(data)
        except Exception:
            return None

    def _prepare_image_for_storage(self, image: QImage) -> QImage:
        if self._image_grayscale:
            return image.convertToFormat(QImage.Format_Grayscale8)

        if self._image_channel != "none":
            image = image.convertToFormat(QImage.Format_RGB888)
            width = image.width()
            height = image.height()
            buffer_size = image.bytesPerLine() * height
            ptr = image.bits()
            ptr.setsize(buffer_size)
            arr = np.frombuffer(ptr, dtype=np.uint8).reshape(
                (height, image.bytesPerLine())
            )
            rgb = arr[:, : width * 3].reshape((height, width, 3)).copy()
            if self._image_channel == "r":
                rgb[:, :, 1] = 0
                rgb[:, :, 2] = 0
            elif self._image_channel == "g":
                rgb[:, :, 0] = 0
                rgb[:, :, 2] = 0
            elif self._image_channel == "b":
                rgb[:, :, 0] = 0
                rgb[:, :, 1] = 0
            return QImage(
                rgb.data, width, height, width * 3, QImage.Format_RGB888
            ).copy()

        if self._compressed_strip_alpha and image.hasAlphaChannel():
            image = image.convertToFormat(QImage.Format_RGB888)
        return image

    def _decode_frame(self, data: bytes) -> Optional[QPixmap]:
        image = QImage.fromData(data)
        if image.isNull():
            return None
        return QPixmap.fromImage(image)

    def _estimate_frame_bytes(self, frame) -> int:
        if isinstance(frame, bytes):
            return len(frame)
        if isinstance(frame, QPixmap):
            return self._estimate_pixmap_bytes(frame)
        return 0

    def _enforce_ram_limit(self):
        if self._ram_max_bytes <= 0:
            return
        limit = self._ram_max_bytes
        target = (
            limit * self._ram_flush_threshold if self._ram_auto_flush else limit
        )
        while self._ram_bytes > limit and self._compressed_frames:
            removed = self._compressed_frames.pop(0)
            self._ram_bytes -= len(removed)
            if self._captured_frames:
                self._captured_frames.pop(0)
            if self._frame_timestamps:
                self._frame_timestamps.pop(0)
            if self._current_frame > 0:
                self._current_frame -= 1
        if self._ram_auto_flush:
            while self._ram_bytes > target and self._compressed_frames:
                removed = self._compressed_frames.pop(0)
                self._ram_bytes -= len(removed)
                if self._captured_frames:
                    self._captured_frames.pop(0)
                if self._frame_timestamps:
                    self._frame_timestamps.pop(0)
                if self._current_frame > 0:
                    self._current_frame -= 1

    def _pixmap_to_numpy(
        self, pixmap: QPixmap, color_format: str
    ) -> Optional[np.ndarray]:
        try:
            image = pixmap.toImage()
            if color_format == "gray":
                image = image.convertToFormat(QImage.Format_Grayscale8)
                width = image.width()
                height = image.height()
                buffer_size = image.bytesPerLine() * height
                ptr = image.bits()
                ptr.setsize(buffer_size)
                arr = np.frombuffer(ptr, dtype=np.uint8).reshape(
                    (height, image.bytesPerLine())
                )
                return arr[:, :width].copy()
            image = image.convertToFormat(QImage.Format_RGB888)
            width = image.width()
            height = image.height()
            buffer_size = image.bytesPerLine() * height
            ptr = image.bits()
            ptr.setsize(buffer_size)
            arr = np.frombuffer(ptr, dtype=np.uint8).reshape(
                (height, image.bytesPerLine())
            )
            rgb = arr[:, : width * 3].reshape((height, width, 3)).copy()
            if color_format == "rgb":
                return rgb
            if color_format == "bgr":
                return rgb[:, :, ::-1].copy()
            return rgb
        except Exception as e:
            logger.error(f"Ошибка конвертации кадра в массив: {e}")
            return None
