"""Pack interleaved BGR(A) rows into one immutable BGR8 allocation."""
from __future__ import annotations

from io import BytesIO


def packed_bgr(pixels: bytes | memoryview, width: int, height: int, stride: int, channels: int) -> bytes:
    """Consume borrowed rows synchronously. No view of the input escapes."""
    if (channels not in (3, 4) or width <= 0 or height <= 0 or stride < width * channels
            or len(pixels) != height * stride):
        raise ValueError("Invalid BGR row layout")
    if channels == 3 and stride == width * 3 and type(pixels) is bytes:
        return pixels

    import numpy as np

    source = np.ndarray((height, width, channels), np.uint8, buffer=pixels, strides=(stride, channels, 1))
    # CPython can publish the final allocation as bytes once its writable export is gone.
    storage = BytesIO(bytes(height * width * 3))
    target = np.frombuffer(storage.getbuffer(), np.uint8).reshape(height, width, 3)
    try:
        if channels == 3:
            target[:] = source
        else:
            # Keep the same rows hot while stripping alpha. No full-size BGRA snapshot.
            rows = max(1, (256 * 1024) // stride)
            for y in range(0, height, rows):
                for c in range(3):
                    target[y:y + rows, :, c] = source[y:y + rows, :, c]
    finally:
        del source, target
    return storage.getvalue()
