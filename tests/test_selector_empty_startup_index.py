"""Missing autosave establishes an empty writable index; failed restore does not."""

from types import SimpleNamespace

import pytest

from screen_selector.selector import app as selector_app
from screen_selector.selector.application.frame_bound_image_series_index_service import FrameBoundImageSeriesIndexService
from screen_selector.selector.application.frame_bound_series_capture_controller import FrameBoundSeriesCaptureController
from screen_selector.capture.domain.frame_bound_image_series_index import FrameBoundImageSeriesIndexError
from test_selector_app_autosave_startup import window_factory


def _window(window_factory, loader):
    window = window_factory(SimpleNamespace(load_auto_save=loader))
    service = FrameBoundImageSeriesIndexService()
    service.revoke_project_binding()
    window.frame_bound_series_capture_controller = FrameBoundSeriesCaptureController(window, service, parent=window)
    completed = []
    window.frame_service.complete_startup = lambda *, restore_ok: completed.append(restore_ok)
    return window, service, completed


def test_missing_autosave_initializes_writable_empty_index(window_factory, tmp_path):
    target = tmp_path / "autosave.json"
    window, index, completed = _window(window_factory, lambda: (False, str(target)))

    selector_app._load_autosave_or_start_new_project(window)

    assert completed == [True]
    index.save(target)
    assert not index.index.areas
    assert not window.screenshot_requested


def test_failed_autosave_does_not_reset_revoked_index(window_factory, monkeypatch, tmp_path):
    def fail_load():
        raise RuntimeError("invalid existing project")

    window, index, completed = _window(window_factory, fail_load)
    monkeypatch.setattr(selector_app, "show_non_blocking_message_box", lambda *_a, **_k: None)
    monkeypatch.setattr(window.frame_bound_series_capture_controller, "reset_project_state",
                        lambda: pytest.fail("A failed restore must not reset project data"))

    selector_app._load_autosave_or_start_new_project(window)

    assert completed == [False]
    with pytest.raises(FrameBoundImageSeriesIndexError):
        index.save(tmp_path / "other.json")


def test_failed_empty_initialization_does_not_report_ready(window_factory, monkeypatch):
    window, index, completed = _window(window_factory, lambda: (False, "missing.json"))
    monkeypatch.setattr(selector_app, "show_non_blocking_message_box", lambda *_a, **_k: None)
    monkeypatch.setattr(window.frame_bound_series_capture_controller, "reset_project_state", lambda: False)

    selector_app._load_autosave_or_start_new_project(window)

    assert completed == [False]
    with pytest.raises(FrameBoundImageSeriesIndexError):
        index.require_project_state_available()
