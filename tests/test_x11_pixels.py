"""XImage byte layout and cursor math, independent of a desktop/X server."""

from dataclasses import replace

import pytest

from screph_capture.x11_pixels import (
    MAX_WINDOW_FRAME_BYTES, CursorImage, X11PixelsError, XImageLayout,
    convert_ximage, overlay_cursor, validate_layout,
)


def layout(**changes):
    return replace(XImageLayout(1, 1, 32, 4, 0, 0xFF0000, 0xFF00, 0xFF, 24), **changes)


def test_bgrx_is_opaque_and_padding_never_becomes_a_pixel():
    description = layout(width=2, height=2, bytes_per_line=12)
    data = bytes([1, 2, 3, 0, 4, 5, 6, 9, 99, 98, 97, 96,
                  7, 8, 9, 0, 10, 11, 12, 0, 95, 94, 93, 92])
    assert convert_ximage(data, description) == bytes([1, 2, 3, 255, 4, 5, 6, 255,
                                                      7, 8, 9, 255, 10, 11, 12, 255])


@pytest.mark.parametrize("byte_order,data", [(0, b"\x1f\xf8"), (1, b"\xf8\x1f")])
def test_rgb565_uses_masks_and_explicit_server_byte_order(byte_order, data):
    description = layout(bits_per_pixel=16, bytes_per_line=2, depth=16, byte_order=byte_order,
                         red_mask=0xF800, green_mask=0x7E0, blue_mask=0x1F)
    assert convert_ximage(data, description) == bytes([255, 0, 255, 255])


@pytest.mark.parametrize("byte_order,data", [(0, b"\x03\x02\x01"), (1, b"\x01\x02\x03")])
def test_packed_24bit_and_scanline_padding(byte_order, data):
    description = layout(bits_per_pixel=24, bytes_per_line=4, byte_order=byte_order)
    assert convert_ximage(data + b"\x99", description) == bytes([3, 2, 1, 255])


def test_rgb30_values_are_scaled_without_byte_channel_assumptions():
    description = layout(depth=30, red_mask=0x3FF00000, green_mask=0xFFC00, blue_mask=0x3FF)
    pixel = (1023 << 20) | (512 << 10) | 256
    assert convert_ximage(pixel.to_bytes(4, "little"), description) == bytes([63, 127, 255, 255])


def test_argb32_unpremultiplies_and_transparent_pixels_have_zero_rgb():
    description = layout(width=2, bytes_per_line=8, depth=32, alpha_mask=0xFF000000,
                         premultiplied_alpha=True)
    assert convert_ximage(bytes([16, 32, 64, 128, 20, 40, 80, 0]), description) == bytes([32, 64, 128, 128, 0, 0, 0, 0])


def test_high_resolution_argb_conversion_uses_bounded_vector_chunks(monkeypatch):
    import numpy as np
    shapes = []
    actual = np.zeros

    def bounded_zeros(shape, *args, **kwargs):
        shapes.append(shape)
        assert shape[0] * shape[1] <= 65536
        return actual(shape, *args, **kwargs)

    monkeypatch.setattr(np, "zeros", bounded_zeros)
    description = layout(width=1920, height=1080, bytes_per_line=1920 * 4, depth=32,
                         alpha_mask=0xFF000000, premultiplied_alpha=True)
    pixels = convert_ximage(bytes([16, 32, 64, 128]) * (1920 * 1080), description)
    assert len(shapes) > 1
    assert len(pixels) == 1920 * 1080 * 4
    assert pixels[:4] == pixels[-4:] == bytes([32, 64, 128, 128])


@pytest.mark.parametrize("changes,code", [
    ({"width": 0}, "x11_frame_budget_exceeded"),
    ({"height": -1}, "x11_frame_budget_exceeded"),
    ({"width": True}, "x11_pixel_format_unsupported"),
    ({"bytes_per_line": 3}, "x11_pixel_format_unsupported"),
    ({"bytes_per_line": MAX_WINDOW_FRAME_BYTES + 1}, "x11_frame_budget_exceeded"),
    ({"width": 32768, "height": 32768, "bytes_per_line": 131072}, "x11_frame_budget_exceeded"),
    ({"bits_per_pixel": 12}, "x11_pixel_format_unsupported"),
    ({"byte_order": 2}, "x11_pixel_format_unsupported"),
    ({"red_mask": 0xFF00}, "x11_pixel_format_unsupported"),
    ({"red_mask": 0x550000}, "x11_pixel_format_unsupported"),
    ({"blue_mask": 0}, "x11_pixel_format_unsupported"),
    ({"red_mask": 1 << 32}, "x11_pixel_format_unsupported"),
    ({"depth": 16}, "x11_pixel_format_unsupported"),
    ({"xoffset": 1}, "x11_pixel_format_unsupported"),
    ({"premultiplied_alpha": True}, "x11_pixel_format_unsupported"),
])
def test_invalid_layout_is_rejected_before_read_or_allocation(changes, code):
    with pytest.raises(X11PixelsError) as result:
        validate_layout(layout(**changes))
    assert result.value.code == code


@pytest.mark.parametrize("data", [b"", b"\x00" * 3, b"\x00" * 5, bytearray(4)])
def test_native_buffer_must_have_the_exact_owned_length(data):
    with pytest.raises(X11PixelsError, match="x11_pixel_buffer_invalid"):
        convert_ximage(data, layout())


def test_cursor_uses_root_origin_hotspot_and_premultiplied_blend():
    # Half-alpha premultiplied red: 128 is already multiplied by alpha.
    cursor = CursorImage(-9, 5, 2, 1, 1, 0, (0x00000000, 0x80800000))
    pixels = overlay_cursor(bytes([255, 0, 0, 255]), width=1, height=1, left=-9, top=5, cursor=cursor)
    assert pixels == bytes([127, 0, 128, 255])


def test_cursor_over_transparent_surface_preserves_straight_alpha():
    cursor = CursorImage(0, 0, 1, 1, 0, 0, (0x80400000,))
    assert overlay_cursor(bytes(4), width=1, height=1, left=0, top=0, cursor=cursor) == bytes([0, 0, 128, 128])


def test_cursor_outside_client_surface_does_not_change_pixels():
    pixels = b"\x01\x02\x03\xff"
    cursor = CursorImage(10, 10, 1, 1, 0, 0, (0xFFFFFFFF,))
    assert overlay_cursor(pixels, width=1, height=1, left=0, top=0, cursor=cursor) is pixels


@pytest.mark.parametrize("cursor", [
    CursorImage(0, 0, 0, 1, 0, 0, ()),
    CursorImage(0, 0, 1, 1, 1, 0, (0xFFFFFFFF,)),
    CursorImage(0, 0, 1, 1, 0, 0, ()),
    CursorImage(0, 0, 1, 1, 0, 0, (1 << 32,)),
])
def test_cursor_bounds_are_checked_before_blend(cursor):
    with pytest.raises(X11PixelsError, match="x11_cursor_image_invalid"):
        overlay_cursor(bytes(4), width=1, height=1, left=0, top=0, cursor=cursor)
