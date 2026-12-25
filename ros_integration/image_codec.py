# SPDX-License-Identifier: AGPL-3.0-only
"""Screph image adapters to copy into a generated external ROS 2 package.

No ROS or Screph imports. The caller supplies sensor_msgs.msg.Image as
image_type when encoding. Only explicit 8-bit image encodings are supported.
"""
from __future__ import annotations

from copy import deepcopy
from numbers import Integral

import numpy as np

DEFAULT_MAX_BYTES = 64 * 1024 * 1024
_CHANNELS = {"mono8": 1, "bgr8": 3, "rgb8": 3}


def _integer(value, name, minimum, maximum):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral):
        raise ValueError(f"{name} must be an integer")
    value = int(value)
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} is out of range")
    return value


def _budget(size, max_bytes):
    limit = _integer(max_bytes, "max_bytes", 1, 2**63 - 1)
    if size > limit:
        raise ValueError("Image exceeds max_bytes")


def _channels(encoding):
    if not isinstance(encoding, str) or encoding not in _CHANNELS:
        raise ValueError("Supported encodings are bgr8, rgb8 and mono8")
    return _CHANNELS[encoding]


def _validate_header(header):
    _integer(header.stamp.sec, "stamp.sec", -(2**31), 2**31 - 1)
    _integer(header.stamp.nanosec, "stamp.nanosec", 0, 999_999_999)
    if not isinstance(header.frame_id, str) or "\x00" in header.frame_id:
        raise ValueError("frame_id must be a string without NUL")


def decode_image(message, *, output_encoding="bgr8", max_bytes=DEFAULT_MAX_BYTES):
    """Decode an Image into an owned, C-contiguous uint8 array.

    Padding is discarded. Color-to-mono conversion requires an explicit CV
    operation and is rejected here; mono-to-color repeats the intensity.
    """
    channels = _channels(message.encoding)
    target_channels = _channels(output_encoding)
    height = _integer(message.height, "height", 1, 2**32 - 1)
    width = _integer(message.width, "width", 1, 2**32 - 1)
    step = _integer(message.step, "step", width * channels, 2**32 - 1)
    _integer(message.is_bigendian, "is_bigendian", 0, 1)
    _validate_header(message.header)
    _budget(step * height, max_bytes)
    _budget(width * height * target_channels, max_bytes)
    if channels == 3 and target_channels == 1:
        raise ValueError("Color-to-mono must be an explicit CV operation")
    try:
        buffer = memoryview(message.data)
    except TypeError as exc:
        raise ValueError("Image data must support the byte buffer protocol") from exc
    if buffer.itemsize != 1 or not buffer.c_contiguous:
        raise ValueError("Image data must be a contiguous one-byte buffer")
    if buffer.nbytes != step * height:
        raise ValueError("Image data length must equal step * height")
    rows = np.frombuffer(buffer, dtype=np.uint8).reshape(height, step)
    shape = (height, width) if channels == 1 else (height, width, channels)
    pixels = rows[:, :width * channels].reshape(shape)
    if channels == 1 and target_channels == 3:
        return np.repeat(pixels[:, :, None], 3, axis=2)
    if channels == 3 and message.encoding != output_encoding:
        pixels = pixels[:, :, ::-1]
    # ascontiguousarray alone can still alias an unpadded ROS message.
    return np.array(pixels, dtype=np.uint8, order="C", copy=True)


def encode_image(pixels, *, encoding, header, image_type, max_bytes=DEFAULT_MAX_BYTES):
    """Build a new Image with packed rows and an independent source header.

    Encoding describes the supplied pixels; this function never swaps channels,
    rescales, casts or interprets float/probability/depth values as a mask.
    """
    channels = _channels(encoding)
    if not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8:
        raise ValueError("Pixels must be a uint8 numpy array")
    if ((channels == 1 and pixels.ndim != 2)
            or (channels == 3 and (pixels.ndim != 3 or pixels.shape[2] != 3))):
        raise ValueError("Pixel shape does not match encoding")
    height = _integer(pixels.shape[0], "height", 1, 2**32 - 1)
    width = _integer(pixels.shape[1], "width", 1, 2**32 - 1)
    step = _integer(width * channels, "step", 1, 2**32 - 1)
    _budget(height * step, max_bytes)
    _validate_header(header)
    result = image_type()
    result.header = deepcopy(header)
    result.height = height
    result.width = width
    result.encoding = encoding
    result.is_bigendian = 0
    result.step = step
    result.data = pixels.tobytes(order="C")
    return result


def place_mask_in_source(mask, *, source_size, roi_xywh, max_bytes=DEFAULT_MAX_BYTES):
    """Place a uint8 ROI-local mask in source pixels without any resize.

    Zeros outside the ROI mean no selected result, not proof that those pixels
    were examined. The consumer must know the ROI if coverage matters.
    """
    if not isinstance(mask, np.ndarray) or mask.dtype != np.uint8 or mask.ndim != 2:
        raise ValueError("Mask must be a two-dimensional uint8 numpy array")
    if len(source_size) != 2 or len(roi_xywh) != 4:
        raise ValueError("Expected source_size=(width,height) and roi_xywh=(x,y,w,h)")
    width, height = (_integer(v, "source_size", 1, 2**32 - 1) for v in source_size)
    x, y = (_integer(v, "roi offset", 0, 2**32 - 1) for v in roi_xywh[:2])
    roi_w, roi_h = (_integer(v, "roi size", 1, 2**32 - 1) for v in roi_xywh[2:])
    if x + roi_w > width or y + roi_h > height:
        raise ValueError("ROI is outside the source image")
    if mask.shape != (roi_h, roi_w):
        raise ValueError("Mask shape differs from the exact ROI")
    _budget(width * height, max_bytes)
    result = np.zeros((height, width), dtype=np.uint8)
    result[y:y + roi_h, x:x + roi_w] = mask
    return result
