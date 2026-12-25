"""Standalone entry points load QtWebEngine before they create QApplication."""

import ast
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from voice_control.screph_integration import chatgpt_voice, session_runtime

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def calls(monkeypatch):
    recorded = []

    def preload():
        recorded.append("preload")
        return True

    monkeypatch.setattr(chatgpt_voice, "preload_chatgpt_voice_transport", preload)
    monkeypatch.setattr(
        session_runtime, "ScrephVoiceSessionRuntime",
        lambda _settings: SimpleNamespace(close=lambda: recorded.append("close")),
    )
    return recorded


def _application_class(calls):
    class FakeApplication:
        aboutToQuit = SimpleNamespace(connect=lambda _callback: None)

        def __init__(self, _args):
            calls.append("application")

        @staticmethod
        def instance():
            return None

    return FakeApplication


def test_speech_window_preloads_before_application(monkeypatch, calls):
    import gui.theme
    from voice_control.ui import speech_recognition_gui

    monkeypatch.setattr(gui.theme, "configure_platform_darkmode", lambda: None)
    monkeypatch.setattr(speech_recognition_gui, "QApplication", _application_class(calls))

    speech_recognition_gui._ensure_app()

    assert calls == ["preload", "application"]


def test_speech_window_keeps_existing_application(monkeypatch, calls):
    from voice_control.ui import speech_recognition_gui

    existing = object()
    monkeypatch.setattr(
        speech_recognition_gui, "QApplication", SimpleNamespace(instance=lambda: existing),
    )

    assert speech_recognition_gui._ensure_app() is existing
    assert calls == []


def test_tray_preloads_before_application(monkeypatch, calls):
    from screen_selector.tray import app as tray

    monkeypatch.setattr(tray, "QApplication", _application_class(calls))
    monkeypatch.setattr(tray, "_create_default_settings_manager", object)
    monkeypatch.setattr(
        tray, "ScreenSelectorTrayApp",
        lambda _settings, *, voice_session_runtime: SimpleNamespace(run=lambda: 0),
    )

    assert tray.main() == 0
    assert calls == ["preload", "application", "close"]


def test_selector_preloads_before_launch(calls, tmp_path):
    """Run the actual __main__ block; launch_main_window creates QApplication."""
    source = (ROOT / "screen_selector/selector/app.py").read_text(encoding="utf-8")
    block = next(
        node for node in ast.parse(source).body
        if isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'"
    )
    namespace = {
        "os": os,
        "logger": logging.getLogger("selector-standalone-preload"),
        "_standalone_manual_save_dir": lambda: str(tmp_path / "manual"),
        "_resolve_settings_manager": object,
        "launch_main_window": lambda **_kwargs: calls.append("application"),
    }

    exec(compile(ast.Module(body=block.body, type_ignores=[]), "selector-main", "exec"), namespace)

    assert calls == ["preload", "application", "close"]
