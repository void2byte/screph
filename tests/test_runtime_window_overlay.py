"""overlay.draw: fire-and-forget recognition labels over the assigned window on the node."""

import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from runtime.host_execution import window_overlay as overlay
from runtime.host_execution.protocol import Refused
from tests import test_runtime_window_library as library
from tests.test_runtime_window_port import io  # noqa: F401  (fixture)
from tests.test_runtime_window_library import lib  # noqa: F401  (fixture)

START = dict(id="7:1", target=[200, 100], region=[10, 20, 30, 15], text="Поиск кнопки", pointer=False,
             result_text="кнопка", caption=False)


def test_labels_follow_the_action_protocol_and_expire():
    labels = overlay.Labels()
    labels.receive(START, 0.)
    labels.receive(dict(id="7:1", status="found", details="12 мс", found=[[12, 22, 5, 5], [0, 0, 0, 1], "x"]), 1.)
    labels.receive(dict(id="7:1", found=[[40, 40, 3, 3]]), 1.)
    labels.receive(dict(id="unknown", status="miss"), 1.)
    labels.receive(dict(id="7:2", target=[1, 1], region=[0, 0, -1, 1]), 1.)
    (label,) = labels.visible(2.)
    assert label.status == "found" and label.found == [(12, 22, 5, 5), (40, 40, 3, 3)]
    assert labels.visible(1. + overlay.RESULT_SECONDS + .01) == []


def test_render_draws_premultiplied_pixels_of_the_frame_size():
    labels = overlay.Labels()
    labels.receive(START, 0.)
    labels.receive(dict(id="7:1", status="miss", details=""), 0.)
    (x, y, width, height), pixels = overlay.render(labels.visible(0.), (200, 100))
    assert pixels.shape == (height, width, 4) and pixels.dtype == np.uint8
    assert 0 <= x <= 10 and y < 20 and y + height == 35, "only the labels, not the whole frame"
    assert pixels[20 - y, 10 - x, 3] > 0 and pixels[27 - y, 20 - x, 3] == 0
    assert overlay.render([], (200, 100)) is None
    assert (pixels[..., :3].max(axis=2) <= pixels[..., 3]).all()


@pytest.mark.parametrize("dense", [False, True], ids=["sparse", "dense"])
def test_render_preserves_every_premultiplied_bgra_byte(monkeypatch, dense):
    from PIL import ImageDraw

    # Keep the actual RGBA surface as the reference, independent of the installed font.
    surfaces = []
    draw = ImageDraw.Draw

    def observe(image, *args, **kwargs):
        surfaces.append(image)
        return draw(image, *args, **kwargs)

    monkeypatch.setattr(ImageDraw, "Draw", observe)
    monkeypatch.setitem(overlay.COLORS, "pending", (3, 101, 253))
    left, top, width, height = 7, 9, 1025, 576
    strips = [(left + 4, top + dy, width - 8, 4) for dy in range(4, height - 4, 4)] if dense else []
    labels = [
        overlay.Label((left, top, 12, 8), "", False, False, "", 1., found=strips),
        overlay.Label((left + width - 12, top + height - 8, 12, 8), "", False, False, "", 1., status="miss"),
        overlay.Label((left + 35, top + 50, 25, 16), "Search", False, False, "", 1., status="info"),
    ]
    rect, pixels = overlay.render(labels, (1100, 620))
    assert rect == (left, top, width, height)
    assert pixels.shape == (height, width, 4) and pixels.dtype == np.uint8 and pixels.flags.c_contiguous
    # Red 3 at alpha 230 rounds down to 2. A nearest-integer conversion would produce 3.
    assert pixels[0, 0].tolist() == [228, 91, 2, 230]
    assert pixels[height // 2, width // 2, 3] == (255 if dense else 0)
    image = surfaces[0]
    rgba = np.asarray(image.crop(image.getbbox()), dtype=np.uint16)
    alpha = rgba[..., 3:4]
    rgb = (rgba[..., :3] * alpha // 255).astype(np.uint8)
    reference = np.concatenate([rgb[..., ::-1], alpha.astype(np.uint8)], axis=2)
    np.testing.assert_array_equal(pixels, reference)


def test_render_invisible_caption_leaves_the_layer_empty():
    label = overlay.Label((7, 9, 12, 8), "", False, True, "", 1.)
    assert overlay.render([label], (200, 100)) is None


class Window:
    def __init__(self):
        self.shown, self.hidden, self.excluded = [], 0, True

    def create(self):
        return 1

    def show(self, rect, bgra):
        self.shown.append((rect, bgra.shape))

    def hide(self):
        self.hidden += 1

    def destroy(self):
        pass


def test_renderer_follows_the_window_and_hides_while_minimized(monkeypatch):
    monkeypatch.setattr(overlay, "FRAME_S", .01)
    window = Window()
    place = {"rect": (100, 50, 200, 100)}
    renderer = overlay.OverlayRenderer(5, window_factory=lambda: window, geometry=lambda hwnd: place["rect"])
    try:
        renderer.push([START, dict(id="7:1", status="found", found=[[1, 1, 2, 2]])])
        _until(lambda: window.shown)
        (x, y, width, height), shape = window.shown[-1]
        assert 100 <= x and 50 <= y and x + width <= 300 and y + height <= 150 and shape == (height, width, 4)
        time.sleep(.1)
        drawn = len(window.shown)
        time.sleep(.1)
        assert len(window.shown) == drawn <= 2, "an unchanged picture is not drawn again"
        place["rect"] = (300, 60, 200, 100)
        _until(lambda: window.shown[-1][0][0] == x + 200)
        place["rect"] = None  # minimized or hidden
        _until(lambda: window.hidden)
    finally:
        renderer.close()
    assert renderer.excluded is True


def test_a_full_queue_drops_events_without_blocking():
    renderer = object.__new__(overlay.OverlayRenderer)
    renderer._queue, renderer.dropped = overlay.queue.Queue(maxsize=2), 0
    renderer.push([START] * 5)
    assert renderer.dropped == 3


def _until(condition, timeout=3.):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end
        time.sleep(.01)


class Drawing(library.Recording):
    def __init__(self, mounted):
        super().__init__(mounted)
        self.drawn = []

    def overlay(self, events):
        if not overlay.check_events(events):
            raise Refused("window.invalid_overlay")
        self.drawn.extend(events)
        return True


def test_port_sends_overlay_without_input_and_yields_to_input(lib, monkeypatch):
    monkeypatch.setattr(library.port_tests, "Display", Drawing)
    with lib.open(access="observe") as reader:
        reader.overlay([START, dict(id="7:1", status="found", found=[[1, 1, 2, 2]])])
        _until(lambda: len(lib.device.drawn) == 2)
        with reader._lock:  # an input call holds the lane
            reader.overlay(dict(id="7:1", found=[[3, 3, 2, 2]]))
            time.sleep(.2)
            assert len(lib.device.drawn) == 2
        _until(lambda: len(lib.device.drawn) == 3)
        assert not lib.device.calls  # no input device call
    assert lib.device.drawn[0]["region"] == [10, 20, 30, 15]


@pytest.mark.skipif(sys.platform != "win32", reason="WinAPI")
def test_overlay_window_is_excluded_from_capture():
    """WDA_EXCLUDEFROMCAPTURE keeps the labels out of Windows Graphics Capture and screen copies."""
    from screph_input.input_devices.windows_coordinates import physical_coordinates

    window = overlay.OverlayWindow()
    with physical_coordinates():
        try:
            window.create()
            assert window.excluded and window.affinity() == overlay.WDA_EXCLUDEFROMCAPTURE
        finally:
            window.destroy()
