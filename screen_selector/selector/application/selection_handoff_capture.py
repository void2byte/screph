"""Freeze a newly created selection on the GUI boundary; encode in a worker.

The description may arrive much later. Neither navigation nor presentation
changes are allowed to choose new pixels for that pending selection.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import ceil, floor

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from ide_interaction.agent_handoff_v2.adapters import DeliveryResource
from screen_selector.selector.domain.geometry import GeometryV1, MAX_RASTER_PIXELS
from .canvas.presentations.pixel_source_resolver import CanvasPixelLayer

MAX_CROP_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class SelectionCapture:
    geometry: GeometryV1
    image: QImage | None
    source: dict
    roi: tuple[int, int, int, int] | None
    reason: str = ""


def capture_selection(main_window, element, *, max_pixels=MAX_RASTER_PIXELS) -> SelectionCapture:
    geometry = element.geometry_v1
    canvas = main_window.canvas_controller
    source_identity = dict(getattr(element, "properties", {}) or {})
    source = {
        "source_ref": str(source_identity.get("geometry_source_ref") or ""),
        "frame_ref": str(source_identity.get("geometry_source_frame_ref") or ""),
        "source_sha256": str(source_identity.get("geometry_source_sha256") or ""),
        "pixel_input": {},
    }
    try:
        resolver = getattr(canvas, "canvas_pixel_source_resolver", None)
        if resolver is not None:
            resolution = resolver.resolve(
                CanvasPixelLayer.MATERIAL,
                canvas_view=getattr(main_window, "active_canvas_view", None),
                require_canvas_mapping=True,
            )
            if not resolution.available:
                raise ValueError(resolution.error_message or resolution.error_code)
            image = resolution.source.image
            token = asdict(resolution.input_token)
            token["layer"] = str(token["layer"])
            source["pixel_input"] = token
            for key in ("source_ref", "frame_ref"):
                if source[key] and token[key] and source[key] != token[key]:
                    raise ValueError("Selection source differs from the active material")
                source[key] = source[key] or token[key]
        else:
            # Canvas without a presentation workspace still owns a canonical image.
            canonical = getattr(canvas, "image_source", None)
            image = canonical.image if canonical is not None else None
            if image is None:
                pixmap = getattr(canvas, "base_pixmap", None)
                image = pixmap.toImage() if pixmap is not None else None
        if image is None or image.isNull():
            raise ValueError("Selection source image is unavailable")
        bounds = geometry.bounds
        x, y = max(0, floor(bounds.left)), max(0, floor(bounds.top))
        right, bottom = min(image.width(), ceil(bounds.right)), min(image.height(), ceil(bounds.bottom))
        width, height = right - x, bottom - y
        if width <= 0 or height <= 0:
            raise ValueError("Selection is outside its source image")
        if width * height > min(MAX_RASTER_PIXELS, max_pixels):
            raise ValueError("Selection exceeds the bounded raster size")
        crop = image.copy(x, y, width, height).convertToFormat(QImage.Format.Format_RGBA8888)
        return SelectionCapture(geometry, crop, source, (x, y, width, height))
    except (ValueError, RuntimeError, TypeError) as exc:
        return SelectionCapture(geometry, None, source, None, str(exc)[:512])


def encode_selection(capture: SelectionCapture, element_id: str):
    metadata = {
        "policy": "inspect_when_needed", "availability": "not_available",
        "resource_id": None, "sha256_bytes": None, "size_bytes": None,
        "reason": capture.reason, "source": capture.source,
        "roi_window_px": list(capture.roi) if capture.roi else None,
        "mask_encoding": "alpha_geometry_v1",
    }
    if capture.image is None or capture.roi is None:
        return metadata, ()
    x, y, width, height = capture.roi
    rows = capture.geometry.rasterize(width, height, offset=(x, y))
    mask = np.frombuffer(b"".join(rows), dtype=np.uint8).reshape(height, width) * 255
    image = capture.image.copy()
    rgba = np.frombuffer(image.bits(), dtype=np.uint8).reshape(height, image.bytesPerLine())[:, :width * 4].reshape(height, width, 4)
    rgba[:, :, 3] = np.minimum(rgba[:, :, 3], mask)
    rgba[mask == 0, :3] = 0
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        if not image.save(buffer, "PNG"):
            raise ValueError("Cannot encode selection evidence")
        data = bytes(buffer.data())
    finally:
        buffer.close()
    if len(data) > MAX_CROP_BYTES:
        return {**metadata, "reason": "Selection PNG exceeds the evidence size limit"}, ()
    resource = DeliveryResource.from_bytes(
        data=data, semantic_role="selection_visual_evidence", media_type="image/png",
        entity_kind="gui_element", entity_id=element_id, original_name="selection.png",
        availability="on_demand", necessity="optional",
    )
    return {**metadata, "availability": "attached", "reason": "",
            "resource_id": resource.resource_id, "sha256_bytes": resource.sha256_bytes,
            "size_bytes": resource.size_bytes}, (resource,)
