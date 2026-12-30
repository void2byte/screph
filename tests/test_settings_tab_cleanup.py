from pathlib import Path

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication

from gui.settings_tab import SettingsTab
from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import cleanup_translation_manager, get_translation_manager


@pytest.fixture(autouse=True)
def _dispose_settings_tabs(qapp):
    yield
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, SettingsTab):
            widget.close()
            widget.deleteLater()
    QCoreApplication.sendPostedEvents(
        None,
        QEvent.Type.DeferredDelete,
    )
    qapp.processEvents()
    cleanup_translation_manager()
    SettingsManager._instance = None


def test_settings_tab_removes_legacy_logging_and_paths_groups(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)

    tab = SettingsTab(settings_manager)

    assert not hasattr(tab, "log_group")
    assert not hasattr(tab, "paths_group")
    assert hasattr(tab, "theme_group")
    assert hasattr(tab, "language_group")
    assert hasattr(tab, "updates_widget")
    assert tab.updates_widget.check_updates_button.isEnabled()
    assert tab._program_mode_owner() is None
    assert not tab.program_mode_tab._mode_buttons["gui_automation"].isEnabled()
    assert not tab.program_mode_tab._mode_buttons["industrial"].isEnabled()
    assert not tab.program_mode_tab._mode_buttons["uav"].isEnabled()
    assert tab.get_config() == {}


