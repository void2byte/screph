#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Simple script to download YOLOv5 models.

Для документации по YOLO сегментации см. vision/cv_algorithms/YOLO_SEGMENTATION.md
"""

import sys
import logging
import argparse
import shutil
from pathlib import Path

from utils.app_paths import get_runtime_file
from vision.model_artifacts import download_trusted_yolo_release

# Setup logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("YOLODownloader")


def download_yolo_model(model_name="yolov5s", save_dir=None):
    """
    Download a pre-trained YOLO model.

    Args:
        model_name (str): Name of the model to download. Default is 'yolov5s'.
        save_dir (str): Directory to save the model. If None, uses 'models' directory.

    Returns:
        Path: Path to the downloaded model.
    """
    try:
        if save_dir is None:
            save_dir = get_runtime_file("ml_models", "yolo")
        else:
            save_dir = Path(save_dir)

        # Create directory if it doesn't exist
        save_dir.mkdir(exist_ok=True, parents=True)

        # Form path to save the model
        model_path = save_dir / f"{model_name}.pt"

        # Check if model already exists
        if model_path.exists():
            logger.info(f"Model {model_name} already exists: {model_path}")
            return model_path

        logger.info(f"Downloading model {model_name}...")
        download_trusted_yolo_release(model_name, model_path)

        logger.info(
            f"Model {model_name} successfully downloaded and saved: {model_path}"
        )

        return model_path

    except Exception as e:
        logger.error(f"Error downloading model {model_name}: {e}")
        raise


def main():
    """
    Main function to run the script from command line.
    """
    parser = argparse.ArgumentParser(description="Download YOLO models")
    parser.add_argument(
        "--model", type=str, default="yolov5s", help="Model name to download"
    )
    parser.add_argument("--save-dir", type=str, help="Directory to save the model")

    args = parser.parse_args()

    try:
        # Download base model
        model_path = download_yolo_model(args.model, args.save_dir)
        logger.info(f"Model downloaded: {model_path}")

        # Create UI model (simple copy for now)
        ui_model_path = model_path.parent / "ui_model.pt"
        if not ui_model_path.exists():
            shutil.copy(model_path, ui_model_path)
            logger.info(f"UI model created: {ui_model_path}")
        else:
            logger.info(f"UI model already exists: {ui_model_path}")

        logger.info("Model download completed successfully")

    except Exception as e:
        logger.error(f"Error executing script: {e}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
