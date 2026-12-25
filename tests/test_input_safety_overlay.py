"""Pixel evidence is independent from exclusion, which hides visual defects."""
import numpy as np
import pytest
import sys
from screph_input.safety_overlay import overlay_pixels, TEXT_WIDTH, TEXT_HEIGHT


def test_warning_center_is_zero_and_only_edges_and_compact_pill_have_alpha():
    width, height = 1824, 1026
    pixels = np.frombuffer(overlay_pixels(width, height), np.uint8).reshape(height, width, 4)
    assert not pixels[60:height - 18, 18:width - 18].any()
    assert np.all(pixels[:, :, :3] <= pixels[:, :, 3:])
    assert pixels[height // 2, 0, 3] == 36
    assert 0 < pixels[height // 2, 8, 3] < 36
    assert pixels[height // 2, 18, 3] == 0
    assert pixels[30, width // 2, 3] == 180
    assert pixels[30, width // 2 - 160, 3] == 0
    assert not pixels[height // 2, width // 2].any()


def test_text_mask_composites_premultiplied_pixels_only_inside_pill():
    mask = bytearray(TEXT_WIDTH * TEXT_HEIGHT * 4)
    mask[:4] = bytes((255, 255, 255, 0))
    pixels = np.frombuffer(overlay_pixels(640, 480, mask), np.uint8).reshape(480, 640, 4)
    assert pixels[16, (640 - 280) // 2 + 8].tolist() == [255, 255, 255, 255]
    assert np.all(pixels[:, :, :3] <= pixels[:, :, 3:])
    assert not pixels[60:462, 18:622].any()


def test_color_keyed_warning_has_a_solid_two_pixel_red_border_and_a_compact_pill():
    mask = bytearray(TEXT_WIDTH * TEXT_HEIGHT * 4)
    mask[:4] = bytes((255, 255, 255, 0))
    pixels = np.frombuffer(overlay_pixels(640, 480, mask, color_keyed=True), np.uint8).reshape(480, 640, 4)
    red = (34, 35, 235, 255)
    for edge in (pixels[:2], pixels[-2:], pixels[:, :2], pixels[:, -2:]):
        assert np.all(edge == red)

    transparent = (255, 0, 255, 0)
    pill_left, pill_right = 180, 460
    for background in (pixels[2:12, 2:-2], pixels[52:-2, 2:-2],
                       pixels[12:52, 2:pill_left], pixels[12:52, pill_right:-2]):
        assert np.all(background == transparent)
    assert pixels[16, pill_left + 8].tolist() == [255, 255, 255, 255]


@pytest.mark.parametrize("size", [(319, 400), (640, 95), (9000, 9000), (True, 1026)])
def test_monitor_bounds_are_finite(size):
    with pytest.raises(ValueError):
        overlay_pixels(*size)


@pytest.mark.skipif(sys.platform != "win32", reason="Offscreen GDI text raster only")
def test_actual_gdi_text_mask_keeps_the_center_and_all_outside_pixels_transparent():
    from screph_input.safety_overlay import NativeWarningSurface
    surface = NativeWarningSurface()
    try:
        mask = surface._text("Screph · ввод через 2 с", "Esc ×3 · Ctrl+Alt+Pause")
        assert any(mask)
        pixels = np.frombuffer(overlay_pixels(1824, 1026, mask), np.uint8).reshape(1026, 1824, 4)
        assert not pixels[60:1008, 18:1806].any()
        assert np.all(pixels[:, :, :3] <= pixels[:, :, 3:])
        assert (pixels[:, :, 3] == 180).any()
    finally:
        surface.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows monitor identity resolver")
def test_explicit_unknown_monitor_has_no_foreground_or_primary_fallback(monkeypatch):
    import win32api
    import win32gui
    from screph_input.safety_ui import warning_monitor_info
    monkeypatch.setattr(win32api, "EnumDisplayMonitors", lambda: [])
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: pytest.fail("Explicit device must not consult foreground"))
    with pytest.raises(RuntimeError, match="requested warning monitor is unavailable"):
        warning_monitor_info(r"\\.\DISPLAY-missing")


@pytest.mark.parametrize("color_keyed", [False, True])
def test_plaque_without_edge_leaves_the_border_untouched(color_keyed):
    empty = (255, 0, 255, 0) if color_keyed else (0, 0, 0, 0)
    pixels = np.frombuffer(overlay_pixels(560, 96, color_keyed=color_keyed, edge=False), np.uint8).reshape(96, 560, 4)
    for row in (pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]):
        assert (row == empty).all()
    assert (pixels[30, 280] != empty).any()
