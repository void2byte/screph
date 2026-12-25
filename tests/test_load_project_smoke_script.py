"""Project path and exit codes of the scripts/test_load_project.py smoke."""

import importlib.util
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "test_load_project.py"


@pytest.fixture
def smoke():
    spec = importlib.util.spec_from_file_location("load_project_smoke", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(smoke, monkeypatch, project_json, window):
    callbacks = []
    monkeypatch.setattr(
        smoke, "QTimer",
        SimpleNamespace(singleShot=lambda _delay, callback: callbacks.append(callback)),
    )

    def run_event_loop():
        for callback in callbacks:
            callback()
        return 0

    return smoke._run_project_load(
        app=SimpleNamespace(exec=run_event_loop, quit=lambda: None),
        default_save_dir="",
        project_json=os.fspath(project_json),
        launch_main_window=lambda **_kwargs: window,
        logger=logging.getLogger("test_load_project_smoke_script"),
        settings_manager=None,
        voice_session_runtime=None,
    )


def _window(load_result):
    return SimpleNamespace(
        canvas_controller=SimpleNamespace(load_project=lambda _path: load_result),
        close=lambda: None,
    )


@pytest.mark.parametrize(("load_result", "expected"), [(True, 0), (False, 5)])
def test_exit_code_reports_the_load_result(
    smoke, monkeypatch, tmp_path, load_result, expected
):
    project = tmp_path / "autosave_session.json"
    project.write_text("{}", encoding="utf-8")

    assert _run(smoke, monkeypatch, project, _window(load_result)) == expected


def test_exit_code_reports_a_window_that_did_not_open(smoke, monkeypatch, tmp_path):
    project = tmp_path / "autosave_session.json"
    project.write_text("{}", encoding="utf-8")

    assert _run(smoke, monkeypatch, project, None) == 3


def test_exit_code_reports_a_missing_autosave(smoke, monkeypatch, tmp_path):
    missing = tmp_path / "autosave_session.json"

    assert _run(smoke, monkeypatch, missing, _window(True)) == 4


def test_smoke_loads_the_autosave_written_by_the_selector(
    smoke, monkeypatch, tmp_path
):
    from screen_selector import autosave_settings
    from settings_modules.settings_manager import SettingsManager
    from voice_control.screph_integration import session_runtime

    configured = tmp_path / "configured"
    settings = SimpleNamespace(
        get_setting=lambda key, _default, **_kwargs: {
            "ui.auto_save_path": os.fspath(configured)
        }[key]
    )
    monkeypatch.setattr(
        autosave_settings, "default_selector_autosave_path",
        lambda: os.fspath(tmp_path / "default"),
    )
    monkeypatch.setattr(SettingsManager, "instance", staticmethod(lambda: settings))
    monkeypatch.setattr(
        session_runtime, "ScrephVoiceSessionRuntime",
        lambda _settings: SimpleNamespace(close=lambda: None),
    )
    monkeypatch.setattr(
        smoke, "QApplication", SimpleNamespace(instance=lambda: object())
    )
    received = {}
    monkeypatch.setattr(
        smoke, "_run_project_load", lambda **kwargs: received.update(kwargs) or 0
    )

    assert smoke.main() == 0
    assert Path(received["project_json"]) == configured / "autosave_session.json"
    assert Path(received["default_save_dir"]) == (
        tmp_path / "default" / "standalone_manual_saves"
    )
