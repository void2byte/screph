"""Deliver an explicitly selected ROS snapshot through the Capture owner."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ros_integration.frames import RosFrame


def _selector_window(main_window):
    if getattr(main_window, "_cleanup_started", False):
        raise ValueError("ros.capture_owner_closed")
    # A Selector caller already holds the owner; management UI obtains the
    # same owner through its configured provider / tray workspace command.
    if callable(getattr(main_window, "ensure_capture_ui", None)):
        return main_window
    provider = getattr(main_window, "active_element_selector_provider", None)
    selector = provider() if callable(provider) else None
    if selector is None:
        tray = getattr(main_window, "tray_app", None)
        open_workspace = getattr(tray, "show_selector_window", None)
        if not callable(open_workspace):
            raise ValueError("ros.capture_selector_unavailable")
        selector = open_workspace()
    if selector is None:
        raise ValueError("ros.capture_selector_unavailable")
    return selector


def deliver_frame(main_window, frame: RosFrame) -> bool:
    """Append one snapshot; an existing external source is never replaced.

    Invoke only for the explicit UI snapshot operation, on the GUI thread.
    ROS subscription callbacks do not call this adapter for every live frame.
    Busy / imported-source refusal is the ordinary Capture admission result.
    """
    import numpy as np
    from PySide6.QtGui import QImage, QPixmap
    from utils.qt_threading import is_qt_gui_thread

    if not is_qt_gui_thread():
        raise ValueError("ros.capture_gui_thread_required")
    try:
        pixels = frame.image
        if (not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8
                or pixels.ndim not in {2, 3}
                or (pixels.ndim == 3 and pixels.shape[2] != 3)
                or min(pixels.shape[:2]) <= 0 or pixels.nbytes > 32 * 1024 * 1024):
            raise ValueError("ros.capture_frame_invalid")
        pixels = np.ascontiguousarray(pixels)
        height, width = pixels.shape[:2]
        image_format = QImage.Format_Grayscale8 if pixels.ndim == 2 else QImage.Format_BGR888
        image = QImage(pixels.data, width, height, int(pixels.strides[0]), image_format).copy()
        if image.isNull():
            raise ValueError("ros.capture_frame_invalid")
        metadata = {
            "capture_provenance": "ros_integration",
            "capture_origin": {"x": 0, "y": 0},
            "device_pixel_ratio": 1.0,
            "live_source": {
                **deepcopy(frame.metadata),
                "source_type": "ros_image",
                "ros_header": deepcopy(frame.header),
            },
        }
        selector = _selector_window(main_window)
        ensure_capture_ui = getattr(selector, "ensure_capture_ui", None)
        if not callable(ensure_capture_ui):
            raise ValueError("ros.capture_selector_unavailable")
        ensure_capture_ui(show=False)
        capture = getattr(selector, "screen_capture_widget", None)
        if capture is None or not callable(getattr(capture, "add_captured_frame", None)):
            raise ValueError("ros.capture_unavailable")
        return capture.add_captured_frame(
            QPixmap.fromImage(image), metadata=metadata, replace_external=False,
        ) is True
    except ValueError as exc:
        if str(exc).startswith("ros.capture_"):
            raise
        raise ValueError("ros.capture_delivery_failed") from None
    except Exception:
        raise ValueError("ros.capture_delivery_failed") from None
