from __future__ import annotations

from ui_common import notifications

from types import SimpleNamespace

from screen_selector.selector.application import project_lifecycle_service


class _DataManager:
    def __init__(self):
        self.reset_calls = 0
        self.capture_context = None
        self.save_profile_payload = None
        self.autosave_calls = 0
        self.autosave_result = True
        self.autosave_path = "C:/tmp/autosave_session.json"

    def reset_for_new_project(self):
        self.reset_calls += 1

    def build_capture_context(self):
        return {"source_screenshot_id": "shot_new"}

    def set_current_capture_context(self, payload):
        self.capture_context = dict(payload or {})

    def set_current_save_profile_payload(self, payload):
        self.save_profile_payload = dict(payload or {})

    def save_auto_save_now(self):
        self.autosave_calls += 1
        return self.autosave_result, self.autosave_path


class _Canvas:
    def __init__(self):
        self.features_map = {"feat_1": object()}
        self.feature_matches_map = {"match_1": object()}
        self.edges_map = {}
        self.tree_modules_registry = []
        self.data_manager = _DataManager()
        self.current_project_file_path = "C:/tmp/autosave_session.json"
        self.current_project_name = "autosave_session"
        self.clear_calls = 0
        self.base_images = []

    def clear_all_data(self):
        self.clear_calls += 1
        self.features_map.clear()
        self.feature_matches_map.clear()
        self.edges_map.clear()

    def set_base_image(self, pixmap):
        self.base_images.append(pixmap)

    def tree_modules_for_project(self):
        return list(self.tree_modules_registry)


class _InfoPanel:
    def __init__(self):
        self.calls = []

    def clear_all_displays(self):
        self.calls.append("clear_all_displays")

    def refresh_element_tree(self):
        self.calls.append("refresh_element_tree")


class _FrameCaptureController:
    def __init__(self):
        self.reset_calls = 0
        self.reset_result = True

    def reset_project_state(self):
        self.reset_calls += 1
        return self.reset_result


class _CaptureWidget:
    def __init__(self):
        self.frame_count = 0
        self.project_timeline_state = None
        self.clear_calls = 0
        self.show_calls = 0

    def show_current_frame(self):
        self.show_calls += 1
        return True

    def get_frame_count(self):
        return self.frame_count

    def get_project_timeline_state(self):
        return self.project_timeline_state

    def clear_project_timeline(self):
        self.clear_calls += 1
        self.frame_count = 0
        self.project_timeline_state = None


class _MainWindow:
    def __init__(self, *, unsaved_changes=False):
        self.unsaved_changes = unsaved_changes
        self.canvas_controller = _Canvas()
        self.selection_manager = SimpleNamespace(
            get_all_elements_flat=lambda: [],
            elements={},
        )
        self.info_panel_controller = _InfoPanel()
        self.frame_bound_series_capture_controller = _FrameCaptureController()
        self.screen_capture_widget = _CaptureWidget()
        self.screenshot_service = SimpleNamespace(requests=0)
        self.screenshot_service.request_screenshot = self._request
        self.status_messages = []
        self.clean_calls = 0
        self.dirty_calls = 0
        self.normalized = False
        self.activated = False
        self.project_labels = []

    def _request(self):
        self.screenshot_service.requests += 1

    def update_status_bar(self, message):
        self.status_messages.append(message)

    def mark_clean(self):
        self.clean_calls += 1
        self.unsaved_changes = False

    def mark_dirty(self):
        self.dirty_calls += 1
        self.unsaved_changes = True

    def showNormal(self):
        self.normalized = True

    def activateWindow(self):
        self.activated = True

    def refresh_project_identity(self):
        self.project_labels.append(self.canvas_controller.current_project_name)


class _Handler:
    def __init__(self, main_window):
        self.main_window_ref = main_window
        self.save_calls = 0
        self.save_result = True
        self.reset_save_profile_calls = 0

    def save_elements(self):
        self.save_calls += 1
        return self.save_result

    def reset_save_profile(self):
        self.reset_save_profile_calls += 1


