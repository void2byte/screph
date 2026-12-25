"""
Helper functions for working with the screen.
"""

import os
import sys
import logging
from typing import Optional, Tuple

# Add the project root directory to the module search path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import numpy as np
import cv2
from PIL import ImageGrab, Image

# Import the existing screen capture implementation
from vision.screen_capture import ScreenCapture, create_screen_capture


def take_screenshot() -> Optional[np.ndarray]:
    """
    Takes a screenshot of the whole screen using the existing implementation

    Returns:
        Optional[np.ndarray]: Screenshot as a numpy array (RGB), or None on error
    """
    try:
        # Use the existing screen capture implementation
        screen_capture = create_screen_capture()
        screenshot = screen_capture.capture_screen_numpy()

        if screenshot is not None:
            # Convert from BGR to RGB if necessary
            if len(screenshot.shape) == 3 and screenshot.shape[2] == 3:
                screenshot_rgb = cv2.cvtColor(screenshot, cv2.COLOR_BGR2RGB)
            else:
                screenshot_rgb = screenshot

            logging.debug(f"Screenshot created, size: {screenshot_rgb.shape}")
            return screenshot_rgb
        else:
            logging.error("Failed to take a screenshot")
            return None

    except Exception as e:
        logging.error(f"Error while creating the screenshot: {str(e)}")
        return None


def get_screen_resolution() -> Tuple[int, int]:
    """
    Gets the screen resolution

    Returns:
        Tuple[int, int]: Screen width and height in pixels
    """
    try:
        # Create a temporary screenshot to determine the resolution
        screen_capture = create_screen_capture()
        screenshot = screen_capture.capture_screen()

        if screenshot:
            width, height = screenshot.size
            logging.debug(f"Screen resolution: {width}x{height}")
            return width, height
        else:
            # If the screenshot could not be obtained, return the standard resolution
            logging.warning(
                "Failed to determine the screen resolution, returning the standard value"
            )
            return 1920, 1080

    except Exception as e:
        logging.error(f"Error while determining the screen resolution: {str(e)}")
        return 1920, 1080


def process_screen_area(image: np.ndarray, preprocessing: str = None) -> np.ndarray:
    """
    Processes an image of a screen area

    Args:
        image: Image of the area as a numpy array
        preprocessing: Preprocessing type ('grayscale', 'binary', 'edge', None)

    Returns:
        np.ndarray: Processed image
    """
    try:
        if preprocessing is None:
            return image

        if preprocessing == "grayscale":
            # Conversion to grayscale
            if len(image.shape) == 3:
                return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            return image

        elif preprocessing == "binary":
            # Image binarization
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image

            # Apply adaptive binarization
            binary = cv2.adaptiveThreshold(
                gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
            )
            return binary

        elif preprocessing == "edge":
            # Edge extraction
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image

            # Apply the Canny edge detector
            edges = cv2.Canny(gray, 50, 150)
            return edges

        else:
            logging.warning(f"Unknown preprocessing type: {preprocessing}")
            return image

    except Exception as e:
        logging.error(f"Error while processing the image: {str(e)}")
        return image
