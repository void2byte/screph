"""Screen capture covers every monitor and match coordinates stay screen coordinates.

The desktop is synthetic: no pixel of the real screen is read.
"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from automation_runtime.manager_gui.gui_automation import core
from screph_capture import desktop_targets
from screph_capture.contracts import PhysicalRect
from screph_input.session import GuiAutomationSession
from vision import recognition, screen_capture

# The second monitor is to the left of the primary one and higher.
MONITORS = (PhysicalRect(0, 0, 160, 100), PhysicalRect(-120, -30, 120, 90))
ORIGIN = (-120, -30)
TEMPLATE = np.random.default_rng(20261222).integers(0, 256, (12, 16, 3), dtype=np.uint8)


class Desktop:
    """Windows ImageGrab over a synthetic virtual desktop, by the rules of Pillow."""

    def __init__(self):
        self.pixels = np.zeros((130, 280, 3), dtype=np.uint8)
        self.calls = []
        self.error = None

    def draw(self, x, y):
        """The screen is RGB, the template pixels are BGR as OpenCV reads them."""
        left, top = x - ORIGIN[0], y - ORIGIN[1]
        self.pixels[top:top + 12, left:left + 16] = TEMPLATE[:, :, ::-1]

    def grab(self, bbox=None, all_screens=False):
        self.calls.append((bbox, all_screens))
        if self.error is not None:
            raise self.error
        image, (x0, y0) = Image.fromarray(self.pixels), ORIGIN
        if not all_screens:
            image, (x0, y0) = image.crop((120, 30, 280, 130)), (0, 0)
        if bbox is None:
            return image
        left, top, right, bottom = bbox
        return image.crop((left - x0, top - y0, right - x0, bottom - y0))


@pytest.fixture
def desktop(monkeypatch):
    value = Desktop()
    monkeypatch.setattr(screen_capture, "ImageGrab", value)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(desktop_targets, "enumerate_monitors", lambda **_options: [
        SimpleNamespace(rect=rect, primary=index == 0) for index, rect in enumerate(MONITORS)])
    return value


@pytest.fixture
def bot(desktop, tmp_path, monkeypatch):
    monkeypatch.setattr(core, "TextRecognizer", lambda *_args: SimpleNamespace(is_available=lambda: False))
    controller = core.GuiBotController({"autoload_templates": False, "templates_dir": str(tmp_path)})
    assert controller.add_template("target", TEMPLATE)
    yield controller
    controller.close()


@pytest.mark.parametrize("x,y", [(-100, -20), (-40, 30), (20, 50)])
def test_search_without_a_region_finds_the_target_on_any_monitor(desktop, bot, x, y):
    desktop.draw(x, y)
    assert bot.find_image("target", threshold=0.95) == (x, y, x + 16, y + 12)
    assert bot.find_all_images("target", threshold=0.95) == [(x, y, x + 16, y + 12)]
    packet = bot.capture_frame()
    assert packet.region == (-120, -30, 160, 100)
    assert bot.find_image("target", threshold=0.95, frame=packet) == (x, y, x + 16, y + 12)


def test_the_manager_receives_the_screen_point_of_the_frame(
    desktop, bot, monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("AM_GUI_SESSION_ID", "gui-session-monitors")
    monkeypatch.setenv("AM_GUI_RUN_ID", "gui-run-monitors")
    monkeypatch.setattr(core, "_save_debug_image", lambda *_args: tmp_path / "screen.png")
    core._emit_screen_snapshot(bot, "all monitors")
    core._emit_screen_snapshot(bot, "one area", region=(10, 40, 60, 80))
    events = [
        json.loads(line.removeprefix("EVT "))
        for line in capsys.readouterr().out.splitlines()
    ]
    assert [event["payload"]["origin"] for event in events] == [[-120, -30], [10, 40]]


def test_region_on_another_monitor_is_captured_and_not_black(desktop, bot):
    desktop.draw(-100, -20)
    region = (-120, -30, 0, 60)
    assert bot.find_image("target", region=region, threshold=0.95) == (-100, -20, -84, -8)
    assert bot.capture_frame(region).image.shape == (90, 120, 3)


def test_region_inside_the_primary_monitor_does_not_read_the_others(desktop, bot):
    desktop.draw(20, 50)
    assert bot.find_image("target", region=(10, 40, 60, 80), threshold=0.95) == (20, 50, 36, 62)
    assert desktop.calls == [((10, 40, 60, 80), False)]


def test_standalone_recognizer_returns_screen_coordinates(desktop, tmp_path):
    desktop.draw(-40, 30)
    with recognition.TemplateRecognizer({"autoload_templates": False, "templates_dir": str(tmp_path)}) as finder:
        finder.add_template("target", TEMPLATE)
        assert finder.find_template("target", threshold=0.95) == (-40, 30, -24, 42)
        assert finder.find_all_templates("target", threshold=0.95) == [(-40, 30, -24, 42)]


def test_unknown_monitor_layout_gives_no_frame_instead_of_a_part_of_the_desktop(desktop, bot, monkeypatch):
    desktop.draw(-40, 30)

    def unavailable(**_options):
        raise OSError("display change")

    monkeypatch.setattr(desktop_targets, "enumerate_monitors", unavailable)
    assert bot.capture_frame() is None and bot.find_image("target") is None
    assert not desktop.calls


def test_failed_grab_gives_no_frame(desktop, bot):
    desktop.error = OSError("screen grab failed")
    assert bot.capture_frame() is None and bot.capture_frame((0, 0, 10, 10)) is None


def test_other_systems_keep_the_root_window_frame(desktop, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    grabbed = []
    monkeypatch.setattr(screen_capture, "ImageGrab", SimpleNamespace(
        grab=lambda **options: grabbed.append(options) or Image.new("RGB", (30, 20))))
    capture = screen_capture.ScreenCapture()
    frame, region = capture.capture_desktop_numpy()
    assert frame.shape == (20, 30, 3) and region is None and grabbed == [{"bbox": None}]


def test_session_source_without_desktop_bounds_is_unchanged():
    frame = np.zeros((5, 6, 3), dtype=np.uint8)
    source = SimpleNamespace(capture_screen_numpy=lambda region=None: frame, close=lambda: None)
    with GuiAutomationSession(source) as session:
        assert session.capture_frame().region is None
