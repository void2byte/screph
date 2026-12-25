#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Script for downloading YOLO models for recognizing user interface elements.
"""

import logging
import argparse
import shutil
from pathlib import Path

from utils.app_paths import get_runtime_file
from vision.model_artifacts import download_trusted_yolo_release
from screph_process.messages import translate

# Logging setup
logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)


def download_yolo_model(model_name="yolov5s", save_dir=None):
    """
    Loading a pretrained YOLO model.

    Args:
        model_name (str, optional): Name of the model to load. Defaults to 'yolov5s'.
        save_dir (str, optional): Directory for saving the model.
            If None, the models directory is used. Defaults to None.

    Returns:
        Path: Path to the loaded model.
    """
    try:
        if save_dir is None:
            save_dir = get_runtime_file("ml_models", "yolo")
        else:
            save_dir = Path(save_dir)

        # Create the directory if it does not exist
        save_dir.mkdir(exist_ok=True, parents=True)

        # Build the path for saving the model
        model_path = save_dir / f"{model_name}.pt"

        # Check whether the model already exists
        if model_path.exists():
            logger.info(f"Model {model_name} is already downloaded: {model_path}")
            return model_path

        logger.info(f"Loading model {model_name}...")
        download_trusted_yolo_release(model_name, model_path)

        logger.info(f"Model {model_name} loaded and saved successfully: {model_path}")

        return model_path

    except Exception as e:
        logger.error(f"Error loading model {model_name}: {e}")
        raise


def create_ui_model(base_model_path, ui_model_path=None):
    """
    Creating a model for recognizing user interface elements
    based on a base YOLO model.

    Args:
        base_model_path (str): Path to the base YOLO model.
        ui_model_path (str, optional): Path for saving the UI model.
            If None, the default path is used. Defaults to None.

    Returns:
        Path: Path to the created UI model.
    """
    try:
        base_model_path = Path(base_model_path)

        # If the UI model path is not specified, use the default path
        if ui_model_path is None:
            ui_model_path = base_model_path.parent / "ui_model.pt"
        else:
            ui_model_path = Path(ui_model_path)

        # Check whether the UI model already exists
        if ui_model_path.exists():
            logger.info(f"UI model already exists: {ui_model_path}")
            return ui_model_path

        # Check that the base model exists
        if not base_model_path.exists():
            logger.error(f"Base model not found: {base_model_path}")
            raise FileNotFoundError(translate(
                "VisionMessages",
                "Базовая модель не найдена: {base_model_path}",
            ).format(base_model_path=base_model_path))

        logger.info(f"Creating the UI model based on {base_model_path}...")

        # Copy the base model to the UI model path
        shutil.copy(base_model_path, ui_model_path)

        logger.info(f"UI model created successfully: {ui_model_path}")

        return ui_model_path

    except Exception as e:
        logger.error(f"Error creating the UI model: {e}")
        raise


def main():
    """
    Main function for running the script from the command line.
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
        # Loading the base model
        base_model_path = download_yolo_model(args.model, args.save_dir)

        # Create the UI model if the --ui-model flag is given
        if args.ui_model:
            ui_model_path = create_ui_model(base_model_path)
            logger.info(f"UI model created: {ui_model_path}")

        logger.info("Model download completed successfully")
        return 0
    except Exception as e:
        logger.error(f"Error while running the script: {e}")
        return 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
