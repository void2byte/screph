"""Actual manual persistence signals retain explicit origin and group writes."""

import pytest
from PySide6.QtCore import QObject, Qt, Signal

from settings_modules.change_history import current_settings_change, get_settings_history, settings_change
from settings_modules.settings_manager import SettingsManager


@pytest.fixture
def manager(tmp_path, monkeypatch, qapp):
    class Translation(QObject):
        language_changed = Signal(str)

    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_args: translation)
    return SettingsManager(str(tmp_path / "settings.json"))


def test_real_tray_checkbox_is_user_and_hydration_is_not(manager, qtbot):
    from gui.tray_app_tab import TrayAppTab

    page = TrayAppTab(manager)
    qtbot.addWidget(page)
    history = get_settings_history(manager)
    page.load_config({})
    assert history.list_changes(actor="user") == []
    before = page.status_icon_checkbox.isChecked()
    page.show()
    qtbot.keyClick(page.status_icon_checkbox, Qt.Key.Key_Space)
    rows = history.list_changes(actor="user")
    assert len(rows) == 1
    assert manager.get_setting("tray.status_icon_enabled") is not before
    assert rows[0]["persisted"] is True
    assert any(change["key"] == "tray.status_icon_enabled" and change["after"] is not before for change in rows[0]["changes"])
    count = len(history.list_changes())
    page.load_config({})
    page.get_config()
    assert len(history.list_changes()) == count


def test_programmatic_agent_projection_keeps_enclosing_actor(manager, qtbot):
    from gui.tray_app_tab import TrayAppTab

    page = TrayAppTab(manager)
    qtbot.addWidget(page)
    history = get_settings_history(manager)
    with settings_change("agent", history=history, session_id="session-one", turn_id="turn-one") as origin:
        page.status_icon_checkbox.setChecked(not page.status_icon_checkbox.isChecked())
    assert history.list_changes(actor="user") == []
    rows = history.list_changes(actor="agent")
    assert len(rows) == 1 and rows[0]["id"] == origin.operation_id
    assert rows[0]["metadata"]["turn_id"] == "turn-one"


def test_omniparser_load_does_not_persist_or_create_manual_history(manager, qtbot):
    from gui.cv_settings_tabs.omniparser_models_tab import OmniParserModelsTab

    manager.set_setting("omniparser.gpu_enabled", False)
    manager.set_setting("omniparser.models_dir", "prepared-models")
    page = OmniParserModelsTab(manager)
    qtbot.addWidget(page)
    history = get_settings_history(manager)
    count = len(history.list_changes())
    page.load_settings()
    assert page.gpu_checkbox.isChecked() is False
    assert page.models_dir_edit.text() == "prepared-models"
    assert len(history.list_changes()) == count
    assert history.list_changes(actor="user") == []
    page.show()
    qtbot.keyClick(page.gpu_checkbox, Qt.Key.Key_Space)
    rows = history.list_changes(actor="user")
    assert len(rows) == 1
    assert any(change["key"] == "omniparser.gpu_enabled" and change["after"] is True for change in rows[0]["changes"])


def test_training_explicit_save_groups_multiple_settings(manager, qtbot):
    from gui.training_execution_settings_tab import TrainingExecutionSettingsTab

    page = TrainingExecutionSettingsTab(manager)
    qtbot.addWidget(page)
    history = get_settings_history(manager)
    page.workers_spin.setValue(page.workers_spin.value() + 1)
    page.dashboard_edit.setText("http://127.0.0.1:9999")
    assert history.list_changes(actor="user") == []
    page.show()
    qtbot.mouseClick(page.save_button, Qt.MouseButton.LeftButton)
    rows = history.list_changes(actor="user")
    assert len(rows) == 1
    keys = {change["key"] for change in rows[0]["changes"]}
    assert {"training.execution.ray.num_workers", "training.execution.ray.dashboard_url"} <= keys
    assert len(rows[0]["row_ids"]) >= 2
    assert rows[0]["persisted"] is True


def test_real_language_widget_records_user_origin(manager, qtbot):
    from i18n.translation_manager import TranslationManager

    translation = TranslationManager(manager)
    combo = translation.create_language_selection_widget(widget_type="combobox")
    qtbot.addWidget(combo)
    history = get_settings_history(manager)
    assert history.list_changes(actor="user") == []
    combo.show()
    try:
        target = "en_US" if translation.current_language != "en_US" else "ru_RU"
        combo.setCurrentIndex(combo.findData(target))
        rows = history.list_changes(actor="user")
        assert len(rows) == 1
        assert any(change["key"] == "language" and change["after"] == target for change in rows[0]["changes"])
    finally:
        translation.cleanup()


