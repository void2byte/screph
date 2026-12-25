"""
Screph object recognition module.
Provides functionality for recognizing objects on the screen.
"""

import logging
import os
import tempfile
import time
from dataclasses import dataclass
from typing import Tuple, Optional, List, Dict, Any, Union
import json
from screph_process.messages import translate

# Import libraries for working with images
try:
    import numpy as np
    from PIL import Image
    import cv2
except ImportError:
    logging.error(
        "Failed to import the required libraries. Install pillow, numpy and opencv-python."
    )

from vision.screen_capture import ScreenCapture
from vision.image_processing import ImageProcessor

logger = logging.getLogger("Screph.Vision.Recognition")
_TEMPLATE_TEMP_PREFIX = ".screph-template-"


def _template_scores(source_img, template_img, template_mask):
    """Match scores of the plain or masked template.

    A masked position with no image energy under the mask is no match. There OpenCV
    returns NaN or an infinity, and ``minMaxLoc`` would report the infinity as the
    best match.
    """
    if template_mask is None:
        return cv2.matchTemplate(source_img, template_img, cv2.TM_CCOEFF_NORMED)
    from vision.cv_algorithms.gui_features import defined_template_scores

    result = cv2.matchTemplate(source_img, template_img, cv2.TM_CCOEFF_NORMED, mask=template_mask)
    return defined_template_scores(result)[0]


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


def _validate_template_alpha(image: np.ndarray) -> None:
    """Reject only a non-empty four-channel image with zero alpha."""
    if (image.ndim == 3 and image.shape[2] == 4 and image.size > 0
            and not np.any(image[:, :, 3])):
        raise ValueError(translate(
            "VisionMessages",
            "Полностью прозрачный шаблон: alpha-канал содержит только нули",
        ))


@dataclass(frozen=True, slots=True)
class TemplateMatch:
    """Immutable result of one template lookup over one prepared frame."""

    bbox: Tuple[int, int, int, int]
    confidence: float
    threshold: float


