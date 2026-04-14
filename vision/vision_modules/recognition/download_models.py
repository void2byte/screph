#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Скрипт для загрузки моделей YOLO для распознавания элементов пользовательского интерфейса.
"""

import logging
import argparse
import shutil
from pathlib import Path

from utils.app_paths import get_runtime_file
from vision.model_artifacts import download_trusted_yolo_release

# Настройка логирования
logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)


def download_yolo_model(model_name="yolov5s", save_dir=None):
    """
    Загрузка предобученной модели YOLO.

    Args:
        model_name (str, optional): Название модели для загрузки. По умолчанию 'yolov5s'.
        save_dir (str, optional): Директория для сохранения модели.
            Если None, используется директория models. По умолчанию None.

    Returns:
        Path: Путь к загруженной модели.
    """
    try:
        if save_dir is None:
            save_dir = get_runtime_file("ml_models", "yolo")
        else:
            save_dir = Path(save_dir)

        # Создаем директорию, если она не существует
        save_dir.mkdir(exist_ok=True, parents=True)

        # Формируем путь для сохранения модели
        model_path = save_dir / f"{model_name}.pt"

        # Проверяем, существует ли уже модель
        if model_path.exists():
            logger.info(f"Модель {model_name} уже загружена: {model_path}")
            return model_path

        logger.info(f"Загрузка модели {model_name}...")
        download_trusted_yolo_release(model_name, model_path)

        logger.info(f"Модель {model_name} успешно загружена и сохранена: {model_path}")

        return model_path

    except Exception as e:
        logger.error(f"Ошибка при загрузке модели {model_name}: {e}")
        raise


def create_ui_model(base_model_path, ui_model_path=None):
    """
    Создание модели для распознавания элементов пользовательского интерфейса
    на основе базовой модели YOLO.

    Args:
        base_model_path (str): Путь к базовой модели YOLO.
        ui_model_path (str, optional): Путь для сохранения модели UI.
            Если None, используется путь по умолчанию. По умолчанию None.

    Returns:
        Path: Путь к созданной модели UI.
    """
    try:
        base_model_path = Path(base_model_path)

        # Если путь к модели UI не указан, используем путь по умолчанию
        if ui_model_path is None:
            ui_model_path = base_model_path.parent / "ui_model.pt"
        else:
            ui_model_path = Path(ui_model_path)

        # Проверяем, существует ли уже модель UI
        if ui_model_path.exists():
            logger.info(f"Модель UI уже существует: {ui_model_path}")
            return ui_model_path

        # Проверяем существование базовой модели
        if not base_model_path.exists():
            logger.error(f"Базовая модель не найдена: {base_model_path}")
            raise FileNotFoundError(f"Базовая модель не найдена: {base_model_path}")

        logger.info(f"Создание модели UI на основе {base_model_path}...")

        # Копируем базовую модель в путь для модели UI
        shutil.copy(base_model_path, ui_model_path)

        logger.info(f"Модель UI успешно создана: {ui_model_path}")

        return ui_model_path

    except Exception as e:
        logger.error(f"Ошибка при создании модели UI: {e}")
        raise


def main():
    """
    Основная функция для запуска скрипта из командной строки.
    """
    parser = argparse.ArgumentParser(
        description="Загрузка моделей YOLO для распознавания элементов UI"
    )
    parser.add_argument(
        "--model", type=str, default="yolov5s", help="Название модели для загрузки"
    )
    parser.add_argument("--save-dir", type=str, help="Директория для сохранения модели")
    parser.add_argument(
        "--ui-model",
        action="store_true",
        help="Создать модель для распознавания элементов UI",
    )

    args = parser.parse_args()

    try:
        # Загрузка базовой модели
        base_model_path = download_yolo_model(args.model, args.save_dir)

        # Создание модели UI, если указан флаг --ui-model
        if args.ui_model:
            ui_model_path = create_ui_model(base_model_path)
            logger.info(f"Модель UI создана: {ui_model_path}")

        logger.info("Загрузка моделей завершена успешно")
        return 0
    except Exception as e:
        logger.error(f"Ошибка при выполнении скрипта: {e}")
        return 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
