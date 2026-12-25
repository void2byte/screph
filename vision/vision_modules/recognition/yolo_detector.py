#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
YOLO detector module for recognizing objects in images.

For YOLO segmentation see vision/cv_algorithms/YOLO_SEGMENTATION.md
"""

import logging
import time
import torch
import numpy as np
from pathlib import Path
from typing import List, Dict, Tuple, Optional, Union

from utils.app_paths import get_runtime_file
from vision.model_artifacts import assert_operator_managed_model_path
from screph_process.messages import translate

# Logging setup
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
    Class for detecting objects in images using YOLO models.
    """

    def __init__(self, model_path: Union[str, Path], confidence_threshold: float = 0.5):
        """
        Initialization of the YOLO detector.

        Args:
            model_path (Union[str, Path]): Path to the YOLO model file.
            confidence_threshold (float, optional): Confidence threshold for detection. Defaults to 0.5.
        """
        self.model_path = Path(model_path)
        self.confidence_threshold = confidence_threshold
        self.model = None
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        logger.info(f"Initializing YOLODetector with model {self.model_path}")
        logger.info(f"Device in use: {self.device}")

        self._load_model()

    def _load_model(self) -> None:
        """
        Loads the YOLO model.

        Raises:
            FileNotFoundError: If the model file is not found.
            RuntimeError: If the model could not be loaded.
        """
        try:
            if not self.model_path.exists():
                raise FileNotFoundError(translate(
                    "VisionMessages",
                    "Файл модели не найден: {model_path}",
                ).format(model_path=self.model_path))

            verified_model_path = assert_operator_managed_model_path(
                self.model_path,
                allowed_roots=_get_managed_model_roots(),
            )
            self.model_path = verified_model_path

            logger.info(f"Loading the model from {self.model_path}")

            # Load the model using ultralytics
            try:
                from ultralytics import YOLO

                # Runtime loads only a local operator-managed checkpoint path.
                self.model = YOLO(str(self.model_path))
                logger.info(
                    "YOLO model loaded successfully using ultralytics"
                )
            except ImportError:
                raise RuntimeError(
                    translate(
                        "VisionMessages",
                        "Ultralytics недоступен в выбранном ML runtime. Установите или "
                        "почините ml.runtime в общем менеджере зависимостей.",
                    )
                )

        except Exception as e:
            logger.error(f"Error loading the model: {e}")
            raise RuntimeError(translate(
                "VisionMessages",
                "Не удалось загрузить модель: {e}",
            ).format(e=e))

    def detect(self, image: np.ndarray) -> List[Dict]:
        """
        Detects objects in an image.

        Args:
            image (np.ndarray): Image as a numpy array (BGR).

        Returns:
            List[Dict]: List of detected objects with their coordinates and confidence.
                Each object is represented by a dictionary with the keys:
                - 'class': Object class
                - 'class_name': Name of the object class
                - 'confidence': Detection confidence
                - 'bbox': Bounding box coordinates [x1, y1, x2, y2]
        """
        if self.model is None:
            logger.error("Model is not loaded")
            return []

        try:
            # Convert the image from BGR to RGB if needed
            if len(image.shape) == 3 and image.shape[2] == 3:
                rgb_image = image[..., ::-1]  # BGR to RGB
            else:
                rgb_image = image

            # Run detection
            start_time = time.time()

            # Use the single ultralytics API and a locally managed model artifact.
            results = self.model.predict(rgb_image, conf=self.confidence_threshold)[0]
            boxes = results.boxes.xyxy.cpu().numpy()
            confidences = results.boxes.conf.cpu().numpy()
            class_ids = results.boxes.cls.cpu().numpy().astype(int)
            class_names = results.names

            elapsed_time = time.time() - start_time
            logger.debug(f"Detection time: {elapsed_time:.4f} seconds")

            # Build the results
            detections = []
            for i, box in enumerate(boxes):
                if i < len(confidences) and confidences[i] >= self.confidence_threshold:
                    class_id = int(class_ids[i])

                    # Get the class name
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

            logger.info(f"Detected {len(detections)} objects")
            return detections

        except Exception as e:
            logger.error(f"Error detecting objects: {e}")
            return []

    def detect_from_file(self, image_path: Union[str, Path]) -> List[Dict]:
        """
        Detects objects in an image from a file.

        Args:
            image_path (Union[str, Path]): Path to the image file.

        Returns:
            List[Dict]: List of detected objects.
        """
        try:
            import cv2

            image_path = Path(image_path)

            if not image_path.exists():
                logger.error(f"Image file not found: {image_path}")
                return []

            # Load the image
            image = cv2.imread(str(image_path))
            if image is None:
                logger.error(f"Failed to load image: {image_path}")
                return []

            return self.detect(image)

        except Exception as e:
            logger.error(f"Error detecting objects from a file: {e}")
            return []

    def visualize_detections(
        self,
        image: np.ndarray,
        detections: List[Dict],
        output_path: Optional[Union[str, Path]] = None,
    ) -> np.ndarray:
        """
        Visualizes the detected objects on an image.

        Args:
            image (np.ndarray): Source image.
            detections (List[Dict]): List of detected objects.
            output_path (Optional[Union[str, Path]], optional): Path for saving the result.
                                                              Defaults to None.

        Returns:
            np.ndarray: Image with visualized detections.
        """
        try:
            import cv2

            # Create a copy of the image
            vis_image = image.copy()

            # Draw the detections
            for detection in detections:
                bbox = detection["bbox"]
                confidence = detection["confidence"]
                class_name = detection["class_name"]

                # Convert coordinates to integers
                x1, y1, x2, y2 = map(int, bbox)

                # Draw the rectangle
                cv2.rectangle(vis_image, (x1, y1), (x2, y2), (0, 255, 0), 2)

                # Draw the text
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

            # Save the result if a path is specified
            if output_path:
                output_path = Path(output_path)
                output_path.parent.mkdir(exist_ok=True, parents=True)
                cv2.imwrite(str(output_path), vis_image)
                logger.info(f"Result saved to {output_path}")

            return vis_image

        except Exception as e:
            logger.error(f"Error visualizing detections: {e}")
            return image
