"""Полноценный модуль простого, серийного захвата изображений со сжатием без потерь."""

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
from PySide6.QtCore import QObject, QRect, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication

from ...domain.capture_settings import normalize_image_series_channel
from utils.app_paths import get_runtime_file, resolve_runtime_path

logger = logging.getLogger(__name__)


class CaptureSettings:
    """Настройки для захвата экрана."""

    def __init__(self):
        self.fps = 30
        self.quality = 90
        self.format = "PNG"  # Формат сохранения (PNG для сжатия без потерь)
        self.output_dir = str(get_runtime_file("screen_selector", "capture", "captures"))
        self.filename_template = "capture_{timestamp}_{index:06d}"
        self.max_frames = 1000  # Максимальное количество кадров в серии
        self.auto_cleanup = True  # Автоматическая очистка старых файлов
        self.compression_level = 0  # Уровень сжатия PNG (0-9)
        self.grayscale = False
        self.channel = "none"
        self.strip_alpha = True


class CaptureStats:
    """Статистика захвата."""

    def __init__(self):
        self.total_frames = 0
        self.successful_captures = 0
        self.failed_captures = 0
        self.total_size_bytes = 0
        self.start_time = None
        self.end_time = None
        self.average_fps = 0.0
        self.average_frame_size = 0
        self.frame_width = None
        self.frame_height = None

    def get_duration(self) -> float:
        """Возвращает длительность захвата в секундах."""
        if self.start_time and self.end_time:
            return (self.end_time - self.start_time).total_seconds()
        return 0.0

    def get_compression_ratio(self) -> float:
        """Возвращает коэффициент сжатия."""
        if self.total_frames > 0 and self.average_frame_size > 0:
            width = self.frame_width or 1920
            height = self.frame_height or 1080
            uncompressed_size = self.total_frames * width * height * 3
            return (
                uncompressed_size / self.total_size_bytes
                if self.total_size_bytes > 0
                else 1.0
            )
        return 1.0


