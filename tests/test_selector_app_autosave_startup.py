from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer

from screen_selector.selector import app as selector_app
from screen_selector.selector.application import project_timeline_state_service as timeline_service


class _Signal:
    def __init__(self):
        self.emits = 0

    def emit(self):
        self.emits += 1


class _MainWindow(QObject):
    def __init__(self, data_manager):
        super().__init__()
        self.info_refresh_calls = 0
        self.feature_refresh_calls = 0
        self.elements_tab_calls = 0
        self.canvas_update_calls = 0
        info_view = SimpleNamespace(show_elements_tab=self._show_elements_tab)
        self.info_panel_controller = SimpleNamespace(
            view=info_view,
            refresh_element_tree=self._refresh_element_tree,
        )
        self.canvas_controller = SimpleNamespace(
            data_manager=data_manager,
            current_project_file_path=None,
            current_project_name=None,
            project_data_loaded=_Signal(),
            update_view=self._update_canvas,
        )
        load_auto_save = data_manager.load_auto_save

        def load_committed_autosave():
            loaded, path = load_auto_save()
            if loaded:
                # The persistence owner commits identity and emits the signal;
                # the startup adapter must not publish a second load event.
                self.canvas_controller.current_project_file_path = path
                self.canvas_controller.current_project_name = Path(path).stem
                self.canvas_controller.project_data_loaded.emit()
            return loaded, path

        data_manager.load_auto_save = load_committed_autosave
        self.screenshot_requested = False
        self.cleaned = False
        self.status_message = ""
        self.screenshot_service = SimpleNamespace(
            request_screenshot=self._request_screenshot,
        )
        self.frame_count = 0
        self.restored_frames = 0
        self.restore_result = (True, "")
        self.startup_calls = []
        self.imported_timeline = None
        self.screen_capture_widget = SimpleNamespace(
            get_frame_count=lambda: self.frame_count,
            is_media_import_pending=lambda: False,
            is_acquiring_frames=lambda: False,
            clear_project_timeline=self._clear_timeline,
            restore_project_timeline_state=self._import_timeline,
            report_project_timeline_restore_failure=lambda _message: None,
        )
        self.frame_service = SimpleNamespace(complete_startup=self._complete_startup, startup_pending=True)
        self.frame_bound_series_capture_controller = SimpleNamespace(reset_project_state=lambda: True)

    def _clear_timeline(self):
        self.startup_calls.append("clear_timeline")
        self.frame_count = 0

    def _import_timeline(self, state):
        self.imported_timeline = state
        self.frame_count = state.frame_count
        return True

    def _complete_startup(self, *, restore_ok):
        self.startup_calls.append("finish_startup")
        self.frame_service.startup_pending = False

    def _request_screenshot(self):
        self.startup_calls.append("screenshot")
        self.screenshot_requested = True

    def mark_clean(self):
        self.cleaned = True

    def update_status_bar(self, message):
        self.status_message = message

    def _refresh_element_tree(self):
        self.info_refresh_calls += 1

    def _show_elements_tab(self):
        self.elements_tab_calls += 1

    def _update_canvas(self):
        self.canvas_update_calls += 1


@pytest.fixture
def window_factory(qapp):
    windows = []

    def create(data_manager):
        window = _MainWindow(data_manager)
        windows.append(window)
        return window

    yield create
    for window in windows:
        window._selector_close_accepted = True
        window.deleteLater()
        QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)


def _saved_project_path(tmp_path):
    project = tmp_path / "autosave_session.json"
    project.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
    return str(project)


def test_startup_loads_selector_autosave_instead_of_requesting_new_screenshot(window_factory, tmp_path):
    project = _saved_project_path(tmp_path)
    data_manager = SimpleNamespace(
        load_auto_save=lambda: (True, project),
    )
    window = window_factory(data_manager)
    window.restored_frames = 3

    selector_app._load_autosave_or_start_new_project(window)

    assert window.canvas_controller.current_project_file_path == project
    assert window.canvas_controller.current_project_name == "autosave_session"
    assert window.canvas_controller.project_data_loaded.emits == 1
    assert window.cleaned is True
    assert window.screenshot_requested is False
    assert window.info_refresh_calls >= 1
    assert window.feature_refresh_calls == 0
    assert window.elements_tab_calls >= 1
    assert window.canvas_update_calls >= 1
    assert sorted(timer.interval() for timer in window.findChildren(QTimer)) == [0, 150]
    assert window.startup_calls == ["clear_timeline", "finish_startup"]


def test_startup_empty_project_does_not_request_screenshot(window_factory):
    data_manager = SimpleNamespace(
        load_auto_save=lambda: (False, "C:/tmp/autosave_session.json"),
    )
    window = window_factory(data_manager)

    selector_app._load_autosave_or_start_new_project(window)

    assert window.canvas_controller.current_project_file_path is None
    assert window.screenshot_requested is False
    assert window.startup_calls == ["finish_startup"]
    assert not window.findChildren(QTimer)


