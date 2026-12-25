"""Every ``paintEvent`` ends its own painter before it returns.

All widgets of a window paint into one backing store. A painter that is only
dropped lives as long as its Python frame, and anything may keep the frame:
``sys._current_frames()`` of a sampler thread, a traceback, a debugger. The
painter then stays active on the shared store and is destroyed later, possibly
in that other thread, while the next widget draws. The process dies with an
access violation inside an innocent ``drawText``.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QPixmap

from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas
from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
from screen_selector.cv.timeline.tracks.models import (
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)

ROOT = Path(__file__).resolve().parents[1]
APPLICATION_PACKAGES = (
    "ai_agent", "application_plugins", "application_test_lab", "camera_calibration", "cnc_runtime",
    "gui", "learning_workspace", "mode_plugins", "mouse_track_collector", "runtime", "screen_selector",
    "screph_character", "ui_common", "voice_control", "welding",
)
PAINTERS = {"QPainter", "QStylePainter"}


def _track_slices():
    return [
        TimelineTrackSlice(
            descriptor=TimelineTrackDescriptor(track_id=f"track-{index}", title=f"Track {index}", height=64),
            items=tuple(TimelineTrackItem(frame, frame + 1, "#4488cc", label=str(frame)) for frame in range(235)),
            summary="235 frames",
        )
        for index in range(4)
    ]


@pytest.mark.parametrize("widget_type", (TimelineTrackLayer, TimelineCanvas, TimelineNavigationStrip))
def test_painter_is_ended_although_its_frame_is_kept(qtbot, widget_type):
    kept = []

    class Watched(widget_type):
        def palette(self):
            # Called by every paintEvent below while its painter is active.
            frame = sys._getframe(1)
            while frame is not None and frame.f_code.co_name != "paintEvent":
                frame = frame.f_back
            if frame is not None:
                kept.append(frame)
            return super().palette()

    widget = Watched()
    qtbot.addWidget(widget)
    if widget_type is TimelineTrackLayer:
        widget.set_visible_range(0, 234)
        widget.set_track_slices(_track_slices())
    widget.resize(640, 320)
    # The surface outlives a painter that was not ended: a failure stays an assertion.
    surface = QPixmap(widget.size())
    widget.render(surface)

    assert kept
    painters = [frame.f_locals["painter"] for frame in kept]
    still_active = [painter for painter in painters if painter.isActive()]
    for painter in still_active:
        painter.end()
    assert not still_active


SAMPLED_REPAINT = """
import os, sys, threading, time, traceback
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
from tests.test_paint_event_painters import _track_slices

app = QApplication([])
window = QWidget()
window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
layout = QVBoxLayout(window)
layers = [TimelineTrackLayer() for _ in range(3)]
for layer in layers:
    layer.set_visible_range(0, 234)
    layer.set_track_slices(_track_slices())
    layout.addWidget(layer)
window.resize(1600, 900)
window.show()
gui = threading.main_thread().ident

def sample():
    while True:
        traceback.extract_stack(sys._current_frames()[gui])
        time.sleep(0.0005)

threading.Thread(target=sample, daemon=True).start()
timer = QTimer()
timer.timeout.connect(lambda: [layer.update() for layer in layers])
timer.start(0)
QTimer.singleShot(8000, app.quit)
app.exec()
print("survived", flush=True)
os._exit(0)
"""


def test_timeline_repaints_while_another_thread_samples_the_gui_stack():
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)}
    result = subprocess.run([sys.executable, "-c", SAMPLED_REPAINT], cwd=ROOT, env=environment,
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                            creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    assert result.returncode == 0, f"exit code {result.returncode}\n{result.stderr[-2000:]}"
    assert "survived" in result.stdout


def _is_painter(node):
    return isinstance(node, ast.Call) and (
        getattr(node.func, "id", None) in PAINTERS or getattr(node.func, "attr", None) in PAINTERS)


def _unended_painters(function):
    ended = {node.func.value.id for node in ast.walk(function)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr == "end" and isinstance(node.func.value, ast.Name)}
    return [node.lineno for node in ast.walk(function)
            if isinstance(node, ast.Assign) and _is_painter(node.value)
            and not (isinstance(node.targets[0], ast.Name) and node.targets[0].id in ended)]


def test_no_paint_event_leaves_its_painter_to_the_garbage_collector():
    unended = []
    for package in APPLICATION_PACKAGES:
        for path in (ROOT / package).rglob("*.py"):
            if "tests" in path.relative_to(ROOT).parts:
                continue
            source = path.read_text(encoding="utf-8")
            if "paintEvent" not in source:
                continue
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.FunctionDef) and node.name == "paintEvent":
                    unended += [f"{path.relative_to(ROOT).as_posix()}:{line}" for line in _unended_painters(node)]
    assert not unended, "Use `with QPainter(self) as painter:` in: " + ", ".join(unended)
