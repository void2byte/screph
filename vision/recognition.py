"""
Модуль распознавания объектов для проекта EveBotPy.
Предоставляет функциональность для распознавания объектов на экране.
"""

import logging
import os
import time
from typing import Tuple, Optional, List, Dict, Any, Union
import json

# Импортируем библиотеки для работы с изображениями
try:
    import numpy as np
    from PIL import Image
    import cv2
except ImportError:
    logging.error(
        "Не удалось импортировать необходимые библиотеки. Установите pillow, numpy и opencv-python."
    )

from vision.screen_capture import ScreenCapture
from vision.image_processing import ImageProcessor

logger = logging.getLogger("EveBotPy.BotVision.Recognition")


def _am_active() -> bool:
    return any(
        key in os.environ for key in ("AM_THRESHOLD", "AM_TIMEOUT", "AM_INTERVAL")
    )


def _am_print_error(message: str) -> None:
    if not _am_active():
        return
    try:
        print(f"ERROR: {message}", flush=True)
    except Exception:
        pass


class TemplateRecognizer:
    """Класс для распознавания объектов на экране по шаблону"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        Инициализация распознавателя шаблонов

        Args:
            config: Словарь с конфигурацией
        """
        self.config = config or {}
        self.templates_dir = self.config.get("templates_dir", "templates")
        self.threshold = self.config.get("threshold", 0.8)
        self.screen_capture = ScreenCapture(self.config.get("screen_capture_config"))
        self.image_processor = ImageProcessor(self.config.get("image_processor_config"))

        # Загружаем шаблоны
        self.templates: Dict[str, Dict[str, Any]] = {}
        self.load_templates()

    def load_templates(self) -> None:
        """Загрузка шаблонов из директории"""
        if not os.path.exists(self.templates_dir):
            os.makedirs(self.templates_dir, exist_ok=True)
            logger.info(f"Создана директория для шаблонов: {self.templates_dir}")
            return

        # Загружаем все изображения из директории шаблонов
        for filename in os.listdir(self.templates_dir):
            if filename.endswith((".png", ".jpg", ".jpeg", ".bmp")):
                template_name = os.path.splitext(filename)[0]
                template_path = os.path.join(self.templates_dir, filename)

                # Загружаем изображение шаблона
                try:
                    # Используем IMREAD_UNCHANGED, чтобы сохранить исходное количество каналов (например, для ч/б масок)
                    template_image = cv2.imread(template_path, cv2.IMREAD_UNCHANGED)
                    if template_image is None:
                        logger.error(f"Не удалось загрузить шаблон: {template_path}")
                        continue

                    # Обработка каналов для template_gray и нормализация template_image
                    template_gray = None
                    template_mask = None

                    if len(template_image.shape) == 2:
                        # Grayscale / Binary
                        template_gray = template_image.copy()
                        # Оставляем template_image как есть (2D), наша логика find_template это обработает
                    elif len(template_image.shape) == 3:
                        if template_image.shape[2] == 4:
                            template_mask = (
                                (template_image[:, :, 3] > 0).astype(np.uint8)
                            ) * 255
                            if template_mask.min() == template_mask.max():
                                template_mask = None
                            # BGRA - конвертируем в BGR для основного и Gray для серого
                            template_gray = cv2.cvtColor(
                                template_image, cv2.COLOR_BGRA2GRAY
                            )
                            template_image = cv2.cvtColor(
                                template_image, cv2.COLOR_BGRA2BGR
                            )
                        elif template_image.shape[2] == 3:
                            # BGR
                            template_gray = cv2.cvtColor(
                                template_image, cv2.COLOR_BGR2GRAY
                            )
                        else:
                            # Непонятный формат, пробуем конвертировать как BGR
                            template_gray = cv2.cvtColor(
                                template_image, cv2.COLOR_BGR2GRAY
                            )

                    if template_gray is None:
                        # Fallback
                        template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)

                    # Сохраняем шаблон
                    self.templates[template_name] = {
                        "image": template_image,
                        "gray": template_gray,
                        "mask": template_mask,
                        "path": template_path,
                        "width": template_gray.shape[1],
                        "height": template_gray.shape[0],
                    }

                    logger.info(
                        f"Загружен шаблон: {template_name} ({template_gray.shape[1]}x{template_gray.shape[0]})"
                    )

                except Exception as e:
                    logger.error(
                        f"Ошибка при загрузке шаблона {template_path}: {str(e)}"
                    )

        logger.info(f"Загружено шаблонов: {len(self.templates)}")

    def add_template(
        self, name: str, image: Union[str, Image.Image, np.ndarray]
    ) -> bool:
        """
        Добавление нового шаблона

        Args:
            name: Название шаблона
            image: Изображение шаблона (путь к файлу, PIL.Image или numpy.ndarray)

        Returns:
            bool: True, если шаблон успешно добавлен, иначе False
        """
        try:
            # Если передан путь к файлу
            if isinstance(image, str):
                if not os.path.exists(image):
                    logger.error(f"Файл шаблона не найден: {image}")
                    return False

                # Используем IMREAD_UNCHANGED для поддержки прозрачности/чб
                template_image = cv2.imread(image, cv2.IMREAD_UNCHANGED)
                if template_image is None:
                    logger.error(f"Не удалось загрузить шаблон: {image}")
                    return False

                # Сохраняем копию шаблона в директорию шаблонов
                if not os.path.exists(self.templates_dir):
                    os.makedirs(self.templates_dir, exist_ok=True)

                # При сохранении используем оригинальное изображение
                template_path = os.path.join(
                    self.templates_dir, f"{name}{os.path.splitext(image)[1]}"
                )
                cv2.imwrite(template_path, template_image)

            # Если передано PIL.Image
            elif isinstance(image, Image.Image):
                template_image = np.array(image)
                # PIL RGB -> OpenCV BGR (или Gray, если 'L')
                if image.mode == "RGB":
                    template_image = cv2.cvtColor(template_image, cv2.COLOR_RGB2BGR)
                elif image.mode == "RGBA":
                    # Конвертируем в BGRA
                    template_image = cv2.cvtColor(template_image, cv2.COLOR_RGBA2BGRA)
                elif image.mode == "L":
                    # Grayscale, оставляем как есть (2D array)
                    pass

                # Сохраняем шаблон в директорию шаблонов
                if not os.path.exists(self.templates_dir):
                    os.makedirs(self.templates_dir, exist_ok=True)

                template_path = os.path.join(self.templates_dir, f"{name}.png")
                cv2.imwrite(template_path, template_image)

            # Если передан numpy.ndarray
            elif isinstance(image, np.ndarray):
                template_image = image.copy()

                # Сохраняем шаблон в директорию шаблонов
                if not os.path.exists(self.templates_dir):
                    os.makedirs(self.templates_dir, exist_ok=True)

                template_path = os.path.join(self.templates_dir, f"{name}.png")
                cv2.imwrite(template_path, template_image)

            else:
                logger.error(f"Неподдерживаемый тип изображения: {type(image)}")
                return False

            # Обработка каналов (аналогично load_templates)
            template_gray = None
            template_mask = None

            if len(template_image.shape) == 2:
                template_gray = template_image.copy()
            elif len(template_image.shape) == 3:
                if template_image.shape[2] == 4:
                    template_mask = (
                        (template_image[:, :, 3] > 0).astype(np.uint8)
                    ) * 255
                    if template_mask.min() == template_mask.max():
                        template_mask = None
                    template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGRA2GRAY)
                    template_image = cv2.cvtColor(template_image, cv2.COLOR_BGRA2BGR)
                elif template_image.shape[2] == 3:
                    template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)
                else:
                    template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)

            if template_gray is None:
                # Fallback
                template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)

            # Сохраняем шаблон
            self.templates[name] = {
                "image": template_image,
                "gray": template_gray,
                "mask": template_mask,
                "path": template_path,
                "width": template_gray.shape[1],
                "height": template_gray.shape[0],
            }

            logger.info(
                f"Добавлен шаблон: {name} ({template_gray.shape[1]}x{template_gray.shape[0]})"
            )
            return True

        except Exception as e:
            logger.error(f"Ошибка при добавлении шаблона {name}: {str(e)}")
            return False

    def find_template(
        self,
        template_name: str,
        region: Tuple[int, int, int, int] = None,
        threshold: float = None,
    ) -> Optional[Tuple[int, int, int, int]]:
        """
        Поиск шаблона на экране

        Args:
            template_name: Название шаблона
            region: Область поиска (left, top, right, bottom) или None для полного экрана
            threshold: Пороговое значение сходства (0-1) или None для использования значения по умолчанию

        Returns:
            Optional[Tuple[int, int, int, int]]: Координаты найденного шаблона (left, top, right, bottom) или None, если шаблон не найден
        """
        if template_name not in self.templates:
            logger.error(f"Шаблон не найден: {template_name}")
            _am_print_error(f"Шаблон не найден: {template_name}")
            return None

        # Используем пороговое значение из параметров или значение по умолчанию
        threshold = threshold or self.threshold

        # Получаем шаблон
        template = self.templates[template_name]

        # Захватываем изображение экрана
        screenshot = self.screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            logger.error("Не удалось захватить изображение экрана")
            _am_print_error("Не удалось захватить изображение экрана")
            return None
        if getattr(screenshot, "size", 0) == 0:
            logger.error("Получен пустой скриншот")
            _am_print_error("Получен пустой скриншот")
            return None

        if len(screenshot.shape) == 3:
            if screenshot.shape[2] == 3:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
            elif screenshot.shape[2] == 4:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGBA2BGR)

        # Определяем режим сравнения по количеству каналов в шаблоне
        # Если шаблон цветной (3 канала) - сравниваем в цвете
        # Если шаблон ч/б (2 измерения или 1 канал) - сравниваем в ч/б
        template_img = template["image"]
        if template_img is None or getattr(template_img, "size", 0) == 0:
            logger.error(f"Пустой шаблон: {template_name}")
            _am_print_error(f"Пустой шаблон: {template_name}")
            return None
        use_color = False

        if len(template_img.shape) == 3 and template_img.shape[2] >= 3:
            use_color = True

        if use_color:
            # Используем цветные изображения
            source_img = screenshot
            # Убедимся, что скриншот тоже цветной (хотя он обычно BGR)
            if len(source_img.shape) == 2:
                source_img = cv2.cvtColor(source_img, cv2.COLOR_GRAY2BGR)
        else:
            # Преобразуем в оттенки серого
            if len(screenshot.shape) == 3:
                source_img = cv2.cvtColor(screenshot, cv2.COLOR_BGR2GRAY)
            else:
                source_img = screenshot
            template_img = template["gray"]

        # Ищем шаблон на изображении
        template_mask = template.get("mask")
        if template_mask is not None:
            result = cv2.matchTemplate(
                source_img,
                template_img,
                cv2.TM_CCOEFF_NORMED,
                mask=template_mask,
            )
        else:
            result = cv2.matchTemplate(source_img, template_img, cv2.TM_CCOEFF_NORMED)
        min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result)

        # Если сходство выше порогового значения, считаем, что шаблон найден
        if max_val >= threshold:
            # Вычисляем координаты найденного шаблона
            left, top = max_loc
            right = left + template["width"]
            bottom = top + template["height"]

            # Если был указан регион поиска, корректируем координаты
            if region:
                left += region[0]
                top += region[1]
                right += region[0]
                bottom += region[1]

            logger.info(
                f"Шаблон {template_name} найден: ({left}, {top}, {right}, {bottom}) с уверенностью {max_val:.2f}"
            )
            return (left, top, right, bottom)

        logger.info(
            f"Шаблон {template_name} не найден (максимальное сходство: {max_val:.2f})"
        )
        return None

    def find_all_templates(
        self,
        template_name: str,
        region: Tuple[int, int, int, int] = None,
        threshold: float = None,
        max_results: int = 10,
    ) -> List[Tuple[int, int, int, int]]:
        """
        Поиск всех вхождений шаблона на экране

        Args:
            template_name: Название шаблона
            region: Область поиска (left, top, right, bottom) или None для полного экрана
            threshold: Пороговое значение сходства (0-1) или None для использования значения по умолчанию
            max_results: Максимальное количество результатов

        Returns:
            List[Tuple[int, int, int, int]]: Список координат найденных шаблонов (left, top, right, bottom)
        """
        if template_name not in self.templates:
            logger.error(f"Шаблон не найден: {template_name}")
            _am_print_error(f"Шаблон не найден: {template_name}")
            return []

        # Используем пороговое значение из параметров или значение по умолчанию
        threshold = threshold or self.threshold

        # Получаем шаблон
        template = self.templates[template_name]

        # Захватываем изображение экрана
        screenshot = self.screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            logger.error("Не удалось захватить изображение экрана")
            _am_print_error("Не удалось захватить изображение экрана")
            return []
        if getattr(screenshot, "size", 0) == 0:
            logger.error("Получен пустой скриншот")
            _am_print_error("Получен пустой скриншот")
            return []

        if len(screenshot.shape) == 3:
            if screenshot.shape[2] == 3:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
            elif screenshot.shape[2] == 4:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGBA2BGR)

        # Определяем режим сравнения по количеству каналов в шаблоне
        template_img = template["image"]
        use_color = False

        if len(template_img.shape) == 3 and template_img.shape[2] >= 3:
            use_color = True

        if use_color:
            source_img = screenshot
            # Убедимся, что скриншот тоже цветной
            if len(source_img.shape) == 2:
                source_img = cv2.cvtColor(source_img, cv2.COLOR_GRAY2BGR)
        else:
            # Преобразуем в оттенки серого
            if len(screenshot.shape) == 3:
                source_img = cv2.cvtColor(screenshot, cv2.COLOR_BGR2GRAY)
            else:
                source_img = screenshot
            template_img = template["gray"]

        # Ищем шаблон на изображении
        template_mask = template.get("mask")
        if template_mask is not None:
            result = cv2.matchTemplate(
                source_img,
                template_img,
                cv2.TM_CCOEFF_NORMED,
                mask=template_mask,
            )
        else:
            result = cv2.matchTemplate(source_img, template_img, cv2.TM_CCOEFF_NORMED)

        # Находим все позиции, где сходство выше порогового значения
        locations = np.where(result >= threshold)
        locations = list(zip(*locations[::-1]))

        # Группируем близкие результаты
        rectangles = []
        for loc in locations:
            left, top = loc
            right = left + template["width"]
            bottom = top + template["height"]
            rectangles.append([left, top, right, bottom])

        # Применяем non-maximum suppression для удаления дубликатов
        rectangles, weights = cv2.groupRectangles(rectangles, 1, 0.2)

        # Ограничиваем количество результатов
        if len(rectangles) > max_results:
            rectangles = rectangles[:max_results]

        # Если был указан регион поиска, корректируем координаты
        if region:
            for i in range(len(rectangles)):
                rectangles[i][0] += region[0]  # left
                rectangles[i][1] += region[1]  # top
                rectangles[i][2] += region[0]  # right
                rectangles[i][3] += region[1]  # bottom

        # Преобразуем в список кортежей
        result_rectangles = [
            (rect[0], rect[1], rect[2], rect[3]) for rect in rectangles
        ]

        logger.info(
            f"Найдено {len(result_rectangles)} вхождений шаблона {template_name}"
        )
        return result_rectangles