def test_new_project_prompts_for_clean_autosave_with_features(monkeypatch):
    window = _MainWindow(unsaved_changes=False)
    handler = _Handler(window)
    decisions = []

    def _decision(received_handler):
        decisions.append(received_handler)
        return project_lifecycle_service.NEW_PROJECT_DECISION_DISCARD

    monkeypatch.setattr(
        project_lifecycle_service,
        "_prompt_new_project_decision",
        _decision,
    )

    project_lifecycle_service.initiate_new_project(handler)

    assert decisions == [handler]
    assert handler.save_calls == 0
    assert window.screenshot_service.requests == 0


def test_new_project_prompts_for_timeline_only_project(monkeypatch):
    window = _MainWindow(unsaved_changes=False)
    window.canvas_controller.features_map.clear()
    window.canvas_controller.feature_matches_map.clear()
    window.screen_capture_widget.frame_count = 12
    handler = _Handler(window)
    decisions = []

    def _decision(received_handler):
        decisions.append(received_handler)
        return project_lifecycle_service.NEW_PROJECT_DECISION_DISCARD

    monkeypatch.setattr(
        project_lifecycle_service,
        "_prompt_new_project_decision",
        _decision,
    )

    project_lifecycle_service.initiate_new_project(handler)

    assert decisions == [handler]
    assert window.screenshot_service.requests == 0


