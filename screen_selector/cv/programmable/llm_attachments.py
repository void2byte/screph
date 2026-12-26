"""Short-lived, explicit image attachments for programmable CV VLM requests."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

import numpy as np
from PIL import Image

from llm.core.image_inputs import MAX_INPUT_IMAGES, MAX_INPUT_IMAGE_PIXELS


class AttachmentError(ValueError):
    pass


@dataclass
class ImageAttachments:
    paths: tuple[Path, ...]
    port_indexes: Mapping[str, int]

    def cleanup(self) -> None:
        for path in self.paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def create_image_attachments(inputs: Mapping[str, object], ports) -> ImageAttachments:
    """Encode only declared, supplied uint8 image/mask ports as temporary PNGs."""
    created: list[Path] = []
    indexes: dict[str, int] = {}
    try:
        for port in ports:
            key, kind = str(getattr(port, "key", "")), str(getattr(port, "kind", ""))
            if key not in inputs or kind not in {"image", "mask"}:
                continue
            if len(created) >= MAX_INPUT_IMAGES:
                raise AttachmentError("Too many image attachments")
            indexes[key] = len(created)
            created.append(_write_png(inputs[key], kind))
    except BaseException:
        ImageAttachments(tuple(created), MappingProxyType({})).cleanup()
        raise
    return ImageAttachments(tuple(created), MappingProxyType(indexes))


def _write_png(value: object, kind: str) -> Path:
    if not isinstance(value, np.ndarray) or value.dtype != np.uint8:
        raise AttachmentError(f"{kind} input must be a uint8 numpy array")
    if value.ndim < 2 or value.size == 0:
        raise AttachmentError(f"{kind} input must be a non-empty raster")
    height, width = int(value.shape[0]), int(value.shape[1])
    if height * width > MAX_INPUT_IMAGE_PIXELS:
        raise AttachmentError("Image attachment exceeds the pixel limit")
    if kind == "image":
        image = _image_from_bgr(value)
    else:
        image = _image_from_mask(value)
    handle = tempfile.NamedTemporaryFile(prefix="screph_cv_ai_request_", suffix=".png", delete=False)
    path = Path(handle.name)
    handle.close()
    try:
        image.save(path, format="PNG", optimize=False)
        if path.stat().st_size == 0:
            raise AttachmentError("Image attachment could not be encoded")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _image_from_bgr(value: np.ndarray) -> Image.Image:
    if value.ndim == 2:
        return Image.fromarray(value, mode="L")
    if value.ndim == 3 and value.shape[2] == 1:
        return Image.fromarray(value[:, :, 0], mode="L")
    if value.ndim != 3 or value.shape[2] not in {3, 4}:
        raise AttachmentError("Image input must be HW or HWC uint8 grayscale, BGR, or BGRA")
    if value.shape[2] == 3:
        return Image.fromarray(value[:, :, ::-1], mode="RGB")
    return Image.fromarray(value[:, :, [2, 1, 0, 3]], mode="RGBA")


def _image_from_mask(value: np.ndarray) -> Image.Image:
    if value.ndim == 3 and value.shape[2] == 1:
        value = value[:, :, 0]
    if value.ndim != 2:
        raise AttachmentError("Mask input must be HW uint8")
    return Image.fromarray(value, mode="L")


__all__ = ["AttachmentError", "ImageAttachments", "create_image_attachments"]