def test_general_settings_buttons_start_and_stop_direct_playback(monkeypatch, tmp_path, qtbot):
    from PySide6.QtCore import QObject, Signal

    class Player(QObject):
        state_changed = Signal(bool, str)
        busy = False
        message = ''
        starts = []
        stops = 0

        def start(self, ids, settings):
            self.starts.append((ids, settings))
            self.state_changed.emit(True, 'Playing')

        def stop(self):
            self.stops += 1

    monkeypatch.setenv('SCREPH_CONFIG_DIR', str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    manager = SettingsManager.instance()
    player = Player()
    get_translation_manager(manager)
    monkeypatch.setattr('application_test_lab.demo_playback.demonstration_playback', lambda: player)
    monkeypatch.setattr('gui.demonstration_settings.missing_demo_assets', lambda: ())
    tab = SettingsTab(manager)
    tab.show()
    before = set(QApplication.topLevelWidgets())
    group = tab.demonstrations_group
    group.run_button.click()
    assert player.starts == [(('demo.program-overview',), manager)]
    assert not group.run_button.isEnabled()
    assert group.stop_button.isVisible()
    assert set(QApplication.topLevelWidgets()) == before
    group.stop_button.click()
    assert player.stops == 1


def test_theme_selection_does_not_depend_on_translated_labels(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    manager = SettingsManager.instance()
    get_translation_manager(manager)
    tab = SettingsTab(manager)
    tab.theme_combo.setCurrentIndex(0)
    applied = []
    monkeypatch.setattr(tab, "_apply_color_scheme", applied.append)
    for index, label in enumerate(("系统", "浅色", "深色")):
        tab.theme_combo.setItemText(index, label)
    for index, mode in ((1, "light"), (2, "dark"), (0, "system")):
        tab.theme_combo.setCurrentIndex(index)
        assert tab._view_model.theme == mode
        assert type(tab._view_model).load(manager).theme == mode
        assert applied[-1] == mode


def test_settings_tab_prefers_live_selector_for_program_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)
    live_selector = object()
    tab = SettingsTab(
        settings_manager,
        active_element_selector_provider=lambda: live_selector,
    )

    assert tab._program_mode_owner() is live_selector


def test_settings_tab_uses_injected_settings_manager_boundary():
    source = Path("gui/settings_tab.py").read_text(encoding="utf-8")

    assert source.count("SettingsManager.instance()") == 0
    assert "require_settings_manager(" in source
    assert "settings_manager.get_setting" not in source
    assert "settings_manager.set_setting" not in source
    assert "get_translation_manager(self.settings_manager)" in source


def test_main_window_injects_settings_manager_into_simple_settings_tabs():
    main_window = Path("gui/main_window.py").read_text(encoding="utf-8")
    app_source = Path("gui/app.py").read_text(encoding="utf-8")
    tray_tab = Path("gui/tray_app_tab.py").read_text(encoding="utf-8")
    yolo_tab = Path("gui/yolo_models_tab.py").read_text(encoding="utf-8")
    logging_tab = Path("gui/logging_settings_tab.py").read_text(encoding="utf-8")
    ide_tab = Path("gui/ide_interaction_tab.py").read_text(encoding="utf-8")
    cv_tab = Path("gui/cv_settings_tab.py").read_text(encoding="utf-8")

    assert "TrayAppTab(self.settings_manager)" in main_window
    assert "YoloModelsTab(self.settings_manager)" in main_window
    assert "LoggingSettingsTab(self.settings_manager)" in main_window
    assert "IdeInteractionTab(self.settings_manager)" in main_window
    assert "CVSettingsTab(self.settings_manager)" in main_window
    assert tray_tab.count("SettingsManager.instance()") == 0
    assert yolo_tab.count("SettingsManager.instance()") == 0
    assert logging_tab.count("SettingsManager.instance()") == 0
    assert ide_tab.count("SettingsManager.instance()") == 0
    assert cv_tab.count("SettingsManager.instance()") == 0
    assert "settings_manager.get_setting" not in app_source
    assert "settings_manager.set_setting" not in app_source
    assert "settings_manager.get_setting" not in main_window
    assert "settings_manager.set_setting" not in main_window
    assert "settings_manager.get_setting" not in tray_tab
    assert "settings_manager.set_setting" not in tray_tab
    assert "settings_manager.get_setting" not in ide_tab
    assert "settings_manager.set_setting" not in ide_tab
    assert "settings_manager.get_setting" not in yolo_tab
    assert "settings_manager.set_setting" not in yolo_tab


def test_secondary_helpers_do_not_read_settings_singleton_for_theme_or_cv_help():
    theme_source = Path("gui/theme.py").read_text(encoding="utf-8")
    cv_help_source = Path("screen_selector/cv/panel/help.py").read_text(
        encoding="utf-8"
    )
    point_prompt_candidate_source = Path(
        "screen_selector/cv/point_prompt_candidate.py"
    ).read_text(encoding="utf-8")
    point_prompt_controls_source = Path(
        "screen_selector/cv/panel/point_prompt_controls.py"
    ).read_text(encoding="utf-8")
    selector_code_tool_source = Path(
        "screen_selector/selector/application/code_tool_service.py"
    ).read_text(encoding="utf-8")
    selector_tools_panel_source = Path(
        "screen_selector/selector/ui/tools/panel.py"
    ).read_text(encoding="utf-8")
    selector_actions_source = Path("screen_selector/selector/actions.py").read_text(
        encoding="utf-8"
    )
    capture_settings_source = Path(
        "screen_selector/capture/domain/capture_settings.py"
    ).read_text(encoding="utf-8")
    cv_capture_tab_source = Path(
        "gui/cv_settings_tabs/capture_settings_tab.py"
    ).read_text(encoding="utf-8")
    cv_omniparser_tab_source = Path(
        "gui/cv_settings_tabs/omniparser_models_tab.py"
    ).read_text(encoding="utf-8")
    cv_models_tab_source = Path("gui/cv_settings_tabs/models_tab.py").read_text(
        encoding="utf-8"
    )
    cv_pipeline_tab_source = Path(
        "gui/cv_settings_tabs/pipeline_settings_tab.py"
    ).read_text(encoding="utf-8")
    cv_pipeline_editor_source = Path(
        "screen_selector/cv/pipeline/ui/editor_widget.py"
    ).read_text(encoding="utf-8")
    selector_main_window_source = Path(
        "screen_selector/selector/main_window.py"
    ).read_text(encoding="utf-8")
    selector_app_source = Path("screen_selector/selector/app.py").read_text(
        encoding="utf-8"
    )
    automation_theme_source = Path(
        "automation_runtime/manager_gui/automation_manager/config/theme_integration.py"
    ).read_text(encoding="utf-8")
    automation_window_source = Path(
        "automation_runtime/manager_gui/automation_manager/window.py"
    ).read_text(encoding="utf-8")
    tray_app_source = Path("screen_selector/tray/app.py").read_text(
        encoding="utf-8"
    )
    auto_tune_config_source = Path("vision/auto_tune/config.py").read_text(
        encoding="utf-8"
    )
    auto_tune_base_source = Path("vision/auto_tune/base.py").read_text(
        encoding="utf-8"
    )
    yolo_config_source = Path("vision/cv_algorithms/yolo_config.py").read_text(
        encoding="utf-8"
    )
    sam_inference_source = Path("vision/sam/sam_inference.py").read_text(
        encoding="utf-8"
    )
    yolo_segmentation_source = Path(
        "vision/cv_algorithms/segmentation.py"
    ).read_text(encoding="utf-8")
    settings_applicator_source = Path(
        "settings_modules/settings_applicator.py"
    ).read_text(encoding="utf-8")
    hotkey_applicator_source = Path(
        "settings_modules/applicators/hotkeys.py"
    ).read_text(encoding="utf-8")
    notification_applicator_source = Path(
        "settings_modules/applicators/notifications.py"
    ).read_text(encoding="utf-8")
    selector_applicator_source = Path(
        "settings_modules/applicators/selector.py"
    ).read_text(encoding="utf-8")
    voice_applicator_source = Path(
        "settings_modules/applicators/voice.py"
    ).read_text(encoding="utf-8")
    file_applicator_source = Path(
        "settings_modules/applicators/files.py"
    ).read_text(encoding="utf-8")
    settings_tab_source = Path("gui/settings_tab.py").read_text(encoding="utf-8")
    tray_tab_source = Path("gui/tray_app_tab.py").read_text(encoding="utf-8")
    logging_tab_source = Path("gui/logging_settings_tab.py").read_text(
        encoding="utf-8"
    )
    ide_tab_source = Path("gui/ide_interaction_tab.py").read_text(
        encoding="utf-8"
    )
    yolo_tab_source = Path("gui/yolo_models_tab.py").read_text(encoding="utf-8")

    checked = [
        theme_source,
        cv_help_source,
        point_prompt_candidate_source,
        point_prompt_controls_source,
        selector_code_tool_source,
        selector_tools_panel_source,
        selector_actions_source,
        capture_settings_source,
        cv_capture_tab_source,
        cv_omniparser_tab_source,
        cv_models_tab_source,
        cv_pipeline_tab_source,
    ]
    for source in checked:
        assert "settings_modules.settings_manager" not in source
        assert "SettingsManager.instance" not in source
    assert "settings_manager.get_setting" not in cv_models_tab_source
    assert "settings_manager.set_setting" not in cv_models_tab_source
    assert "settings_manager.get_setting" not in cv_pipeline_tab_source
    assert "settings_manager.set_setting" not in cv_pipeline_tab_source
    assert "get_setting(" not in cv_pipeline_editor_source
    assert "set_setting(" not in cv_pipeline_editor_source

    assert "sys.path.insert" not in selector_main_window_source
    assert "sys.path.insert" not in selector_app_source
    assert selector_main_window_source.count("SettingsManager.instance()") == 0
    assert selector_app_source.count("SettingsManager.instance()") == 1
    assert "sys.path.insert" not in tray_app_source
    assert tray_app_source.count("SettingsManager.instance()") == 1
    for source in (automation_theme_source, automation_window_source):
        assert "settings_modules.settings_manager" not in source
        assert "SettingsManager.instance" not in source
    assert "settings_manager.get_setting" not in automation_window_source
    assert "settings_manager.set_setting" not in automation_window_source

    for source in (
        settings_tab_source,
        tray_tab_source,
        logging_tab_source,
        ide_tab_source,
        yolo_tab_source,
        settings_applicator_source,
        hotkey_applicator_source,
        notification_applicator_source,
        selector_applicator_source,
        voice_applicator_source,
        file_applicator_source,
    ):
        assert "settings_modules.settings_manager" not in source
        assert "SettingsManager.instance" not in source
    assert "SelectionStyleSettings" not in settings_applicator_source
    assert ".applicators import (" in settings_applicator_source

    for source in (
        auto_tune_config_source,
        auto_tune_base_source,
        yolo_config_source,
        sam_inference_source,
        yolo_segmentation_source,
    ):
        assert "settings_modules.settings_manager" not in source
        assert "SettingsManager.instance" not in source


def test_cv_model_status_labels_are_plain_text(qtbot, tmp_path, monkeypatch):
    from unittest.mock import Mock
    from gui.cv_settings_tabs import omniparser_models_tab as omni

    cv_models_tab_source = Path("gui/cv_settings_tabs/models_tab.py").read_text(
        encoding="utf-8"
    )

    assert "status_label.setTextFormat(Qt.TextFormat.PlainText)" in cv_models_tab_source
    page = omni.OmniParserModelsTab(SettingsManager(str(tmp_path / "settings.json")))
    qtbot.addWidget(page)
    assert page.status_label.textFormat() == Qt.TextFormat.PlainText
    assert page.ml_runtime_status_label.textFormat() == Qt.TextFormat.PlainText

    translation = Mock()
    translation.translate.return_value = "<model> & example\nline"
    monkeypatch.setattr(omni, "QCoreApplication", translation)
    page.populate_models_table()
    first = next(iter(omni.OMNIPARSER_MODELS.values()))
    translation.translate.assert_any_call("VisionMessages", first.description)
    assert page.models_table.item(0, 0).toolTip() == "<qt>&lt;model&gt; &amp; example<br>line</qt>"
