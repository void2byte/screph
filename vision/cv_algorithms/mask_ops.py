"""
Common CV utilities — a single place for functions used
both in methods and in the pipeline engine.

None of the functions here depend on Qt or panel — they work only with numpy.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import cv2
import numpy as np


def odd_kernel_size(v: int) -> int:
    """Guarantees an odd kernel size ≥1."""
    k = max(1, int(v))
    return k + 1 if k % 2 == 0 else k


def ensure_mask_uint8(mask: Any) -> Optional[np.ndarray]:
    """Converts a mask to uint8 2D."""
    if mask is None:
        return None
    if not isinstance(mask, np.ndarray):
        try:
            mask = np.asarray(mask)
        except Exception:
            return None
    if mask.dtype != np.uint8:
        try:
            mask = mask.astype(np.uint8, copy=False)
        except Exception:
            mask = mask.astype(np.uint8)
    if mask.ndim == 3:
        try:
            mask = cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY)
        except Exception:
            mask = mask[:, :, 0]
    return mask


def mask_coverage(mask: Optional[np.ndarray]) -> float:
    """Fraction of non-zero mask pixels (0.0–1.0)."""
    if mask is None or not isinstance(mask, np.ndarray) or mask.size == 0:
        return 0.0
    try:
        nonzero = int(np.count_nonzero(mask))
        total = int(mask.size)
        return float(nonzero) / float(total) if total > 0 else 0.0
    except Exception:
        return 0.0


def apply_morph(mask: np.ndarray, params: Dict[str, Any]) -> np.ndarray:
    """Applies morphological operations (open/close/erode/dilate)."""
    open_k = int(params.get("open_k", 0) or 0)
    close_k = int(params.get("close_k", 0) or 0)
    erode_k = int(params.get("erode_k", 0) or 0)
    dilate_k = int(params.get("dilate_k", 0) or 0)

    out = mask
    if open_k > 0:
        k = odd_kernel_size(open_k)
        out = cv2.morphologyEx(
            out, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        )
    if close_k > 0:
        k = odd_kernel_size(close_k)
        out = cv2.morphologyEx(
            out, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        )
    if erode_k > 0:
        k = odd_kernel_size(erode_k)
        out = cv2.erode(out, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    if dilate_k > 0:
        k = odd_kernel_size(dilate_k)
        out = cv2.dilate(out, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    return out


def apply_mask_to_image(img: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Applies a mask to an image (bitwise_and)."""
    if img is None or mask is None:
        return img
    if not isinstance(img, np.ndarray) or not isinstance(mask, np.ndarray):
        return img
    if img.size == 0 or mask.size == 0:
        return img
    if img.shape[0] != mask.shape[0] or img.shape[1] != mask.shape[1]:
        return img
    m = ensure_mask_uint8(mask)
    if m is None:
        return img
    return cv2.bitwise_and(img, img, mask=m)
