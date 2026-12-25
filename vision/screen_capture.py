"""
Screph screen capture module.
Provides functionality for capturing images from the screen.
"""

import logging
import time
import os
import sys
from typing import Tuple, Optional, List, Dict, Any
from datetime import datetime

# Import libraries for working with images
try:
    import numpy as np
    from PIL import Image, ImageGrab
except ImportError:
    logging.error(
        "Failed to import the required libraries. Install pillow and numpy."
    )

logger = logging.getLogger("Screph.Vision.ScreenCapture")


def _desktop_monitors() -> list:
    from screph_capture.desktop_targets import enumerate_monitors

    monitors = enumerate_monitors()
    if not monitors:
        raise RuntimeError("no monitors are available")
    return monitors


def _bounds(rects) -> Tuple[int, int, int, int]:
    return (min(rect.left for rect in rects), min(rect.top for rect in rects),
            max(rect.left + rect.width for rect in rects),
            max(rect.top + rect.height for rect in rects))


def _contains(outer, inner) -> bool:
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and inner[2] <= outer[2] and inner[3] <= outer[3])


def _grab(region: Optional[Tuple[int, int, int, int]]):
    """The screen region and its bounds in physical pixels of the virtual desktop.

    On Windows a monitor to the left of the primary one or above it has negative
    coordinates, and a plain ``ImageGrab.grab`` returns black pixels for it. Elsewhere
    the frame is the root window, which starts at (0, 0).
    """
    if sys.platform != "win32":
        return ImageGrab.grab(bbox=region), region
    monitors = _desktop_monitors()
    if region is None:
        region = _bounds([monitor.rect for monitor in monitors])
    primary = [monitor.rect for monitor in monitors if monitor.primary]
    # Reading only the primary monitor is about twice as fast where it is enough.
    all_screens = not (primary and _contains(_bounds(primary), region))
    return ImageGrab.grab(bbox=region, all_screens=all_screens), region


class ScreenCapture:
    """Class for capturing images from the screen"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        Initialization of screen capture

        Args:
            config: Dictionary with the configuration
        """
        self.config = config or {}
        self.screenshot_dir = self.config.get("screenshot_dir", "screenshots")
        self.save_screenshots = self.config.get("save_screenshots", False)

        # Create the screenshot directory if it does not exist
        if self.save_screenshots and not os.path.exists(self.screenshot_dir):
            os.makedirs(self.screenshot_dir, exist_ok=True)
            logger.info(f"Created screenshot directory: {self.screenshot_dir}")

    def capture_screen(
        self, region: Tuple[int, int, int, int] = None
    ) -> Optional[Image.Image]:
        """
        Capturing an image from the screen

        Args:
            region: Capture area (left, top, right, bottom) or None for all monitors

        Returns:
            Image.Image: Captured image or None on error
        """
        return self._capture(region)[0]

    def _capture(self, region):
        """The image with the region it shows, or two None on error."""
        try:
            # Image capture
            screenshot, region = _grab(region)

            # Save the screenshot if this is enabled in settings
            if self.save_screenshots:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                region_str = "_".join(map(str, region)) if region else "full"
                filename = f"{timestamp}_{region_str}.png"
                filepath = os.path.join(self.screenshot_dir, filename)
                screenshot.save(filepath)
                logger.info(f"Screenshot saved: {filepath}")

            return screenshot, region

        except Exception as e:
            logger.error(f"Error capturing the screen: {str(e)}")
            return None, None

    def capture_screen_numpy(
        self, region: Tuple[int, int, int, int] = None
    ) -> Optional[np.ndarray]:
        """
        Capturing an image from the screen as a numpy array

        Args:
            region: Capture area (left, top, right, bottom) or None for all monitors

        Returns:
            np.ndarray: Captured image as a numpy array or None on error
        """
        screenshot = self.capture_screen(region)
        if screenshot:
            return np.array(screenshot)
        return None

    def capture_desktop_numpy(
        self,
    ) -> Tuple[Optional[np.ndarray], Optional[Tuple[int, int, int, int]]]:
        """
        Capturing all monitors together with the bounds of the frame

        Returns:
            The frame (None on error) and its (left, top, right, bottom) in screen pixels:
            add left and top to a frame point to get the screen point. The bounds are
            None where the frame starts at screen point (0, 0).
        """
        screenshot, region = self._capture(None)
        return (None if screenshot is None else np.array(screenshot)), region

    def capture_screen_region(
        self, x: int, y: int, width: int, height: int
    ) -> Optional[Image.Image]:
        """
        Capturing a screen area by coordinates and size

        Args:
            x: X coordinate of the top-left corner
            y: Y coordinate of the top-left corner
            width: Area width
            height: Area height

        Returns:
            Image.Image: Captured image or None on error
        """
        region = (x, y, x + width, y + height)
        return self.capture_screen(region)

    def capture_multiple_regions(
        self, regions: List[Tuple[int, int, int, int]]
    ) -> List[Optional[Image.Image]]:
        """
        Capturing several screen areas

        Args:
            regions: List of capture areas (left, top, right, bottom)

        Returns:
            List[Image.Image]: List of captured images
        """
        return [self.capture_screen(region) for region in regions]

    def close(self) -> None:
        """End the source lifecycle.

        Live PIL capture does not hold a permanent handle, so the operation
        is an idempotent no-op. Having the method lets the composition
        layer close live and recorded sources in the same way.
        """
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False


# Function for quickly creating a ScreenCapture instance
def create_screen_capture(config: Dict[str, Any] = None) -> ScreenCapture:
    """
    Creating a ScreenCapture instance

    Args:
        config: Dictionary with the configuration

    Returns:
        ScreenCapture: ScreenCapture instance
    """
    return ScreenCapture(config)
