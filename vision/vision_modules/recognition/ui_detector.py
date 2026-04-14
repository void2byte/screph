#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Модуль для обнаружения элементов пользовательского интерфейса на экране.
"""

import os
import logging
import time
import numpy as np
import cv2
from pathlib import Path
from typing import List, Dict, Tuple, Optional, Union, Any

from utils.app_paths import get_runtime_file

from .yolo_detector import YOLODetector

# Настройка логирования
logger = logging.getLogger(__name__)


class UIElementDetector:
    """
    Класс для обнаружения элементов пользовательского интерфейса на экране.
    Использует модель YOLO для распознавания элементов UI.
    """

    def __init__(
        self,
        model_path: Optional[Union[str, Path]] = None,
        confidence_threshold: float = 0.5,
    ):
        """
        Инициализация детектора элементов UI.

        Args:
            model_path (Optional[Union[str, Path]], optional): Путь к файлу модели YOLO.
                Если None, используется модель по умолчанию. По умолчанию None.
            confidence_threshold (float, optional): Порог уверенности для обнаружения.
                По умолчанию 0.5.
        """
        # Если путь к модели не указан, используем модель по умолчанию
        if model_path is None:
            model_path = Path(__file__).parent / "models" / "ui_model.pt"

        self.model_path = Path(model_path)
        self.confidence_threshold = confidence_threshold
        self.detector = None

        logger.info(f"Инициализация UIElementDetector с моделью {self.model_path}")

        self._initialize_detector()

    def _initialize_detector(self) -> None:
        """
        Инициализация детектора YOLO.

        Raises:
            RuntimeError: Если не удалось инициализировать детектор.
        """
        try:
            # Проверка существования файла модели
            if not self.model_path.exists():
                logger.warning(f"Файл модели не найден: {self.model_path}")
                logger.info("Попытка загрузки модели по умолчанию")

                # Попытка загрузки модели по умолчанию
                from .download_models import download_yolo_model, create_ui_model

                base_model_path = download_yolo_model()
                self.model_path = create_ui_model(base_model_path)

            # Инициализация детектора YOLO
            self.detector = YOLODetector(self.model_path, self.confidence_threshold)
            logger.info("Детектор UI элементов успешно инициализирован")

        except Exception as e:
            logger.error(f"Ошибка при инициализации детектора UI элементов: {e}")
            raise RuntimeError(
                f"Не удалось инициализировать детектор UI элементов: {e}"
            )

    def _capture_screen(self) -> np.ndarray:
        """
        Захват изображения экрана.

        Returns:
            np.ndarray: Изображение экрана в формате numpy array (BGR).

        Raises:
            RuntimeError: Если не удалось захватить изображение экрана.
        """
        try:
            # Попытка использования mss для захвата экрана (быстрее)
            try:
                import mss

                with mss.mss() as sct:
                    monitor = sct.monitors[1]  # Основной монитор
                    screenshot = np.array(sct.grab(monitor))
                    # Преобразование из BGRA в BGR
                    screenshot = cv2.cvtColor(screenshot, cv2.COLOR_BGRA2BGR)
                    return screenshot
            except ImportError:
                logger.warning(
                    "mss не установлен, используем альтернативный метод захвата экрана"
                )

                # Альтернативный метод с использованием PIL
                try:
                    from PIL import ImageGrab

                    screenshot = np.array(ImageGrab.grab())
                    # Преобразование из RGB в BGR
                    screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
                    return screenshot
                except ImportError:
                    logger.warning("PIL не установлен, используем pyautogui")

                    # Еще один альтернативный метод с использованием pyautogui
                    import pyautogui

                    screenshot = np.array(pyautogui.screenshot())
                    # Преобразование из RGB в BGR
                    screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
                    return screenshot

        except Exception as e:
            logger.error(f"Ошибка при захвате экрана: {e}")
            raise RuntimeError(f"Не удалось захватить изображение экрана: {e}")

    def find_ui_element_on_screen(self, element_name: str) -> List[Dict]:
        """
        Поиск элемента пользовательского интерфейса на экране.

        Args:
            element_name (str): Название элемента UI для поиска.

        Returns:
            List[Dict]: Список найденных элементов UI с их координатами и уверенностью.
        """
        if self.detector is None:
            logger.error("Детектор не инициализирован")
            return []

        try:
            # Захват изображения экрана
            screenshot = self._capture_screen()

            # Обнаружение элементов UI на изображении
            detections = self.detector.detect(screenshot)

            # Фильтрация результатов по названию элемента
            filtered_detections = []
            for detection in detections:
                if detection["class_name"].lower() == element_name.lower():
                    filtered_detections.append(detection)

            logger.info(
                f"Найдено {len(filtered_detections)} элементов '{element_name}' на экране"
            )
            return filtered_detections

        except Exception as e:
            logger.error(f"Ошибка при поиске элемента UI на экране: {e}")
            return []

    def wait_for_ui_element(
        self, element_name: str, timeout: float = 10.0, interval: float = 0.5
    ) -> Optional[Dict]:
        """
        Ожидание появления элемента пользовательского интерфейса на экране.

        Args:
            element_name (str): Название элемента UI для ожидания.
            timeout (float, optional): Максимальное время ожидания в секундах. По умолчанию 10.0.
            interval (float, optional): Интервал между проверками в секундах. По умолчанию 0.5.

        Returns:
            Optional[Dict]: Информация о найденном элементе UI или None, если элемент не найден.
        """
        logger.info(
            f"Ожидание элемента '{element_name}' на экране (таймаут: {timeout} сек)"
        )

        start_time = time.time()
        while time.time() - start_time < timeout:
            # Поиск элемента UI на экране
            elements = self.find_ui_element_on_screen(element_name)

            # Если элемент найден, возвращаем информацию о нем
            if elements:
                # Возвращаем элемент с наибольшей уверенностью
                best_element = max(elements, key=lambda x: x["confidence"])
                logger.info(
                    f"Элемент '{element_name}' найден на экране (уверенность: {best_element['confidence']:.2f})"
                )
                return best_element

            # Пауза перед следующей проверкой
            time.sleep(interval)

        logger.warning(
            f"Элемент '{element_name}' не найден на экране за {timeout} секунд"
        )
        return None

    def find_all_ui_elements(self) -> Dict[str, List[Dict]]:
        """
        Поиск всех элементов пользовательского интерфейса на экране.

        Returns:
            Dict[str, List[Dict]]: Словарь с элементами UI, сгруппированными по названию.
        """
        if self.detector is None:
            logger.error("Детектор не инициализирован")
            return {}

        try:
            # Захват изображения экрана
            screenshot = self._capture_screen()

            # Обнаружение элементов UI на изображении
            detections = self.detector.detect(screenshot)

            # Группировка результатов по названию элемента
            grouped_detections = {}
            for detection in detections:
                class_name = detection["class_name"]
                if class_name not in grouped_detections:
                    grouped_detections[class_name] = []
                grouped_detections[class_name].append(detection)

            logger.info(
                f"Найдено {len(detections)} элементов UI на экране ({len(grouped_detections)} типов)"
            )
            return grouped_detections

        except Exception as e:
            logger.error(f"Ошибка при поиске всех элементов UI на экране: {e}")
            return {}

    def save_screenshot_with_detections(
        self, output_path: Optional[Union[str, Path]] = None
    ) -> Optional[str]:
        """
        Сохранение скриншота с отмеченными элементами UI.

        Args:
            output_path (Optional[Union[str, Path]], optional): Путь для сохранения скриншота.
                Если None, используется путь по умолчанию. По умолчанию None.

        Returns:
            Optional[str]: Путь к сохраненному скриншоту или None в случае ошибки.
        """
        if self.detector is None:
            logger.error("Детектор не инициализирован")
            return None

        try:
            # Если путь не указан, используем путь по умолчанию
            if output_path is None:
                output_dir = get_runtime_file("vision", "screenshots")
                output_dir.mkdir(exist_ok=True, parents=True)
                timestamp = time.strftime("%Y%m%d-%H%M%S")
                output_path = output_dir / f"ui_detection_{timestamp}.png"
            else:
                output_path = Path(output_path)
                output_path.parent.mkdir(exist_ok=True, parents=True)

            # Захват изображения экрана
            screenshot = self._capture_screen()

            # Обнаружение элементов UI на изображении
            detections = self.detector.detect(screenshot)

            # Визуализация обнаружений
            result_image = self.detector.visualize_detections(
                screenshot, detections, output_path
            )

            logger.info(f"Скриншот с обнаружениями сохранен: {output_path}")
            return str(output_path)
        except Exception as e:
            logger.error(f"Ошибка при сохранении скриншота: {e}")
            return None
