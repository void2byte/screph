#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Module for detecting user interface elements on the screen.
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
from screph_process.messages import translate

# Logging setup
logger = logging.getLogger(__name__)


class UIElementDetector:
    """
    Class for detecting user interface elements on the screen.
    Uses a YOLO model to recognize UI elements.
    """

    def __init__(
        self,
        model_path: Optional[Union[str, Path]] = None,
        confidence_threshold: float = 0.5,
    ):
        """
        Initialization of the UI element detector.

        Args:
            model_path (Optional[Union[str, Path]], optional): Path to the YOLO model file.
                If None, the default model is used. Defaults to None.
            confidence_threshold (float, optional): Confidence threshold for detection.
                Defaults to 0.5.
        """
        # If the model path is not specified, use the default model
        if model_path is None:
            model_path = Path(__file__).parent / "models" / "ui_model.pt"

        self.model_path = Path(model_path)
        self.confidence_threshold = confidence_threshold
        self.detector = None

        logger.info(f"Initializing UIElementDetector with model {self.model_path}")

        self._initialize_detector()

    def _initialize_detector(self) -> None:
        """
        Initialization of the YOLO detector.

        Raises:
            RuntimeError: If the detector could not be initialized.
        """
        try:
            # Check that the model file exists
            if not self.model_path.exists():
                logger.warning(f"Model file not found: {self.model_path}")
                logger.info("Trying to load the default model")

                # Try loading the default model
                from .download_models import download_yolo_model, create_ui_model

                base_model_path = download_yolo_model()
                self.model_path = create_ui_model(base_model_path)

            # Initialization of the YOLO detector
            self.detector = YOLODetector(self.model_path, self.confidence_threshold)
            logger.info("UI element detector initialized successfully")

        except Exception as e:
            logger.error(f"Error initializing the UI element detector: {e}")
            raise RuntimeError(
                translate(
                    "VisionMessages",
                    "Не удалось инициализировать детектор UI элементов: {e}",
                ).format(e=e)
            )

    def _capture_screen(self) -> np.ndarray:
        """
        Captures the screen image.

        Returns:
            np.ndarray: Screen image as a numpy array (BGR).

        Raises:
            RuntimeError: If the screen image could not be captured.
        """
        try:
            # Try using mss for screen capture (faster)
            try:
                import mss

                with mss.mss() as sct:
                    monitor = sct.monitors[1]  # Primary monitor
                    screenshot = np.array(sct.grab(monitor))
                    # Conversion from BGRA to BGR
                    screenshot = cv2.cvtColor(screenshot, cv2.COLOR_BGRA2BGR)
                    return screenshot
            except ImportError:
                logger.warning(
                    "mss is not installed, using an alternative screen capture method"
                )

                # Alternative method using PIL
                try:
                    from PIL import ImageGrab

                    screenshot = np.array(ImageGrab.grab())
                    # Conversion from RGB to BGR
                    screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
                    return screenshot
                except ImportError:
                    logger.warning("PIL is not installed, using pyautogui")

                    # One more alternative method using pyautogui
                    import pyautogui

                    screenshot = np.array(pyautogui.screenshot())
                    # Conversion from RGB to BGR
                    screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
                    return screenshot

        except Exception as e:
            logger.error(f"Error capturing the screen: {e}")
            raise RuntimeError(translate(
                "VisionMessages",
                "Не удалось захватить изображение экрана: {e}",
            ).format(e=e))

    def find_ui_element_on_screen(self, element_name: str) -> List[Dict]:
        """
        Searches for a user interface element on the screen.

        Args:
            element_name (str): Name of the UI element to search for.

        Returns:
            List[Dict]: List of found UI elements with their coordinates and confidence.
        """
        if self.detector is None:
            logger.error("Detector is not initialized")
            return []

        try:
            # Screen image capture
            screenshot = self._capture_screen()

            # Detect UI elements in the image
            detections = self.detector.detect(screenshot)

            # Filter the results by element name
            filtered_detections = []
            for detection in detections:
                if detection["class_name"].lower() == element_name.lower():
                    filtered_detections.append(detection)

            logger.info(
                f"Found {len(filtered_detections)} elements '{element_name}' on the screen"
            )
            return filtered_detections

        except Exception as e:
            logger.error(f"Error searching for a UI element on the screen: {e}")
            return []

    def wait_for_ui_element(
        self, element_name: str, timeout: float = 10.0, interval: float = 0.5
    ) -> Optional[Dict]:
        """
        Waits for a user interface element to appear on the screen.

        Args:
            element_name (str): Name of the UI element to wait for.
            timeout (float, optional): Maximum waiting time in seconds. Defaults to 10.0.
            interval (float, optional): Interval between checks in seconds. Defaults to 0.5.

        Returns:
            Optional[Dict]: Information about the found UI element or None if the element is not found.
        """
        logger.info(
            f"Waiting for element '{element_name}' on the screen (timeout: {timeout} s)"
        )

        start_time = time.time()
        while time.time() - start_time < timeout:
            # Search for a UI element on the screen
            elements = self.find_ui_element_on_screen(element_name)

            # If the element is found, return information about it
            if elements:
                # Return the element with the highest confidence
                best_element = max(elements, key=lambda x: x["confidence"])
                logger.info(
                    f"Element '{element_name}' found on the screen (confidence: {best_element['confidence']:.2f})"
                )
                return best_element

            # Pause before the next check
            time.sleep(interval)

        logger.warning(
            f"Element '{element_name}' not found on the screen within {timeout} seconds"
        )
        return None

    def find_all_ui_elements(self) -> Dict[str, List[Dict]]:
        """
        Searches for all user interface elements on the screen.

        Returns:
            Dict[str, List[Dict]]: Dictionary of UI elements grouped by name.
        """
        if self.detector is None:
            logger.error("Detector is not initialized")
            return {}

        try:
            # Screen image capture
            screenshot = self._capture_screen()

            # Detect UI elements in the image
            detections = self.detector.detect(screenshot)

            # Group the results by element name
            grouped_detections = {}
            for detection in detections:
                class_name = detection["class_name"]
                if class_name not in grouped_detections:
                    grouped_detections[class_name] = []
                grouped_detections[class_name].append(detection)

            logger.info(
                f"Found {len(detections)} UI elements on the screen ({len(grouped_detections)} types)"
            )
            return grouped_detections

        except Exception as e:
            logger.error(f"Error searching for all UI elements on the screen: {e}")
            return {}

    def save_screenshot_with_detections(
        self, output_path: Optional[Union[str, Path]] = None
    ) -> Optional[str]:
        """
        Saves a screenshot with the UI elements marked.

        Args:
            output_path (Optional[Union[str, Path]], optional): Path for saving the screenshot.
                If None, the default path is used. Defaults to None.

        Returns:
            Optional[str]: Path to the saved screenshot or None on error.
        """
        if self.detector is None:
            logger.error("Detector is not initialized")
            return None

        try:
            # If the path is not specified, use the default path
            if output_path is None:
                output_dir = get_runtime_file("vision", "screenshots")
                output_dir.mkdir(exist_ok=True, parents=True)
                timestamp = time.strftime("%Y%m%d-%H%M%S")
                output_path = output_dir / f"ui_detection_{timestamp}.png"
            else:
                output_path = Path(output_path)
                output_path.parent.mkdir(exist_ok=True, parents=True)

            # Screen image capture
            screenshot = self._capture_screen()

            # Detect UI elements in the image
            detections = self.detector.detect(screenshot)

            # Visualization of detections
            result_image = self.detector.visualize_detections(
                screenshot, detections, output_path
            )

            logger.info(f"Screenshot with detections saved: {output_path}")
            return str(output_path)
        except Exception as e:
            logger.error(f"Error saving the screenshot: {e}")
            return None
