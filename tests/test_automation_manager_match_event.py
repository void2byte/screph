"""OCR matches have no measured confidence and must not be reported as 0%."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QMainWindow

from automation_runtime.manager_gui.automation_manager.runner import ScriptRunner
from automation_runtime.manager_gui.automation_manager.window import (
    AutomationManagerWindow,
)


def _runner(tmp_path):
    runner = ScriptRunner(tmp_path / "automation.py", run_output_root=tmp_path / "runs")
    runner._active_run_id = "gui-run-match"
    runner._active_gui_session_id = "gui-session-match"
    return runner


@pytest.mark.parametrize(
    ("fields", "expected"),
    [({}, None), ({"confidence": 0.0}, 0.0), ({"confidence": 0.5}, 0.5)],
)
def test_runner_keeps_unmeasured_confidence_distinct_from_zero(
    tmp_path, qt_application, fields, expected
):
    runner = _runner(tmp_path)
    matches = []
    runner.match_detected.connect(lambda *values: matches.append(values))

    event = {"type": "match", "x": 1, "y": 2, "w": 3, "h": 4, **fields}
    runner._handle_line("EVT " + json.dumps(event))

    assert matches == [(expected, 1, 2, 3, 4)]


def test_runner_still_rejects_confidence_outside_the_range(tmp_path, qt_application):
    runner = _runner(tmp_path)
    matches = []
    runner.match_detected.connect(lambda *values: matches.append(values))

    event = {"type": "match", "x": 1, "y": 2, "w": 3, "h": 4, "confidence": 1.5}
    runner._handle_line("EVT " + json.dumps(event))

    assert matches == []


@pytest.mark.parametrize("has_screen", [False, True])
@pytest.mark.parametrize("confidence", [None, 0.5])
def test_window_shows_a_percentage_only_for_measured_matches(
    qt_application, has_screen, confidence
):
    window = AutomationManagerWindow.__new__(AutomationManagerWindow)
    QMainWindow.__init__(window)
    messages = []
    images = []
    window.log_panel = SimpleNamespace(log=messages.append)
    window.screen_preview = SimpleNamespace(
        set_image=lambda image, _description: images.append(image)
    )
    window._last_screen_image = (
        np.zeros((60, 60, 3), dtype=np.uint8) if has_screen else None
    )

    window._on_match_detected(confidence, 10, 20, 30, 15)

    assert len(messages) == 1
    assert "(10, 20, 30, 15)" in messages[0]
    assert ("%" in messages[0]) is (confidence is not None)
    assert len(images) == int(has_screen)
    if has_screen:
        assert images[0].any()


@pytest.mark.parametrize("origin", [None, (-120, -30), (400, 300)])
def test_a_match_is_drawn_where_the_frame_shows_it(
    tmp_path, qt_application, monkeypatch, origin
):
    """A frame of several monitors or of a region need not start at screen point (0, 0)."""
    runner = _runner(tmp_path)
    monkeypatch.setattr(runner, "_resolve_event_image_path", lambda path, **_: path)
    monkeypatch.setattr(
        runner, "_load_image", lambda _path: np.zeros((60, 80, 3), dtype=np.uint8)
    )
    monkeypatch.setattr(runner, "_record_gui_event", lambda *_: None)
    monkeypatch.setattr(runner, "_manifest_event_payload", lambda *_, **__: {})
    window = AutomationManagerWindow.__new__(AutomationManagerWindow)
    QMainWindow.__init__(window)
    messages, images = [], []
    window.log_panel = SimpleNamespace(log=messages.append)
    window.screen_preview = SimpleNamespace(
        set_image=lambda image, _description: images.append(image)
    )
    runner.screen_updated.connect(window._on_screen_updated)
    runner.match_detected.connect(window._on_match_detected)

    left, top = origin or (0, 0)
    screen = {"type": "screen", "path": "frame.png"}
    if origin is not None:
        screen["origin"] = list(origin)
    match = {"type": "match", "x": left + 10, "y": top + 20, "w": 30, "h": 15}
    for event in (screen, match):
        runner._handle_line("EVT " + json.dumps(event))

    ys, xs = np.nonzero(images[-1].any(axis=2))
    assert (xs.min(), ys.min()) == (9, 19) and (xs.max(), ys.max()) == (41, 36)
    assert f"({left + 10}, {top + 20}, 30, 15)" in messages[-1]