class TemplateRecognizer:
    """Class for recognizing objects on the screen by template"""

    def __init__(
        self,
        config: Dict[str, Any] = None,
        *,
        screen_capture: Any = None,
    ):
        """
        Initialization of the template recognizer

        Args:
            config: Dictionary with the configuration
            screen_capture: Optional external frame source. If it is passed,
                the recognizer does not create a hidden live capture and does not
                own the source lifecycle.
        """
        self.config = config or {}
        self.templates_dir = self.config.get("templates_dir", "templates")
        self.threshold = self.config.get("threshold", 0.8)
        self._owns_screen_capture = screen_capture is None
        self.screen_capture = (
            ScreenCapture(self.config.get("screen_capture_config"))
            if screen_capture is None
            else screen_capture
        )
        self._closed = False
        self.image_processor = ImageProcessor(self.config.get("image_processor_config"))

        # Load the templates
        self.templates: Dict[str, Dict[str, Any]] = {}
        self._reported_flat: set[str] = set()
        if bool(self.config.get("autoload_templates", True)):
            self.load_templates()

    def close(self) -> None:
        """Release only the capture source that was created internally."""
        if self._closed:
            return
        self._closed = True
        if not self._owns_screen_capture:
            return
        close = getattr(self.screen_capture, "close", None)
        if callable(close):
            close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("TemplateRecognizer is already closed")

    def _has_contrast(self, name: str, template: np.ndarray, mask: Optional[np.ndarray]) -> bool:
        """Whether the template can be told apart; the reason is reported once per template."""
        from vision.cv_algorithms.gui_features import template_has_contrast

        if template_has_contrast(template, mask):
            return True
        if name not in self._reported_flat:
            self._reported_flat.add(name)
            logger.error(f"Template {name} has one colour and matches nothing")
            _am_print_error(
                translate(
                    "VisionMessages",
                    "Шаблон {name} одноцветный, найти его на экране нельзя. Выделите "
                    "область с рисунком или текстом",
                ).format(name=name)
            )
        return False

    def _capture(
        self, region: Optional[Tuple[int, int, int, int]]
    ) -> Tuple[Optional[np.ndarray], Optional[Tuple[int, int, int, int]]]:
        """A frame and the screen region it shows; without a region, all monitors."""
        capture_desktop = getattr(self.screen_capture, "capture_desktop_numpy", None)
        if region is None and callable(capture_desktop):
            return capture_desktop()
        return self.screen_capture.capture_screen_numpy(region), region

    def load_templates(self) -> None:
        """Loading templates from a directory"""
        if not os.path.exists(self.templates_dir):
            os.makedirs(self.templates_dir, exist_ok=True)
            logger.info(f"Created template directory: {self.templates_dir}")
            return

        # Temporary images may belong to an active write or be left over
        # after a failure. We do not load them or delete them on behalf of another owner.
        for filename in os.listdir(self.templates_dir):
            if filename.startswith(_TEMPLATE_TEMP_PREFIX):
                continue
            if filename.endswith((".png", ".jpg", ".jpeg", ".bmp")):
                template_name = os.path.splitext(filename)[0]
                template_path = os.path.join(self.templates_dir, filename)

                # Load the template image
                try:
                    # Use IMREAD_UNCHANGED to keep the original number of channels (e.g. for b/w masks)
                    template_image = cv2.imread(template_path, cv2.IMREAD_UNCHANGED)
                    if template_image is None:
                        logger.error(f"Failed to load template: {template_path}")
                        continue

                    _validate_template_alpha(template_image)

                    # Channel handling for template_gray and normalization of template_image
                    template_gray = None
                    template_mask = None

                    if len(template_image.shape) == 2:
                        # Grayscale / Binary
                        template_gray = template_image.copy()
                        # Leave template_image as is (2D), our find_template logic will handle it
                    elif len(template_image.shape) == 3:
                        if template_image.shape[2] == 4:
                            template_mask = (
                                (template_image[:, :, 3] > 0).astype(np.uint8)
                            ) * 255
                            if template_mask.min() == template_mask.max():
                                template_mask = None
                            # BGRA - convert to BGR for the main one and to Gray for gray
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
                            # Unknown format, try converting as BGR
                            template_gray = cv2.cvtColor(
                                template_image, cv2.COLOR_BGR2GRAY
                            )

                    if template_gray is None:
                        # Fallback
                        template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)

                    # Save the template
                    self.templates[template_name] = {
                        "image": template_image,
                        "gray": template_gray,
                        "mask": template_mask,
                        "path": template_path,
                        "width": template_gray.shape[1],
                        "height": template_gray.shape[0],
                    }

                    logger.info(
                        f"Template loaded: {template_name} ({template_gray.shape[1]}x{template_gray.shape[0]})"
                    )

                except Exception as e:
                    logger.error(
                        f"Error loading template {template_path}: {str(e)}"
                    )

        logger.info(f"Templates loaded: {len(self.templates)}")

    def add_template(
        self, name: str, image: Union[str, Image.Image, np.ndarray]
    ) -> bool:
        """
        Adding a new template

        Args:
            name: Template name
            image: Template image (file path, PIL.Image or numpy.ndarray)

        Returns:
            bool: True if the template was added successfully, otherwise False
        """
        temporary_path = None
        try:
            # If a file path was passed
            if isinstance(image, str):
                if not os.path.exists(image):
                    logger.error(f"Template file not found: {image}")
                    return False

                # Use IMREAD_UNCHANGED to support transparency/black-and-white
                template_image = cv2.imread(image, cv2.IMREAD_UNCHANGED)
                if template_image is None:
                    logger.error(f"Failed to load template: {image}")
                    return False

                # Use the original image when saving
                template_path = os.path.join(
                    self.templates_dir, f"{name}{os.path.splitext(image)[1]}"
                )

            # If a PIL.Image was passed
            elif isinstance(image, Image.Image):
                template_image = np.array(image)
                # PIL RGB -> OpenCV BGR (or Gray if 'L')
                if image.mode == "RGB":
                    template_image = cv2.cvtColor(template_image, cv2.COLOR_RGB2BGR)
                elif image.mode == "RGBA":
                    # Convert to BGRA
                    template_image = cv2.cvtColor(template_image, cv2.COLOR_RGBA2BGRA)
                elif image.mode == "L":
                    # Grayscale, leave as is (2D array)
                    pass

                template_path = os.path.join(self.templates_dir, f"{name}.png")

            # If a numpy.ndarray was passed
            elif isinstance(image, np.ndarray):
                template_image = image.copy()

                template_path = os.path.join(self.templates_dir, f"{name}.png")

            else:
                logger.error(f"Unsupported image type: {type(image)}")
                return False

            # Checks and preparation are completed before any file is written.
            if os.path.basename(template_path).startswith(_TEMPLATE_TEMP_PREFIX):
                raise ValueError(
                    translate(
                        "VisionMessages",
                        "Префикс {template_temp_prefix} зарезервирован для временных "
                        "шаблонов",
                    ).format(template_temp_prefix=_TEMPLATE_TEMP_PREFIX)
                )
            if template_image.size == 0:
                raise ValueError(translate("VisionMessages", "Изображение шаблона пустое"))
            _validate_template_alpha(template_image)
            image_to_write = template_image

            # Channel handling (same as in load_templates)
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

            prepared_template = {
                "image": template_image,
                "gray": template_gray,
                "mask": template_mask,
                "path": template_path,
                "width": template_gray.shape[1],
                "height": template_gray.shape[0],
            }

            os.makedirs(self.templates_dir, exist_ok=True)
            # The same directory is needed for atomic replace; the suffix selects the encoder.
            descriptor, temporary_path = tempfile.mkstemp(
                prefix=_TEMPLATE_TEMP_PREFIX,
                suffix=os.path.splitext(template_path)[1],
                dir=os.path.dirname(os.path.abspath(template_path)),
            )
            # OpenCV must open the file itself, including on Windows.
            os.close(descriptor)
            if not cv2.imwrite(temporary_path, image_to_write):
                raise OSError(translate(
                    "VisionMessages",
                    "Не удалось записать шаблон: {template_path}",
                ).format(template_path=template_path))
            if os.path.getsize(temporary_path) == 0:
                raise OSError(translate(
                    "VisionMessages",
                    "Записан пустой файл шаблона: {template_path}",
                ).format(template_path=template_path))

            os.replace(temporary_path, template_path)
            temporary_path = None
            # Do not touch the old file or the in-memory entry until publication succeeds.
            self.templates[name] = prepared_template
            self._reported_flat.discard(name)

            logger.info(
                f"Template added: {name} ({template_gray.shape[1]}x{template_gray.shape[0]})"
            )
            return True

        except Exception as e:
            logger.error(f"Error adding template {name}: {str(e)}")
            return False
        finally:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except FileNotFoundError:
                    pass
                except OSError as cleanup_error:
                    logger.warning(
                        "Failed to delete temporary template file %s: %s",
                        temporary_path,
                        cleanup_error,
                    )

    def find_template(
        self,
        template_name: str,
        region: Tuple[int, int, int, int] = None,
        threshold: float = None,
    ) -> Optional[Tuple[int, int, int, int]]:
        """
        Searching the screen for a template

        Args:
            template_name: Template name
            region: Search area (left, top, right, bottom) or None for the full screen
            threshold: Similarity threshold (0-1) or None to use the default value

        Returns:
            Optional[Tuple[int, int, int, int]]: Coordinates of the found template (left, top, right, bottom) or None if the template is not found
        """
        match = self.find_template_match(
            template_name,
            region=region,
            threshold=threshold,
        )
        return None if match is None else match.bbox

    def find_template_match(
        self,
        template_name: str,
        region: Tuple[int, int, int, int] = None,
        threshold: float = None,
    ) -> Optional[TemplateMatch]:
        """Capture one frame and return both bbox and measured confidence."""

        self._ensure_open()
        if template_name not in self.templates:
            logger.error(f"Template not found: {template_name}")
            _am_print_error(translate(
                "VisionMessages",
                "Шаблон не найден: {template_name}",
            ).format(template_name=template_name))
            return None

        screenshot, region = self._capture(region)
        return self.find_template_match_in_image(
            template_name,
            screenshot,
            region=region,
            threshold=threshold,
        )

    def find_template_in_image(
        self,
        template_name: str,
        screenshot: Optional[np.ndarray],
        *,
        region: Tuple[int, int, int, int] = None,
        threshold: float = None,
    ) -> Optional[Tuple[int, int, int, int]]:
        """Find a template in an already captured RGB frame without a new capture."""
        match = self.find_template_match_in_image(
            template_name,
            screenshot,
            region=region,
            threshold=threshold,
        )
        return None if match is None else match.bbox

    def find_template_match_in_image(
        self,
        template_name: str,
        screenshot: Optional[np.ndarray],
        *,
        region: Tuple[int, int, int, int] = None,
        threshold: float = None,
    ) -> Optional[TemplateMatch]:
        """Return a measured match over a prepared RGB frame."""

        self._ensure_open()
        if template_name not in self.templates:
            logger.error(f"Template not found: {template_name}")
            _am_print_error(translate(
                "VisionMessages",
                "Шаблон не найден: {template_name}",
            ).format(template_name=template_name))
            return None
        if screenshot is None:
            logger.error("Failed to capture the screen image")
            _am_print_error(translate("VisionMessages", "Не удалось захватить изображение экрана"))
            return None
        if getattr(screenshot, "size", 0) == 0:
            logger.error("Received an empty screenshot")
            _am_print_error(translate("VisionMessages", "Получен пустой скриншот"))
            return None

        if len(screenshot.shape) == 3:
            if screenshot.shape[2] == 3:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
            elif screenshot.shape[2] == 4:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGBA2BGR)

        threshold = self.threshold if threshold is None else threshold
        effective_threshold = float(threshold)
        template = self.templates[template_name]

        # Determine the comparison mode by the number of channels in the template
        # If the template is in color (3 channels), compare in color
        # If the template is black-and-white (2 dimensions or 1 channel), compare in black-and-white
        template_img = template["image"]
        if template_img is None or getattr(template_img, "size", 0) == 0:
            logger.error(f"Empty template: {template_name}")
            _am_print_error(translate(
                "VisionMessages",
                "Пустой шаблон: {template_name}",
            ).format(template_name=template_name))
            return None
        use_color = False

        if len(template_img.shape) == 3 and template_img.shape[2] >= 3:
            use_color = True

        if use_color:
            # Use color images
            source_img = screenshot
            # Make sure the screenshot is in color too (although it is usually BGR)
            if len(source_img.shape) == 2:
                source_img = cv2.cvtColor(source_img, cv2.COLOR_GRAY2BGR)
        else:
            # Convert to grayscale
            if len(screenshot.shape) == 3:
                source_img = cv2.cvtColor(screenshot, cv2.COLOR_BGR2GRAY)
            else:
                source_img = screenshot
            template_img = template["gray"]

        # Search for the template in the image
        template_mask = template.get("mask")
        if not self._has_contrast(template_name, template_img, template_mask):
            return None
        result = _template_scores(source_img, template_img, template_mask)
        min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result)

        # If the similarity is above the threshold, consider the template found
        if max_val >= effective_threshold:
            # Compute the coordinates of the found template
            left, top = max_loc
            right = left + template["width"]
            bottom = top + template["height"]

            # If a search region was specified, adjust the coordinates
            if region:
                left += region[0]
                top += region[1]
                right += region[0]
                bottom += region[1]

            logger.info(
                f"Template {template_name} found: ({left}, {top}, {right}, {bottom}) with confidence {max_val:.2f}"
            )
            return TemplateMatch(
                bbox=(left, top, right, bottom),
                confidence=float(max_val),
                threshold=effective_threshold,
            )

        logger.info(
            f"Template {template_name} not found (maximum similarity: {max_val:.2f})"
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
        Searching the screen for all occurrences of a template

        Args:
            template_name: Template name
            region: Search area (left, top, right, bottom) or None for the full screen
            threshold: Similarity threshold (0-1) or None to use the default value
            max_results: Maximum number of results

        Returns:
            List[Tuple[int, int, int, int]]: List of coordinates of the found templates (left, top, right, bottom)
        """
        self._ensure_open()
        if template_name not in self.templates:
            logger.error(f"Template not found: {template_name}")
            _am_print_error(translate(
                "VisionMessages",
                "Шаблон не найден: {template_name}",
            ).format(template_name=template_name))
            return []

        screenshot, region = self._capture(region)
        return self.find_all_templates_in_image(
            template_name,
            screenshot,
            region=region,
            threshold=threshold,
            max_results=max_results,
        )

    def find_all_templates_in_image(
        self,
        template_name: str,
        screenshot: Optional[np.ndarray],
        *,
        region: Tuple[int, int, int, int] = None,
        threshold: float = None,
        max_results: int = 10,
    ) -> List[Tuple[int, int, int, int]]:
        """Find all templates in an already captured RGB frame."""
        self._ensure_open()
        if template_name not in self.templates:
            logger.error(f"Template not found: {template_name}")
            _am_print_error(translate(
                "VisionMessages",
                "Шаблон не найден: {template_name}",
            ).format(template_name=template_name))
            return []
        if screenshot is None:
            logger.error("Failed to capture the screen image")
            _am_print_error(translate("VisionMessages", "Не удалось захватить изображение экрана"))
            return []
        if getattr(screenshot, "size", 0) == 0:
            logger.error("Received an empty screenshot")
            _am_print_error(translate("VisionMessages", "Получен пустой скриншот"))
            return []

        if len(screenshot.shape) == 3:
            if screenshot.shape[2] == 3:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR)
            elif screenshot.shape[2] == 4:
                screenshot = cv2.cvtColor(screenshot, cv2.COLOR_RGBA2BGR)

        threshold = self.threshold if threshold is None else threshold
        template = self.templates[template_name]

        # Determine the comparison mode by the number of channels in the template
        template_img = template["image"]
        use_color = False

        if len(template_img.shape) == 3 and template_img.shape[2] >= 3:
            use_color = True

        if use_color:
            source_img = screenshot
            # Make sure the screenshot is in color too
            if len(source_img.shape) == 2:
                source_img = cv2.cvtColor(source_img, cv2.COLOR_GRAY2BGR)
        else:
            # Convert to grayscale
            if len(screenshot.shape) == 3:
                source_img = cv2.cvtColor(screenshot, cv2.COLOR_BGR2GRAY)
            else:
                source_img = screenshot
            template_img = template["gray"]

        # Search for the template in the image
        template_mask = template.get("mask")
        if not self._has_contrast(template_name, template_img, template_mask):
            return []
        result = _template_scores(source_img, template_img, template_mask)

        result_copy = result.copy()
        result_rectangles: List[Tuple[int, int, int, int]] = []
        template_width = int(template["width"])
        template_height = int(template["height"])
        offset_x = region[0] if region else 0
        offset_y = region[1] if region else 0

        for _ in range(max(0, int(max_results))):
            _, max_val, _, max_loc = cv2.minMaxLoc(result_copy)
            if max_val < threshold:
                break
            left, top = max_loc
            result_rectangles.append(
                (
                    offset_x + left,
                    offset_y + top,
                    offset_x + left + template_width,
                    offset_y + top + template_height,
                )
            )

            suppress_left = max(0, left - template_width + 1)
            suppress_top = max(0, top - template_height + 1)
            suppress_right = min(result_copy.shape[1], left + template_width)
            suppress_bottom = min(result_copy.shape[0], top + template_height)
            result_copy[
                suppress_top:suppress_bottom,
                suppress_left:suppress_right,
            ] = -1.0

        logger.info(
            f"Found {len(result_rectangles)} occurrences of template {template_name}"
        )
        return result_rectangles


class ColorRecognizer:
    """Class for recognizing objects on the screen by color"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        Initialization of the color recognizer

        Args:
            config: Dictionary with the configuration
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
        Searching the screen for pixels of a given color

        Args:
            color: Color in RGB format (r, g, b)
            tolerance: Allowed deviation (0-255)
            region: Search area (left, top, right, bottom) or None for the full screen

        Returns:
            List[Tuple[int, int]]: List of coordinates of the found pixels (x, y)
        """
        # Capture the screen image
        if region is None:
            screenshot, region = self.screen_capture.capture_desktop_numpy()
        else:
            screenshot = self.screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            logger.error("Failed to capture the screen image")
            return []

        # Convert the color from RGB to BGR (OpenCV uses BGR)
        color_bgr = (color[2], color[1], color[0])

        # Create masks for each channel
        lower_bound = np.array([max(0, c - tolerance) for c in color_bgr])
        upper_bound = np.array([min(255, c + tolerance) for c in color_bgr])

        # Find pixels in the given color range
        mask = cv2.inRange(screenshot, lower_bound, upper_bound)

        # Find the pixel coordinates
        coordinates = np.column_stack(np.where(mask.transpose() > 0))

        # If a search region was specified, adjust the coordinates
        if region:
            coordinates[:, 0] += region[0]
            coordinates[:, 1] += region[1]

        # Convert to a list of tuples
        result_coordinates = [(int(x), int(y)) for x, y in coordinates]

        logger.info(
            f"Found {len(result_coordinates)} pixels of color {color} with tolerance {tolerance}"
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
        Searching the screen for areas of a given color

        Args:
            color: Color in RGB format (r, g, b)
            tolerance: Allowed deviation (0-255)
            region: Search area (left, top, right, bottom) or None for the full screen
            min_area: Minimum area of a region in pixels

        Returns:
            List[Tuple[int, int, int, int]]: List of coordinates of the found areas (left, top, right, bottom)
        """
        # Capture the screen image
        if region is None:
            screenshot, region = self.screen_capture.capture_desktop_numpy()
        else:
            screenshot = self.screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            logger.error("Failed to capture the screen image")
            return []

        # Convert the color from RGB to BGR (OpenCV uses BGR)
        color_bgr = (color[2], color[1], color[0])

        # Create masks for each channel
        lower_bound = np.array([max(0, c - tolerance) for c in color_bgr])
        upper_bound = np.array([min(255, c + tolerance) for c in color_bgr])

        # Find pixels in the given color range
        mask = cv2.inRange(screenshot, lower_bound, upper_bound)

        # Find the area contours
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # Filter contours by area
        result_regions = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area >= min_area:
                x, y, w, h = cv2.boundingRect(contour)

                # If a search region was specified, adjust the coordinates
                if region:
                    x += region[0]
                    y += region[1]

                result_regions.append((x, y, x + w, y + h))

        logger.info(
            f"Found {len(result_regions)} areas of color {color} with tolerance {tolerance}"
        )
        return result_regions


# Functions for quickly creating recognizer instances
def create_template_recognizer(config: Dict[str, Any] = None) -> TemplateRecognizer:
    """
    Creating a TemplateRecognizer instance

    Args:
        config: Dictionary with the configuration

    Returns:
        TemplateRecognizer: TemplateRecognizer instance
    """
    return TemplateRecognizer(config)


def create_color_recognizer(config: Dict[str, Any] = None) -> ColorRecognizer:
    """
    Creating a ColorRecognizer instance

    Args:
        config: Dictionary with the configuration

    Returns:
        ColorRecognizer: ColorRecognizer instance
    """
    return ColorRecognizer(config)
