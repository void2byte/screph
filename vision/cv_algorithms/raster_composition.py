"""Explicit composition of aligned rasters; source/coordinate checks live in CV."""
from __future__ import annotations

import math
import numpy as np

MASK_OPERATIONS = ("union", "intersection", "subtract", "xor")


def merge_rasters(rasters, *, kind: str) -> np.ndarray:
    """Reduce aligned branches without stacking full-size arrays or weighting by order."""
    if kind not in {"image", "mask"} or not rasters:
        raise ValueError("Expected one or more images or masks.")
    first = rasters[0]
    for raster in rasters:
        if not isinstance(raster, np.ndarray) or not raster.size or raster.dtype.kind not in "buif":
            raise ValueError("Expected a nonempty numeric raster.")
        if raster.shape != first.shape:
            raise ValueError("Raster dimensions and channels must match.")
        if raster.dtype.kind == "f" and not np.isfinite(raster).all():
            raise ValueError("Raster pixels must be finite.")
    dtype = np.result_type(*(raster.dtype for raster in rasters))
    if kind == "mask":
        result = first.astype(dtype, copy=True)
        for raster in rasters[1:]:
            np.maximum(result, raster, out=result)
        return result
    if len(rasters) == 1:
        return first.copy()
    result = first.astype(np.float64, copy=True)
    for raster in rasters[1:]:
        np.add(result, raster, out=result)
    result /= len(rasters)
    if dtype.kind in "bui":
        np.rint(result, out=result)
    if not np.isfinite(result).all():
        raise ValueError("Image mean produced non-finite pixels.")
    return result.astype(dtype, copy=False)


def combine_masks(mask_a, mask_b, operation="union"):
    if operation not in MASK_OPERATIONS:
        raise ValueError("Unknown mask operation.")
    for name, mask in (("A", mask_a), ("B", mask_b)):
        if not isinstance(mask, np.ndarray) or mask.ndim != 2 or not mask.size:
            raise ValueError(f"Mask {name} must be a nonempty two-dimensional array.")
        if mask.dtype.kind not in "buif" or not np.isfinite(mask).all():
            raise ValueError(f"Mask {name} must contain finite numeric or boolean pixels.")
    if mask_a.shape != mask_b.shape:
        raise ValueError("Mask A and B sizes must match; align them before this operation.")
    a, b = mask_a > 0, mask_b > 0
    if operation == "union":
        result = a | b
    elif operation == "intersection":
        result = a & b
    elif operation == "subtract":
        result = a & ~b
    else:
        result = a ^ b
    return result.astype(np.uint8) * 255


def validate_blend_percent(percent):
    try:
        valid = type(percent) in (int, float) and math.isfinite(percent) and 0 <= percent <= 100
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("Image B contribution must be a finite percentage from 0 to 100.")


def blend_images(image_a, image_b, percent_b=50.0):
    validate_blend_percent(percent_b)
    for name, image in (("A", image_a), ("B", image_b)):
        if (not isinstance(image, np.ndarray) or not image.size
                or image.ndim not in (2, 3) or (image.ndim == 3 and image.shape[2] not in (1, 3, 4))):
            raise ValueError(f"Image {name} must be a nonempty gray, RGB/BGR or RGBA/BGRA raster.")
        if image.dtype not in (np.uint8, np.uint16, np.float32, np.float64) or not np.isfinite(image).all():
            raise ValueError(f"Image {name} requires finite uint8, uint16, float32 or float64 pixels.")
    if image_a.shape != image_b.shape or image_a.dtype != image_b.dtype:
        raise ValueError("Image A and B sizes, channels and pixel types must match.")
    if percent_b == 0:
        return image_a.copy()
    if percent_b == 100:
        return image_b.copy()
    weight = percent_b / 100.0
    with np.errstate(over="ignore", invalid="ignore"):
        result = image_a.astype(np.float64) * (1.0 - weight) + image_b.astype(np.float64) * weight
        if image_a.dtype.kind == "u":
            result = np.clip(np.rint(result), 0, np.iinfo(image_a.dtype).max)
        result = result.astype(image_a.dtype)
    if not np.isfinite(result).all():
        raise ValueError("Image blend produced non-finite pixels.")
    return result
