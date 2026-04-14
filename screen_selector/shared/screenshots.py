"""
Вспомогательные функции для работы с экраном.
"""

import os
import sys
import logging
from typing import Optional, Tuple

# Добавляем корневую директорию проекта в путь поиска модулей
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import numpy as np
import cv2
from PIL import ImageGrab, Image

# Импортируем существующую реализацию захвата экрана
from vision.screen_capture import ScreenCapture, create_screen_capture


def take_screenshot() -> Optional[np.ndarray]:
    """
    Делает скриншот всего экрана, используя существующую реализацию

    Returns:
        Optional[np.ndarray]: Скриншот в формате numpy array (RGB) или None в случае ошибки
    """
    try:
        # Используем существующую реализацию захвата экрана
        screen_capture = create_screen_capture()
        screenshot = screen_capture.capture_screen_numpy()

        if screenshot is not None:
            # Преобразуем из BGR в RGB, если необходимо
            if len(screenshot.shape) == 3 and screenshot.shape[2] == 3:
                screenshot_rgb = cv2.cvtColor(screenshot, cv2.COLOR_BGR2RGB)
            else:
                screenshot_rgb = screenshot

            logging.debug(f"Скриншот создан, размер: {screenshot_rgb.shape}")
            return screenshot_rgb
        else:
            logging.error("Не удалось сделать скриншот")
            return None

    except Exception as e:
        logging.error(f"Ошибка при создании скриншота: {str(e)}")
        return None


def get_screen_resolution() -> Tuple[int, int]:
    """
    Получает разрешение экрана

    Returns:
        Tuple[int, int]: Ширина и высота экрана в пикселях
    """
    try:
        # Создаем временный скриншот для определения разрешения
        screen_capture = create_screen_capture()
        screenshot = screen_capture.capture_screen()

        if screenshot:
            width, height = screenshot.size
            logging.debug(f"Разрешение экрана: {width}x{height}")
            return width, height
        else:
            # Если не удалось получить скриншот, возвращаем стандартное разрешение
            logging.warning(
                "Не удалось определить разрешение экрана, возвращаем стандартное значение"
            )
            return 1920, 1080

    except Exception as e:
        logging.error(f"Ошибка при определении разрешения экрана: {str(e)}")
        return 1920, 1080


def process_screen_area(image: np.ndarray, preprocessing: str = None) -> np.ndarray:
    """
    Обрабатывает изображение области экрана

    Args:
        image: Изображение области в формате numpy array
        preprocessing: Тип предобработки ('grayscale', 'binary', 'edge', None)

    Returns:
        np.ndarray: Обработанное изображение
    """
    try:
        if preprocessing is None:
            return image

        if preprocessing == "grayscale":
            # Преобразование в оттенки серого
            if len(image.shape) == 3:
                return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            return image

        elif preprocessing == "binary":
            # Бинаризация изображения
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image

            # Применяем адаптивную бинаризацию
            binary = cv2.adaptiveThreshold(
                gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
            )
            return binary

        elif preprocessing == "edge":
            # Выделение границ
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image

            # Применяем детектор границ Canny
            edges = cv2.Canny(gray, 50, 150)
            return edges

        else:
            logging.warning(f"Неизвестный тип предобработки: {preprocessing}")
            return image

    except Exception as e:
        logging.error(f"Ошибка при обработке изображения: {str(e)}")
        return image
