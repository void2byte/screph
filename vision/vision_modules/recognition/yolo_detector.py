#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Модуль детектора YOLO для распознавания объектов на изображениях.

Для YOLO сегментации см. vision/cv_algorithms/YOLO_SEGMENTATION.md
"""

import logging
import time
import torch
import numpy as np
from pathlib import Path
from typing import List, Dict, Tuple, Optional, Union

from utils.app_paths import get_runtime_file
from vision.model_artifacts import assert_operator_managed_model_path

# Настройка логирования
logger = logging.getLogger(__name__)


def _get_managed_model_roots() -> list[Path]:
    roots = [
        get_runtime_file("ml_models"),
        get_runtime_file("ml_models", "yolo"),
        get_runtime_file("models"),
    ]
    unique_roots: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        path = Path(root).resolve()
        if path in seen:
            continue
        seen.add(path)
        unique_roots.append(path)
    return unique_roots


class YOLODetector:
    """
    Класс для обнаружения объектов на изображениях с использованием моделей YOLO.
    """

    def __init__(self, model_path: Union[str, Path], confidence_threshold: float = 0.5):
        """
        Инициализация детектора YOLO.

        Args:
            model_path (Union[str, Path]): Путь к файлу модели YOLO.
            confidence_threshold (float, optional): Порог уверенности для обнаружения. По умолчанию 0.5.
        """
        self.model_path = Path(model_path)
        self.confidence_threshold = confidence_threshold
        self.model = None
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        logger.info(f"Инициализация YOLODetector с моделью {self.model_path}")
        logger.info(f"Используемое устройство: {self.device}")

        self._load_model()

    def _load_model(self) -> None:
        """
        Загрузка модели YOLO.

        Raises:
            FileNotFoundError: Если файл модели не найден.
            RuntimeError: Если не удалось загрузить модель.
        """
        try:
            if not self.model_path.exists():
                raise FileNotFoundError(f"Файл модели не найден: {self.model_path}")

            verified_model_path = assert_operator_managed_model_path(
                self.model_path,
                allowed_roots=_get_managed_model_roots(),
            )
            self.model_path = verified_model_path

            logger.info(f"Загрузка модели из {self.model_path}")

            # Загрузка модели с использованием ultralytics
            try:
                from ultralytics import YOLO

                # Runtime loads only a local operator-managed checkpoint path.
                self.model = YOLO(str(self.model_path))
                logger.info(
                    "Модель YOLO успешно загружена с использованием ultralytics"
                )
            except ImportError:
                raise RuntimeError(
                    "Ultralytics не установлен. Установите CV dependencies и повторите загрузку модели."
                )

        except Exception as e:
            logger.error(f"Ошибка при загрузке модели: {e}")
            raise RuntimeError(f"Не удалось загрузить модель: {e}")

    def detect(self, image: np.ndarray) -> List[Dict]:
        """
        Обнаружение объектов на изображении.

        Args:
            image (np.ndarray): Изображение в формате numpy array (BGR).

        Returns:
            List[Dict]: Список обнаруженных объектов с их координатами и уверенностью.
                Каждый объект представлен словарем с ключами:
                - 'class': Класс объекта
                - 'class_name': Название класса объекта
                - 'confidence': Уверенность обнаружения
                - 'bbox': Координаты ограничивающего прямоугольника [x1, y1, x2, y2]
        """
        if self.model is None:
            logger.error("Модель не загружена")
            return []

        try:
            # Преобразование изображения из BGR в RGB, если необходимо
            if len(image.shape) == 3 and image.shape[2] == 3:
                rgb_image = image[..., ::-1]  # BGR to RGB
            else:
                rgb_image = image

            # Выполнение обнаружения
            start_time = time.time()

            # Используем единый ultralytics API и локально управляемый model artifact.
            results = self.model.predict(rgb_image, conf=self.confidence_threshold)[0]
            boxes = results.boxes.xyxy.cpu().numpy()
            confidences = results.boxes.conf.cpu().numpy()
            class_ids = results.boxes.cls.cpu().numpy().astype(int)
            class_names = results.names

            elapsed_time = time.time() - start_time
            logger.debug(f"Время обнаружения: {elapsed_time:.4f} секунд")

            # Формирование результатов
            detections = []
            for i, box in enumerate(boxes):
                if i < len(confidences) and confidences[i] >= self.confidence_threshold:
                    class_id = int(class_ids[i])

                    # Получение имени класса
                    if isinstance(class_names, dict):
                        class_name = class_names.get(class_id, f"class_{class_id}")
                    else:
                        class_name = (
                            class_names[class_id]
                            if 0 <= class_id < len(class_names)
                            else f"class_{class_id}"
                        )

                    detection = {
                        "class": class_id,
                        "class_name": class_name,
                        "confidence": float(confidences[i]),
                        "bbox": [float(x) for x in box],  # [x1, y1, x2, y2]
                    }
                    detections.append(detection)

            logger.info(f"Обнаружено {len(detections)} объектов")
            return detections

        except Exception as e:
            logger.error(f"Ошибка при обнаружении объектов: {e}")
            return []

    def detect_from_file(self, image_path: Union[str, Path]) -> List[Dict]:
        """
        Обнаружение объектов на изображении из файла.

        Args:
            image_path (Union[str, Path]): Путь к файлу изображения.

        Returns:
            List[Dict]: Список обнаруженных объектов.
        """
        try:
            import cv2

            image_path = Path(image_path)

            if not image_path.exists():
                logger.error(f"Файл изображения не найден: {image_path}")
                return []

            # Загрузка изображения
            image = cv2.imread(str(image_path))
            if image is None:
                logger.error(f"Не удалось загрузить изображение: {image_path}")
                return []

            return self.detect(image)

        except Exception as e:
            logger.error(f"Ошибка при обнаружении объектов из файла: {e}")
            return []

    def visualize_detections(
        self,
        image: np.ndarray,
        detections: List[Dict],
        output_path: Optional[Union[str, Path]] = None,
    ) -> np.ndarray:
        """
        Визуализация обнаруженных объектов на изображении.

        Args:
            image (np.ndarray): Исходное изображение.
            detections (List[Dict]): Список обнаруженных объектов.
            output_path (Optional[Union[str, Path]], optional): Путь для сохранения результата.
                                                              По умолчанию None.

        Returns:
            np.ndarray: Изображение с визуализированными обнаружениями.
        """
        try:
            import cv2

            # Создание копии изображения
            vis_image = image.copy()

            # Отрисовка обнаружений
            for detection in detections:
                bbox = detection["bbox"]
                confidence = detection["confidence"]
                class_name = detection["class_name"]

                # Преобразование координат в целые числа
                x1, y1, x2, y2 = map(int, bbox)

                # Отрисовка прямоугольника
                cv2.rectangle(vis_image, (x1, y1), (x2, y2), (0, 255, 0), 2)

                # Отрисовка текста
                label = f"{class_name}: {confidence:.2f}"
                cv2.putText(
                    vis_image,
                    label,
                    (x1, y1 - 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    (0, 255, 0),
                    2,
                )

            # Сохранение результата, если указан путь
            if output_path:
                output_path = Path(output_path)
                output_path.parent.mkdir(exist_ok=True, parents=True)
                cv2.imwrite(str(output_path), vis_image)
                logger.info(f"Результат сохранен в {output_path}")

            return vis_image

        except Exception as e:
            logger.error(f"Ошибка при визуализации обнаружений: {e}")
            return image