class ColorRecognizer:
    """Класс для распознавания объектов на экране по цвету"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        Инициализация распознавателя цветов

        Args:
            config: Словарь с конфигурацией
        """
        self.config = config or {}
        self.screen_capture = ScreenCapture(self.config.get("screen_capture_config"))
        self.image_processor = ImageProcessor(self.config.get("image_processor_config"))

    def find_color(
        self,
        color: Tuple[int, int, int],
        tolerance: int = 10,
        region: Tuple[int, int, int, int] = None,
    ) -> List[Tuple[int, int]]:
        """
        Поиск пикселей заданного цвета на экране

        Args:
            color: Цвет в формате RGB (r, g, b)
            tolerance: Допустимое отклонение (0-255)
            region: Область поиска (left, top, right, bottom) или None для полного экрана

        Returns:
            List[Tuple[int, int]]: Список координат найденных пикселей (x, y)
        """
        # Захватываем изображение экрана
        screenshot = self.screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            logger.error("Не удалось захватить изображение экрана")
            return []

        # Преобразуем цвет из RGB в BGR (OpenCV использует BGR)
        color_bgr = (color[2], color[1], color[0])

        # Создаем маски для каждого канала
        lower_bound = np.array([max(0, c - tolerance) for c in color_bgr])
        upper_bound = np.array([min(255, c + tolerance) for c in color_bgr])

        # Находим пиксели в заданном диапазоне цветов
        mask = cv2.inRange(screenshot, lower_bound, upper_bound)

        # Находим координаты пикселей
        coordinates = np.column_stack(np.where(mask.transpose() > 0))

        # Если был указан регион поиска, корректируем координаты
        if region:
            coordinates[:, 0] += region[0]
            coordinates[:, 1] += region[1]

        # Преобразуем в список кортежей
        result_coordinates = [(int(x), int(y)) for x, y in coordinates]

        logger.info(
            f"Найдено {len(result_coordinates)} пикселей цвета {color} с допуском {tolerance}"
        )
        return result_coordinates

    def find_color_region(
        self,
        color: Tuple[int, int, int],
        tolerance: int = 10,
        region: Tuple[int, int, int, int] = None,
        min_area: int = 100,
    ) -> List[Tuple[int, int, int, int]]:
        """
        Поиск областей заданного цвета на экране

        Args:
            color: Цвет в формате RGB (r, g, b)
            tolerance: Допустимое отклонение (0-255)
            region: Область поиска (left, top, right, bottom) или None для полного экрана
            min_area: Минимальная площадь области в пикселях

        Returns:
            List[Tuple[int, int, int, int]]: Список координат найденных областей (left, top, right, bottom)
        """
        # Захватываем изображение экрана
        screenshot = self.screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            logger.error("Не удалось захватить изображение экрана")
            return []

        # Преобразуем цвет из RGB в BGR (OpenCV использует BGR)
        color_bgr = (color[2], color[1], color[0])

        # Создаем маски для каждого канала
        lower_bound = np.array([max(0, c - tolerance) for c in color_bgr])
        upper_bound = np.array([min(255, c + tolerance) for c in color_bgr])

        # Находим пиксели в заданном диапазоне цветов
        mask = cv2.inRange(screenshot, lower_bound, upper_bound)

        # Находим контуры областей
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # Фильтруем контуры по площади
        result_regions = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area >= min_area:
                x, y, w, h = cv2.boundingRect(contour)

                # Если был указан регион поиска, корректируем координаты
                if region:
                    x += region[0]
                    y += region[1]

                result_regions.append((x, y, x + w, y + h))

        logger.info(
            f"Найдено {len(result_regions)} областей цвета {color} с допуском {tolerance}"
        )
        return result_regions


# Функции для быстрого создания экземпляров распознавателей
def create_template_recognizer(config: Dict[str, Any] = None) -> TemplateRecognizer:
    """
    Создание экземпляра TemplateRecognizer

    Args:
        config: Словарь с конфигурацией

    Returns:
        TemplateRecognizer: Экземпляр TemplateRecognizer
    """
    return TemplateRecognizer(config)


def create_color_recognizer(config: Dict[str, Any] = None) -> ColorRecognizer:
    """
    Создание экземпляра ColorRecognizer

    Args:
        config: Словарь с конфигурацией

    Returns:
        ColorRecognizer: Экземпляр ColorRecognizer
    """
    return ColorRecognizer(config)
