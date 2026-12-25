"""
Screph image processing module.
Provides functionality for processing and analyzing images.
"""

import logging
import os
from typing import Tuple, Optional, List, Dict, Any, Union
import math

# Import libraries for working with images
try:
    import numpy as np
    from PIL import Image, ImageFilter, ImageEnhance, ImageOps
    import cv2
except ImportError:
    logging.error(
        "Failed to import the required libraries. Install pillow, numpy and opencv-python."
    )

logger = logging.getLogger("Screph.Vision.ImageProcessing")


class ImageProcessor:
    """Class for processing images"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        Initialization of the image processor

        Args:
            config: Dictionary with the configuration
        """
        self.config = config or {}

    def convert_to_grayscale(
        self, image: Union[Image.Image, np.ndarray]
    ) -> Union[Image.Image, np.ndarray]:
        """
        Converting an image to grayscale

        Args:
            image: Source image

        Returns:
            Union[Image.Image, np.ndarray]: Grayscale image
        """
        if isinstance(image, np.ndarray):
            return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            return image.convert("L")

    def apply_threshold(
        self, image: Union[Image.Image, np.ndarray], threshold: int = 128
    ) -> Union[Image.Image, np.ndarray]:
        """
        Applying a threshold to an image

        Args:
            image: Source image
            threshold: Threshold value (0-255)

        Returns:
            Union[Image.Image, np.ndarray]: Binary image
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
        Applying blur to an image

        Args:
            image: Source image
            radius: Blur radius

        Returns:
            Union[Image.Image, np.ndarray]: Blurred image
        """
        if isinstance(image, np.ndarray):
            return cv2.GaussianBlur(image, (radius * 2 + 1, radius * 2 + 1), 0)
        else:
            return image.filter(ImageFilter.GaussianBlur(radius))

    def adjust_brightness(
        self, image: Union[Image.Image, np.ndarray], factor: float = 1.5
    ) -> Union[Image.Image, np.ndarray]:
        """
        Adjusting image brightness

        Args:
            image: Source image
            factor: Brightness factor (>1 - brighter, <1 - darker)

        Returns:
            Union[Image.Image, np.ndarray]: Image with changed brightness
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
        Adjusting image contrast

        Args:
            image: Source image
            factor: Contrast factor (>1 - more, <1 - less)

        Returns:
            Union[Image.Image, np.ndarray]: Image with changed contrast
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
        Finding edges in an image

        Args:
            image: Source image

        Returns:
            Union[Image.Image, np.ndarray]: Image with highlighted edges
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
        Resizing an image

        Args:
            image: Source image
            width: New width
            height: New height

        Returns:
            Union[Image.Image, np.ndarray]: Resized image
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
        Cropping an image

        Args:
            image: Source image
            left: X coordinate of the top-left corner
            top: Y coordinate of the top-left corner
            right: X coordinate of the bottom-right corner
            bottom: Y coordinate of the bottom-right corner

        Returns:
            Union[Image.Image, np.ndarray]: Cropped image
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
        Comparing two images

        Args:
            image1: First image
            image2: Second image

        Returns:
            float: Similarity score (0-1, where 1 is a complete match)
        """
        # Convert the images to numpy arrays if they are not already
        if not isinstance(image1, np.ndarray):
            image1 = np.array(image1)
        if not isinstance(image2, np.ndarray):
            image2 = np.array(image2)

        # Bring the images to the same size
        if image1.shape != image2.shape:
            image2 = cv2.resize(image2, (image1.shape[1], image1.shape[0]))

        # Convert to grayscale
        if len(image1.shape) > 2:
            image1 = cv2.cvtColor(image1, cv2.COLOR_BGR2GRAY)
        if len(image2.shape) > 2:
            image2 = cv2.cvtColor(image2, cv2.COLOR_BGR2GRAY)

        # Compute the mean squared error
        # For byte frames OpenCV sums the squares without two float64 copies.
        if image1.dtype == image2.dtype == np.uint8:
            err = cv2.norm(image1, image2, cv2.NORM_L2SQR)
        else:
            # Other types, including mixed ones, are compared in float64.
            err = np.sum((image1.astype(float) - image2.astype(float)) ** 2)
        err /= float(image1.shape[0] * image1.shape[1])

        # Convert to a similarity score (0-1)
        similarity = 1 - (err / 255**2)

        return max(0, min(1, similarity))


# Function for quickly creating an ImageProcessor instance
def create_image_processor(config: Dict[str, Any] = None) -> ImageProcessor:
    """
    Creating an ImageProcessor instance

    Args:
        config: Dictionary with the configuration

    Returns:
        ImageProcessor: ImageProcessor instance
    """
    return ImageProcessor(config)