class SimpleCaptureProcessor(QObject):
    """Полноценный процессор для серийного захвата экрана со сжатием без потерь."""

    # Сигналы
    frame_captured = Signal(str, int)  # file_path, frame_index
    capture_started = Signal()
    capture_stopped = Signal()
    capture_paused = Signal()
    capture_resumed = Signal()
    error_occurred = Signal(str)
    stats_updated = Signal(object)  # CaptureStats

    def __init__(self, settings: Optional[CaptureSettings] = None):
        """Инициализация процессора.

        Args:
            settings: Настройки захвата
        """
        super().__init__()

        self.settings = settings or CaptureSettings()
        self.stats = CaptureStats()

        # Состояние захвата
        self.is_capturing = False
        self.is_paused = False
        self.capture_region = None
        self.current_series_dir = None
        self.frame_index = 0

        # Таймер для захвата
        self.capture_timer = QTimer()
        self.capture_timer.timeout.connect(self._capture_frame)

        # Получаем экран
        self.screen = QApplication.primaryScreen()

        # Создаем выходную директорию
        self._ensure_output_directory()

        logger.info("SimpleCaptureProcessor инициализирован")

    def update_settings(self, settings: CaptureSettings):
        self.settings = settings
        self._ensure_output_directory()
        if self.is_capturing and not self.is_paused:
            interval_ms = int(1000 / self.settings.fps)
            self.capture_timer.setInterval(interval_ms)

    def _ensure_output_directory(self):
        """Создает выходную директорию если она не существует."""
        try:
            output_dir = resolve_runtime_path(
                self.settings.output_dir, "screen_selector", "capture"
            )
            self.settings.output_dir = str(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.error(f"Ошибка при создании выходной директории: {e}")

    def set_capture_region(self, region: QRect):
        """Устанавливает область захвата.

        Args:
            region: Область захвата
        """
        self.capture_region = region
        logger.info(
            f"Установлена область захвата: {region.width()}x{region.height()} в позиции ({region.x()}, {region.y()})"
        )

    def start_capture_series(self) -> bool:
        """Начинает серийный захват кадров.

        Returns:
            True если захват начат успешно
        """
        try:
            if self.is_capturing:
                logger.warning("Захват уже выполняется")
                return False

            if not self.capture_region:
                logger.error("Область захвата не установлена")
                self.error_occurred.emit("Область захвата не установлена")
                return False

            # Создаем директорию для текущей серии
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.current_series_dir = (
                Path(self.settings.output_dir) / f"series_{timestamp}"
            )
            self.current_series_dir.mkdir(parents=True, exist_ok=True)

            # Сбрасываем статистику
            self.stats = CaptureStats()
            self.stats.start_time = datetime.now()
            self.frame_index = 0

            # Запускаем захват
            self.is_capturing = True
            self.is_paused = False

            # Устанавливаем интервал таймера
            interval_ms = int(1000 / self.settings.fps)
            self.capture_timer.start(interval_ms)

            self.capture_started.emit()
            logger.info(f"Начат серийный захват с FPS: {self.settings.fps}")

            return True

        except Exception as e:
            logger.error(f"Ошибка при начале захвата: {e}")
            self.error_occurred.emit(f"Ошибка при начале захвата: {e}")
            return False

    def stop_capture_series(self) -> bool:
        """Останавливает серийный захват.

        Returns:
            True если захват остановлен успешно
        """
        try:
            if not self.is_capturing:
                logger.warning("Захват не выполняется")
                return False

            # Останавливаем таймер
            self.capture_timer.stop()

            # Обновляем состояние
            self.is_capturing = False
            self.is_paused = False

            # Завершаем статистику
            self.stats.end_time = datetime.now()
            if self.stats.get_duration() > 0:
                self.stats.average_fps = (
                    self.stats.successful_captures / self.stats.get_duration()
                )

            self.capture_stopped.emit()
            self.stats_updated.emit(self.stats)

            logger.info(
                f"Захват остановлен. Захвачено кадров: {self.stats.successful_captures}"
            )

            # Автоматическая очистка если включена
            if self.settings.auto_cleanup:
                self._cleanup_old_series()

            return True

        except Exception as e:
            logger.error(f"Ошибка при остановке захвата: {e}")
            self.error_occurred.emit(f"Ошибка при остановке захвата: {e}")
            return False

    def pause_capture(self) -> bool:
        """Приостанавливает захват.

        Returns:
            True если захват приостановлен успешно
        """
        if not self.is_capturing or self.is_paused:
            return False

        self.capture_timer.stop()
        self.is_paused = True
        self.capture_paused.emit()

        logger.info("Захват приостановлен")
        return True

    def resume_capture(self) -> bool:
        """Возобновляет захват.

        Returns:
            True если захват возобновлен успешно
        """
        if not self.is_capturing or not self.is_paused:
            return False

        interval_ms = int(1000 / self.settings.fps)
        self.capture_timer.start(interval_ms)
        self.is_paused = False
        self.capture_resumed.emit()

        logger.info("Захват возобновлен")
        return True

    def _capture_frame(self):
        """Захватывает один кадр."""
        try:
            # Проверяем лимит кадров
            if self.frame_index >= self.settings.max_frames:
                logger.info("Достигнут лимит кадров, останавливаем захват")
                self.stop_capture_series()
                return

            # Захватываем экран
            pixmap = self.screen.grabWindow(
                0,
                self.capture_region.x(),
                self.capture_region.y(),
                self.capture_region.width(),
                self.capture_region.height(),
            )

            if pixmap.isNull():
                logger.error("Не удалось захватить кадр")
                self.stats.failed_captures += 1
                return

            # Сохраняем кадр
            file_path = self._save_frame(pixmap)
            if file_path:
                self.stats.successful_captures += 1
                self.stats.total_frames += 1
                if self.stats.frame_width is None or self.stats.frame_height is None:
                    self.stats.frame_width = pixmap.width()
                    self.stats.frame_height = pixmap.height()

                # Обновляем размер файла
                try:
                    file_size = os.path.getsize(file_path)
                    self.stats.total_size_bytes += file_size
                    self.stats.average_frame_size = (
                        self.stats.total_size_bytes // self.stats.total_frames
                    )
                except OSError:
                    pass

                self.frame_captured.emit(str(file_path), self.frame_index)
                self.frame_index += 1

                # Периодически обновляем статистику
                if self.frame_index % 30 == 0:  # Каждые 30 кадров
                    self.stats_updated.emit(self.stats)
            else:
                self.stats.failed_captures += 1

        except Exception as e:
            logger.error(f"Ошибка при захвате кадра: {e}")
            self.stats.failed_captures += 1

    def _save_frame(self, pixmap: QPixmap) -> Optional[str]:
        """Сохраняет кадр в файл.

        Args:
            pixmap: Кадр для сохранения

        Returns:
            Путь к сохраненному файлу или None при ошибке
        """
        try:
            if self.current_series_dir is None:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                self.current_series_dir = (
                    Path(self.settings.output_dir) / f"series_{timestamp}"
                )
                self.current_series_dir.mkdir(parents=True, exist_ok=True)

            # Генерируем имя файла
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            filename = f"{self.settings.filename_template.format(timestamp=timestamp, index=self.frame_index)}.{self.settings.format.lower()}"
            file_path = self.current_series_dir / filename

            # Конвертируем в QImage для настройки сжатия
            image = self._prepare_image_for_output(pixmap.toImage())

            # Сохраняем с настройками сжатия
            if self.settings.format.upper() == "PNG":
                success = image.save(
                    str(file_path),
                    "PNG",
                    max(0, min(9, int(self.settings.compression_level))) * 10,
                )
            else:
                success = image.save(
                    str(file_path), self.settings.format.upper(), self.settings.quality
                )

            if success:
                return str(file_path)
            else:
                logger.error(f"Не удалось сохранить кадр: {file_path}")
                return None

        except Exception as e:
            logger.error(f"Ошибка при сохранении кадра: {e}")
            return None

    def _prepare_image_for_output(self, image: QImage) -> QImage:
        if self.settings.grayscale:
            return image.convertToFormat(QImage.Format_Grayscale8)

        channel = normalize_image_series_channel(self.settings.channel)
        if channel != "none":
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
            if channel == "r":
                rgb[:, :, 1] = 0
                rgb[:, :, 2] = 0
            elif channel == "g":
                rgb[:, :, 0] = 0
                rgb[:, :, 2] = 0
            elif channel == "b":
                rgb[:, :, 0] = 0
                rgb[:, :, 1] = 0
            return QImage(
                rgb.data, width, height, width * 3, QImage.Format_RGB888
            ).copy()

        if getattr(self.settings, "strip_alpha", True) and image.hasAlphaChannel():
            image = image.convertToFormat(QImage.Format_RGB888)
        return image

    def save_frame(self, pixmap: QPixmap) -> Optional[str]:
        return self._save_frame(pixmap)

    def _cleanup_old_series(self):
        """Очищает старые серии захватов."""
        try:
            output_path = Path(self.settings.output_dir)
            if not output_path.exists():
                return

            # Получаем все директории серий
            series_dirs = [
                d
                for d in output_path.iterdir()
                if d.is_dir() and d.name.startswith("series_")
            ]

            # Сортируем по времени создания
            series_dirs.sort(key=lambda x: x.stat().st_ctime)

            # Оставляем только последние 10 серий
            max_series = 10
            if len(series_dirs) > max_series:
                for old_dir in series_dirs[:-max_series]:
                    try:
                        import shutil

                        shutil.rmtree(old_dir)
                        logger.info(f"Удалена старая серия: {old_dir.name}")
                    except Exception as e:
                        logger.error(
                            f"Ошибка при удалении старой серии {old_dir.name}: {e}"
                        )

        except Exception as e:
            logger.error(f"Ошибка при очистке старых серий: {e}")

    def get_current_stats(self) -> CaptureStats:
        """Возвращает текущую статистику захвата.

        Returns:
            Объект статистики
        """
        return self.stats

    def get_series_info(self) -> Dict[str, Any]:
        """Возвращает информацию о текущей серии.

        Returns:
            Словарь с информацией о серии
        """
        return {
            "series_dir": (
                str(self.current_series_dir) if self.current_series_dir else None
            ),
            "frame_count": self.frame_index,
            "is_capturing": self.is_capturing,
            "is_paused": self.is_paused,
            "settings": {
                "fps": self.settings.fps,
                "format": self.settings.format,
                "quality": self.settings.quality,
                "max_frames": self.settings.max_frames,
            },
        }

    def capture_frame(self, region: Optional[QRect] = None) -> Optional[QPixmap]:
        """Захватывает один кадр (публичный метод для совместимости).

        Args:
            region: Область захвата (если не указана, используется текущая)

        Returns:
            Захваченный кадр или None при ошибке
        """
        return self.capture_single_frame(region)

    def capture_single_frame(self, region: Optional[QRect] = None) -> Optional[QPixmap]:
        """Захватывает один кадр без сохранения.

        Args:
            region: Область захвата (если не указана, используется текущая)

        Returns:
            Захваченный кадр или None при ошибке
        """
        try:
            capture_region = region or self.capture_region
            if not capture_region:
                logger.error("Область захвата не установлена")
                return None

            # Захватываем экран
            pixmap = self.screen.grabWindow(
                0,
                capture_region.x(),
                capture_region.y(),
                capture_region.width(),
                capture_region.height(),
            )

            if pixmap.isNull():
                logger.error("Не удалось захватить кадр")
                return None

            return pixmap

        except Exception as e:
            logger.error(f"Ошибка при захвате одиночного кадра: {e}")
            return None