def test_native_connection_save_retains_user_and_agent_origin(manager, qtbot):
    from llm.ui.opencodex_connection import OpenCodexConnectionPanel

    widget = OpenCodexConnectionPanel(manager)
    qtbot.addWidget(widget)
    history = get_settings_history(manager)
    widget.show()
    assert history.list_changes(actor="user") == []
    widget.mode.setCurrentIndex(widget.mode.findData("external"))
    qtbot.mouseClick(widget.save_button, Qt.MouseButton.LeftButton)
    user_rows = history.list_changes(actor="user")
    assert len(user_rows) == 1
    assert user_rows[0]["changes"][0]["key"] == "codex_agent.opencodex.mode"
    assert user_rows[0]["changes"][0]["after"] == "external"
    with settings_change("agent", history=history, action_id="connection-action") as origin:
        widget.mode.setCurrentIndex(widget.mode.findData("managed"))
        qtbot.mouseClick(widget.save_button, Qt.MouseButton.LeftButton)
    agent_rows = history.list_changes(actor="agent")
    assert agent_rows[0]["id"] == origin.operation_id
    assert agent_rows[0]["metadata"]["action_id"] == "connection-action"


def test_voice_debounce_transports_explicit_origin_across_qtimer(manager, qtbot):
    from voice_control.ui.settings_tab import SettingsTabRecognizer

    widget = SettingsTabRecognizer(manager)
    qtbot.addWidget(widget)
    origins = []
    # Inspect dispatch provenance only; provider validation and save have their
    # own owner tests. No provider instance or audio session is started here.
    widget.apply_settings = lambda: origins.append(current_settings_change())
    field = widget.vosk_settings_tab.recording_max_duration_spin
    field.setValue(field.value() + 1)
    qtbot.waitUntil(lambda: len(origins) == 1)
    assert origins[0].actor == "user"
    with settings_change("agent", history=get_settings_history(manager), turn_id="voice-turn") as origin:
        field.setValue(field.value() + 1)
    qtbot.waitUntil(lambda: len(origins) == 2)
    assert origins[1] is origin
    assert origins[1].turn_id == "voice-turn"
    assert widget._pending_settings_context is None


def test_codex_source_job_transports_user_and_agent_origin(manager, qtbot, monkeypatch):
    from runtime.dependencies import codex
    from runtime.dependencies.codex_widget import CodexRuntimeCard
    from runtime.dependencies.service import RuntimeDependencyService
    from runtime.dependencies.state_store import RuntimeDependencyComponentState, RuntimeDependencySnapshot

    monkeypatch.setattr("llm.core.chatgpt.release_idle_chatgpt_runtimes", lambda: None)
    monkeypatch.setattr(RuntimeDependencyService, "refresh_status", lambda *args, **kwargs:
        RuntimeDependencySnapshot(components=(RuntimeDependencyComponentState(
            id=codex.COMPONENT_ID, title="Codex", group="code_tools", feature_gate="",
            selected_source="global", effective_source="global", status="valid",
            local_status="missing", global_status="valid", version=codex.VERSION, path="fixture-codex",
        ),)))
    card = CodexRuntimeCard(manager)
    qtbot.addWidget(card)
    history = get_settings_history(manager)
    assert history.list_changes(actor="user") == []
    card.source.activated.emit(card.source.findData("skip"))
    qtbot.waitUntil(lambda: not card.controller.jobs.is_running)
    user_rows = history.list_changes(actor="user")
    assert len(user_rows) == 1 and user_rows[0]["persisted"] is True
    assert RuntimeDependencyService(settings_manager=manager).load_policy()[codex.COMPONENT_ID]["enabled"] is False
    with settings_change("agent", history=history, action_id="runtime-source") as origin:
        card.source.activated.emit(card.source.findData("global"))
    qtbot.waitUntil(lambda: not card.controller.jobs.is_running)
    agent_rows = history.list_changes(actor="agent")
    assert len(agent_rows) == 1 and agent_rows[0]["id"] == origin.operation_id
    assert agent_rows[0]["metadata"]["action_id"] == "runtime-source"
    assert agent_rows[0]["persisted"] is True
    assert RuntimeDependencyService(settings_manager=manager).load_policy()[codex.COMPONENT_ID]["enabled"] is True
