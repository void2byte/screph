"""
Protocols (interfaces) for automation_runtime.

Defines Protocol types for type annotations and component interchangeability.
"""

from typing import Any, Protocol, Optional, Tuple, runtime_checkable

import numpy as np
from PIL import Image

BBox = Tuple[int, int, int, int]


@runtime_checkable
class TemplateMatchProtocol(Protocol):
    """Measured result returned by one template lookup."""

    bbox: BBox
    confidence: float
    threshold: float


@runtime_checkable
class ScreenCaptureProtocol(Protocol):
    """
    Protocol for screen capture objects.

    Supported both by the real ScreenCapture and by RecordedScreenCapture,
    which makes it possible to use them interchangeably.
    """

    def capture_screen_numpy(
        self, region: Optional[BBox] = None
    ) -> Optional[np.ndarray]:
        """Captures the screen/frame as a numpy array (RGB)."""
        ...

    def capture_screen(self, region: Optional[BBox] = None) -> Optional[Image.Image]:
        """Captures the screen/frame as a PIL Image."""
        ...

    def close(self) -> None:
        """Idempotently signal capture/pacing to stop and release resources.

        Session cancellation may call this concurrently with
        ``capture_screen_numpy``. Sources that can block or pace must use the
        signal to return cooperatively.
        """
        ...


@runtime_checkable
class TemplateRecognizerProtocol(Protocol):
    """Protocol for the template recognizer."""

    def find_template(
        self,
        template_name: str,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
    ) -> Optional[BBox]:
        """Searches for a template on a screenshot."""
        ...

    def find_template_in_image(
        self,
        template_name: str,
        screenshot: np.ndarray,
        *,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
    ) -> Optional[BBox]:
        """Searches for a template in a prepared frame without a new capture."""
        ...

    def find_template_match_in_image(
        self,
        template_name: str,
        screenshot: np.ndarray,
        *,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
    ) -> Optional[TemplateMatchProtocol]:
        """Returns bbox and the measured confidence for the prepared frame."""
        ...

    def find_all_templates_in_image(
        self,
        template_name: str,
        screenshot: np.ndarray,
        *,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
        max_results: int = 10,
    ) -> list[BBox]:
        """Searches for all templates in a prepared frame."""
        ...

    def add_template(self, name: str, image: Any) -> bool:
        """Adds a template from a representation the recognizer supports."""
        ...

    def close(self) -> None:
        """Releases the internal source if the recognizer owns it."""
        ...


@runtime_checkable
class TextRecognizerProtocol(Protocol):
    """Protocol for the text recognizer (OCR)."""

    def is_available(self) -> bool:
        """Checks whether OCR is available."""
        ...

    def get_data(
        self,
        image: np.ndarray,
        lang: Optional[str] = None,
    ) -> dict:
        """Recognizes text in an image."""
        ...


@runtime_checkable
class InputEmulatorProtocol(Protocol):
    """Protocol for the input emulator."""

    def click(self, x: int, y: int, button: str = "left") -> None:
        """Clicks at coordinates."""
        ...

    def move_to(self, x: int, y: int, *, avoid=None) -> None:
        """Move the cursor with optional desktop obstacles."""
        ...

    def type_text(self, text: str) -> None:
        """Types text."""
        ...

    def press_key(self, key: str) -> None:
        """Presses a key."""
        ...
