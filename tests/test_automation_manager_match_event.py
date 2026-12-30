"""OCR matches have no measured confidence and must not be reported as 0%."""

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QMainWindow

from automation_runtime.manager_gui.automation_manager.runner import ScriptRunner
from automation_runtime.manager_gui.automation_manager.window import (
    AutomationManagerWindow,
)
from automation_runtime.manager_gui.gui_automation import core


@pytest.fixture
def runner(tmp_path, monkeypatch, qt_application):
    runner = ScriptRunner(tmp_path / "automation.py", run_output_root=tmp_path / "runs")
    runner._active_run_id = f"gui-run-{tmp_path.name}"
    runner._active_gui_session_id = "gui-session-match"
    monkeypatch.setenv("AM_GUI_SESSION_ID", runner._active_gui_session_id)
    monkeypatch.setenv("AM_GUI_RUN_ID", runner._active_run_id)
    return runner


@pytest.mark.parametrize("confidence", [None, 0.0, 0.5])
def test_runner_keeps_unmeasured_confidence_distinct_from_zero(
    runner, capsys, confidence
):
    matches = []
    runner.match_detected.connect(lambda *values: matches.append(values))

    core.emit_match(confidence, 1, 2, 3, 4)
    runner._handle_line(capsys.readouterr().out)

    assert matches == [(confidence, 1, 2, 3, 4)]


def test_runner_still_rejects_confidence_outside_the_range(runner, capsys):
    matches = []
    runner.match_detected.connect(lambda *values: matches.append(values))

    core.emit_match(1.5, 1, 2, 3, 4)
    runner._handle_line(capsys.readouterr().out)

    assert matches == []


@pytest.mark.parametrize("failure", ["path", "decode", "origin"])
def test_runner_suppresses_overlays_after_a_rejected_frame_until_recovery(
    runner, capsys, monkeypatch, failure,
):
    def resolve(path, **_):
        return None if failure == "path" and path == "bad" else path

    def load(path):
        if failure == "decode" and path == "bad":
            return None
        return np.zeros((60, 80, 3), dtype=np.uint8)

    monkeypatch.setattr(runner, "_resolve_event_image_path", resolve)
    monkeypatch.setattr(runner, "_load_image", load)
    monkeypatch.setattr(runner, "_record_gui_event", lambda *_: None)
    monkeypatch.setattr(runner, "_manifest_event_payload", lambda *_, **__: {})
    screens, matches = [], []
    runner.screen_updated.connect(lambda _, description, origin: screens.append(description))
    runner.match_detected.connect(lambda _, x, *rest: matches.append(x))
    core.emit_screen("first", "first")
    core.emit_match(None, 1, 2, 3, 4)
    if failure == "origin":
        core._emit_evt("gui.screen", {"path": "bad", "origin": ["invalid", 0]})
    else:
        core.emit_screen("bad", "bad")
    core.emit_match(None, 2, 2, 3, 4)
    core.emit_match(None, 3, 2, 3, 4)
    core.emit_screen("next", "next")
    core.emit_match(None, 4, 2, 3, 4)
    for line in capsys.readouterr().out.splitlines():
        runner._handle_line(line)
    assert screens == ["first", "next"]
    assert matches == [1, 4]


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
    assert messages[0].startswith("Match")
    assert "(10, 20, 30, 15)" in messages[0]
    assert ("%" in messages[0]) is (confidence is not None)
    assert len(images) == int(has_screen)
    if has_screen:
        assert images[0].any()


@pytest.mark.parametrize("origin", [None, (-120, -30), (400, 300)])
def test_a_match_is_drawn_where_the_frame_shows_it(
    runner, capsys, monkeypatch, origin
):
    """A frame of several monitors or of a region need not start at screen point (0, 0)."""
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
    core.emit_screen("frame.png", origin=origin)
    core.emit_match(None, left + 10, top + 20, 30, 15)
    for line in capsys.readouterr().out.splitlines():
        runner._handle_line(line)

    ys, xs = np.nonzero(images[-1].any(axis=2))
    assert (xs.min(), ys.min()) == (9, 19) and (xs.max(), ys.max()) == (41, 36)
    assert f"({left + 10}, {top + 20}, 30, 15)" in messages[-1]
