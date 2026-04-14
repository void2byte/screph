"""
Модуль обработки изображений для проекта EveBotPy.
Предоставляет функциональность для обработки и анализа изображений.
"""

import logging
import os
from typing import Tuple, Optional, List, Dict, Any, Union
import math

# Импортируем библиотеки для работы с изображениями
try:
    import numpy as np
    from PIL import Image, ImageFilter, ImageEnhance, ImageOps
    import cv2
except ImportError:
    logging.error(
        "Не удалось импортировать необходимые библиотеки. Установите pillow, numpy и opencv-python."
    )

logger = logging.getLogger("EveBotPy.BotVision.ImageProcessing")


class ImageProcessor:
    """Класс для обработки изображений"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        Инициализация обработчика изображений

        Args:
            config: Словарь с конфигурацией
        """
        self.config = config or {}

    def convert_to_grayscale(
        self, image: Union[Image.Image, np.ndarray]
    ) -> Union[Image.Image, np.ndarray]:
        """
        Преобразование изображения в оттенки серого

        Args:
            image: Исходное изображение

        Returns:
            Union[Image.Image, np.ndarray]: Изображение в оттенках серого
        """
        if isinstance(image, np.ndarray):
            return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            return image.convert("L")

    def apply_threshold(
        self, image: Union[Image.Image, np.ndarray], threshold: int = 128
    ) -> Union[Image.Image, np.ndarray]:
        """
        Применение порогового значения к изображению

        Args:
            image: Исходное изображение
            threshold: Пороговое значение (0-255)

        Returns:
            Union[Image.Image, np.ndarray]: Бинарное изображение
        """
        if isinstance(image, np.ndarray):
            if len(image.shape) > 2:
                image = self.convert_to_grayscale(image)
            _, binary = cv2.threshold(image, threshold, 255, cv2.THRESH_BINARY)
            return binary
        else:
            if image.mode != "L":
                image = self.convert_to_grayscale(image)
            return image.point(lambda x: 0 if x < threshold else 255, "1")

    def apply_blur(
        self, image: Union[Image.Image, np.ndarray], radius: int = 2
    ) -> Union[Image.Image, np.ndarray]:
        """
        Применение размытия к изображению

        Args:
            image: Исходное изображение
            radius: Радиус размытия

        Returns:
            Union[Image.Image, np.ndarray]: Размытое изображение
        """
        if isinstance(image, np.ndarray):
            return cv2.GaussianBlur(image, (radius * 2 + 1, radius * 2 + 1), 0)
        else:
            return image.filter(ImageFilter.GaussianBlur(radius))

    def adjust_brightness(
        self, image: Union[Image.Image, np.ndarray], factor: float = 1.5
    ) -> Union[Image.Image, np.ndarray]:
        """
        Регулировка яркости изображения

        Args:
            image: Исходное изображение
            factor: Коэффициент яркости (>1 - ярче, <1 - темнее)

        Returns:
            Union[Image.Image, np.ndarray]: Изображение с измененной яркостью
        """
        if isinstance(image, np.ndarray):
            hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
            hsv = hsv.astype(np.float64)
            hsv[:, :, 2] = hsv[:, :, 2] * factor
            hsv[:, :, 2] = np.clip(hsv[:, :, 2], 0, 255)
            hsv = hsv.astype(np.uint8)
            return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        else:
            enhancer = ImageEnhance.Brightness(image)
            return enhancer.enhance(factor)

    def adjust_contrast(
        self, image: Union[Image.Image, np.ndarray], factor: float = 1.5
    ) -> Union[Image.Image, np.ndarray]:
        """
        Регулировка контрастности изображения

        Args:
            image: Исходное изображение
            factor: Коэффициент контрастности (>1 - больше, <1 - меньше)

        Returns:
            Union[Image.Image, np.ndarray]: Изображение с измененной контрастностью
        """
        if isinstance(image, np.ndarray):
            lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
            cl = clahe.apply(l)
            limg = cv2.merge((cl, a, b))
            return cv2.cvtColor(limg, cv2.COLOR_LAB2BGR)
        else:
            enhancer = ImageEnhance.Contrast(image)
            return enhancer.enhance(factor)

    def find_edges(
        self, image: Union[Image.Image, np.ndarray]
    ) -> Union[Image.Image, np.ndarray]:
        """
        Поиск границ на изображении

        Args:
            image: Исходное изображение

        Returns:
            Union[Image.Image, np.ndarray]: Изображение с выделенными границами
        """
        if isinstance(image, np.ndarray):
            if len(image.shape) > 2:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image
            return cv2.Canny(gray, 100, 200)
        else:
            return image.filter(ImageFilter.FIND_EDGES)

    def resize_image(
        self, image: Union[Image.Image, np.ndarray], width: int, height: int
    ) -> Union[Image.Image, np.ndarray]:
        """
        Изменение размера изображения

        Args:
            image: Исходное изображение
            width: Новая ширина
            height: Новая высота

        Returns:
            Union[Image.Image, np.ndarray]: Изображение с измененным размером
        """
        if isinstance(image, np.ndarray):
            return cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
        else:
            return image.resize((width, height), Image.LANCZOS)

    def crop_image(
        self,
        image: Union[Image.Image, np.ndarray],
        left: int,
        top: int,
        right: int,
        bottom: int,
    ) -> Union[Image.Image, np.ndarray]:
        """
        Обрезка изображения

        Args:
            image: Исходное изображение
            left: Координата X левого верхнего угла
            top: Координата Y левого верхнего угла
            right: Координата X правого нижнего угла
            bottom: Координата Y правого нижнего угла

        Returns:
            Union[Image.Image, np.ndarray]: Обрезанное изображение
        """
        if isinstance(image, np.ndarray):
            return image[top:bottom, left:right]
        else:
            return image.crop((left, top, right, bottom))

    def compare_images(
        self,
        image1: Union[Image.Image, np.ndarray],
        image2: Union[Image.Image, np.ndarray],
    ) -> float:
        """
        Сравнение двух изображений

        Args:
            image1: Первое изображение
            image2: Второе изображение

        Returns:
            float: Степень сходства (0-1, где 1 - полное совпадение)
        """
        # Преобразуем изображения в numpy arrays, если они не являются ими
        if not isinstance(image1, np.ndarray):
            image1 = np.array(image1)
        if not isinstance(image2, np.ndarray):
            image2 = np.array(image2)

        # Приводим изображения к одинаковому размеру
        if image1.shape != image2.shape:
            image2 = cv2.resize(image2, (image1.shape[1], image1.shape[0]))

        # Преобразуем в оттенки серого
        if len(image1.shape) > 2:
            image1 = cv2.cvtColor(image1, cv2.COLOR_BGR2GRAY)
        if len(image2.shape) > 2:
            image2 = cv2.cvtColor(image2, cv2.COLOR_BGR2GRAY)

        # Вычисляем среднеквадратичную ошибку
        err = np.sum((image1.astype("float") - image2.astype("float")) ** 2)
        err /= float(image1.shape[0] * image1.shape[1])

        # Преобразуем в степень сходства (0-1)
        similarity = 1 - (err / 255**2)

        return max(0, min(1, similarity))


# Функция для быстрого создания экземпляра ImageProcessor
def create_image_processor(config: Dict[str, Any] = None) -> ImageProcessor:
    """
    Создание экземпляра ImageProcessor

    Args:
        config: Словарь с конфигурацией

    Returns:
        ImageProcessor: Экземпляр ImageProcessor
    """
    return ImageProcessor(config)
