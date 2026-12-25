"""Tray navigation preserves project/operation owners without native capture."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from screen_selector.tray import routes
from screen_selector.selector.application import workspace_navigation
from screen_selector.selector.application.recording_control import RecordingState
from screen_selector.selector.main_window import MainWindow
from screen_selector.selector.project_io import service as project_io


class _Startup(QObject):
    startup_completed = Signal(bool)
    startup_pending = False

    def complete(self, ok):
        self.startup_pending = False
        self.startup_completed.emit(ok)


@pytest.fixture
def recent(qtbot, monkeypatch, tmp_path):
    window = QWidget()
    qtbot.addWidget(window)
    window.state = RecordingState.IDLE
    window.unsaved = False
    window.import_pending = False
    window.blocker_reason = ""
    window.recording_state = lambda: window.state
    window.has_unsaved_project_changes = Mock(side_effect=lambda: window.unsaved)

    def save():
        window.unsaved = False
        return True

    window.save_project_for_update = Mock(side_effect=save)
    window.screen_capture_widget = SimpleNamespace(is_media_import_pending=lambda: window.import_pending)
    window.learning_workspace = SimpleNamespace(
        project_operation_blocker=Mock(side_effect=lambda *_: window.blocker_reason))
    current = tmp_path / "current.json"
    current.write_text("{}", encoding="utf-8")
    window.canvas_controller = SimpleNamespace(data_manager=SimpleNamespace(
        current_project_id="current-project", get_auto_save_filepath=lambda: str(tmp_path / "autosave.json")),
                                              current_project_file_path=str(current), _project_generation=0)
    window.frame_service = _Startup(window)
    window.action_handler = SimpleNamespace(main_window_ref=window)
    window.show()
    tray = SimpleNamespace(show_selector_window=Mock(return_value=window),
                           show_notification=Mock(), _cleanup_started=False,
                           _shutdown_admitted=False, selector_window=window)
    load = Mock(return_value=True)
    monkeypatch.setattr(project_io, "open_project_path", load)
    yield tray, window, load, r"X:\Unavailable share\Selected project.screph-project"
    routes.cancel_pending_recent(tray)


def _decide(tray, qtbot, response):
    dialog = tray.selector_window._project_open_question
    assert dialog.objectName() == "projectOpenDecision"
    assert dialog.defaultButton() is dialog.button(QMessageBox.StandardButton.Cancel)
    qtbot.mouseClick(dialog.button(response), Qt.MouseButton.LeftButton)
    assert tray.selector_window._project_open_question is None


def test_clean_recent_project_uses_canonical_loader_and_selected_path(recent):
    tray, window, load, path = recent
    assert routes.open_recent_project(tray, path)
    load.assert_called_once_with(window.action_handler, path)
    window.save_project_for_update.assert_not_called()
    assert getattr(window, "_project_open_question", None) is None


def test_recent_cancel_preserves_unsaved_project(recent, qtbot):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)
    load.assert_not_called()
    _decide(tray, qtbot, QMessageBox.StandardButton.Cancel)
    assert window.canvas_controller.data_manager.current_project_id == "current-project"
    assert window.unsaved
    load.assert_not_called()
    window.save_project_for_update.assert_not_called()


def test_recent_failed_save_never_loads_another_project(recent, qtbot):
    tray, window, load, path = recent
    window.unsaved = True
    window.save_project_for_update.side_effect = lambda: False
    assert routes.open_recent_project(tray, path)
    _decide(tray, qtbot, QMessageBox.StandardButton.Save)
    window.save_project_for_update.assert_called_once_with()
    load.assert_not_called()
    assert window.canvas_controller.data_manager.current_project_id == "current-project"


@pytest.mark.parametrize("response", [QMessageBox.StandardButton.Save, QMessageBox.StandardButton.Discard])
def test_pending_recent_decision_cannot_open_into_changed_project(recent, qtbot, response):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)
    window.canvas_controller.data_manager.current_project_id = "replacement-project"
    _decide(tray, qtbot, response)
    load.assert_not_called()
    window.save_project_for_update.assert_not_called()


def test_recent_save_revalidates_project_identity_after_save_returns(recent, qtbot):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)

    def save_and_replace():
        window.unsaved = False
        window.canvas_controller.data_manager.current_project_id = "replacement-during-save"
        return True

    window.save_project_for_update.side_effect = save_and_replace
    _decide(tray, qtbot, QMessageBox.StandardButton.Save)
    load.assert_not_called()


def test_pending_recent_decision_revalidates_current_data_owner(recent, qtbot):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)
    window.canvas_controller.data_manager = SimpleNamespace(current_project_id="new-owner-project")
    _decide(tray, qtbot, QMessageBox.StandardButton.Discard)
    load.assert_not_called()


def test_pending_recent_decision_revalidates_same_id_new_project_generation(recent, qtbot):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)
    window.canvas_controller._project_generation += 1
    _decide(tray, qtbot, QMessageBox.StandardButton.Discard)
    load.assert_not_called()


@pytest.mark.parametrize("response", [QMessageBox.StandardButton.Save, QMessageBox.StandardButton.Discard])
def test_recent_explicit_choice_then_loads_through_owner(recent, qtbot, response):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)
    load.assert_not_called()
    _decide(tray, qtbot, response)
    load.assert_called_once_with(window.action_handler, path)
    assert window.save_project_for_update.call_count == int(response == QMessageBox.StandardButton.Save)


@pytest.mark.parametrize("blocker", ["starting", "recording", "paused", "stopping", "import", "learning"])
@pytest.mark.parametrize("pending", [False, True])
def test_recent_rechecks_operation_blockers_before_load(recent, qtbot, blocker, pending):
    tray, window, load, path = recent
    if pending:
        window.unsaved = True
        assert routes.open_recent_project(tray, path)
    if blocker == "import":
        window.import_pending = True
    elif blocker == "learning":
        window.blocker_reason = "training still owns project"
    else:
        window.state = RecordingState(blocker)
    if pending:
        _decide(tray, qtbot, QMessageBox.StandardButton.Discard)
    else:
        assert not routes.open_recent_project(tray, path)
    load.assert_not_called()
    tray.show_notification.assert_called_once()
    assert tray.show_notification.call_args.kwargs["severity"] == "warning"
    window.save_project_for_update.assert_not_called()


def test_recent_reuses_pending_dialog_and_keeps_original_selected_target(recent, qtbot):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)
    original = window._project_open_question
    assert not routes.open_recent_project(tray, "another-target")
    assert window._project_open_question is original
    _decide(tray, qtbot, QMessageBox.StandardButton.Discard)
    load.assert_called_once_with(window.action_handler, path)


@pytest.mark.parametrize("flag", ["_cleanup_started", "_shutdown_admitted"])
def test_recent_pending_decision_is_inert_after_shutdown(recent, qtbot, flag):
    tray, window, load, path = recent
    window.unsaved = True
    assert routes.open_recent_project(tray, path)
    setattr(tray, flag, True)
    _decide(tray, qtbot, QMessageBox.StandardButton.Save)
    load.assert_not_called()
    window.save_project_for_update.assert_not_called()


def test_recent_waits_for_startup_publication_before_loading_selected_path(recent):
    tray, window, load, path = recent
    window.frame_service.startup_pending = True
    assert routes.open_recent_project(tray, path)
    load.assert_not_called()
    pending = tray._recent_open_pending
    assert pending["timer"].isSingleShot()
    assert pending["timer"].interval() == 30000
    # Autosave restoration may publish a different project before completion.
    window.canvas_controller.data_manager.current_project_id = "restored-project"
    window.canvas_controller._project_generation += 1
    window.frame_service.complete(True)
    load.assert_called_once_with(window.action_handler, path)
    assert tray._recent_open_pending is None
    window.frame_service.startup_completed.emit(True)
    load.assert_called_once()  # The one-use continuation was disconnected.


def test_startup_recent_latest_request_supersedes_original_frozen_path(recent):
    tray, window, load, path = recent
    window.frame_service.startup_pending = True
    assert routes.open_recent_project(tray, "old-target")
    old_timer = tray._recent_open_pending["timer"]
    assert routes.open_recent_project(tray, path)
    assert not old_timer.isActive()
    load.assert_not_called()
    window.frame_service.complete(True)
    load.assert_called_once_with(window.action_handler, path)


def test_failed_startup_recent_does_not_load_and_revokes_continuation(recent):
    tray, window, load, path = recent
    window.frame_service.startup_pending = True
    assert routes.open_recent_project(tray, path)
    window.frame_service.complete(False)
    load.assert_not_called()
    assert tray._recent_open_pending is None
    window.frame_service.startup_completed.emit(True)
    load.assert_not_called()


@pytest.mark.parametrize("retire", ["closed", "different_owner", "cleanup", "shutdown"])
def test_deferred_recent_never_loads_into_retired_or_shutdown_owner(recent, retire):
    tray, window, load, path = recent
    window.frame_service.startup_pending = True
    assert routes.open_recent_project(tray, path)
    if retire == "closed":
        window._selector_close_accepted = True
    elif retire == "different_owner":
        tray.selector_window = object()
    elif retire == "cleanup":
        tray._cleanup_started = True
    else:
        tray._shutdown_admitted = True
    window.frame_service.complete(True)
    load.assert_not_called()
    assert tray._recent_open_pending is None


def test_deferred_recent_timeout_is_bounded_and_late_startup_cannot_load(recent):
    tray, window, load, path = recent
    window.frame_service.startup_pending = True
    assert routes.open_recent_project(tray, path)
    tray._recent_open_pending["timer"].timeout.emit()
    assert tray._recent_open_pending is None
    assert tray.show_notification.call_args.kwargs["severity"] == "warning"
    window.frame_service.complete(True)
    load.assert_not_called()


def test_cancel_pending_recent_disconnects_before_late_startup(recent):
    tray, window, load, path = recent
    window.frame_service.startup_pending = True
    assert routes.open_recent_project(tray, path)
    routes.cancel_pending_recent(tray)
    window.frame_service.complete(True)
    assert tray._recent_open_pending is None
    load.assert_not_called()


def test_availability_reads_metadata_without_importing_heavy_workspaces(monkeypatch):
    import builtins

    original_import = builtins.__import__
    heavy = {"learning_workspace", "ai_agent", "voice_control", "ide_interaction"}

    def guarded(name, *args, **kwargs):
        assert name.split(".")[0] not in heavy, "availability imported " + name
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    monkeypatch.setattr(routes.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(routes, "supports_native_input", lambda: True)
    monkeypatch.delenv("SCREPH_PRO_AGENT_ENABLED", raising=False)
    monkeypatch.delenv("SCREPH_CODEGEN_ENABLED", raising=False)
    assert all(enabled for enabled, _ in routes.route_availability().values())


@pytest.mark.parametrize("section", ["projects", "learning", "agent", "code", "automation"])
def test_quick_route_uses_public_workspace_entrypoint(section):
    window = SimpleNamespace(open_workspace_section=Mock())
    tray = SimpleNamespace(route_status={section: (True, "")},
                           show_selector_window=Mock(return_value=window))
    routes.open_quick_route(tray, section)
    tray.show_selector_window.assert_called_once_with()
    window.open_workspace_section.assert_called_once_with(section)


def test_unavailable_quick_route_does_not_create_a_workspace():
    tray = SimpleNamespace(route_status={"learning": (False, "missing component")},
                           show_selector_window=Mock(), show_notification=Mock())
    routes.open_quick_route(tray, "learning")
    tray.show_selector_window.assert_not_called()
    assert tray.show_notification.call_args.kwargs["severity"] == "warning"


@pytest.fixture
def navigation(monkeypatch):
    capability = Mock(return_value=True)
    projection = Mock(return_value="")
    monkeypatch.setattr(workspace_navigation, "selector_capability_allowed_for_owner", capability)
    monkeypatch.setattr(workspace_navigation, "program_mode_projection_error", projection)
    window = SimpleNamespace(
        action_handler=SimpleNamespace(open_project_manager=Mock(), open_code_tool=Mock(),
                                       open_automation_manager=Mock()),
        learning_workspace=SimpleNamespace(activate=Mock(), start_training=Mock()),
        _open_agent_workspace_safe=Mock(),
    )
    window.workspace_section_availability = lambda: MainWindow.workspace_section_availability(window)
    window.open_workspace_section = lambda key: MainWindow.open_workspace_section(window, key)
    return window, capability, projection


@pytest.mark.parametrize("section", ["projects", "learning", "agent", "code", "automation"])
def test_public_selector_navigation_uses_existing_owner_without_starting_tasks(navigation, section):
    window, _, _ = navigation
    owners = {"projects": window.action_handler.open_project_manager,
              "learning": window.learning_workspace.activate,
              "agent": window._open_agent_workspace_safe,
              "code": window.action_handler.open_code_tool,
              "automation": window.action_handler.open_automation_manager}
    window.workspace_section_availability()
    assert all(not owner.called for owner in owners.values())
    window.open_workspace_section(section)
    if section == "learning":
        owners[section].assert_called_once_with(open_canvas_sample=False)
    else:
        owners[section].assert_called_once_with()
    assert all(not owner.called for key, owner in owners.items() if key != section)
    window.learning_workspace.start_training.assert_not_called()


def test_public_selector_navigation_enforces_automation_mode_gate(navigation):
    window, capability, _ = navigation
    capability.return_value = False
    allowed, reason = window.workspace_section_availability()["automation"]
    assert not allowed and reason
    with pytest.raises(RuntimeError):
        window.open_workspace_section("automation")
    window.action_handler.open_automation_manager.assert_not_called()
    assert capability.call_args.kwargs["context"] == "WorkspaceNavigation.automation"


@pytest.mark.parametrize("section", ["learning", "agent", "code", "automation"])
def test_failed_mode_projection_blocks_workspace_route(navigation, section):
    window, _, projection = navigation
    projection.return_value = "transition failed"
    assert not window.workspace_section_availability()[section][0]
    assert window.workspace_section_availability()["projects"][0]
    with pytest.raises(RuntimeError):
        window.open_workspace_section(section)
    assert not window._open_agent_workspace_safe.called
    assert not window.learning_workspace.activate.called
    assert not window.action_handler.open_code_tool.called
    assert not window.action_handler.open_automation_manager.called


def test_missing_learning_owner_and_unknown_navigation_are_rejected(navigation):
    window, _, _ = navigation
    window.learning_workspace = None
    assert not window.workspace_section_availability()["learning"][0]
    for section in ("learning", "unknown"):
        with pytest.raises(RuntimeError):
            window.open_workspace_section(section)