def test_startup_autosave_error_notifies_without_blocking_new_project(monkeypatch, window_factory):
    def raise_load_error():
        raise RuntimeError("broken autosave")

    data_manager = SimpleNamespace(load_auto_save=raise_load_error)
    window = window_factory(data_manager)
    notifications = []
    monkeypatch.setattr(
        selector_app,
        "show_non_blocking_message_box",
        lambda _parent, **kwargs: notifications.append(kwargs),
    )
    selector_app._load_autosave_or_start_new_project(window)

    assert window.screenshot_requested is False
    assert len(notifications) == 1
    assert notifications[0]["title"] == "Ошибка автосохранения"
    assert "broken autosave" in notifications[0]["text"]
    assert window.startup_calls == ["finish_startup"]


def test_selector_autosave_dir_uses_runtime_data_root(tmp_path, monkeypatch):
    calls = []

    def fake_get_runtime_file(*parts):
        calls.append(parts)
        return tmp_path.joinpath(*parts)

    monkeypatch.setattr(selector_app, "get_runtime_file", fake_get_runtime_file)

    assert selector_app._selector_autosave_results_dir() == str(
        tmp_path / "projects" / "autosave"
    )
    assert calls == [()]


def test_portable_empty_workspace_does_not_request_desktop_capture(monkeypatch, window_factory):
    window = window_factory(SimpleNamespace(load_auto_save=lambda: (False, "")))
    selector_app._load_autosave_or_start_new_project(window)
    assert not window.screenshot_requested
    assert window.canvas_controller.current_project_file_path is None


def test_startup_never_restores_unowned_global_capture_when_project_is_absent(window_factory):
    window = window_factory(SimpleNamespace(load_auto_save=lambda: (False, "")))
    window.restored_frames = 4
    selector_app._load_autosave_or_start_new_project(window)
    assert window.frame_count == 0
    assert window.startup_calls == ["finish_startup"]
    assert not window.screenshot_requested


def test_startup_loaded_project_with_empty_timeline_never_captures(window_factory, tmp_path):
    project = _saved_project_path(tmp_path)
    window = window_factory(SimpleNamespace(load_auto_save=lambda: (True, project)))
    selector_app._load_autosave_or_start_new_project(window)
    assert not window.screenshot_requested
    assert window.canvas_controller.current_project_file_path == project
    assert window.cleaned


def test_startup_prefers_exact_project_timeline_and_its_selected_frame(window_factory, monkeypatch, tmp_path):
    state = SimpleNamespace(kind="recorded", frame_count=3, current_frame=2)
    monkeypatch.setattr(timeline_service, "read_project_timeline_state", lambda _: state)
    monkeypatch.setattr(timeline_service, "missing_project_timeline_source_paths", lambda _: ())
    window = window_factory(SimpleNamespace(load_auto_save=lambda: (True, _saved_project_path(tmp_path))))
    selector_app._load_autosave_or_start_new_project(window)
    assert window.imported_timeline is state
    assert window.startup_calls == ["clear_timeline", "finish_startup"]
    assert not window.screenshot_requested


def test_startup_missing_saved_source_does_not_fall_back_to_another_timeline(window_factory, monkeypatch, tmp_path):
    monkeypatch.setattr(timeline_service, "read_project_timeline_state", lambda _: object())
    monkeypatch.setattr(timeline_service, "missing_project_timeline_source_paths", lambda _: ("missing.png",))
    notices = []
    monkeypatch.setattr(timeline_service, "show_non_blocking_message_box", lambda *_, **kw: notices.append(kw))
    window = window_factory(SimpleNamespace(load_auto_save=lambda: (True, _saved_project_path(tmp_path))))
    selector_app._load_autosave_or_start_new_project(window)
    assert window.startup_calls == ["clear_timeline", "finish_startup"]
    assert not window.screenshot_requested
    assert "missing.png" in notices[0]["text"]


@pytest.mark.parametrize("startup_pending", [False, True])
def test_project_loaded_handler_restores_automatically_only_outside_startup(monkeypatch, startup_pending):
    from unittest.mock import Mock
    from screen_selector.selector import main_window as main_window_module

    offer = Mock()
    refresh = Mock()
    monkeypatch.setattr(main_window_module, "restore_project_timeline_state", offer)
    monkeypatch.setattr(main_window_module, "refresh_after_project_load", refresh)
    window = SimpleNamespace(
        _register_history_for_current_project=Mock(), _sync_capture_widget_project_context=Mock(),
        frame_bound_series_capture_controller=SimpleNamespace(reset_project_state=Mock(return_value=True)),
        frame_bound_image_series_index_service=SimpleNamespace(load=Mock()),
        canvas_controller=SimpleNamespace(
            current_project_file_path="project.json",
            data_manager=SimpleNamespace(record_project_load_projection_warning=Mock()),
        ),
        screen_capture_widget=SimpleNamespace(refresh_frame_bound_series_markers=Mock()),
        action_handler=SimpleNamespace(refresh_save_profile_from_project=Mock()),
        frame_service=SimpleNamespace(startup_pending=startup_pending),
    )
    main_window_module.MainWindow._handle_project_data_loaded(window)
    window.canvas_controller.data_manager.record_project_load_projection_warning.assert_not_called()
    refresh.assert_called_once_with(window)
    assert offer.call_count == (0 if startup_pending else 1)


def test_selector_standalone_manual_save_dir_stays_under_runtime_data_root(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        selector_app,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )

    assert selector_app._standalone_manual_save_dir() == str(
        tmp_path
        / "projects"
        / "autosave"
        / "standalone_manual_saves"
    )
