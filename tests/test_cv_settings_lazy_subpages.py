"""CV navigation constructs finite subpage owners only when selected."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QSignalBlocker, Signal
from PySide6.QtWidgets import QWidget

from gui.cv_settings_tab import CVSettingsTab
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.state_store import RuntimeDependencySnapshot
from settings_modules.settings_manager import SettingsManager


@pytest.fixture
def manager(tmp_path, monkeypatch, qapp):
    class Translation(QObject):
        language_changed = Signal(str)

    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_args: translation)
    monkeypatch.setattr(RuntimeDependencyService, "load_snapshot", lambda _self: RuntimeDependencySnapshot.empty())
    return SettingsManager(str(tmp_path / "settings.json"))


def test_hidden_subpages_stay_unmounted_and_selection_retains_each_owner(manager, monkeypatch, qtbot):
    created = []

    class Subpage(QWidget):
        settings_changed = Signal()
        runtime_dependencies_requested = Signal(str)

        def __init__(self, settings_manager, parent):
            super().__init__(parent)
            assert settings_manager is manager
            created.append(self)
            self.draft = "unsaved"

        def load_settings(self):
            pass

        def retranslate_ui(self):
            pass

    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_args: Subpage)
    page = CVSettingsTab(manager)
    qtbot.addWidget(page)
    attrs = ("models_tab", "omniparser_tab", "capture_settings_tab", "pipeline_settings_tab")
    assert all(getattr(page, attr) is None for attr in attrs)
    page.get_config()
    page._load_settings()
    page.retranslate_ui()
    assert created == []
    mounted = []
    requested = []
    page.settings_subpage_created.connect(mounted.append)
    page.runtime_dependencies_requested.connect(requested.append)
    page.show()
    for attr in attrs:
        container = page._subpage_containers[attr]
        page.main_tabs.setCurrentWidget(container)
        child = getattr(page, attr)
        assert child.parent() is container
        assert page.select_settings_subpage(attr) is child
        page.main_tabs.setCurrentWidget(page.settings_tab)
        assert page.select_settings_subpage(attr) is child
        assert child.draft == "unsaved"
    assert len(created) == 4 and mounted == list(attrs)
    created[0].runtime_dependencies_requested.emit("ml.runtime")
    assert requested == ["ml.runtime"]
    monkeypatch.setattr(page, "tr", lambda text: "translated: " + text)
    page.retranslate_ui()
    assert all(page.main_tabs.tabText(index).startswith("translated: ") for index in range(5))
    assert len(created) == 4


def test_capture_binding_is_added_on_selection_without_replacing_draft_baselines(manager, qtbot):
    from gui.agent_setting_bindings import register_page, control_target, prepare_commit, sync_committed

    page = CVSettingsTab(manager)
    qtbot.addWidget(page)
    host = SimpleNamespace(settings_manager=manager, cv_settings_tab=page)
    register_page(host, "cv_settings_tab", page)
    main_binding = host._agent_setting_bindings["cv_settings_tab"]
    assert control_target(host, "capture.fps") is None
    prepare_commit(host, {"capture.fps": 25})
    manager.set_setting("capture.fps", 25)
    sync_committed(host, {"capture.fps": 25})
    assert page.capture_settings_tab is None
    editor = page.select_settings_subpage("capture_settings_tab").editor
    assert editor.fps_spin.value() == 25
    assert control_target(host, "capture.fps") is editor.fps_spin
    capture_binding = host._agent_setting_bindings["cv_settings_tab.capture.0"]
    with QSignalBlocker(editor.source_path_edit):
        editor.source_path_edit.setText("unsaved_source")
    page.main_tabs.setCurrentWidget(page.settings_tab)
    page.select_settings_subpage("capture_settings_tab")
    assert host._agent_setting_bindings["cv_settings_tab"] is main_binding
    assert host._agent_setting_bindings["cv_settings_tab.capture.0"] is capture_binding
    patch = {"capture.fps": 26}
    prepare_commit(host, patch)
    manager.set_setting("capture.fps", 26)
    sync_committed(host, patch)
    assert editor.fps_spin.value() == 26
    assert editor.source_path_edit.text() == "unsaved_source"