def test_new_project_save_decision_blocks_failed_save(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    handler.save_result = False
    monkeypatch.setattr(
        project_lifecycle_service,
        "_prompt_new_project_decision",
        lambda _handler: project_lifecycle_service.NEW_PROJECT_DECISION_SAVE,
    )

    project_lifecycle_service.initiate_new_project(handler)

    assert handler.save_calls == 1
    assert window.screenshot_service.requests == 0


def test_new_project_save_decision_creates_empty_project_without_capture(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    monkeypatch.setattr(
        project_lifecycle_service,
        "_prompt_new_project_decision",
        lambda _handler: project_lifecycle_service.NEW_PROJECT_DECISION_SAVE,
    )

    project_lifecycle_service.initiate_new_project(handler)

    assert handler.save_calls == 1
    assert window.screenshot_service.requests == 0


def test_accepted_new_project_quiesces_old_project_before_reset(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    order = []
    monkeypatch.setattr(project_lifecycle_service, "_prompt_new_project_decision",
                        lambda _: project_lifecycle_service.NEW_PROJECT_DECISION_DISCARD)
    monkeypatch.setattr(project_lifecycle_service, "_suspend_project_bound_async_work",
                        lambda *_args, **_kwargs: order.append("suspend"))
    monkeypatch.setattr(project_lifecycle_service, "_apply_project_reset",
                        lambda *_args, **_kwargs: order.append("reset"))
    project_lifecycle_service.initiate_new_project(handler)
    assert order == ["suspend", "reset"]
    assert window.screenshot_service.requests == 0


def test_new_project_reset_clears_features_and_feature_panel():
    window = _MainWindow(unsaved_changes=True)
    window.screen_capture_widget.frame_count = 4
    window.screen_capture_widget.project_timeline_state = {"sources": ["old.mp4"]}
    handler = _Handler(window)

    project_lifecycle_service._apply_project_reset(
        handler, preserve_timeline=False, success_message="Новый проект создан."
    )

    canvas = window.canvas_controller
    assert canvas.clear_calls == 1
    assert canvas.features_map == {}
    assert canvas.feature_matches_map == {}
    assert canvas.base_images == []
    assert canvas.current_project_file_path is None
    assert canvas.current_project_name is None
    assert canvas.data_manager.reset_calls == 1
    assert canvas.data_manager.autosave_calls == 1
    assert window.frame_bound_series_capture_controller.reset_calls == 1
    assert window.screen_capture_widget.clear_calls == 1
    assert window.screen_capture_widget.frame_count == 0
    assert window.screen_capture_widget.project_timeline_state is None
    assert canvas.data_manager.capture_context == {
        "source_screenshot_id": "shot_new"
    }
    assert window.info_panel_controller.calls == [
        "clear_all_displays",
        "refresh_element_tree",
    ]
    assert window.clean_calls == 1
    assert window.dirty_calls == 0
    assert window.project_labels == [None]
    assert handler.reset_save_profile_calls == 1


def test_new_project_reset_marks_dirty_when_autosave_fails(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    window.canvas_controller.data_manager.autosave_result = False
    dialogs = []
    monkeypatch.setattr(
        notifications,
        "critical",
        lambda *args, **kwargs: dialogs.append((args, kwargs)),
    )

    project_lifecycle_service._apply_project_reset(
        handler, preserve_timeline=False, success_message="Новый проект создан."
    )

    canvas = window.canvas_controller
    assert canvas.clear_calls == 1
    assert canvas.features_map == {}
    assert canvas.feature_matches_map == {}
    assert canvas.base_images == []
    assert canvas.data_manager.autosave_calls == 1
    assert window.clean_calls == 0
    assert window.dirty_calls == 1
    assert window.unsaved_changes is True
    assert window.status_messages[-1] == (
        "Проект очищен, но автосохранение не записано."
    )
    assert dialogs


def test_new_project_reset_blocks_when_canvas_full_reset_missing(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    window.canvas_controller.clear_all_data = None
    dialogs = []
    monkeypatch.setattr(
        notifications,
        "critical",
        lambda *args, **kwargs: dialogs.append((args, kwargs)),
    )

    project_lifecycle_service._apply_project_reset(
        handler, preserve_timeline=False, success_message="Новый проект создан."
    )

    canvas = window.canvas_controller
    assert set(canvas.features_map) == {"feat_1"}
    assert set(canvas.feature_matches_map) == {"match_1"}
    assert canvas.clear_calls == 0
    assert canvas.data_manager.reset_calls == 0
    assert canvas.base_images == []
    assert window.info_panel_controller.calls == []
    assert window.clean_calls == 0
    assert window.status_messages == [
        "Не удалось полностью очистить текущий проект."
    ]
    assert dialogs


def test_new_project_reset_blocks_when_capture_timeline_clear_missing(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    window.screen_capture_widget = SimpleNamespace(get_frame_count=lambda: 5)
    dialogs = []
    monkeypatch.setattr(
        notifications,
        "critical",
        lambda *args, **kwargs: dialogs.append((args, kwargs)),
    )

    project_lifecycle_service._apply_project_reset(
        handler, preserve_timeline=False, success_message="Новый проект создан."
    )

    canvas = window.canvas_controller
    assert set(canvas.features_map) == {"feat_1"}
    assert set(canvas.feature_matches_map) == {"match_1"}
    assert canvas.clear_calls == 0
    assert canvas.data_manager.reset_calls == 0
    assert canvas.base_images == []
    assert window.frame_bound_series_capture_controller.reset_calls == 0
    assert window.status_messages == [
        "Не удалось полностью очистить текущий проект."
    ]
    assert dialogs


def test_new_project_reset_blocks_when_frame_capture_reset_fails(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    window.frame_bound_series_capture_controller.reset_result = False
    dialogs = []
    monkeypatch.setattr(
        notifications,
        "critical",
        lambda *args, **kwargs: dialogs.append((args, kwargs)),
    )

    project_lifecycle_service._apply_project_reset(
        handler, preserve_timeline=False, success_message="Новый проект создан."
    )

    assert window.canvas_controller.clear_calls == 0
    assert window.canvas_controller.data_manager.reset_calls == 0
    assert window.canvas_controller.base_images == []
    assert window.frame_bound_series_capture_controller.reset_calls == 1
    assert dialogs


def test_empty_timeline_state_is_not_project_content():
    window = _MainWindow()
    window.canvas_controller.features_map.clear()
    window.canvas_controller.feature_matches_map.clear()
    window.screen_capture_widget.project_timeline_state = {
        "kind": "empty", "sources": [], "clips": [], "frame_count": 0,
        "current_frame": 0, "timeline_id": "empty-project", "timeline_revision": 1,
    }
    assert not project_lifecycle_service.project_has_content(window)
