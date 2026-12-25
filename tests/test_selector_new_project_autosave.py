"""Real Selector composition: New Project must save through every sidecar owner."""
import json
from types import SimpleNamespace

from screen_selector.selector.application import project_lifecycle_service as lifecycle
from screen_selector.selector.application.document_access import DocumentAccess
from screen_selector.selector.application.frame_bound_image_series_index_service import (
    frame_bound_image_series_index_path,
)
from screen_selector.selector.main_window import MainWindow
from settings_modules.settings_manager import SettingsManager
from gui.agent_composition import configure_builtin_agent_ui
import ui_common.agent_ui_hooks as agent_ui_hooks


def test_real_main_window_new_project_autosaves_valid_empty_frame_index(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    settings = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", settings)
    monkeypatch.setattr(agent_ui_hooks, "_hooks", agent_ui_hooks._hooks)
    configure_builtin_agent_ui()
    window = MainWindow(settings_manager=settings, auto_save_base_dir=str(tmp_path / "autosave"),
                        default_save_dir=str(tmp_path / "projects"),
                        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
                        learning_workspace_root=tmp_path / "learning")
    qtbot.addWidget(window)
    try:
        window.frame_service.complete_startup(restore_ok=True)
        document = DocumentAccess(window)
        index = window.frame_bound_image_series_index_service
        capture = {"capture_id": "old-capture", "frame_index": 0,
                   "image_series_entry_id": "old-entry", "bbox": [0, 0, 4, 4]}
        index.add_capture("old-area", capture)
        old_project = tmp_path / "old.json"
        index.save(old_project)
        old_sidecar = frame_bound_image_series_index_path(old_project)
        old_bytes = old_sidecar.read_bytes()
        window.canvas_controller.current_project_file_path = str(old_project)
        window.refresh_project_identity()
        window.mark_dirty()
        before = document.inspect()
        decisions = []
        def discard(handler):
            assert handler is window.action_handler
            decisions.append(True)
            return lifecycle.NEW_PROJECT_DECISION_DISCARD
        monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", discard)

        result = document.new(before["revision"])

        assert result["status"] == "applied" and result["committed"] is True, json.dumps(result)
        assert decisions == [True]
        assert not window.unsaved_changes and window.project_undo_service.is_clean
        assert not index.index.areas
        index.require_project_state_available()
        manager = window.canvas_controller.data_manager
        path = manager.get_auto_save_filepath()
        with open(path, encoding="utf-8") as stream:
            saved = json.load(stream)
        assert saved["project_info"]["project_id"] == result["document"]["project_id"] != before["project_id"]
        assert not saved["gui_elements"] and not saved["image_features"]
        assert not frame_bound_image_series_index_path(path).exists()
        assert old_sidecar.read_bytes() == old_bytes
        # Generic label refresh after the successful unsaved reset must remain
        # a projection, and a second actual autosave must still be accepted.
        window.refresh_project_identity()
        assert manager.save_auto_save_now()[0]
        index.require_project_state_available()
    finally:
        window._closing_for_update = True
        window.close()
