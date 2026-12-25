"""Bounded, Qt-free XImage and XFixes pixel conversion for the X11 worker.

XImage byte order is independent of the Python host's byte order.  Color masks
are part of each native image; a visual's alpha mask is supplied explicitly.
The owned result is tightly packed, straight-alpha BGRA8.
"""

from __future__ import annotations

from dataclasses import dataclass

from .window_contracts import MAX_WINDOW_FRAME_BYTES

MAX_WINDOW_DIMENSION = 32768
MAX_CURSOR_PIXELS = 1024 * 1024


class X11PixelsError(ValueError):
    """A safe, finite reason for rejecting native image metadata."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class XImageLayout:
    width: int
    height: int
    bits_per_pixel: int
    bytes_per_line: int
    byte_order: int
    red_mask: int
    green_mask: int
    blue_mask: int
    depth: int
    alpha_mask: int = 0
    premultiplied_alpha: bool = False
    xoffset: int = 0


@dataclass(frozen=True, slots=True)
class CursorImage:
    """XFixes root coordinates and premultiplied ARGB32 pixel values."""

    x: int
    y: int
    width: int
    height: int
    xhot: int
    yhot: int
    pixels: tuple[int, ...]


def _integer(value: object) -> bool:
    return type(value) is int


def _mask(mask: int, bits_per_pixel: int, *, optional: bool = False) -> tuple[int, int]:
    if not _integer(mask) or mask < 0 or mask >= 1 << bits_per_pixel:
        raise X11PixelsError("x11_pixel_format_unsupported")
    if not mask:
        if optional:
            return 0, 0
        raise X11PixelsError("x11_pixel_format_unsupported")
    shift = (mask & -mask).bit_length() - 1
    maximum = mask >> shift
    if maximum & (maximum + 1):
        raise X11PixelsError("x11_pixel_format_unsupported")
    return shift, maximum


def validate_layout(layout: XImageLayout) -> int:
    """Return the native byte count only after every allocation bound is checked."""
    for value in (layout.width, layout.height, layout.bits_per_pixel,
                  layout.bytes_per_line, layout.byte_order, layout.depth, layout.xoffset):
        if not _integer(value):
            raise X11PixelsError("x11_pixel_format_unsupported")
    if not 0 < layout.width <= MAX_WINDOW_DIMENSION or not 0 < layout.height <= MAX_WINDOW_DIMENSION:
        raise X11PixelsError("x11_frame_budget_exceeded")
    if layout.bits_per_pixel not in (8, 16, 24, 32) or layout.byte_order not in (0, 1):
        raise X11PixelsError("x11_pixel_format_unsupported")
    if not 0 < layout.depth <= layout.bits_per_pixel or layout.xoffset != 0:
        raise X11PixelsError("x11_pixel_format_unsupported")
    if layout.bytes_per_line < layout.width * (layout.bits_per_pixel // 8):
        raise X11PixelsError("x11_pixel_format_unsupported")
    raw_size = layout.bytes_per_line * layout.height
    if raw_size > MAX_WINDOW_FRAME_BYTES or layout.width * layout.height * 4 > MAX_WINDOW_FRAME_BYTES:
        raise X11PixelsError("x11_frame_budget_exceeded")
    masks = (layout.red_mask, layout.green_mask, layout.blue_mask, layout.alpha_mask)
    for index, mask in enumerate(masks):
        _mask(mask, layout.bits_per_pixel, optional=index == 3)
        if any(mask & other for other in masks[:index]):
            raise X11PixelsError("x11_pixel_format_unsupported")
    if sum(mask.bit_count() for mask in masks) > layout.depth:
        raise X11PixelsError("x11_pixel_format_unsupported")
    if type(layout.premultiplied_alpha) is not bool or (layout.premultiplied_alpha and not layout.alpha_mask):
        raise X11PixelsError("x11_pixel_format_unsupported")
    return raw_size


def is_opaque_bgrx(layout: XImageLayout) -> bool:
    """The usual 24-bit TrueColor layout, tightly packed: BGRA8 but for its unused fourth byte."""
    return (layout.bits_per_pixel == 32 and layout.byte_order == 0 and not layout.alpha_mask
            and (layout.red_mask, layout.green_mask, layout.blue_mask) == (0xFF0000, 0xFF00, 0xFF)
            and layout.bytes_per_line == layout.width * 4)


def make_opaque(pixels) -> None:
    """Set the fourth byte of every pixel of a writable ``uint8`` array in place: X is not alpha."""
    import numpy as np

    words = pixels.view(np.dtype("<u4"))
    np.bitwise_or(words, 0xFF000000, out=words)


def convert_ximage(data: bytes, layout: XImageLayout) -> bytes:
    """Convert a validated packed ZPixmap without reading scanline padding as pixels."""
    required = validate_layout(layout)
    if not isinstance(data, bytes) or len(data) != required:
        raise X11PixelsError("x11_pixel_buffer_invalid")
    output = bytearray(layout.width * layout.height * 4)
    if (layout.bits_per_pixel == 32 and layout.byte_order == 0
            and (layout.red_mask, layout.green_mask, layout.blue_mask) == (0xFF0000, 0xFF00, 0xFF)
            and not layout.alpha_mask):
        # The usual 24-bit TrueColor visual stores BGRX32.  X is not alpha.
        row_bytes = layout.width * 4
        for y in range(layout.height):
            dst = y * row_bytes
            src = y * layout.bytes_per_line
            output[dst:dst + row_bytes] = data[src:src + row_bytes]
        output[3::4] = b"\xff" * (layout.width * layout.height)
        return bytes(output)

    # NumPy is an existing application dependency.  Work in <=65k-pixel chunks
    # with uint32 intermediates, rather than frame-sized float64 temporaries or
    # Python per-pixel loops for common ARGB32/16-bit/30-bit desktop visuals.
    import numpy as np

    masks = (layout.blue_mask, layout.green_mask, layout.red_mask, layout.alpha_mask)
    fields = [_mask(mask, layout.bits_per_pixel, optional=index == 3)
              for index, mask in enumerate(masks)]
    byte_count = layout.bits_per_pixel // 8
    source = np.ndarray((layout.height, layout.width, byte_count), dtype=np.uint8,
                        buffer=data, strides=(layout.bytes_per_line, byte_count, 1))
    destination = np.frombuffer(output, dtype=np.uint8).reshape(layout.height, layout.width, 4)
    chunk_rows = max(1, 65536 // layout.width)
    shifts = [index * 8 for index in range(byte_count)]
    if layout.byte_order == 1:
        shifts.reverse()
    for low in range(0, layout.height, chunk_rows):
        high = min(layout.height, low + chunk_rows)
        values = np.zeros((high - low, layout.width), dtype=np.uint32)
        for index, shift in enumerate(shifts):
            values |= source[low:high, :, index].astype(np.uint32) << shift
        target = destination[low:high]
        for index, (mask, (shift, maximum)) in enumerate(zip(masks, fields)):
            if maximum:
                channel = (values & mask) >> shift
                # Masks wider than 24 bits cannot multiply by 255 in uint32.
                if maximum > 0xFFFFFF:
                    channel = channel.astype(np.uint64)
                target[:, :, index] = (channel * 255 // maximum).astype(np.uint8)
            else:
                target[:, :, index] = 255
        if layout.premultiplied_alpha:
            alpha = target[:, :, 3].astype(np.uint32)
            divisor = np.maximum(alpha, 1)
            for index in range(3):
                channel = target[:, :, index].astype(np.uint32)
                channel = (channel * 255 + alpha // 2) // divisor
                target[:, :, index] = np.where(alpha > 0, np.minimum(channel, 255), 0).astype(np.uint8)
    return bytes(output)


def overlay_cursor(pixels: bytes, *, width: int, height: int, left: int, top: int,
                   cursor: CursorImage) -> bytes:
    """Blend a requested XFixes cursor, clipped in physical client coordinates."""
    if (not all(_integer(value) for value in (width, height, left, top))
            or width <= 0 or height <= 0 or len(pixels) != width * height * 4
            or len(pixels) > MAX_WINDOW_FRAME_BYTES):
        raise X11PixelsError("x11_pixel_buffer_invalid")
    if (not all(_integer(value) for value in (cursor.x, cursor.y, cursor.width, cursor.height,
                                            cursor.xhot, cursor.yhot))
            or cursor.width <= 0 or cursor.height <= 0
            or cursor.width * cursor.height > MAX_CURSOR_PIXELS
            or not 0 <= cursor.xhot < cursor.width or not 0 <= cursor.yhot < cursor.height
            or len(cursor.pixels) != cursor.width * cursor.height
            or any(not _integer(value) or not 0 <= value <= 0xFFFFFFFF for value in cursor.pixels)):
        raise X11PixelsError("x11_cursor_image_invalid")
    start_x = cursor.x - cursor.xhot - left
    start_y = cursor.y - cursor.yhot - top
    low_x, high_x = max(0, -start_x), min(cursor.width, width - start_x)
    low_y, high_y = max(0, -start_y), min(cursor.height, height - start_y)
    if low_x >= high_x or low_y >= high_y:
        return pixels
    output = bytearray(pixels)
    for y in range(low_y, high_y):
        for x in range(low_x, high_x):
            argb = cursor.pixels[y * cursor.width + x]
            alpha = argb >> 24
            if alpha == 0:
                continue
            dst = ((y + start_y) * width + x + start_x) * 4
            old_alpha = output[dst + 3]
            result_alpha = alpha + (old_alpha * (255 - alpha) + 127) // 255
            for channel in range(3):
                source = min(alpha, (argb >> (8 * channel)) & 0xFF)
                old_premultiplied = (output[dst + channel] * old_alpha + 127) // 255
                result = source + (old_premultiplied * (255 - alpha) + 127) // 255
                output[dst + channel] = min(255, (result * 255 + result_alpha // 2) // result_alpha)
            output[dst + 3] = result_alpha
    return bytes(output)
