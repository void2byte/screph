"""
Модуль захвата экрана для проекта EveBotPy.
Предоставляет функциональность для захвата изображений с экрана.
"""

import logging
import time
import os
from typing import Tuple, Optional, List, Dict, Any
from datetime import datetime

# Импортируем библиотеки для работы с изображениями
try:
    import numpy as np
    from PIL import Image, ImageGrab
except ImportError:
    logging.error(
        "Не удалось импортировать необходимые библиотеки. Установите pillow и numpy."
    )

logger = logging.getLogger("EveBotPy.BotVision.ScreenCapture")


class ScreenCapture:
    """Класс для захвата изображений с экрана"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        Инициализация захвата экрана

        Args:
            config: Словарь с конфигурацией
        """
        self.config = config or {}
        self.screenshot_dir = self.config.get("screenshot_dir", "screenshots")
        self.save_screenshots = self.config.get("save_screenshots", False)

        # Создаем директорию для скриншотов, если она не существует
        if self.save_screenshots and not os.path.exists(self.screenshot_dir):
            os.makedirs(self.screenshot_dir, exist_ok=True)
            logger.info(f"Создана директория для скриншотов: {self.screenshot_dir}")

    def capture_screen(
        self, region: Tuple[int, int, int, int] = None
    ) -> Optional[Image.Image]:
        """
        Захват изображения с экрана

        Args:
            region: Область захвата (left, top, right, bottom) или None для полного экрана

        Returns:
            Image.Image: Захваченное изображение или None в случае ошибки
        """
        try:
            # Захват изображения
            screenshot = ImageGrab.grab(bbox=region)

            # Сохраняем скриншот, если это включено в настройках
            if self.save_screenshots:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                region_str = "_".join(map(str, region)) if region else "full"
                filename = f"{timestamp}_{region_str}.png"
                filepath = os.path.join(self.screenshot_dir, filename)
                screenshot.save(filepath)
                logger.info(f"Скриншот сохранен: {filepath}")

            return screenshot

        except Exception as e:
            logger.error(f"Ошибка при захвате экрана: {str(e)}")
            return None

    def capture_screen_numpy(
        self, region: Tuple[int, int, int, int] = None
    ) -> Optional[np.ndarray]:
        """
        Захват изображения с экрана в формате numpy array

        Args:
            region: Область захвата (left, top, right, bottom) или None для полного экрана

        Returns:
            np.ndarray: Захваченное изображение в формате numpy array или None в случае ошибки
        """
        screenshot = self.capture_screen(region)
        if screenshot:
            return np.array(screenshot)
        return None

    def capture_screen_region(
        self, x: int, y: int, width: int, height: int
    ) -> Optional[Image.Image]:
        """
        Захват области экрана по координатам и размерам

        Args:
            x: Координата X левого верхнего угла
            y: Координата Y левого верхнего угла
            width: Ширина области
            height: Высота области

        Returns:
            Image.Image: Захваченное изображение или None в случае ошибки
        """
        region = (x, y, x + width, y + height)
        return self.capture_screen(region)

    def capture_multiple_regions(
        self, regions: List[Tuple[int, int, int, int]]
    ) -> List[Optional[Image.Image]]:
        """
        Захват нескольких областей экрана

        Args:
            regions: Список областей захвата (left, top, right, bottom)

        Returns:
            List[Image.Image]: Список захваченных изображений
        """
        return [self.capture_screen(region) for region in regions]


# Функция для быстрого создания экземпляра ScreenCapture
def create_screen_capture(config: Dict[str, Any] = None) -> ScreenCapture:
    """
    Создание экземпляра ScreenCapture

    Args:
        config: Словарь с конфигурацией

    Returns:
        ScreenCapture: Экземпляр ScreenCapture
    """
    return ScreenCapture(config)
